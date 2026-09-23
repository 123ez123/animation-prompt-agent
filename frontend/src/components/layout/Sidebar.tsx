import { type Dispatch, type SetStateAction, useEffect, useState } from "react";
import { useNavigate, useParams, useLocation } from "react-router-dom";
import { Layout, Menu, Button, Typography, Space, Tooltip, Drawer, List, Tag, Spin, Empty, Tabs, Popconfirm, App, Badge } from "antd";
import type { MenuProps } from "antd";
import {
  PlusOutlined,
  HomeOutlined,
  FileSearchOutlined,
  EditOutlined,
  AppstoreOutlined,
  BgColorsOutlined,
  BulbOutlined,
  NodeIndexOutlined,
  SettingOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  RobotOutlined,
  UnorderedListOutlined,
  LoadingOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  ClockCircleOutlined,
  StopOutlined,
  ReloadOutlined,
  CustomerServiceOutlined,
  TeamOutlined,
  SafetyCertificateOutlined,
  LogoutOutlined,
  VideoCameraOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { listOperationLogs, listProjects, listJobs, cancelJob, reconcileJob, allowJobResubmit, getMe, logout, OperationLogItem, JobItem } from "../../api/client";
import { useProjectStore } from "../../store/projectStore";
import { ACTIVE_JOB_STATUSES } from "../../utils/jobLifecycle";

const { Sider } = Layout;

interface SidebarProps {
  collapsed: boolean;
  setCollapsed: Dispatch<SetStateAction<boolean>>;
}

const KIND_LABELS: Record<string, string> = {
  analyze: "剧本分析",
  generate_prompts: "提示词生成",
  render_storyboard: "构图渲染",
  render_video: "视频渲染",
  asset_image_generate: "资产图生成",
  asset_voice_generate: "音色生成",
  asset_batch_generate: "批量生成",
  generate_director_statements: "导演阐述生成",
  art_direction_image: "美术定调图生成",
  global_visual_direction_image: "全局视觉定调图生成",
  global_visual_direction_draft: "全局视觉定调起草",
  global_visual_direction_prompt_rewrite: "全局视觉定调改写",
  music_analyze: "音乐分析",
  music_compose_all: "全剧音乐提示词",
  music_generate: "音乐生成",
  music_generate_all: "全剧音乐生成",
  continuous_storyboard_compile_image_prompts: "连续分镜提示词",
  continuous_storyboard_render_group: "连续分镜组生成",
  continuous_storyboard_render_panel: "连续分镜单格生成",
  continuous_storyboard_batch: "连续分镜批量生成",
  video_blueprint_analyze: "视频反推分析",
  runninghub_workflow: "画布工作流生成",
};

const kindLabel = (kind: string) => KIND_LABELS[kind] || kind;
const formatTimestamp = (value: string) => {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未知时间";
  const parts = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${values.year}-${values.month}-${values.day} ${values.hour}:${values.minute}:${values.second}`;
};
const jobResultPath = (job: JobItem): string | null => {
  if (!job.project_id) return null;
  const base = `/projects/${job.project_id}`;
  if (job.kind === "analyze") return `${base}/analyze`;
  if (job.kind === "generate_director_statements") return `${base}/director`;
  if (job.kind.startsWith("global_visual_direction")) return `${base}/global-visual-direction`;
  if (job.kind.startsWith("art_direction")) return `${base}/art-direction`;
  if (job.kind.startsWith("asset_")) return `${base}/assets`;
  if (job.kind === "generate_prompts") return `${base}/prompts`;
  if (job.kind.startsWith("continuous_storyboard")) return `${base}/continuous-storyboard`;
  if (job.kind === "render_storyboard" || job.kind === "render_video" || job.kind === "runninghub_workflow") return `${base}/storyboard`;
  if (job.kind.startsWith("music_")) return `${base}/music`;
  if (job.kind === "video_blueprint_analyze") return `${base}/video-blueprint`;
  return null;
};
const STATUS_LABELS: Record<string, string> = {
  created: "已建立",
  submitting: "正在提交",
  accepted: "供应商已接收",
  polling: "供应商处理中",
  provider_succeeded: "供应商已完成",
  downloading: "正在下载",
  persisting: "正在保存",
  pending: "等待中",
  running: "运行中",
  success: "成功",
  failed: "失败",
  canceled: "已取消",
  warning: "警告",
  unknown: "状态未知",
  reconciling: "正在对账",
  recovering: "正在恢复",
  cancel_requested: "正在取消",
  resubmit_allowed: "已授权重试",
};

const statusTag = (status: string) => {
  switch (status) {
    case "running":
      return <Tag icon={<LoadingOutlined spin />} color="blue" style={{ margin: 0 }}>运行中</Tag>;
    case "success":
      return <Tag icon={<CheckCircleFilled />} color="green" style={{ margin: 0 }}>成功</Tag>;
    case "failed":
      return <Tag icon={<CloseCircleFilled />} color="red" style={{ margin: 0 }}>失败</Tag>;
    case "canceled":
      return <Tag icon={<StopOutlined />} color="orange" style={{ margin: 0 }}>已取消</Tag>;
    case "pending":
      return <Tag icon={<ClockCircleOutlined />} color="default" style={{ margin: 0 }}>等待中</Tag>;
    case "unknown":
      return <Tag color="gold" style={{ margin: 0 }}>状态未知</Tag>;
    case "reconciling":
    case "recovering":
      return <Tag icon={<LoadingOutlined spin />} color="cyan" style={{ margin: 0 }}>{status === "reconciling" ? "正在对账" : "正在恢复"}</Tag>;
    case "resubmit_allowed":
      return <Tag color="orange" style={{ margin: 0 }}>已授权重试</Tag>;
    default:
      if (ACTIVE_JOB_STATUSES.has(status)) {
        return <Tag icon={<LoadingOutlined spin />} color="blue" style={{ margin: 0 }}>{STATUS_LABELS[status] || "处理中"}</Tag>;
      }
      return <Tag color="default" style={{ margin: 0 }}>{status}</Tag>;
  }
};

export default function Sidebar({ collapsed, setCollapsed }: SidebarProps) {
  const navigate = useNavigate();
  const { pid } = useParams();
  const location = useLocation();
  const [centerOpen, setCenterOpen] = useState(false);
  const [centerTab, setCenterTab] = useState("tasks");
  const [taskScope, setTaskScope] = useState<"current" | "all">("current");
  const setAgentOpen = useProjectStore((s) => s.setAgentOpen);
  const { message } = App.useApp();
  const { data: currentUser } = useQuery({ queryKey: ["me"], queryFn: getMe, retry: false });
  const isAdmin = currentUser?.role === "admin";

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
      navigate(`/settings?tab=${tabMap[detail.tab] || "basic"}`);
      setCollapsed(false);
    };
    window.addEventListener("open-app-settings", handler);
    return () => window.removeEventListener("open-app-settings", handler);
  }, [navigate, setCollapsed]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      setCenterTab(detail.tab === "logs" ? "logs" : "tasks");
      setCenterOpen(true);
    };
    window.addEventListener("open-task-center", handler);
    return () => window.removeEventListener("open-task-center", handler);
  }, []);

  useEffect(() => {
    setTaskScope(pid ? "current" : "all");
  }, [pid]);

  const { data: projects = [] } = useQuery({
    queryKey: ["projects"],
    queryFn: listProjects,
  });
  const currentProject = pid ? projects.find((p) => p.id === pid) : null;

  const { data: activeJobs = [] } = useQuery<JobItem[]>({
    queryKey: ["active-jobs-indicator"],
    queryFn: async () => {
      return listJobs({ limit: 80, active_only: true });
    },
    // 活跃时保持及时反馈；空闲时降频，并继续依靠窗口聚焦自动刷新。
    // 这样不会让每个已打开页面在没有任务时持续高频请求后台。
    refetchInterval: (query) => {
      const list = query.state.data as JobItem[] | undefined;
      return list?.length ? 2500 : 15000;
    },
  });

  const { data: operationLogs = [], isLoading: logsLoading } = useQuery<OperationLogItem[]>({
    queryKey: ["operation-logs"],
    queryFn: () => listOperationLogs({ limit: 160 }),
    enabled: centerOpen,
    // 日志抽屉打开后持续更新；这样提交、进行中、完成/失败能按实际发生顺序出现。
    // 关闭抽屉即停止，避免在后台无意义请求。
    refetchInterval: centerOpen ? 2000 : false,
  });

  // 任务中心：打开抽屉时拉一次，有运行中/等待中的任务时每 2 秒原地刷新，全部结束后停止轮询。
  const {
    data: jobs = [],
    isLoading: jobsLoading,
    refetch: refetchJobs,
  } = useQuery<JobItem[]>({
    queryKey: ["jobs", taskScope, pid],
    queryFn: () => listJobs({ project_id: taskScope === "current" ? pid : undefined, limit: 80 }),
    enabled: centerOpen,
    refetchInterval: (query) => {
      const list = query.state.data as JobItem[] | undefined;
      return list?.some((j) => ACTIVE_JOB_STATUSES.has(j.status)) ? 2000 : false;
    },
  });

  const handleCancel = async (jobId: string) => {
    try {
      await cancelJob(jobId);
      refetchJobs();
    } catch (err: any) {
      message.error("取消失败：" + (err?.message || "未知错误"));
    }
  };

  const handleReconcile = async (jobId: string) => {
    try {
      await reconcileJob(jobId);
      message.success("已使用原供应商任务 ID 发起对账，不会重新提交付费任务");
      refetchJobs();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || "无法安全对账");
    }
  };

  const handleAllowResubmit = async (jobId: string) => {
    try {
      await allowJobResubmit(jobId);
      message.warning("已解除重复提交保护；本操作没有调用供应商。请回到原生成入口再次提交");
      refetchJobs();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || "无法授权重新提交");
    }
  };

  const runningCount = jobs.filter((j) => ACTIVE_JOB_STATUSES.has(j.status)).length;
  const successCount = jobs.filter((j) => j.status === "success").length;
  const failedCount = jobs.filter((j) => j.status === "failed").length;

  // Determine active menu key
  const currentPage = pid
    ? location.pathname.split("/").pop() || "analyze"
    : "home";

  const items: MenuProps["items"] = [];

  if (pid) {
    items.push(
      {
        key: "analyze",
        icon: <FileSearchOutlined style={{ color: currentPage === "analyze" ? undefined : "var(--color-primary)" }} />,
        label: <span className="workflow-nav-label"><b>01</b>剧本分析</span>,
        onClick: () => navigate(`/projects/${pid}/analyze`),
      },
      {
        key: "director",
        icon: <EditOutlined style={{ color: currentPage === "director" ? undefined : "var(--color-location)" }} />,
        label: <span className="workflow-nav-label"><b>02</b>导演阐述</span>,
        onClick: () => navigate(`/projects/${pid}/director`),
      },
      {
        key: "global-visual-direction",
        icon: <BgColorsOutlined style={{ color: currentPage === "global-visual-direction" ? undefined : "#c084fc" }} />,
        label: <span className="workflow-nav-label"><b>03</b>全局视觉定调</span>,
        onClick: () => navigate(`/projects/${pid}/global-visual-direction`),
      },
      {
        key: "assets",
        icon: <AppstoreOutlined style={{ color: currentPage === "assets" ? undefined : "var(--color-character)" }} />,
        label: <span className="workflow-nav-label"><b>04</b>资产设定</span>,
        onClick: () => navigate(`/projects/${pid}/assets`),
      },
      {
        key: "art-direction",
        icon: <BgColorsOutlined style={{ color: currentPage === "art-direction" ? undefined : "var(--color-warning)" }} />,
        label: <span className="workflow-nav-label"><b>05</b>美术定调</span>,
        onClick: () => navigate(`/projects/${pid}/art-direction`),
      },
      {
        key: "prompts",
        icon: <BulbOutlined style={{ color: currentPage === "prompts" ? undefined : "var(--color-warning)" }} />,
        label: <span className="workflow-nav-label"><b>06</b>提示词生成</span>,
        onClick: () => navigate(`/projects/${pid}/prompts`),
      },
      {
        key: "continuous-storyboard",
        icon: <NodeIndexOutlined style={{ color: currentPage === "continuous-storyboard" ? undefined : "#38bdf8" }} />,
        label: <span className="workflow-nav-label" title="可选分支：生成多宫格分镜图片，不是进入无限画布的前置步骤"><b>07A</b>连续分镜</span>,
        onClick: () => navigate(`/projects/${pid}/continuous-storyboard`),
      },
      {
        key: "storyboard",
        icon: <NodeIndexOutlined style={{ color: currentPage === "storyboard" ? undefined : "var(--color-prop)" }} />,
        label: <span className="workflow-nav-label" title="主线制作区：编排节点并生成图片、视频"><b>07B</b>无限画布</span>,
        onClick: () => navigate(`/projects/${pid}/storyboard`),
      },
      {
        key: "music",
        icon: <CustomerServiceOutlined style={{ color: currentPage === "music" ? undefined : "#c084fc" }} />,
        label: <span className="workflow-nav-label"><b>辅助</b>AI 音乐</span>,
        onClick: () => navigate(`/projects/${pid}/music`),
      },
      {
        key: "video-blueprint",
        icon: <VideoCameraOutlined style={{ color: currentPage === "video-blueprint" ? undefined : "#38bdf8" }} />,
        label: <span className="workflow-nav-label"><b>参考</b>视频反推</span>,
        onClick: () => navigate(`/projects/${pid}/video-blueprint`),
      },
    );
  }

  const sidebarBg = "var(--bg-sidebar)";

  const tasksContent = jobsLoading ? (
    <Spin style={{ display: "block", margin: "48px auto" }} />
  ) : jobs.length === 0 ? (
    <Empty description="暂无任务，去提交一个吧" />
  ) : (
    <>
      <Space size={4} style={{ marginBottom: 8 }}>
        {pid && <Button size="small" type={taskScope === "current" ? "primary" : "text"} onClick={() => setTaskScope("current")}>当前项目</Button>}
        <Button size="small" type={taskScope === "all" ? "primary" : "text"} onClick={() => setTaskScope("all")}>全部项目</Button>
      </Space>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", margin: "4px 0 12px" }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          运行中 {runningCount} · 成功 {successCount} · 失败 {failedCount}
        </Typography.Text>
        <Button size="small" type="text" icon={<ReloadOutlined />} onClick={() => refetchJobs()}>
          刷新
        </Button>
      </div>
      <List
        dataSource={jobs}
        renderItem={(job) => {
          const active = ACTIVE_JOB_STATUSES.has(job.status);
          const ambiguous = job.status === "unknown";
          const resultPath = jobResultPath(job);
          const projectLabel = projects.find((project) => project.id === job.project_id)?.name || job.project_id;
          const returnAction = resultPath ? (
            <Button
              key="result"
              size="small"
              type="link"
              onClick={() => {
                setCenterOpen(false);
                navigate(resultPath);
              }}
            >
              {job.status === "success" ? "查看结果" : "返回入口"}
            </Button>
          ) : null;
          const jobActions = ambiguous
            ? [
                ...(returnAction ? [returnAction] : []),
                <Button key="reconcile" size="small" type="link" onClick={() => handleReconcile(job.id)}>使用原任务 ID 对账</Button>,
                <Popconfirm
                  key="resubmit"
                  title="确认允许重新提交？"
                  description="仅当原任务无法对账时使用；下一次生成可能产生重复费用。本确认本身不会调用供应商。"
                  onConfirm={() => handleAllowResubmit(job.id)}
                  okText="确认承担风险"
                  cancelText="返回"
                >
                  <Button size="small" danger type="link">允许重新提交</Button>
                </Popconfirm>,
              ]
            : active && job.status !== "cancel_requested"
              ? [
                  ...(returnAction ? [returnAction] : []),
                  <Popconfirm
                    key="cancel"
                    title={job.provider_task_id ? "供应商已经接单，仍要记录停止意图？" : "取消这个任务？"}
                    description={job.provider_task_id ? "任务可能已经计费，平台无法承诺供应商取消或退款；系统会保留任务号并继续对账。" : "尚未确认供应商接单，平台将停止本地任务。"}
                    onConfirm={() => handleCancel(job.id)}
                    okText="取消任务"
                    cancelText="返回"
                  >
                    <Button size="small" danger type="text" icon={<StopOutlined />}>
                      取消
                    </Button>
                  </Popconfirm>,
                ]
              : returnAction ? [returnAction] : [];
          return (
            <List.Item className="task-center-item">
              <div className="task-center-item-main">
                <Space wrap size={6} className="task-center-title-row">
                  {statusTag(job.status)}
                  <Typography.Text strong>{kindLabel(job.kind)}</Typography.Text>
                </Space>
                {job.progress && active && (
                  <Typography.Paragraph type="secondary" style={{ margin: "6px 0 0", fontSize: 12 }}>
                    {job.progress}
                  </Typography.Paragraph>
                )}
                {job.error && job.status === "failed" && (
                  <Typography.Paragraph type="danger" style={{ margin: "6px 0 0", fontSize: 12, wordBreak: "break-all" }}>
                    {job.error}
                  </Typography.Paragraph>
                )}
                <div className="task-center-meta">
                  <time className="task-center-time" dateTime={job.created_at}>{formatTimestamp(job.created_at)}</time>
                  {projectLabel && <span className="task-center-project" title={projectLabel}>· {projectLabel}</span>}
                </div>
                {(job.provider || job.provider_task_id) && (
                  <Typography.Paragraph type="secondary" style={{ margin: "3px 0 0", fontSize: 11, wordBreak: "break-all" }}>
                    {job.provider ? `供应商 ${job.provider}` : ""}
                    {job.provider_task_id ? `${job.provider ? " · " : ""}任务号 ${job.provider_task_id}` : ""}
                    {job.reconcile_attempts ? ` · 已对账 ${job.reconcile_attempts} 次` : ""}
                  </Typography.Paragraph>
                )}
                {jobActions.length > 0 && <div className="task-center-actions">{jobActions}</div>}
              </div>
            </List.Item>
          );
        }}
      />
    </>
  );

  const logsContent = logsLoading ? (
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
                  <Tag color={color} style={{ margin: 0 }}>{STATUS_LABELS[log.status] || log.status}</Tag>
                  <Typography.Text strong>{log.message || log.action}</Typography.Text>
                </Space>
              }
              description={
                <Space direction="vertical" size={4} style={{ width: "100%" }}>
                  <div className="task-center-meta">
                    <time className="task-center-time" dateTime={log.created_at}>{formatTimestamp(log.created_at)}</time>
                    <Typography.Text type="secondary" className="task-center-meta-detail">
                      · {log.actor_name || "系统"} · {log.action}{log.project_id ? ` · ${log.project_id}` : ""}
                    </Typography.Text>
                  </div>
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
  );

  return (
    <Sider
      className="app-sidebar"
      collapsible
      collapsed={collapsed}
      onCollapse={setCollapsed}
      trigger={null}
      width={232}
      collapsedWidth={64}
      style={{
        background: sidebarBg,
        borderRight: "1px solid var(--border-default)",
        overflow: "hidden",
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
                color: "var(--color-primary)",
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
                  color: "var(--text-primary)",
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
                  aria-label="收起侧栏"
                  icon={<MenuFoldOutlined />}
                  onClick={() => setCollapsed(true)}
                  style={{
                    color: "var(--color-primary)",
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
        <Space direction="vertical" size={6} style={{ width: "100%" }}>
          <Tooltip title="项目主页" placement="right">
            <Button
              className="sidebar-home-primary"
              aria-label="项目主页"
              icon={<HomeOutlined />}
              type="primary"
              onClick={() => navigate("/")}
              block
              style={{
                width: collapsed ? 44 : "100%",
                height: collapsed ? 44 : 42,
                justifyContent: collapsed ? "center" : "flex-start",
                fontSize: 14,
                fontWeight: 650,
              }}
            >{collapsed ? null : "项目主页"}</Button>
          </Tooltip>
          <Tooltip title="新建项目" placement="right">
            <Button
              aria-label="新建项目"
              type="text"
              icon={<PlusOutlined />}
              onClick={() => navigate("/projects/new")}
              block
              style={{ width: collapsed ? 40 : "100%", height: 34, justifyContent: collapsed ? "center" : "flex-start", color: "var(--text-primary)", fontWeight: 500 }}
            >{collapsed ? null : "新建项目"}</Button>
          </Tooltip>
        </Space>
      </div>

      {/* ── Navigation menu ── */}
      {pid && !collapsed && <div className="workflow-nav-heading">制作流程</div>}
      <Menu
        mode="inline"
        theme="dark"
        selectedKeys={[currentPage]}
        items={items}
        style={{
          background: "transparent",
          borderRight: "none",
          flex: "1 1 auto",
          minHeight: 0,
          overflow: "auto",
        }}
      />

      {/* ── Bottom tools: 任务中心和设置属于排障/配置，高频但不打断主流程。 ── */}
      <div
        style={{
          marginTop: "auto",
          padding: collapsed ? "10px 8px 12px" : "12px 14px 14px",
          borderTop: "1px solid var(--border-strong)",
          background: "rgba(10, 14, 21, 0.42)",
          boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.03)",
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
                  color: "var(--color-primary)",
                  justifyContent: collapsed ? "center" : "flex-start",
                }}
              >
                {collapsed ? null : "助手"}
              </Button>
            </Tooltip>
          )}
          <Tooltip title="任务中心" placement="right">
            <Button
              type="text"
              block
              aria-label="任务中心"
              icon={<Badge count={activeJobs.length} size="small" offset={[6, -4]}><UnorderedListOutlined /></Badge>}
              onClick={() => { setCenterTab("tasks"); setCenterOpen(true); }}
              style={{
                color: "var(--color-primary)",
                justifyContent: collapsed ? "center" : "flex-start",
              }}
            >
              {collapsed ? null : "任务"}
            </Button>
          </Tooltip>
          {isAdmin && <Tooltip title="用户管理" placement="right">
            <Button type="text" block aria-label="用户管理" icon={<TeamOutlined />} onClick={() => navigate("/users")} style={{ color: "var(--color-primary)", justifyContent: collapsed ? "center" : "flex-start" }}>
              {collapsed ? null : "用户"}
            </Button>
          </Tooltip>}
          {isAdmin && <Tooltip title="系统管理" placement="right">
            <Button type="text" block aria-label="系统管理" icon={<SafetyCertificateOutlined />} onClick={() => navigate("/admin/system")} style={{ color: "var(--color-primary)", justifyContent: collapsed ? "center" : "flex-start" }}>
              {collapsed ? null : "系统"}
            </Button>
          </Tooltip>}
          {isAdmin && <Tooltip title="设置" placement="right">
            <Button
              type="text"
              block
              aria-label="设置"
              icon={<SettingOutlined />}
              onClick={() => navigate("/settings")}
              style={{
                color: "var(--color-primary)",
                justifyContent: collapsed ? "center" : "flex-start",
              }}
            >
              {collapsed ? null : "设置"}
            </Button>
          </Tooltip>}
          <Tooltip title="退出登录" placement="right">
            <Button type="text" block aria-label="退出登录" icon={<LogoutOutlined />} onClick={async () => { await logout(); window.location.assign("/"); }} style={{ color: "var(--text-secondary)", justifyContent: collapsed ? "center" : "flex-start" }}>
              {collapsed ? null : "退出"}
            </Button>
          </Tooltip>
        </Space>
      </div>

      <Drawer
        className="studio-drawer"
        title={
          <Space>
            <UnorderedListOutlined />
            任务中心
          </Space>
        }
        open={centerOpen}
        onClose={() => setCenterOpen(false)}
        width="min(560px, 96vw)"
        styles={{
          body: { padding: "0 18px 18px" },
        }}
      >
        <Tabs
          activeKey={centerTab}
          onChange={setCenterTab}
          items={[
            { key: "tasks", label: "任务", children: tasksContent },
            { key: "logs", label: "日志", children: logsContent },
          ]}
        />
      </Drawer>
    </Sider>
  );
}
