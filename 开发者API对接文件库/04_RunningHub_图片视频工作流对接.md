# RunningHub 图片 / 视频 / 工作流对接文档

## 项目用途

RunningHub 在动画预生产中适合承担：

- 分镜构图图生成：text-to-image。
- 带角色 / 场景 / 道具参考图的构图生成：image-to-image 或 reference-to-image。
- 后续可扩展：image-to-video、reference-to-video、Seedance、Kling、Vidu、海螺等视频模型。
- 复杂管线：ComfyUI 工作流 API。

## 官方文档

- 国际站：https://www.runninghub.ai/
- 国际站 API 文档：https://www.runninghub.ai/runninghub-api-doc-en/
- 任务查询 V2 文档：https://www.runninghub.ai/runninghub-api-doc-en/api-425767807

本项目使用 RunningHub 国际站，不使用国内站作为主配置。

官方关键规则：

- API 类型：模型 API、AI 应用 API、工作流 API、LLM API。
- 模型 / AI 应用 / 工作流通常是任务式流程：

```text
提交任务 -> 获取 taskId -> 查询任务状态 -> 获取结果
```

- 模型 API 和 LLM API 只支持企业级-共享 API Key。
- AI 应用 API / 工作流 API 可使用消费级-会员、企业级-共享、企业级-独占 Key，具体以控制台权益为准。

## 本项目当前配置

```env
IMAGE_API_KEY=
IMAGE_API_BASE=https://www.runninghub.ai
IMAGE_ENDPOINT=rhart-image-n-g31-flash/text-to-image
IMAGE_TO_IMAGE_ENDPOINT=rhart-image-n-g31-flash/image-to-image
IMAGE_TO_IMAGE_ALT_ENDPOINT=rhart-image-n-pro/text-to-image
```

已从项目代码确认：当前项目已经按国际站方式接通，真实调用以 `backend/app/config.py` 和 `backend/app/services/ai_clients.py` 为准。

调用代码：

- `backend/app/services/ai_clients.py` -> `ImageGenClient`
- `submit_task()`：提交任务。
- `poll_task()`：轮询任务结果。
- `generate_image()`：文生图。
- `generate_image_to_image()`：图生图。
- `backend/app/routers/assets.py`：资产概念图生成，调用 `generate_image()`。
- `backend/app/routers/storyboard.py`：分镜构图生成；有资产 / 画布参考图时调用 `generate_image_to_image()`，无参考图时调用 `generate_image()`。
- `frontend/src/components/layout/SettingsModal.tsx`：设置页可填写 RunningHub API 地址、文生图端点、图生图端点。

## 本项目实际对接方法

### 1. 鉴权

项目代码使用 Bearer Token：

```http
Authorization: Bearer <IMAGE_API_KEY>
Content-Type: application/json
```

密钥来自：

```text
backend/.env -> IMAGE_API_KEY
或
data/settings.json -> image_api_key
```

### 2. 提交任务

代码位置：`backend/app/services/ai_clients.py`

```python
url = f"{IMAGE_API_BASE}/openapi/v2/{endpoint}"
resp = await client.post(url, headers=headers, json=payload)
```

当前国际站展开：

```text
POST https://www.runninghub.ai/openapi/v2/rhart-image-n-g31-flash/text-to-image
POST https://www.runninghub.ai/openapi/v2/rhart-image-n-g31-flash/image-to-image
```

接口返回中项目会读取：

```python
task_id = data.get("taskId") or data.get("data", {}).get("taskId", "")
```

### 3. 轮询任务

代码位置：`ImageGenClient.poll_task()`

```text
POST https://www.runninghub.ai/openapi/v2/query
```

请求体：

```json
{
  "taskId": "runninghub-task-id"
}
```

项目认为这些状态是终态：

```text
SUCCESS / FAILED / CANCEL
```

默认轮询策略：

```text
最多等待 300 秒
每 3 秒查询一次
```

### 4. 结果解析

项目读取：

```python
urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
```

如果没有 URL，会报错：

```text
Runninghub 返回结果中未找到图片 URL
```

生成成功后，项目会把远端图片下载到本地 / 存储后端：

```text
资产图：data/projects/{pid}/assets/...
分镜图：data/projects/{pid}/storyboard/{segment_id}-{job_id}.jpg
```

这是必要步骤，因为 RunningHub 远端结果 URL 有有效期。

## 项目当前请求格式

文生图：

```json
{
  "prompt": "16:9 动画分镜图，清爽明亮二维动画风格...",
  "aspectRatio": "16:9",
  "resolution": "2k"
}
```

图生图：

```json
{
  "imageUrls": ["https://example.com/reference.png"],
  "prompt": "保留参考图主体视觉特征，生成动画分镜构图...",
  "aspectRatio": "16:9",
  "resolution": "2k"
}
```

提交端点拼接规则：

```python
url = f"{IMAGE_API_BASE}/openapi/v2/{endpoint}"
```

轮询端点：

```text
POST {IMAGE_API_BASE}/openapi/v2/query
```

当前国际站实际展开为：

```text
POST https://www.runninghub.ai/openapi/v2/query
```

鉴权头：

```http
Authorization: Bearer <IMAGE_API_KEY>
Content-Type: application/json
```

## 文件上传

RunningHub 官方示例提到文件上传 V2：

```text
POST {IMAGE_API_BASE}/openapi/v2/media/upload/binary
Authorization: Bearer [Your API KEY]
form file=@/path/to/image.png
```

当前国际站实际展开为：

```text
POST https://www.runninghub.ai/openapi/v2/media/upload/binary
```

上传返回的 URL 有有效期限制。项目应在生成结果后尽快下载到本地。

## 动画电影建议扩展

优先接入顺序：

1. 图片：文生图 / 图生图，解决分镜构图。
2. 视频：图生视频，使用分镜图驱动动态镜头。
3. 多参考视频：角色 / 场景 / 道具参考保持一致性。
4. 工作流 API：把固定风格、角色一致性、后处理做成工作流。

上线注意：

- 每个任务必须保存 `taskId`，前端显示状态。
- 超时和失败要可重试。
- 结果 URL 必须下载到本地，避免远端过期。
- 批量生成要限制并发，避免余额和队列失控。
