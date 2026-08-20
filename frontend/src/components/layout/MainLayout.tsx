import { Outlet, useParams } from "react-router-dom";
import { useState } from "react";
import { Layout } from "antd";
import Sidebar from "./Sidebar";
import AgentDrawer from "../agent/AgentDrawer";

const { Content } = Layout;

export default function MainLayout() {
  const { pid } = useParams();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sidebar collapsed={sidebarCollapsed} setCollapsed={setSidebarCollapsed} />
      <Layout>
        <Content
          className="app-workspace"
          style={{
            margin: 0,
            padding: "20px 24px 32px",
            background: "var(--bg-app)",
            minHeight: "100vh",
            overflow: "auto",
          }}
        >
          <Outlet />
        </Content>
      </Layout>
      {pid && <AgentDrawer pid={pid} />}
    </Layout>
  );
}
