import { useCallback, useEffect, useRef, useState } from "react";
import { App, Alert, Button, Card, Col, Collapse, Empty, Image, Input, Popconfirm, Row, Select, Space, Spin, Tag, Tooltip, Typography, Upload } from "antd";
import { BgColorsOutlined, CheckCircleOutlined, CloudUploadOutlined, DeleteOutlined, EditOutlined, InboxOutlined, PictureOutlined, ReloadOutlined, SendOutlined } from "@ant-design/icons";
import { useParams } from "react-router-dom";
import PageHeader from "../components/layout/PageHeader";
import {
  deleteGlobalVisualVersion, draftGlobalVisualPrompts, generateGlobalVisualImage, getGlobalVisualDirection, getJob,
  getProject, listJobs, publishGlobalVisualDirection, rewriteGlobalVisualPrompt,
  selectGlobalVisualSkill, selectGlobalVisualVersion, uploadGlobalVisualImage,
  listAssetStyleSkills, type AssetStyleSkill,
} from "../api/client";
import { ACTIVE_JOB_STATUSES, isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";

type VisualVersion = { id: string; image_path: string; prompt?: string; source?: string; created_at?: string };
type VisualCard = {
  id: string; title: string; purpose?: string; prompt: string; feedback?: string;
  versions?: VisualVersion[]; final_version_id?: string; status?: string;
};
type VisualState = {
  status: "draft" | "published"; visual_skill_id?: string; published_revision?: number; published_snapshot?: any;
  visual_bible?: Record<string, string>; source_provenance?: Record<string, string>; source_stale_reasons?: string[]; cards: VisualCard[];
};

const BIBLE_LABELS: Record<string, string> = {
  visual_thesis: "视觉核心", audience_experience: "受众体验", shape_language: "造型语言",
  scale_and_silhouette: "比例与轮廓", world_language: "世界语言", character_materials: "角色材质",
  environment_materials: "环境材质", master_palette: "核心色彩", day_lighting: "日景光线",
  night_or_crisis_lighting: "夜景/危机光线", climax_and_resolution: "高潮与结局",
  atmosphere_density: "空气感与密度", subject_background_separation: "主体背景分离",
  cinematic_texture: "摄影质感", continuity_rules: "连续性", prohibitions: "禁止事项",
};

const imageUrl = (path: string) => path || "";

export default function GlobalVisualDirectionPage() {
  const { pid = "" } = useParams();
  const { message, modal } = App.useApp();
  const [project, setProject] = useState<any>();
  const [visualSkills, setVisualSkills] = useState<AssetStyleSkill[]>([]);
  const [state, setState] = useState<VisualState>({ status: "draft", cards: [] });
  const [loading, setLoading] = useState(true);
  const [drafting, setDrafting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [uploadModeCardId, setUploadModeCardId] = useState("");
  const [previewVersionIds, setPreviewVersionIds] = useState<Record<string, string>>({});
  const pollers = useRef<Record<string, number>>({});
  const resumeJobRef = useRef<(cardId: string, jobId: string, task: "draft" | "rewrite" | "generate", notify?: boolean) => void>(() => undefined);

  const load = useCallback(async () => {
    if (!pid) return;
    try {
      const [projectData, result, skills, jobs] = await Promise.all([getProject(pid), getGlobalVisualDirection(pid), listAssetStyleSkills(), listJobs({ project_id: pid, limit: 100 })]);
      setProject(projectData);
      setState(result.data);
      setVisualSkills(skills);
      const recovered: Record<string, boolean> = {};
      jobs.filter((job) => ACTIVE_JOB_STATUSES.has(job.status)).forEach((job) => {
        if (job.kind === "global_visual_direction_draft") {
          recovered["draft-global"] = true;
          setDrafting(true);
          resumeJobRef.current("global", job.id, "draft", false);
          return;
        }
        const cardId = String(job.result?.card_id || "");
        const task = job.kind === "global_visual_direction_prompt_rewrite" ? "rewrite" : job.kind === "global_visual_direction_image" ? "generate" : null;
        if (!cardId || !task) return;
        recovered[`${task}-${cardId}`] = true;
        resumeJobRef.current(cardId, job.id, task, false);
      });
      setBusy((prev) => {
        const next = { ...prev };
        result.data.cards.forEach((card: VisualCard) => {
          next[`rewrite-${card.id}`] = Boolean(recovered[`rewrite-${card.id}`]);
          next[`generate-${card.id}`] = Boolean(recovered[`generate-${card.id}`]);
        });
        return next;
      });
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "读取全局视觉定调失败");
    } finally {
      setLoading(false);
    }
  }, [pid, message]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => Object.values(pollers.current).forEach(window.clearInterval), []);

  const patchCard = (cardId: string, patch: Partial<VisualCard>) => {
    setState((prev) => ({ ...prev, status: "draft", cards: prev.cards.map((item) => item.id === cardId ? { ...item, ...patch } : item) }));
  };

  const handleDraft = async () => {
    setDrafting(true);
    try {
      const result = await draftGlobalVisualPrompts(pid);
      pollJob("global", result.job_id, "draft", true);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "提示词起草失败");
      setDrafting(false);
    }
  };

  const handleSkillChange = async (skillId: string) => {
    try {
      const result = await selectGlobalVisualSkill(pid, skillId);
      setState(result.data);
      message.warning("草稿选择已更新；尚未发布，资产不会切换。请重新起草并发布新版全局视觉定调");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "保存基础视觉模板失败");
    }
  };

  const handleRewrite = async (card: VisualCard) => {
    if (!card.feedback?.trim()) return message.warning("请先填写客户意见");
    setBusy((prev) => ({ ...prev, [`rewrite-${card.id}`]: true }));
    try {
      const result = await rewriteGlobalVisualPrompt(pid, card.id, card.prompt || "", card.feedback);
      pollJob(card.id, result.job_id, "rewrite", true);
    } catch (error: any) {
      setBusy((prev) => ({ ...prev, [`rewrite-${card.id}`]: false }));
      message.error(error?.response?.data?.detail || "AI 修改提示词失败");
    }
  };

  const pollJob = (cardId: string, jobId: string, task: "draft" | "rewrite" | "generate", notify = true) => {
    const pollerKey = `${task}-${cardId}`;
    setBusy((prev) => ({ ...prev, [pollerKey]: true }));
    if (pollers.current[pollerKey]) return;
    const check = async () => {
      try {
        const job = await getJob(jobId);
        if (isJobTerminal(job.status)) {
          window.clearInterval(pollers.current[pollerKey]);
          delete pollers.current[pollerKey];
          setBusy((prev) => ({ ...prev, [pollerKey]: false }));
          if (task === "draft") setDrafting(false);
          await load();
          if (notify) {
            const successText = task === "draft" ? "视觉圣经与整套定调提示词已生成" : task === "rewrite" ? "AI 已按客户意见生成新版提示词" : "候选定调图已生成，请确认版本后再发布";
            const failedText = task === "draft" ? "视觉圣经起草失败" : task === "rewrite" ? "AI 修改提示词失败" : "定调图生成失败";
            job.status === "success" ? message.success(successText) : message.error(jobStoppedMessage(job.status, job.error, failedText));
          }
        }
      } catch { /* 下轮继续；临时查询失败不能清除持久任务反馈。 */ }
    };
    pollers.current[pollerKey] = window.setInterval(check, 2500);
    void check();
  };
  resumeJobRef.current = pollJob;

  const handleGenerate = async (card: VisualCard) => {
    if (!card.prompt?.trim()) return message.warning("请先生成或填写提示词");
    setBusy((prev) => ({ ...prev, [`generate-${card.id}`]: true }));
    try {
      const result = await generateGlobalVisualImage(pid, card.id, card.prompt);
      pollJob(card.id, result.job_id, "generate", true);
    } catch (error: any) {
      setBusy((prev) => ({ ...prev, [`generate-${card.id}`]: false }));
      message.error(error?.response?.data?.detail || "提交生图失败");
    }
  };

  const handleUpload = async (card: VisualCard, file: File) => {
    setBusy((prev) => ({ ...prev, [`upload-${card.id}`]: true }));
    try {
      const result = await uploadGlobalVisualImage(pid, card.id, card.prompt || "", file);
      setState(result.data);
      setUploadModeCardId("");
      message.success("图片已作为候选版本上传");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "上传失败");
    } finally { setBusy((prev) => ({ ...prev, [`upload-${card.id}`]: false })); }
    return false;
  };

  const handleSelect = async (cardId: string, versionId: string) => {
    try {
      const result = await selectGlobalVisualVersion(pid, cardId, versionId);
      setState(result.data);
      setPreviewVersionIds((current) => ({ ...current, [cardId]: versionId }));
      message.success("已选为该卡片最终版本；需要发布后下游才会读取");
    } catch (error: any) { message.error(error?.response?.data?.detail || "选择版本失败"); }
  };

  const handleDeleteVersion = async (card: VisualCard, versionId: string) => {
    try {
      const result = await deleteGlobalVisualVersion(pid, card.id, versionId);
      setState(result.data);
      setPreviewVersionIds((current) => current[card.id] === versionId ? { ...current, [card.id]: "" } : current);
      const updated = result.data.cards.find((item: VisualCard) => item.id === card.id);
      message.success(updated?.versions?.length ? "版本已删除，最终版本已自动更新" : "最后一个版本已删除，定调图片已清空");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除图片版本失败");
    }
  };

  const handlePublish = () => modal.confirm({
    title: "发布当前全局视觉定调？",
    content: "发布会冻结当前已选择的最终版本。资产设定只读取这份发布快照，之后的新候选图不会自动影响下游。",
    okText: "确认发布", cancelText: "返回检查",
    onOk: async () => {
      setPublishing(true);
      try {
        const result = await publishGlobalVisualDirection(pid);
        setState(result.data);
        message.success(`已发布第 ${result.data.published_revision} 版全局视觉定调`);
      } catch (error: any) { message.error(error?.response?.data?.detail || "发布失败"); }
      finally { setPublishing(false); }
    },
  });

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  const draftSkillId = state.visual_skill_id || "cinematic-stylized-3d";
  const publishedSkillId = String(state.published_snapshot?.visual_skill_id || "");
  const draftSkillName = visualSkills.find((skill) => skill.id === draftSkillId)?.name || draftSkillId;
  const publishedSkillName = publishedSkillId
    ? visualSkills.find((skill) => skill.id === publishedSkillId)?.name || publishedSkillId
    : "尚无已发布版本";
  const hasPendingSkillChange = Boolean(publishedSkillId && draftSkillId !== publishedSkillId);

  return <div className="page-enter workspace-page">
    <PageHeader
      icon={<BgColorsOutlined />}
      title={`${project?.name || "项目"} · 全局视觉定调`}
      subtitle="在资产设计前确定全片视觉母版；客户意见、提示词和图片均保留版本"
      breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }, { label: "全局视觉定调" }]}
      extra={<Space>
        <Tooltip title="决定全片媒介、造型与材质语言；发布后资产和场景美术统一继承">
          <Select
            value={state.visual_skill_id || "cinematic-stylized-3d"}
            onChange={handleSkillChange}
            style={{ width: 210 }}
            options={visualSkills.map((skill) => ({ value: skill.id, label: skill.name }))}
            placeholder="选择基础视觉模板"
          />
        </Tooltip>
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
        <Button icon={<EditOutlined />} loading={drafting} onClick={handleDraft}>AI 起草整套提示词</Button>
        <Button type="primary" icon={<SendOutlined />} loading={publishing} onClick={handlePublish}>发布给后续流程</Button>
      </Space>}
    />

    <Card size="small" style={{ marginBottom: 16 }}>
      <Row gutter={[16, 12]}>
        <Col xs={24} md={12}>
          <Typography.Text type="secondary">草稿选择</Typography.Text>
          <div style={{ marginTop: 6 }}>
            <Tag color={hasPendingSkillChange ? "gold" : "blue"}>{hasPendingSkillChange ? "待发布" : "当前草稿"}</Tag>
            <Typography.Text strong>{draftSkillName}</Typography.Text>
          </div>
        </Col>
        <Col xs={24} md={12}>
          <Typography.Text type="secondary">下游生效</Typography.Text>
          <div style={{ marginTop: 6 }}>
            <Tag color={publishedSkillId ? "purple" : "default"}>{publishedSkillId ? `发布版 v${state.published_snapshot?.revision || state.published_revision || 1}` : "未发布"}</Tag>
            <Typography.Text strong>{publishedSkillName}</Typography.Text>
          </div>
        </Col>
      </Row>
    </Card>

    {hasPendingSkillChange && <Alert
      type="warning"
      showIcon
      style={{ marginBottom: 16 }}
      message={`尚未发布，资产不会切换：草稿已选择“${draftSkillName}”`}
      description={`资产页面当前仍使用“${publishedSkillName}”。请重新执行 AI 起草、确认定调版本并发布，新风格才会成为下游生效版本。`}
    />}

    <Alert
      type={state.status === "published" && !hasPendingSkillChange ? "success" : "warning"}
      showIcon style={{ marginBottom: 16 }}
      message={state.status === "published" && !hasPendingSkillChange ? `已发布第 ${state.published_revision} 版，资产设定正在读取该快照` : "当前有未发布的视觉定调草稿"}
      description="生成和上传只会新增候选版本；先为全片主视觉选择最终版本，再点击发布。发布后仍可继续修改草稿，不会误改已有下游输入。"
    />

    {!!state.source_stale_reasons?.length && <Alert
      type="error" showIcon style={{ marginBottom: 16 }}
      message="当前视觉定调输入已过期，发布前需要重新起草"
      description={state.source_stale_reasons.join("；")}
    />}

    {state.visual_bible && Object.keys(state.visual_bible).length > 0 && <Collapse
      style={{ marginBottom: 16 }}
      items={[{
        key: "visual-bible",
        label: <Space><Tag color="purple">视觉圣经</Tag><Typography.Text type="secondary">后续资产、场景与视频共同继承的光影、材质、色彩和氛围规则</Typography.Text></Space>,
        children: <Row gutter={[16, 12]}>{Object.entries(state.visual_bible || {}).map(([key, value]) => <Col xs={24} md={12} key={key}>
          <Typography.Text strong>{BIBLE_LABELS[key] || key}</Typography.Text>
          <Typography.Paragraph type="secondary" style={{ margin: "4px 0 0", whiteSpace: "pre-wrap" }}>{value}</Typography.Paragraph>
        </Col>)}</Row>,
      }]}
    />}

    {state.cards.length === 0 ? <Empty description="暂无定调卡片" /> : state.cards.map((card) => {
      const versions = card.versions || [];
      const finalVersion = versions.find((version) => version.id === card.final_version_id);
      const requestedPreview = versions.find((version) => version.id === previewVersionIds[card.id]);
      const previewVersion = requestedPreview || finalVersion || versions[versions.length - 1];
      const previewIsFinal = !!previewVersion && previewVersion.id === card.final_version_id;
      return <Card key={card.id} title={<Space wrap><Tag color={card.id === "master" ? "purple" : "blue"}>{card.title}</Tag><Typography.Text type="secondary">{card.purpose}</Typography.Text></Space>} style={{ marginBottom: 16 }}>
        <Row gutter={[18, 18]}>
          <Col xs={24} xl={12}>
            <Typography.Text strong>当前提示词（可直接修改）</Typography.Text>
            <Input.TextArea value={card.prompt || ""} onChange={(e) => patchCard(card.id, { prompt: e.target.value })} style={{ marginTop: 8, height: 200, resize: "vertical" }} placeholder="点击“AI 起草整套提示词”，或直接输入视觉提示词" />
            <Typography.Text strong style={{ display: "block", marginTop: 12 }}>客户意见</Typography.Text>
            <Input.TextArea value={card.feedback || ""} onChange={(e) => patchCard(card.id, { feedback: e.target.value })} style={{ marginTop: 8, height: 90, resize: "vertical" }} placeholder="例如：色彩再明快一些，但保持电影感；材质不要过于塑料" />
            <Space wrap style={{ marginTop: 12 }}>
              <Button icon={<EditOutlined />} loading={busy[`rewrite-${card.id}`]} disabled={busy[`generate-${card.id}`]} onClick={() => handleRewrite(card)}>{busy[`rewrite-${card.id}`] ? "正在修改提示词" : "AI 按意见修改提示词"}</Button>
              <Button type="primary" icon={<PictureOutlined />} loading={busy[`generate-${card.id}`]} disabled={busy[`rewrite-${card.id}`]} onClick={() => handleGenerate(card)}>{busy[`generate-${card.id}`] ? "候选图生成中" : "生成候选图"}</Button>
              {versions.length > 0 && (
                <Button
                  icon={<CloudUploadOutlined />}
                  loading={busy[`upload-${card.id}`]}
                  onClick={() => setUploadModeCardId((current) => current === card.id ? "" : card.id)}
                >{uploadModeCardId === card.id ? "收起上传" : "上传新版本"}</Button>
              )}
            </Space>
            {versions.length > 0 && <>
              <div style={{ marginTop: 18, marginBottom: 7 }}>
                <Typography.Text strong style={{ fontSize: 12 }}>图片版本</Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 6 }}>只有设为最终的版本才会进入发布快照</Typography.Text>
              </div>
              <div style={{ display: "flex", gap: 10, overflowX: "auto", paddingBottom: 4 }}>
                {versions.slice().reverse().map((version) => {
                  const selected = card.final_version_id === version.id;
                  const isPreviewing = previewVersion?.id === version.id;
                  return <div key={version.id} style={{ position: "relative", width: 104, flex: "0 0 104px", border: `1px solid ${selected ? "var(--color-primary)" : isPreviewing ? "#5794ff" : "var(--border-default)"}`, borderRadius: 8, padding: 5, background: "var(--bg-card)" }}>
                    <button
                      type="button"
                      title="点击在右侧大图预览"
                      onMouseDown={() => setPreviewVersionIds((current) => ({ ...current, [card.id]: version.id }))}
                      onClick={() => setPreviewVersionIds((current) => ({ ...current, [card.id]: version.id }))}
                      style={{ display: "block", width: "100%", padding: 0, border: 0, borderRadius: 5, overflow: "hidden", cursor: "pointer", background: "transparent" }}
                    >
                      <Image preview={false} src={imageUrl(version.image_path)} alt={card.title} style={{ width: "100%", aspectRatio: "16 / 9", objectFit: "cover", display: "block" }} />
                    </button>
                    <Popconfirm title={selected ? "删除当前最终版本？" : "删除这个图片版本？"} description={selected ? "删除后会自动选择最近的可用版本；没有剩余版本时定调图片将清空。" : "删除后该图片将不再出现在版本列表中。"} okText="确认删除" cancelText="取消" okButtonProps={{ danger: true }} onConfirm={() => handleDeleteVersion(card, version.id)}>
                      <Button
                        danger type="text" shape="circle" size="small"
                        aria-label="删除图片版本" title="删除图片版本" icon={<DeleteOutlined />}
                        style={{ position: "absolute", top: 8, right: 8, width: 22, minWidth: 22, height: 22, color: "#ff7875", background: "rgba(12,15,20,.82)", border: "1px solid rgba(255,120,117,.65)", boxShadow: "0 1px 5px rgba(0,0,0,.65)" }}
                      />
                    </Popconfirm>
                    <Space direction="vertical" size={4} style={{ width: "100%", marginTop: 5 }}>
                      <Button size="small" block type={selected ? "primary" : "default"} icon={selected ? <CheckCircleOutlined /> : undefined} onClick={() => handleSelect(card.id, version.id)}>{selected ? "最终版本" : "设为最终"}</Button>
                    </Space>
                  </div>;
                })}
              </div>
            </>}
          </Col>
          <Col xs={24} xl={12}>
            <Space size={8} style={{ marginBottom: 8 }}>
              <Typography.Text strong>定调图片</Typography.Text>
              {previewVersion && <Tag color={previewIsFinal ? "green" : "blue"}>{previewIsFinal ? "最终版本" : "版本预览"}</Tag>}
            </Space>
            {(versions.length === 0 || uploadModeCardId === card.id) && !busy[`generate-${card.id}`] && (
              <div style={{ height: 376, marginBottom: versions.length > 0 ? 12 : 0 }}>
                <Upload.Dragger
                  accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                  multiple={false}
                  maxCount={1}
                  showUploadList={false}
                  disabled={busy[`upload-${card.id}`]}
                  beforeUpload={(file) => handleUpload(card, file as File)}
                  style={{ height: "100%", marginTop: 0 }}
                >
                  <p className="ant-upload-drag-icon"><InboxOutlined /></p>
                  <p className="ant-upload-text">{versions.length === 0 ? "已有视觉参考图？直接拖到这里" : "点击选择，或把新版本拖到这里"}</p>
                  <p className="ant-upload-hint">支持 JPG、PNG、WEBP；无需先生成，上传后只新增候选版本，不会自动发布</p>
                </Upload.Dragger>
              </div>
            )}
            {(previewVersion || busy[`generate-${card.id}`]) && (
              <div style={{ position: "relative", minHeight: 280, border: `1px solid ${previewIsFinal ? "var(--color-primary)" : "var(--border-strong)"}`, borderRadius: 12, overflow: "hidden", background: "var(--bg-input)" }}>
                {previewVersion && <>
                <Image
                  src={imageUrl(previewVersion.image_path)}
                  alt={`${card.title} · ${previewIsFinal ? "最终版本" : "版本预览"}`}
                  width="100%"
                  style={{ display: "block", width: "100%", height: "auto" }}
                />
                <div style={{ padding: "8px 10px", display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {previewVersion.source === "upload" ? "客户上传" : "AI 生成"} · {previewVersion.created_at || ""}
                  </Typography.Text>
                  {!finalVersion && <Typography.Text type="warning" style={{ fontSize: 12 }}>请在左侧版本区选择最终版本</Typography.Text>}
                  {finalVersion && !previewIsFinal && <Typography.Text type="secondary" style={{ fontSize: 12 }}>当前仅预览，未改变最终版本</Typography.Text>}
                </div>
                </>}
                {busy[`generate-${card.id}`] && <div className="canvas-generation-stage" style={{ zIndex: 3 }}>
                  {previewVersion && <img className="canvas-generation-backdrop" src={imageUrl(previewVersion.image_path)} alt="" />}
                  <div className="canvas-generation-glass canvas-generation-glass-image">
                    <div className="canvas-generation-orbit"><PictureOutlined /></div>
                    <div className="canvas-generation-title">AI 候选图生成中...</div>
                    <div className="canvas-generation-subtitle">任务在后台持续运行 · 切换页面后返回仍会恢复</div>
                  </div>
                </div>}
              </div>
            )}
          </Col>
        </Row>
      </Card>;
    })}
  </div>;
}
