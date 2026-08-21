# 开发记忆：异步生成任务的持久化与可恢复反馈

## 平台级硬规则（2026-08-19）

本平台的图片、视频、音乐、资产、剧本分析、导演阐述和提示词生成都是长时间异步任务。**任何新功能或修改都不得只依赖当前页面的 React state、组件内轮询或临时动画表示任务状态。**

每个异步任务必须同时满足：

1. 提交前或提交时在后端 `jobs` 表持久化任务；返回稳定 `job_id`。
2. 在所属业务数据中持久化 `job_id`、`status`、提交时间和必要的结果关联（例如画布节点、资产、音乐 cue）。
3. 后端完成时先保存最终文件/URL和业务数据，再将 job 标记为 `success`；失败也必须保存可读错误。
4. 页面首次进入、重新进入、刷新或切换设备后，必须能从后端扫描未完成任务并恢复“排队中/生成中/成功/失败”反馈。
5. 当前页面轮询只是加速反馈，不是唯一同步机制；查询临时失败必须重试，不能清除 job_id 或把任务当失败。
6. 后端结果落库后，已打开的相关页面必须轻量同步单个变更实体；禁止通过重置整页/整张画布来刷新结果。
7. 所有下载按钮必须指向后端已持久化的本地或对象存储 URL，不能直接依赖第三方短时 URL。
8. 提交按钮必须防重复提交；按钮离开页面后仍应能在回到页面时恢复状态。

## 所有异步按钮的强制交互规范（2026-08-21）

以下要求适用于所有“生成、分析、修改提示词、批量处理、上传后处理”等异步按钮，不允许按页面自行简化：

1. 按钮的 `loading`、禁用状态和文案必须由后端持久任务恢复，不能只由组件内 `useState` 决定。
2. 用户点击后，按钮立即显示明确的进行中文案并禁止重复提交；后端也必须按“项目 + 任务类型 + 业务对象”做幂等防重。
3. 有明确结果展示区的生成任务（图片、视频、音乐等），结果区必须同步显示毛玻璃/骨架生成反馈，不能只让按钮旋转。
4. 用户切换页面、返回、刷新浏览器后，按钮和结果区反馈必须从后端自动恢复，并持续到 `success`、`failed` 或 `canceled` 终态。
5. 临时轮询失败、组件卸载和路由切换不得清除任务状态，不得诱导用户重复点击。
6. 验收每个异步按钮时必须测试：点击后切页返回、浏览器刷新、连续点击、轮询短暂失败、成功结果自动出现、失败原因可见。

## 必测回归场景

- 提交图片、视频、音乐、资产、提示词任务后立即切换页面，再返回。
- 提交后刷新浏览器、关闭再打开项目。
- 生成成功但首次轮询网络失败。
- 单任务、批量任务、部分成功部分失败。
- 后端写入完成时，页面正在拖动画布或编辑文本。
- 成功后检查对应图片、视频、音频立即可预览和下载。
- 同一项目两个页面同时打开，确认结果不会被旧快照覆盖。

## 已知反例，禁止复发

- 后台任务已成功，但只有刷新页面才能看见结果。
- 切页后“生成中”动画消失且无法恢复。
- 因前端自动保存旧版本而无限弹出 409/“请刷新后重试”。
- 为同步单个结果而调用整张 React Flow 画布重置，造成拖动闪烁。

---

# 待修复记忆：剧本到视频全链路（2026-08-21）

> 状态说明：本节是已经完成代码审查、但尚未授权修改的待办清单。后续按编号逐项修复；每完成一项，必须补充修改记录、测试证据并把状态改为“已完成”。禁止在处理某一项时顺带大范围改动其他链路。

## P0：确定性断链与静默错误

## P1：图片参考与上下游职责冲突

## P2：提示词完整性与可追溯性

## 推荐执行顺序

当前审查清单 `CHAIN-001` 至 `CHAIN-010` 已全部完成；后续新增问题按新的编号登记。

## 每项修复的共同硬规则

- 修改前先记录当前行为和最小影响范围。
- 不允许用静默回退掩盖配置缺失或 Skill 被删除。
- 页面显示的 Skill、图片、版本和实际请求必须一致。
- 单段生成、批量生成、重新生成必须走同一套核心规则。
- 必测切页返回、刷新恢复、重复点击、版本切换和下游同步。
- 修复完成后更新本清单状态，并写明测试文件、测试结果和仍未覆盖的边界。

