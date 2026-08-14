# 本项目现有 API 配置总览

## 代码位置

- 配置读取：`backend/app/config.py`
- AI 客户端：`backend/app/services/ai_clients.py`
- 设置接口：`backend/app/routers/settings.py`
- 前端设置弹窗：`frontend/src/components/layout/SettingsModal.tsx`
- 前端 API 封装：`frontend/src/api/client.ts`

## 当前项目调用链

```mermaid
flowchart LR
  A["用户输入剧本"] --> B["Kimi LLM 分析剧本"]
  B --> C["生成分段 / 导演阐述 / 资产清单"]
  C --> D["资产管理：上传或生成参考图"]
  D --> E["Kimi Vision + LLM 生成视频提示词"]
  E --> F["RunningHub 图片模型生成分镜构图"]
  F --> G["画布保存节点和资产连线"]
  B -. "文字任务失败时" .-> H["DeepSeek 兜底"]
```

## 环境变量

本项目新版变量名：

```env
LLM_API_KEY=
LLM_API_BASE=
LLM_MODEL=

LLM_FALLBACK_API_KEY=
LLM_FALLBACK_API_BASE=
LLM_FALLBACK_MODEL=

VISION_API_KEY=
VISION_API_BASE=
VISION_MODEL=

IMAGE_API_KEY=
IMAGE_API_BASE=
IMAGE_ENDPOINT=
IMAGE_TO_IMAGE_ENDPOINT=
IMAGE_TO_IMAGE_ALT_ENDPOINT=
```

兼容旧变量名：

```env
RUNNINGHUB_API_KEY -> LLM_API_KEY
RUNNINGHUB_LLM_MODEL -> LLM_MODEL
RUNNINGHUB_IMAGE_ENDPOINT -> IMAGE_ENDPOINT
RUNNINGHUB_IMAGE_TO_IMAGE_ENDPOINT -> IMAGE_TO_IMAGE_ENDPOINT
RUNNINGHUB_IMAGE_TO_IMAGE_ALT_ENDPOINT -> IMAGE_TO_IMAGE_ALT_ENDPOINT
```

## 当前默认值

来自 `backend/app/config.py`：

```env
LLM_API_BASE=https://api.kimi.com/coding/v1
LLM_MODEL=kimi-for-coding

LLM_FALLBACK_API_BASE=https://api.deepseek.com/v1
LLM_FALLBACK_MODEL=deepseek-chat

VISION_API_BASE=https://api.kimi.com/coding/v1
VISION_MODEL=kimi-for-coding

IMAGE_API_BASE=https://www.runninghub.ai
IMAGE_ENDPOINT=rhart-image-n-g31-flash/text-to-image
IMAGE_TO_IMAGE_ENDPOINT=rhart-image-n-g31-flash/image-to-image
IMAGE_TO_IMAGE_ALT_ENDPOINT=rhart-image-n-pro/text-to-image
```

注意：

- 官方 Kimi Open Platform 文档的标准地址是 `https://api.moonshot.ai/v1`。
- 当前项目使用的是 Kimi Coding 地址 `https://api.kimi.com/coding/v1`，这是项目已有配置；如迁移到 Moonshot Open Platform，需要同步测试模型名和参数。
- 官方 DeepSeek 当前推荐模型为 `deepseek-v4-flash` / `deepseek-v4-pro`；当前项目仍默认 `deepseek-chat`，后续上线建议更新。
- RunningHub 已确认使用国际站：`IMAGE_API_BASE=https://www.runninghub.ai`。
- RunningHub 实际方法：`POST {IMAGE_API_BASE}/openapi/v2/{endpoint}` 提交任务，`POST {IMAGE_API_BASE}/openapi/v2/query` 按 `taskId` 轮询结果。

## 密钥状态

已检查 `backend/.env`：主要 Key 和 endpoint 均已有值。

真实 Key 已复制到本地私有文件：

`开发者API对接文件库/00_API_KEYS.private.md`

该文件已加入 `.gitignore`，不要上传。
