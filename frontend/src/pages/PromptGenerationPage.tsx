import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Typography,
  Card,
  Button,
  Tag,
  Progress,
  Alert,
  App,
  Spin,
  Space,
  Empty,
  Badge,
  Tooltip,
  Select,
  Popconfirm,
  Modal,
  Input,
  Pagination,
} from "antd";
import { RobotOutlined, CopyOutlined, CheckCircleOutlined, DeleteOutlined, LoadingOutlined, FormOutlined, ReloadOutlined, StopOutlined, PictureOutlined, NodeIndexOutlined, CommentOutlined } from "@ant-design/icons";
import {
  getProject,
  getDocument,
  saveDocument,
  generatePrompts,
  getPromptGenerationPreflight,
  type PromptGenerationPreflight,
  getPromptInputStatus,
  type PromptInputStatus,
  regeneratePrompt,
  rewriteVideoPromptByFeedback,
  deletePromptCard,
  cancelJob,
  listVideoPromptSkills,
  type VideoPromptSkill,
} from "../api/client";
import { useJobStore } from "../store/jobStore";
import { usePromptRegenStore } from "../store/promptRegenStore";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { getApiErrorMessage, showApiErrorModal } from "../utils/apiErrorModal";
import { PersistentOperationReceipt, usePersistentOperationReceipt } from "../components/common/PersistentOperationReceipt";

interface PromptItem {
  segment_id: string;
  order: number;
  prompt: string;
  scene: string;
  duration: number;
}

const PROMPT_INDEX_PAGE_SIZE = 60;

// “生成规格”是下游构图/视频读取时长、画幅、镜头数的固定契约。用户编辑时按
// End 键只会跳到当前行末，可能把补充要求插到标题和规格之间；保存时将规格行
// 归位，既保留用户文字，也避免下游把契约误读成普通正文。
function normalizeGenerationSpec(prompt: string): string {
  const lines = prompt.replace(/\r\n/g, "\n").split("\n");
  if (lines[0]?.trim() !== "生成规格") return prompt;
  const specIndex = lines.findIndex((line, index) =>
    index > 0 && /片段\s*：.+镜头数\s*：.+总时长\s*：.+画幅\s*：/u.test(line),
  );
  if (specIndex <= 1) return prompt;
  const [spec] = lines.splice(specIndex, 1);
  lines.splice(1, 0, spec);
  return lines.join("\n");
}

