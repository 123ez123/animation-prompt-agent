# RunningHub 国内视频模型接入

此通道与现有 `runninghub.ai` 图片生成、RunningHub LLM 以及火山方舟视频通道相互独立。国内视频请求固定使用 `runninghub.cn` 域名，配置错误为海外域名时设置接口会明确拒绝保存。

## 配置

可在“设置 → 视频生成 → RunningHub 国内站”填写国内站 Enterprise-Shared API Key；也可以通过环境变量配置：

```env
RUNNINGHUB_CN_VIDEO_API_KEY=your-runninghub-cn-enterprise-shared-key
RUNNINGHUB_CN_VIDEO_API_BASE=https://www.runninghub.cn
RUNNINGHUB_CN_VIDEO_MODEL=seedance-2.0-mini
```

不要把真实 Key 提交到版本库。图片通道继续使用 `IMAGE_API_KEY` 和 `https://www.runninghub.ai`，两者不会互相覆盖。

## 画布使用

在无限画布中选中视频节点，在“视频生成模型”中选择：

- RunningHub 国内 · Seedance 2.0 Mini（默认 480p，低成本）
- RunningHub 国内 · Seedance 2.0 标准版
- RunningHub 国内 · MiniMax H3
- RunningHub 国内 · Wan 3.0

Seedance 2.0 与 MiniMax H3 支持无参考素材的文生视频，也支持图片、视频和音频参考。当前接入的 Wan 3.0 是“参考生视频”接口，至少需要一项参考素材。平台会把本地素材先上传到国内站，再提交异步任务；成功后下载生成视频到项目存储。

分辨率按模型能力分别展示：Seedance 2.0 Mini 提供 480p / 720p（默认 480p 以控制成本），Seedance 2.0 标准版提供 480p / 720p / 1080p，MiniMax H3 固定 2K，Wan 3.0 提供 480p / 720p / 1080p。RunningHub 的产品计费页还区分 1080p 原生与 720p 超分 1080p；当前标准模型公开 API 只使用 `resolution: "1080p"`，因此平台不发送未经该 API 文档确认的“1080p 原生”自定义枚举。

## API 映射

| 模型 | 国内标准模型端点 |
|---|---|
| Seedance 2.0 Mini | `/openapi/v2/rhart-video/sparkvideo-2.0-mini/multimodal-video` |
| Seedance 2.0 标准版 | `/openapi/v2/rhart-video/sparkvideo-2.0/multimodal-video` |
| MiniMax H3 | `/openapi/v2/minimax/hailuo-h3/multimodal-to-video` |
| Wan 3.0 | `/openapi/v2/alibaba/wan-3.0/reference-to-video` |
| 任务查询 | `/openapi/v2/query` |

接口依据：[RunningHub 国内 API 文档](https://www.runninghub.cn/runninghub-api-doc-cn/)。
