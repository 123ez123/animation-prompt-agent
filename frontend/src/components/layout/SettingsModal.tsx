import { useEffect, useState } from "react";
import { Modal, Form, Input, Button, App, Spin, Divider, Typography, Tag } from "antd";
import { AudioOutlined, SettingOutlined, EditOutlined, RobotOutlined, EyeOutlined, PictureOutlined, SafetyCertificateOutlined, CheckCircleFilled, CloseCircleFilled } from "@ant-design/icons";
import { getSettings, updateSettings, getServiceStatus, AppSettings } from "../../api/client";
import { useNavigate } from "react-router-dom";

const { Text } = Typography;

interface Props {
  open: boolean;
  onClose: () => void;
}

export default function SettingsModal({ open, onClose }: Props) {
  const [form] = Form.useForm<AppSettings>();
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [status, setStatus] = useState<{ llm_ready: boolean; vision_ready: boolean; image_ready: boolean; voice_ready: boolean; ark_video_ready: boolean } | null>(null);
  const { message } = App.useApp();
  const navigate = useNavigate();

  useEffect(() => {
    if (open) {
      setFetching(true);
      Promise.all([
        getSettings().then((s) => form.setFieldsValue(s)),
        getServiceStatus().then(setStatus).catch(() => {}),
      ])
        .catch(() => message.error("读取设置失败"))
        .finally(() => setFetching(false));
    }
  }, [open, form, message]);

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await updateSettings(values);
      message.success("设置已保存 ✅");
      onClose();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error("保存失败：" + (err?.message || "未知错误"));
    } finally {
      setLoading(false);
    }
  };

  const statusBadge = (ready: boolean, label?: string) => (
    <Tag
      color={ready ? "green" : "default"}
      icon={ready ? <CheckCircleFilled /> : <CloseCircleFilled />}
      style={{ fontSize: 11, marginLeft: 6 }}
    >
      {ready ? (label || "已配置") : "未配置"}
    </Tag>
  );

  const apiKeyField = (name: string, label: string, placeholder: string) => (
    <Form.Item
      label={label}
      name={name}
      rules={[{ required: false }]}
    >
      <Input.Password placeholder={placeholder} visibilityToggle />
    </Form.Item>
  );

  return (
    <Modal
      title={<><SettingOutlined style={{ marginRight: 8 }} />设置</>}
      open={open}
      onCancel={onClose}
      onOk={handleSave}
      okText="保存"
      cancelText="取消"
      confirmLoading={loading}
      destroyOnClose
      width={560}
    >
      {fetching ? (
        <div style={{ textAlign: "center", padding: 40 }}><Spin /></div>
      ) : (
        <Form form={form} layout="vertical" style={{ marginTop: 8 }}>
          {/* ── Kimi LLM（主模型）── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 16, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
              <RobotOutlined /> Kimi LLM（文本生成 / 分析 · 主模型）
              {status && statusBadge(status.llm_ready, "核心服务")}
            </Text>
            {!status?.llm_ready && (
              <div style={{ color: "#f4a54d", fontSize: 11, marginTop: 2 }}>⚠ 必须配置后才能使用 AI 分析和提示词生成</div>
            )}
            {apiKeyField("llm_api_key", "API Key", "sk-kimi-...")}
            <Form.Item label="API 地址" name="llm_api_base">
              <Input placeholder="https://api.kimi.com/coding/v1" />
            </Form.Item>
            <Form.Item label="模型名" name="llm_model" rules={[{ required: true, message: "必填" }]}>
              <Input placeholder="kimi-for-coding" />
            </Form.Item>
            <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
              💡 可用模型：kimi-for-coding（通用）| k3（旗舰 1M 上下文）| k3-256k
            </div>
          </div>

          {/* ── DeepSeek 兜底模型 ── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 16, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#93a0b2", fontSize: 14 }}>
              <SafetyCertificateOutlined /> DeepSeek LLM（兜底模型）
            </Text>
            <div style={{ color: "#546072", fontSize: 11, marginTop: 2, marginBottom: 4 }}>
              🔄 Kimi 出问题时自动切换到此模型（可选但建议配置）
            </div>
            {apiKeyField("llm_fallback_api_key", "API Key", "sk-...")}
            <Form.Item label="API 地址" name="llm_fallback_api_base">
              <Input placeholder="https://api.deepseek.com/v1" />
            </Form.Item>
            <Form.Item label="模型名" name="llm_fallback_model">
              <Input placeholder="deepseek-chat" />
            </Form.Item>
          </div>

          {/* ── Kimi Vision ── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 16, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
              <EyeOutlined /> Kimi Vision（看图理解 / 参考图分析）
              {status && statusBadge(status.vision_ready, "可选")}
            </Text>
            {!status?.vision_ready && (
              <div style={{ color: "#93a0b2", fontSize: 11, marginTop: 2 }}>💡 未配置时自动使用 LLM 文字描述代替图片分析。Kimi 模型原生支持多模态，建议与 LLM 使用同一 API Key</div>
            )}
            {apiKeyField("vision_api_key", "API Key", "输入 Kimi API Key（可与 LLM 相同）...")}
            <Form.Item label="API 地址" name="vision_api_base">
              <Input placeholder="https://api.kimi.com/coding/v1" />
            </Form.Item>
            <Form.Item label="模型名" name="vision_model" rules={[{ required: true, message: "必填" }]}>
              <Input placeholder="kimi-for-coding" />
            </Form.Item>
          </div>

          {/* ── Runninghub 图片生成 ── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 12, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
              <PictureOutlined /> Runninghub（图片 / 视频生成）
              {status && statusBadge(status.image_ready, "可选")}
            </Text>
            {apiKeyField("image_api_key", "API Key", "输入 Runninghub Enterprise-Shared Key...")}
            <Form.Item label="API 地址" name="image_api_base">
              <Input placeholder="https://www.runninghub.ai" />
            </Form.Item>
            <Form.Item label="文生图端点" name="image_endpoint">
              <Input placeholder="rhart-image-n-g31-flash/text-to-image（最便宜）" />
            </Form.Item>
            <Form.Item label="资产概念图风格" name="asset_gen_style">
              <Input placeholder="高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，非二维插画" />
            </Form.Item>
            <Form.Item label="资产提示词系统指令" name="asset_gen_system_prompt">
              <Input.TextArea
                rows={10}
                placeholder="ASSET_PROMPT_SYSTEM_V2：固定资产板版式、禁止文字标签、角色左头右身、场景贴合故事空间…"
                style={{ fontSize: 11, fontFamily: "monospace", lineHeight: 1.6 }}
              />
            </Form.Item>
            <Form.Item label="图生图端点（默认）" name="image_to_image_endpoint">
              <Input placeholder="rhart-image-n-g31-flash/image-to-image（最便宜）" />
            </Form.Item>
            <Form.Item label="图生图备选" name="image_to_image_alt_endpoint">
              <Input placeholder="rhart-image-n-pro/text-to-image（PRO 品质）" />
            </Form.Item>
            <div style={{ fontSize: 11, color: "#546072", marginTop: -8, marginBottom: 8 }}>
              💡 可选端点：全能图片V2 (最便宜) | 全能图片PRO | 悠船v7 (MJ风格) | GPT Image 2 | Seedream v5
            </div>
          </div>

          {/* ── MiniMax 音色设计 ── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 12, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
              <AudioOutlined /> MiniMax（角色音色设计）
              {status && statusBadge(status.voice_ready, "可选")}
            </Text>
            <div style={{ color: "#546072", fontSize: 11, marginTop: 2, marginBottom: 4 }}>
              根据角色音色描述生成试听音频，直接写入 V01/V02 声音资产。
            </div>
            {apiKeyField("minimax_api_key", "API Key", "输入 MiniMax API Key...")}
            <Form.Item label="API 地址" name="minimax_api_base">
              <Input placeholder="https://api.minimaxi.com" />
            </Form.Item>
          </div>

          {/* ── 火山方舟视频生成 ── */}
          <div style={{ background: "#141920", borderRadius: 8, padding: "12px 16px", marginBottom: 12, border: "1px solid #1e293b" }}>
            <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
              <PictureOutlined /> 火山方舟（Seedance 视频生成）
              {status && statusBadge(status.ark_video_ready, "可选")}
            </Text>
            <div style={{ color: "#546072", fontSize: 11, marginTop: 2, marginBottom: 4 }}>
              无限画布视频节点默认使用 480p mini 模型生成视频。
            </div>
            {apiKeyField("ark_api_key", "API Key", "输入火山方舟 API Key...")}
            <Form.Item label="API 地址" name="ark_api_base">
              <Input placeholder="https://ark.cn-beijing.volces.com/api/v3" />
            </Form.Item>
            <Form.Item label="默认视频模型" name="ark_video_model">
              <Input placeholder="doubao-seedance-2-0-mini-260615" />
            </Form.Item>
          </div>

          {/* ── Skill 文档入口 ── */}
          <Divider style={{ margin: "8px 0" }} />
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <span style={{ color: "#8bb4f8", fontWeight: 500 }}>📝 提示词 Skill 文档</span>
            <Button type="link" onClick={() => { onClose(); navigate("/skill-editor"); }} style={{ fontSize: 13, padding: 0 }}>
              <EditOutlined /> 打开编辑
            </Button>
          </div>
        </Form>
      )}
    </Modal>
  );
}
