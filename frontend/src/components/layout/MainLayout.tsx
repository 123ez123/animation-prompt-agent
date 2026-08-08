import { Outlet, useParams } from "react-router-dom";
import { Layout } from "antd";
import Sidebar from "./Sidebar";
import AgentDrawer from "../agent/AgentDrawer";
import { useProjectStore } from "../../store/projectStore";

const { Content } = Layout;

export default function MainLayout() {
  const { pid } = useParams();
  const agentOpen = useProjectStore((s) => s.agentOpen);

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sidebar />
      <Layout>
        <Content
          style={{
            margin: 0,
            padding: 24,
            background: "var(--bg-app)",
            minHeight: "100vh",
            overflow: "auto",
          }}
        >
          <Outlet />
        </Content>
      </Layout>
      {/* Agent 悬浮按钮 */}
      {pid && (
        <>
          {!agentOpen && (
            <button
              className="agent-fab"
              onClick={() => useProjectStore.getState().setAgentOpen(true)}
              title="AI 助手"
            >
              🤖
            </button>
          )}
          <AgentDrawer pid={pid} />
        </>
      )}
    </Layout>
  );
}
