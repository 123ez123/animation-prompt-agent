# DeepSeek 兜底模型对接文档

## 项目用途

DeepSeek 在本项目中作为文字任务兜底：

- Kimi 文本调用失败时自动切到 DeepSeek。
- 适合纯文本：剧本拆分、补写导演阐述、修正 JSON、整理提示词。
- 不适合当前项目里的图片参考任务，因为项目代码已判断：含图片消息不降级到 DeepSeek。

## 官方接入方式

官方文档：

- https://api-docs.deepseek.com/zh-cn/
- https://api-docs.deepseek.com/api/create-chat-completion

官方配置：

```env
DEEPSEEK_API_KEY=你的_key
DEEPSEEK_API_BASE=https://api.deepseek.com
```

OpenAI SDK Python 示例：

```python
from openai import OpenAI

client = OpenAI(
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url="https://api.deepseek.com",
)

response = client.chat.completions.create(
    model="deepseek-v4-flash",
    messages=[
        {"role": "system", "content": "你是严谨的 JSON 修复助手。"},
        {"role": "user", "content": "请修复这个 JSON。"}
    ],
    stream=False,
)
```

## 本项目当前配置

```env
LLM_FALLBACK_API_KEY=
LLM_FALLBACK_API_BASE=https://api.deepseek.com/v1
LLM_FALLBACK_MODEL=deepseek-chat
```

调用代码：

- `backend/app/services/ai_clients.py` -> `LLMClient._get_fallback_client`
- `backend/app/services/ai_clients.py` -> `LLMClient.chat`

## 上线建议

官方当前模型名包含：

- `deepseek-v4-flash`
- `deepseek-v4-pro`

建议把项目默认值更新为：

```env
LLM_FALLBACK_API_BASE=https://api.deepseek.com
LLM_FALLBACK_MODEL=deepseek-v4-flash
```

保守做法：

- 先在测试环境验证。
- 如果 OpenAI SDK 对 `/v1` 兼容无问题，也可以继续用 `https://api.deepseek.com/v1`。
- 关键是把旧模型 `deepseek-chat` 迁移掉，避免未来官方兼容变化。
