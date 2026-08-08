import { useNavigate } from "react-router-dom";
import { Card, List, Button, Typography, Popconfirm, App, Empty, Tag } from "antd";
import { PlusOutlined, DeleteOutlined, RightOutlined, FolderOpenOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { listProjects, deleteProject, ProjectItem } from "../api/client";
import PageHeader from "../components/layout/PageHeader";

const MODEL_COLORS: Record<string, string> = {
  "Seedance 2.0": "#6c9fff",
  "Seedance 2.5": "#8b7cf0",
  "Kling 1.6": "#f4b847",
  "可灵 2.0": "#4ecf8b",
};

export default function ProjectListPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { message } = App.useApp();

  const { data: projects = [], isLoading } = useQuery<ProjectItem[]>({
    queryKey: ["projects"],
    queryFn: listProjects,
  });

  const handleDelete = async (id: string) => {
    await deleteProject(id);
    message.success("已删除");
    queryClient.invalidateQueries({ queryKey: ["projects"] });
  };

  return (
    <div className="page-enter" style={{ maxWidth: 900, margin: "0 auto" }}>
      <PageHeader
        icon={<FolderOpenOutlined />}
        title="我的项目"
        subtitle="管理动画制作准备项目"
        extra={
          <Button
            type="primary"
            size="large"
            icon={<PlusOutlined />}
            onClick={() => navigate("/projects/new")}
          >
            新建项目
          </Button>
        }
      />

      {projects.length === 0 && !isLoading && (
        <Empty
          description="还没有项目，点击上方按钮创建第一个"
          style={{ marginTop: 60 }}
        />
      )}

      <List
        loading={isLoading}
        dataSource={projects}
        renderItem={(p) => (
          <Card
            hoverable
            className="card-lift card-accent primary"
            style={{ marginBottom: 12 }}
            styles={{ body: { padding: "16px 20px" } }}
            onClick={() => navigate(`/projects/${p.id}/analyze`)}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <div style={{ flex: 1, minWidth: 0 }}>
                <Typography.Text strong style={{ fontSize: 16 }}>
                  {p.name}
                </Typography.Text>
                <div style={{ marginTop: 4, display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <Tag
                    color={MODEL_COLORS[p.target_model] || "#6c9fff"}
                    style={{ margin: 0, fontSize: 11 }}
                  >
                    {p.target_model}
                  </Tag>
                  {p.visual_style && (
                    <Tag style={{ margin: 0, fontSize: 11, background: "rgba(167,139,250,0.1)", border: "1px solid rgba(167,139,250,0.25)", color: "#c4b5fd" }}>
                      {p.visual_style}
                    </Tag>
                  )}
                  <Typography.Text style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    {new Date(p.created_at).toLocaleDateString("zh-CN")}
                  </Typography.Text>
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0, marginLeft: 16 }}>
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
                    icon={<DeleteOutlined />}
                    onClick={(e) => e.stopPropagation()}
                  />
                </Popconfirm>
                <RightOutlined style={{ color: "var(--text-muted)" }} />
              </div>
            </div>
          </Card>
        )}
      />
    </div>
  );
}
