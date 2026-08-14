# 动画电影工作者 API 选型清单

目标：围绕“剧本 -> 分镜 -> 资产 -> 构图 -> 视频 -> 配音 -> 样片”建立可扩展 API 管线。

## 当前已接

| 环节 | 服务 | 用途 | 状态 |
|---|---|---|---|
| 剧本分析 | Kimi | 分段、导演阐述、资产抽取 | 已接 |
| 看图写提示词 | Kimi Vision | 资产图 + 剧本 -> 视频提示词 | 已接 |
| 文字兜底 | DeepSeek | Kimi 文本失败后兜底 | 已接 |
| 构图图片 | RunningHub | 分镜图生成 | 已接 |

## 建议新增

| 环节 | 服务 | 用途 | 优先级 |
|---|---|---|---|
| 角色配音 | Fish Audio TTS | 生成角色对白 mp3 | 高 |
| 角色声线库 | Fish Audio Voice Model | 固定角色声音 | 高 |
| 语音转文字 | Fish Audio ASR | 口述创作、试音转写 | 中 |
| 图生视频 | RunningHub 视频模型 | 分镜图转动态镜头 | 高 |
| 参考生视频 | RunningHub reference-to-video | 保持角色、场景、道具一致性 | 高 |
| 工作流 API | RunningHub Workflow / ComfyUI | 固定风格和后处理 | 中 |

## 建议开发顺序

1. 先把 Fish Audio TTS 接入到分镜节点：每个分镜可以生成对白音频。
2. 再给角色资产增加 `voice_model_id` 字段：让角色声音稳定。
3. 再接 RunningHub 图生视频：分镜图 + 视频提示词 -> 片段视频。
4. 最后做“样片导出”：图片、音频、视频按段落合成时间线。

## API 设计建议

后端新增路由：

```text
POST /api/projects/{pid}/audio/tts
POST /api/projects/{pid}/audio/asr
POST /api/projects/{pid}/assets/{aid}/voice-model
GET  /api/projects/{pid}/audio/{file}
```

保存目录建议：

```text
data/projects/{pid}/audio/
data/projects/{pid}/voice/
```

错误处理要求：

- 所有外部任务必须保存 `job_id` 或 `task_id`。
- 前端必须显示：未开始 / 生成中 / 成功 / 失败 / 可重试。
- 不允许“接口返回 success 但实际 count=0”时显示成功。
