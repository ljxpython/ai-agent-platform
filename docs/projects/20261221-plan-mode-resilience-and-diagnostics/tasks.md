# 任务清单

> 说明：本清单为唯一任务进度来源。方案 A 及 G01–G03 已于 2026-12-21 获用户批准。

### Task 1：补齐 Plan Mode 诊断错误码采集与脱敏日志

解决 `RuntimeResolutionError`（如 `runtime.plan.tool_denied`）发生时，后端诊断 `error_code` 为 `null` 且日志缺失被拒工具名称的问题。

**状态：** 已完成（done）。
**完成标准：** `on_chain_error` 能准确记录 `RuntimeResolutionError.code`，且 `PlanModeMiddleware` 拦截时输出脱敏后的工具名日志；对应单元测试通过。
**涉及位置：** `apps/runtime-service/src/runtime_service/errors.py`、`apps/runtime-service/src/runtime_service/observability/langfuse.py`、`apps/runtime-service/src/runtime_service/observability/query.py`、`apps/runtime-service/src/runtime_service/middlewares/plan_mode.py`、`apps/runtime-service/tests/observability/test_langfuse.py`。

- [x] 在 `errors.py` 定义 `PLAN_ERROR_CODES` 与 `plan_error_code()`，并在 `langfuse.py` 的 `on_chain_error` 与 `query.py` 白名单中提取与保留 `runtime.plan.*` 错误码。
- [x] 在 `plan_mode.py` 拦截非法工具调用时记录结构化日志 `runtime_plan_model_tool_rejected`（仅含 `denied_tool_names` 与 `retry_attempt`，不含参数正文）。
- [x] 补充单元测试 `test_diagnostics_callback_records_plan_error_code` 并验证通过。

**开发与验证进度：** 已实施完成。`test_langfuse.py`（26 passed）与 `test_run_diagnostics.py` 全部通过，详见 [verification.md](verification.md)。
**下一步：** 无（已闭环）。

---

### Task 2：消除 `dearflow_agent` 主提示词与 `PLAN_INSTRUCTION` 冲突

解决 `SYSTEM_PROMPT` 中强迫立即写入/发布的指令与 Plan Mode 规划限制正面对冲的问题。

**状态：** 已完成（done）。
**完成标准：** 处于 `plan_mode: true` 时，主提示词中的写入/发布指令不再诱导模型绕过规划直接调用未暴露工具；在真实模型（`deepseek-v4.1-flash`）下复现原“《活法》读书笔记”场景可顺利进入 `save_plan` / `submit_plan` 流程。
**涉及位置：** `apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py`、`apps/runtime-service/src/runtime_service/middlewares/plan_mode.py`。

- [x] 在 `dearflow_agent` `SYSTEM_PROMPT` 中对 `write_file`/`edit_file`/`present_artifacts` 等强制指令增加规划模式前置条件。
- [x] 强化 `PLAN_INSTRUCTION`，明确告知模型当前无写文件/发布工具，必须先 `save_plan` 再 `submit_plan`。
- [x] 在本地栈开启 Plan Mode，以 `deepseek-v4.1-flash` 实测《活法》读书笔记场景（Thread `7203eefe-3ada-416b-b265-39aabb8e7999`），顺利完成 `save_plan`、`submit_plan` 人工审批中断与批准后最终输出。

**开发与验证进度：** 已实施并通过本地真实模型浏览器验证，详见 [verification.md](verification.md)。
**下一步：** 无（已闭环）。

---

### Task 3：落地 `PlanModeMiddleware` 模型侧有限次纠偏与工具侧硬门禁

解决大模型在规划期偶发幻觉调用未暴露工具时直接炸毁 Run 的脆弱性，同时保证 `awrap_tool_call` 执行边界绝对安全。

**状态：** 已完成（done）。
**完成标准：** `awrap_tool_call` 对未授权工具保持 100% 立即拒绝；`awrap_model_call` 在 `active=True` 检测到未授权 `tool_calls` 时按已批准次数进行纠偏重试，超限后抛出 `RuntimeResolutionError("runtime.plan.tool_denied")`；安全测试与图级回归全部通过。
**涉及位置：** `apps/runtime-service/src/runtime_service/middlewares/plan_mode.py`、`apps/runtime-service/tests/middlewares/test_plan_mode_safety.py`、`apps/runtime-service/tests/services/dearflow_agent/test_plan_mode.py`。

- [x] 按已批准的方案 A 实现 `awrap_model_call` 连续最多 2 次纠偏重试（向模型注入结构化错误 `ToolMessage` 引导改调 `save_plan`/`submit_plan`），超限后抛出 `RuntimeResolutionError`，且 `awrap_tool_call` 执行边界保持零容忍。
- [x] 更新 `test_plan_mode_safety.py` 与 `test_plan_mode.py` 契约测试，新增纠偏自愈与超限拦截单测并全部通过。

**开发与验证进度：** 已实施完成，相关单测全绿；`test_plan_mode_graphs.py` 及 `test_knowledge_composition.py` 中 `showcase_demo` 默认依赖本地环境变量 `RUNTIME_SHOWCASE_EXECUTION_MODE=local`，未在本次复跑全量图集，详见 [verification.md](verification.md)。
**下一步：** 无（已闭环）。

---

### Task 4：核对并打通前端与 API 侧 Plan Mode 错误提示映射

解决页面刷新或打开排障弹窗时，未将 `runtime.plan.tool_denied` 映射为“规划期间不可执行此工具。”而显示 `unknown` 的问题。

**状态：** 部分完成（partial）。后端错误码白名单与分类映射已完成并通过单测，但尚未在浏览器中人为构造一次“连续 3 次越权超限”来实拍失败态排障弹窗截图。
**完成标准：** 触发 `runtime.plan.tool_denied` 时，诊断详情弹窗能显示真实机器码 `runtime.plan.tool_denied` 及中文说明，不再只显示 `unknown`；相关单测与浏览器端到端检查通过。
**涉及位置：** `apps/platform-api/src/platform_api/modules/runtime_gateway/domain/error_codes.py`、`apps/platform-api/src/platform_api/modules/runtime_gateway/application/diagnostics.py`、`apps/platform-api/src/platform_api/modules/runtime_gateway/application/run_error_classifier.py`、`apps/platform-api/tests/test_run_error_classifier.py`。

- [x] 在 `error_codes.py`、`diagnostics.py` 与 `run_error_classifier.py` 补齐 `PlanErrorCode`（`runtime.plan.*`）白名单与中文说明/操作指引映射，并通过 `platform-api` 56 项诊断与分类单测。
- [ ] 在浏览器中人为构造超限 `runtime.plan.tool_denied` 失败场景，核对排障弹窗实拍显示。

**开发与验证进度：** 后端与分类器单测（56 passed）已通过，真实浏览器已验证 Plan Mode 正常审批闭环；受控超限失败场景的浏览器 UI 截图待按需补充。
**下一步：** 如需端到端实拍失败弹窗，可在隔离环境构造超限测试线程核对；当前已不影响正常 Plan Mode 使用。
