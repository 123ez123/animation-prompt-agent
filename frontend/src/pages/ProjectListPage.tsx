import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, Button, Typography, Popconfirm, App, Empty, Skeleton, Spin, Modal, Input, Drawer, List, Space, Tooltip, Select, Tag, Dropdown } from "antd";
import type { MenuProps } from "antd";
import { PlusOutlined, DeleteOutlined, DownOutlined, EditOutlined, FolderAddOutlined, FolderOpenOutlined, FolderOutlined, MoreOutlined, RollbackOutlined, SearchOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listProjects,
  listProjectFolders,
  createProjectFolder,
  deleteProjectFolder,
  deleteProject,
  updateProject,
  listDeletedProjects,
  restoreProject,
  ProjectItem,
  ProjectFolder,
} from "../api/client";
import { canvasPreviewUrl, resolveUrl } from "../api/utils";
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
  const [searchText, setSearchText] = useState("");
  const [sortMode, setSortMode] = useState<"newest" | "oldest" | "name">("newest");
  const [selectedFolderId, setSelectedFolderId] = useState("all");
  const [folderOpen, setFolderOpen] = useState(false);
  const [folderName, setFolderName] = useState("");
  const [creatingFolder, setCreatingFolder] = useState(false);
  const [folderManageOpen, setFolderManageOpen] = useState(false);
  const [deletingFolderId, setDeletingFolderId] = useState("");

  const { data: projects = [], isLoading } = useQuery<ProjectItem[]>({
    queryKey: ["projects"],
    queryFn: listProjects,
  });

  const { data: folders = [] } = useQuery<ProjectFolder[]>({
    queryKey: ["project-folders"],
    queryFn: listProjectFolders,
  });

  const { data: deletedProjects = [], isLoading: trashLoading } = useQuery<ProjectItem[]>({
    queryKey: ["projects", "trash"],
    queryFn: listDeletedProjects,
    enabled: trashOpen,
  });

  const visibleProjects = useMemo(() => {
    const keyword = searchText.trim().toLowerCase();
    const folderFiltered = projects.filter((project) => {
      if (selectedFolderId === "all") return true;
      if (selectedFolderId === "unfiled") return !project.folder_id;
      return project.folder_id === selectedFolderId;
    });
    const filtered = keyword
      ? folderFiltered.filter((project) =>
          [project.name, project.visual_style, project.target_model]
            .join(" ")
            .toLowerCase()
            .includes(keyword),
        )
      : folderFiltered;

    return [...filtered].sort((a, b) => {
      if (sortMode === "name") return a.name.localeCompare(b.name, "zh-CN");
      const timeA = new Date(a.created_at).getTime() || 0;
      const timeB = new Date(b.created_at).getTime() || 0;
      return sortMode === "oldest" ? timeA - timeB : timeB - timeA;
    });
  }, [projects, searchText, selectedFolderId, sortMode]);

  const projectCountByFolder = useMemo(() => {
    const map: Record<string, number> = { all: projects.length, unfiled: 0 };
    for (const folder of folders) map[folder.id] = 0;
    for (const project of projects) {
      const folderId = project.folder_id || "unfiled";
      map[folderId] = (map[folderId] || 0) + 1;
    }
    return map;
  }, [folders, projects]);

  const inlineFolders = useMemo(() => {
    const maxInlineFolders = 5;
    const baseFolders = folders.slice(0, maxInlineFolders);
    const selectedFolder = folders.find((folder) => folder.id === selectedFolderId);
    if (!selectedFolder || baseFolders.some((folder) => folder.id === selectedFolder.id)) {
      return baseFolders;
    }
    // 当前选中的文件夹即使原本在“更多”里，也临时露出，方便用户知道自己正在哪个分类。
    return [selectedFolder, ...baseFolders].slice(0, maxInlineFolders);
  }, [folders, selectedFolderId]);

  const overflowFolders = useMemo(() => {
    const visibleIds = new Set(inlineFolders.map((folder) => folder.id));
    return folders.filter((folder) => !visibleIds.has(folder.id));
  }, [folders, inlineFolders]);

  const overflowFolderItems = useMemo<MenuProps["items"]>(
    () =>
      overflowFolders.map((folder) => ({
        key: folder.id,
        icon: <FolderOutlined />,
        label: `${folder.name} · ${projectCountByFolder[folder.id] || 0}`,
        onClick: () => setSelectedFolderId(folder.id),
      })),
    [overflowFolders, projectCountByFolder],
  );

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

  const handleCreateFolder = async () => {
    const name = folderName.trim();
    if (!name) {
      message.warning("文件夹名称不能为空");
      return;
    }
    setCreatingFolder(true);
    try {
      const folder = await createProjectFolder({ name });
      message.success("文件夹已创建");
      setFolderName("");
      setFolderOpen(false);
      setSelectedFolderId(folder.id);
      queryClient.invalidateQueries({ queryKey: ["project-folders"] });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "创建文件夹失败");
    } finally {
      setCreatingFolder(false);
    }
  };

  const handleMoveProject = async (project: ProjectItem, folderId: string) => {
    try {
      await updateProject(project.id, { folder_id: folderId });
      message.success(folderId ? "已移动到文件夹" : "已移到未分类");
      queryClient.invalidateQueries({ queryKey: ["projects"] });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "移动失败");
    }
  };

  const handleDeleteFolder = async (folder: ProjectFolder) => {
    setDeletingFolderId(folder.id);
    try {
      const result = await deleteProjectFolder(folder.id);
      message.success(result.moved_projects > 0 ? `文件夹已删除，${result.moved_projects} 个项目已移到未分类` : "文件夹已删除");
      if (selectedFolderId === folder.id) setSelectedFolderId("all");
      queryClient.invalidateQueries({ queryKey: ["project-folders"] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["operation-logs"] });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除文件夹失败");
    } finally {
      setDeletingFolderId("");
    }
  };

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<FolderOpenOutlined />}
        title="我的项目"
        subtitle={`${projects.length} 个项目 · 选择项目继续制作`}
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

      <div className="project-home-layout">
        <div className="project-folder-bar">
          <div className="project-folder-title">
            <FolderOutlined />
            <Typography.Text strong>文件夹</Typography.Text>
          </div>
          <div className="project-folder-scroll">
            {/* 文件夹只是项目筛选条件，做成轻量横向栏，避免默认占用首页主内容宽度。 */}
            <button
              className={`project-folder-item ${selectedFolderId === "all" ? "active" : ""}`}
              onClick={() => setSelectedFolderId("all")}
            >
              <FolderOpenOutlined />
              <span>全部项目</span>
              <em>{projectCountByFolder.all || 0}</em>
            </button>
            {inlineFolders.map((folder) => (
              <button
                key={folder.id}
                className={`project-folder-item ${selectedFolderId === folder.id ? "active" : ""}`}
                onClick={() => setSelectedFolderId(folder.id)}
              >
                <FolderOutlined />
                <span title={folder.name}>{folder.name}</span>
                <em>{projectCountByFolder[folder.id] || 0}</em>
              </button>
            ))}
            {overflowFolders.length > 0 && (
              <Dropdown menu={{ items: overflowFolderItems }} trigger={["click"]}>
                <Button size="small" className="project-folder-more" icon={<FolderOutlined />}>
                  更多 {overflowFolders.length}
                  <DownOutlined />
                </Button>
              </Dropdown>
            )}
            <button
              className={`project-folder-item ${selectedFolderId === "unfiled" ? "active" : ""}`}
              onClick={() => setSelectedFolderId("unfiled")}
            >
              <FolderOutlined />
              <span>未分类</span>
              <em>{projectCountByFolder.unfiled || 0}</em>
            </button>
          </div>
          <Space size={6}>
            <Tooltip title="管理已有文件夹">
              <Button size="small" onClick={() => setFolderManageOpen(true)} disabled={folders.length === 0}>
                管理
              </Button>
            </Tooltip>
            <Tooltip title="新建文件夹">
              <Button size="small" icon={<FolderAddOutlined />} onClick={() => setFolderOpen(true)}>
                新建
              </Button>
            </Tooltip>
          </Space>
        </div>

        <section style={{ minWidth: 0 }}>
          <div className="project-toolbar">
            <Input
              allowClear
              prefix={<SearchOutlined />}
              aria-label="搜索项目"
              placeholder="搜索项目名称、风格或模型"
              value={searchText}
              onChange={(event) => setSearchText(event.target.value)}
            />
            <Space size={8} wrap>
              <Select
                aria-label="项目排序方式"
                value={sortMode}
                onChange={setSortMode}
                style={{ width: 132 }}
                options={[
                  { value: "newest", label: "最新优先" },
                  { value: "oldest", label: "最早优先" },
                  { value: "name", label: "名称排序" },
                ]}
              />
              <Tag color="blue" style={{ margin: 0 }}>
                显示 {visibleProjects.length}
              </Tag>
            </Space>
          </div>

      {isLoading ? (
        <div className="project-grid" aria-label="正在加载项目">
          {Array.from({ length: 4 }).map((_, index) => (
            <Card key={index} className="project-card project-card-skeleton" styles={{ body: { padding: 14 } }}>
              <Skeleton.Image active style={{ width: "100%", height: 120 }} />
              <Skeleton active title={{ width: "62%" }} paragraph={{ rows: 1, width: "88%" }} />
            </Card>
          ))}
        </div>
      ) : projects.length === 0 ? (
        <div className="workspace-empty">
          <FolderAddOutlined />
          <Typography.Title level={4}>创建第一个动画项目</Typography.Title>
          <Typography.Paragraph type="secondary">粘贴剧本后，系统会依次准备分段、资产、提示词和构图工作区。</Typography.Paragraph>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate("/projects/new")}>新建项目</Button>
        </div>
      ) : visibleProjects.length === 0 ? (
        <div className="workspace-empty compact">
          <SearchOutlined />
          <Typography.Title level={4}>没有匹配的项目</Typography.Title>
          <Typography.Paragraph type="secondary">尝试清除搜索词或切换到“全部项目”。</Typography.Paragraph>
          <Button onClick={() => { setSearchText(""); setSelectedFolderId("all"); }}>清除筛选</Button>
        </div>
      ) : (
        <div className="project-grid">
          {visibleProjects.map((p) => {
            const thumbnailUrl = p.thumbnail_url
              ? canvasPreviewUrl(resolveUrl(p.thumbnail_url, p.id), 512)
              : "";
            const moveItems: MenuProps["items"] = [
              { key: "unfiled", icon: <FolderOutlined />, label: "未分类", onClick: () => handleMoveProject(p, "") },
              ...folders.map((folder) => ({
                key: folder.id,
                icon: <FolderOutlined />,
                label: folder.name,
                onClick: () => handleMoveProject(p, folder.id),
              })),
            ];
            return (
          <Card
            key={p.id}
            hoverable
            className="project-card card-lift card-accent primary"
            styles={{ body: { padding: 0 } }}
            role="link"
            tabIndex={0}
            aria-label={`打开项目：${p.name}`}
            onClick={() => navigate(`/projects/${p.id}/assets`)}
            onKeyDown={(event) => {
              if (event.currentTarget !== event.target) return;
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                navigate(`/projects/${p.id}/assets`);
              }
            }}
          >
            <div className="project-card-thumb">
              {thumbnailUrl ? (
                <img src={thumbnailUrl} alt={p.name} loading="lazy" decoding="async" />
              ) : (
                <FolderOpenOutlined style={{ fontSize: 28, color: "var(--text-muted)", opacity: 0.9 }} />
              )}
              <div className="project-card-actions">
                <Dropdown menu={{ items: moveItems }} trigger={["click"]}>
                  <Button
                    type="text"
                    size="small"
                    icon={<MoreOutlined />}
                    aria-label="移动项目"
                    onClick={(e) => e.stopPropagation()}
                    style={{
                      background: "rgba(0,0,0,0.48)",
                      borderRadius: 6,
                      color: "#fff",
                    }}
                  />
                </Dropdown>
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
                      background: "rgba(0,0,0,0.48)",
                      borderRadius: 6,
                      color: "#fff",
                    }}
                  />
                </Popconfirm>
              </div>
            </div>

            <div className="project-card-body">
              <div className="project-card-title" title={p.name}>
                {p.name}
              </div>
              <div className="project-card-description" title={p.visual_style || "未设置美术风格"}>
                {p.visual_style || "未设置美术风格"}
              </div>
              <div className="project-card-meta">
                <span>更新于 {formatDate(p.created_at)}</span>
                <Space size={4}>
                  {p.folder_id && (
                    <Tag color="cyan" style={{ margin: 0, fontSize: 10 }}>
                      {folders.find((folder) => folder.id === p.folder_id)?.name || "文件夹"}
                    </Tag>
                  )}
                  <Tag color="default" style={{ margin: 0, fontSize: 10 }}>
                    {p.target_model || "Seedance"}
                  </Tag>
                </Space>
              </div>
              <div className="project-card-continue">
                <span>继续制作</span>
                <span aria-hidden="true">→</span>
              </div>
            </div>
          </Card>
            );
          })}
        </div>
      )}
        </section>
      </div>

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

      <Modal
        title="新建文件夹"
        open={folderOpen}
        onCancel={() => setFolderOpen(false)}
        onOk={handleCreateFolder}
        okText="创建"
        cancelText="取消"
        confirmLoading={creatingFolder}
      >
        <Input
          value={folderName}
          onChange={(e) => setFolderName(e.target.value)}
          onPressEnter={handleCreateFolder}
          placeholder="例如：短片项目 / 客户项目 / 测试归档"
          maxLength={40}
          autoFocus
        />
      </Modal>

      <Modal
        title="管理文件夹"
        open={folderManageOpen}
        onCancel={() => setFolderManageOpen(false)}
        footer={null}
      >
        {folders.length === 0 ? (
          <Empty description="暂无自定义文件夹" />
        ) : (
          <List
            dataSource={folders}
            renderItem={(folder) => (
              <List.Item
                actions={[
                  <Popconfirm
                    key="delete"
                    title="删除此文件夹？"
                    description="文件夹里的项目不会被删除，会自动移到未分类。"
                    okText="删除"
                    cancelText="取消"
                    okButtonProps={{ danger: true, loading: deletingFolderId === folder.id }}
                    onConfirm={() => handleDeleteFolder(folder)}
                  >
                    <Button danger size="small" icon={<DeleteOutlined />} loading={deletingFolderId === folder.id}>
                      删除
                    </Button>
                  </Popconfirm>,
                ]}
              >
                <List.Item.Meta
                  avatar={<FolderOutlined style={{ color: "var(--color-primary)" }} />}
                  title={<Typography.Text strong>{folder.name}</Typography.Text>}
                  description={`${projectCountByFolder[folder.id] || 0} 个项目`}
                />
              </List.Item>
            )}
          />
        )}
      </Modal>

      <Drawer
        className="studio-drawer"
        title="回收站"
        open={trashOpen}
        onClose={() => setTrashOpen(false)}
        width="min(520px, 92vw)"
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
