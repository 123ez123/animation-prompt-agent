import { useEffect, useMemo, useState } from "react";
import { App, Button, Card, Empty, Form, Input, Modal, Space, Spin, Typography } from "antd";
import { PlusOutlined, SaveOutlined } from "@ant-design/icons";
import { createArtDirectionSkill, listArtDirectionSkills, type ArtDirectionSkill, updateArtDirectionSkill } from "../../api/client";
import ExpandableTextArea from "../common/ExpandableTextArea";

interface Props {
  compact?: boolean;
}

/** 美术指导 Skill 库：控制起草美术定调提示词的写法，可在美术定调页按项目选择。 */
export default function ArtDirectionSkillManager({ compact = false }: Props) {
  const { message } = App.useApp();
  const [skills, setSkills] = useState<ArtDirectionSkill[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [draft, setDraft] = useState<ArtDirectionSkill | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form] = Form.useForm();
  const selected = useMemo(() => skills.find((item) => item.id === selectedId) || null, [skills, selectedId]);

  const load = async () => {
    try {
      const items = await listArtDirectionSkills();
      setSkills(items);
      setSelectedId((current) => current && items.some((item) => item.id === current) ? current : items[0]?.id || "");
    } catch {
      message.error("读取美术指导 Skill 失败");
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
      const saved = await updateArtDirectionSkill(draft);
      setSkills((items) => items.map((item) => item.id === saved.id ? saved : item));
      setDraft(saved);
      message.success("美术指导 Skill 已保存");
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
      const created = await createArtDirectionSkill(values);
      setSkills((items) => [...items, created]);
      setSelectedId(created.id);
      setCreateOpen(false);
      form.resetFields();
      message.success("已新增美术指导 Skill");
    } catch (error: any) {
      if (error?.errorFields) return;
      message.error("新增失败");
    } finally {
      setCreating(false);
    }
  };

  if (loading) return <Spin size="large" style={{ display: "block", margin: "72px auto" }} />;
  if (!draft) return <Empty description="暂无美术指导 Skill" />;

  return (
    <>
      <Card className="skill-manager-card" style={{ background: "var(--bg-card)", border: "1px solid var(--border-default)" }} styles={{ body: { padding: compact ? 12 : 18 } }}>
        <div className="skill-manager-grid" style={{ display: "grid", gridTemplateColumns: compact ? "190px minmax(0, 1fr)" : "230px minmax(0, 1fr)", gap: compact ? 14 : 18 }}>
          <div style={{ borderRight: "1px solid var(--border-default)", paddingRight: 14 }}>
            <Space style={{ display: "flex", justifyContent: "space-between" }}>
              <Typography.Text type="secondary">美术指导 Skill</Typography.Text>
              <Button type="text" size="small" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)} title="新增美术指导 Skill" />
            </Space>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 10 }}>
              {skills.map((item) => (
                <Button key={item.id} type={item.id === selectedId ? "primary" : "text"} block style={{ textAlign: "left", height: "auto", minHeight: 38, whiteSpace: "normal" }} onClick={() => setSelectedId(item.id)}>
                  {item.name}
                </Button>
              ))}
            </div>
            <Typography.Paragraph type="secondary" style={{ marginTop: 14, marginBottom: 0, fontSize: 12, lineHeight: 1.65 }}>
              项目默认使用「默认美术指导」；在美术定调页的选择器里切换，用于起草定调提示词。
            </Typography.Paragraph>
          </div>
          <div className="skill-manager-editor" style={{ minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 4 }}>
              <Typography.Title level={4} style={{ margin: 0 }}>{draft.name}</Typography.Title>
              <Button type="primary" size="small" icon={<SaveOutlined />} loading={saving} onClick={save}>保存</Button>
            </div>
            <Typography.Paragraph type="secondary" style={{ marginBottom: 14 }}>{draft.description || "暂无说明"}</Typography.Paragraph>
            <Typography.Text strong>起草规则</Typography.Text>
            <ExpandableTextArea containerClassName="skill-manager-textarea" value={draft.content} onChange={(event) => setDraft({ ...draft, content: event.target.value })} rows={compact ? 14 : 18} expandTitle={`放大编辑 ${draft.name}`} monospace />
          </div>
        </div>
      </Card>

      <Modal title="新增美术指导 Skill" open={createOpen} onCancel={() => setCreateOpen(false)} onOk={() => void create()} okText="新增" confirmLoading={creating}>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }]}><Input placeholder="例如：写实电影、日系动画、广告实拍" /></Form.Item>
          <Form.Item name="description" label="简短说明"><Input placeholder="说明它适合什么项目" /></Form.Item>
          <Form.Item name="content" label="初始规则"><Input.TextArea autoSize={{ minRows: 5, maxRows: 10 }} placeholder="可先留空，新增后在右侧编辑完整规则" /></Form.Item>
        </Form>
      </Modal>
    </>
  );
}
