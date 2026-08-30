import { useEffect } from "react";
import { Alert, App, Button, Card, Col, Descriptions, Empty, Popconfirm, Row, Space, Spin, Table, Tag, Typography } from "antd";
import { CloudDownloadOutlined, DatabaseOutlined, ReloadOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { createSystemBackup, getMe, getSystemStatus, listSystemBackups, restartSystem, restoreSystemBackup, SystemBackup } from "../api/client";

const formatSize = (bytes: number) => bytes > 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;
const errorText = (error: any) => error?.response?.data?.detail || error?.message || "操作失败";

export default function AdminSystemPage() {
  const navigate = useNavigate();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, retry: false });
  const status = useQuery({ queryKey: ["admin-system-status"], queryFn: getSystemStatus, refetchInterval: 2000, retry: true });
  const backups = useQuery({ queryKey: ["admin-system-backups"], queryFn: listSystemBackups, refetchInterval: (q) => q.state.data?.task?.status === "running" ? 2000 : false });

  useEffect(() => {
    if (me.data && me.data.role !== "admin") window.location.assign("/");
  }, [me.data]);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["admin-system-status"] });
    queryClient.invalidateQueries({ queryKey: ["admin-system-backups"] });
    queryClient.invalidateQueries({ queryKey: ["operation-logs"] });
  };
  const backupMutation = useMutation({ mutationFn: createSystemBackup, onSuccess: () => { message.success("备份任务已开始"); refresh(); }, onError: (e) => message.error(errorText(e)) });
  const restartMutation = useMutation({ mutationFn: restartSystem, onSuccess: () => { message.success("重启请求已发送，正在等待平台恢复"); refresh(); }, onError: (e) => message.error(errorText(e)) });
  const restoreMutation = useMutation({ mutationFn: restoreSystemBackup, onSuccess: () => { message.success("恢复请求已发送，平台将自动重启"); refresh(); }, onError: (e) => message.error(errorText(e)) });

  if (me.isLoading) return <Spin />;
  if (me.data?.role !== "admin") return <Alert type="error" message="仅管理员可访问" />;
  const current = status.data;
  const task = backups.data?.task || current?.backup_task;
  const launcherInfo = current?.launcher?.status || {};
  const hasRunningJobs = Number(current?.running_jobs || 0) > 0;

  return <div className="page-enter workspace-page admin-system-page" style={{ width: "100%", padding: "8px 0 40px" }}>
    <div className="page-header" style={{ marginBottom: 18 }}>
      <div><Typography.Title level={2} style={{ margin: 0 }}>系统管理</Typography.Title><Typography.Text type="secondary">仅管理员可见 · 安全、备份、重启与运行反馈</Typography.Text></div>
      <Space><Button onClick={() => navigate(-1)}>返回</Button><Button icon={<ReloadOutlined />} onClick={refresh}>刷新状态</Button></Space>
    </div>

    {current?.security.auth_dev_bypass && <Alert showIcon type="warning" style={{ marginBottom: 16 }} message="当前处于开发者免登录模式" description="正式上线前必须将 AUTH_DEV_BYPASS=false，否则访问者可能直接获得管理员身份。" />}
    <Row gutter={[16, 16]}>
      <Col xs={24} lg={12}><Card title={<Space><SafetyCertificateOutlined />运行与安全</Space>}>
        <Descriptions column={1} size="small">
          <Descriptions.Item label="平台服务">{status.isError ? <Tag color="red">连接异常</Tag> : <Tag color="green">运行中</Tag>}</Descriptions.Item>
          <Descriptions.Item label="后端 PID">{current?.server_pid || "读取中"}</Descriptions.Item>
          <Descriptions.Item label="外部启动器">{current?.launcher.online ? <Tag color="green">在线</Tag> : <Tag color="orange">未连接</Tag>}</Descriptions.Item>
          <Descriptions.Item label="启动器 PID">{String(launcherInfo.launcher_pid || "—")}</Descriptions.Item>
          <Descriptions.Item label="运行中任务">{current?.running_jobs ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="登录保护">{current?.security.login_required ? "已启用" : "开发模式绕过"}</Descriptions.Item>
          <Descriptions.Item label="项目隔离">{current?.security.tenant_isolation ? "已启用" : "未启用"}</Descriptions.Item>
        </Descriptions>
        {!current?.launcher.online && <Alert type="info" showIcon style={{ marginTop: 12 }} message="网页重启尚不可用" description="请以后使用 start-platform.bat 启动，外部启动器在线后网页才能安全重启。" />}
        <Popconfirm title="确认重启平台？" description="正在使用平台的人会短暂断开；存在运行中任务时后端会拒绝重启。" onConfirm={() => restartMutation.mutate()}>
          <Button danger style={{ marginTop: 16 }} loading={restartMutation.isPending} disabled={!current?.launcher.online || hasRunningJobs}>重启平台</Button>
        </Popconfirm>
      </Card></Col>

      <Col xs={24} lg={12}><Card title={<Space><DatabaseOutlined />数据备份</Space>}>
        <Typography.Paragraph type="secondary">核心备份保存数据库和系统配置；完整备份额外保存全部项目图片、声音和视频。</Typography.Paragraph>
        {hasRunningJobs && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`有 ${current?.running_jobs} 个生成任务仍在运行`} description="为保证数据库与媒体文件属于同一时点，任务结束前暂停备份、恢复和重启。" />}
        <Space wrap><Button type="primary" disabled={hasRunningJobs} loading={backupMutation.isPending || task?.status === "running"} onClick={() => backupMutation.mutate("core")}>创建核心备份</Button><Button disabled={hasRunningJobs} loading={backupMutation.isPending || task?.status === "running"} onClick={() => backupMutation.mutate("full")}>创建完整备份</Button></Space>
        {task?.status && <Alert style={{ marginTop: 14 }} type={task.status === "failed" ? "error" : task.status === "success" ? "success" : "info"} showIcon message={String(task.progress || task.status)} description={task.error ? String(task.error) : undefined} />}
      </Card></Col>
    </Row>

    <Card title="备份记录" style={{ marginTop: 16 }}>
      <Table<SystemBackup> rowKey="id" loading={backups.isLoading} dataSource={backups.data?.items || []} locale={{ emptyText: <Empty description="还没有平台备份" /> }} pagination={{ pageSize: 8 }} scroll={{ x: 620 }} columns={[
        { title: "创建时间", dataIndex: "created_at", width: 190, render: (v) => <span className="nowrap-meta">{v ? new Date(v).toLocaleString() : "—"}</span> },
        { title: "类型", dataIndex: "mode", render: (v) => <Tag color={v === "full" ? "purple" : "blue"}>{v === "full" ? "完整" : "核心"}</Tag> },
        { title: "大小", dataIndex: "size", render: formatSize },
        { title: "操作", width: 190, render: (_, item) => <Space><Button icon={<CloudDownloadOutlined />} href={`/api/admin/system/backups/${encodeURIComponent(item.id)}/download`}>下载</Button><Popconfirm title="恢复这个备份？" description="当前数据会被替换，平台会自动重启。建议先创建最新备份。" okText="确认恢复" okButtonProps={{ danger: true }} onConfirm={() => restoreMutation.mutate(item.id)}><Button danger disabled={!current?.launcher.online || hasRunningJobs}>恢复</Button></Popconfirm></Space> },
      ]} />
    </Card>
  </div>;
}
