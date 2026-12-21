# Plan Mode 越权容错、指令冲突与诊断透传治理

## 项目信息

| 项目 | 内容 |
| --- | --- |
| 启动日期 | 2026-12-21 |
| 改动级别 | 治理与链路改动（涉及 Plan Mode 安全门禁策略调整、提示词隔离及跨服务错误诊断透传） |
| 影响服务 | `runtime-service`（核心）、`platform-api` / `platform-web`（只读联调与错误透传核对） |
| 当前状态 | 部分完成（Task 1–3 已完成并通过本地真实模型浏览器验证，Task 4 后端与分类器单测通过、受控失败 UI 截图待补） |
| 关联基线 | 延续 [Agent 通用 Plan Mode 与计划审批治理](../20261008-agent-plan-mode-governance/README.md) |

## 业务过程与问题背景

用户在开启 Plan Mode 的 Dear Agent 会话中请求“写一篇关于《活法》的读书笔记”。第一轮执行中，智能体正常调用只读工具 `request_information` 向用户确认作者、篇幅与风格；用户填写表单恢复执行后，智能体本应基于补充信息先调用 `save_plan` 保存方案草稿并调用 `submit_plan` 提交人工审批。

实际运行却在模型返回后直接失败（Run `7bebf0d3-9557-45c0-89e9-19ff1041b0f1`）：
1. **表象误导**：页面顶部仅提示“执行出错，请刷新或重试”，排障弹窗显示 `Reason Code: unknown` 与“执行异常或流式连接中断”，用户无法得知真实原因。
2. **真实根因**：Worker 日志显示，模型在 `plan_mode: true` 下返回了一个不在 16 个已暴露只读/规划工具列表内的工具调用，被 `PlanModeMiddleware._check_batch` 直接抛出 `RuntimeResolutionError("runtime.plan.tool_denied")` 终止运行。

## 当前缺口分析

| 层面 | 当前行为 | 结构性缺口 |
| --- | --- | --- |
| 门禁容错策略 | `PlanModeMiddleware.awrap_model_call` 只要检测到 `tool_calls` 含未授权工具名，立即抛异常炸毁整个 Run | 模型在长提示词诱导下的偶发幻觉调用没有纠偏机会；安全底线应由 `awrap_tool_call` 兜底，模型层可先做有限次自愈纠偏 |
| 提示词协同 | `dearflow_agent` 的 `SYSTEM_PROMPT` 包含大量“必须立即调用 `write_file` / `present_artifacts`”指令，中间件仅在末尾追加一段英文 `PLAN_INSTRUCTION` | 中英文强迫指令直接冲突，轻量模型（如 `deepseek-v4.1-flash`）在补充信息后极易按主提示词强行调用未暴露工具 |
| 诊断与错误透传 | `langfuse.py` 的 `on_chain_error` 未提取 `RuntimeResolutionError.code`，且日志未记录被拒绝的工具名；`/runs` 列表缺少错误摘要 | 失败后 `error_code` 为 `null`，前端显示 `unknown` 与“流式连接中断”，`sdk_client.py` 已定义的 `"规划期间不可执行此工具。"` 未能触达用户 |

## 阅读导航

- [整体方案与决策取舍](plan.md)：门禁自愈边界、提示词改造方案、诊断透传设计及待人工确认的决策项。
- [任务清单](tasks.md)：分阶段工程任务、涉及文件与完成标准。
- [验证计划](verification.md)：单元测试、真实模型复现验证与门禁安全回归要求。
