# 第一阶段数据模型

```text
projects/<project>/
├─ project.json
├─ assets/characters|locations|props|vehicles|sounds/
└─ episodes/EP001/
   ├─ episode.json
   ├─ script/original.txt
   ├─ references/
   ├─ preproduction/exports/
   └─ review/preproduction-editor.html
```

## episode.json 必填内容

- `episode.director_overview`：AI 预写、导演可修改的整集总阐述。
- `episode.director_overview_edited`：总阐述是否已被人工修改并保存。
- `analysis.estimated_total_duration_sec`：与分段时长总和一致。
- `analysis.duration_method`：表演级估时依据，不能只写“按字数”。
- `analysis.animatic_validation_items[]`：需要用 scratch dialogue 或 animatic 复核的节拍。
- `assets[]`：`id`、`type`、`name`、`name_edited`、`status`、`path`、`notes`；`type` 为 `character|location|prop|vehicle|sound`。`name` 可在实时页面修改，`name_edited` 记录是否已人工改名；已上传图片或音频路径不随名称改动，避免引用断裂。
- 角色音色资产使用 `type: "sound"`、`sound_kind: "voice"`，并绑定 `character_asset_id`。推荐字段：`voice_profile`（年龄感、音色质地、语速、情绪尺度、口音/语言特征）和 `sample_text`（试音句）。例如 `C01` 是林夏角色视觉资产，`V01` 是林夏音色资产；含林夏对白的分段应同时引用 `C01` 和 `V01`。声音资产上传 MP3/WAV/M4A/AAC/OGG/FLAC 音频样本，视频提示词中写为 `@voice1 @资产林夏音色`。若音频来自 MiniMax 网页端音色设计下载，记录 `provider: "minimax_web"`、`source_app: "minimax_audio_web"`、`import_method: "manual_download_upload"`；若由 MiniMax API 自动生成，记录 `provider: "minimax_api"`、`source_app: "minimax_voice_design_api"`、`import_method: "api_voice_design"`、`provider_voice_id`、`voice_design_prompt`。系统只保留当前音色资产的最终样本，不维护候选卡槽。
- 状态资产不是新 `type`，而是主资产的派生版本。字段为 `state_variant: true`、`base_asset_id`、`state_name`、`state_changes`。例如 `C01` 是角色默认状态，`C01_wet` 是同一角色湿身状态；状态资产必须锁定同一身份、比例、基础结构或场地几何，只改变 `state_changes` 指定内容。分段只引用当前可见状态资产，不同时引用主资产和状态资产。
- 多集项目使用 `series_id` 归档系列资产。已就绪资产会写入 `data/asset_library/<series_id>.json`，字段包含 `library_asset_id`、`reuse_status`、`source_project_id`、`source_episode_id`、`storage`。后续集数分析前先读取同系列资产库；同类型同名资产优先复用已有 `id/path`，不重复生成。新状态仍作为主资产派生，而不是重新创建基础角色。
- `segments[]`：稳定编号、顺序、时长、完整原文、戏剧目标、起始状态、结束落点、场景、资产引用、拆分依据、时长拆解和导演执行项。

## 分段核心字段

```json
{
  "segment_id": "EP001-S001",
  "order": 1,
  "duration": 12,
  "original_script_text": "逐字符保留的原文",
  "scene": "01 小女孩家 内 日",
  "beat_goal": "一句话总结本段结束后局势、关系或观众认知的变化",
  "starting_state": "人物、空间和道具的起始状态",
  "ending_beat": "可剪辑、可承接下一段的明确落点",
  "timing_breakdown": {
    "dialogue_sec": 2.4,
    "pause_reaction_sec": 1.6,
    "action_sec": 5.0,
    "camera_transition_sec": 2.0,
    "safety_buffer_sec": 1.0
  },
  "timing_method": "说明语速、停顿、动作链与镜头读取时间",
  "timing_confidence": "medium",
  "director_fields": {
    "emotion_intent": "主情绪类别及一句话情绪变化",
    "spatial_relationship": "人物前中后景、相互朝向与空间锚点",
    "camera_must_show": "简短拍法及至少一个必拍镜头",
    "performance_scale": "明确夸张或克制，并给一个可见控制点"
  },
  "director_description": "AI 初稿由四项字段合成；导演可在大输入框中自由重写，保存后作为权威执行文本",
  "director_text_edited": true,
  "director_edited_fields": ["camera_must_show"],
  "asset_ids": ["C01", "L01", "P01"],
  "forced_split": false,
  "split_reason": ""
}
```

`original_script_text` 的顺序拼接结果必须与 `script/original.txt` 完全相同。项目路径统一使用正斜杠相对路径。
