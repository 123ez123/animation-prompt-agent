import { useState } from "react";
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
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { listProjects } from "../../api/client";
import SettingsModal from "./SettingsModal";

const { Sider } = Layout;

export default function Sidebar() {
  const navigate = useNavigate();
  const { pid } = useParams();
  const location = useLocation();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  const { data: projects = [] } = useQuery({
    queryKey: ["projects"],
    queryFn: listProjects,
  });

  // Determine active menu key
  const currentPage = pid
    ? location.pathname.split("/").pop() || "analyze"
    : "home";

  const items: MenuProps["items"] = [
    {
      key: "home",
      icon: <ProjectOutlined />,
      label: "项目列表",
      onClick: () => navigate("/"),
    },
    { type: "divider" as const },
  ];

  for (const p of projects) {
    items.push({
      key: p.id,
      icon: <FolderOpenOutlined />,
      label: (
        <Space size={4} style={{ maxWidth: collapsed ? 0 : 140 }}>
          <span className="status-dot active" style={{ flexShrink: 0 }} />
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {p.name}
          </span>
        </Space>
      ),
      children: [
        {
          key: `${p.id}/analyze`,
          icon: <FileTextOutlined />,
          label: "剧本分析",
          onClick: () => navigate(`/projects/${p.id}/analyze`),
        },
        {
          key: `${p.id}/assets`,
          icon: <PictureOutlined />,
          label: "资产管理",
          onClick: () => navigate(`/projects/${p.id}/assets`),
        },
        {
          key: `${p.id}/prompts`,
          icon: <FormOutlined />,
          label: "提示词生成",
          onClick: () => navigate(`/projects/${p.id}/prompts`),
        },
        {
          key: `${p.id}/storyboard`,
          icon: <PartitionOutlined />,
          label: "构图画布",
          onClick: () => navigate(`/projects/${p.id}/storyboard`),
        },
      ],
    });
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
          padding: collapsed ? "14px 0" : "14px 20px",
          display: "flex",
          alignItems: "center",
          justifyContent: collapsed ? "center" : "space-between",
          flexShrink: 0,
        }}
      >
        {collapsed ? (
          <span style={{ fontSize: 20 }}>🎬</span>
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
            <Tooltip title="设置">
              <Button
                type="text"
                size="small"
                icon={<SettingOutlined style={{ color: "#8bb4f8" }} />}
                onClick={() => setSettingsOpen(true)}
              />
            </Tooltip>
          </>
        )}
      </div>

      {/* ── New project button ── */}
      <div style={{ padding: collapsed ? "0 8px 10px" : "0 16px 14px", flexShrink: 0 }}>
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
        selectedKeys={[pid ? `${pid}/${currentPage}` : "home"]}
        defaultOpenKeys={pid ? [pid] : []}
        items={items}
        style={{
          background: "transparent",
          borderRight: "none",
          flex: 1,
          overflow: "auto",
        }}
      />

      {/* ── Bottom: collapse toggle ── */}
      <div
        style={{
          padding: "8px 0",
          borderTop: "1px solid var(--border-default)",
          display: "flex",
          justifyContent: "center",
          flexShrink: 0,
        }}
      >
        <Tooltip title={collapsed ? "展开侧栏" : "收起侧栏"} placement="right">
          <Button
            type="text"
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed(!collapsed)}
            style={{
              color: "#5c6e84",
              fontSize: 14,
            }}
          />
        </Tooltip>
      </div>

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </Sider>
  );
}
