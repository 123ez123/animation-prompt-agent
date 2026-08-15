import { type Dispatch, type SetStateAction, useEffect, useState } from "react";
import { useNavigate, useParams, useLocation } from "react-router-dom";
import { Layout, Menu, Button, Typography, Space, Tooltip, Drawer, List, Tag, Spin, Empty } from "antd";
import type { MenuProps } from "antd";
import {
  PlusOutlined,
  HomeOutlined,
  FileTextOutlined,
  PictureOutlined,
  FormOutlined,
  PartitionOutlined,
  SettingOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  HistoryOutlined,
  RobotOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { listOperationLogs, listProjects, OperationLogItem } from "../../api/client";
import SettingsModal from "./SettingsModal";
import { useProjectStore } from "../../store/projectStore";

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
  const [logsOpen, setLogsOpen] = useState(false);
  const setAgentOpen = useProjectStore((s) => s.setAgentOpen);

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
  const { data: operationLogs = [], isLoading: logsLoading } = useQuery<OperationLogItem[]>({
    queryKey: ["operation-logs"],
    queryFn: () => listOperationLogs({ limit: 160 }),
    enabled: logsOpen,
  });

  // Determine active menu key
  const currentPage = pid
    ? location.pathname.split("/").pop() || "analyze"
    : "home";

  const items: MenuProps["items"] = [];

  if (pid) {
    items.push(
      {
        key: "analyze",
        icon: <FileTextOutlined />,
        label: "剧本分析",
        onClick: () => navigate(`/projects/${pid}/analyze`),
      },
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
      width={168}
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
            <Tooltip title={currentProject?.name || "制作台"} placement="right">
              <Typography.Text
                strong
                style={{
                  display: "block",
                  minWidth: 0,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  fontSize: 14,
                  color: "#dbeafe",
                }}
              >
                {pid ? currentProject?.name || "当前项目" : "制作台"}
              </Typography.Text>
            </Tooltip>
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

      {/* ── 高频项目动作：回项目列表 / 新建项目 ── */}
      <div style={{ padding: collapsed ? "0 8px 10px" : "0 10px 12px", flexShrink: 0 }}>
        <Space direction={collapsed ? "vertical" : "horizontal"} size={8} style={{ width: "100%", justifyContent: "center" }}>
          <Tooltip title="项目主页" placement="right">
            <Button
              aria-label="项目主页"
              icon={<HomeOutlined />}
              type={currentPage === "home" ? "primary" : "text"}
              onClick={() => navigate("/")}
              style={{
                width: collapsed ? 40 : 44,
                color: currentPage === "home" ? undefined : "#8bb4f8",
              }}
            />
          </Tooltip>
          <Tooltip title="新建项目" placement="right">
            <Button
              aria-label="新建项目"
              type="text"
              icon={<PlusOutlined />}
              onClick={() => navigate("/projects/new")}
              style={{ width: collapsed ? 40 : 44, color: "#8bb4f8" }}
            />
          </Tooltip>
        </Space>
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

      {/* ── Bottom tools: 日志和设置属于排障/配置，高频但不打断主流程。 ── */}
      <div
        style={{
          padding: collapsed ? "8px" : "10px 14px",
          borderTop: "1px solid var(--border-default)",
          flexShrink: 0,
        }}
      >
        <Space direction="vertical" size={6} style={{ width: "100%" }}>
          {pid && (
            <Tooltip title="AI 导演助手" placement="right">
              <Button
                type="text"
                block
                aria-label="AI 导演助手"
                icon={<RobotOutlined />}
                onClick={() => setAgentOpen(true)}
                style={{
                  color: "#8bb4f8",
                  justifyContent: collapsed ? "center" : "flex-start",
                }}
              >
                {collapsed ? null : "助手"}
              </Button>
            </Tooltip>
          )}
          <Tooltip title="操作日志" placement="right">
            <Button
              type="text"
              block
              aria-label="操作日志"
              icon={<HistoryOutlined />}
              onClick={() => setLogsOpen(true)}
              style={{
                color: "#8bb4f8",
                justifyContent: collapsed ? "center" : "flex-start",
              }}
            >
              {collapsed ? null : "日志"}
            </Button>
          </Tooltip>
          <Tooltip title="设置" placement="right">
            <Button
              type="text"
              block
              aria-label="设置"
              icon={<SettingOutlined />}
              onClick={() => {
                setSettingsInitialTab("basic");
                setSettingsOpen(true);
              }}
              style={{
                color: "#8bb4f8",
                justifyContent: collapsed ? "center" : "flex-start",
              }}
            >
              {collapsed ? null : "设置"}
            </Button>
          </Tooltip>
        </Space>
      </div>

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} initialTab={settingsInitialTab} />
      <Drawer
        title="操作日志"
        open={logsOpen}
        onClose={() => setLogsOpen(false)}
        width={680}
      >
        {logsLoading ? (
          <Spin style={{ display: "block", margin: "48px auto" }} />
        ) : operationLogs.length === 0 ? (
          <Empty description="暂无操作日志" />
        ) : (
          <List
            dataSource={operationLogs}
            renderItem={(log) => {
              const color = log.status === "failed" ? "red" : log.status === "warning" ? "orange" : log.status === "running" ? "blue" : "green";
              return (
                <List.Item>
                  <List.Item.Meta
                    title={
                      <Space wrap size={6}>
                        <Tag color={color} style={{ margin: 0 }}>{log.status}</Tag>
                        <Typography.Text strong>{log.message || log.action}</Typography.Text>
                      </Space>
                    }
                    description={
                      <Space direction="vertical" size={4} style={{ width: "100%" }}>
                        <Typography.Text type="secondary">
                          {new Date(log.created_at).toLocaleString()} · {log.action}
                          {log.project_id ? ` · ${log.project_id}` : ""}
                        </Typography.Text>
                        {log.detail && Object.keys(log.detail).length > 0 && (
                          <Typography.Text
                            type="secondary"
                            style={{ fontSize: 12, wordBreak: "break-all" }}
                          >
                            {JSON.stringify(log.detail)}
                          </Typography.Text>
                        )}
                      </Space>
                    }
                  />
                </List.Item>
              );
            }}
          />
        )}
      </Drawer>
    </Sider>
  );
}
