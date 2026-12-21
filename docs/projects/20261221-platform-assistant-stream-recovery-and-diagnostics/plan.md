# 整体方案与决策取舍

## 设计目标

1. **前端流式断连“不断进度、不丢结论”**：SSE 断流后优先尝试断点续流，退化到轮询时持续刷新中间步骤与状态，消除 3 分钟假死与抽屉重开后结果被旧缓存遮蔽的问题。
2. **打通 `runtime-worker` 安全日志可见性**：在不泄露原始异常堆栈、敏感入参和跨项目数据的前提下，让 `read_run_logs` 稳定读到 `runtime-worker` 的关键生命周期事件与脱敏异常摘要。
3. **补齐关键排障上下文工具**：让平台助手具备“看运行上下文 + 看脱敏异常类型/字段摘要”的能力，贴近工程师真实排障链路。

## 核心方案

### 1. 前端：修复平台助手流式断连恢复与缓存早退

- **定位位置**：`apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts`
- **现状问题**：
  - `recoverAfterStreamError`（第 398–488 行）在 `while` 循环中仅轮询 `client.runs.get()`，期间从不更新 `messages.value`，用户界面长期冻结。
  - `loadThread`（第 315 行）`if (threadId.value === targetThreadId && messages.value.length > 0) return;` 在会话未完结或刚断流恢复时直接跳过 `getState` 拉取，导致重开抽屉看不到最新结果。
- **方案**：
  - **优先尝试续流 / 增量刷新**：流式中断且已知 `currentRunId` 时，先尝试通过 `client.runs.joinStream(targetThreadId, currentRunId)` 恢复实时流；若仍失败再进入轮询兜底。
  - **轮询期间同步进度与明确提示**：轮询 `runs.get` 期间（如每 2–3 次轮询或状态仍在 `running` 时）定期拉取 `threads.getState`，实时更新已完成的工具卡片和阶段文本，并在 UI 显示“连接已切换为后台同步，正在等待结果…”状态提示。
  - **修正 `loadThread` 早退条件**：移除盲目 `return`，或仅在 `turnStatus.value === "idle"` 且明确无活跃 Run 时复用本地缓存，打开/切回抽屉时若存在近期消息或运行中状态，主动校准一次 `threads.getState`。

### 2. 后端 & 运行时：打通 `read_run_logs` 对 `runtime-worker` 日志的读取

- **定位位置**：
  - `apps/platform-api/src/platform_api/modules/platform_assistant/logs.py`
  - `apps/runtime-service` 日志输出（`observability/diagnostics.py` 及 Worker 异常捕获处）
- **当前读不到 `runtime-worker` 日志的 3 个根因**：
  1. `runtime-worker` 打印的 `run execution failed` 日志只带 `run_id`，缺少 `project_id`、`thread_id`、`platform_trace_id`，被 `logs.py` 第 227 行的 `project_id` 强校验直接过滤。
  2. `runtime-worker` 的 `log_diagnostic` 输出（如 `runtime.graph.completed`、`runtime.startup.phase_completed`）缺少 `ts` / `timestamp` 字段，被 `logs.py` 第 108 行 `payload.get("ts") or payload["timestamp"]` 抛出 `KeyError` 静默跳过。
  3. `logs.py` 的 `SAFE_FIELDS` 仅保留 `error_code` / `error_type` / `safe_error_summary`，而 Worker 抛出异常时未将脱敏后的异常类与位置（如 `RuntimeResolutionError: runtime.plan.tool_denied`、`ValidationError: ClarificationRequest.fields.0`）写入这些结构化安全字段；此外 `file_logs` 仅读取文件尾部 512KB，大文件场景易丢失窗口内记录。
- **方案**：
  - **统一 Worker 日志信封字段**：为 `log_diagnostic` 补充标准 UTC `ts` 字段；在 Worker `run execution failed` 结构化日志中补齐脱敏后的 `project_id`、`thread_id`、`platform_trace_id`、`request_id`，并提取安全的 `error_type`、`error_code`、`safe_error_summary`（仅保留异常类名、错误码和脱敏字段路径，严禁泄露 traceback 原文和业务载荷）。
  - **优化 `file_logs` 读取逻辑**：支持从文件尾部按时间窗口向前回溯扫描（设上限如 4–8MB 或按换行分块读取），避免 512KB 窗口过小导致漏读；同时确认本地与生产 `ASSISTANT_LOG_FILES` 默认包含 `runtime-worker` 与 `runtime-api`。

### 3. 平台助手排障能力补齐（提升诊断命中率）

- **补充“目标 Run 上下文只读投影”**：在 `inspect_run_incident` 或新增只读字段/工具中，返回目标 Run 的安全运行上下文摘要（`assistant_id`、`model_id`、`execution_mode`、`access_policy`、`plan_mode`、`offload_conversation`，不含 prompt 原文与用户消息正文），让平台助手一眼识别是否开启了 Plan Mode 或特定权限模式。
- **补充“最后失败步骤的脱敏工具/节点摘要”**：在 `read_run_diagnostics` 中暴露最近一次被拦截或失败的节点名、工具名（仅名称，不含参数）与结构化 `error_code`，使平台助手能直接给出“Plan Mode 下调用了未授权工具 `write_file`”或“模型调用 `request_information` 参数格式校验失败”级别的精准结论。

## 人工评审清单（已于 2026-12-21 确认批准）

| 编号 | 待确认事项 | 评审结论 |
| --- | --- | --- |
| G01 | 前端修复范围：是否同时实现 `joinStream` 续流、轮询期定期 `getState` 同步与修复 `loadThread` 早退？ | **已批准：全部实施**（Task 1） |
| G02 | `runtime-worker` 日志脱敏规则：`safe_error_summary` 允许记录“异常类名 + 错误码 / Pydantic 校验字段路径”，严禁记录原始参数值与文件路径之外的堆栈正文，是否确认？ | **已批准：同意**（Task 2） |
| G03 | 是否同步扩展 `inspect_run_incident` / `read_run_diagnostics` 返回脱敏后的 `plan_mode`、`execution_mode`、`access_policy` 与最近失败工具名？ | **已批准：同意**（Task 3） |
