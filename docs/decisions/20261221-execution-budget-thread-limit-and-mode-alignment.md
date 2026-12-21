# 执行预算、会话级调用上限与执行模式语义对齐决策记录

- **日期**：2026-12-21
- **状态**：待评审（proposed — 仅记录走读发现与优化结论，除前端预算文案已对齐外，后端行为尚未修改）
- **关联范围**：`platform-web`、`platform-api`、`runtime-service`

## 1. 背景与走读发现

在对对话页「先规划（Plan Mode）」「执行模式（Execution Mode）」及「递归上限（Recursion Limit）」做端到端代码走读时，确认了以下事实与问题现象。

### 1.1 会话级硬上限（`thread_limit`）会误杀正常长会话

- 项目目前**没有**“用户最多能发多少轮对话”的硬限制。
- `recursion_limit`（默认 `1000`，网关校验范围 `1..1000`）是 **LangGraph 单次 Run 的图节点跳转上限**，每次新发消息都会从 `0` 重新计数，**不会**影响用户持续多轮对话。
- 真正会导致长会话中途硬报错停机的，是 `ExecutionBudgetMiddleware` 和 `ToolCallLimitMiddleware` 上配置的会话级累计次数上限 `thread_limit`（`exit_behavior="error"`）：
  - `dearflow_agent` 默认按 `run_limit × 10` 计算（例如 `flash` 为模型 `240` / 工具 `500`，`standard` 为模型 `500` / 工具 `1000`）。纯聊天可维持数百轮，但重度 Agent 任务（单轮 15 次模型 / 30 次工具调用）约 16～33 轮即触发硬报错。
  - 更明显的问题在于 `dearflow_agent` 的子 Agent 委派限制：`ToolCallLimitMiddleware(tool_name="task", run_limit=10, thread_limit=10, exit_behavior="error")`。`thread_limit` 与 `run_limit` 相同，意味着整条会话累计委派超过 10 次后直接硬报错，在 `ultra` 模式下两三个复杂研究问题即可耗尽。

### 1.2 环境变量一刀切覆盖模式梯度

在 `dearflow_agent` 中，只要设置了 `AGENT_MODEL_CALL_LIMIT_PER_RUN`、`AGENT_MODEL_CALL_LIMIT_PER_THREAD`、`AGENT_TOOL_CALL_LIMIT_PER_RUN`、`AGENT_TOOL_CALL_LIMIT_PER_THREAD` 任意正整数环境变量，就会直接覆盖 `MODES` 中 `flash` / `standard` / `pro` / `ultra` 的默认预算，使四档模式失去步数梯度。

此外，目前仅 `dearflow_agent` 与 `showcase_demo` 读取这 4 个环境变量；`reference_agent`、`workflow_demo`、`eval_diagnosis`、`eval_copilot`、`platform_assistant` 均为代码内硬编码。

### 1.3 `execution_mode` 跨 Agent 语义不一致与冗余对象构造

- `dearflow_agent` 完整消费了 `AgentMode` 的全部字段（推理控制、裁剪 `write_todos` / `task`、步数预算、子 Agent 装配、观测打标）。
- `enterprise_office_assistant` 和 `enterprise_workflow_hybrid` 虽然在能力声明 `_GRAPH_EXECUTION_MODES` 中开放了四档选择，但实际只将 `execution_mode` 传给 `apply_reasoning` 控制合成/交付模型的思考开关（且默认 `flash`），并未联动规划、委派或步数预算。
- 由于 `apply_reasoning` 中 `disable = mode.name in {"flash", "standard"}`，`flash` 与 `standard` 的推理参数完全相同；但 `enterprise_office/agent.py` 判断复用时写的是 `synth_mode.name == flash_mode.name`，用户选择 `standard` 时会额外构造一个参数完全相同的 `ResilientModelCaller`。

### 1.4 显式勾选 `plan_mode=true` 时，批准后当前 Run 仍无 MCP 工具

- `dearflow_agent` 与 `showcase_demo` 在工厂函数装配阶段通过 `if not context.offload_conversation and not context.plan_mode:` 跳过 `load_mcp_tools()`。
- 当用户手动勾选「先规划」时，整轮 Run（含 `interrupt()` 审批通过后的 resume 恢复段）因 `context.plan_mode` 仍为 `true`，MCP 工具不会加载，批准后也无法在当前 Run 中使用。
- 仅在模型主动调用 `enter_plan_mode()` 触发规划时（启动时 `context.plan_mode` 为 `false`），MCP 已加载，经 `PlanModeMiddleware` 拦截并在批准后恢复。两条触发路径行为不一致。

