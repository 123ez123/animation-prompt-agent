# Fish Audio 动画配音 / 语音 API 对接文档

## 项目用途

Fish Audio 适合补齐动画电影制作中的声音环节：

- 角色配音：文本转语音 TTS。
- 角色固定声线：声音克隆 / 创建 voice model。
- 分镜样片：按段落生成临时对白音频。
- 口型前期：先生成对白音频，再交给视频 / 口型工具。
- 语音转文字：把临时录音、演员试音、参考对白转文字。

## 官方文档

- API Introduction：https://docs.fish.audio/api-reference/introduction
- Quick Start：https://docs.fish.audio/developer-guide/getting-started/quickstart
- Text to Speech：https://docs.fish.audio/api-reference/endpoint/openapi-v1/text-to-speech
- Speech to Text：https://docs.fish.audio/api-reference/endpoint/openapi-v1/speech-to-text
- Create Voice Model：https://docs.fish.audio/api-reference/endpoint/model/create-model
- List Models：https://docs.fish.audio/api-reference/endpoint/model/list-models
- OpenAPI Schema：https://api.fish.audio/openapi.json
- API Key 页面：https://fish.audio/app/api-keys/

官方关键规则：

- API Key 从 Fish Audio Dashboard / API Keys 页面创建。
- 官方建议把 Key 放在环境变量，不要提交到版本库。
- Fish Audio 提供标准 OpenAPI Schema，后续让 AI 写代码时应提供 `https://api.fish.audio/openapi.json`。

## 环境变量建议

```env
FISH_API_KEY=
FISH_API_BASE=https://api.fish.audio
FISH_TTS_MODEL=s2-pro
```

注意：官方文档示例中也出现过 `s2.1-pro-free`。实际可用模型以 Fish Audio 控制台和模型文档为准。

## TTS：文本转语音

端点：

```text
POST https://api.fish.audio/v1/tts
```

Headers：

```http
Authorization: Bearer <FISH_API_KEY>
Content-Type: application/json
model: s2-pro
```

基础请求：

```json
{
  "text": "小雨看着灯塔说：我终于找到这封信的主人了。",
  "format": "mp3"
}
```

带角色声线：

```json
{
  "text": "我终于找到这封信的主人了。",
  "reference_id": "voice-model-id",
  "temperature": 0.7,
  "top_p": 0.7,
  "prosody": {
    "speed": 1,
    "volume": 0,
    "normalize_loudness": true
  },
  "format": "mp3",
  "sample_rate": 44100,
  "mp3_bitrate": 128,
  "latency": "normal"
}
```

Python 示例：

```python
import os
import httpx

headers = {
    "Authorization": f"Bearer {os.environ['FISH_API_KEY']}",
    "Content-Type": "application/json",
    "model": os.getenv("FISH_TTS_MODEL", "s2-pro"),
}

payload = {
    "text": "这里是动画对白。",
    "format": "mp3",
}

resp = httpx.post("https://api.fish.audio/v1/tts", headers=headers, json=payload, timeout=120)
resp.raise_for_status()
open("dialogue.mp3", "wb").write(resp.content)
```

## 创建声音模型 / 声音克隆

端点：

```text
POST https://api.fish.audio/model
```

用途：

- 为主要角色创建稳定声线。
- 后续 TTS 使用 `reference_id` 指向该模型。

关键字段：

```text
type=tts
title=角色名
train_mode=fast
voices=参考音频文件
visibility=private
texts=音频对应文本，可不填，不填时系统 ASR
```

建议：

- 角色声线默认设为 `private`。
- 参考音频尽量干净、无背景音乐、无多人说话。
- 每个主要角色单独建立 voice model，并在项目数据库保存 `voice_model_id`。

## ASR：语音转文字

端点：

```text
POST https://api.fish.audio/v1/asr
```

用途：

- 把导演临时口述转成文本。
- 把演员试音转成对白文本。
- 把参考片段对白转写后用于提示词。

基础字段：

```text
audio=音频文件
language=zh 或 en 等
ignore_timestamps=true/false
```

## 建议接入到本项目的数据结构

给每个资产角色增加：

```json
{
  "voice_model_id": "",
  "voice_provider": "fish_audio",
  "voice_style": "少年感，清澈，略带紧张",
  "sample_audio_url": ""
}
```

给每个分镜段落增加：

```json
{
  "dialogue_text": "",
  "tts_audio_url": "",
  "tts_provider": "fish_audio",
  "tts_status": "none|running|ready|failed"
}
```

## 动画电影推荐流程

```mermaid
flowchart LR
  A["剧本对白"] --> B["按角色拆对白"]
  B --> C["选择 voice_model_id"]
  C --> D["Fish Audio TTS"]
  D --> E["保存 mp3 到本地项目目录"]
  E --> F["分镜节点显示音频"]
  F --> G["后续视频/口型工具使用"]
```
