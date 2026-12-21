# 整体方案与决策取舍

## 设计目标

1. **守住安全底线**：Plan Mode 激活期间，任何非只读、非规划控制工具的实际执行仍 100% 在工具执行边界被阻断，绝不发生未审批写入或外部副作用。
2. **消除无谓崩溃**：区分“恶意/绕过执行”与“模型偶发幻觉调用”，在模型输出阶段给予有限次纠偏机会，引导模型改用 `save_plan` + `submit_plan` 完成规划。
3. **消除指令冲突**：让主提示词与 `PlanModeMiddleware` 注入的规划约束协同，而非互相打架。
4. **排障透明可追**：无论发生何种 `RuntimeResolutionError`，诊断记录、Worker 日志与前端排障弹窗都能明确展示真实 `error_code`、友好中文提示及被拒绝的工具名（不含敏感入参）。

## 核心方案

### 1. 模型侧有限次纠偏 + 工具侧硬门禁（待评审确认）

- **现状**：`apps/runtime-service/src/runtime_service/middlewares/plan_mode.py` 中，`awrap_model_call` 与 `awrap_tool_call` 均直接抛出 `RuntimeResolutionError("runtime.plan.tool_denied")`。
- **方案**：
  - `awrap_tool_call` 保持绝对硬门禁不变（所有 `test_plan_mode_safety.py` 绕过测试继续直接抛出 `runtime.plan.tool_denied`）。
  - 在 `awrap_model_call` 中，当 `active=True` 且模型返回的 `tool_calls` 包含未授权工具时：
    - 记录结构化诊断事件/日志（包含被拒绝的工具名 `denied_tools`、Run ID、Thread ID）。
    - **方案 A（推荐）：有限次模型纠偏（如单次 Run 或连续最多 2 次）**——不立即中断 Run，而是将本次越权调用拦截，向模型返回明确的纠偏反馈（告知当前处于规划模式，禁止使用该工具，请使用 `save_plan` / `submit_plan` 或只读工具），触发模型重新生成；若连续纠偏超过上限仍调用未授权工具，再抛出 `RuntimeResolutionError("runtime.plan.tool_denied")`。
    - **方案 B（保守）：保持零容忍**——维持一刀切抛异常，仅靠优化提示词和修复错误透传。
  - **影响**：选择方案 A 需同步评估并更新 `apps/runtime-service/tests/services/dearflow_agent/test_plan_mode.py` 与 `apps/runtime-service/tests/services/test_plan_mode_graphs.py` 中“单次越权调用即抛异常”的契约断言（改为验证先纠偏、超限后抛异常，且实际工具 handler 全程 0 次执行）。

### 2. 消除 `SYSTEM_PROMPT` 与 `PLAN_INSTRUCTION` 冲突

- **现状**：`apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py` 中的 `SYSTEM_PROMPT` 在末尾和正文多处强调“必须直接调用 `write_file`、`edit_file` 等工具落地”、“立即调用 `present_artifacts` 发布”；而 `PlanModeMiddleware` 仅追加一段英文 `PLAN_INSTRUCTION`。
- **方案**：
  - 将 `PLAN_INSTRUCTION` 优化为高优先级、结构清晰的约束声明（明确指出：当前处于规划审批阶段，**写入/执行/发布类工具已被运行时隐藏且不可用**，完成调研后**必须先调用 `save_plan`，再单独调用 `submit_plan`**）。
  - 排查 `dearflow_agent`（及其他支持 Plan Mode 的图）在 `plan_mode=True` 时是否对 `SYSTEM_PROMPT` 中的“立即写入/立即发布”强制条款增加条件作用域（例如注明“仅在非规划模式或计划批准后执行”），避免主提示词与规划约束正面对冲。

### 3. 诊断 `error_code` 采集与前端错误透传补齐

- **现状**：
  - `apps/runtime-service/src/runtime_service/observability/langfuse.py` 第 351–356 行的 `on_chain_error` 仅提取了 `RuntimeExecutionError`（限 `runtime.loop.detected`）和 `RuntimeWorkspaceError` 的 `error_code`，导致 `RuntimeResolutionError`（含 `runtime.plan.*`）的 `error_code` 为 `null`。
  - `apps/platform-api/src/platform_api/adapters/langgraph/sdk_client.py` 已定义 `_PLAN_EXECUTION_MESSAGES`（含 `"runtime.plan.tool_denied": "规划期间不可执行此工具。"`），但诊断详情接口与刷新后的 Run 列表均未将其准确送达前端。
- **方案**：
  - 在 `langfuse.py` 的 `on_chain_error` 中统一提取 `RuntimeErrorBase`（含 `RuntimeResolutionError`、`RuntimeExecutionError`、`RuntimeWorkspaceError`）的稳定 `error.code`（过滤敏感字段，仅保留已定义的机器码）。
  - 在 `PlanModeMiddleware` 抛出 `runtime.plan.tool_denied`（或记录拦截事件）时，在结构化日志中输出安全脱敏的 `denied_tool_names`，便于排障定位具体越权工具。
  - 核对 `platform-api` 诊断聚合与 `platform-web` 排障弹窗，确保 `error_code: "runtime.plan.tool_denied"` 时页面能正确映射并展示 `"规划期间不可执行此工具。"`，而非 `unknown`。

## 人工评审清单（已于 2026-12-21 确认批准）

| 编号 | 待确认事项 | 评审结论 |
| --- | --- | --- |
| G01 | `PlanModeMiddleware.awrap_model_call` 是否允许有限次模型纠偏（方案 A）还是维持单次越权即失败（方案 B）？ | **已批准：方案 A**（连续最多 2 次纠偏，超限仍越权再抛 `runtime.plan.tool_denied`；工具执行侧 `awrap_tool_call` 保持零容忍） |
| G02 | 纠偏提示词与 `PLAN_INSTRUCTION` 是否允许调整为明确约束并消除与主提示词冲突？ | **已批准：同意**（明确约束语义，并保持非中文图测试兼容性） |
| G03 | 是否授权统一修改 `runtime-service` 与必要的 `platform-api`/`platform-web` 错误展示并做本地验证？ | **已批准：同意** |
