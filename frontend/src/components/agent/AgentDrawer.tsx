import { useEffect, useRef, useState } from "react";
import { Drawer, Input, Button, Typography, message, Space } from "antd";
import { CopyOutlined, SendOutlined } from "@ant-design/icons";
import { useProjectStore } from "../../store/projectStore";
import { agentChat, getChatHistory, reviewProjectText } from "../../api/client";
import { useQueryClient } from "@tanstack/react-query";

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
  const [activeMode, setActiveMode] = useState<"chat" | "review">("chat");
  const [reviewType, setReviewType] = useState<"director_statement" | "video_prompt">("director_statement");
  const [reviewResult, setReviewResult] = useState("");
  const [reviewLoading, setReviewLoading] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();

  useEffect(() => {
    if (open) {
      getChatHistory(pid)
        .then(setMessages)
        .catch(() => {});
    }
  }, [open, pid]);

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages]);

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
