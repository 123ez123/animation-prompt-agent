---
name: animation-preproduction-agent
description: Prepare an animation episode from a complete script by preserving every original character, splitting it into performance beats, estimating acted duration, writing professional 3D-animation director notes, auditing character/location/prop/vehicle assets, and producing an editable first-stage HTML review page. Use for 剧本拆分、导演阐述、时长评估、资产输入、制作准备或第一阶段审核；do not use it to generate storyboard or video-model prompts.
---

# 动画制作准备 Agent

只完成“剧本 → 第一阶段制作准备审核”，不生成故事板、分镜图、图片提示词、Seedance 提示词或最终提示词页面。第一阶段批准后，把 `episode.json` 交给独立的 `prompt-generation-agent`。

## 执行顺序

1. 读取 `script/original.txt`，分析场次、人物、地点、道具、载具、冲突与情绪弧。
2. 按完整表演节拍拆分原文；先决定自然落点，再处理模型时长上限。
3. 按对白表演、停顿反应、动作链、镜头转场和安全余量逐段估时。
4. AI 预写整集导演总阐述；每段另写一句话戏剧目标及情绪、空间、必拍镜头、表演尺度四项短提示，并在 HTML 中合并进一个大输入框。导演可自由重写，人工保存文本优先于 AI 四项初稿。
5. 建立资产清单并逐段引用，生成可编辑 HTML；导演可直接修改资产名称、上传/拖入参考图并修改阐述。
6. 运行严格校验，通过后批准制作准备；在实时编辑页点击“导出审核包（HTML + 图片）”，生成可转交的最新版 ZIP。

## 必读规则

- 生成或审核内容前，完整读取 `references/directing-rules.md`。
- 修改数据结构时读取 `references/data-model.md` 与 `references/episode-schema.json`。
- 操作项目和 HTML 时读取 `references/workflow.md`。

## 不可妥协的门槛

- 所有 `segments[].original_script_text` 按顺序拼接后必须与原稿逐字符一致，包括标点、空格和换行。
- 时长不能只按字数或固定平均秒数计算；每段必须保存 `timing_breakdown`、`timing_method` 与 `timing_confidence`。
- 导演总阐述必须统一整集主题、表演、空间、摄影、光色、声音和节奏策略。
- 每段戏剧目标必须用一句话概括局势、关系或观众认知的变化，不得复述剧本动作、对白或使用“本段主要表现”等套话。
- 每段导演提示只包含情绪目的、人物空间位置、拍法与必拍镜头、表演尺度四项；每项一至两句，必须具体、简短、互不重复。
- 资产必须覆盖所有可见人物、地点、道具与载具；未知引用、遗漏引用和无说明闲置资产都不能通过。
- `forced_split` 只用于模型时长或不可合并的强落点；自然节拍切分不能全部冒充强制拆分。

## 启动

```powershell
python scripts/project_cli.py init-project --root <输出目录> --name <项目名> --model "Seedance 2.0"
python scripts/project_cli.py init-episode --project <项目目录> --episode-id EP001 --script <剧本.txt>
python scripts/preproduction_server.py --episode <episode.json>
python scripts/project_cli.py validate --episode <episode.json>
```

HTML 静态文件仅用于查看；上传资产、保存修改和导出审核包时必须通过本地服务地址打开。导出按钮会先保存当前文字，再把只读 HTML、JSON 和最新图片打入同一个 ZIP；只读 `index.html` 必须内嵌轻量图片预览，脱离 `assets` 文件夹也能显示，ZIP 同时保留原始图片供 AI 或制作人员读取。
