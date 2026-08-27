import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert, App, Button, Card, Empty, Space, Spin, Tag, Typography } from "antd";
import { CheckCircleOutlined, EditOutlined, LoadingOutlined, RobotOutlined } from "@ant-design/icons";
import { confirmDirectorOverview, getDocument, getProject, saveDocument } from "../api/client";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { useProjectStore } from "../store/projectStore";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";

export default function DirectorStatementPage() {
  const { pid } = useParams<{ pid: string }>();
  const { message } = App.useApp();
  const openDirectingAssistant = useProjectStore((s) => s.openDirectingAssistant);
  const setAgentOpen = useProjectStore((s) => s.setAgentOpen);
  const [project, setProject] = useState<any>(null);
  const [episodeData, setEpisodeData] = useState<any>(null);
  const [docVersion, setDocVersion] = useState(0);
  const [overviewText, setOverviewText] = useState("");
  const [segDirectorMap, setSegDirectorMap] = useState<Record<string, string>>({});
  const [originalSegDirectorMap, setOriginalSegDirectorMap] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const overviewRef = useRef("");
  const segDirectorMapRef = useRef<Record<string, string>>({});
  const editRevisionRef = useRef(0);
  const saveInFlightRef = useRef(false);
  const directorTaskStatus = useProjectTaskStatus(pid, ["generate_director_statements"]);
  const lastSyncedDirectorJobRef = useRef("");

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, doc] = await Promise.all([
        getProject(pid),
        getDocument(pid, "episode"),
      ]);
      const epData = doc.data || {};
      const dirMap: Record<string, string> = {};
      for (const segment of epData?.segments || []) {
        if (segment.segment_id) dirMap[segment.segment_id] = segment.director_description || "";
      }

      setProject(proj);
      setEpisodeData(epData);
      setDocVersion(doc.version || 0);
      setOverviewText(epData?.episode?.director_overview || "");
      setSegDirectorMap(dirMap);
      setOriginalSegDirectorMap(dirMap);
      overviewRef.current = epData?.episode?.director_overview || "";
      segDirectorMapRef.current = dirMap;
      setIsDirty(false);
    } catch {
      message.error("读取导演阐述失败");
    } finally {
      setLoading(false);
    }
  }, [message, pid]);

  useEffect(() => {
    // 页面切换不能继承上一个页面残留的助手打开状态；仅由“AI 帮我写”按钮主动唤起。
    setAgentOpen(false);
    load();
  }, [load, setAgentOpen]);

  useEffect(() => {
    const job = directorTaskStatus.latestJob;
    if (!job || job.status !== "success" || lastSyncedDirectorJobRef.current === job.id) return;
    lastSyncedDirectorJobRef.current = job.id;
    void load();
  }, [directorTaskStatus.latestJob?.id, directorTaskStatus.latestJob?.status, load]);

  const handleSave = async (silent = false): Promise<boolean> => {
    if (!pid || !episodeData || saveInFlightRef.current) return false;
    const revisionAtStart = editRevisionRef.current;
    const overviewAtStart = overviewRef.current;
    const directorMapAtStart = { ...segDirectorMapRef.current };
    saveInFlightRef.current = true;
    setSaving(true);

    // 这里仍然保存到 episode 文档：导演阐述和资产共用同一份项目前期数据，
    // 但只更新导演相关字段，避免误改资产清单。
    const data = { ...episodeData };
    data.episode = { ...(data.episode || {}), director_overview: overviewAtStart };
    data.segments = (data.segments || []).map((segment: any) => {
      if (!segment.segment_id || directorMapAtStart[segment.segment_id] === undefined) return segment;
      const nextText = directorMapAtStart[segment.segment_id];
      // 用户在结果页修改过的段落不会被下一次 AI 批量生成覆盖。
      const edited = nextText !== (originalSegDirectorMap[segment.segment_id] || "");
      return {
        ...segment,
        director_description: nextText,
        director_text_edited: edited || Boolean(segment.director_text_edited),
      };
    });
    setEpisodeData(data);

    try {
      const res = await saveDocument(pid, "episode", data, docVersion);
      setDocVersion(res.version);
      setOriginalSegDirectorMap(directorMapAtStart);
      // 请求期间继续输入时，新修订不能被旧请求错误标成“已保存”；保存结束后
      // 防抖 effect 会继续提交最新 ref 中的内容。
      setIsDirty(editRevisionRef.current !== revisionAtStart);
      if (!silent) message.success("已保存");
      return true;
    } catch (error: any) {
      if (error?.response?.status === 409) message.warning("数据已被修改，请刷新后再保存");
      else message.error("保存失败");
      return false;
    } finally {
      saveInFlightRef.current = false;
      setSaving(false);
    }
  };

  const handleConfirmAndStartDirecting = async () => {
    if (!pid || !overviewRef.current.trim() || saving || confirming) return;
    if (directorTaskStatus.isRunning) return;
    if (overviewConfirmed && !isDirty) {
      openDirectingAssistant();
      return;
    }
    setConfirming(true);
    try {
      if (isDirty) {
        const saved = await handleSave(true);
        if (!saved) return;
      }
      await confirmDirectorOverview(pid);
      message.success("总导演阐述已确认，请在导演助手中选择 Skill 并开始讨论");
      await load();
      openDirectingAssistant();
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "确认总导演阐述失败");
    } finally {
      setConfirming(false);
    }
  };

  useEffect(() => {
    if (!isDirty || saving || !episodeData) return;
    const timer = window.setTimeout(() => void handleSave(true), 800);
    return () => window.clearTimeout(timer);
  }, [isDirty, saving, episodeData, overviewText, segDirectorMap, docVersion, pid]);

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  const segments = episodeData?.segments || [];
  const storedOverviewStatus = episodeData?.episode?.director_overview_status || "draft";
  const overviewStatus = isDirty && storedOverviewStatus === "confirmed" ? "needs_reconfirm" : storedOverviewStatus;
  const overviewConfirmed = overviewStatus === "confirmed";
  const directingActionBusy = confirming || directorTaskStatus.isRunning;
  const overviewStatusMeta: Record<string, { color: string; label: string }> = {
    draft: { color: "blue", label: "AI 初稿 · 待确认" },
    needs_reconfirm: { color: "orange", label: "已修改 · 待重新确认" },
    confirmed: { color: "green", label: "已确认并锁定" },
  };
  const overviewMeta = overviewStatusMeta[overviewStatus] || overviewStatusMeta.draft;

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<EditOutlined />}
        title={project?.name + " · 导演阐述"}
        subtitle={`整集表达与分段导演说明 · ${segments.length} 个分段`}
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }]}
        extra={
          <Button type="primary" icon={<CheckCircleOutlined />} onClick={() => handleSave()} loading={saving}>
            {saving ? "保存中…" : isDirty ? "立即保存 *" : "已保存"}
          </Button>
        }
      />

      {directorTaskStatus.isRunning && (
        <Alert
          type="info"
          showIcon
          icon={<LoadingOutlined spin />}
          message="正在生成分段导演阐述"
          description={directorTaskStatus.runningJob?.progress || "离开页面后任务仍会继续，返回时会自动恢复进度。"}
          style={{ marginBottom: 14 }}
        />
      )}
      {!directorTaskStatus.isRunning && directorTaskStatus.latestJob?.status === "success" && (
        <Alert type="success" showIcon message="最近一次分段导演阐述已生成" description="最新结果已自动载入下方各分段。" style={{ marginBottom: 14 }} />
      )}
      {!directorTaskStatus.isRunning && directorTaskStatus.latestJob?.status === "failed" && (
        <Alert type="error" showIcon message="最近一次分段导演阐述生成失败" description={directorTaskStatus.latestJob.error || "未知错误"} style={{ marginBottom: 14 }} />
      )}

      <Card
        title="整集导演总阐述"
        extra={
          <Space>
            <Tag color={overviewMeta.color}>{overviewMeta.label}</Tag>
            <Button
              className={`director-primary-action${directingActionBusy ? " is-running" : ""}`}
              type="primary"
              icon={directorTaskStatus.isRunning ? <LoadingOutlined spin /> : <CheckCircleOutlined />}
              loading={confirming}
              disabled={saving || directingActionBusy || !overviewText.trim()}
              onClick={() => void handleConfirmAndStartDirecting()}
            >
              {directorTaskStatus.isRunning
                ? (directorTaskStatus.runningJob?.progress || "AI 正在写分段阐述…")
                : overviewConfirmed && !isDirty
                  ? "AI 帮我写分段阐述"
                  : "确认总阐述并打开导演助手"}
            </Button>
          </Space>
        }
        style={{ marginBottom: 14, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
      >
        <ExpandableTextArea
          value={overviewText}
          onChange={(event) => {
            const value = event.target.value;
            overviewRef.current = value;
            editRevisionRef.current += 1;
            setOverviewText(value);
            setIsDirty(true);
          }}
          onBlur={() => { if (isDirty) void handleSave(true); }}
          rows={6}
          expandTitle="放大编辑导演总阐述"
          placeholder="整集导演总阐述（可编辑，保存后 AI 会按最新执行）..."
          style={{ fontSize: 14, lineHeight: 1.8 }}
        />
        <Typography.Text type="secondary" style={{ display: "block", marginTop: 8, fontSize: 12 }}>
          剧本分析会生成电影级总阐述初稿；确认当前版本后会打开导演助手，由你选择 Skill、讨论并确认生成。
        </Typography.Text>
        {episodeData?.episode?.director_overview_confirmed_at && overviewConfirmed && (
          <Typography.Text type="secondary" style={{ display: "block", marginTop: 4, fontSize: 12 }}>
            确认人：{episodeData.episode.director_overview_confirmed_by_name || "当前导演"} · 确认时间：{episodeData.episode.director_overview_confirmed_at} · 版本 V{episodeData.episode.director_overview_version || 1}
          </Typography.Text>
        )}
      </Card>

      {segments.length === 0 ? (
        <Empty description="暂无分段数据，请先完成剧本分析" style={{ marginTop: 40 }} />
      ) : (
        <>
          <Card
            size="small"
            title="分段导演阐述"
            style={{ marginBottom: 8, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
          >
            <Typography.Text type="secondary">
              AI 会先在导演助手中阅读剧本和资产、与你确认创作方向；确认后只回填每个分段的四项执行阐述，已手动编辑的分段会保留。
            </Typography.Text>
            {!overviewConfirmed && (
              <Alert type="warning" showIcon message="请先确认并锁定总导演阐述" description="总阐述是所有分段导演决定的统一上游，未确认或修改后未重新确认时，后台也会拒绝生成。" style={{ marginTop: 10 }} />
            )}
          </Card>
          {segments.map((segment: any) => (
          <Card
            key={segment.segment_id}
            size="small"
            title={
              <Space size={8}>
                <Tag color="blue">{segment.segment_id}</Tag>
                <span style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                  {segment.scene} · {segment.duration}s
                </span>
              </Space>
            }
            style={{ marginBottom: 8, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
          >
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
              <div>
                <Typography.Text strong>剧本原文</Typography.Text>
                <div style={{
                  whiteSpace: "pre-wrap", padding: 8,
                  background: "var(--bg-input)", borderRadius: "var(--radius-sm)",
                  marginTop: 4, fontSize: 13, color: "var(--text-primary)",
                  maxHeight: 150, overflow: "auto",
                  border: "1px solid var(--border-default)",
                }}>
                  {segment.original_script_text}
                </div>
              </div>
              <div>
                <Typography.Text strong>导演阐述（可编辑）</Typography.Text>
                <ExpandableTextArea
                  value={segDirectorMap[segment.segment_id] || ""}
                  onChange={(event) => {
                    const next = { ...segDirectorMapRef.current, [segment.segment_id]: event.target.value };
                    segDirectorMapRef.current = next;
                    editRevisionRef.current += 1;
                    setSegDirectorMap(next);
                    setIsDirty(true);
                  }}
                  onBlur={() => { if (isDirty) void handleSave(true); }}
                  rows={5}
                  expandTitle="放大编辑导演阐述"
                  placeholder="本段导演阐述（可编辑，保存后 AI 会按最新执行）..."
                  style={{ marginTop: 4, fontSize: 13, lineHeight: 1.8 }}
                />
              </div>
            </div>
          </Card>
          ))}
        </>
      )}
    </div>
  );
}
