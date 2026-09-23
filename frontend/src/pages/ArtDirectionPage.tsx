import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert, App, Button, Card, Empty, Modal, Popconfirm, Select, Space, Spin, Tag, Tooltip, Typography } from "antd";
import {
  BgColorsOutlined,
  ReloadOutlined,
  PictureOutlined,
  ZoomInOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  UploadOutlined,
  CheckCircleFilled,
  DeleteOutlined,
  InboxOutlined,
} from "@ant-design/icons";
import { deleteArtDirectionCard, deleteArtDirectionVersion, generateArtDirectionAnchor, getDocument, getJob, getProject, listArtDirectionSkills, saveDocument, selectArtDirectionAnchorVersion, uploadArtDirectionAnchor, type ArtDirectionSkill } from "../api/client";
import { resolveUrl } from "../api/utils";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import { PersistentOperationReceipt, usePersistentOperationReceipt } from "../components/common/PersistentOperationReceipt";
import { isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";

const REF_ASSET_TYPES = ["location", "character", "prop", "vehicle"];

interface SceneGroup {
  scene: string;
  segments: any[];
  assets: any[];
}

interface ViewerItem {
  key: string;
  src: string;
  title: string;
}

function anchorVersions(anchor: any): any[] {
  const versions = Array.isArray(anchor?.versions)
    ? anchor.versions.filter((version: any) => version?.id && version?.image_path)
    : [];
  if (versions.length || !anchor?.image_path) return versions;
  return [{
    id: anchor.final_version_id || "legacy",
    image_path: anchor.image_path,
    source: "ai",
    created_at: anchor.updated_at,
  }];
}

export default function ArtDirectionPage() {
  const { pid } = useParams<{ pid: string }>();
  const { message } = App.useApp();

  const [project, setProject] = useState<any>(null);
  const [episodeData, setEpisodeData] = useState<any>(null);
  const [anchors, setAnchors] = useState<Record<string, any>>({});
  const [deletedScenes, setDeletedScenes] = useState<string[]>([]);
  const [docVersion, setDocVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const [generating, setGenerating] = useState<Record<string, boolean>>({});
  const [viewerList, setViewerList] = useState<ViewerItem[] | null>(null);
  const [viewerIndex, setViewerIndex] = useState(0);
  const [artDirectionSkills, setArtDirectionSkills] = useState<ArtDirectionSkill[]>([]);
  const [artDirectionSkillId, setArtDirectionSkillId] = useState("");
  const [skillVersion, setSkillVersion] = useState(0);
  const [savingSkill, setSavingSkill] = useState(false);
  const [uploadModeScene, setUploadModeScene] = useState("");
  const [uploadingScene, setUploadingScene] = useState("");
  const taskStatus = useProjectTaskStatus(pid, ["art_direction_image"]);
  const operationReceipt = usePersistentOperationReceipt(pid, "art-direction");

  const pollTimers = useRef<Record<string, ReturnType<typeof setInterval>>>({});

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, epDoc, adDoc, skillDoc, skills] = await Promise.all([
        getProject(pid),
        getDocument(pid, "episode"),
        getDocument(pid, "art_direction"),
        getDocument(pid, "art_direction_skill"),
        listArtDirectionSkills(),
      ]);
      setProject(proj);
      setEpisodeData(epDoc.data || {});
      setAnchors((adDoc.data?.anchors && typeof adDoc.data.anchors === "object") ? adDoc.data.anchors : {});
      setDeletedScenes(Array.isArray(adDoc.data?.deleted_scenes) ? adDoc.data.deleted_scenes : []);
      setDocVersion(adDoc.version || 0);
      setArtDirectionSkills(skills);
      const storedSkillId = (skillDoc.data?.skill_id) || "";
      setArtDirectionSkillId(skills.some((s) => s.id === storedSkillId) ? storedSkillId : (skills[0]?.id || ""));
      setSkillVersion(skillDoc.version || 0);
      setIsDirty(false);
    } catch {
      message.error("读取美术定调数据失败");
    } finally {
      setLoading(false);
    }
  }, [message, pid]);

  useEffect(() => { load(); }, [load]);

  // 按 scene 分组段，并聚合各段关联的可视资产（场景/角色/道具/载具，且有本地参考图）。
  const scenes = useMemo<SceneGroup[]>(() => {
    const segs = episodeData?.segments || [];
    const assetList = episodeData?.assets || [];
    const order: string[] = [];
    const segMap: Record<string, any[]> = {};
    for (const seg of segs) {
      const sc = seg.scene || "未命名场景";
      if (!segMap[sc]) { segMap[sc] = []; order.push(sc); }
      segMap[sc].push(seg);
    }
    const assetById: Record<string, any> = {};
    for (const a of assetList) assetById[String(a.id)] = a;
    return order.filter((sc) => !deletedScenes.includes(sc)).map((sc) => {
      const sceneSegs = segMap[sc];
      const ids: string[] = [];
      const seen = new Set<string>();
      for (const seg of sceneSegs) {
        for (const aid of seg.asset_ids || []) {
          const key = String(aid);
          if (!seen.has(key)) { seen.add(key); ids.push(key); }
        }
      }
      const assets = ids
        .map((id) => assetById[id])
        .filter((a) => a && REF_ASSET_TYPES.includes(a.type) && String(a.path || "").startsWith("/files/"));
      return { scene: sc, segments: sceneSegs, assets };
    });
  }, [episodeData, deletedScenes]);

  // 有 ready 定调图的场景（按页面顺序），供大图查看器左右切换。
  const readyScenes = useMemo(
    () => scenes.filter((g) => {
      const a = anchors[g.scene];
      return a && a.status === "ready" && a.image_path;
    }),
    [scenes, anchors],
  );

  const updateAnchor = useCallback((scene: string, patch: Partial<any>) => {
    setAnchors((prev) => ({
      ...prev,
      [scene]: { ...(prev[scene] || { scene, prompt: "", image_path: "", status: "" }), ...patch },
    }));
  }, []);

  const handleSave = useCallback(async (silent = false) => {
    if (!pid) return;
    setSaving(true);
    try {
      const res = await saveDocument(pid, "art_direction", { anchors, deleted_scenes: deletedScenes }, docVersion);
      setDocVersion(res.version);
      setIsDirty(false);
      if (!silent) {
        operationReceipt.recordSuccess("美术定调已保存", "场景设置和当前版本已经写入项目");
        message.success("已保存");
      }
    } catch (error: any) {
      if (error?.response?.status === 409) {
        message.warning("定调数据已被修改，请刷新后重试");
        load();
      } else {
        operationReceipt.recordError("美术定调保存失败", error?.response?.data?.detail || "未知错误");
        message.error("保存失败");
      }
    } finally {
      setSaving(false);
    }
  }, [pid, anchors, deletedScenes, docVersion, message, load]);

  useEffect(() => {
    if (!isDirty || saving || !pid) return;
    const timer = window.setTimeout(() => void handleSave(true), 800);
    return () => window.clearTimeout(timer);
  }, [isDirty, saving, pid, anchors, deletedScenes, docVersion, handleSave]);

  const stopPoll = useCallback((scene: string) => {
    const timer = pollTimers.current[scene];
    if (timer) { clearInterval(timer); delete pollTimers.current[scene]; }
  }, []);

  const pollScene = useCallback((scene: string, jobId: string) => {
    if (!pid || !jobId || pollTimers.current[scene]) return;
    const pollOnce = async () => {
      try {
        const job = await getJob(jobId);
        if (job.status === "success") {
          stopPoll(scene);
          setGenerating((prev) => ({ ...prev, [scene]: false }));
          await load();
          message.success(`场景《${scene}》定调图已生成`);
        } else if (isJobTerminal(job.status)) {
          stopPoll(scene);
          setGenerating((prev) => ({ ...prev, [scene]: false }));
          await load();
          if (job.status === "unknown" || job.status === "resubmit_allowed") {
            setAnchors((prev) => ({
              ...prev,
              [scene]: {
                ...(prev[scene] || {}),
                status: job.status,
                generation_error: jobStoppedMessage(job.status, job.error, "定调图生成已停止"),
              },
            }));
          }
          message.error(jobStoppedMessage(job.status, job.error, "定调图生成失败，请检查 API 配置或余额"));
        }
      } catch {
        // 查询偶发失败不打断任务，下一轮继续查。
      }
    };
    pollTimers.current[scene] = setInterval(pollOnce, 3000);
    pollOnce();
  }, [pid, load, message, stopPoll]);

  // 切页 / 刷新回来：恢复「生成中」的 anchor，继续轮询对应 job，状态不丢。
  useEffect(() => {
    if (!pid) return;
    Object.entries(anchors).forEach(([scene, a]) => {
      if (a && a.status === "generating" && a.render_job_id) {
        setGenerating((prev) => (prev[scene] ? prev : { ...prev, [scene]: true }));
        pollScene(scene, a.render_job_id);
      }
    });
  }, [anchors, pid, pollScene]);

  useEffect(() => () => {
    Object.values(pollTimers.current).forEach((t) => clearInterval(t));
    pollTimers.current = {};
  }, []);

  const handleGenerate = async (scene: string) => {
    if (!pid || generating[scene]) return;
    const prompt = anchors[scene]?.prompt || undefined;
    setGenerating((prev) => ({ ...prev, [scene]: true }));
    try {
      const res = await generateArtDirectionAnchor(pid, scene, prompt);
      pollScene(scene, res.job_id);
      void taskStatus.refresh();
    } catch (error: any) {
      setGenerating((prev) => ({ ...prev, [scene]: false }));
      message.error(error?.message || "提交定调图生成失败");
    }
  };

  const handleUploadAnchor = async (scene: string, file: File) => {
    if (!pid) return;
    setUploadingScene(scene);
    try {
      const result = await uploadArtDirectionAnchor(pid, scene, file);
      setAnchors((prev) => ({ ...prev, [scene]: result.anchor }));
      setDocVersion(result.version);
      setIsDirty(false);
      setUploadModeScene("");
      operationReceipt.recordSuccess(`场景《${scene}》定调图已上传`, "新版本已经设为最终定调图");
      message.success("已上传为新版本，并设为最终定调图");
    } catch (error: any) {
      const detail = error?.response?.data?.detail || "上传定调图失败";
      operationReceipt.recordError(`场景《${scene}》上传失败`, detail);
      message.error(detail);
    } finally {
      setUploadingScene("");
    }
  };

  const handleSelectFinalVersion = async (scene: string, versionId: string) => {
    if (!pid) return;
    try {
      const result = await selectArtDirectionAnchorVersion(pid, scene, versionId);
      setAnchors((prev) => ({ ...prev, [scene]: result.anchor }));
      setDocVersion(result.version);
      setIsDirty(false);
      message.success("已设为最终定调图；无限画布将只读取这一版");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "切换最终版本失败");
    }
  };

  const handleDeleteVersion = async (scene: string, versionId: string) => {
    if (!pid) return;
    try {
      const result = await deleteArtDirectionVersion(pid, scene, versionId);
      setAnchors((prev) => ({ ...prev, [scene]: result.anchor }));
      setDocVersion(result.version);
      setIsDirty(false);
      message.success(result.anchor?.image_path ? "版本已删除，已自动切换到可用版本" : "最后一个版本已删除，定调图已清空");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除定调版本失败");
    }
  };

  const handleDeleteCard = async (scene: string) => {
    if (!pid) return;
    try {
      const result = await deleteArtDirectionCard(pid, scene);
      setAnchors((prev) => { const next = { ...prev }; delete next[scene]; return next; });
      setDeletedScenes(result.deleted_scenes || [...deletedScenes, scene]);
      setDocVersion(result.version);
      setIsDirty(false);
      message.success(`场景「${scene}」美术定调卡片已删除`);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除美术定调卡片失败");
    }
  };

  const handleArtDirectionSkillChange = async (skillId: string) => {
    if (!pid || savingSkill) return;
    const previousId = artDirectionSkillId;
    setArtDirectionSkillId(skillId);
    setSavingSkill(true);
    try {
      const result = await saveDocument(pid, "art_direction_skill", { skill_id: skillId }, skillVersion);
      setSkillVersion(result.version);
    } catch {
      setArtDirectionSkillId(previousId);
      message.error("保存美术指导 Skill 选择失败");
    } finally {
      setSavingSkill(false);
    }
  };

  // ── 通用图片查看器：定调图按场景左右切换；资产图为单张 ──
  const openAnchorViewer = (scene: string) => {
    const list = readyScenes.map((s) => ({
      key: s.scene,
      src: resolveUrl(anchors[s.scene].image_path, pid!),
      title: `美术定调图 · 场景《${s.scene}》`,
    }));
    setViewerList(list);
    setViewerIndex(Math.max(0, list.findIndex((v) => v.key === scene)));
  };

  const openAssetViewer = (asset: any) => {
    setViewerList([{
      key: String(asset.id),
      src: resolveUrl(asset.path, pid!),
      title: `${asset.type} · ${asset.name || asset.id}`,
    }]);
    setViewerIndex(0);
  };

  const moveViewer = useCallback((dir: 1 | -1) => {
    if (!viewerList || viewerList.length <= 1) return;
    setViewerIndex((i) => (i + dir + viewerList.length) % viewerList.length);
  }, [viewerList]);

  useEffect(() => {
    if (!viewerList || viewerList.length <= 1) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") { e.preventDefault(); moveViewer(1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); moveViewer(-1); }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [viewerList, moveViewer]);

  const currentViewer = viewerList ? viewerList[viewerIndex] : null;

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  const segments = episodeData?.segments || [];
  const hasAnyAnchor = Object.values(anchors).some((a) => a && a.status === "ready");

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<BgColorsOutlined />}
        title={project?.name + " · 美术定调"}
        subtitle={`按场景确定光照/色彩/氛围母版参考 · ${scenes.length} 个场景 · ${segments.length} 个分段`}
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }]}
        extra={
          <Space wrap className="art-direction-header-actions">
            <Tooltip title={artDirectionSkills.find((s) => s.id === artDirectionSkillId)?.description || "选择如何执行具体场景光色与氛围；全片画风继承已发布的全局视觉定调"}>
              <Select
                aria-label="美术指导 Skill"
                value={artDirectionSkillId}
                onChange={handleArtDirectionSkillChange}
                loading={savingSkill}
                className="art-direction-skill-select"
                options={artDirectionSkills.map((s) => ({ value: s.id, label: s.name }))}
              />
            </Tooltip>
            <Button type="primary" icon={<PictureOutlined />} onClick={() => handleSave()} loading={saving}>
              {saving ? "保存中…" : isDirty ? "立即保存 *" : "已保存"}
            </Button>
          </Space>
        }
      />

      <PersistentOperationReceipt receipt={operationReceipt.receipt} onClose={operationReceipt.clear} />

      {taskStatus.isRunning && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 14 }}
          message="美术定调图正在生成"
          description={taskStatus.runningJob?.progress || "离开页面后任务仍会继续；返回时会自动恢复生成动画和结果。"}
        />
      )}

      {!taskStatus.isRunning && taskStatus.latestJob?.status === "success" && (
        <Alert className="compact-success-alert" type="success" showIcon style={{ marginBottom: 14 }} message="最近一次美术定调图生成已完成" description="结果已保存到对应场景卡片。" />
      )}

      {!taskStatus.isRunning && taskStatus.latestJob?.status === "failed" && (
        <Alert type="error" showIcon style={{ marginBottom: 14 }} message="最近一次美术定调图生成失败" description={taskStatus.latestJob.error || "未知错误"} />
      )}

      {!hasAnyAnchor && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 14, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
          message="尚未定调，视频提示词将按原流程生成"
          description="本步骤为可选：没有定调锚点图时，提示词生成与 Seedance 视频均不引用美术定调图。设置场景定调后，提示词模型读取该定调卡的文字约束，将光照、色彩和氛围写入视频提示词；定调图片本身不会作为模型输入。"
        />
      )}

      {scenes.length === 0 ? (
        <Empty description="暂无分段数据，请先完成剧本分析" style={{ marginTop: 40 }} />
      ) : (
        scenes.map((group) => {
          const anchor = anchors[group.scene];
          const status = anchor?.status || "";
          const isReady = status === "ready" && !!anchor?.image_path;
          const isGen = generating[group.scene] || status === "generating";
          const versions = anchorVersions(anchor);
          const finalVersionId = anchor?.final_version_id || versions[versions.length - 1]?.id;
          return (
            <Card
              key={group.scene}
              size="small"
              title={
                <Space size={8} wrap>
                  <Tag color="gold">{group.scene}</Tag>
                  <span style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                    {group.segments.length} 段 · {group.assets.length} 个参考资产
                  </span>
                </Space>
              }
              extra={
                <Popconfirm
                  title={`删除场景「${group.scene}」的美术定调卡片？`}
                  description="该卡片的提示词和全部版本将从当前项目移除，无限画布也不会再读取它。"
                  okText="确认删除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => handleDeleteCard(group.scene)}
                >
                  <Button danger type="text" size="small" icon={<DeleteOutlined />} disabled={isGen}>删除卡片</Button>
                </Popconfirm>
              }
              style={{ marginBottom: 12, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
            >
              <div className="art-direction-grid">
                <div style={{ minWidth: 0 }}>
                  <Typography.Text strong>场景剧本片段</Typography.Text>
                  <div style={{ marginTop: 4, maxHeight: 120, overflow: "auto" }}>
                    {group.segments.map((seg) => (
                      <div
                        key={seg.segment_id}
                        style={{
                          fontSize: 12.5, lineHeight: 1.6, color: "var(--text-secondary)",
                          padding: "4px 0", borderBottom: "1px dashed var(--border-default)",
                        }}
                      >
                        <Tag style={{ marginRight: 6 }}>{seg.segment_id}</Tag>
                        {String(seg.original_script_text || "").slice(0, 120)}
                      </div>
                    ))}
                  </div>

                  {group.assets.length > 0 && (
                    <>
                      <Typography.Text strong style={{ display: "block", marginTop: 12 }}>
                        关联资产参考
                      </Typography.Text>
                      <Space wrap size={8} style={{ marginTop: 6 }}>
                        {group.assets.map((a) => (
                          <img
                            key={a.id}
                            src={resolveUrl(a.path, pid!)}
                            alt={a.name || a.id}
                            title={`${a.type} · ${a.name || a.id}`}
                            onClick={() => openAssetViewer(a)}
                            style={{
                              width: 76, height: 76, objectFit: "contain", borderRadius: 8, cursor: "zoom-in",
                              border: "1px solid var(--border-strong)", background: "var(--bg-input)", padding: 3,
                            }}
                          />
                        ))}
                      </Space>
                    </>
                  )}

                  <Typography.Text strong style={{ display: "block", marginTop: 12 }}>
                    定调提示词（光照/色彩/氛围，可编辑）
                  </Typography.Text>
                  <ExpandableTextArea
                    value={anchor?.prompt || ""}
                    onChange={(event) => {
                      updateAnchor(group.scene, { prompt: event.target.value });
                      setIsDirty(true);
                    }}
                    rows={6}
                    expandTitle="放大编辑定调提示词"
                    placeholder="留空则由 AI 美术指导根据剧本与资产自动起草…"
                    style={{ marginTop: 4, fontSize: 13, lineHeight: 1.8 }}
                  />
                </div>

                <div
                  style={{ minWidth: 0 }}
                  onDragOver={(event) => {
                    if (uploadModeScene === group.scene) event.preventDefault();
                  }}
                  onDrop={(event) => {
                    event.preventDefault();
                    const file = event.dataTransfer.files?.[0];
                    if (file && !isGen && uploadModeScene === group.scene) void handleUploadAnchor(group.scene, file);
                  }}
                >
                  <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
                    <Typography.Text strong>定调图片</Typography.Text>
                    <Space wrap size={6}>
                      <Button
                        size="small"
                        icon={<UploadOutlined />}
                        disabled={isGen}
                        onClick={() => setUploadModeScene((current) => current === group.scene ? "" : group.scene)}
                      >
                        {uploadModeScene === group.scene ? "取消上传" : "上传新版本"}
                      </Button>
                      <Button
                        size="small"
                        type="primary"
                        icon={isReady ? <ReloadOutlined /> : <PictureOutlined />}
                        loading={isGen}
                        disabled={isGen}
                        onClick={() => handleGenerate(group.scene)}
                      >
                        {isReady ? "重新生成" : "AI 生成"}
                      </Button>
                    </Space>
                  </div>
                  {(status === "unknown" || status === "resubmit_allowed") && (
                    <Alert
                      type="warning"
                      showIcon
                      style={{ marginBottom: 8 }}
                      message="本次生成已停止，等待人工处理"
                      description={anchor?.generation_error || "请在任务中心核对供应商状态；系统没有自动重新提交。"}
                      action={<Button size="small" onClick={() => window.dispatchEvent(new CustomEvent("open-task-center"))}>任务中心</Button>}
                    />
                  )}
                  {uploadModeScene === group.scene ? (
                    <div
                      className="art-direction-preview"
                      style={{
                        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 12,
                        border: "2px dashed #6f96ef", borderRadius: 10, background: "rgba(111, 150, 239, 0.07)",
                        color: "var(--text-secondary)",
                      }}
                    >
                      {uploadingScene === group.scene ? <Spin size="large" /> : <InboxOutlined style={{ fontSize: 44, color: "#7ea1f4" }} />}
                      <Typography.Text strong style={{ color: "var(--text-primary)" }}>
                        {uploadingScene === group.scene ? "正在上传新版本…" : "将图片拖到这里"}
                      </Typography.Text>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        支持 JPG、PNG、WEBP、GIF，最大 30MB
                      </Typography.Text>
                    </div>
                  ) : isGen ? (
                    <div
                      className="art-direction-preview"
                      style={{
                        position: "relative", borderRadius: 10, overflow: "hidden",
                        border: "1px solid var(--border-strong)",
                      }}
                    >
                      {anchor?.image_path ? (
                        <img
                          src={resolveUrl(anchor.image_path, pid!)}
                          alt=""
                          style={{
                            width: "100%", height: "100%", objectFit: "cover",
                            filter: "blur(16px) saturate(0.8) brightness(0.7)",
                            transform: "scale(1.08)",
                          }}
                        />
                      ) : (
                        <div
                          style={{
                            position: "absolute", inset: 0,
                            background: "linear-gradient(135deg, rgba(120,140,180,0.22), rgba(60,80,120,0.12))",
                            backdropFilter: "blur(8px)",
                          }}
                        />
                      )}
                      <div
                        style={{
                          position: "absolute", inset: 0, display: "flex", flexDirection: "column",
                          alignItems: "center", justifyContent: "center", gap: 12,
                          background: "rgba(10, 14, 21, 0.28)", backdropFilter: "blur(3px)",
                        }}
                      >
                        <Spin size="large" />
                        <Typography.Text style={{ color: "#fff", fontSize: 13, textShadow: "0 1px 4px rgba(0,0,0,0.6)" }}>
                          正在生成定调图…
                        </Typography.Text>
                      </div>
                    </div>
                  ) : isReady ? (
                    <div
                      style={{
                        position: "relative", cursor: "zoom-in", borderRadius: 10, overflow: "hidden",
                        border: "1px solid var(--border-strong)",
                      }}
                      onClick={() => openAnchorViewer(group.scene)}
                      title="点击查看大图"
                    >
                      <img
                        className="art-direction-preview"
                        src={resolveUrl(anchor.image_path, pid!)}
                        alt={`${group.scene} 定调图`}
                        style={{ width: "100%", objectFit: "cover", display: "block" }}
                      />
                      <div
                        style={{
                          position: "absolute", right: 8, top: 8, width: 30, height: 30, display: "flex",
                          alignItems: "center", justifyContent: "center", borderRadius: 6,
                          background: "rgba(10, 14, 21, 0.55)", color: "#fff", fontSize: 15, backdropFilter: "blur(4px)",
                        }}
                      >
                        <ZoomInOutlined />
                      </div>
                    </div>
                  ) : status === "failed" ? (
                    <div style={{ padding: 12, fontSize: 12, color: "var(--color-danger, #ff4d4f)", lineHeight: 1.6, border: "1px dashed var(--border-strong)", borderRadius: 10 }}>
                      <Typography.Text type="danger">生成失败</Typography.Text>
                      <div style={{ marginTop: 4, wordBreak: "break-all" }}>{anchor?.error || "未知错误"}</div>
                    </div>
                  ) : (
                    <div
                      className="art-direction-preview"
                      style={{
                        display: "flex", alignItems: "center", justifyContent: "center",
                        border: "1px dashed var(--border-strong)", borderRadius: 10,
                      }}
                    >
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>尚未生成定调图</Typography.Text>
                    </div>
                  )}

                  <div style={{ marginTop: 10 }}>
                    <Typography.Text strong style={{ fontSize: 12 }}>定调版本</Typography.Text>
                    <Typography.Text type="secondary" style={{ marginLeft: 7, fontSize: 12 }}>
                      无限画布只读取标记为“最终”的版本
                    </Typography.Text>
                    {versions.length > 0 && (
                      <div style={{ display: "flex", gap: 8, marginTop: 7, overflowX: "auto", paddingBottom: 2 }}>
                        {versions.map((version: any, index: number) => {
                          const isFinal = version.id === finalVersionId;
                          return (
                            <div key={version.id} style={{ flex: "0 0 auto", textAlign: "center" }}>
                              <button
                                type="button"
                                onClick={() => !isFinal && void handleSelectFinalVersion(group.scene, version.id)}
                                title={isFinal ? "当前最终版本" : "点击设为最终版本"}
                                style={{
                                  position: "relative", width: 74, height: 54, padding: 0,
                                  overflow: "hidden", cursor: isFinal ? "default" : "pointer", borderRadius: 7,
                                  border: isFinal ? "2px solid #6f96ef" : "1px solid var(--border-strong)",
                                  background: "var(--bg-input)",
                                }}
                              >
                                <img src={resolveUrl(version.image_path, pid!)} alt={`版本 ${index + 1}`} style={{ width: "100%", height: "100%", display: "block", objectFit: "cover" }} />
                                {isFinal && <span style={{ position: "absolute", right: 3, top: 3, color: "#91caff", fontSize: 16, lineHeight: 1, filter: "drop-shadow(0 1px 2px #000)" }}><CheckCircleFilled /></span>}
                              </button>
                              <Popconfirm
                                title={isFinal ? "删除当前最终版本？" : "删除这个定调版本？"}
                                description={isFinal ? "删除后会自动选择最近一个可用版本；没有剩余版本时定调图将清空。" : "删除后该图片将不再出现在版本列表。"}
                                okText="确认删除"
                                cancelText="取消"
                                okButtonProps={{ danger: true }}
                                onConfirm={() => handleDeleteVersion(group.scene, version.id)}
                              >
                                <Button danger type="text" size="small" icon={<DeleteOutlined />} style={{ marginTop: 2 }}>删除</Button>
                              </Popconfirm>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                </div>
              </div>
            </Card>
          );
        })
      )}

      <Modal
        open={!!currentViewer}
        onCancel={() => setViewerList(null)}
        footer={null}
        centered
        width="min(1500px, 96vw)"
        styles={{ body: { padding: 8 } }}
        title={currentViewer?.title || ""}
      >
        {currentViewer && (
          <div style={{ textAlign: "center" }}>
            <img
              src={currentViewer.src}
              alt={currentViewer.title}
              style={{ maxWidth: "100%", maxHeight: "84vh", borderRadius: 8, objectFit: "contain" }}
            />
            {viewerList && viewerList.length > 1 && (
              <div style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 16, marginTop: 14 }}>
                <Button icon={<ArrowLeftOutlined />} onClick={() => moveViewer(-1)}>
                  上一张
                </Button>
                <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                  {viewerIndex + 1} / {viewerList.length} · 按 ← → 键切换
                </Typography.Text>
                <Button icon={<ArrowRightOutlined />} onClick={() => moveViewer(1)}>
                  下一张
                </Button>
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
