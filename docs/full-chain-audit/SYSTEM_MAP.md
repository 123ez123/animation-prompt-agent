# 全链路系统地图与付费入口（2026-08-27）

服务器事实来源为 SQLite `jobs` 与 `documents`；媒体由 `StorageBackend` 写入本地 `data/` 或 COS。本表来自前后端路由追踪，未调用真实供应商。`N/A` 表示同步供应商没有可查询 taskId；此类入口使用短期持久化回执防双击/重放。

| 入口 | 前端触发位置 | 后端路由 | 供应商 | 异步 | Job | 请求指纹 | 客户端请求ID | provider taskId | 请求快照 | 重启恢复 | 幂等写入 | Playwright覆盖 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 剧本分析 | 剧本分析页 | `ai/analyze` | LLM | 是 | ✅ | ✅ 剧本语义 | 服务端指纹 | N/A | ✅ 剧本 | 文本 Job 重放 | Document 版本 | 状态矩阵 |
| 导演讨论开始/继续 | 导演助手 | `directing-session/start|message` | LLM | 否 | ✅ 同步回执 | ✅ 路径+body | ✅ | N/A | ✅ | 中断回执显式失败 | 60秒结果回放 | 重放矩阵 |
| 导演阐述 | 导演阐述页 | `generate-director-statements` | LLM | 是 | ✅ | ✅ 文档/讨论版本 | 服务端指纹 | N/A | ✅ workflow | 文本 Job 重放 | Document 版本 | 状态矩阵 |
| 全局视觉初稿 | 全局视觉页 | `global-visual-direction/draft` | LLM | 是 | ✅ | ✅ 文档/来源版本 | 服务端指纹 | N/A | ✅ | 可见失败后明确重试 | Document 版本 | 状态矩阵 |
| 全局视觉根据意见修改 | 同上 | `global-visual-direction/rewrite` | LLM | 是 | ✅ | ✅ card+prompt+意见 | ✅ | N/A | ✅ | 可见失败后明确重试 | card Job 所有权 | 冲突矩阵 |
| 全局视觉定调图/重生成 | 同上 | `global-visual-direction/generate` | RunningHub | 是 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ 原 ID 查询 | taskId 去重版本 | 对账矩阵 |
| 资产提示词按风格/意见修改 | 资产页 | `assets/.../rewrite-prompt-*` | LLM | 否 | ✅ 同步回执 | ✅ 目标+body | ✅ | N/A | ✅ | 中断回执显式失败 | 60秒结果回放 | 重放矩阵 |
| 单资产图/图生图/状态图/重生成 | 资产页 | `assets/{aid}/generate-job` | RunningHub | 是 | ✅ | ✅ 完整生成参数 | ✅ | ✅ | ✅ | ✅ 原 ID 查询 | 原子落盘/taskId去重 | 图片刷新 |
| 批量资产 | 资产页 | `assets/batch-generate` | RunningHub/MiniMax | 是 | ✅ 父+子 | ✅ 待办+逐资产 | ✅ | 图片✅/音色N/A | ✅ 每子项 | ✅ 逐项 | 成功子项跳过 | 部分失败矩阵 |
| 音色/重生成 | 资产页 | `voice-design-job` | MiniMax | 是 | ✅ | ✅ | ✅ | N/A | ✅ | unknown 安全降级 | 目标互斥 | unknown矩阵 |
| 美术定调图/重生成 | 美术定调页 | `art-direction/generate` | RunningHub | 是 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ 原 ID 查询 | 确定性版本 | 对账矩阵 |
| 连续分镜规划 | 连续分镜页 | `continuous-storyboard/plan` | 本地 | 否 | N/A | N/A | N/A | N/A | N/A | N/A | Document 版本 | 页面场景 |
| 全集宫格提示词编译 | 同上 | `compile-image-prompts` | LLM | 是 | ✅ | ✅ 文档/来源版本 | 服务端指纹 | N/A | ✅ | 可见失败后明确重试 | Document 版本 | 状态矩阵 |
| 连续多宫格 | 同上 | `groups/{id}/render` | RunningHub | 是 | ✅ | ✅ group+模式+prompt | ✅ | ✅ | ✅ | ✅ 原 ID 查询 | taskId 去重版本 | 部分恢复 |
| 单 Panel 重做 | 同上 | `panels/{id}/render` | RunningHub | 是 | ✅ | ✅ panel+模式 | ✅ | ✅ | ✅ | ✅ 原 ID 查询 | taskId 去重版本 | 状态矩阵 |
| 连续分镜批量 | 同上 | `batch-render` | RunningHub | 是 | ✅ 父+子 | ✅ 批次+逐组 | ✅ | ✅ 每组 | ✅ | ✅ 逐项 | 成功子项跳过 | 部分恢复 |
| 宫格合成/视频提示词编译 | 同上 | `compose-sheet|compile-video-prompt` | 本地 | 否 | N/A | N/A | N/A | N/A | N/A | N/A | Document 版本 | 页面场景 |
| 画布构图/图生图/重生成 | 无限画布 | `storyboard/render` | RunningHub | 是 | ✅ | ✅ 节点+模型+prompt+引用+比例 | ✅ | ✅ | ✅ 不可变引用 | ✅ 原 ID 查询 | jobId/taskId去重、旧任务隔离 | 图片刷新/重放 |
| 画布视频/普通视频/重生成 | 无限画布 | `storyboard/video-render` | 方舟 | 是 | ✅ | ✅ 完整媒体/模型参数 | ✅ | ✅ ark ID | ✅ content/manifest | ✅ 原 ID 查询 | jobId去重、幽灵节点保护 | 旧任务/删除节点 |
| 画布批量构图/视频 | 无限画布 | 批量入口+逐项 Job | RunningHub/方舟 | 是 | ✅ 逐项 | ✅ | ✅ | ✅ 每项 | ✅ | ✅ 逐项 | 旧 Job 不覆盖 | 重放矩阵 |
| 音乐分析 | AI音乐页 | `music/analyze` | LLM | 是 | ✅ | ✅ episode版本 | 服务端指纹 | N/A | ✅ | 可见失败后明确重试 | Document 版本 | 状态矩阵 |
| 音乐提示词/全剧提示词 | 同上 | `compose|compose-all` | LLM | 同步/异步 | ✅ | ✅ 完整输入/文档版本 | compose✅ | N/A | ✅ | 回执或可见失败 | 结果回放/Document版本 | 音乐刷新 |
| 单段音乐/多候选/重生成 | 同上 | `music/generate` | RunningHub Suno | 是 | ✅ | ✅ cue+全部参数 | ✅ | ✅ 每变体 | ✅ variants/index | ✅ 原 ID 查询 | 每组原子写/taskId去重 | 音乐刷新 |
| 全剧批量音乐 | 同上 | `music/generate-all` | RunningHub Suno | 是 | ✅ 父+子 | ✅ 批次+逐cue | ✅ | ✅ 每子项 | ✅ | ✅ 逐项 | 成功cue跳过 | 音乐刷新 |
| Agent聊天/文本校对 | Agent/校对入口 | `chat*` | LLM | 否 | ✅ 同步回执 | ✅ 路径+Pydantic body | 语义指纹 | N/A | ✅ | 中断回执显式失败 | 60秒结果回放 | 重放单测 |
| 人工原任务对账 | 任务中心 | `jobs/{id}/reconcile` | 原供应商 | 是 | 原Job | 原Job | 原Job | 必须有 | 原Job | ✅ query-only | 不重复版本 | 对账场景 |
| 确认允许重提 | 任务中心 | `jobs/{id}/allow-resubmit` | 不调用供应商 | 否 | 更新原Job | 原Job | 用户确认 | 无 | 原Job | N/A | 仅解除保护 | 确认场景 |

## 画布轮询器

修改前：4 套按调用点创建的单图、单视频、批量图、批量视频 `setInterval`，另有页面媒体同步器。修改后：1 个按 Job ID 注册的统一轮询器（一个 Job 一个 timer）+ 1 个 4 秒服务端媒体同步器。统一轮询器在页面可见时 3 秒、隐藏时 12 秒，恢复可见立即查询；卸载清 timer 但不取消后端；终态停止；所有异常被捕获。

## 恢复标识

RunningHub 图片与 Suno 在提交回调立即写 `Job.runninghub_task_id`；方舟视频写 `Job.result.ark_task_id`。服务启动只对已有 taskId 的媒体执行 query-only reconciliation。临时失败保持 `reconciling`；没有可查询 ID 的歧义任务保持 `unknown`，不会自动 submit。
