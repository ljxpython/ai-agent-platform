# 任务清单

> 说明：本清单为唯一任务进度来源。G01–G03 已于 2026-12-21 获用户批准。

### Task 1：修复平台助手前端流式断连恢复与 `loadThread` 缓存早退

解决 SSE 断流后界面假死超过 3 分钟、以及重开抽屉时被旧缓存阻塞看不到后端已完成结论的问题。

**状态：** 已完成（done）。
**完成标准：** 模拟流式连接中断时，前端能优先续流或通过轮询持续同步中间进度与最终结论；抽屉重开或切回同一 `threadId` 时能拉取最新状态，不再停留在半截消息；前端单测与构建通过。
**涉及位置：** `apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts`、`apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.spec.ts`。

- [x] 在 `recoverAfterStreamError` 中增加 `joinStream` 续流尝试（若 SDK 支持）及轮询期间每 2 次轮询自动调用 `threads.getState` 增量刷新。
- [x] 在轮询恢复期间通过 `errorBanner` 向 UI 显示“流式连接已断开，正在后台同步最新执行进度...”，避免静默假死。
- [x] 移除 `loadThread` 第 315 行缓存早退逻辑，确保重开抽屉或切回会话时能刷新最新状态与终态消息。
- [x] 补充 Vitest 单测并通过 `usePlatformAssistantSession.spec.ts`（11 passed）与 `vue-tsc --noEmit`。

**开发与验证进度：** 已实施完成并通过单测与类型检查，详见 [verification.md](verification.md)。
**下一步：** 无（已闭环）。

---

### Task 2：打通 `read_run_logs` 对 `runtime-worker` 关键日志与脱敏摘要的读取

解决 `runtime-worker` 日志缺少 `ts`/`project_id`/`platform_trace_id` 及异常摘要导致 `read_run_logs` 无法读取 Worker 报错的问题。

**状态：** 已完成（done）。
**完成标准：** `runtime-worker` 的诊断事件与运行失败日志携带标准 `ts`、关联 ID 及脱敏 `error_type`/`error_code`/`safe_error_summary`；`platform-api` 的 `read_run_logs` 能安全投影出 `runtime-worker` 关键错误条目且不泄露敏感堆栈或入参；相关单测通过。
**涉及位置：** `apps/runtime-service/src/runtime_service/observability/diagnostics.py`、`apps/runtime-service/src/runtime_service/observability/langfuse.py`、`apps/platform-api/src/platform_api/modules/platform_assistant/logs.py`、`apps/runtime-service/tests/observability/test_langfuse.py`。

- [x] 为 `runtime-service` 的 `log_diagnostic` 自动补充标准 UTC `ts` 字段。
- [x] 在 `_RuntimeDiagnosticsCallback.on_chain_error` 中通过 `_safe_error_fields` 注入脱敏 `error_type`、`error_code`、`safe_error_summary`（如 `ValidationError:count`），不含业务参数与 traceback。
- [x] 将 `platform-api` 的 `file_logs` 读取窗口从 512KB 扩大至 4MB，降低大日志文件窗口滑出漏读风险。
- [x] 新增 `test_diagnostics_callback_records_sanitized_validation_summary_and_ts` 单测并全绿通过（63 passed）。

**开发与验证进度：** 已实施完成并通过观测单测，详见 [verification.md](verification.md)。
**下一步：** 无（已闭环）。

---

### Task 3：补齐平台助手 Run 上下文与失败工具摘要排障能力

让平台助手能像开发工程师一样直接看到目标 Run 的运行模式（如 `plan_mode`、`execution_mode`）与被拦截/失败的脱敏节点工具名。

**状态：** 部分完成（partial）。已补齐 `PlanErrorCode` 白名单、`execution_mode` 配置投影及提示词引导，并在 `platform-api` 单测通过；本地栈真实重现待按需补充验证。
**完成标准：** `inspect_run_incident` / `read_run_diagnostics` 返回安全的运行模式摘要与结构化错误码；平台助手在面对类似 `runtime.plan.tool_denied` 或参数校验错误时能直接给出明确根因结论。
**涉及位置：** `apps/platform-api/src/platform_api/modules/platform_assistant/diagnostics.py`、`apps/platform-api/src/platform_api/modules/platform_assistant/service.py`、`apps/runtime-service/src/runtime_service/services/platform_assistant/prompts.py`。

- [x] 在 `diagnostics.py` 的 `ERROR_CODES` 中补齐 `PlanErrorCode`，并在 `diagnostics.py` 与 `service.py` 的 `configuration` 中补充 `execution_mode` 投影。
- [x] 更新 `platform_assistant/prompts.py` 排障 SOP，引导模型结合 `configuration.plan_mode`/`execution_mode` 与 `error_type`/`safe_error_summary` 定位根因。
- [ ] 在本地栈真实触发一次长耗时或 Worker 异常 Run，由平台助手端到端复验读取结果。

**开发与验证进度：** 后端与提示词改动已完成，`platform-api` 72 passed（3 skipped）；真实模型端到端复验待本地栈重载后按需执行。
**下一步：** 随本地栈重启后即可直接使用并验证。
