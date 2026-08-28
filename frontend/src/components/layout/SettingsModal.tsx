import { type CSSProperties, type ReactNode, useEffect, useState } from "react";
import { Form, Input, Button, App, Spin, Typography, Tag, Tabs, Modal, Space, Select } from "antd";
import {
  ArrowsAltOutlined,
  AudioOutlined,
  BgColorsOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  EditOutlined,
  EyeOutlined,
  PictureOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  ThunderboltOutlined,
  VideoCameraOutlined,
} from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { getSettings, updateSettings, getServiceStatus, getRunningHubModels, AppSettings } from "../../api/client";
import DirectingSkillManager from "../settings/DirectingSkillManager";
import VideoPromptSkillManager from "../settings/VideoPromptSkillManager";
import ArtDirectionSkillManager from "../settings/ArtDirectionSkillManager";
import AssetStyleSkillManager from "../settings/AssetStyleSkillManager";
import VideoReverseSkillManager from "../settings/VideoReverseSkillManager";

const { Text } = Typography;

interface Props {
  open: boolean;
  onClose: () => void;
  initialTab?: string;
  pageMode?: boolean;
}

type SettingKey = keyof AppSettings;

const PANEL_STYLE: CSSProperties = {
  background: "#141920",
  borderRadius: 8,
  padding: "8px 10px",
  border: "1px solid #1e293b",
  marginBottom: 6,
};

const IMAGE_MODEL_PRESETS = [
  {
    label: "RunningHub 全能图片 V2",
    value: "rhart-v2",
    textEndpoint: "rhart-image-n-g31-flash/text-to-image",
    imageEndpoint: "rhart-image-n-g31-flash/image-to-image",
    hint: "便宜通用，适合大量资产草图和构图测试。",
  },
  {
    label: "OpenAI GPT Image 2.0 经济版（当前默认）",
    value: "gpt-image-2-economy",
    textEndpoint: "rhart-image-g-2/text-to-image",
    imageEndpoint: "rhart-image-g-2/image-to-image",
    hint: "RunningHub 标准模型页标价约 $0.015/次；经济通道便宜，但稳定性不如官方稳定版。",
  },
  {
    label: "OpenAI GPT Image 2 稳定版",
    value: "gpt-image-2-stable",
    textEndpoint: "gpt-image-2/text-to-image/stable",
    imageEndpoint: "gpt-image-2/image-to-image/stable",
    hint: "RunningHub 标准模型页显示文生图约 $0.009/次、图生图约 $0.027/次。",
  },
  {
    label: "Nano Banana 2 经济版",
    value: "nano-banana-2-economy",
    textEndpoint: "nano-banana-2/text-to-image/economy",
    imageEndpoint: "nano-banana-2/image-to-image/economy",
    hint: "RunningHub 标准模型页显示约 $0.027/次。",
  },
  {
    label: "Nano Banana Pro 经济版",
    value: "nano-banana-pro-economy",
    textEndpoint: "nano-banana-pro/text-to-image/economy",
    imageEndpoint: "nano-banana-pro/edit/economy",
    hint: "RunningHub 标准模型页显示约 $0.06/次，适合更重质量的资产图。",
  },
];

