import { type Dispatch, type SetStateAction, useEffect, useState } from "react";
import { useNavigate, useParams, useLocation } from "react-router-dom";
import { Layout, Menu, Button, Typography, Space, Tooltip } from "antd";
import type { MenuProps } from "antd";
import {
  PlusOutlined,
  ProjectOutlined,
  FileTextOutlined,
  PictureOutlined,
  FormOutlined,
  PartitionOutlined,
  SettingOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  FolderOpenOutlined,
  SwapOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { listProjects } from "../../api/client";
import SettingsModal from "./SettingsModal";

const { Sider } = Layout;

interface SidebarProps {
  collapsed: boolean;
  setCollapsed: Dispatch<SetStateAction<boolean>>;
}

export default function Sidebar({ collapsed, setCollapsed }: SidebarProps) {
  const navigate = useNavigate();
  const { pid } = useParams();
  const location = useLocation();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsInitialTab, setSettingsInitialTab] = useState("basic");

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      const tabMap: Record<string, string> = {
        llm: "basic",
        vision: "basic",
        image: "image",
        voice: "voice",
        video: "video",
      };
      setSettingsInitialTab(tabMap[detail.tab] || "basic");
      setSettingsOpen(true);
      setCollapsed(false);
    };
    window.addEventListener("open-app-settings", handler);
    return () => window.removeEventListener("open-app-settings", handler);
  }, [setCollapsed]);

  const { data: projects = [] } = useQuery({
    queryKey: ["projects"],
    queryFn: listProjects,
  });
  const currentProject = pid ? projects.find((p) => p.id === pid) : null;

  // Determine active menu key
  const currentPage = pid
    ? location.pathname.split("/").pop() || "analyze"
    : "home";

  const items: MenuProps["items"] = [
    pid
      ? {
          key: "analyze",
          icon: <FileTextOutlined />,
          label: "剧本分析",
          onClick: () => navigate(`/projects/${pid}/analyze`),
        }
      : {
          key: "home",
          icon: <ProjectOutlined />,
          label: "项目列表",
          onClick: () => navigate("/"),
        },
  ];

  if (pid) {
    items.push(
      {
        key: "assets",
        icon: <PictureOutlined />,
        label: "前期设定",
        onClick: () => navigate(`/projects/${pid}/assets`),
      },
      {
        key: "prompts",
        icon: <FormOutlined />,
        label: "提示词生成",
        onClick: () => navigate(`/projects/${pid}/prompts`),
      },
      {
        key: "storyboard",
        icon: <PartitionOutlined />,
        label: "画布生成",
        onClick: () => navigate(`/projects/${pid}/storyboard`),
      },
    );
  }

  const sidebarBg = "#0f131b";

  return (
    <Sider
      collapsible
      collapsed={collapsed}
      onCollapse={setCollapsed}
      trigger={null}
      width={240}
      collapsedWidth={56}
      style={{
        background: sidebarBg,
        borderRight: "1px solid var(--border-default)",
        overflow: "hidden",
        display: "flex",
        flexDirection: "column",
        height: "100vh",
        position: "sticky",
        top: 0,
      }}
    >
      {/* ── Logo area ── */}
      <div
        style={{
          padding: collapsed ? "12px 0 10px" : "14px 14px 14px 20px",
          display: "flex",
          alignItems: "center",
          justifyContent: collapsed ? "center" : "space-between",
          flexShrink: 0,
        }}
      >
        {collapsed ? (
          <Tooltip title="展开侧栏" placement="right">
            <Button
              type="text"
              icon={<MenuUnfoldOutlined />}
              onClick={() => setCollapsed(false)}
              style={{
                color: "#8bb4f8",
                fontSize: 14,
              }}
            />
          </Tooltip>
        ) : (
          <>
            <Typography.Text
              strong
              style={{
                fontSize: 15,
                background: "linear-gradient(135deg, #6c9fff, #8b7cf0)",
                WebkitBackgroundClip: "text",
                WebkitTextFillColor: "transparent",
                letterSpacing: 1,
              }}
            >
              动画制作 Agent
            </Typography.Text>
            <Space size={4}>
              <Tooltip title="收起侧栏" placement="right">
                <Button
                  type="text"
                  size="small"
                  icon={<MenuFoldOutlined />}
                  onClick={() => setCollapsed(true)}
                  style={{
                    color: "#8bb4f8",
                    fontSize: 14,
                  }}
                />
              </Tooltip>
            </Space>
          </>
        )}
      </div>

      {/* ── Project switch / new project area ── */}
      <div style={{ padding: collapsed ? "0 8px 10px" : "0 16px 14px", flexShrink: 0 }}>
        {pid && !collapsed && (
          <div
            style={{
              marginBottom: 10,
              padding: "10px 12px",
              borderRadius: 8,
              background: "rgba(108,159,255,0.08)",
              border: "1px solid rgba(108,159,255,0.18)",
            }}
          >
            <Typography.Text style={{ display: "block", color: "var(--text-muted)", fontSize: 11, marginBottom: 4 }}>
              当前项目
            </Typography.Text>
            <div style={{ display: "flex", alignItems: "center", gap: 6, width: "100%", minWidth: 0 }}>
              <FolderOpenOutlined style={{ color: "#8bb4f8", flex: "0 0 auto" }} />
              <Typography.Text
                strong
                title={currentProject?.name || pid}
                style={{
                  display: "block",
                  color: "var(--text-primary)",
                  flex: "1 1 auto",
                  minWidth: 0,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {currentProject?.name || "当前项目"}
              </Typography.Text>
            </div>
          </div>
        )}

        {pid && collapsed && (
          <Tooltip title={currentProject?.name || "当前项目"} placement="right">
            <Button
              icon={<FolderOpenOutlined />}
              block
              onClick={() => setCollapsed(false)}
              style={{ marginBottom: 8 }}
            />
          </Tooltip>
        )}

        {pid && (
          collapsed ? (
            <Tooltip title="切换项目" placement="right">
              <Button
                icon={<SwapOutlined />}
                block
                onClick={() => navigate("/")}
                style={{ marginBottom: 8 }}
              />
            </Tooltip>
          ) : (
            <Button
              icon={<SwapOutlined />}
              block
              onClick={() => navigate("/")}
              style={{ marginBottom: 8 }}
            >
              切换项目
            </Button>
          )
        )}

        {collapsed ? (
          <Tooltip title="新建项目" placement="right">
            <Button
              type="primary"
              icon={<PlusOutlined />}
              block
              onClick={() => navigate("/projects/new")}
            />
          </Tooltip>
        ) : (
          <Button
            type="primary"
            icon={<PlusOutlined />}
            block
            onClick={() => navigate("/projects/new")}
          >
            新建项目
          </Button>
        )}
      </div>

      {/* ── Navigation menu ── */}
      <Menu
        mode="inline"
        theme="dark"
        selectedKeys={[currentPage]}
        items={items}
        style={{
          background: "transparent",
          borderRight: "none",
          flex: 1,
          overflow: "auto",
        }}
      />

      {/* ── Bottom tools: settings should stay visible even when there are many project items. ── */}
      <div
        style={{
          padding: collapsed ? "8px" : "10px 14px",
          borderTop: "1px solid var(--border-default)",
          flexShrink: 0,
        }}
      >
        {collapsed ? (
          <Tooltip title="设置" placement="right">
            <Button
              type="text"
              block
              icon={<SettingOutlined />}
              onClick={() => {
                setSettingsInitialTab("basic");
                setSettingsOpen(true);
              }}
              style={{ color: "#8bb4f8" }}
            />
          </Tooltip>
        ) : (
          <Button
            type="text"
            block
            icon={<SettingOutlined />}
            onClick={() => {
              setSettingsInitialTab("basic");
              setSettingsOpen(true);
            }}
            style={{
              color: "#8bb4f8",
              justifyContent: "flex-start",
            }}
          >
            设置
          </Button>
        )}
      </div>

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} initialTab={settingsInitialTab} />
    </Sider>
  );
}