### 1.5 已完成的小修复

- 前端 `ChatRunOptionsDialog.vue` 原先将 `Pro` 和 `Ultra` 卡片都写死为“有界预算 100 步”，与后端 `modes.py`（`pro`: 模型 100 / 工具 200；`ultra`: 模型 200 / 工具 500）不一致。本次已将四档卡片文案全部对齐 `modes.py`，并通过 `useChatRunConfig.spec.ts`（5/5）与 `vue-tsc --noEmit`。

## 2. 结论与设计原则

1. **单轮必须限，会话累计次数不硬杀**
   - 保留单轮 `run_limit` 与 LangGraph `recursion_limit` 作为防死循环护栏。
   - 长会话应当允许用户持续对话：`thread_limit`（尤其是 `task` 委派的 `thread_limit=10`）不应以 `exit_behavior="error"` 硬性终止正常会话，后续评估调整为 `None`（不限）或仅告警。
2. **成本与滥用防护下沉到预算治理层，而非会话计数层**
   - 成本与风控由项目/租户/用户级 Token 与金额预算及网关限流负责，避免误伤重度办公用户。
   - 长会话延迟与窗口膨胀由上下文压缩/摘要（`ConversationOffloadingMiddleware`）与 Checkpoint 裁剪控制。
3. **梳理参数暴露与模式语义**
   - 评估将 `recursion_limit` 收敛为高级参数或默认托管，避免普通用户混淆图步数与模型/工具调用上限。
   - 明确各 Agent 对 `execution_mode` 的能力边界（例如仅支持思考开关的图，不应暗示支持子 Agent 委派或 200 步预算），并优化 `enterprise_office` 中 `standard` 与 `flash` 的 caller 复用判断。
   - 评估将 `AGENT_*_LIMIT_*` 环境变量调整为“全局封顶/兜底”，避免直接抹平 `flash` 与 `ultra` 的档位差异。
4. **Plan Mode MCP 拦截归位到中间件层**
   - 评估移除工厂函数中 `load_mcp_tools` 前的 `and not context.plan_mode`，由 `PlanModeMiddleware` 在规划态（`active=true`）拦截未审查的 MCP 工具、批准后（`active=false`）自动恢复；规划期确需只读 MCP 时，按具体实现人工审查后加入 `readonly_tools` 白名单（禁止凭 `readOnlyHint=true` 自动放行）。

## 3. 涉及代码索引（相对路径）

- 后端执行模式与推理控制：`../../apps/runtime-service/src/runtime_service/runtime/modes.py`
- 后端能力声明矩阵：`../../apps/runtime-service/src/runtime_service/runtime/capabilities.py`
- 后端规划白名单与状态机：`../../apps/runtime-service/src/runtime_service/runtime/planning.py`
- 后端规划中间件与工具：`../../apps/runtime-service/src/runtime_service/middlewares/plan_mode.py`、`../../apps/runtime-service/src/runtime_service/tools/plan_mode.py`
- 后端执行预算中间件：`../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py`
- 各 Agent 装配点：
  - `../../apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py`
  - `../../apps/runtime-service/src/runtime_service/services/demo/showcase_demo/agent.py`
  - `../../apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py`
  - `../../apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/agent.py`
- 网关契约与递归上限校验：
  - `../../apps/platform-api/src/platform_api/core/runtime_contract.py`
  - `../../apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py`
- 前端运行参数弹窗与配置：
  - `../../apps/platform-web/src/modules/chat/components/ChatRunOptionsDialog.vue`
  - `../../apps/platform-web/src/modules/chat/composables/useChatRunConfig.ts`

## 4. 后续待评估优化项

- [ ] 核对现有测试对 `thread_limit`（含 `task` 委派 `thread_limit=10`）的契约断言，制定放开方案（设为 `None` 或仅告警）。
- [ ] 决定 `AGENT_*_LIMIT_*` 环境变量的语义（全局上限封顶 vs 显式覆盖）及是否推广至其他 Agent。
- [ ] 对齐 `enterprise_office_assistant` 与 `enterprise_workflow_hybrid` 的 `execution_mode` 能力语义与 caller 复用逻辑。
- [ ] 核对 Plan Mode 安全测试，评估是否去掉装配层 `and not context.plan_mode` 以统一两条触发路径在批准后的 MCP 可用性。