export default function SettingsModal({ open, onClose, initialTab = "basic", pageMode = false }: Props) {
  const [form] = Form.useForm<AppSettings>();
  const selectedTextImageEndpoint = Form.useWatch("image_endpoint", form);
  const selectedImageToImageEndpoint = Form.useWatch("image_to_image_endpoint", form);
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [status, setStatus] = useState<{
    llm_ready: boolean;
    minimax_llm_ready: boolean;
    vision_ready: boolean;
    qwen_ready: boolean;
    runninghub_llm_ready: boolean;
    image_ready: boolean;
    voice_ready: boolean;
    ark_video_ready: boolean;
    runninghub_cn_video_ready: boolean;
  } | null>(null);
  const [runningHubModels, setRunningHubModels] = useState<string[]>(["google/gemini-3.7-flash"]);
  const [runningHubModelsLoading, setRunningHubModelsLoading] = useState(false);
  const [largeEditor, setLargeEditor] = useState<{
    field: SettingKey;
    title: string;
    value: string;
    monospace?: boolean;
  } | null>(null);
  const [activeTab, setActiveTab] = useState(initialTab);
  const { message } = App.useApp();
  const navigate = useNavigate();

  useEffect(() => {
    if (open) {
      setActiveTab(initialTab);
      setFetching(true);
      Promise.all([
        getSettings().then((s) => form.setFieldsValue({
          ...s,
          runninghub_cn_video_api_base: s.runninghub_cn_video_api_base || "https://www.runninghub.cn",
          runninghub_cn_video_model: s.runninghub_cn_video_model || "seedance-2.0-mini",
        })),
        getServiceStatus().then(setStatus).catch(() => {}),
        getRunningHubModels().then((result) => {
          if (result.models?.length) setRunningHubModels(result.models);
        }).catch(() => {}),
      ])
        .catch(() => message.error("读取设置失败"))
        .finally(() => setFetching(false));
    }
  }, [open, form, message, initialTab]);

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await updateSettings(values);
      message.success("设置已保存");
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

  const apiKeyField = (name: SettingKey, label: string, placeholder: string) => (
    <Form.Item label={label} name={name}>
      <Input.Password
        placeholder={placeholder}
        visibilityToggle
        autoComplete="new-password"
        data-form-type="other"
        data-lpignore="true"
      />
    </Form.Item>
  );

  const openLargeEditor = (field: SettingKey, title: string, monospace = false) => {
    setLargeEditor({
      field,
      title,
      value: String(form.getFieldValue(field) || ""),
      monospace,
    });
  };

  const applyImagePreset = (presetValue: string) => {
    const preset = IMAGE_MODEL_PRESETS.find((item) => item.value === presetValue);
    if (!preset) return;
    form.setFieldsValue({
      image_endpoint: preset.textEndpoint,
      image_to_image_endpoint: preset.imageEndpoint,
    });
    message.success(`已切换到：${preset.label}`);
  };

  const longTextField = (
    name: SettingKey,
    label: string,
    placeholder: string,
    rows = 5,
    monospace = false,
  ) => (
    <Form.Item label={label} name={name}>
      <div style={{ position: "relative" }}>
        <Input.TextArea
          rows={rows}
          placeholder={placeholder}
          style={{
            fontSize: monospace ? 12 : 13,
            fontFamily: monospace ? "monospace" : undefined,
            lineHeight: 1.65,
            paddingRight: 38,
          }}
        />
        <Button
          size="small"
          type="text"
          icon={<ArrowsAltOutlined />}
          title="放大编辑"
          onClick={() => openLargeEditor(name, label, monospace)}
          style={{
            position: "absolute",
            top: 6,
            right: 6,
            color: "#8bb4f8",
            background: "rgba(15,19,27,0.78)",
            borderRadius: 6,
          }}
        />
      </div>
    </Form.Item>
  );

  const sectionTitle = (icon: ReactNode, title: string, badge?: ReactNode, hint?: string) => (
    <div style={{ marginBottom: 6 }}>
      <Text strong style={{ color: "#70a7ff", fontSize: 14 }}>
        {icon} {title}
        {badge}
      </Text>
      {hint && <div style={{ color: "#65758b", fontSize: 11, lineHeight: 1.4, marginTop: 2 }}>{hint}</div>}
    </div>
  );

  const basicModelPanel = (
    <>
      <div style={PANEL_STYLE}>
        {sectionTitle(
          <RobotOutlined />,
          "RunningHub LLM（Gemini 与多模型）",
          status && statusBadge(status.runninghub_llm_ready, "默认主模型"),
          "默认主模型，复用图片生成中的 RunningHub Enterprise-Shared API Key；默认 Gemini 3.7 Flash，也可选择网关当前开放的其他模型。",
        )}
        <Form.Item label="API 地址" name="runninghub_llm_api_base">
          <Input placeholder="https://llm.runninghub.ai/v1" />
        </Form.Item>
        <Form.Item
          label="模型"
          name="runninghub_llm_model"
          rules={[{ required: true, message: "必填" }]}
        >
          <Select
            showSearch
            allowClear={false}
            loading={runningHubModelsLoading}
            placeholder="google/gemini-3.7-flash"
            options={runningHubModels.map((model) => ({ value: model, label: model }))}
            dropdownRender={(menu) => (
              <>
                {menu}
                <Button
                  type="text"
                  block
                  loading={runningHubModelsLoading}
                  onClick={async () => {
                    setRunningHubModelsLoading(true);
                    try {
                      const result = await getRunningHubModels();
                      if (result.models?.length) setRunningHubModels(result.models);
                      result.live ? message.success("RunningHub 模型列表已更新") : message.warning(result.message || "暂时无法读取实时模型列表");
                    } finally {
                      setRunningHubModelsLoading(false);
                    }
                  }}
                >
                  刷新模型列表
                </Button>
              </>
            )}
          />
        </Form.Item>
        <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
          Key 复用“图片生成 → RunningHub”的 image_api_key；普通会员 Key 和企业独占 Key不能调用 LLM API。
        </div>
      </div>

      <div style={PANEL_STYLE}>
        {sectionTitle(
          <ThunderboltOutlined />,
          "MiniMax M3（多模态主模型）",
          status && statusBadge(status.minimax_llm_ready, "第一兜底"),
          "RunningHub 调用失败时首先降级到 MiniMax M3；API Key 复用下方「声音设计 → MiniMax」的 minimax_api_key。",
        )}
        <Form.Item label="API 地址" name="minimax_llm_api_base">
          <Input placeholder="https://api.minimaxi.com/v1" />
        </Form.Item>
        <Form.Item label="模型名" name="minimax_llm_model">
          <Input placeholder="MiniMax-M3" />
        </Form.Item>
        <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
          API Key 复用「声音设计 → MiniMax（角色音色设计）」里的 minimax_api_key，无需重复填写。
        </div>
      </div>

      <div style={PANEL_STYLE}>
        {sectionTitle(
          <RobotOutlined />,
          "Kimi LLM（文本兜底 / 高速模型）",
          status && statusBadge(status.llm_ready, "兜底"),
          "纯文字兜底位：排在 MiniMax M3 与 Qwen / DeepSeek 之后；夜间排在 DeepSeek 之后。",
        )}
        {apiKeyField("llm_api_key", "API Key", "sk-kimi-...")}
        <Form.Item label="API 地址" name="llm_api_base">
          <Input placeholder="https://api.kimi.com/coding/v1" />
        </Form.Item>
        <Form.Item label="模型名" name="llm_model" rules={[{ required: true, message: "必填" }]}>
          <Input placeholder="kimi-for-coding" />
        </Form.Item>
        <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
          可用模型：kimi-for-coding（通用）| k3（旗舰 1M 上下文）| k3-256k
        </div>
      </div>

      <div style={PANEL_STYLE}>
        {sectionTitle(
          <SafetyCertificateOutlined />,
          "DeepSeek LLM（兜底模型）",
          null,
          "纯文字降级位：夜间排在 MiniMax M3 之后（省钱），白天排最后。",
        )}
        {apiKeyField("llm_fallback_api_key", "API Key", "sk-...")}
        <Form.Item label="API 地址" name="llm_fallback_api_base">
          <Input placeholder="https://api.deepseek.com/v1" />
        </Form.Item>
        <Form.Item label="模型名" name="llm_fallback_model">
          <Input placeholder="deepseek-chat" />
        </Form.Item>
      </div>

      <div style={PANEL_STYLE}>
        {sectionTitle(
          <EyeOutlined />,
          "Qwen 千问（多模态 · 降级兜底）",
          status && statusBadge(status.qwen_ready, "可选"),
          "降级位：含图片或白天纯文字时排在 MiniMax M3 之后；夜间纯文字排在 DeepSeek 之后。参考图理解单独优先走千问（未配则回退 Kimi Vision）。",
        )}
        {apiKeyField("qwen_api_key", "API Key", "输入 DashScope API Key（sk-...）...")}
        <Form.Item label="API 地址" name="qwen_api_base">
          <Input placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1" />
        </Form.Item>
        <Form.Item label="模型名" name="qwen_model">
          <Input placeholder="qwen3.8-max" />
        </Form.Item>
        <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
          可用模型：qwen3.8-max（推荐，128K 输出）| qwen-vl-plus（看图）| qwen3-vl-flash（低价）
        </div>
      </div>

      <div style={PANEL_STYLE}>
        {sectionTitle(
          <EyeOutlined />,
          "Kimi Vision（看图理解 / 参考图分析）",
          status && statusBadge(status.vision_ready, "可选"),
          status?.vision_ready ? "" : "未配置时自动使用 LLM 文字描述代替图片分析。",
        )}
        {apiKeyField("vision_api_key", "API Key", "输入 Kimi API Key（可与 LLM 相同）...")}
        <Form.Item label="API 地址" name="vision_api_base">
          <Input placeholder="https://api.kimi.com/coding/v1" />
        </Form.Item>
        <Form.Item label="模型名" name="vision_model" rules={[{ required: true, message: "必填" }]}>
          <Input placeholder="kimi-for-coding" />
        </Form.Item>
      </div>
    </>
  );

  const imagePanel = (
    <div style={PANEL_STYLE}>
      {sectionTitle(
        <PictureOutlined />,
        "RunningHub（图片生成）",
        status && statusBadge(status.image_ready, "可选"),
      )}
      {apiKeyField("image_api_key", "API Key", "输入 Runninghub Enterprise-Shared Key...")}
      <Form.Item label="API 地址" name="image_api_base">
        <Input placeholder="https://www.runninghub.ai" />
      </Form.Item>
      <Form.Item label="图片模型预设">
        <Select
          value={IMAGE_MODEL_PRESETS.find((preset) =>
            preset.textEndpoint === selectedTextImageEndpoint
            && preset.imageEndpoint === selectedImageToImageEndpoint
          )?.value}
          placeholder="选择一个预设后，会自动填入文生图/图生图端点"
          options={IMAGE_MODEL_PRESETS.map((preset) => ({
            value: preset.value,
            label: preset.label,
          }))}
          onChange={applyImagePreset}
        />
      </Form.Item>
      <Form.Item label="文生图端点" name="image_endpoint">
        <Input placeholder="rhart-image-n-g31-flash/text-to-image（最便宜）" />
      </Form.Item>
      {longTextField(
        "asset_gen_style",
        "资产概念图风格",
        "高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，非二维插画",
        3,
      )}
      {longTextField(
        "asset_gen_system_prompt",
        "资产提示词系统指令",
        "ASSET_PROMPT_SYSTEM_V3：媒介服从项目风格、固定资产板版式、禁止文字标签、场景贴合故事空间…",
        9,
        true,
      )}
      <Form.Item label="图生图端点（默认）" name="image_to_image_endpoint">
        <Input placeholder="rhart-image-n-g31-flash/image-to-image（最便宜）" />
      </Form.Item>
      <Form.Item label="图生图备选" name="image_to_image_alt_endpoint">
        <Input placeholder="rhart-image-n-pro/text-to-image（PRO 品质）" />
      </Form.Item>
      <div style={{ fontSize: 11, color: "#546072", marginTop: -8 }}>
        资产默认图用“文生图端点”；状态资产、母图派生和构图参考图用“图生图端点”。选择预设后仍需点击保存才会生效。
      </div>
    </div>
  );

  const voicePanel = (
    <div style={PANEL_STYLE}>
      {sectionTitle(
        <AudioOutlined />,
        "MiniMax（角色音色设计）",
        status && statusBadge(status.voice_ready, "可选"),
        "根据角色音色描述生成试听音频，直接写入 V01/V02 声音资产。",
      )}
      {apiKeyField("minimax_api_key", "API Key", "输入 MiniMax API Key...")}
      <Form.Item label="API 地址" name="minimax_api_base">
        <Input placeholder="https://api.minimaxi.com" />
      </Form.Item>
    </div>
  );

  const videoPanel = (
    <div>
    <div style={PANEL_STYLE}>
      {sectionTitle(
        <VideoCameraOutlined />,
        "火山方舟（Seedance 视频生成）",
        status && statusBadge(status.ark_video_ready, "可选"),
        "无限画布视频节点默认使用 480p mini 模型生成视频。",
      )}
      {apiKeyField("ark_api_key", "API Key", "输入火山方舟 API Key...")}
      <Form.Item label="API 地址" name="ark_api_base">
        <Input placeholder="https://ark.cn-beijing.volces.com/api/v3" />
      </Form.Item>
      <Form.Item label="默认视频模型" name="ark_video_model">
        <Input placeholder="doubao-seedance-2-0-mini-260615" />
      </Form.Item>
      <Form.Item
        label="计费单价（元/百万 tokens）"
        name="ark_video_price_per_mtok"
        extra="用于本地估算视频费用。刊例价 23.00，限时 4 折为 9.2；折扣到期后请改回 23.00。"
      >
        <Input type="number" step="0.1" min="0" placeholder="9.2" />
      </Form.Item>
    </div>
    <div style={PANEL_STYLE}>
      {sectionTitle(
        <VideoCameraOutlined />,
        "RunningHub 国内站（视频生成）",
        status && statusBadge(status.runninghub_cn_video_ready, "可选"),
        "独立使用 runninghub.cn 国内线路，不会修改或复用当前 runninghub.ai 图片配置。",
      )}
      {apiKeyField("runninghub_cn_video_api_key", "国内站 API Key", "输入 RunningHub 国内站 Enterprise-Shared API Key...")}
      <Form.Item label="国内 API 地址" name="runninghub_cn_video_api_base" extra="应保持为 https://www.runninghub.cn；国内视频请求不会经过 runninghub.ai。">
        <Input readOnly placeholder="https://www.runninghub.cn" addonAfter="固定国内线路" />
      </Form.Item>
      <Form.Item label="默认国内视频模型" name="runninghub_cn_video_model">
        <Select options={[
          { value: "seedance-2.0-mini", label: "Seedance 2.0 Mini（默认省钱）" },
          { value: "seedance-2.0", label: "Seedance 2.0 标准版（高质量）" },
          { value: "minimax-h3", label: "MiniMax H3 / Hailuo-03（多模态）" },
          { value: "wan-3.0", label: "Wan 3.0（参考生视频）" },
        ]} />
      </Form.Item>
      <div style={{ fontSize: 11, color: "#94a3b8", lineHeight: 1.7 }}>
        这里只设置国内站默认模型；每次生成时的具体模型请在：<b style={{ color: "#c4b5fd" }}>无限画布 → 选中视频节点 → 节点底部的视频生成模型</b> 中切换。
      </div>
    </div>
    </div>
  );

  const promptPanel = (
    <div style={PANEL_STYLE}>
      {sectionTitle(<EditOutlined />, "主 Seedance Skill", null, "这里是平台的主提示词规则，决定输出结构、资产引用、时长与音频硬规则。")}
      <Form.Item
        label="视频提示词生成模式"
        name="prompt_detail_mode"
        extra="决定生成视频提示词时使用精简 / 标准 / 电影哪种结构。“电影”会完整展开分镜、摄影机、表演、灯光、材质等全部区块，最详细也最耗 tokens。"
      >
        <Select
          options={[
            { value: "电影", label: "电影模式（完整结构，最详细）" },
            { value: "标准", label: "标准模式（6–9 个区块）" },
            { value: "精简", label: "精简模式（4–6 个区块，最省）" },
            { value: "auto", label: "自动（按任务复杂度选择）" },
          ]}
        />
      </Form.Item>
      <Button
        type="primary"
        ghost
        icon={<EditOutlined />}
        onClick={() => {
          onClose();
          navigate("/skill-editor");
        }}
      >
        编辑主 Seedance Skill
      </Button>
    </div>
  );

  const directingSkillPanel = (
    <div className="settings-skill-panel">
      {sectionTitle(<VideoCameraOutlined />, "导演 Skill", null, "独立存放摄影、构图、调度和表演方法；不会覆盖主 Seedance Skill 的硬规则。")}
      <DirectingSkillManager compact />
    </div>
  );

  const videoPromptSkillPanel = (
    <div className="settings-skill-panel">
      {sectionTitle(<EditOutlined />, "视频生成 Skill", null, "控制动画、实拍或自定义项目的视频提示词写法；在提示词生成页按项目选择。")}
      <VideoPromptSkillManager compact />
    </div>
  );

  const artDirectionSkillPanel = (
    <div className="settings-skill-panel">
      {sectionTitle(<BgColorsOutlined />, "美术指导 Skill", null, "控制起草美术定调提示词（光位/主色调/色温/氛围）的写法；在美术定调页按项目选择。")}
      <ArtDirectionSkillManager compact />
    </div>
  );

  const assetStyleSkillPanel = (
    <div className="settings-skill-panel">
      {sectionTitle(<PictureOutlined />, "资产风格 Skill", null, "控制角色、场景、道具和载具生成时的统一视觉语言；在资产设定页按项目选择。")}
      <AssetStyleSkillManager compact />
    </div>
  );
  const videoReverseSkillPanel = (<VideoReverseSkillManager />);

  const settingsContent = fetching ? (
    <div style={{ textAlign: "center", padding: 56 }}><Spin /></div>
  ) : (
    <Form form={form} layout="vertical" style={{ flex: "1 1 auto", minHeight: 0, display: "flex", flexDirection: "column" }}>
      <Tabs
        className="settings-tabs"
        tabPosition="left"
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          { key: "basic", label: "基础模型", children: <div className="settings-tab-content">{basicModelPanel}</div> },
          { key: "image", label: "图片生成", children: <div className="settings-tab-content">{imagePanel}</div> },
          { key: "voice", label: "声音设计", children: <div className="settings-tab-content">{voicePanel}</div> },
          { key: "video", label: "视频生成", children: <div className="settings-tab-content">{videoPanel}</div> },
          { key: "prompt", label: "提示词系统", children: <div className="settings-tab-content">{promptPanel}</div> },
          { key: "video-prompt-skill", label: "视频 Skill", children: <div className="settings-tab-content">{videoPromptSkillPanel}</div> },
          { key: "video-reverse-skill", label: "视频反推 Skill", children: <div className="settings-tab-content">{videoReverseSkillPanel}</div> },
          { key: "art-direction-skill", label: "美术指导 Skill", children: <div className="settings-tab-content">{artDirectionSkillPanel}</div> },
          { key: "asset-style-skill", label: "资产风格 Skill", children: <div className="settings-tab-content">{assetStyleSkillPanel}</div> },
          { key: "directing-skill", label: "导演 Skill", children: <div className="settings-tab-content">{directingSkillPanel}</div> },
        ]}
        style={{ flex: "1 1 auto", minHeight: 0 }}
        tabBarStyle={{
          width: pageMode ? 168 : 132,
          paddingTop: 8,
          background: "#0f131b",
          borderRight: "1px solid var(--border-default)",
        }}
      />
    </Form>
  );

  const largeEditorModal = (
    <Modal
      title={largeEditor?.title || "放大编辑"}
      open={!!largeEditor}
      onCancel={() => setLargeEditor(null)}
      footer={null}
      width="min(980px, 92vw)"
      destroyOnClose
      styles={{ body: { maxHeight: "calc(100vh - 150px)", overflowY: "auto" } }}
    >
      <Input.TextArea
        value={largeEditor?.value || ""}
        onChange={(e) => {
          const value = e.target.value;
          setLargeEditor((prev) => prev ? { ...prev, value } : prev);
          if (largeEditor) form.setFieldValue(largeEditor.field, value);
        }}
        autoSize={false}
        style={{
          height: "min(62vh, 620px)",
          fontSize: largeEditor?.monospace ? 12 : 13,
          fontFamily: largeEditor?.monospace ? "monospace" : undefined,
          lineHeight: 1.7,
        }}
      />
    </Modal>
  );

  if (pageMode) {
    return (
      <div className="page-enter workspace-page settings-page">
        <div className="settings-page-header">
          <div>
            <Typography.Title level={2} style={{ margin: 0 }}><SettingOutlined /> 设置</Typography.Title>
            <Text type="secondary">管理模型服务、生成能力与制作 Skill</Text>
          </div>
          <Space>
            <Button onClick={onClose}>返回</Button>
            <Button type="primary" onClick={handleSave} loading={loading}>保存设置</Button>
          </Space>
        </div>
        <div className="settings-page-panel">{settingsContent}</div>
        {largeEditorModal}
      </div>
    );
  }

  return (
    <>
      <Modal
        className="settings-modal"
        title={<><SettingOutlined style={{ marginRight: 8 }} />设置</>}
        open={open}
        onCancel={onClose}
        width={760}
        centered
        destroyOnClose
        footer={
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" onClick={handleSave} loading={loading}>保存</Button>
          </Space>
        }
        styles={{
          body: { padding: 0, background: "var(--bg-app)", overflow: "hidden", display: "flex", flexDirection: "column", height: "min(68vh, 620px)", minHeight: 0 },
          header: { borderBottom: "1px solid var(--border-default)" },
          footer: { borderTop: "1px solid var(--border-default)", marginTop: 0, paddingTop: 10 },
        }}
      >
        {settingsContent}
      </Modal>
      {largeEditorModal}
    </>
  );
}
