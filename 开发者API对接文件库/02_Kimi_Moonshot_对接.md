# Kimi / Moonshot 对接文档

## 项目用途

在动画预生产工具中，Kimi 适合承担：

- 剧本结构分析：分场、分段、提取角色 / 场景 / 道具。
- 导演阐述：把段落转成镜头目标、情绪、表演、视觉重点。
- 看图写视频提示词：完整剧本 + 段落 + 资产参考图 -> 生成含资产标注的视频提示词。
- 多模态理解：读取角色图、场景图、道具图，补充一致性描述。

## 官方接入方式

官方文档：

- https://platform.kimi.ai/docs/api/overview
- https://platform.kimi.ai/docs/llms.txt

官方标准配置：

```env
MOONSHOT_API_KEY=你的_key
MOONSHOT_API_BASE=https://api.moonshot.ai/v1
```

OpenAI SDK Python 示例：

```python
from openai import OpenAI

client = OpenAI(
    api_key=os.environ["MOONSHOT_API_KEY"],
    base_url="https://api.moonshot.ai/v1",
)

response = client.chat.completions.create(
    model="kimi-k3",
    messages=[
        {"role": "system", "content": "你是动画预生产导演助理。"},
        {"role": "user", "content": "请把这个剧本拆成可生成视频的分镜段落。"}
    ],
)
```

## 本项目当前配置

本项目实际变量：

```env
LLM_API_KEY=
LLM_API_BASE=https://api.kimi.com/coding/v1
LLM_MODEL=kimi-for-coding

VISION_API_KEY=
VISION_API_BASE=https://api.kimi.com/coding/v1
VISION_MODEL=kimi-for-coding
```

调用代码：

- `backend/app/services/ai_clients.py` -> `LLMClient`
- `backend/app/services/ai_clients.py` -> `VisionClient`

## 多模态消息格式

本项目使用 OpenAI 兼容多模态格式：

```python
messages = [
    {
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": image_url}},
            {"type": "text", "text": "请描述这张资产图，并用于生成视频提示词。"},
        ],
    }
]
```

## 动画项目建议

推荐分两类提示词：

1. 剧本分析 prompt：要求 JSON 输出，字段固定。
2. 看图写视频 prompt：要求保留资产视觉特征，明确镜头、动作、光线、构图和时长。

关键约束：

- 不要让模型自由增加过多资产。
- 每段视频提示词应限制在目标视频模型时长内，例如 4-15 秒。
- 输出 JSON 后必须做字段校验，避免“任务成功但内容为空”。
