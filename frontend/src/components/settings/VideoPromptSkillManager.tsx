import { useEffect, useMemo, useState } from "react";
import { App, Button, Card, Empty, Form, Input, Modal, Popconfirm, Space, Spin, Typography } from "antd";
import { DeleteOutlined, PlusOutlined, SaveOutlined } from "@ant-design/icons";
import { createVideoPromptSkill, deleteVideoPromptSkill, listVideoPromptSkills, type VideoPromptSkill, updateVideoPromptSkill } from "../../api/client";
import ExpandableTextArea from "../common/ExpandableTextArea";

interface Props {
  compact?: boolean;
}

/** 视频生成 Skill 库：动画主 Skill 保持兼容，实拍和自定义项可独立维护。 */
export default function VideoPromptSkillManager({ compact = false }: Props) {
  const { message } = App.useApp();
  const [skills, setSkills] = useState<VideoPromptSkill[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [draft, setDraft] = useState<VideoPromptSkill | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form] = Form.useForm();
  const selected = useMemo(() => skills.find((item) => item.id === selectedId) || null, [skills, selectedId]);

  const load = async () => {
    try {
      const items = await listVideoPromptSkills();
      setSkills(items);
      setSelectedId((current) => current && items.some((item) => item.id === current) ? current : items[0]?.id || "");
    } catch {
      message.error("读取视频生成 Skill 失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void load(); }, []);
  useEffect(() => setDraft(selected ? { ...selected } : null), [selected]);

  const save = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      const saved = await updateVideoPromptSkill(draft);
      setSkills((items) => items.map((item) => item.id === saved.id ? saved : item));
      setDraft(saved);
      message.success("视频生成 Skill 已保存");
    } catch {
      message.error("保存失败");
    } finally {
      setSaving(false);
    }
  };

  const create = async () => {
    try {
      const values = await form.validateFields();
      setCreating(true);
      const created = await createVideoPromptSkill(values);
      setSkills((items) => [...items, created]);
      setSelectedId(created.id);
      setCreateOpen(false);
      form.resetFields();
      message.success("已新增视频生成 Skill");
    } catch (error: any) {
      if (error?.errorFields) return;
      message.error("新增失败");
    } finally {
      setCreating(false);
    }
  };

  const remove = async () => {
    if (!draft || draft.built_in) return;
    try {
      const result = await deleteVideoPromptSkill(draft.id);
      const remaining = skills.filter((item) => item.id !== draft.id);
      setSkills(remaining);
      setSelectedId(result.fallback_id || "animation");
      message.success(result.fallback_count > 0
        ? `视频生成 Skill 已删除；${result.fallback_count} 个项目已回退到动画主 Skill`
        : "视频生成 Skill 已删除");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除失败");
    }
  };

  if (loading) return <Spin size="large" style={{ display: "block", margin: "72px auto" }} />;
  if (!draft) return <Empty description="暂无视频生成 Skill" />;

  return (
    <>
      <Card className="skill-manager-card" style={{ background: "var(--bg-card)", border: "1px solid var(--border-default)" }} styles={{ body: { padding: compact ? 12 : 18 } }}>
        <div className="skill-manager-grid" style={{ display: "grid", gridTemplateColumns: compact ? "190px minmax(0, 1fr)" : "230px minmax(0, 1fr)", gap: compact ? 14 : 18 }}>
          <div style={{ borderRight: "1px solid var(--border-default)", paddingRight: 14 }}>
            <Space style={{ display: "flex", justifyContent: "space-between" }}>
              <Typography.Text type="secondary">视频生成 Skill</Typography.Text>
              <Button type="text" size="small" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)} title="新增视频生成 Skill" />
            </Space>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 10 }}>
              {skills.map((item) => (
                <Button key={item.id} type={item.id === selectedId ? "primary" : "text"} block style={{ textAlign: "left", height: "auto", minHeight: 38, whiteSpace: "normal" }} onClick={() => setSelectedId(item.id)}>
                  {item.name}
                </Button>
              ))}
            </div>
          </div>
          <div className="skill-manager-editor" style={{ minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 14 }}>
              <Typography.Title level={4} style={{ margin: 0 }}>编辑视频生成 Skill</Typography.Title>
              <Space>
                <Button type="primary" size="small" icon={<SaveOutlined />} loading={saving} onClick={save}>保存</Button>
                {!draft.built_in && <Popconfirm title="删除这个视频生成 Skill？" description="已选择它的项目会自动回退到动画主 Skill。" okText="删除" okButtonProps={{ danger: true }} onConfirm={() => void remove()}><Button danger size="small" icon={<DeleteOutlined />}>删除</Button></Popconfirm>}
              </Space>
            </div>
            <Typography.Text strong>Skill 名称</Typography.Text>
            <Input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="请输入 Skill 名称" style={{ marginTop: 6, marginBottom: 10 }} />
            <Typography.Text strong>简短说明</Typography.Text>
            <Input value={draft.description} onChange={(event) => setDraft({ ...draft, description: event.target.value })} placeholder="说明它适合什么项目" style={{ marginTop: 6, marginBottom: 14 }} />
            <Typography.Text strong>提示词规则</Typography.Text>
            <ExpandableTextArea containerClassName="skill-manager-textarea" value={draft.content} onChange={(event) => setDraft({ ...draft, content: event.target.value })} rows={compact ? 14 : 18} expandTitle={`放大编辑 ${draft.name}`} monospace />
          </div>
        </div>
      </Card>

      <Modal title="新增视频生成 Skill" open={createOpen} onCancel={() => setCreateOpen(false)} onOk={() => void create()} okText="新增" confirmLoading={creating}>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }]}><Input placeholder="例如：广告实拍、纪录片、日漫二维" /></Form.Item>
          <Form.Item name="description" label="简短说明"><Input placeholder="说明它适合什么项目" /></Form.Item>
          <Form.Item name="content" label="初始规则"><Input.TextArea autoSize={{ minRows: 5, maxRows: 10 }} placeholder="可先留空，新增后在右侧编辑完整规则" /></Form.Item>
        </Form>
      </Modal>
    </>
  );
}
