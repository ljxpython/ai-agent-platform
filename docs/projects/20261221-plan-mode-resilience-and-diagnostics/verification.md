# 验证计划与记录

## 验收要求

1. **安全底线不回退**：`apps/runtime-service/tests/middlewares/test_plan_mode_safety.py` 全部通过，`awrap_tool_call` 对非只读工具、伪造工具、混合批次调用仍 100% 拒绝。
2. **契约与图级回归**：`apps/runtime-service/tests/services/dearflow_agent/test_plan_mode.py`、`apps/runtime-service/tests/services/test_plan_mode_graphs.py` 及相关观测测试通过。
3. **真实场景闭环**：在本地栈开启 Plan Mode，以 `deepseek-v4.1-flash` 复现“《活法》读书笔记 -> `request_information` 补充信息 -> 恢复执行”，确认能够正常进入 `save_plan` + `submit_plan` 审批流并批准执行。
4. **可观测性与前端展示**：构造触发 `runtime.plan.tool_denied` 的受控场景，确认 Worker 日志包含脱敏的工具名、`/diagnostics` 返回 `error_code: "runtime.plan.tool_denied"`，且前端排障弹窗不再显示 `unknown`。

## 阶段验证（Phase）

### 1. 单元测试（2026-12-21）

- **Runtime Service Plan Mode 与观测测试**：
  - 命令：`cd "apps/runtime-service" && .venv/bin/pytest -q "tests/middlewares/test_plan_mode_safety.py" "tests/services/dearflow_agent/test_plan_mode.py" "tests/observability/test_run_diagnostics.py"` -> **73 passed**（含新增的模型纠偏恢复、超限抛出 `runtime.plan.tool_denied` 与安全门禁断言）。
  - 命令：`cd "apps/runtime-service" && .venv/bin/pytest -q "tests/observability/test_langfuse.py"` -> **26 passed**（含新增的 `test_diagnostics_callback_records_plan_error_code`，验证 `RuntimeResolutionError("runtime.plan.tool_denied")` 写入 `error_code`）。
- **Platform API 诊断与错误分类测试**：
  - 命令：`cd "apps/platform-api" && .venv/bin/python -m pytest -q "tests" -k "diagnostic or error_classifier"` -> **56 passed**（含新增的 `test_classify_plan_mode_errors`）。

### 2. 本地栈真实模型浏览器验证（2026-12-21）

- **环境**：主工作区本地栈 5 服务已通过 `scripts/local-stack.sh restart` 重载新代码（`Web 3000` / `API 2142` / `Runtime 8123` 健康就绪）。
- **实测链路（Thread `7203eefe-3ada-416b-b265-39aabb8e7999`）**：
  - 选择模型 `deepseek-v4.1-flash`（`maomaoai`），在 `+` 菜单启用 `先规划 (Plan Mode)`，发送《活法》读书笔记需求。
  - 智能体依次调用 `save_plan` 生成《活法》读书笔记写作计划，随后调用 `submit_plan` 触发原生人工审批中断（`v1 · sha256:1d7f12142…`）。
  - 点击 `批准并开始执行` 后，19.2 秒内完成最终 500 字读书笔记输出，全程无 `runtime.plan.tool_denied` 或其他异常报错。

## 整体验收（Final）

> 尚未执行完整 Final：受控超限失败场景的浏览器 UI 截图核对、以及 `test_plan_mode_graphs.py`（含 `showcase_demo` 本地模式环境变量）尚未补齐。
