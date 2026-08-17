import { useEffect, useRef, useState } from "react";
import { Drawer, Input, Button, Typography, message, Space, Select, Popconfirm, Alert } from "antd";
import { CopyOutlined, SendOutlined, VideoCameraOutlined, CheckCircleOutlined, LoadingOutlined } from "@ant-design/icons";
import { useProjectStore } from "../../store/projectStore";
import {
  agentChat, getChatHistory, reviewProjectText, listDirectingSkills,
  getDirectingSession, startDirectingSession, continueDirectingSession, generateDirectorStatements,
  type DirectingSession, type DirectingSkill,
} from "../../api/client";
import { useQueryClient } from "@tanstack/react-query";
import { useJobStore } from "../../store/jobStore";

interface ChatMsg {
  role: string;
  content: string;
}

export default function AgentDrawer({ pid }: { pid: string }) {
  const open = useProjectStore((s) => s.agentOpen);
  const setOpen = useProjectStore((s) => s.setAgentOpen);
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
  const listRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const activeJob = useJobStore((s) => s.active);
  const startTracking = useJobStore((s) => s.startTracking);
  const directingRunning = activeJob.kind === "generate_director_statements" && activeJob.status === "running";

  useEffect(() => {
    if (open) {
      getChatHistory(pid)
        .then(setMessages)
        .catch(() => {});
      Promise.all([getDirectingSession(pid), listDirectingSkills()])
        .then(([sessionResult, skills]) => {
          setDirectingSession(sessionResult.data?.messages ? sessionResult.data : null);
          setDirectingSkills(skills);
          setDirectingSkillId(sessionResult.data?.style_skill_id || "");
        })
        .catch(() => {});
    }
  }, [open, pid]);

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

  async function startDirecting() {
    if (directingLoading) return;
    setDirectingLoading(true);
    try {
      const res = await startDirectingSession(pid, directingSkillId, directingInput.trim());
      setDirectingSession(res.session);
      setDirectingInput("");
    } catch (error: any) {
      message.error(directingError(error), 6);
    } finally {
      setDirectingLoading(false);
    }
  }

  async function continueDirecting() {
    const text = directingInput.trim();
    if (!text || directingLoading) return;
    setDirectingLoading(true);
    try {
      const res = await continueDirectingSession(pid, text);
      setDirectingSession(res.session);
      setDirectingInput("");
    } catch (error: any) {
      message.error(directingError(error), 6);
    } finally {
      setDirectingLoading(false);
    }
  }

  async function confirmDirecting() {
    if (directingLoading || directingRunning) return;
    setDirectingLoading(true);
    try {
      const res = await generateDirectorStatements(pid);
      setDirectingSession((current) => current ? { ...current, status: "generating" } : current);
      startTracking(res.job_id, "generate_director_statements");
      message.success("已确认方向，正在生成分段导演阐述");
    } catch (error: any) {
      message.error(directingError(error), 6);
    } finally {
      setDirectingLoading(false);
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
          <div ref={listRef} style={{ flex: 1, overflow: "auto", padding: 16 }}>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, lineHeight: 1.65, marginBottom: 12 }}>
              导演会先阅读剧本和已完成的关联资产图，再提出拍摄想法与需要你确认的问题。确认前不会修改任何分段。
            </Typography.Paragraph>
            {!directingSession?.messages?.length && (
              <>
                <Select
                  value={directingSkillId}
                  onChange={setDirectingSkillId}
                  style={{ width: "100%", marginBottom: 10 }}
                  options={[{ value: "", label: "无导演 Skill（默认）" }, ...directingSkills.map((skill) => ({ value: skill.id, label: skill.name }))]}
                />
                <Input.TextArea
                  value={directingInput}
                  onChange={(event) => setDirectingInput(event.target.value)}
                  autoSize={{ minRows: 3, maxRows: 6 }}
                  placeholder="可选：先告诉导演这集最想突出的感觉或限制…"
                />
                <Button type="primary" block icon={<VideoCameraOutlined />} loading={directingLoading} onClick={startDirecting} style={{ marginTop: 10 }}>
                  让导演阅读剧本与资产
                </Button>
              </>
            )}
            {directingSession?.messages?.map((item, index) => (
              <div key={`${item.role}-${index}`} style={{ marginBottom: 12, textAlign: item.role === "user" ? "right" : "left" }}>
                <div style={{ display: "inline-block", maxWidth: "90%", padding: "10px 12px", borderRadius: 8, background: item.role === "user" ? "#3477dc" : "#1e2530", color: "#ecf0f5", whiteSpace: "pre-wrap", wordBreak: "break-word", textAlign: "left" }}>
                  {item.content}
                  {item.questions?.length ? (
                    <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,.16)", lineHeight: 1.65 }}>
                      {item.questions.map((question, questionIndex) => <div key={questionIndex}>{questionIndex + 1}. {question}</div>)}
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
            {directingRunning && (
              <Alert type="info" showIcon icon={<LoadingOutlined />} message="正在把确认的方向写成分段导演阐述" description="生成完成后，可在“导演阐述”页面逐段修改。" />
            )}
            {activeJob.kind === "generate_director_statements" && activeJob.status === "success" && (
              <Alert type="success" showIcon icon={<CheckCircleOutlined />} message="分段导演阐述已生成" description="已写入导演阐述页面；手动编辑过的段落会保留。" />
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
                <Button type="text" disabled={directingRunning} onClick={() => { setDirectingSession(null); setDirectingInput(""); }}>重新开始</Button>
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
