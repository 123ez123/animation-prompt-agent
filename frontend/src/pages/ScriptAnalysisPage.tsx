import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import {
  Typography,
  Card,
  Button,
  Table,
  Tag,
  Progress,
  App,
  Space,
  Spin,
  Collapse,
} from "antd";
import { RobotOutlined, LoadingOutlined, FileTextOutlined, StopOutlined, CheckCircleOutlined } from "@ant-design/icons";
import {
  getProject,
  getDocument,
  analyzeScript,
  cancelJob,
} from "../api/client";
import { useJobStore } from "../store/jobStore";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import PageHeader from "../components/layout/PageHeader";
import { getApiErrorMessage, showApiErrorModal } from "../utils/apiErrorModal";

export default function ScriptAnalysisPage() {
  const { pid } = useParams<{ pid: string }>();
  const { message } = App.useApp();

  const [project, setProject] = useState<any>(null);
  const [episodeData, setEpisodeData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  // 全局 job store
  const activeJob = useJobStore((s) => s.active);
  const startTracking = useJobStore((s) => s.startTracking);
  const refreshStatus = useJobStore((s) => s.refreshStatus);
  const setActiveJob = useJobStore((s) => s.setActive);
  const taskStatus = useProjectTaskStatus(pid, ["analyze"]);

  const isCurrentProjectJob = activeJob.projectId === pid;
  const legacyJobRunning = isCurrentProjectJob && activeJob.status === "running" && activeJob.kind === "analyze";
  const jobRunning = taskStatus.isRunning || legacyJobRunning;
  const jobMessage = activeJob.result?.message || taskStatus.runningJob?.progress || "";
  const jobStage = activeJob.result?.stage || "";
  const analysisStageText: Record<string, string> = {
    analyzing: "正在读取剧本、估算节拍、拆分镜头段落",
    parsing: "正在解析 AI 返回结果，整理资产和分段",
    directing_overview: "正在综合全剧，起草专业总导演阐述",
    done: "分析完成",
    validation_failed: "分析结果未通过制作校验",
    canceled: "任务已取消",
    error: "任务失败",
  };

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, doc] = await Promise.all([
        getProject(pid),
        getDocument(pid, "episode"),
      ]);
      setProject(proj);
      setEpisodeData(doc.data || {});
    } catch {
      // project may not exist
    }
    setLoading(false);
  }, [pid]);

  useEffect(() => {
    load();
  }, [load]);

  // 页面挂载时恢复轮询
  useEffect(() => {
    if (isCurrentProjectJob && activeJob.jobId && activeJob.status === "running" && activeJob.kind === "analyze") {
      refreshStatus();
    }
  }, []);

  // 监听 job 完成
  useEffect(() => {
    if (isCurrentProjectJob && activeJob.status === "success" && activeJob.kind === "analyze") {
      const warningCount = activeJob.result?.warnings?.length || 0;
      if (warningCount) {
        message.warning(`剧本完整性校验已通过，另有 ${warningCount} 项后续制作提醒`);
      } else {
        message.success("AI 分析完成，剧本完整性校验已通过！");
      }
      load();
    } else if (isCurrentProjectJob && activeJob.status === "failed" && activeJob.kind === "analyze") {
      if (!showApiErrorModal(activeJob.error || "未知错误", "llm", "分析失败")) {
        message.error(`分析失败: ${activeJob.error || "未知错误"}`);
      }
    } else if (isCurrentProjectJob && activeJob.status === "canceled" && activeJob.kind === "analyze") {
      message.warning("已取消剧本分析任务");
    }
  }, [activeJob.status]);

  const handleAnalyze = async () => {
    if (!pid) return;
    try {
      const res = await analyzeScript(pid);
      startTracking(res.job_id, "analyze", pid);
      void taskStatus.refresh();
    } catch (e: any) {
      if (!showApiErrorModal(e, "llm", "启动分析失败")) {
        message.error(getApiErrorMessage(e) || "启动分析失败");
      }
    }
  };

  const handleCancelAnalyze = async () => {
    const jobId = taskStatus.runningJob?.id || activeJob.jobId;
    if (!jobId) return;
    try {
      await cancelJob(jobId);
      setActiveJob({
        status: "canceled",
        result: { ...(activeJob.result || {}), stage: "canceled", message: "用户已取消任务" },
        error: "用户取消任务",
      });
      void taskStatus.refresh();
      message.warning("已发送取消请求");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "取消失败");
    }
  };

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;
  if (!project) return <Typography.Text>项目不存在</Typography.Text>;

  const segments: any[] = episodeData?.segments || [];
  const assets: any[] = episodeData?.assets || [];
  const totalDuration = segments.reduce((s: number, g: any) => s + (g.duration || 0), 0);

  const columns = [
    {
      title: "段落",
      dataIndex: "segment_id",
      width: 140,
      render: (id: string, _: any, i: number) => (
        <div>
          <Tag color="blue">{id}</Tag>
          <div style={{ fontSize: 11, color: "var(--text-muted)" }}>第 {i + 1} 段</div>
        </div>
      ),
    },
    {
      title: "时长",
      dataIndex: "duration",
      width: 70,
      render: (d: number) => <Tag color="gold">{d}s</Tag>,
    },
    {
      title: "场景",
      dataIndex: "scene",
      width: 150,
      ellipsis: true,
    },
    {
      title: "戏剧目标",
      dataIndex: "beat_goal",
      render: (text: string) => (
        <Typography.Text
          style={{
            display: "block",
            whiteSpace: "normal",
            overflowWrap: "anywhere",
            lineHeight: 1.6,
          }}
        >
          {text}
        </Typography.Text>
      ),
    },
  ];

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<FileTextOutlined />}
        title={project.name + " · 剧本分析"}
        subtitle={`共 ${segments.length} 个段落 · ${assets.length} 项资产 · ${totalDuration} 秒预估总时长`}
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project.name }]}
        extra={
          <Space>
            <Button icon={<RobotOutlined />} onClick={handleAnalyze} loading={jobRunning} disabled={jobRunning}>
              {jobRunning ? "AI 分析中..." : "重新 AI 分析"}
            </Button>
            {jobRunning && (
              <Button danger icon={<StopOutlined />} onClick={handleCancelAnalyze}>
                取消
              </Button>
            )}
          </Space>
        }
      />

      {/* AI running banner */}
      {jobRunning && (
        <div className="status-banner running">
          <LoadingOutlined />
          <div style={{ flex: 1 }}>
            <strong>AI 正在分析剧本</strong>
            <span> — {analysisStageText[jobStage] || jobMessage || "正在准备任务..."}</span>
            {jobMessage && jobMessage !== analysisStageText[jobStage] && (
              <div style={{ color: "var(--text-secondary)", fontSize: 12, marginTop: 2 }}>{jobMessage}</div>
            )}
            <Progress
              percent={jobStage === "directing_overview" ? 82 : jobStage === "parsing" ? 92 : 35}
              status="active"
              strokeColor="var(--color-warning)"
              style={{ marginTop: 6 }}
            />
            <Typography.Text style={{ color: "var(--text-muted)", fontSize: 12 }}>
              剧本分析是一次较大的模型调用，取消后会停止写入结果，但已发出的模型请求可能仍会在后台返回。
            </Typography.Text>
          </div>
        </div>
      )}

      {!jobRunning && taskStatus.latestJob?.status === "success" && (
        <div className={`status-banner ${taskStatus.latestJob.result?.warnings?.length ? "warning" : "success"}`}>
          <CheckCircleOutlined />
          <span>
            {taskStatus.latestJob.result?.warnings?.length
              ? `剧本完整性校验已通过，原文无遗漏；另有 ${taskStatus.latestJob.result.warnings.length} 项后续制作提醒。`
              : "剧本分析已完成，完整性校验通过，原文无遗漏。"}
          </span>
        </div>
      )}

      {!jobRunning && taskStatus.latestJob?.status === "failed" && (
        <div className="status-banner failed">
          <span>最近一次剧本分析失败：{taskStatus.latestJob.error || "未知错误"}</span>
        </div>
      )}

      {!jobRunning && isCurrentProjectJob && activeJob.status === "canceled" && activeJob.kind === "analyze" && (
        <div className="status-banner failed">
          <span>已取消剧本分析，当前页面数据不会被新的分析结果覆盖。</span>
        </div>
      )}

      {/* ── 完整剧本（默认折叠）── */}
      {project.script_text && (
        <Card
          style={{ marginBottom: 16, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
          styles={{ body: { padding: 0 } }}
        >
          <Collapse
            ghost
            items={[{
              key: "script",
              label: <span style={{ fontSize: 14, fontWeight: 500 }}>完整剧本</span>,
              children: (
                <div
                  style={{
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                    fontSize: 14,
                    lineHeight: 1.9,
                    color: "var(--text-primary)",
                    padding: "8px 16px 16px",
                    maxHeight: 500,
                    overflow: "auto",
                  }}
                >
                  {project.script_text}
                </div>
              ),
            }]}
          />
        </Card>
      )}

      {/* ── 分段总览 ── */}
      <Card
        title="分段总览"
        style={{ marginBottom: 16, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}
      >
        <Table
          dataSource={segments}
          columns={columns}
          rowKey="segment_id"
          size="small"
          pagination={false}
          scroll={{ x: 800 }}
        />
      </Card>

      {segments.length === 0 && !jobRunning && (
        <Card style={{ textAlign: "center", padding: 40, border: "1px solid var(--border-default)", background: "var(--bg-card)" }}>
          <Typography.Text style={{ color: "var(--text-secondary)" }}>
            尚未分析剧本。请点击「AI 分析」按钮开始。
          </Typography.Text>
        </Card>
      )}
    </div>
  );
}
