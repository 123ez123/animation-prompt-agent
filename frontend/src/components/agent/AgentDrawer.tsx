import { useCallback, useEffect, useRef, useState } from "react";
import { Drawer, Input, Button, Typography, message, Space, Select, Popconfirm, Alert, Modal, Tag } from "antd";
import { CopyOutlined, SendOutlined, VideoCameraOutlined, CheckCircleOutlined, LoadingOutlined, EyeOutlined, BulbOutlined, QuestionCircleOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { useProjectStore } from "../../store/projectStore";
import {
  agentChat, getChatHistory, reviewProjectText, listDirectingSkills,
  getDirectingSession, startDirectingSession, continueDirectingSession, generateDirectorStatements,
  type DirectingSession, type DirectingSkill,
} from "../../api/client";
import { useQueryClient } from "@tanstack/react-query";
import { useJobStore } from "../../store/jobStore";
import { useProjectTaskStatus } from "../../hooks/useProjectTaskStatus";

interface ChatMsg {
  role: string;
  content: string;
}

export default function AgentDrawer({ pid }: { pid: string }) {
  const open = useProjectStore((s) => s.agentOpen);
  const setOpen = useProjectStore((s) => s.setAgentOpen);
  const directingAssistantRequest = useProjectStore((s) => s.directingAssistantRequest);
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeMode, setActiveMode] = useState<"chat" | "review" | "directing">("chat");
  const [reviewType, setReviewType] = useState<"director_statement" | "video_prompt">("director_statement");
  const [reviewResult, setReviewResult] = useState("");
  const [reviewLoading, setReviewLoading] = useState(false);
  const [directingSession, setDirectingSession] = useState<DirectingSession | null>(null);
  const [directingSkills, setDirectingSkills] = useState<DirectingSkill[]>([]);
  const [directingSkillId, setDirectingSkillId] = useState("");
  const [directingInput, setDirectingInput] = useState("");
  const [directingLoading, setDirectingLoading] = useState(false);
  const [directingPhase, setDirectingPhase] = useState("");
  const listRef = useRef<HTMLDivElement>(null);
  const handledDirectingRequestRef = useRef(0);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const startTracking = useJobStore((s) => s.startTracking);
  const activeJob = useJobStore((s) => s.active);
  const directingTaskStatus = useProjectTaskStatus(pid, ["generate_director_statements"]);
  const directingRunning = directingTaskStatus.isRunning || (
    activeJob.projectId === pid
    && activeJob.kind === "generate_director_statements"
    && (activeJob.status === "pending" || activeJob.status === "running")
  );

  const loadDirectingData = useCallback(async () => {
    const [sessionResult, skills] = await Promise.all([getDirectingSession(pid), listDirectingSkills()]);
    const session = sessionResult.data?.messages ? sessionResult.data : null;
    setDirectingSession(session);
    setDirectingSkills(skills);
    setDirectingSkillId(sessionResult.data?.style_skill_id || "");
    return session;
  }, [pid]);

  useEffect(() => {
    if (!open) return;
    getChatHistory(pid).then(setMessages).catch(() => {});
    void loadDirectingData().catch(() => {});
  }, [open, pid, loadDirectingData]);

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, directingSession]);

  async function send() {
    const text = input.trim();
    if (!text || loading) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", content: text }]);
    setLoading(true);
    try {
      const res = await agentChat(pid, text);
      setMessages((m) => [...m, { role: "assistant", content: res.reply }]);
      if (res.applied?.length) {
        message.success(`已应用 ${res.applied.length} 处修改，页面已刷新`);
        // 刷新所有相关数据
        queryClient.invalidateQueries({ queryKey: ["episode", pid] });
        queryClient.invalidateQueries({ queryKey: ["prompts", pid] });
        queryClient.invalidateQueries({ queryKey: ["storyboard", pid] });
      }
    } catch {
      setMessages((m) => [
        ...m,
        { role: "assistant", content: "抱歉，出了点问题，请重试。" },
      ]);
    }
    setLoading(false);
  }

  async function reviewCurrentProjectText() {
    if (reviewLoading) return;
    setReviewLoading(true);
    try {
      const res = await reviewProjectText(pid, reviewType);
      setReviewResult(res.reply);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "检查失败，请重试");
    } finally {
      setReviewLoading(false);
    }
  }

  function directingError(error: any) {
    const detail = error?.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (detail?.message) {
      const missing = Array.isArray(detail.missing_assets) && detail.missing_assets.length
        ? `\n${detail.missing_assets.join("\n")}` : "";
      return `${detail.message}${missing}`;
    }
    return "导演讨论失败，请重试";
  }

  function missingAssets(error: any): string[] {
    const items = error?.response?.data?.detail?.missing_assets;
    return Array.isArray(items) ? items : [];
  }

  async function startDirecting(
    allowMissingAssets = false,
    requestedSkillId = directingSkillId,
    requestedMessage = directingInput.trim(),
  ) {
    if (directingLoading) return;
    if (!requestedSkillId) {
      message.warning("请先选择导演 Skill，再开始导演讨论");
      return;
    }
    setDirectingLoading(true);
    setDirectingPhase(allowMissingAssets ? "正在阅读现有资产，并标记缺失参考…" : "正在阅读剧本、分段和资产参考图…");
    try {
      const res = await startDirectingSession(pid, requestedSkillId, requestedMessage, allowMissingAssets);
      setDirectingSession(res.session);
      setDirectingInput("");
    } catch (error: any) {
      const missing = missingAssets(error);
      if (missing.length && !allowMissingAssets) {
        Modal.confirm({
          title: "关联资产还不完整",
          content: <div>导演暂时看不到以下参考图：<br />{missing.map((item) => <div key={item} style={{ marginTop: 4 }}>{item}</div>)}<br /><br />你可以先补齐资产，也可以让导演基于现有参考继续给出暂定方案。</div>,
          okText: "仍然开始讨论",
          cancelText: "去检查资产",
          closable: false,
          maskClosable: false,
          onOk: () => { void startDirecting(true); },
          onCancel: () => { setOpen(false); navigate(`/projects/${pid}/assets`); },
        });
      } else {
        message.error(directingError(error), 6);
      }
    } finally {
      setDirectingLoading(false);
      setDirectingPhase("");
    }
  }

  useEffect(() => {
    if (!directingAssistantRequest || handledDirectingRequestRef.current === directingAssistantRequest) return;
    handledDirectingRequestRef.current = directingAssistantRequest;
    setOpen(true);
    setActiveMode("directing");
    setDirectingInput("");

    void (async () => {
      try {
        const session = await loadDirectingData();
        // 未完成的讨论应该继续，而不是被“AI 帮我写”按钮覆盖。
        if (session?.messages?.length) {
          message.info("已打开当前项目的导演讨论，可继续和 AI 确认分段阐述方向");
          return;
        }
        // 新会话停留在 Skill 选择页，等待用户明确选择后再启动讨论。
      } catch {
        // startDirecting 内部会展示可操作的资产缺失提示；读取失败则保留抽屉供用户重试。
      }
    })();
  }, [directingAssistantRequest, loadDirectingData, pid]);

  async function continueDirecting() {
    const text = directingInput.trim();
    if (!text || directingLoading) return;
    const previousSession = directingSession;
    setDirectingSession((current) => current ? { ...current, messages: [...current.messages, { role: "user", content: text }] } : current);
    setDirectingLoading(true);
    setDirectingPhase("正在结合你的回复重新审视剧本与资产…");
    try {
      const res = await continueDirectingSession(pid, text);
      setDirectingSession(res.session);
      setDirectingInput("");
    } catch (error: any) {
      setDirectingSession(previousSession);
      message.error(directingError(error), 6);
    } finally {
      setDirectingLoading(false);
      setDirectingPhase("");
    }
  }

  async function confirmDirecting() {
    if (directingLoading || directingRunning) return;
    setDirectingLoading(true);
    setDirectingPhase("正在把确认方向整理成每段导演阐述…");
    try {
      const res = await generateDirectorStatements(pid);
      setDirectingSession((current) => current ? { ...current, status: "generating" } : current);
      startTracking(res.job_id, "generate_director_statements", pid);
      void directingTaskStatus.refresh();
      message.success("已确认方向，正在生成分段导演阐述");
    } catch (error: any) {
      message.error(directingError(error), 6);
    } finally {
      setDirectingLoading(false);
      setDirectingPhase("");
    }
  }

  return (
    <Drawer
      title="🤖 AI 导演助手"
      placement="right"
      width={420}
      open={open}
      onClose={() => setOpen(false)}
      styles={{ body: { padding: 0, display: "flex", flexDirection: "column", height: "calc(100% - 55px)" } }}
    >
      <div style={{ padding: "10px 16px", borderBottom: "1px solid #1e293b" }}>
        <Space.Compact block>
          <Button type={activeMode === "chat" ? "primary" : "default"} onClick={() => setActiveMode("chat")}>项目修改</Button>
          <Button type={activeMode === "directing" ? "primary" : "default"} onClick={() => setActiveMode("directing")}>导演策划</Button>
          <Button type={activeMode === "review" ? "primary" : "default"} onClick={() => setActiveMode("review")}>文本检查</Button>
        </Space.Compact>
      </div>
      {activeMode === "chat" ? (
        <>
          <div ref={listRef} style={{ flex: 1, overflow: "auto", padding: "16px" }}>
            {messages.length === 0 && (
              <Typography.Text type="secondary">
                试试这些指令：
                <br />
                · "给第1段加一个特写镜头"
                <br />
                · "把第3段的情绪改成紧张悬疑"
                <br />
                · "修改总阐述，强调光影对比"
              </Typography.Text>
            )}
            {messages.map((m, i) => (
              <div key={i} style={{ marginBottom: 12, textAlign: m.role === "user" ? "right" : "left" }}>
                <div style={{ display: "inline-block", maxWidth: "85%", padding: "10px 14px", borderRadius: 12, background: m.role === "user" ? "#3477dc" : "#1e2530", color: "#ecf0f5", whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                  {m.content}
                </div>
              </div>
            ))}
          </div>
          <div style={{ padding: "12px 16px", borderTop: "1px solid #1e293b" }}>
            <Input.Search value={input} onChange={(e) => setInput(e.target.value)} onSearch={send} placeholder="输入修改指令..." enterButton={<SendOutlined />} loading={loading} />
          </div>
        </>
      ) : activeMode === "directing" ? (
        <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
          <div ref={listRef} style={{ flex: 1, minHeight: 0, overflow: "auto", padding: 16 }}>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, lineHeight: 1.65, marginBottom: 12 }}>
              导演会先阅读剧本和已完成的关联资产图，再提出拍摄想法与需要你确认的问题。确认后只会生成分段导演阐述，不会修改整集导演总阐述。
            </Typography.Paragraph>
            {directingSession?.visual_reference_count !== undefined && (
              <Alert
                type={directingSession.asset_warnings?.length ? "warning" : "info"}
                showIcon
                message={`本轮已附带 ${directingSession.visual_reference_count} 张可读取的视觉资产图`}
                description={directingSession.asset_warnings?.length ? `暂缺：${directingSession.asset_warnings.join("；")}` : "导演回复会先列出资产观察，再给出拍摄建议。"}
                style={{ marginBottom: 12 }}
              />
            )}
            {!directingSession?.messages?.length && (
              <>
                <Alert
                  type="info"
                  showIcon
                  message="请先选择导演 Skill"
                  description="Skill 决定导演分析剧本、观察资产以及提出拍摄方案的方法。选择后，再让导演阅读剧本与资产。"
                  style={{ marginBottom: 10 }}
                />
                <Select
                  value={directingSkillId || undefined}
                  onChange={setDirectingSkillId}
                  placeholder="请选择导演 Skill"
                  style={{ width: "100%", marginBottom: 10 }}
                  options={directingSkills.map((skill) => ({ value: skill.id, label: skill.name }))}
                />
                <Input.TextArea
                  value={directingInput}
                  onChange={(event) => setDirectingInput(event.target.value)}
                  autoSize={{ minRows: 9, maxRows: 14 }}
                  placeholder="可选：先告诉导演这集最想突出的感觉或限制…"
                />
                <Button type="primary" block icon={<VideoCameraOutlined />} loading={directingLoading} disabled={!directingSkillId} onClick={() => void startDirecting()} style={{ marginTop: 12, height: 42 }}>
                  让导演阅读剧本与资产
                </Button>
              </>
            )}
            {directingSession?.messages?.map((item, index) => (
              <div key={`${item.role}-${index}`} style={{ marginBottom: 12, textAlign: item.role === "user" ? "right" : "left" }}>
                <div style={{ display: "inline-block", maxWidth: "90%", padding: "10px 12px", borderRadius: 8, background: item.role === "user" ? "#3477dc" : "#1e2530", color: "#ecf0f5", whiteSpace: "pre-wrap", wordBreak: "break-word", textAlign: "left" }}>
                  <div>{item.content}</div>
                  {item.role === "assistant" && item.observations?.length ? (
                    <div style={{ marginTop: 9, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,.16)", lineHeight: 1.65 }}>
                      <Typography.Text strong style={{ color: "#b8d5ff", fontSize: 12 }}><EyeOutlined /> 资产观察</Typography.Text>
                      {item.observations.map((observation, observationIndex) => <div key={`${observation.asset_id}-${observationIndex}`} style={{ marginTop: 3 }}><Tag color="blue" style={{ marginInlineEnd: 5 }}>{observation.asset_id}</Tag>{observation.observation}</div>)}
                    </div>
                  ) : null}
                  {item.role === "assistant" && item.ideas?.length ? (
                    <div style={{ marginTop: 9, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,.16)", lineHeight: 1.65 }}>
                      <Typography.Text strong style={{ color: "#f5d27c", fontSize: 12 }}><BulbOutlined /> 导演想法</Typography.Text>
                      {item.ideas.map((idea, ideaIndex) => <div key={ideaIndex} style={{ marginTop: 3 }}>{ideaIndex + 1}. {idea}</div>)}
                    </div>
                  ) : null}
                  {item.questions?.length ? (
                    <div style={{ marginTop: 9, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,.16)", lineHeight: 1.65 }}>
                      <Typography.Text strong style={{ color: "#f5b5b5", fontSize: 12 }}><QuestionCircleOutlined /> 需要确认</Typography.Text>
                      {item.questions.map((question, questionIndex) => <div key={questionIndex} style={{ marginTop: 3 }}>{questionIndex + 1}. {question}</div>)}
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
            {directingPhase && (
              <div style={{ marginBottom: 12 }}>
                <div style={{ display: "inline-flex", gap: 8, alignItems: "center", padding: "9px 12px", borderRadius: 8, background: "#1e2530", color: "#b8d5ff", fontSize: 13 }}>
                  <LoadingOutlined /> {directingPhase}
                </div>
              </div>
            )}
            {directingRunning && (
              <Alert type="info" showIcon icon={<LoadingOutlined />} message="正在把确认的方向写成分段导演阐述" description="生成完成后，可在“导演阐述”页面逐段修改。" />
            )}
            {!directingRunning && directingTaskStatus.latestJob?.status === "success" && (
              <Alert type="success" showIcon icon={<CheckCircleOutlined />} message="分段导演阐述已生成" description="已写入导演阐述页面；手动编辑过的段落会保留。" />
            )}
            {!directingRunning && directingTaskStatus.latestJob?.status === "failed" && (
              <Alert type="error" showIcon message="分段导演阐述生成失败" description={directingTaskStatus.latestJob.error || "未知错误"} />
            )}
          </div>
          {directingSession?.messages?.length ? (
            <div style={{ padding: "12px 16px", borderTop: "1px solid #1e293b" }}>
              <Input.TextArea value={directingInput} onChange={(event) => setDirectingInput(event.target.value)} autoSize={{ minRows: 2, maxRows: 5 }} placeholder="回复导演的问题，或补充你的想法…" />
              <Space style={{ display: "flex", marginTop: 8 }}>
                <Button icon={<SendOutlined />} loading={directingLoading} onClick={continueDirecting} disabled={!directingInput.trim()}>继续讨论</Button>
                <Popconfirm title="确认当前导演方向后，系统将生成简洁的分段导演阐述。" okText="确认生成" cancelText="继续讨论" onConfirm={confirmDirecting}>
                  <Button type="primary" icon={<CheckCircleOutlined />} loading={directingRunning}>确认方向并生成</Button>
                </Popconfirm>
                <Button type="text" disabled={directingRunning} onClick={() => { setDirectingSession(null); setDirectingSkillId(""); setDirectingInput(""); }}>重新开始</Button>
              </Space>
            </div>
          ) : null}
        </div>
      ) : (
        <div style={{ flex: 1, overflow: "auto", padding: "16px" }}>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, lineHeight: 1.65 }}>
            直接读取当前项目内容。检查只返回修订建议，不会保存或覆盖项目内容。
          </Typography.Paragraph>
          <Space size={6} style={{ marginBottom: 10 }}>
            <Button size="small" type={reviewType === "director_statement" ? "primary" : "default"} onClick={() => setReviewType("director_statement")}>导演阐述</Button>
            <Button size="small" type={reviewType === "video_prompt" ? "primary" : "default"} onClick={() => setReviewType("video_prompt")}>视频提示词</Button>
          </Space>
          <Button type="primary" block loading={reviewLoading} onClick={reviewCurrentProjectText}>
            {reviewType === "video_prompt" ? "读取并检查当前项目视频提示词" : "读取并检查当前项目导演阐述"}
          </Button>
          {reviewResult && (
            <div style={{ marginTop: 14, padding: 12, background: "#1e2530", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8 }}>
                <Typography.Text strong style={{ color: "#ecf0f5" }}>修订结果</Typography.Text>
                <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => navigator.clipboard.writeText(reviewResult).then(() => message.success("已复制"))}>复制</Button>
              </div>
              <div style={{ color: "#ecf0f5", whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: 13, lineHeight: 1.7 }}>{reviewResult}</div>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
