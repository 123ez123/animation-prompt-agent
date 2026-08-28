import { useEffect, useState } from "react";
import { App, Button, Card, Spin, Typography } from "antd";
import { SaveOutlined } from "@ant-design/icons";
import { getVideoReverseBlueprintSkill, updateVideoReverseBlueprintSkill } from "../../api/client";
import ExpandableTextArea from "../common/ExpandableTextArea";

/** Independent from video-generation styles: this edits analysis rules only. */
export default function VideoReverseSkillManager() {
  const { message } = App.useApp(); const [content, setContent] = useState(""); const [loading, setLoading] = useState(true); const [saving, setSaving] = useState(false);
  useEffect(() => { void getVideoReverseBlueprintSkill().then((item) => setContent(item.content)).catch(() => message.error("读取视频反推分析 Skill 失败")).finally(() => setLoading(false)); }, [message]);
  if (loading) return <Spin style={{ display: "block", margin: 40 }} />;
  return <Card><Typography.Title level={4}>视频反推分析 Skill</Typography.Title><Typography.Paragraph type="secondary">此规则仅控制参考视频的分析与 Blueprint，不会改变现有“视频生成 Skill”或已有提示词。</Typography.Paragraph><ExpandableTextArea value={content} onChange={(event) => setContent(event.target.value)} rows={18} monospace expandTitle="编辑视频反推分析 Skill" /><Button type="primary" icon={<SaveOutlined />} loading={saving} style={{ marginTop: 12 }} onClick={async () => { setSaving(true); try { await updateVideoReverseBlueprintSkill(content); message.success("视频反推分析 Skill 已保存"); } catch { message.error("保存失败"); } finally { setSaving(false); } }}>保存分析规则</Button></Card>;
}
