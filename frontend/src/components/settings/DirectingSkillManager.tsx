import { useEffect, useMemo, useState } from "react";
import { App, Button, Card, Empty, Space, Spin, Typography } from "antd";
import { SaveOutlined } from "@ant-design/icons";
import { listDirectingSkills, type DirectingSkill, updateDirectingSkill } from "../../api/client";
import ExpandableTextArea from "../common/ExpandableTextArea";

interface Props {
  compact?: boolean;
}

/** 导演 Skill 独立编辑器：左侧固定方法名，右侧只编辑该方法的规则正文。 */
export default function DirectingSkillManager({ compact = false }: Props) {
  const { message } = App.useApp();
  const [skills, setSkills] = useState<DirectingSkill[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [draft, setDraft] = useState<DirectingSkill | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const selected = useMemo(() => skills.find((item) => item.id === selectedId) || null, [skills, selectedId]);

  useEffect(() => {
    listDirectingSkills()
      .then((items) => {
        setSkills(items);
        setSelectedId(items[0]?.id || "");
      })
      .catch(() => message.error("读取导演 Skill 失败"))
      .finally(() => setLoading(false));
  }, [message]);

  useEffect(() => setDraft(selected ? { ...selected } : null), [selected]);

  const handleSave = async () => {
    if (!draft) return;
    try {
      setSaving(true);
      const saved = await updateDirectingSkill(draft);
      setSkills((items) => items.map((item) => item.id === saved.id ? saved : item));
      message.success("导演 Skill 已保存");
    } catch {
      message.error("保存失败");
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <Spin size="large" style={{ display: "block", margin: "72px auto" }} />;
  if (!draft) return <Empty description="暂无导演 Skill" />;

  return (
    <Card className="skill-manager-card" style={{ background: "var(--bg-card)", border: "1px solid var(--border-default)" }} styles={{ body: { padding: compact ? 12 : 18 } }}>
      <div className="skill-manager-grid" style={{ display: "grid", gridTemplateColumns: compact ? "180px minmax(0, 1fr)" : "220px minmax(0, 1fr)", gap: compact ? 14 : 18 }}>
        <div style={{ borderRight: "1px solid var(--border-default)", paddingRight: 14 }}>
          <Typography.Text type="secondary">导演方法</Typography.Text>
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 10 }}>
            {skills.map((item) => (
              <Button key={item.id} type={item.id === selectedId ? "primary" : "text"} block style={{ textAlign: "left", height: "auto", minHeight: 38, whiteSpace: "normal" }} onClick={() => setSelectedId(item.id)}>
                {item.name}
              </Button>
            ))}
          </div>
          <Typography.Paragraph type="secondary" style={{ marginTop: 14, marginBottom: 0, fontSize: 12, lineHeight: 1.65 }}>
            项目默认不使用导演 Skill；在 AI 导演助手的“导演策划”中选择，用于生成分段导演阐述。
          </Typography.Paragraph>
        </div>
        <div className="skill-manager-editor" style={{ minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 4 }}>
            <Typography.Title level={4} style={{ margin: 0 }}>{draft.name}</Typography.Title>
            <Space><Button type="primary" size="small" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>保存</Button></Space>
          </div>
          <Typography.Paragraph type="secondary" style={{ marginBottom: 14 }}>{draft.description}</Typography.Paragraph>
          <Typography.Text strong>提示词规则</Typography.Text>
          <ExpandableTextArea containerClassName="skill-manager-textarea" value={draft.content} onChange={(e) => setDraft({ ...draft, content: e.target.value })} rows={compact ? 14 : 18} expandTitle="放大编辑导演 Skill" monospace />
        </div>
      </div>
    </Card>
  );
}