## 已完成修复记录

### 2026-08-21｜CHAIN-010 生成来源追踪与过期提醒

- 已从待修复清单删除 `CHAIN-010`，原审查清单现已全部完成。
- 视频提示词保存视频 Skill ID/内容哈希、项目视觉风格哈希、分段原文与导演阐述哈希、资产路径清单和美术定调文字哈希。
- 构图版本保存提示词、模型、比例、2K 分辨率、Episode 资产、画布补充参考和美术定调最终图的输入指纹。
- 视频版本保存提示词哈希、真实参考 manifest 指纹、模型、时长、分辨率和画幅；Job 与操作日志保存相同清单。
- 读取画布时动态比较当前提示词和当前资产/连线输入。发生变化时只显示“输入已变化/建议重新生成”，不会删除旧结果或自动切换版本。
- 验证结果：提示词/视频来源相关专项测试 21 项全部通过；资产版本及提示词变化检测测试通过；前端生产构建通过。

### 2026-08-21｜CHAIN-009 长视频提示词结构化压缩

- 已从待修复清单删除 `CHAIN-009`。
- 移除 4000 字符直接尾部截断，改为识别并优先保留生成规格、每个镜头、时间轴、首尾状态、对白/音色、声音和输出硬约束。
- 连续行形式的 `镜头 1/2/3...` 会先拆成独立结构块，确保后面的镜头不会被前面长描述吞掉。
- 重复普通修饰先去重，剩余空间才按原始顺序补入；任务统计保留原始字数、提交字数、移除字数和压缩策略。
- 验证结果：构造超过限制的四镜头长提示词，确认四个镜头、最终状态、音色绑定及禁止旁白约束全部保留；视频规则专项测试 9 项全部通过。

### 2026-08-21｜CHAIN-007/008 统一视频参考 manifest

- 已从待修复清单删除 `CHAIN-007`、`CHAIN-008`。
- 视频节点默认继承分段 `asset_ids` 中所有已确认的角色、状态、场景、道具、载具和角色音色，不再要求用户重复连线。
- 同资产画布连线作为明确版本覆盖；其他连线作为额外素材；构图图和美术定调图片明确排除。
- 缺少必需资产、文件无法读取或超过模型 12 个素材上限时，在付费任务提交前阻止并指出原因。
- 每项素材分配稳定的 `@imageN` / `@AudioN`，记录资产 ID、名称、类型、URL及来源（自动继承/画布覆盖/画布补充）。
- 单条视频生成前新增“本次视频输入”确认弹窗；任务运行结果和操作日志持续保存同一份 manifest。
- 验证结果：自动继承、覆盖、额外素材、构图排除和缺失资产专项测试 8 项全部通过；前端生产构建通过。

### 2026-08-21｜CHAIN-006 美术定调默认只传文字

- 已从待修复清单删除 `CHAIN-006`，产品规则确定为默认且固定不上传美术定调图片。
- 视频提示词阶段读取已确认定调的文字提示词，作为光照、色彩、对比度和空气感约束。
- 美术定调图片不再进入提示词模型的多模态图片，也不会由视频后端自动追加给 Seedance。
- 定调文字明确禁止改写机位和构图，也不得生成 `@imageN` 引用。
- 验证结果：构造同时含定调文字与图片路径的测试，确认文字进入模型输入、图片路径未上传；相关专项测试 13 项全部通过。

### 2026-08-21｜CHAIN-005 视频隐私误判安全降级

- 已从待修复清单删除 `CHAIN-005`。
- 首次请求含视觉参考且命中输入图片隐私误判时，第二次请求移除全部图片/视频，只保留角色音色和提示词。
- 只有音频、没有可移除视觉参考时不重复提交相同请求。
- 余额不足、超时等非隐私错误不触发降级重试，避免重复扣费和掩盖真实错误。
- 验证结果：覆盖图片+音频、仅图片、仅音频、隐私错误和非隐私错误的专项测试全部通过（视频参考规则共 6 项）。

### 2026-08-21｜CHAIN-004 构图确认与视频输入规则统一

- 已从待修复清单删除 `CHAIN-004`。
- 构图图明确只用于人工检查镜头，不进入视频参考素材计数、提示词引用或真实请求。
- 构图到视频的连线保留为白色虚线流程关系，标签为“流程确认·不上传”，不再冒充数据流。
- 单条与批量视频的缺素材提示只要求角色、场景、道具或载具，不再引导用户连接构图图。
- 后端按角色标签、节点类型和显式确认标记三重过滤旧客户端上传的构图图。
- 验证结果：视频参考规则专项测试 6 项全部通过；前端生产构建通过。

