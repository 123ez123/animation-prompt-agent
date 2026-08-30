import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Alert, App, Badge, Button, Card, Checkbox, Col, Collapse, Empty, Input, InputNumber, Modal, Row, Space, Spin, Steps, Tag, Typography } from "antd";
import { CheckCircleOutlined, CustomerServiceOutlined, DownloadOutlined, FileSearchOutlined, PlayCircleOutlined, RobotOutlined, SaveOutlined, SoundOutlined, StarOutlined } from "@ant-design/icons";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { resolveUrl } from "../api/utils";
import { analyzeMusicProject, composeAllMusicPrompts, generateAllMusicProject, generateMusicProject, getJob, getMusicProject, getProject, listJobs, saveMusicProject } from "../api/client";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import { isJobActive, isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";

type Draft = { title: string; styles: string; lyrics: string; vocal_mode: "instrumental" | "vocal" | "vocalise" };
type Cue = Draft & { id: string; segment_ids: string[]; summary?: string; dramatic_function?: string };
type Track = { id: string; path: string; status?: string };
type Group = Draft & { id: string; cue_id?: string; tracks: Track[]; created_at?: string };
type MusicData = {
  analysis: Record<string, any>; cues: Cue[]; active_cue_id: string; prompt_ready: boolean;
  draft: Draft; groups: Group[]; prompt_versions: any[]; user_requirements: Record<string, string>; active_prompt_version_id: string;
};
const EMPTY: MusicData = { analysis: {}, cues: [], active_cue_id: "", prompt_ready: false, draft: { title: "", styles: "", lyrics: "", vocal_mode: "instrumental" }, groups: [], prompt_versions: [], user_requirements: {}, active_prompt_version_id: "" };

export default function MusicGenerationPage() {
  const { pid } = useParams<{ pid: string }>();
  const { message, modal } = App.useApp();
  const [project, setProject] = useState<any>();
  const [data, setData] = useState<MusicData>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [composing, setComposing] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [generationScope, setGenerationScope] = useState<"current" | "all" | null>(null);
  const [saving, setSaving] = useState(false);
  const [groups, setGroups] = useState(1);
  const [stage, setStage] = useState("");
  const taskStatus = useProjectTaskStatus(pid, ["music_analyze", "music_compose_all", "music_generate", "music_generate_all"]);
  const musicPollTimers = useRef<Record<string, number>>({});

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, music] = await Promise.all([getProject(pid), getMusicProject(pid)]);
      const incoming = music.data || {};
      setProject(proj);
      setData({ ...EMPTY, ...incoming, draft: { ...EMPTY.draft, ...(incoming.draft || {}) }, cues: incoming.cues || [] });
    } catch (e: any) { message.error(e?.response?.data?.detail || "读取音乐项目失败"); }
    finally { setLoading(false); }
  }, [message, pid]);
  useEffect(() => { void load(); }, [load]);

  const poll = useCallback((jobId: string, done: () => void) => {
    if (musicPollTimers.current[jobId]) return;
    let settled = false;
    const pollOnce = async () => {
      try {
        const job = await getJob(jobId);
        if (isJobTerminal(job.status)) {
          if (settled) return;
          settled = true;
          window.clearInterval(musicPollTimers.current[jobId]);
          delete musicPollTimers.current[jobId];
          done();
          await load();
          if (job.status !== "success") message.error(jobStoppedMessage(job.status, job.error));
        }
      } catch { /* continue polling */ }
    };
    musicPollTimers.current[jobId] = window.setInterval(() => void pollOnce(), 2500);
    void pollOnce();
  }, [load, message]);

  // 页面重新进入时，从后端而非组件内存恢复音乐任务。成功后 load() 会读取已落盘的音频组。
  useEffect(() => {
    if (!pid) return;
    let disposed = false;
    void (async () => {
      try {
        const jobs = await listJobs({ project_id: pid, limit: 100 });
        if (disposed) return;
        for (const job of jobs.filter((item) => item.kind.startsWith("music_") && isJobActive(item.status))) {
          if (job.kind === "music_analyze") setAnalyzing(true);
          else if (job.kind === "music_compose_all") setComposing(true);
          else { setGenerating(true); setGenerationScope(job.kind === "music_generate_all" ? "all" : "current"); }
          setStage("后台任务仍在运行，已恢复进度查询…");
          poll(job.id, () => { setAnalyzing(false); setComposing(false); setGenerating(false); setGenerationScope(null); setStage(""); });
        }
      } catch { /* 下次进入或现有轮询继续恢复 */ }
    })();
    return () => { disposed = true; };
  }, [pid, poll]);

  useEffect(() => () => {
    Object.values(musicPollTimers.current).forEach((timer) => window.clearInterval(timer));
    musicPollTimers.current = {};
  }, []);

  const analyze = async () => {
    if (!pid) return;
    setAnalyzing(true); setStage("正在读取剧本、导演阐述和剧情段落…");
    try {
      const result = await analyzeMusicProject(pid);
      window.setTimeout(() => setStage("正在识别文戏、动作戏、危机戏的情绪与配乐功能…"), 1200);
      poll(result.job_id, () => { setAnalyzing(false); setStage(""); });
    } catch (e: any) { setAnalyzing(false); setStage(""); message.error(e?.response?.data?.detail || "分析失败"); }
  };

  const save = async (next = data, notice = "已保存") => {
    if (!pid) return;
    setSaving(true);
    try { await saveMusicProject(pid, next); message.success(notice); }
    catch (e: any) { message.error(e?.response?.data?.detail || "保存失败"); }
    finally { setSaving(false); }
  };

  const generatePrompts = async () => {
    if (!pid || !data.cues.length) return;
    setComposing(true); setStage("正在根据每段剧情、情绪与配乐功能生成完整 Suno 提示词…");
    try {
      const result = await composeAllMusicPrompts(pid);
      poll(result.job_id, () => { setComposing(false); setStage(""); });
    } catch (e: any) { setComposing(false); setStage(""); message.error(e?.response?.data?.detail || "生成提示词失败"); }
  };

  const selectCue = (id: string) => {
    const cue = data.cues.find((item) => item.id === id);
    if (!cue) return;
    setData((prev) => ({ ...prev, active_cue_id: id, draft: { title: cue.title, styles: cue.styles, lyrics: cue.lyrics, vocal_mode: cue.vocal_mode } }));
  };

  const updateCue = (id: string, patch: Partial<Cue>) => setData((prev) => ({ ...prev, cues: prev.cues.map((cue) => cue.id === id ? { ...cue, ...patch } : cue) }));
  const activeCue = data.cues.find((item) => item.id === data.active_cue_id) || data.cues[0];
  const activeGroups = data.groups.filter((group) => group.cue_id === activeCue?.id);
  const estimated = useMemo(() => (groups * 0.72).toFixed(2), [groups]);

  const submitGenerate = () => {
    if (!activeCue) return message.warning("请先选择一个剧情段落");
    if (!activeCue.styles.trim()) return message.warning("该段的音乐提示词为空");
    modal.confirm({ title: "确认生成音乐", content: `将为「${activeCue.title}」生成 ${groups} 组，每组默认两首候选。预计 ${groups * 2} 首，参考费用 ¥${estimated}。`, okText: "确认生成", cancelText: "取消", onOk: async () => {
      if (!pid) return;
      setGenerating(true); setGenerationScope("current"); setStage(`已提交「${activeCue.title}」，正在由 Suno 生成…`);
      try {
        const result = await generateMusicProject(pid, { ...activeCue, cue_id: activeCue.id, groups, prompt_version_id: data.active_prompt_version_id, user_requirements: {} });
        poll(result.job_id, () => { setGenerating(false); setGenerationScope(null); setStage(""); });
      } catch (e: any) { setGenerating(false); setGenerationScope(null); setStage(""); message.error(e?.response?.data?.detail || "提交失败"); }
    }});
  };

  const submitGenerateAll = () => {
    if (!data.cues.length) return message.warning("没有可生成的分段提示词");
    const total = data.cues.length * groups * 2;
    const cost = (data.cues.length * groups * 0.72).toFixed(2);
    modal.confirm({ title: "确认批量生成全剧音乐", content: `将依次生成 ${data.cues.length} 个剧情段落，每段 ${groups} 组、每组两首候选，预计共 ${total} 首，参考费用 ¥${cost}。`, okText: "确认批量生成", cancelText: "取消", onOk: async () => {
      if (!pid) return;
      setGenerating(true); setGenerationScope("all"); setStage("正在按剧情段落依次提交给 Suno，请勿重复点击…");
      try { const result = await generateAllMusicProject(pid, { cues: data.cues, groups }); poll(result.job_id, () => { setGenerating(false); setGenerationScope(null); setStage(""); }); }
      catch (e: any) { setGenerating(false); setGenerationScope(null); setStage(""); message.error(e?.response?.data?.detail || "批量提交失败"); }
    }});
  };

  const hasAnalysis = Boolean(data.analysis?.theme);
  const musicStepCurrent = data.groups.length > 0 ? 3 : data.prompt_ready ? 2 : hasAnalysis ? 1 : 0;
  const musicSteps = [
    { title: "分析剧本", description: "识别情绪与配乐功能" },
    { title: "确认段落", description: "调整每段音乐任务" },
    { title: "生成提示词", description: "形成 Suno Styles" },
    { title: "生成音乐", description: "试听并选择候选" },
  ];
  const cueTone = (cue: Cue) => {
    const text = `${cue.title} ${cue.summary || ""} ${cue.dramatic_function || ""}`;
    if (/危机|暴走|紧张|失控/.test(text)) return { color: "#ff6b6b", label: "危机" };
    if (/比赛|赛道|动作|冲|热血/.test(text)) return { color: "#ffab4c", label: "动作" };
    if (/滑稽|喜剧|香蕉|狼狈/.test(text)) return { color: "#f6c85f", label: "喜剧" };
    return { color: "#70a5ff", label: "叙事" };
  };
  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;
  if (!hasAnalysis) return <div className="page-enter workspace-page music-page"><PageHeader icon={<CustomerServiceOutlined />} title={`${project?.name || "项目"} · AI 音乐`} subtitle="按剧情段落规划、生成并筛选配乐。" />
    <Card className="music-steps-card" bordered={false}><Steps responsive current={0} items={musicSteps} /></Card>
    <div className="music-onboarding">
      <Card className="music-onboarding-main">
        <div className="music-onboarding-icon"><RobotOutlined /></div>
        <Typography.Title level={3}>先分析本集剧本</Typography.Title>
        <Typography.Paragraph type="secondary">系统会调用文本模型读取剧情、导演阐述和段落节奏，提出逐段配乐方案。分析阶段不会生成音乐，但会产生少量文本模型费用。</Typography.Paragraph>
        {(analyzing || taskStatus.isRunning) && <Alert type="info" showIcon message={stage || taskStatus.runningJob?.progress || "后台任务处理中…"} description="离开页面后任务仍会继续，返回时会自动恢复进度。" style={{ textAlign: "left", marginBottom: 18 }} />}
        <Button size="large" type="primary" icon={<RobotOutlined />} loading={analyzing || taskStatus.isRunning} disabled={taskStatus.isRunning} onClick={() => void analyze()}>{analyzing || taskStatus.isRunning ? "正在处理" : "开始分析剧本"}</Button>
      </Card>
      <div className="music-output-preview">
        <div><FileSearchOutlined /><span><b>剧情分段</b><small>识别文戏、动作与危机段落</small></span></div>
        <div><SoundOutlined /><span><b>配乐方案</b><small>情绪、节奏、乐器与编曲推进</small></span></div>
        <div><CheckCircleOutlined /><span><b>候选试听</b><small>按段生成并保留多个版本</small></span></div>
      </div>
    </div>
  </div>;

  return <div className="page-enter workspace-page music-page">
    <PageHeader icon={<CustomerServiceOutlined />} title={`${project?.name || "项目"} · AI 音乐`} subtitle="从剧本分析到可直接生成的分段配乐。" extra={data.prompt_ready ? <Space><Button icon={<RobotOutlined />} loading={composing || (taskStatus.isRunning && taskStatus.runningJob?.kind === "music_compose_all")} disabled={taskStatus.isRunning} onClick={() => void generatePrompts()}>重新生成全剧提示词</Button><Button type="primary" icon={<PlayCircleOutlined />} loading={generationScope === "all" || (taskStatus.isRunning && taskStatus.runningJob?.kind === "music_generate_all")} disabled={taskStatus.isRunning || (generating && generationScope !== "all")} onClick={submitGenerateAll}>批量生成全剧</Button></Space> : <Button icon={<RobotOutlined />} loading={analyzing || taskStatus.isRunning} disabled={taskStatus.isRunning} onClick={() => void analyze()}>重新分析</Button>} />
    <Card bordered={false} className="music-steps-card"><Steps responsive current={musicStepCurrent} items={musicSteps} /></Card>
    {(analyzing || composing || generating || taskStatus.isRunning) && <Alert type="info" showIcon message={stage || taskStatus.runningJob?.progress || "任务处理中…"} description="离开页面后任务仍会继续；返回时会恢复动画，完成后自动刷新结果。" style={{ marginBottom: 14 }} />}
    {!analyzing && !composing && !generating && !taskStatus.isRunning && taskStatus.latestJob?.status === "success" && <Alert className="compact-success-alert" type="success" showIcon message="最近一次 AI 音乐任务已完成" description="分析、提示词或音乐结果已经保存。" style={{ marginBottom: 14 }} />}
    {!analyzing && !composing && !generating && !taskStatus.isRunning && taskStatus.latestJob?.status === "failed" && <Alert type="error" showIcon message="最近一次 AI 音乐任务失败" description={taskStatus.latestJob.error || "未知错误"} style={{ marginBottom: 14 }} />}

    {!data.cues.length ? <Card><Empty description="这是旧版分析结果。请点击“重新分析”，生成新的分段配乐方案。" /></Card> : !data.prompt_ready ? <>
      <Card bordered={false} style={{ marginBottom: 16, background: "linear-gradient(135deg, #1a2540, #121927)" }}>
        <Row gutter={[24, 16]} align="middle"><Col flex="auto"><Typography.Text type="secondary">本集配乐概览</Typography.Text><Typography.Title level={3} style={{ margin: "6px 0" }}>{data.analysis.theme || "未命名主题"}</Typography.Title><Typography.Text type="secondary">{data.analysis.core_emotion || "尚未提取核心情绪"}</Typography.Text></Col><Col><Space direction="vertical" align="end"><Badge color="#70a5ff" text={`${data.cues.length} 个配乐段落`} /><Typography.Text type="secondary">先确认，再生成提示词</Typography.Text></Space></Col></Row>
      </Card>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={8}><Card title="配乐段落" extra={<Tag>{data.cues.length}</Tag>} bodyStyle={{ padding: 8 }}>{data.cues.map((cue, index) => { const tone = cueTone(cue); const selected = cue.id === activeCue?.id; return <div key={cue.id} onClick={() => selectCue(cue.id)} style={{ cursor: "pointer", borderRadius: 8, padding: "12px 14px", marginBottom: 4, background: selected ? "rgba(74,120,255,.16)" : "transparent", borderLeft: `3px solid ${selected ? tone.color : "transparent"}` }}><Space wrap><Tag color={selected ? "blue" : "default"}>{String(index + 1).padStart(2, "0")}</Tag><Typography.Text strong={selected} style={{ overflowWrap: "anywhere" }}>{cue.title}</Typography.Text></Space><div style={{ marginTop: 7 }}><Tag color="default" style={{ color: tone.color }}>{tone.label}</Tag><Typography.Text type="secondary" ellipsis={{ tooltip: cue.summary }} style={{ maxWidth: 180, verticalAlign: "middle" }}>{cue.summary || "待补充说明"}</Typography.Text></div></div>; })}</Card></Col>
        <Col xs={24} lg={16}><Card title={<Space wrap><span>段落详情</span><Tag color="blue">{activeCue?.segment_ids?.join("、") || "整集"}</Tag></Space>} extra={activeCue && <Tag color="processing">{cueTone(activeCue).label}</Tag>}><Typography.Text type="secondary">段落名称</Typography.Text><Input aria-label="音乐段落名称" value={activeCue?.title || ""} onChange={(e) => activeCue && updateCue(activeCue.id, { title: e.target.value })} style={{ margin: "6px 0 18px", fontSize: 17, fontWeight: 600 }} /><Typography.Text type="secondary">这段音乐要完成什么</Typography.Text><ExpandableTextArea aria-label="音乐段落目标" rows={5} value={activeCue?.summary || ""} onChange={(e) => activeCue && updateCue(activeCue.id, { summary: e.target.value })} placeholder="描述剧情、情绪和音乐作用" style={{ marginTop: 6 }} /><div className="music-detail-actions"><Typography.Text type="secondary">确认后将为每段生成 220–500 字符的结构化 Suno Styles。</Typography.Text><Space wrap><Button icon={<SaveOutlined />} loading={saving} onClick={() => void save()}>保存</Button><Button type="primary" icon={<RobotOutlined />} loading={composing || (taskStatus.isRunning && taskStatus.runningJob?.kind === "music_compose_all")} disabled={taskStatus.isRunning} onClick={() => void generatePrompts()}>生成全剧提示词</Button></Space></div></Card></Col>
      </Row>
    </> : <>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={6}><Card title="剧情段落" bodyStyle={{ padding: 8 }} style={{ position: "sticky", top: 12 }}>{data.cues.map((cue, index) => { const tone = cueTone(cue); const selected = cue.id === activeCue?.id; const made = data.groups.some((group) => group.cue_id === cue.id); return <div key={cue.id} onClick={() => selectCue(cue.id)} style={{ cursor: "pointer", padding: "11px 12px", borderRadius: 8, marginBottom: 4, background: selected ? "rgba(74,120,255,.16)" : "transparent", borderLeft: `3px solid ${selected ? tone.color : "transparent"}` }}><Space wrap size={6}><Tag>{String(index + 1).padStart(2, "0")}</Tag><Typography.Text strong={selected} style={{ overflowWrap: "anywhere" }}>{cue.title}</Typography.Text></Space><div style={{ marginTop: 6 }}><Badge color={made ? "#52c41a" : tone.color} text={made ? "已生成" : tone.label} /></div></div>; })}</Card></Col>
        <Col xs={24} lg={18}><Card title={activeCue?.title || "音乐提示词"} extra={<Tag color="blue">Suno Styles</Tag>}><Typography.Paragraph type="secondary">当前段落的独立提示词。系统会以剧情、情绪、节奏、乐器、编曲推进和禁用项组成完整的结构化描述。</Typography.Paragraph><ExpandableTextArea rows={8} value={activeCue?.styles || ""} onChange={(e) => activeCue && updateCue(activeCue.id, { styles: e.target.value })} placeholder="Genre, Mood, Tempo, Instruments, Arrangement, Production" /><div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", marginTop: 14, paddingTop: 14, borderTop: "1px solid var(--border-color)" }}><Button icon={<SaveOutlined />} loading={saving} onClick={() => void save()}>保存提示词</Button><Checkbox checked={activeCue?.vocal_mode !== "instrumental"} onChange={(e) => activeCue && updateCue(activeCue.id, { vocal_mode: e.target.checked ? "vocalise" : "instrumental", lyrics: e.target.checked ? activeCue.lyrics : "" })}>需要人声（不勾选＝强制纯音乐）</Checkbox><span style={{ marginLeft: "auto" }}>候选 <InputNumber min={1} max={5} value={groups} onChange={(value) => setGroups(Number(value || 1))} size="small" /> 组 × 2 首 · ¥{estimated}</span><Button type="primary" icon={<PlayCircleOutlined />} loading={generationScope === "current" || (taskStatus.isRunning && taskStatus.runningJob?.kind === "music_generate")} disabled={taskStatus.isRunning || (generating && generationScope !== "current")} onClick={submitGenerate}>生成当前段落</Button></div>{activeGroups.length > 0 && <Collapse style={{ marginTop: 16 }} items={activeGroups.map((group, groupIndex) => ({ key: group.id, label: <Space><Tag color="green">已生成</Tag><span>第 {activeGroups.length - groupIndex} 组 · {group.tracks.length} 首候选</span></Space>, children: <Row gutter={[12, 12]}>{group.tracks.map((track, index) => <Col xs={24} md={12} key={track.id}><Tag>候选 {index + 1}</Tag><audio controls preload="metadata" src={resolveUrl(track.path, pid!)} style={{ width: "100%", marginTop: 6 }} /><Button size="small" type="link" icon={<DownloadOutlined />} href={resolveUrl(track.path, pid!)} download>下载</Button><Button size="small" type="link" icon={<StarOutlined />}>采用</Button></Col>)}</Row> }))} />}</Card></Col>
      </Row>
    </>}
  </div>;
}
