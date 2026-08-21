import { useCallback, useEffect, useRef, useState } from "react";
import { App, Alert, Button, Card, Col, Empty, Image, Input, Row, Select, Space, Spin, Tag, Tooltip, Typography, Upload } from "antd";
import { BgColorsOutlined, CheckCircleOutlined, CloudUploadOutlined, EditOutlined, PictureOutlined, ReloadOutlined, SendOutlined } from "@ant-design/icons";
import { useParams } from "react-router-dom";
import PageHeader from "../components/layout/PageHeader";
import {
  draftGlobalVisualPrompts, generateGlobalVisualImage, getGlobalVisualDirection, getJob,
  getProject, publishGlobalVisualDirection, rewriteGlobalVisualPrompt,
  selectGlobalVisualSkill, selectGlobalVisualVersion, uploadGlobalVisualImage,
  listAssetStyleSkills, type AssetStyleSkill,
} from "../api/client";

type VisualVersion = { id: string; image_path: string; prompt?: string; source?: string; created_at?: string };
type VisualCard = {
  id: string; title: string; purpose?: string; prompt: string; feedback?: string;
  versions?: VisualVersion[]; final_version_id?: string; status?: string;
};
type VisualState = { status: "draft" | "published"; visual_skill_id?: string; published_revision?: number; published_snapshot?: any; cards: VisualCard[] };

const imageUrl = (path: string) => path || "";

