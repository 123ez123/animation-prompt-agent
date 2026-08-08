import { useEffect, useRef, useState } from "react";
import { Drawer, Input, Button, Typography, List, message } from "antd";
import { SendOutlined } from "@ant-design/icons";
import { useProjectStore } from "../../store/projectStore";
import { agentChat, getChatHistory } from "../../api/client";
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

  return (
    <Drawer
      title="🤖 AI 导演助手"
      placement="right"
      width={420}
      open={open}
      onClose={() => setOpen(false)}
      styles={{ body: { padding: 0, display: "flex", flexDirection: "column", height: "calc(100% - 55px)" } }}
    >
      <div
        ref={listRef}
        style={{ flex: 1, overflow: "auto", padding: "16px" }}
      >
        {messages.length === 0 && (
          <Typography.Text type="secondary">
            试试这些指令：
            <br />
            · "给第1段加一个特写镜头"
            <br />
            · "把第3段的情绪改成紧张悬疑"
            <br />
            · "把所有道具标记为已有资产"
            <br />
            · "修改总阐述，强调光影对比"
          </Typography.Text>
        )}
        {messages.map((m, i) => (
          <div
            key={i}
            style={{
              marginBottom: 12,
              textAlign: m.role === "user" ? "right" : "left",
            }}
          >
            <div
              style={{
                display: "inline-block",
                maxWidth: "85%",
                padding: "10px 14px",
                borderRadius: 12,
                background: m.role === "user" ? "#3477dc" : "#1e2530",
                color: "#ecf0f5",
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
              }}
            >
              {m.content}
            </div>
          </div>
        ))}
      </div>
      <div style={{ padding: "12px 16px", borderTop: "1px solid #1e293b" }}>
        <Input.Search
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onSearch={send}
          placeholder="输入你的指令..."
          enterButton={<SendOutlined />}
          loading={loading}
        />
      </div>
    </Drawer>
  );
}
