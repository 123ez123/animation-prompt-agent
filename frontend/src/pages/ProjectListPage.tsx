import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, Button, Typography, Popconfirm, App, Empty, Spin, Modal, Input, Drawer, List, Space, Tooltip } from "antd";
import { PlusOutlined, DeleteOutlined, EditOutlined, FolderOpenOutlined, RollbackOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listProjects,
  deleteProject,
  updateProject,
  listDeletedProjects,
  restoreProject,
  ProjectItem,
} from "../api/client";
import { resolveUrl } from "../api/utils";
import PageHeader from "../components/layout/PageHeader";

function formatDate(value: string) {
  if (!value) return "未知时间";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 10);
  return date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" });
}

export default function ProjectListPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { message } = App.useApp();
  const [renameProject, setRenameProject] = useState<ProjectItem | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  const [restoringId, setRestoringId] = useState("");

  const { data: projects = [], isLoading } = useQuery<ProjectItem[]>({
    queryKey: ["projects"],
    queryFn: listProjects,
  });

  const { data: deletedProjects = [], isLoading: trashLoading } = useQuery<ProjectItem[]>({
    queryKey: ["projects", "trash"],
    queryFn: listDeletedProjects,
    enabled: trashOpen,
  });

  const handleDelete = async (id: string) => {
    await deleteProject(id);
    message.success("已移入回收站");
    queryClient.invalidateQueries({ queryKey: ["projects"] });
    queryClient.invalidateQueries({ queryKey: ["projects", "trash"] });
    queryClient.invalidateQueries({ queryKey: ["operation-logs"] });
  };

  const handleRestore = async (id: string) => {
    setRestoringId(id);
    try {
      await restoreProject(id);
      message.success("项目已恢复");
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["projects", "trash"] });
      queryClient.invalidateQueries({ queryKey: ["operation-logs"] });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "恢复失败");
    } finally {
      setRestoringId("");
    }
  };

  const openRename = (project: ProjectItem) => {
    setRenameProject(project);
    setRenameValue(project.name);
  };

  const handleRename = async () => {
    if (!renameProject) return;
    const nextName = renameValue.trim();
    if (!nextName) {
      message.warning("项目名称不能为空");
      return;
    }
    setRenaming(true);
    try {
      await updateProject(renameProject.id, { name: nextName });
      message.success("项目已重命名");
      setRenameProject(null);
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    } catch {
      message.error("重命名失败");
    } finally {
      setRenaming(false);
    }
  };

  return (
    <div className="page-enter" style={{ maxWidth: 1080, margin: "0 auto" }}>
      <PageHeader
        icon={<FolderOpenOutlined />}
        title="我的项目"
        subtitle="选择项目继续制作"
        extra={
          <Space size={8}>
            <Tooltip title="查看已删除项目，可恢复">
              <Button icon={<DeleteOutlined />} onClick={() => setTrashOpen(true)}>
                回收站
              </Button>
            </Tooltip>
            <Button
              type="primary"
              size="large"
              icon={<PlusOutlined />}
              onClick={() => navigate("/projects/new")}
            >
              新建项目
            </Button>
          </Space>
        }
      />

      {projects.length === 0 && !isLoading && (
        <Empty
          description="还没有项目，点击上方按钮创建第一个"
          style={{ marginTop: 60 }}
        />
      )}

      {isLoading ? (
        <Spin size="large" style={{ display: "block", margin: "80px auto" }} />
      ) : (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))",
            gap: 12,
          }}
        >
          {projects.map((p) => {
            const thumbnailUrl = p.thumbnail_url ? resolveUrl(p.thumbnail_url, p.id) : "";
            return (
          <Card
            key={p.id}
            hoverable
            className="card-lift card-accent primary"
            style={{ overflow: "hidden" }}
            styles={{ body: { padding: 0 } }}
            onClick={() => navigate(`/projects/${p.id}/analyze`)}
          >
            <div
              style={{
                position: "relative",
                aspectRatio: "16 / 9",
                background: "linear-gradient(135deg, rgba(15,19,27,0.98), rgba(35,45,59,0.72))",
                borderBottom: "1px solid var(--border-default)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                overflow: "hidden",
              }}
            >
              {thumbnailUrl ? (
                <img
                  src={thumbnailUrl}
                  alt={p.name}
                  style={{ width: "100%", height: "100%", objectFit: "cover" }}
                />
              ) : (
                <FolderOpenOutlined style={{ fontSize: 28, color: "var(--text-muted)", opacity: 0.9 }} />
              )}
              {thumbnailUrl && (
                <div
                  style={{
                    position: "absolute",
                    inset: 0,
                    background: "linear-gradient(180deg, rgba(0,0,0,0.05), rgba(0,0,0,0.3))",
                  }}
                />
              )}
              <Button
                type="text"
                size="small"
                icon={<EditOutlined />}
                aria-label="重命名项目"
                onClick={(e) => {
                  e.stopPropagation();
                  openRename(p);
                }}
                style={{
                  position: "absolute",
                  top: 8,
                  right: 38,
                  background: "rgba(0,0,0,0.48)",
                  borderRadius: 6,
                  color: "#fff",
                }}
              />
              <Popconfirm
                title="确定删除此项目？"
                onConfirm={(e) => {
                  e?.stopPropagation();
                  handleDelete(p.id);
                }}
                onCancel={(e) => e?.stopPropagation()}
              >
                <Button
                  type="text"
                  danger
                  size="small"
                  icon={<DeleteOutlined />}
                  aria-label="删除项目"
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    position: "absolute",
                    top: 8,
                    right: 8,
                    background: "rgba(0,0,0,0.48)",
                    borderRadius: 6,
                    color: "#fff",
                  }}
                />
              </Popconfirm>
            </div>

            <div style={{ padding: "9px 10px 10px" }}>
              <Typography.Text
                strong
                title={p.name}
                style={{
                  display: "block",
                  fontSize: 13,
                  color: "var(--text-primary)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  marginBottom: 6,
                }}
              >
                  {p.name}
              </Typography.Text>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-start" }}>
                <Typography.Text style={{ fontSize: 11, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                  {formatDate(p.created_at)}
                </Typography.Text>
              </div>
            </div>
          </Card>
            );
          })}
        </div>
      )}

      <Modal
        title="重命名项目"
        open={!!renameProject}
        onCancel={() => setRenameProject(null)}
        onOk={handleRename}
        okText="保存"
        cancelText="取消"
        confirmLoading={renaming}
      >
        <Input
          value={renameValue}
          onChange={(e) => setRenameValue(e.target.value)}
          onPressEnter={handleRename}
          placeholder="输入新的项目名称"
          maxLength={80}
          autoFocus
        />
      </Modal>

      <Drawer
        title="回收站"
        open={trashOpen}
        onClose={() => setTrashOpen(false)}
        width={520}
      >
        {trashLoading ? (
          <Spin style={{ display: "block", margin: "48px auto" }} />
        ) : deletedProjects.length === 0 ? (
          <Empty description="没有已删除项目" />
        ) : (
          <List
            dataSource={deletedProjects}
            renderItem={(item) => (
              <List.Item
                actions={[
                  <Button
                    key="restore"
                    size="small"
                    type="primary"
                    icon={<RollbackOutlined />}
                    loading={restoringId === item.id}
                    onClick={() => handleRestore(item.id)}
                  >
                    恢复
                  </Button>,
                ]}
              >
                <List.Item.Meta
                  title={<Typography.Text strong>{item.name}</Typography.Text>}
                  description={
                    <Space direction="vertical" size={2}>
                      <Typography.Text type="secondary">模型：{item.target_model}</Typography.Text>
                      <Typography.Text type="secondary">创建：{formatDate(item.created_at)}</Typography.Text>
                      {item.deleted_at && <Typography.Text type="secondary">删除：{formatDate(item.deleted_at)}</Typography.Text>}
                    </Space>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Drawer>
    </div>
  );
}