export default function GlobalVisualDirectionPage() {
  const { pid = "" } = useParams();
  const { message, modal } = App.useApp();
  const [project, setProject] = useState<any>();
  const [visualSkills, setVisualSkills] = useState<AssetStyleSkill[]>([]);
  const [state, setState] = useState<VisualState>({ status: "draft", cards: [] });
  const [loading, setLoading] = useState(true);
  const [drafting, setDrafting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const pollers = useRef<Record<string, number>>({});

  const load = useCallback(async () => {
    if (!pid) return;
    try {
      const [projectData, result, skills] = await Promise.all([getProject(pid), getGlobalVisualDirection(pid), listAssetStyleSkills()]);
      setProject(projectData);
      setState(result.data);
      setVisualSkills(skills);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "读取全局视觉定调失败");
    } finally {
      setLoading(false);
    }
  }, [pid, message]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => Object.values(pollers.current).forEach(window.clearInterval), []);

  const patchCard = (cardId: string, patch: Partial<VisualCard>) => {
    setState((prev) => ({ ...prev, status: "draft", cards: prev.cards.map((item) => item.id === cardId ? { ...item, ...patch } : item) }));
  };

  const handleDraft = async () => {
    setDrafting(true);
    try {
      const result = await draftGlobalVisualPrompts(pid);
      setState(result.data);
      message.success("全局视觉提示词初稿已生成，可逐张修改");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "提示词起草失败");
    } finally { setDrafting(false); }
  };

  const handleSkillChange = async (skillId: string) => {
    try {
      const result = await selectGlobalVisualSkill(pid, skillId);
      setState(result.data);
      message.success("基础视觉模板已更新；请重新起草或检查定调提示词后发布");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "保存基础视觉模板失败");
    }
  };

  const handleRewrite = async (card: VisualCard) => {
    if (!card.feedback?.trim()) return message.warning("请先填写客户意见");
    setBusy((prev) => ({ ...prev, [`rewrite-${card.id}`]: true }));
    try {
      const result = await rewriteGlobalVisualPrompt(pid, card.id, card.prompt || "", card.feedback);
      setState(result.data);
      message.success("AI 已按客户意见生成新版提示词");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "AI 修改提示词失败");
    } finally { setBusy((prev) => ({ ...prev, [`rewrite-${card.id}`]: false })); }
  };

  const pollJob = (cardId: string, jobId: string) => {
    if (pollers.current[cardId]) window.clearInterval(pollers.current[cardId]);
    const check = async () => {
      try {
        const job = await getJob(jobId);
        if (job.status === "success" || job.status === "failed") {
          window.clearInterval(pollers.current[cardId]);
          delete pollers.current[cardId];
          setBusy((prev) => ({ ...prev, [`generate-${cardId}`]: false }));
          await load();
          job.status === "success" ? message.success("候选定调图已生成，请确认版本后再发布") : message.error(job.error || "定调图生成失败");
        }
      } catch { /* 下轮继续 */ }
    };
    pollers.current[cardId] = window.setInterval(check, 2500);
    void check();
  };

  const handleGenerate = async (card: VisualCard) => {
    if (!card.prompt?.trim()) return message.warning("请先生成或填写提示词");
    setBusy((prev) => ({ ...prev, [`generate-${card.id}`]: true }));
    try {
      const result = await generateGlobalVisualImage(pid, card.id, card.prompt);
      pollJob(card.id, result.job_id);
    } catch (error: any) {
      setBusy((prev) => ({ ...prev, [`generate-${card.id}`]: false }));
      message.error(error?.response?.data?.detail || "提交生图失败");
    }
  };

  const handleUpload = async (card: VisualCard, file: File) => {
    setBusy((prev) => ({ ...prev, [`upload-${card.id}`]: true }));
    try {
      const result = await uploadGlobalVisualImage(pid, card.id, card.prompt || "", file);
      setState(result.data);
      message.success("图片已作为候选版本上传");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "上传失败");
    } finally { setBusy((prev) => ({ ...prev, [`upload-${card.id}`]: false })); }
    return false;
  };

  const handleSelect = async (cardId: string, versionId: string) => {
    try {
      const result = await selectGlobalVisualVersion(pid, cardId, versionId);
      setState(result.data);
      message.success("已选为该卡片最终版本；需要发布后下游才会读取");
    } catch (error: any) { message.error(error?.response?.data?.detail || "选择版本失败"); }
  };

  const handlePublish = () => modal.confirm({
    title: "发布当前全局视觉定调？",
    content: "发布会冻结当前已选择的最终版本。资产设定只读取这份发布快照，之后的新候选图不会自动影响下游。",
    okText: "确认发布", cancelText: "返回检查",
    onOk: async () => {
      setPublishing(true);
      try {
        const result = await publishGlobalVisualDirection(pid);
        setState(result.data);
        message.success(`已发布第 ${result.data.published_revision} 版全局视觉定调`);
      } catch (error: any) { message.error(error?.response?.data?.detail || "发布失败"); }
      finally { setPublishing(false); }
    },
  });

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  return <div className="page-enter workspace-page">
    <PageHeader
      icon={<BgColorsOutlined />}
      title={`${project?.name || "项目"} · 全局视觉定调`}
      subtitle="在资产设计前确定全片视觉母版；客户意见、提示词和图片均保留版本"
      breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }, { label: "全局视觉定调" }]}
      extra={<Space>
        <Tooltip title="决定全片媒介、造型与材质语言；发布后资产和场景美术统一继承">
          <Select
            value={state.visual_skill_id || "cinematic-stylized-3d"}
            onChange={handleSkillChange}
            style={{ width: 210 }}
            options={visualSkills.map((skill) => ({ value: skill.id, label: skill.name }))}
            placeholder="选择基础视觉模板"
          />
        </Tooltip>
        <Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
        <Button icon={<EditOutlined />} loading={drafting} onClick={handleDraft}>AI 起草整套提示词</Button>
        <Button type="primary" icon={<SendOutlined />} loading={publishing} onClick={handlePublish}>发布给后续流程</Button>
      </Space>}
    />

    <Alert
      type={state.status === "published" ? "success" : "warning"}
      showIcon style={{ marginBottom: 16 }}
      message={state.status === "published" ? `已发布第 ${state.published_revision} 版，资产设定正在读取该快照` : "当前有未发布的视觉定调草稿"}
      description="生成和上传只会新增候选版本；先为全片主视觉选择最终版本，再点击发布。发布后仍可继续修改草稿，不会误改已有下游输入。"
    />

    {state.cards.length === 0 ? <Empty description="暂无定调卡片" /> : state.cards.map((card) => {
      const versions = card.versions || [];
      return <Card key={card.id} title={<Space><Tag color={card.id === "master" ? "purple" : "blue"}>{card.title}</Tag><Typography.Text type="secondary">{card.purpose}</Typography.Text></Space>} style={{ marginBottom: 16 }}>
        <Row gutter={[18, 18]}>
          <Col xs={24} xl={12}>
            <Typography.Text strong>当前提示词（可直接修改）</Typography.Text>
            <Input.TextArea value={card.prompt || ""} onChange={(e) => patchCard(card.id, { prompt: e.target.value })} rows={7} style={{ marginTop: 6 }} placeholder="点击“AI 起草整套提示词”，或直接输入视觉提示词" />
            <Typography.Text strong style={{ display: "block", marginTop: 14 }}>客户意见</Typography.Text>
            <Input.TextArea value={card.feedback || ""} onChange={(e) => patchCard(card.id, { feedback: e.target.value })} rows={3} style={{ marginTop: 6 }} placeholder="例如：色彩再明快一些，但保持电影感；材质不要过于塑料" />
            <Space wrap style={{ marginTop: 10 }}>
              <Button icon={<EditOutlined />} loading={busy[`rewrite-${card.id}`]} onClick={() => handleRewrite(card)}>AI 按意见修改提示词</Button>
              <Button type="primary" icon={<PictureOutlined />} loading={busy[`generate-${card.id}`]} onClick={() => handleGenerate(card)}>生成候选图</Button>
              <Upload accept="image/*" showUploadList={false} beforeUpload={(file) => handleUpload(card, file as File)}>
                <Button icon={<CloudUploadOutlined />} loading={busy[`upload-${card.id}`]}>上传候选图</Button>
              </Upload>
            </Space>
          </Col>
          <Col xs={24} xl={12}>
            <Typography.Text strong>图片版本</Typography.Text>
            {versions.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无图片版本" style={{ margin: "28px 0" }} /> :
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(160px, 1fr))", gap: 10, marginTop: 8 }}>
                {versions.slice().reverse().map((version) => {
                  const selected = card.final_version_id === version.id;
                  return <div key={version.id} style={{ border: `1px solid ${selected ? "var(--color-primary)" : "var(--border-default)"}`, borderRadius: 10, padding: 7, background: "var(--bg-card)" }}>
                    <Image src={imageUrl(version.image_path)} alt={card.title} style={{ width: "100%", aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 6 }} />
                    <Space direction="vertical" size={4} style={{ width: "100%", marginTop: 6 }}>
                      <Typography.Text type="secondary" style={{ fontSize: 11 }}>{version.source === "upload" ? "客户上传" : "AI 生成"} · {version.created_at || ""}</Typography.Text>
                      <Button size="small" block type={selected ? "primary" : "default"} icon={selected ? <CheckCircleOutlined /> : undefined} onClick={() => handleSelect(card.id, version.id)}>
                        {selected ? "当前最终版本" : "设为最终版本"}
                      </Button>
                    </Space>
                  </div>;
                })}
              </div>}
          </Col>
        </Row>
      </Card>;
    })}
  </div>;
}
