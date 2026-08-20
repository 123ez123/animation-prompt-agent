import { Modal, Space, Button, Typography } from "antd";

type ProviderKind = "llm" | "image" | "voice" | "video" | "vision" | "unknown";
type ErrorKind = "missing_key" | "invalid_key" | "insufficient_balance" | "model_limit" | "portrait_permission" | "rate_limit" | "unknown";

interface FriendlyApiError {
  kind: ErrorKind;
  provider: ProviderKind;
  title: string;
  message: string;
  rechargeUrl?: string;
  apiKeyUrl?: string;
  activationUrl?: string;
  taskUrl?: string;
}

const PROVIDER_LINKS: Record<ProviderKind, { name: string; rechargeUrl?: string; apiKeyUrl?: string; activationUrl?: string; taskUrl?: string }> = {
  llm: {
    name: "文本模型",
    rechargeUrl: "https://platform.moonshot.cn/console/account",
    apiKeyUrl: "https://platform.moonshot.cn/console/api-keys",
  },
  vision: {
    name: "看图模型",
    rechargeUrl: "https://platform.moonshot.cn/console/account",
    apiKeyUrl: "https://platform.moonshot.cn/console/api-keys",
  },
  image: {
    name: "RunningHub 图片生成",
    rechargeUrl: "https://www.runninghub.ai/account",
    apiKeyUrl: "https://www.runninghub.ai/account",
    taskUrl: "https://www.runninghub.ai/zh-cn/bill-task?tab=detail",
  },
  voice: {
    name: "MiniMax 音色设计",
    rechargeUrl: "https://platform.minimaxi.com/user-center/basic-information",
    apiKeyUrl: "https://platform.minimaxi.com/user-center/basic-information/interface-key",
  },
  video: {
    name: "火山方舟视频生成",
    rechargeUrl: "https://console.volcengine.com/ark/region:ark+cn-beijing/billing",
    apiKeyUrl: "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
    activationUrl: "https://console.volcengine.com/ark/region:cn-beijing/openManagement",
  },
  unknown: { name: "AI 服务" },
};

let lastModalSignature = "";
let lastModalAt = 0;

function extractErrorText(error: unknown): string {
  const anyError = error as any;
  const detail = anyError?.response?.data?.detail ?? anyError?.response?.data?.error ?? anyError?.error;
  if (typeof detail === "string") return detail;
  if (detail) return JSON.stringify(detail);
  if (typeof anyError?.message === "string") return anyError.message;
  if (typeof error === "string") return error;
  return "未知错误";
}

function inferProvider(text: string, fallback?: ProviderKind): ProviderKind {
  const raw = text.toLowerCase();
  if (fallback) return fallback;
  if (/runninghub|图片|image/.test(raw)) return "image";
  if (/minimax|音色|voice/.test(raw)) return "voice";
  if (/火山|方舟|ark|seedance|video|视频/.test(raw)) return "video";
  if (/vision|多模态|看图/.test(raw)) return "vision";
  if (/kimi|deepseek|llm|提示词|分析/.test(raw)) return "llm";
  return "unknown";
}

function inferErrorKind(text: string): ErrorKind {
  const raw = text.toLowerCase();
  if (/未配置|missing|empty|no api key|api key.*required|key.*not.*set/.test(raw)) return "missing_key";
  if (/401|403|unauthori[sz]ed|forbidden|invalid.*key|api key.*invalid|鉴权|认证|无效|签名|permission denied/.test(raw)) {
    return "invalid_key";
  }
  if (/余额|欠费|充值|quota|insufficient|balance|billing|credit|payment|额度不足|余额不足/.test(raw)) {
    return "insufficient_balance";
  }
  if (/setlimitexceeded|safe experience mode|安心体验|推理调用限制|inference limit|model activation/.test(raw)) {
    return "model_limit";
  }
  if (/inputimagesensitivecontentdetected|privacyinformation|可能包含真人|real person|肖像/.test(raw)) {
    return "portrait_permission";
  }
  if (/429|rate limit|too many requests|限流|频率/.test(raw)) return "rate_limit";
  return "unknown";
}

export function getApiErrorMessage(error: unknown): string {
  return extractErrorText(error);
}

