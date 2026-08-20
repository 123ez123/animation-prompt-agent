import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, Form, Input, Select, Button, Typography, App } from "antd";
import { PlusCircleOutlined } from "@ant-design/icons";
import { useQueryClient } from "@tanstack/react-query";
import { analyzeScript, createProject } from "../api/client";
import { useJobStore } from "../store/jobStore";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";

export default function NewProjectPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { message } = App.useApp();
  const [loading, setLoading] = useState(false);
  const startTracking = useJobStore((s) => s.startTracking);

  async function onFinish(values: {
    name: string;
    visual_style: string;
    target_model: string;
    script: string;
  }) {
    setLoading(true);
    try {
      const project = await createProject(values);
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      const analyzeJob = await analyzeScript(project.id);
      startTracking(analyzeJob.job_id, "analyze", project.id);
      message.success("项目创建成功，已开始分析！");
      navigate(`/projects/${project.id}/analyze`);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "创建或启动分析失败，请重试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="page-enter" style={{ maxWidth: 800, margin: "0 auto" }}>
      <PageHeader
        icon={<PlusCircleOutlined />}
        title="新建项目"
        subtitle="输入项目信息和完整剧本，AI 将自动完成剧本分段、导演阐述和资产清单"
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: "新建" }]}
      />

      <Card style={{ border: "1px solid var(--border-default)", background: "var(--bg-card)" }}>
        <Form layout="vertical" onFinish={onFinish}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
            <Form.Item
              label="项目名称"
              name="name"
              rules={[{ required: true, message: "请输入项目名称" }]}
            >
              <Input placeholder="例如：夏日回忆" />
            </Form.Item>
            <Form.Item label="视觉风格" name="visual_style" initialValue="">
              <Input placeholder="例如：3D 动画 / 赛博朋克 / 水墨风" />
            </Form.Item>
          </div>

          <Form.Item
            label="目标视频模型"
            name="target_model"
            initialValue="Seedance 2.0"
          >
            <Select
              options={[
                { value: "Seedance 2.0", label: "Seedance 2.0 (4-15s)" },
                { value: "Seedance 2.5", label: "Seedance 2.5 (4-30s)" },
                { value: "Kling 1.6", label: "Kling 1.6" },
                { value: "可灵 2.0", label: "可灵 2.0" },
              ]}
            />
          </Form.Item>

          <Form.Item
            label="完整剧本"
            name="script"
            rules={[{ required: true, message: "请粘贴剧本内容" }]}
            extra="粘贴完整剧本，包含场次标题、人物、对白和动作描述"
          >
            <ExpandableTextArea
              rows={16}
              expandTitle="放大编辑完整剧本"
              placeholder={`01 小女孩家 内 日\n\n人物：女孩、奶奶\n\n△女孩把热汤放到桌上。\n\n女孩：奶奶，慢慢喝。\n\n奶奶：（抬眼微笑）好，好。`}
              style={{ fontFamily: "inherit", fontSize: 14 }}
            />
          </Form.Item>

          <div style={{ display: "flex", gap: 12, justifyContent: "flex-end" }}>
            <Button onClick={() => navigate("/")}>取消</Button>
            <Button type="primary" htmlType="submit" loading={loading} size="large">
              创建项目并开始分析
            </Button>
          </div>
        </Form>
      </Card>
    </div>
  );
}
