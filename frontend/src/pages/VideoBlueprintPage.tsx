import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { App, Button, Card, Checkbox, Collapse, Descriptions, Empty, Popconfirm, Progress, Select, Space, Steps, Tag, Typography, Upload } from "antd";
import { CopyOutlined, DeleteOutlined, PlayCircleOutlined, UploadOutlined } from "@ant-design/icons";
import { analyzeVideoBlueprint, compileVideoBlueprintPrompt, deleteVideoBlueprintReference, getDocument, getJob, getProject, getVideoBlueprint, selectVideoBlueprintReference, uploadVideoBlueprintReference } from "../api/client";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { isJobTerminal } from "../utils/jobLifecycle";

const TRANSFER = [["camera", "运镜"], ["performance", "表演"], ["action", "动作"], ["blocking", "人物站位"], ["composition", "构图"], ["cuts", "切镜"], ["vfx", "特效"], ["rhythm", "节奏"]] as const;
type WorkspaceSection = "reference" | "transfer" | "story" | "assets" | "prompt" | "detail";

export default function VideoBlueprintPage() {
  const { pid } = useParams<{ pid: string }>();
  const { message } = App.useApp();
  const [data, setData] = useState<any>({ status: "empty" });
  const [project, setProject] = useState<any>();
  const [assets, setAssets] = useState<any[]>([]);
  const [analysisJob, setAnalysisJob] = useState<any>(null);
  const [story, setStory] = useState("");
  const [selected, setSelected] = useState<string[]>(TRANSFER.map(([key]) => key));
  const [bindings, setBindings] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [activeSection, setActiveSection] = useState<WorkspaceSection>("reference");

  const load = useCallback(async () => {
    if (!pid) return;
    const [blueprint, proj, episode] = await Promise.all([getVideoBlueprint(pid), getProject(pid), getDocument(pid, "episode")]);
    setData(blueprint.data || {}); setProject(proj); setAssets(episode.data?.assets || []);
    setStory(blueprint.data?.storyText || ""); setSelected(blueprint.data?.selectedTransferTypes || TRANSFER.map(([key]) => key)); setBindings(blueprint.data?.assetBindings || {});
  }, [pid]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (data.status !== "analyzing" || !pid) { setAnalysisJob(null); return; }
    const poll = async () => { try { const job = await getJob(String(data.analysisJobId || "")); setAnalysisJob(job); if (isJobTerminal(job.status)) void load(); } catch { void load(); } };
    void poll(); const timer = window.setInterval(() => void poll(), 1800); return () => window.clearInterval(timer);
  }, [data.status, data.analysisJobId, pid, load]);

  const slots = useMemo<string[]>(() => (data.blueprint?.slots || []).map((item: any) => String(item.id || item.slot || item.slotId || "")).filter(Boolean), [data.blueprint]);
  const withBusy = async (work: () => Promise<void>, fallback: string) => { setBusy(true); try { await work(); } catch (error: any) { message.error(error?.response?.data?.detail || fallback); } finally { setBusy(false); } };
  const upload = async (file: File) => { if (!pid) return false; await withBusy(async () => { await uploadVideoBlueprintReference(pid, file); message.success("参考视频已保存，可开始分析"); await load(); }, "上传失败"); return false; };
  const selectReference = (referenceId: string) => { if (!pid || referenceId === data.activeReferenceId) return; void withBusy(async () => { await selectVideoBlueprintReference(pid, referenceId); await load(); }, "切换参考视频失败"); };
  const deleteReference = () => { if (!pid || !data.activeReferenceId) return; void withBusy(async () => { await deleteVideoBlueprintReference(pid, data.activeReferenceId); message.success("当前参考视频已删除"); await load(); }, "删除参考视频失败"); };
  const analyze = () => { if (!pid) return; void withBusy(async () => { await analyzeVideoBlueprint(pid); message.info("分析任务已启动"); await load(); }, "无法开始分析"); };
  const compile = () => { if (!pid) return; void withBusy(async () => { const result = await compileVideoBlueprintPrompt(pid, { story_text: story, selected_transfer_types: selected, asset_bindings: bindings, target_model: project?.target_model }); setData((old: any) => ({ ...old, generatedPrompt: result.prompt })); message.success("Seedance 提示词已生成"); }, "生成失败"); };

  const source = data.sourceVideo || {}; const blueprint = data.blueprint;
  const stage = analysisJob?.result?.stage || "queued"; const stageIndex: Record<string, number> = { queued: 0, metadata: 1, candidates: 2, frames: 3, vision: 4 }; const activeStage = stageIndex[stage] ?? 0;
  const stageLabels = ["任务已启动", "读取视频参数", "检测候选切镜与运动区", "抽取多密度关键帧", "验证转场、动作与构图"];
  const sections: Array<{ key: WorkspaceSection; step: string; title: string; description: string; ready: boolean }> = [
    { key: "reference", step: "01", title: "参考视频", description: source.path ? "已选择视频" : "上传素材", ready: Boolean(source.path) },
    { key: "transfer", step: "02", title: "借用维度", description: blueprint ? `${selected.length} 项已选` : "等待分析", ready: Boolean(blueprint) },
    { key: "story", step: "03", title: "目标剧情", description: story.trim() ? "已填写" : "待填写", ready: Boolean(story.trim()) },
    { key: "assets", step: "04", title: "资产绑定", description: slots.length ? `${slots.length} 个 Slot` : "可选", ready: Boolean(Object.keys(bindings).length) },
    { key: "prompt", step: "05", title: "最终提示词", description: data.generatedPrompt ? "已生成" : "待生成", ready: Boolean(data.generatedPrompt) },
    { key: "detail", step: "06", title: "分析明细", description: blueprint ? `${blueprint.shots?.length || 0} 个镜头` : "等待分析", ready: Boolean(blueprint) },
  ];
  const activeMeta = sections.find((item) => item.key === activeSection)!;

  const referenceContent = <>
    <Typography.Paragraph type="secondary">上传一个 5–30 秒的参考视频。每个视频保留独立的导演蓝图，可随时从左侧切换。</Typography.Paragraph>
    <div className="video-blueprint-reference-list" aria-label="已上传的参考视频">{(data.references || []).map((reference: any) => <Button key={reference.id} type={reference.id === data.activeReferenceId ? "primary" : "default"} onClick={() => selectReference(reference.id)} disabled={busy || data.status === "analyzing"}>{reference.sourceVideo?.name || "未命名视频"}{reference.status === "ready" ? " · 已分析" : ""}</Button>)}</div>
    <Upload.Dragger accept="video/mp4,video/quicktime,video/webm,video/x-matroska" beforeUpload={upload} showUploadList={false} multiple={false} disabled={busy || data.status === "analyzing"} style={{ padding: 8 }}><p className="ant-upload-drag-icon"><UploadOutlined /></p><p className="ant-upload-text">拖拽新的参考视频到这里，或点击选择文件</p><p className="ant-upload-hint">MP4 / MOV / WebM / MKV，5–30 秒，最大 250MB。新视频不会覆盖已有分析结果。</p></Upload.Dragger>
    {source.path && <div className="video-blueprint-source"><video controls preload="metadata" src={`/files/${pid}/${source.path}`} /><div className="video-blueprint-source-actions"><Tag color="blue">{source.name} · {source.duration}s · {source.fps}fps</Tag><Button type="primary" icon={<PlayCircleOutlined />} loading={busy || data.status === "analyzing"} onClick={analyze}>{data.status === "analyzing" ? "分析中…" : blueprint ? "重新分析当前视频" : "开始分析"}</Button><Popconfirm title="删除当前参考视频？" description="将删除该视频、它的分析结果和抽帧缓存；不会影响项目、资产或其他参考视频。" okText="删除" cancelText="保留" okButtonProps={{ danger: true }} onConfirm={deleteReference}><Button danger icon={<DeleteOutlined />} disabled={busy || data.status === "analyzing"}>删除当前视频</Button></Popconfirm></div></div>}
    {data.status === "analyzing" && <Card size="small" className="video-blueprint-progress-card"><Typography.Text strong>正在反推导演蓝图</Typography.Text><Typography.Paragraph type="secondary" style={{ margin: "4px 0 8px" }}>{analysisJob?.result?.message || "正在准备分析任务…"}</Typography.Paragraph><Progress percent={Math.max(8, (activeStage + 1) * 18)} showInfo={false} status="active" strokeColor={{ from: "#38bdf8", to: "#818cf8" }} /><Steps current={activeStage} size="small" responsive items={stageLabels.map((title, index) => ({ title, description: index === activeStage ? "进行中" : undefined }))} style={{ marginTop: 12 }} /><Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: "10px 0 0" }}>运行日志：{source.duration}s · {source.fps}fps · {source.totalFrames} 帧{analysisJob?.result?.candidate_count !== undefined ? ` · 已发现 ${analysisJob.result.candidate_count} 个候选切点` : ""}</Typography.Paragraph></Card>}
    {data.error && <Typography.Paragraph type="danger" style={{ marginTop: 10 }}>{data.error}</Typography.Paragraph>}{blueprint && <Button type="primary" onClick={() => setActiveSection("transfer")} style={{ marginTop: 18 }}>下一步：选择借用维度</Button>}
  </>;
  const transferContent = blueprint ? <><Typography.Paragraph type="secondary">选择要迁移的导演功能。系统会保留镜头语言和节奏，不会照搬参考视频中的角色、场景或道具。</Typography.Paragraph><Checkbox.Group value={selected} onChange={(value) => setSelected(value as string[])} options={TRANSFER.map(([value, label]) => ({ value, label }))} /><Space style={{ marginTop: 22 }}><Button onClick={() => setActiveSection("reference")}>返回参考视频</Button><Button type="primary" onClick={() => setActiveSection("story")}>下一步：填写目标剧情</Button></Space></> : <Empty description="完成参考视频分析后，可在这里选择要借用的导演维度" />;
  const storyContent = blueprint ? <><Typography.Paragraph type="secondary">描述你想制作的新故事。系统将用这里的剧情替换参考视频中的具体内容。</Typography.Paragraph><ExpandableTextArea aria-label="目标剧情" value={story} onChange={(event) => setStory(event.target.value)} rows={10} expandTitle="放大编辑目标剧情" placeholder="描述你的目标故事；系统会保留已选择的导演功能，而不是照搬参考视频中的物件。" /><Space style={{ marginTop: 18 }}><Button onClick={() => setActiveSection("transfer")}>返回借用维度</Button><Button type="primary" onClick={() => setActiveSection("assets")}>下一步：资产绑定</Button></Space></> : <Empty description="完成参考视频分析后，可填写目标剧情" />;
  const assetsContent = blueprint ? <><Typography.Paragraph type="secondary">可把分析出的通用 Slot 绑定为本项目资产；不绑定时，最终提示词会保留 Slot 描述。</Typography.Paragraph>{slots.length ? slots.map((slot) => <div className="video-blueprint-slot" key={slot}><label htmlFor={`video-blueprint-slot-${slot}`}>{slot}</label><Select id={`video-blueprint-slot-${slot}`} aria-label={`${slot} 的资产绑定`} allowClear value={bindings[slot]} onChange={(id) => setBindings((old) => ({ ...old, [slot]: id }))} options={assets.map((asset) => ({ value: asset.id, label: `${asset.id} · ${asset.name}` }))} /></div>) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该视频未识别出需要替换的资产 Slot；可直接生成最终提示词" />}<Space style={{ marginTop: 18 }}><Button onClick={() => setActiveSection("story")}>返回目标剧情</Button><Button type="primary" onClick={() => setActiveSection("prompt")}>下一步：生成提示词</Button></Space></> : <Empty description="完成参考视频分析后，可设置资产绑定" />;
  const promptContent = blueprint ? <><Typography.Paragraph type="secondary">根据已选导演维度、目标剧情和资产绑定生成 Seedance 制作提示词。生成不会修改参考视频或项目资产。</Typography.Paragraph><Card size="small" className="video-blueprint-prompt-card" title="Seedance 制作提示词" extra={<Button type="primary" onClick={compile} loading={busy}>生成提示词</Button>}>{data.generatedPrompt ? <><ExpandableTextArea aria-label="最终 Seedance 提示词" value={data.generatedPrompt} readOnly rows={16} expandTitle="放大查看最终提示词" monospace /><Button icon={<CopyOutlined />} style={{ marginTop: 10 }} onClick={() => { void navigator.clipboard.writeText(data.generatedPrompt); message.success("已复制"); }}>复制提示词</Button></> : <Empty description="点击“生成提示词”后，结果会显示在这里" />}</Card></> : <Empty description="完成参考视频分析后，可生成最终提示词" />;
  const detailContent = blueprint ? <><Descriptions size="small" column={3} items={source.path ? [{ key: "duration", label: "时长", children: `${source.duration}s` }, { key: "fps", label: "FPS", children: source.fps }, { key: "frames", label: "帧数", children: source.totalFrames }] : []} /><Collapse style={{ marginTop: 16 }} items={[{ key: "shots", label: `镜头分析 · ${blueprint.shots?.length || 0} 个镜头`, children: (blueprint.shots || []).map((shot: any) => <Card size="small" key={shot.id} title={`${shot.id} · ${shot.startTime}s – ${shot.endTime}s`} style={{ marginBottom: 8 }}><Typography.Paragraph ellipsis={{ rows: 3, expandable: true }}>{JSON.stringify({ transition: shot.transition, camera: shot.camera, action: shot.action, frameGeometry: shot.frameGeometry, events: shot.events, temporalLocks: shot.temporalLocks }, null, 2)}</Typography.Paragraph></Card>) }]} /></> : <Empty description="完成参考视频分析后，可查看镜头、运镜与节奏明细" />;
  const content: Record<WorkspaceSection, JSX.Element> = { reference: referenceContent, transfer: transferContent, story: storyContent, assets: assetsContent, prompt: promptContent, detail: detailContent };

  return <div className="page-enter workspace-page"><PageHeader title={`${project?.name || "项目"} · 视频反推`} subtitle="从参考视频提炼导演蓝图，再适配为你自己的 Seedance 制作提示词" /><div className="video-blueprint-workspace"><aside className="video-blueprint-sidebar" aria-label="视频反推步骤导航"><div className="video-blueprint-sidebar-heading"><Typography.Text strong>反推工作台</Typography.Text><Typography.Text type="secondary">按步骤完成，不再堆叠在同一页</Typography.Text></div><nav className="video-blueprint-section-nav" aria-label="反推步骤">{sections.map((item) => <button key={item.key} type="button" className={activeSection === item.key ? "active" : ""} aria-current={activeSection === item.key ? "step" : undefined} onClick={() => setActiveSection(item.key)}><span className="video-blueprint-section-step">{item.step}</span><span className="video-blueprint-section-copy"><b>{item.title}</b><small>{item.description}</small></span>{item.ready && <span className="video-blueprint-section-ready" aria-label="已就绪" />}</button>)}</nav>{source.path && <div className="video-blueprint-sidebar-source"><Typography.Text type="secondary">当前参考</Typography.Text><Typography.Text ellipsis>{source.name}</Typography.Text><Tag color={data.status === "analyzing" ? "processing" : blueprint ? "success" : "default"}>{data.status === "analyzing" ? "分析中" : blueprint ? "已分析" : "待分析"}</Tag></div>}</aside><section className="video-blueprint-content" aria-labelledby="video-blueprint-active-section"><div className="video-blueprint-content-heading"><span>{activeMeta.step}</span><div><Typography.Title id="video-blueprint-active-section" level={4}>{activeMeta.title}</Typography.Title><Typography.Text type="secondary">{activeMeta.description}</Typography.Text></div></div><div className="video-blueprint-content-body">{content[activeSection]}</div></section></div></div>;
}
