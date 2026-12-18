# 确定性控制与防失控护栏在本项目的落地实践（实践篇）

> **对应理论篇**：[enterprise-agent-guardrails-theory.md](./enterprise-agent-guardrails-theory.md)
> **审计与改造决策**：[20261218-agent-guardrails-and-deterministic-control-audit.md](../decisions/20261218-agent-guardrails-and-deterministic-control-audit.md)

---

## 1. 现有护栏能力全景映射

`ai-agent-platform` 已在 `apps/runtime-service/src/runtime_service/middlewares/` 与 `gateway_budget/` 建立了相当完备的护栏中间件体系，整体工程细节处于较高水准：

| 理论模块 | 本项目已实现组件 | 核心亮点与源码位置 |
| :--- | :--- | :--- |
| **步数与调用限制** | `ExecutionBudgetMiddleware`<br>`SoftToolCallBudgetMiddleware` | [execution_budget.py](../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py)：接近上限时注入 `WRAPUP_INSTRUCTION` 预警，耗尽后调用 `disable_tool_calls` 物理禁用工具并强制纯文本收尾，同时发出 `runtime_budget_notice` 事件 |
| **双层超时控制** | `RunBudget`<br>`TimeoutWrapupMiddleware`<br>`ModelCallTimeoutMiddleware` | [run_budget.py](../../apps/runtime-service/src/runtime_service/runtime/run_budget.py)、[timeout_wrapup.py](../../apps/runtime-service/src/runtime_service/middlewares/timeout_wrapup.py)、[model_call_timeout.py](../../apps/runtime-service/src/runtime_service/middlewares/model_call_timeout.py)：Worker 下发统一 UTC 死线并默认预留 120s 收尾窗口；单次模型调用使用 `asyncio.timeout`（默认 600s） |
| **Token 与网关预算** | `TokenBudgetMiddleware`<br>`GatewayBudgetDispatchGuard` | [token_budget.py](../../apps/runtime-service/src/runtime_service/middlewares/token_budget.py)、[gateway_budget/service.py](../../apps/runtime-service/src/runtime_service/gateway_budget/service.py)、[worker_guard.py](../../apps/runtime-service/src/runtime_service/gateway_budget/worker_guard.py)：支持 `exit_behavior="end"` 软着陆与 PostgreSQL 触发器围栏 |
| **死循环检测** | `LoopDetectionMiddleware` | [loop_detection.py](../../apps/runtime-service/src/runtime_service/middlewares/loop_detection.py)：对工具参数与输出文本做 SHA-256 签名，连续 3 次警告、5 次抛 `RuntimeExecutionError` 阻断；并在结果超 64KB 或截断时跳过以防误杀正常翻页 |
| **异常重试与备选模型** | `ModelResilienceMiddleware`<br>`RuntimeModelRetryMiddleware`<br>`DelegatedTaskRetryMiddleware` | [model_resilience.py](../../apps/runtime-service/src/runtime_service/middlewares/model_resilience.py)、[retry.py](../../apps/runtime-service/src/runtime_service/middlewares/retry.py)：精确区分瞬态错误与配额/上下文硬错误；支持 `Retry-After`；内置 `_OutputObserver` / `_StreamGuard` 严禁流式吐字后重入；切换备选模型前通过 `_check_fallback_capabilities` 校验多模态/工具/Thinking 块兼容性 |
| **输入校验与权限** | Pydantic `strict=True`<br>`require_tool_access` | [tool_access.py](../../apps/runtime-service/src/runtime_service/runtime/tool_access.py)、[dearflow_agent/middleware/clarification.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/clarification.py)：控制面契约严格 `extra="forbid", strict=True`，工具调用支持 `repair_model_tool_calls` |

---

## 2. 对照理论篇：当前项目的 5 个核心短板

尽管底座扎实，对照企业级防失控标准仍存在以下待补齐项：

1. **关键护栏环境变量默认关闭（生产配置风险）**：
   - `AGENT_LOOP_DETECTION_ENABLED` 默认为 `"0"`（实测线上节点也未显式开启，导致死循环检测未生效）；
   - `RUNTIME_GATEWAY_BUDGET_ENABLED` 与 `RUNTIME_USAGE_ENABLED` 默认 `"false"`；
   - `TokenBudgetMiddleware` 默认 `RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR="error"`（未设为 `"end"` 时耗尽直接报错）。
2. **死循环检测存在“换参报错”盲区，且缺少通用工具级硬超时**：
   - `LoopDetectionMiddleware` 仅校验 `READ_TOOLS` 且要求参数与结果完全一致；若模型遇到工具报错后微调参数连续失败，无法在早期拦截。
   - 缺少统一的 `ToolTimeoutMiddleware` 为所有普通/MCP 工具提供 `asyncio.timeout` 兜底。
3. **业务 Agent 最终输出缺少统一的 Schema 自愈闭环**：
   - 除 `dearflow_agent/middleware/memory.py` 局部使用 `with_structured_output` 外，`eval_diagnosis`、`eval_copilot` 等未在运行时强制约束最终输出格式，也缺少 `StructuredOutputGuardMiddleware`（精简 `ValidationError` 喂回自愈 1~2 次 + 异构 `SchemaAdapter`）。
4. **缺少跨请求的全局模型熔断器（`ModelCircuitBreaker`）**：
   - `ModelResilienceMiddleware` 当前的 `cooldowns` 仅存在于单次请求 `_Invocation` 实例内。主模型长时间不可用时，每个新请求仍会先撞一次主模型超时再切备选模型。
5. **缺少 Tier 3 确定性规则降级链路**：
   - 当主备模型全部不可用（`runtime.model.retry_exhausted`）时，目前仅记录诊断事件并上抛异常，核心问答/助理路径尚无纯检索/规则兜底通道。

---

## 3. 后续落地优先级

按照风险与投入产出比，建议按以下三批推进（详细方案见决策文档）：
- **P0（配置收口 + 工具护栏）**：生产环境开启 `AGENT_LOOP_DETECTION_ENABLED=1` 与 `RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR=end`；在 `LoopDetectionMiddleware` 增加同一工具连续报错熔断；新增 `ToolTimeoutMiddleware`。
- **P1（消除级联超时）**：在 `ModelResilienceMiddleware` 外层接入进程级/Redis 共享的 `ModelCircuitBreaker`。
- **P2（输出自愈 + 终极兜底）**：落地 `StructuredOutputGuardMiddleware`；为问答/调研类 Graph 接入 Tier 3 确定性知识检索兜底链路。
