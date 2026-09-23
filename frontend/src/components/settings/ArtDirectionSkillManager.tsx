import { useEffect, useMemo, useState } from "react";
import { App, Button, Card, Empty, Space, Spin, Typography } from "antd";
import { SaveOutlined } from "@ant-design/icons";
import { listArtDirectionSkills, type ArtDirectionSkill, updateArtDirectionSkill } from "../../api/client";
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

  if (loading) return <Spin size="large" style={{ display: "block", margin: "72px auto" }} />;
  if (!draft) return <Empty description="暂无美术指导 Skill" />;

  return (
    <Card className="skill-manager-card" style={{ background: "var(--bg-card)", border: "1px solid var(--border-default)" }} styles={{ body: { padding: compact ? 12 : 18 } }}>
        <div className="skill-manager-grid" style={{ display: "grid", gridTemplateColumns: compact ? "190px minmax(0, 1fr)" : "230px minmax(0, 1fr)", gap: compact ? 14 : 18 }}>
          <div style={{ borderRight: "1px solid var(--border-default)", paddingRight: 14 }}>
            <Space style={{ display: "flex", justifyContent: "space-between" }}>
              <Typography.Text type="secondary">美术指导 Skill（{skills.length} 套）</Typography.Text>
            </Space>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 10 }}>
              {skills.map((item) => (
                <Button key={item.id} type={item.id === selectedId ? "primary" : "text"} block style={{ textAlign: "left", height: "auto", minHeight: 38, whiteSpace: "normal" }} onClick={() => setSelectedId(item.id)}>
                  {item.name}
                </Button>
              ))}
            </div>
            <Typography.Paragraph type="secondary" style={{ marginTop: 14, marginBottom: 0, fontSize: 12, lineHeight: 1.65 }}>
              项目默认使用「机甲少儿三维美术指导 Skill」；在美术定调页切换后，用于起草下一张场景定调图的提示词。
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
  );
}