### 2026-08-21｜CHAIN-003 导演阐述字段统一

- 已从待修复清单删除 `CHAIN-003`。
- 新增统一导演上下文读取器，以 `director_description`、`director_fields` 和 `director_overview` 为正式来源。
- `director_statement` / `director_notes` 仅在正式字段都为空时作为旧项目兼容回退，不能覆盖新内容。
- 全局视觉起草现在会同时接收总导演阐述、各分段自然语言阐述和结构化导演字段。
- 冲突测试故意同时写入新旧导演字段，确认模型输入包含新值且排除旧值。
- 验证结果：导演上下文及全局视觉相关专项测试 11 项全部通过。

### 2026-08-21｜CHAIN-002 项目视觉风格唯一来源

- 已从待修复清单删除 `CHAIN-002`。
- `Project.visual_style` 成为唯一事实来源；Episode 中同名字段只作为旧导出/旧客户端兼容快照，生成链路不再读取它。
- 项目更新接口支持修改视觉风格，并同步兼容快照及文档版本，同时记录操作日志。
- 全局视觉起草、资产提示词改写与生图、美术定调、批量视频提示词和单段重新生成统一读取项目字段。
- 视频提示词任务的运行结果和操作日志记录本次实际使用的项目视觉风格，便于核对模型输入。
- 冲突回归用例将 Episode 故意写成旧风格，确认全局视觉、美术定调、资产和视频提示词只收到项目新值。
- 验证结果：相关专项测试 17 项通过；前端生产构建通过；全量测试 74 项通过、1 项既有的 `AgentDrawer` 项目范围静态检查失败，与本次修改无代码交集。

### 2026-08-21｜CHAIN-001 自定义视频 Skill 精确生效

- 已从待修复清单删除 `CHAIN-001`。
- 项目没有保存视频 Skill 的旧数据时，仍兼容默认使用 `animation`。
- 项目已经保存 Skill ID 时，后台按视频 Skill 库精确查找，不再把自定义 ID 静默替换成 `animation`。
- 所选 Skill 被删除、配置损坏或内容为空时明确拒绝生成并提示重新选择/完善内容。
- 批量生成和单段重新生成共用 `_require_video_prompt_skill`，因此执行同一套规则。
- 新增专项测试：`tests/test_video_prompt_skill_selection.py`，覆盖自定义 Skill、生效后删除、空内容、旧项目默认四种场景。
- 验证结果：视频 Skill/导演相关专项测试 14 项通过；前端生产构建通过；全量测试 66 项通过、1 项既有的 `AgentDrawer` 项目范围静态检查失败，与本次修改无代码交集。
# 2026-08-21 isolated pre-release E2E acceptance (CHAIN-011..014)

- Test project: `QA_E2E_20260821_161342` (`p_6ddd80f3`). Automated acceptance must never mutate an existing production project.
- CHAIN-011: an asset with `status=none` is an intentional omission. Video manifests record it under `intentionally_omitted` and do not block paid submission.
- CHAIN-012: asset identity and `Project.visual_style` are highest-priority image prompt constraints. A 2D project must not inherit the legacy 3D hard rules. Image observations are stored in `visual_notes`; they must never overwrite canonical story identity in `notes/source_notes`.
- CHAIN-013: only a `ready` voice asset with a real audio path receives an `@AudioN` tag. `none` assets are excluded from multimodal prompt context. Prompt and submit manifest use the same audio tag convention.
- CHAIN-014: storyboard image prompts inherit project visual style and must not append hardcoded `3D anime` or `cinematic 3D render` text.
- Real acceptance: analyzed 2 segments/5 assets; generated 4 asset images; corrected and regenerated a wrongly robotic character as a human engineer; director vision review confirmed the corrected identity; generated two director statements and two video prompts; generated a 2-shot storyboard sheet; generated and persisted one real 720p video (about 6.4 MB).
- Real video manifest: 3 episode images, 0 audio, 0 missing; storyboard confirmation and art-direction images excluded; source images compressed to max edge 2048 at JPEG 92; estimated generation cost about CNY 1.80.
- After a simulated user prompt edit, the old video stayed available and the node returned `inputOutdated=true`, confirming version preservation and downstream change warnings.
