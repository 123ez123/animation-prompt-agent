# API Keys 私有文件模板

复制为：

`00_API_KEYS.private.md`

该文件必须保持在 `.gitignore` 中，不要提交。

```env
# Kimi / Moonshot
LLM_API_KEY=
LLM_API_BASE=https://api.moonshot.ai/v1
LLM_MODEL=kimi-k3

VISION_API_KEY=
VISION_API_BASE=https://api.moonshot.ai/v1
VISION_MODEL=kimi-k3

# DeepSeek
LLM_FALLBACK_API_KEY=
LLM_FALLBACK_API_BASE=https://api.deepseek.com
LLM_FALLBACK_MODEL=deepseek-v4-flash

# RunningHub
IMAGE_API_KEY=
IMAGE_API_BASE=https://www.runninghub.ai
IMAGE_ENDPOINT=
IMAGE_TO_IMAGE_ENDPOINT=
IMAGE_TO_IMAGE_ALT_ENDPOINT=

# Fish Audio
FISH_API_KEY=
FISH_API_BASE=https://api.fish.audio
FISH_TTS_MODEL=s2-pro
```

说明：

- 本项目运行时实际读取 `backend/.env` 和 `data/settings.json`。
- 如果把文档发给 AI，只发 `.example.md` 或脱敏版；不要发真实 Key。