export function classifyApiError(error: unknown, providerHint?: ProviderKind): FriendlyApiError | null {
  const rawMessage = extractErrorText(error);
  const provider = inferProvider(rawMessage, providerHint);
  const kind = inferErrorKind(rawMessage);
  if (kind === "unknown" && provider === "unknown") return null;

  const links = PROVIDER_LINKS[provider];
  const providerName = links.name;
  const titleMap: Record<ErrorKind, string> = {
    missing_key: `${providerName} API Key 未配置`,
    invalid_key: `${providerName} API Key 可能无效`,
    insufficient_balance: `${providerName} 余额或额度不足`,
    model_limit: `${providerName} 模型调用限制已触发`,
    portrait_permission: `${providerName} 参考图需要肖像授权`,
    rate_limit: `${providerName} 请求太频繁`,
    unknown: `${providerName} 调用失败`,
  };
  const messageMap: Record<ErrorKind, string> = {
    missing_key: "请先在设置里填写对应 API Key，再重新生成。",
    invalid_key: "请检查 API Key 是否复制完整、是否启用、是否填在了正确服务里。",
    insufficient_balance: "请先到服务商后台充值或开通额度，再回到这里重新生成。",
    model_limit: "模型服务已被平台的安心体验模式或推理限额暂停，请到火山方舟开通管理里调整或关闭限制。",
    portrait_permission: "火山方舟将当前参考图判定为可能包含真人肖像，已在创建任务前拦截。请在火山方舟完成相应肖像授权，或替换为不含人脸的参考素材后再试。",
    rate_limit: "服务商暂时限流，可以稍等一会儿再试；如果频繁出现，建议检查套餐额度。",
    unknown: "服务商返回了错误，下面保留原始信息，方便排查。",
  };

  return {
    kind,
    provider,
    title: titleMap[kind],
    message: messageMap[kind],
    rechargeUrl: links.rechargeUrl,
    apiKeyUrl: links.apiKeyUrl,
    activationUrl: links.activationUrl,
    taskUrl: links.taskUrl,
  };
}

export function showApiErrorModal(error: unknown, providerHint?: ProviderKind, fallbackMessage = "操作失败") {
  const friendly = classifyApiError(error, providerHint);
  const rawMessage = extractErrorText(error);
  if (!friendly) return false;

  const signature = `${friendly.provider}:${friendly.kind}:${rawMessage.slice(0, 80)}`;
  const now = Date.now();
  if (signature === lastModalSignature && now - lastModalAt < 3000) return true;
  lastModalSignature = signature;
  lastModalAt = now;

  Modal.error({
    title: friendly.title,
    width: 560,
    content: (
      <div>
        <Typography.Paragraph style={{ marginBottom: 10 }}>
          {friendly.message}
        </Typography.Paragraph>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, whiteSpace: "pre-wrap" }}>
          原始错误：{rawMessage || fallbackMessage}
        </Typography.Paragraph>
        <Space wrap>
          {friendly.provider === "image" ? <>
            <Button type="primary" onClick={() => window.open(friendly.taskUrl, "_blank", "noopener,noreferrer")}>
              查看任务
            </Button>
            <Button onClick={() => window.dispatchEvent(new CustomEvent("open-task-center", { detail: { tab: "logs" } }))}>
              查看日志
            </Button>
          </> : <>
            <Button
              type="primary"
              onClick={() => window.dispatchEvent(new CustomEvent("open-app-settings", { detail: { tab: friendly.provider } }))}
            >
              打开设置
            </Button>
            {friendly.rechargeUrl && (
              <Button onClick={() => window.open(friendly.rechargeUrl, "_blank", "noopener,noreferrer")}>
                去充值
              </Button>
            )}
            {friendly.apiKeyUrl && (
              <Button onClick={() => window.open(friendly.apiKeyUrl, "_blank", "noopener,noreferrer")}>
                获取 API Key
              </Button>
            )}
            {friendly.activationUrl && (
              <Button onClick={() => window.open(friendly.activationUrl, "_blank", "noopener,noreferrer")}>
                模型开通管理
              </Button>
            )}
          </>}
        </Space>
      </div>
    ),
    okText: "知道了",
  });
  return true;
}
