# 第二阶段测试覆盖矩阵（2026-08-27）

所有自动化均使用本地 SQLite、可控 Mock Provider 或浏览器 API fixture；没有调用真实付费 API。

| 场景 | 自动化证据 | 最终结果 |
|---|---|---|
| 后端完整回归 | `python -m pytest -q --basetemp .tmp_pytest_release_final4` | **210 passed** |
| 前端类型检查与生产构建 | `npm run build` | **通过** |
| 真实 Chrome 端到端 | `npx playwright test --reporter=line` | **30 passed** |
| 相同请求/双击/丢响应重试 | 请求指纹、客户端请求 ID、SQLite 回归 | 复用一个活动 Job |
| 同目标不同参数并发 | 后端 409 + 浏览器场景 | 阻止覆盖与重复付费 |
| RunningHub 原 taskId 恢复 | `ImageGenClient` 查询 seam + Mock Provider | 不调用 submit |
| 音乐多变体/全剧批量恢复 | 逐组持久化、子 Job 恢复测试 | 已完成组跳过，进行中组按原 taskId 查询 |
| 连续分镜批量部分成功 | 子 Job + Playwright 场景 | 成功组保留，未完成组继续恢复 |
| 批量资产部分失败 | 每资产子 Job、持久化锚点 | 不覆盖父 Job taskId，不盲重提 |
| 临时 429/503/查询失败 | Mock Provider | 保持 reconciling，仍用同一 taskId |
| 成功空结果/过期 URL/下载失败/损坏媒体 | Mock Provider + 媒体校验测试 | 不写成功业务状态、不留下半文件 |
| unknown 人工对账 | 后端路由 + Playwright | 仅查询原 taskId；无 ID 返回 409 |
| unknown 授权重提 | 后端路由 + Popconfirm Playwright | 确认本身不调用供应商 |
| 图片后台成功后刷新 | `asset-result-reload.spec.ts` | 刷新前后都显示持久化图片，已有截图 |
| 音乐成功后切页/刷新 | `music-result-reload.spec.ts` | 音频候选仍存在 |
| 状态标签、任务计数、取消、窄屏、前进后退 | `reliability-ui-matrix.spec.ts` | 全部通过 |

Mock Provider 覆盖 16 类确定性状态/故障：success、delayed、accepted_disconnect、query_once_fails、rate_limit_once、server_error_once、forever_processing、provider_failed、success_empty、malformed、download_failed、expired_url、empty_file、corrupt_image、duplicate_result、batch_partial。
