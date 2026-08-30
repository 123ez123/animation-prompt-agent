import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Input, App, Spin, Typography, Space, Modal } from "antd";
import { ArrowLeftOutlined, SaveOutlined, FileTextOutlined } from "@ant-design/icons";
import { getSkill, updateSkill } from "../api/client";
import PageHeader from "../components/layout/PageHeader";

const { TextArea } = Input;

export default function SkillEditorPage() {
  const navigate = useNavigate();
  const { message, modal } = App.useApp();
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(true);
  const [saving, setSaving] = useState(false);
  const [hasChanges, setHasChanges] = useState(false);

  useEffect(() => {
    getSkill()
      .then((s) => setContent(s.content))
      .catch(() => message.error("读取 Skill 文档失败"))
      .finally(() => setFetching(false));
  }, [message]);

  const handleSave = async () => {
    try {
      setSaving(true);
      await updateSkill(content);
      message.success("Skill 文档已保存 ✅");
      setHasChanges(false);
    } catch (err: any) {
      message.error("保存失败：" + (err?.message || "未知错误"));
    } finally {
      setSaving(false);
    }
  };

  const handleBack = () => {
    if (hasChanges) {
      modal.confirm({
        title: "未保存的更改",
        content: "你有未保存的修改，确定要离开吗？",
        okText: "不保存离开",
        cancelText: "继续编辑",
        onOk: () => navigate(-1),
      });
    } else {
      navigate(-1);
    }
  };

  if (fetching) {
    return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;
  }

  return (
    <div className="page-enter workspace-page" style={{ maxWidth: 1000, margin: "0 auto" }}>
      <PageHeader
        icon={<FileTextOutlined />}
        title="提示词 Skill 文档"
        subtitle="Markdown 格式 · 修改后点击保存生效"
        breadcrumb={[{ label: "返回", path: "/" }]}
        extra={
          <Button
            type="primary"
            icon={<SaveOutlined />}
            onClick={handleSave}
            loading={saving}
            disabled={!hasChanges}
          >
            保存
          </Button>
        }
      />

      {/* Editor container */}
      <div
        style={{
          background: "var(--bg-card)",
          borderRadius: "var(--radius-md)",
          border: "1px solid var(--border-default)",
          overflow: "hidden",
        }}
      >
        <TextArea
          value={content}
          onChange={(e) => {
            setContent(e.target.value);
            setHasChanges(true);
          }}
          style={{
            background: "var(--bg-input)",
            color: "var(--text-primary)",
            border: "none",
            fontFamily: "'JetBrains Mono', 'SF Mono', monospace",
            fontSize: 13,
            lineHeight: 1.7,
            minHeight: "calc(100vh - 160px)",
            resize: "none",
            padding: 24,
            borderRadius: 0,
          }}
          spellCheck={false}
          placeholder="在此编辑 Markdown 格式的提示词 Skill 文档..."
        />
      </div>
    </div>
  );
}
