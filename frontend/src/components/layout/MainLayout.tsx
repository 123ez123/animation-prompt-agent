import { Outlet, useParams } from "react-router-dom";
import { lazy, Suspense, useEffect, useState } from "react";
import { Layout } from "antd";
import Sidebar from "./Sidebar";

const AgentDrawer = lazy(() => import("../agent/AgentDrawer"));

const { Content } = Layout;

export default function MainLayout() {
  const { pid } = useParams();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  // 窄屏上保留图标导航，避免 232px 侧栏挤压工作区到不可读的宽度。
  useEffect(() => {
    const media = window.matchMedia("(max-width: 768px)");
    const syncSidebar = () => setSidebarCollapsed(media.matches);
    syncSidebar();
    media.addEventListener("change", syncSidebar);
    return () => media.removeEventListener("change", syncSidebar);
  }, []);

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sidebar collapsed={sidebarCollapsed} setCollapsed={setSidebarCollapsed} />
      <Layout style={{ minWidth: 0 }}>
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
      {pid && <Suspense fallback={null}><AgentDrawer pid={pid} /></Suspense>}
    </Layout>
  );
}
