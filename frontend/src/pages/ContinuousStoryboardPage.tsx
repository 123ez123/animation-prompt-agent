import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Alert, App, Button, Card, Collapse, Empty, Input, Progress, Segmented, Select, Space, Spin, Tag, Tooltip, Typography } from "antd";
import { CheckCircleOutlined, DownloadOutlined, PictureOutlined, PlayCircleOutlined, ReloadOutlined, RobotOutlined, SaveOutlined } from "@ant-design/icons";
import {
  batchRenderContinuousStoryboard,
  compileContinuousStoryboardImagePrompts,
  compileContinuousStoryboardVideoPrompt,
  confirmContinuousStoryboardPlan,
  createContinuousStoryboardPlan,
  exportContinuousStoryboardEpisode,
  exportContinuousStoryboardGroup,
  getContinuousStoryboard,
  getJob,
  getProject,
  previewContinuousStoryboardImagePrompt,
  renderContinuousStoryboardGroup,
  saveContinuousStoryboardPlan,
  type ContinuousStoryboardGroup,
  type ContinuousStoryboardMode,
  type ContinuousStoryboardState,
} from "../api/client";
import { resolveUrl } from "../api/utils";
import { isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";
import PageHeader from "../components/layout/PageHeader";

const { TextArea } = Input;

function groupPrompt(group: ContinuousStoryboardGroup, mode: ContinuousStoryboardMode) {
  const versions = group.video_prompt_versions || [];
  const current = group.current_video_prompt_version?.[mode];
  const matching = versions.filter((item) => item.mode === mode);
  return versions.find((item) => item.id === current)?.prompt || matching[matching.length - 1]?.prompt || "";
}

function groupSheet(group: ContinuousStoryboardGroup, mode: ContinuousStoryboardMode) {
  const current = group.current_sheet_version?.[mode];
  const versions = group.sheet_versions || [];
  const matching = versions.filter((item) => item.mode === mode);
  const selected = versions.find((item) => item.id === current) || matching[matching.length - 1];
  return selected?.review_path || selected?.clean_path || "";
}

export default function ContinuousStoryboardPage() {
  const { pid } = useParams<{ pid: string }>();
  const navigate = useNavigate();
  const { message } = App.useApp();
  const [project, setProject] = useState<any>(null);
  const [state, setState] = useState<ContinuousStoryboardState | null>(null);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [planning, setPlanning] = useState(false);
  const [prompting, setPrompting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [saving, setSaving] = useState(false);
  const [activeGroupId, setActiveGroupId] = useState("");
  const [mode, setMode] = useState<ContinuousStoryboardMode>("bw");
  const [provider, setProvider] = useState("default");
  const [imagePrompt, setImagePrompt] = useState("");
  const [job, setJob] = useState<{ id: string; label: string; total?: number; stage?: string; message?: string; referenceCount?: number } | null>(null);
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, data] = await Promise.all([getProject(pid), getContinuousStoryboard(pid)]);
      setProject(proj);
      setState(data.data);
      setVersion(data.version || 0);
      setMode(data.data.active_render_mode || "bw");
      setProvider(data.data.default_provider || "default");
      setActiveGroupId((current) => current && data.data.groups.some((item) => item.group_id === current) ? current : (data.data.groups[0]?.group_id || ""));
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "读取连续分镜数据失败");
    } finally {
      setLoading(false);
    }
  }, [message, pid]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => { if (pollTimer.current) clearInterval(pollTimer.current); }, []);

  const activeGroup = useMemo(() => state?.groups.find((item) => item.group_id === activeGroupId) || null, [activeGroupId, state]);
  const totalGroups = state?.groups.length || 0;
  const renderedGroups = state?.groups.filter((group) => !!groupSheet(group, mode)).length || 0;
  const promptsReady = state?.image_prompt_status === "ready";
  const planConfirmed = state?.planning_status === "confirmed";
  const hasPartialPrompts = Boolean(state?.groups.some((group) => group.image_prompt_versions?.length));
  const activePromptReady = Boolean(
    activeGroup?.image_prompt_versions?.some((item: any) => item?.mode === mode)
  );
  const activeGroupGenerating = activeGroup?.status === "generating";

  useEffect(() => {
    if (!pid || !activeGroup) { setImagePrompt(""); return; }
    void previewContinuousStoryboardImagePrompt(pid, activeGroup.group_id, mode)
      .then((result) => setImagePrompt(result.prompt))
      .catch(() => setImagePrompt(""));
  }, [activeGroup, mode, pid]);

  const stopPolling = useCallback(() => {
    if (pollTimer.current) clearInterval(pollTimer.current);
    pollTimer.current = null;
    setJob(null);
  }, []);

  const watchJob = useCallback((id: string, label: string, total?: number) => {
    if (pollTimer.current) clearInterval(pollTimer.current);
    setJob({ id, label, total });
    const poll = async () => {
      try {
        const current = await getJob(id);
        if (current.status === "success") {
          stopPolling();
          await load();
          message.success(`${label}已完成`);
        } else if (isJobTerminal(current.status)) {
          stopPolling();
          await load();
          message.error(jobStoppedMessage(current.status, current.error, `${label}失败`));
        } else {
          setJob({
            id, label, total: current.result?.total || total,
            stage: current.result?.stage,
            message: current.result?.message,
            referenceCount: current.result?.reference_count,
          });
        }
      } catch {
        // 任务状态查询偶发失败不终止轮询。
      }
    };
    pollTimer.current = setInterval(() => void poll(), 2500);
    void poll();
  }, [load, message, stopPolling]);

  const createPlan = async () => {
    if (!pid || planning) return;
    setPlanning(true);
    try {
      const result = await createContinuousStoryboardPlan(pid);
      setState(result.data);
      setVersion(result.version);
      setActiveGroupId(result.data.groups[0]?.group_id || "");
      message.success(`已完成规划：${result.data.groups.length} 个连续分镜组`);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "连续分镜规划失败");
    } finally {
      setPlanning(false);
    }
  };

  const compileImagePrompts = async () => {
    if (!pid || prompting || !state?.groups.length) return;
    setPrompting(true);
    try {
      const result = await compileContinuousStoryboardImagePrompts(pid);
      watchJob(result.job_id, "本集宫格提示词生成", result.total);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "生成宫格提示词失败");
    } finally {
      setPrompting(false);
    }
  };

  const save = async () => {
    if (!pid || !state || saving) return;
    setSaving(true);
    try {
      const result = await saveContinuousStoryboardPlan(pid, { ...state, active_render_mode: mode, default_provider: provider }, version);
      setVersion(result.version);
      await load();
      message.success("连续分镜规划已保存");
    } catch (error: any) {
      if (error?.response?.status === 409) message.warning("规划已被修改，请刷新后重试");
      else message.error(error?.response?.data?.detail || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const confirmPlan = async () => {
    if (!pid) return;
    setConfirming(true);
    try {
      const result = await confirmContinuousStoryboardPlan(pid);
      setVersion(result.version);
      setState((previous) => previous ? { ...previous, planning_status: "confirmed" } : previous);
      message.success("分镜规划已确认，可以生成宫格提示词");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "确认规划失败");
    } finally {
      setConfirming(false);
    }
  };

  const renderGroup = async (groupId: string) => {
    if (!pid) return;
    try {
      const result = await renderContinuousStoryboardGroup(pid, groupId, mode, provider);
      patchState((draft) => {
        const target = draft.groups.find((item) => item.group_id === groupId);
        if (target) target.status = "generating";
      });
      watchJob(result.job_id, `分镜组 ${groupId} 生成`);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "提交分镜组生成失败");
    }
  };

  const renderAll = async () => {
    if (!pid || !state) return;
    try {
      const result = await batchRenderContinuousStoryboard(pid, mode, provider);
      patchState((draft) => { draft.groups.forEach((item) => { item.status = "generating"; }); });
      watchJob(result.job_id, `本集${mode === "bw" ? "黑白分镜" : "彩色关键帧"}批量生成`, result.total);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "提交批量生成失败");
    }
  };

  const compilePrompt = async () => {
    if (!pid || !activeGroup) return;
    try {
      await compileContinuousStoryboardVideoPrompt(pid, activeGroup.group_id, mode);
      await load();
      message.success("配套视频提示词已重新编译");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "编译视频提示词失败");
    }
  };

  const exportGroup = async () => {
    if (!pid || !activeGroup) return;
    try {
      const blob = await exportContinuousStoryboardGroup(pid, activeGroup.group_id, mode);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${activeGroup.group_id}-${mode}-storyboard.zip`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "导出失败，请先生成宫格和视频提示词");
    }
  };

  const exportEpisode = async () => {
    if (!pid) return;
    try {
      const blob = await exportContinuousStoryboardEpisode(pid, mode);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${pid}-${mode}-continuous-storyboard.zip`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "导出本集失败，请先完成所有分镜组");
    }
  };

  const patchState = (mutate: (draft: ContinuousStoryboardState) => void) => {
    setState((previous) => {
      if (!previous) return previous;
      const next = structuredClone(previous);
      mutate(next);
      return next;
    });
  };

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<PictureOutlined />}
        title={`${project?.name || "项目"} · 连续分镜`}
        subtitle="为单集生成 4/9/16 格连续分镜板和配套视频提示词；本页生成分镜图片，不生成视频。"
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name || "项目" }]}
        extra={<Space wrap className="production-sequence-actions">
          <Button onClick={() => navigate(`/projects/${pid}/prompts`)}>返回提示词</Button>
          <Button type={!state?.groups.length ? "primary" : "default"} icon={<RobotOutlined />} loading={planning} onClick={createPlan}>① 自动规划本集</Button>
          <Button type={state?.groups.length && !planConfirmed ? "primary" : "default"} icon={<CheckCircleOutlined />} loading={confirming} disabled={!state?.groups.length || !!job || !!state?.source_stale} onClick={confirmPlan}>② {planConfirmed ? "规划已确认" : "确认规划"}</Button>
          <Button type={planConfirmed && !promptsReady ? "primary" : "default"} icon={<RobotOutlined />} loading={prompting} disabled={!planConfirmed || !!job || !!state?.source_stale} onClick={compileImagePrompts}>③ 生成全部宫格提示词</Button>
          <Button type={planConfirmed && promptsReady ? "primary" : "default"} icon={<PlayCircleOutlined />} disabled={!planConfirmed || !state?.groups.length || !promptsReady || !!job || !!state?.source_stale} onClick={renderAll}>④ 批量生成图片</Button>
        </Space>}
      />

      {job && <Alert type="info" showIcon message={job.label} description={<Space direction="vertical" style={{ width: "100%" }}><span>{job.message || `任务 ${job.id} 正在后台运行；刷新页面后可继续从任务列表恢复状态。`}</span>{typeof job.referenceCount === "number" && <Typography.Text type="secondary">已装载 {job.referenceCount} 张有效参考图</Typography.Text>}<Progress percent={Math.max(8, Math.round((renderedGroups / Math.max(totalGroups, 1)) * 100))} status="active" /></Space>} style={{ marginBottom: 16 }} />}
      {state?.source_stale && <Alert type="warning" showIcon message="上游内容已变化" description={`${state.source_stale_reason}。建议重新规划；旧的分镜图片不会被删除。`} style={{ marginBottom: 16 }} />}
      {state?.groups.length ? <Alert className={planConfirmed && (promptsReady || hasPartialPrompts) ? "compact-success-alert" : undefined} type={!planConfirmed ? "warning" : promptsReady || hasPartialPrompts ? "success" : "info"} showIcon message={!planConfirmed ? "规划尚未确认" : "先写提示词，再生成图片"} description={!planConfirmed ? "请先查看各组镜头规划并点击“② 确认规划”。修改规划并保存后需要重新确认。" : promptsReady ? "本集宫格提示词已就绪：可在中间逐张查看，选择黑白或彩色并生成图片。" : hasPartialPrompts ? "已完成的宫格提示词可先查看并逐张出图；其余宫格可稍后继续生成。" : "点击“③ 生成全部宫格提示词”，逐张查看后再出图。"} style={{ marginBottom: 16 }} /> : null}

      {!state?.groups.length ? (
        <Card style={{ textAlign: "center", padding: 48 }}>
          <Empty description="还没有连续分镜规划。系统会依据剧本分段、导演阐述、场景锚图、资产和视频提示词，按文戏/大戏密度生成单张多宫格分镜板。">
            <Button type="primary" icon={<RobotOutlined />} loading={planning} onClick={createPlan}>自动规划本集</Button>
          </Empty>
        </Card>
      ) : (
        <div className="continuous-storyboard-workspace">
          <Card className="continuous-storyboard-nav" size="small" title={<Space><span>选择剧情段</span><Tag>{state.groups.length}</Tag></Space>}>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>AI 已按剧情节奏逐段规划；先选一段生成即可。</Typography.Paragraph>
            <Tooltip title={activeGroup ? `${activeGroup.group_id} · ${activeGroup.title}` : undefined}>
              <Select aria-label="选择连续分镜剧情段" value={activeGroupId} onChange={setActiveGroupId} style={{ width: "100%" }} optionLabelProp="label" options={state.groups.map((group) => ({ value: group.group_id, label: `${group.group_id} · ${group.title}`, title: `${group.density_mode === "action" ? "大戏" : group.density_mode === "dialogue" ? "文戏" : "常规"} · ${group.layout} · ${group.title}` }))} />
            </Tooltip>
            {activeGroup && <div style={{ marginTop: 12 }}><Tag color={activeGroup.density_mode === "action" ? "red" : activeGroup.density_mode === "dialogue" ? "blue" : "gold"}>{activeGroup.density_mode === "action" ? "大戏" : activeGroup.density_mode === "dialogue" ? "文戏" : "常规"}</Tag><Tag>{activeGroup.layout}</Tag><Tag color={activePromptReady ? "green" : "default"}>{activePromptReady ? "提示词可用" : "等待生成提示词"}</Tag><Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>AI 根据剧情节拍自动规划为 {activeGroup.panel_capacity} 格，其中包含 {activeGroup.performance_panel_count} 个表演节拍。</Typography.Paragraph></div>}
          </Card>

          {activeGroup && <Space className="continuous-storyboard-main" direction="vertical" size={16} style={{ width: "100%" }}>
            <Card className="continuous-storyboard-main-card" size="small" title={<Space wrap><Typography.Text strong>{activeGroup.group_id} · {activeGroup.title}</Typography.Text><Tag>{activeGroup.layout}</Tag></Space>} extra={<Space wrap><Segmented size="small" value={mode} onChange={(value) => setMode(value as ContinuousStoryboardMode)} options={[{ label: "黑白", value: "bw" }, { label: "彩色", value: "color" }]} /><Button type="primary" icon={<ReloadOutlined />} disabled={!!job || !planConfirmed || !activePromptReady || !!state?.source_stale} onClick={() => renderGroup(activeGroup.group_id)}>生成此宫格</Button><Tooltip title="下载宫格、视频提示词和镜头 JSON"><Button icon={<DownloadOutlined />} onClick={exportGroup}>导出</Button></Tooltip></Space>}>
              <Alert type="info" showIcon message="一组即一张宫格图" description="模型直接生成一张完整的 4/9/16 格分镜板；每一格均为 16:9。不会先生成散格再作为主要产物拼接。跨场景接续时，下一张板的首格会由上一张板末格强制回填。" style={{ marginBottom: 12 }} />
              <div className={`continuous-storyboard-sheet${activeGroupGenerating ? " continuous-storyboard-sheet--generating" : ""}`}>
                {groupSheet(activeGroup, mode) ? <img src={resolveUrl(groupSheet(activeGroup, mode), pid || "")} alt={`${activeGroup.group_id} 连续多宫格分镜板`} /> : <div className="continuous-storyboard-sheet-placeholder">待生成一张 {activeGroup.panel_capacity} 格连续分镜板</div>}
                {activeGroupGenerating && <div className="continuous-storyboard-sheet-glass" role="status" aria-live="polite"><div className="continuous-storyboard-sheet-orbit"><PictureOutlined /></div><strong>正在绘制手绘分镜板…</strong><span>任务在后台持续运行，可切换页面</span></div>}
              </div>
            </Card>

            <Card size="small" title="本张宫格的生成提示词">
              <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>这是点击“生成此宫格”时实际发送给图片模型的提示词。确认规划后可在本页查看并出图。</Typography.Paragraph>
              <TextArea aria-label="本张宫格的生成提示词" value={imagePrompt} readOnly autoSize={{ minRows: 8, maxRows: 18 }} placeholder="请先点击“生成本集宫格提示词”…" style={{ fontFamily: "inherit", lineHeight: 1.65 }} />
            </Card>

            <Collapse size="small" items={[{ key: "prompt-system", label: "宫格提示词写作系统规则", children: <TextArea aria-label="宫格提示词写作系统规则" value={state.image_prompt_system || ""} readOnly autoSize={{ minRows: 8, maxRows: 18 }} style={{ fontFamily: "inherit", lineHeight: 1.65 }} /> }]} />

            <Card size="small" title="本宫格配套视频提示词">
              <TextArea aria-label="本宫格配套视频提示词" value={groupPrompt(activeGroup, mode)} readOnly autoSize={{ minRows: 10, maxRows: 24 }} placeholder="生成该组图片后，系统会按镜头规划自动编译视频提示词。" style={{ fontFamily: "inherit", lineHeight: 1.65 }} />
            </Card>
          </Space>}

          <Space className="continuous-storyboard-aside" direction="vertical" size={16} style={{ width: "100%" }}>
            <Collapse items={[{ key: "advanced", label: "高级设置（身高与模型）", children: <Space direction="vertical" size={16} style={{ width: "100%" }}>
              <Card size="small" title="角色体量（来自资产库）" extra={<Tag>{state.character_scale_specs.length}</Tag>}>
                <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>连续分镜只读取项目全局资产数据，避免这里再维护另一份身高。</Typography.Paragraph>
                <Space direction="vertical" style={{ width: "100%" }} size={8}>
                  {state.character_scale_specs.map((spec) => <div key={spec.character_asset_id} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}><Typography.Text ellipsis title={spec.display_name}>{spec.display_name}</Typography.Text><Typography.Text strong>{spec.canonical_height_m != null ? `${Number(spec.canonical_height_m).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}m` : "未设置"}</Typography.Text></div>)}
                </Space>
                <Button onClick={() => navigate(`/projects/${pid}/assets`)} style={{ marginTop: 12 }}>前往资产库修改</Button>
              </Card>
              <Card size="small" title="图片模型">
                <Select aria-label="连续分镜图片模型" value={provider} onChange={setProvider} style={{ width: "100%" }} options={[{ value: "default", label: "跟随图片服务" }, { value: "gpt-image-2", label: "GPT Image 2" }, { value: "nano-banana", label: "Nano Banana" }]} />
                <Button icon={<SaveOutlined />} loading={saving} onClick={save} style={{ marginTop: 10 }}>保存模型设置</Button>
              </Card>
            </Space> }]} />
            <Card size="small" title="场景光影锚图" extra={<Tag>{state.scene_continuity_specs.length}</Tag>}>
              <Space direction="vertical" size={8} style={{ width: "100%" }}>
                {state.scene_continuity_specs.map((scene) => <div key={scene.scene_state_id}><Typography.Text strong style={{ fontSize: 12 }}>{scene.scene_name}</Typography.Text><Typography.Paragraph type="secondary" style={{ fontSize: 11, margin: "2px 0 0" }}>{scene.art_anchor_path ? "已绑定场景美术定调最终版" : "未绑定锚图：黑白预演可继续，彩色建议先完成美术定调"}</Typography.Paragraph></div>)}
              </Space>
            </Card>
          </Space>
        </div>
      )}
    </div>
  );
}