export default function PromptGenerationPage() {
  const { pid } = useParams<{ pid: string }>();
  const navigate = useNavigate();
  const { message } = App.useApp();
  const [project, setProject] = useState<any>(null);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [docVersion, setDocVersion] = useState(0);
  const promptsRef = useRef<PromptItem[]>([]);
  const docVersionRef = useRef(0);
  const promptRevisionRef = useRef(0);
  const saveInFlightRef = useRef(false);
  const [loading, setLoading] = useState(true);
  const [preflight, setPreflight] = useState<PromptGenerationPreflight | null>(null);
  const [inputStatus, setInputStatus] = useState<PromptInputStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [activePromptId, setActivePromptId] = useState<string | null>(null);
  const [promptIndexPage, setPromptIndexPage] = useState(1);
  const [videoPromptSkills, setVideoPromptSkills] = useState<VideoPromptSkill[]>([]);
  const [videoPromptSkillId, setVideoPromptSkillId] = useState("animation");
  const [videoPromptSkillVersion, setVideoPromptSkillVersion] = useState(0);
  const [savingVideoPromptSkill, setSavingVideoPromptSkill] = useState(false);
  const [feedbackPrompt, setFeedbackPrompt] = useState<PromptItem | null>(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRewriting, setFeedbackRewriting] = useState(false);
  const { regenerating, setRegenerating } = usePromptRegenStore();

  // The debounce callback must always save the newest text, not the render
  // snapshot that happened to schedule it.
  promptsRef.current = prompts;
  docVersionRef.current = docVersion;

  // ── Unsaved changes warning ──
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (isDirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [isDirty]);

  // 按项目和任务类型取状态，其他任务不能覆盖本页的进度。
  const trackedJob = useJobStore((s) => s.getJob(pid, "generate_prompts"));
  const startTracking = useJobStore((s) => s.startTracking);
  const refreshStatus = useJobStore((s) => s.refreshStatus);
  const updateJob = useJobStore((s) => s.updateJob);
  const taskStatus = useProjectTaskStatus(pid, ["generate_prompts"]);
  const operationReceipt = usePersistentOperationReceipt(pid, "prompts");

  const legacyJobRunning = trackedJob?.status === "pending" || trackedJob?.status === "running";
  const jobRunning = taskStatus.isRunning || legacyJobRunning;
  const progress = trackedJob?.result?.progress || 0;
  const total = trackedJob?.result?.total || 0;
  const currentSeg = trackedJob?.result?.current_segment || "";
  const jobStage = trackedJob?.result?.stage || "";
  const jobMessage = trackedJob?.result?.message || taskStatus.runningJob?.progress || "";
  const promptStageText: Record<string, string> = {
    generating: "正在读取剧本、导演阐述和资产参考，生成视频提示词",
    done: "提示词生成完成",
    canceled: "任务已取消",
    error: "任务失败",
  };

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, doc, skillDoc, skills, prerequisiteStatus, promptInputs] = await Promise.all([
        getProject(pid),
        getDocument(pid, "prompts"),
        getDocument(pid, "video_prompt_skill"),
        listVideoPromptSkills(),
        getPromptGenerationPreflight(pid).catch(() => ({ ready: false, blockers: [{ code: "preflight_unavailable", message: "无法核对生成前置条件，请刷新页面后重试", path: "analyze" }] } as PromptGenerationPreflight)),
        getPromptInputStatus(pid).catch(() => null),
      ]);
      setProject(proj);
      setPreflight(prerequisiteStatus);
      setInputStatus(promptInputs);
      const data = doc.data || { prompts: [] };
      setPrompts(data.prompts || []);
      setDocVersion(doc.version || 0);
      promptsRef.current = data.prompts || [];
      docVersionRef.current = doc.version || 0;
      setVideoPromptSkills(skills);
      setVideoPromptSkillId(skillDoc.data?.skill_id || "animation");
      setVideoPromptSkillVersion(skillDoc.version || 0);
      setIsDirty(false);
    } catch {
      setPreflight({ ready: false, blockers: [{ code: "preflight_unavailable", message: "无法核对生成前置条件，请刷新页面后重试", path: "analyze" }] });
    }
    setLoading(false);
  }, [pid]);

  useEffect(() => { load(); }, [load]);

  // 页面挂载时恢复轮询
  useEffect(() => {
    if (trackedJob?.jobId && (trackedJob.status === "pending" || trackedJob.status === "running")) {
      void refreshStatus(trackedJob.jobId);
    }
  }, [refreshStatus, trackedJob?.jobId, trackedJob?.status]);

  // 监听 job 完成
  useEffect(() => {
    if (trackedJob?.status === "success") {
      const skipped = trackedJob.result?.skipped || [];
      if (skipped.length > 0) {
        message.warning(
          `已生成 ${trackedJob.result?.count || trackedJob.result?.progress || 0} 条，${skipped.length} 段跳过: ${skipped.map((s: any) => s.segment_id).join(", ")}`,
          8,
        );
      } else {
        message.success(`已生成 ${trackedJob.result?.count || trackedJob.result?.progress || 0} 条提示词`);
      }
      load();
    } else if (trackedJob?.status === "failed") {
      if (!showApiErrorModal(trackedJob.error || "未知错误", "llm", "生成失败")) {
        message.error(`生成失败: ${trackedJob.error || "未知错误"}`);
      }
    } else if (trackedJob?.status === "canceled") {
      message.warning("已取消提示词生成任务");
    }
  }, [trackedJob?.status]);

  const handleGenerate = async () => {
    if (!pid) return;
    try {
      const currentPreflight = await getPromptGenerationPreflight(pid);
      setPreflight(currentPreflight);
      if (!currentPreflight.ready) return;
      const res = await generatePrompts(pid);
      startTracking(res.job_id, "generate_prompts", pid);
      void taskStatus.refresh();
    } catch (e: any) {
      if (!showApiErrorModal(e, "llm", "启动生成失败")) {
        message.error(getApiErrorMessage(e) || "启动生成失败");
      }
    }
  };

  const handleVideoPromptSkillChange = async (skillId: string) => {
    if (!pid || savingVideoPromptSkill) return;
    const previousId = videoPromptSkillId;
    setVideoPromptSkillId(skillId);
    setSavingVideoPromptSkill(true);
    try {
      const result = await saveDocument(pid, "video_prompt_skill", { skill_id: skillId }, videoPromptSkillVersion);
      setVideoPromptSkillVersion(result.version);
    } catch {
      setVideoPromptSkillId(previousId);
      message.error("保存视频生成 Skill 选择失败");
    } finally {
      setSavingVideoPromptSkill(false);
    }
  };

  const handleCancelGenerate = async () => {
    const jobId = taskStatus.runningJob?.id || trackedJob?.jobId;
    if (!jobId) return;
    try {
      await cancelJob(jobId);
      updateJob(jobId, {
        status: "canceled",
        result: { ...(trackedJob?.result || {}), stage: "canceled", message: "用户已取消任务" },
        error: "用户取消任务",
      });
      void taskStatus.refresh();
      message.warning("已发送取消请求");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "取消失败");
    }
  };

  const handlePromptChange = (segId: string, text: string) => {
    promptRevisionRef.current += 1;
    setPrompts((prev) =>
      prev.map((p) => (p.segment_id === segId ? { ...p, prompt: text } : p))
    );
    setIsDirty(true);
  };

  const selectedPromptId = activePromptId || prompts[0]?.segment_id || "";
  const selectedPromptIndex = useMemo(
    () => prompts.findIndex((item) => item.segment_id === selectedPromptId),
    [prompts, selectedPromptId],
  );
  const visiblePromptStart = (promptIndexPage - 1) * PROMPT_INDEX_PAGE_SIZE;
  const visiblePrompts = useMemo(
    () => prompts.slice(visiblePromptStart, visiblePromptStart + PROMPT_INDEX_PAGE_SIZE),
    [prompts, visiblePromptStart],
  );

  useEffect(() => {
    if (selectedPromptIndex < 0) return;
    const selectedPage = Math.floor(selectedPromptIndex / PROMPT_INDEX_PAGE_SIZE) + 1;
    setPromptIndexPage((current) => current === selectedPage ? current : selectedPage);
  }, [selectedPromptIndex]);

  const handleDeletePrompt = async (segmentId: string) => {
    if (!pid) return;
    try {
      const result = await deletePromptCard(pid, segmentId);
      const remaining = promptsRef.current.filter((item) => item.segment_id !== segmentId);
      promptsRef.current = remaining;
      setPrompts(remaining);
      const nextVersion = result.version || docVersionRef.current + 1;
      docVersionRef.current = nextVersion;
      setDocVersion(nextVersion);
      setActivePromptId((current) => current === segmentId ? (remaining[0]?.segment_id || "") : current);
      setIsDirty(false);
      message.success(`${segmentId} 提示词卡片已删除`);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除提示词卡片失败");
    }
  };

  const handleCopy = (segId: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(segId);
    setTimeout(() => setCopiedId(null), 1800);
  };

  const handleRegenerate = async (segId: string) => {
    if (!pid) return;
    setRegenerating(segId, true);
    try {
      const res = await regeneratePrompt(pid, segId);
      setPrompts((prev) =>
        prev.map((p) => (p.segment_id === segId ? { ...p, prompt: res.prompt } : p))
      );
      // 重新生成接口已由后端原子保存并递增 prompts 文档版本；不能再把它标成
      // 未保存，否则防抖保存会带旧 docVersion 反复触发 409 和“请刷新后重试”。
      if (typeof res.version === "number") {
        docVersionRef.current = res.version;
        setDocVersion(res.version);
      }
      setIsDirty(false);
      void getPromptInputStatus(pid).then(setInputStatus).catch(() => undefined);
      operationReceipt.recordSuccess(`${segId} 提示词已重新生成`, "新提示词已经写入并保存");
      message.success(`${segId} 已重新生成`);
    } catch (e: any) {
      operationReceipt.recordError(`${segId} 提示词重新生成失败`, getApiErrorMessage(e) || "未知错误");
      if (!showApiErrorModal(e, "llm", "重新生成失败")) {
        message.error(getApiErrorMessage(e) || "重新生成失败");
      }
    } finally {
      setRegenerating(segId, false);
    }
  };

  const openFeedbackRewrite = (item: PromptItem) => {
    setFeedbackPrompt(item);
    setFeedbackText("");
  };

  const handleRewriteByFeedback = async () => {
    if (!pid || !feedbackPrompt || !feedbackText.trim()) return;
    const currentItem = promptsRef.current.find((item) => item.segment_id === feedbackPrompt.segment_id);
    if (!currentItem?.prompt.trim()) {
      message.warning("当前分段还没有可修改的视频提示词");
      return;
    }
    setFeedbackRewriting(true);
    try {
      const result = await rewriteVideoPromptByFeedback(
        pid,
        currentItem.segment_id,
        normalizeGenerationSpec(currentItem.prompt),
        feedbackText.trim(),
      );
      const nextPrompts = promptsRef.current.map((item) =>
        item.segment_id === result.segment_id ? { ...item, prompt: result.prompt } : item,
      );
      promptsRef.current = nextPrompts;
      setPrompts(nextPrompts);
      if (typeof result.version === "number") {
        docVersionRef.current = result.version;
        setDocVersion(result.version);
      }
      setIsDirty(false);
      void getPromptInputStatus(pid).then(setInputStatus).catch(() => undefined);
      setFeedbackPrompt(null);
      setFeedbackText("");
      operationReceipt.recordSuccess(
        `${result.segment_id} 已按客户意见修改`,
        "只更新了当前分段；对白、时长与资产引用已执行保护校验",
      );
      message.success(`${result.segment_id} 提示词已按意见修改并保存`);
    } catch (error: any) {
      const detail = getApiErrorMessage(error) || "按客户意见修改提示词失败";
      operationReceipt.recordError(`${feedbackPrompt.segment_id} 客户意见修改失败`, detail);
      if (!showApiErrorModal(error, "llm", "修改提示词失败")) message.error(detail);
    } finally {
      setFeedbackRewriting(false);
    }
  };

  const handleSave = async (silent = false) => {
    if (!pid || saveInFlightRef.current) return;
    const revisionAtStart = promptRevisionRef.current;
    const normalizedPrompts = promptsRef.current.map((item) => ({
      ...item,
      prompt: normalizeGenerationSpec(item.prompt),
    }));
    saveInFlightRef.current = true;
    setSaving(true);
    try {
      const res = await saveDocument(pid, "prompts", { prompts: normalizedPrompts }, docVersionRef.current);
      promptsRef.current = normalizedPrompts;
      docVersionRef.current = res.version;
      setPrompts(normalizedPrompts);
      setDocVersion(res.version);
      setIsDirty(promptRevisionRef.current !== revisionAtStart);
      if (!silent) {
        operationReceipt.recordSuccess("视频提示词已保存", "当前所有编辑内容已经写入项目");
        message.success("已保存");
      }
    } catch (e: any) {
      if (e?.response?.status === 409) message.warning("请刷新后重试");
      else {
        operationReceipt.recordError("视频提示词保存失败", e?.response?.data?.detail || "未知错误");
        message.error("保存失败");
      }
    }
    saveInFlightRef.current = false;
    setSaving(false);
  };

  // 静默防抖保存：停止输入后才请求后端，不刷新或重新加载当前页面。
  useEffect(() => {
    if (!isDirty || saving) return;
    const timer = window.setTimeout(() => void handleSave(true), 800);
    return () => window.clearTimeout(timer);
  }, [isDirty, prompts, saving, docVersion, pid]);

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<FormOutlined />}
        title={project?.name + " · 提示词生成"}
        subtitle="AI 结合完整剧本、导演阐述和资产信息，为每段生成视频提示词"
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }]}
        extra={
          <Space>
            <Tooltip title={videoPromptSkills.find((skill) => skill.id === videoPromptSkillId)?.description || "选择视频提示词的写法"}>
              <Select
                value={videoPromptSkillId}
                onChange={handleVideoPromptSkillChange}
                loading={savingVideoPromptSkill}
                disabled={jobRunning}
                style={{ width: 190 }}
                options={videoPromptSkills.map((skill) => ({ value: skill.id, label: skill.name }))}
              />
            </Tooltip>
            <Button icon={<RobotOutlined />} onClick={handleGenerate} loading={jobRunning} disabled={jobRunning || !preflight?.ready}>
              {jobRunning ? "AI 生成中..." : "生成提示词"}
            </Button>
            {jobRunning && (
              <Button danger icon={<StopOutlined />} onClick={handleCancelGenerate}>
                取消
              </Button>
            )}
            <Button
              type="primary"
              icon={<CheckCircleOutlined />}
              onClick={() => handleSave()}
              loading={saving}
              disabled={prompts.length === 0}
              danger={isDirty}
            >
              {saving ? "保存中…" : isDirty ? "立即保存 *" : "已保存"}
            </Button>
            <Button icon={<NodeIndexOutlined />} disabled={jobRunning} onClick={() => navigate(`/projects/${pid}/storyboard`)}>
              无限画布（主线）
            </Button>
            <Button icon={<PictureOutlined />} disabled={jobRunning} onClick={() => navigate(`/projects/${pid}/continuous-storyboard`)}>
              连续分镜（可选）
            </Button>
          </Space>
        }
      />

      <PersistentOperationReceipt receipt={operationReceipt.receipt} onClose={operationReceipt.clear} />

      {preflight && !preflight.ready && !jobRunning && (
        <Alert
          type="warning"
          showIcon
          message="生成提示词前还需完成"
          description={
            <Space direction="vertical" size={6}>
              {preflight.blockers.map((blocker) => <span key={blocker.code}>{blocker.message}</span>)}
              {preflight.blockers[0]?.code !== "preflight_unavailable" && (
                <Button size="small" onClick={() => navigate(`/projects/${pid}/${preflight.blockers[0].path}`)}>
                  前往{preflight.blockers[0].path === "director" ? "导演阐述" : "剧本分析"}
                </Button>
              )}
            </Space>
          }
          style={{ marginBottom: 16 }}
        />
      )}

      {!!inputStatus?.outdated_count && !jobRunning && (
        <Alert
          type="warning"
          showIcon
          message={`${inputStatus.outdated_count} 段提示词的上游内容已变化`}
          description="导演阐述、剧本、资产或视觉定调与生成时不同。旧提示词仍可查看和编辑；进入画布制作前请核对并重新生成相关段落。"
          style={{ marginBottom: 16 }}
        />
      )}

      {/* AI running banner */}
      {jobRunning && (
        <div className="status-banner running">
          <LoadingOutlined />
          <div style={{ flex: 1 }}>
            <strong>AI 正在生成提示词</strong>
            <span> — {promptStageText[jobStage] || jobMessage || "正在准备任务..."}</span>
            <div style={{ color: "var(--text-secondary)", fontSize: 12, marginTop: 2 }}>
              {total > 0 ? `进度 ${progress}/${total}` : "正在读取分段和资产信息"}
              {currentSeg ? ` · 当前 ${currentSeg}` : ""}
              {jobMessage && ` · ${jobMessage}`}
            </div>
            <Progress
              percent={total > 0 ? Math.max(8, Math.round((progress / total) * 100)) : 18}
              status="active"
              strokeColor="var(--color-warning)"
              style={{ marginTop: 4 }}
            />
            <Typography.Text style={{ color: "var(--text-muted)", fontSize: 12 }}>
              取消后会停止写入结果；如果外部模型请求已经发出，可能需要等它返回后才完全结束。
            </Typography.Text>
          </div>
        </div>
      )}

      {!jobRunning && trackedJob?.status === "canceled" && (
        <div className="status-banner failed">
          <span>已取消提示词生成，已有内容不会被覆盖。</span>
        </div>
      )}

      {/* Success banner */}
      {!jobRunning && trackedJob?.status === "success" && prompts.length > 0 && (
        <div className="status-banner success">
          <CheckCircleOutlined />
          <span>提示词已全部生成完成（{prompts.length} 段）</span>
        </div>
      )}

      {!jobRunning && taskStatus.latestJob?.status === "success" && !trackedJob && prompts.length > 0 && (
        <div className="status-banner success">
          <CheckCircleOutlined />
          <span>最近一次提示词生成已完成，{prompts.length} 个分段的结果已保存。</span>
        </div>
      )}

      {!jobRunning && taskStatus.latestJob?.status === "failed" && !trackedJob && (
        <div className="status-banner failed">
          <span>最近一次提示词生成失败：{taskStatus.latestJob.error || "未知错误"}</span>
        </div>
      )}

      {/* Failed banner */}
      {!jobRunning && trackedJob?.status === "failed" && (
        <div className="status-banner failed">
          <span>❌ 生成失败: {trackedJob.error || "未知错误"}</span>
          {prompts.length > 0 && (
            <span style={{ color: "var(--text-secondary)", fontSize: 12 }}>
              已有 {prompts.length} 段部分结果，可继续编辑或重新生成
            </span>
          )}
        </div>
      )}

      {prompts.length === 0 && !jobRunning ? (
        <Card style={{
          textAlign: "center", padding: 40,
          border: "1px solid var(--border-default)", background: "var(--bg-card)",
        }}>
          <Empty description={preflight?.ready ? "尚未生成提示词。点击「生成提示词」开始制作。" : "请先完成上方提示的前置步骤。"}>
            <Button type="primary" icon={<RobotOutlined />} onClick={handleGenerate} loading={jobRunning} disabled={!preflight?.ready}>
              生成提示词
            </Button>
          </Empty>
        </Card>
      ) : (
        <div className="prompt-focus-layout">
          <div className="prompt-index-panel">
            <div className="prompt-index-heading">
              <span>段落</span>
              <Tag>{prompts.length} 段</Tag>
            </div>
            <div className="prompt-segment-strip">
              {visiblePrompts.map((item, visibleIndex) => {
                const idx = visiblePromptStart + visibleIndex;
                const isCurrent = jobRunning && currentSeg === item.segment_id;
                const wasJustDone = !jobRunning && trackedJob?.result?.progress && idx < trackedJob.result.progress;
                const isSelected = (activePromptId || prompts[0]?.segment_id) === item.segment_id;
                return (
                  <button
                    type="button"
                    key={item.segment_id}
                    className={`prompt-index-row${isSelected ? " selected" : ""}`}
                    onClick={() => setActivePromptId(item.segment_id)}
                    style={{
                      background: isCurrent ? "rgba(244, 184, 71, 0.08)" : undefined,
                      color: isCurrent ? "var(--text-primary)" : undefined,
                    }}
                  >
                    <Badge status={isCurrent ? "processing" : (wasJustDone ? "success" : "default")} />
                    <Tag color="blue" style={{ margin: 0 }}>{item.segment_id}</Tag>
                    <Typography.Text ellipsis title={item.scene || `第 ${idx + 1} 段`} style={{ color: "inherit", fontSize: 12 }}>
                      {item.scene || `第 ${idx + 1} 段`}
                    </Typography.Text>
                    <Typography.Text className="prompt-segment-duration">
                      {item.duration}s
                    </Typography.Text>
                  </button>
                );
              })}
            </div>
            {prompts.length > PROMPT_INDEX_PAGE_SIZE && (
              <div className="prompt-index-pagination">
                <Typography.Text type="secondary">
                  {visiblePromptStart + 1}-{Math.min(visiblePromptStart + PROMPT_INDEX_PAGE_SIZE, prompts.length)}
                </Typography.Text>
                <Pagination
                  simple
                  size="small"
                  current={promptIndexPage}
                  pageSize={PROMPT_INDEX_PAGE_SIZE}
                  total={prompts.length}
                  showSizeChanger={false}
                  onChange={setPromptIndexPage}
                />
              </div>
            )}
          </div>

          <div className="prompt-editor-column">
            {prompts.filter((item) => item.segment_id === selectedPromptId).map((item) => {
              const idx = selectedPromptIndex;
              const isCurrent = jobRunning && currentSeg === item.segment_id;
              const wasJustDone = !jobRunning && trackedJob?.result?.progress && idx < trackedJob.result.progress;
              const isCopied = copiedId === item.segment_id;

              return (
                <Card
                  id={`prompt-${item.segment_id}`}
                  key={item.segment_id}
                  size="small"
                  className="prompt-card"
                  title={
                    <Space size={8}>
                      <Badge status={isCurrent ? "processing" : (wasJustDone ? "success" : "default")} />
                      <Tag color="blue">{item.segment_id}</Tag>
                      {inputStatus?.items.find((status) => status.segment_id === item.segment_id)?.input_outdated && <Tag color="orange">来源已变化</Tag>}
                      <Tag color="gold">{item.duration}s</Tag>
                      <Typography.Text style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                        {item.scene}
                      </Typography.Text>
                      {isCurrent && <Tag color="orange">生成中...</Tag>}
                    </Space>
                  }
                  extra={
                    <Space size={4}>
                      <Tooltip title="给修改意见，让 AI 只调整当前分段">
                        <Button
                          aria-label="重新生成本段提示词"
                          size="small"
                          icon={<CommentOutlined />}
                          onClick={() => openFeedbackRewrite(item)}
                          disabled={jobRunning || !!regenerating[item.segment_id] || feedbackRewriting || !item.prompt}
                        >
                          按意见修改
                        </Button>
                      </Tooltip>
                      <Tooltip title="重新生成本段提示词">
                        <Button
                          aria-label={isCopied ? "提示词已复制" : "复制本段提示词"}
                          size="small"
                          icon={<ReloadOutlined />}
                          loading={regenerating[item.segment_id]}
                          onClick={() => handleRegenerate(item.segment_id)}
                        />
                      </Tooltip>
                      <Tooltip title={isCopied ? "已复制" : "复制提示词"}>
                        <Button
                          size="small"
                          icon={isCopied ? <CheckCircleOutlined style={{ color: "var(--color-success)" }} /> : <CopyOutlined />}
                          onClick={() => handleCopy(item.segment_id, item.prompt)}
                          disabled={!item.prompt}
                          style={isCopied ? { borderColor: "var(--color-success)", color: "var(--color-success)" } : {}}
                        />
                      </Tooltip>
                      <Popconfirm
                        title={`删除 ${item.segment_id} 提示词卡片？`}
                        description="只删除该段生成提示词并清空画布里的提示词文字，不会删除原剧本分段。"
                        okText="确认删除"
                        cancelText="取消"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => handleDeletePrompt(item.segment_id)}
                      >
                        <Tooltip title="删除提示词卡片">
                          <Button aria-label="删除本段提示词" size="small" danger icon={<DeleteOutlined />} disabled={jobRunning || !!regenerating[item.segment_id]} />
                        </Tooltip>
                      </Popconfirm>
                    </Space>
                  }
                  style={{
                    borderColor: isCurrent ? "var(--color-warning-border)" : "var(--border-default)",
                  }}
                >
                  <div className="prompt-editor-intro">
                    <div>
                      <strong>视频提示词</strong>
                      <span>修改会自动保存；右上角可重新生成或复制本段。</span>
                    </div>
                    <Tag color={isDirty ? "gold" : "green"}>{isDirty ? "有未保存修改" : "已同步"}</Tag>
                  </div>
                  <ExpandableTextArea
                    value={item.prompt}
                    onChange={(e) => handlePromptChange(item.segment_id, e.target.value)}
                    onBlur={() => { if (isDirty) void handleSave(true); }}
                    autoSize={{ minRows: 18, maxRows: 30 }}
                    expandTitle={`${item.segment_id} · 放大编辑视频提示词`}
                    style={{ fontFamily: "inherit", fontSize: 13, lineHeight: 1.7, background: "var(--bg-input)" }}
                    placeholder={isCurrent ? "正在生成..." : ""}
                  />
                </Card>
              );
            })}
          </div>
        </div>
      )}

      <Modal
        title={feedbackPrompt ? `按客户意见修改 · ${feedbackPrompt.segment_id}` : "按客户意见修改"}
        open={!!feedbackPrompt}
        onCancel={() => {
          if (!feedbackRewriting) {
            setFeedbackPrompt(null);
            setFeedbackText("");
          }
        }}
        onOk={() => void handleRewriteByFeedback()}
        okText="AI 修改提示词"
        confirmLoading={feedbackRewriting}
        okButtonProps={{ disabled: !feedbackText.trim() }}
        cancelButtonProps={{ disabled: feedbackRewriting }}
        destroyOnClose
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          只修改当前分段，不会重新生成其他段。系统会保护剧本事实、对白、总时长、资产与音色引用；镜头景别、机位、运镜和节奏可按意见调整。
        </Typography.Paragraph>
        <Input.TextArea
          value={feedbackText}
          onChange={(event) => setFeedbackText(event.target.value)}
          rows={5}
          maxLength={1200}
          showCount
          placeholder="例如：第一个镜头改成大特写，先抓住角色眼神；其他镜头、对白、时长和资产引用保持不变。"
          autoFocus
        />
      </Modal>
    </div>
  );
}
