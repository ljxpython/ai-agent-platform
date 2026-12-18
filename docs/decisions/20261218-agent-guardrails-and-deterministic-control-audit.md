# 生产级 Agent 确定性控制与防失控护栏（Guardrails）现状盘点与优化方案

- **状态**：待立项（Proposed）
- **日期**：2026-12-18
- **关联决策**：
  - [20261208-agent-loop-and-budget-hardening.md](./20261208-agent-loop-and-budget-hardening.md)
  - [20261208-model-resilience-v2-improvements.md](./20261208-model-resilience-v2-improvements.md)
- **关联源码**：
  - 执行与工具预算：`apps/runtime-service/src/runtime_service/middlewares/execution_budget.py`
  - 死循环检测：`apps/runtime-service/src/runtime_service/middlewares/loop_detection.py`
  - 超时与收尾：`apps/runtime-service/src/runtime_service/middlewares/timeout_wrapup.py`、`apps/runtime-service/src/runtime_service/middlewares/model_call_timeout.py`、`apps/runtime-service/src/runtime_service/runtime/run_budget.py`
  - Token 与网关预算：`apps/runtime-service/src/runtime_service/middlewares/token_budget.py`、`apps/runtime-service/src/runtime_service/gateway_budget/service.py`、`apps/runtime-service/src/runtime_service/gateway_budget/worker_guard.py`
  - 重试、容灾与错误观测：`apps/runtime-service/src/runtime_service/middlewares/model_resilience.py`、`apps/runtime-service/src/runtime_service/middlewares/retry.py`、`apps/runtime-service/src/runtime_service/middlewares/model_errors.py`
  - 结构化输出与校验：`apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/memory.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/schemas.py`、`apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py`、`apps/runtime-service/src/runtime_service/runtime/tool_access.py`

---

## 1. 背景与总体评估

大模型本质上是概率采样器，生产级 Agent 必须遵循**“大脑（概率推理）与方向盘/刹车片（确定性控制）剥离”**的原则：LLM 仅负责单步决策，外层的循环控制、预算账本、参数与输出强校验、熔断降级必须由确定性代码接管。

基于对当前代码库的逐模块审计，平台已在 `runtime-service` 中间件层和 `gateway_budget` 建立了较完整的护栏底座，但在**默认开关生效、跨请求熔断、通用工具超时、输出 Schema 闭环自愈、以及确定性规则兜底链路**上仍存在明显缺口。

| 护栏维度 | 当前完成度 | 已具备能力 | 核心短板 / 待补齐项 |
| :--- | :---: | :--- | :--- |
| **步数、超时与预算熔断** | ~80% | `ExecutionBudgetMiddleware` / `SoftToolCallBudgetMiddleware` 软着陆收尾、`RunBudget` + `TimeoutWrapupMiddleware`、`ModelCallTimeoutMiddleware`、`TokenBudgetMiddleware`、`GatewayBudgetDispatchGuard` + PG 围栏、`LoopDetectionMiddleware` | 1. 关键开关（`AGENT_LOOP_DETECTION_ENABLED`、`RUNTIME_GATEWAY_BUDGET_ENABLED`、`RUNTIME_USAGE_ENABLED`）默认关闭<br>2. 死循环检测仅覆盖参数与结果完全一致的只读批次，缺“连续报错换参重试”拦截<br>3. 缺少统一的通用工具执行硬超时中间件（`ToolTimeoutMiddleware`） |
| **输入输出强校验** | ~40% | 控制面与契约层广泛使用 Pydantic `ConfigDict(extra="forbid", strict=True)`；`tool_access.py` 权限隔离；`memory.py` 局部使用 `with_structured_output` | 1. 业务 Agent 最终输出缺少统一的 Schema 强约束与校验<br>2. 缺少校验失败（`ValidationError`）精简反馈给模型自愈重试（1~2 次）的通用中间件<br>3. 缺少跨模型（不支持 `strict: true`）的 `SchemaAdapter` 兼容层 |
| **异常重试与模型 Fallback** | ~85% | 精确区分瞬态错误与不可重试错误；支持 `Retry-After`；`_OutputObserver` / `_StreamGuard` 防止流式已输出时重入；`ModelResilienceMiddleware` 支持备选模型及多模态/工具能力预检 | 1. `cooldowns` 仅限单次 `_Invocation` 实例，缺少**跨请求的全局滑动窗口熔断器（Circuit Breaker）**<br>2. 主模型故障期间每个新请求仍需先撞一次主模型超时 |
| **确定性规则降级（Tier 3）** | 0% | 已有 `ModelErrorMiddleware` 记录失败事件并上抛异常终止 | 1. 主备模型全挂后无退化回确定性规则/检索/表单引导的逃生链路 |

---

## 2. 分模块问题剖析与详细优化方案

### 2.1 步数、超时与预算熔断

#### 现状与问题
1. **默认关闭导致线上可能未生效**：
   - `LoopDetectionMiddleware` 受 `AGENT_LOOP_DETECTION_ENABLED` 控制，默认值为 `"0"`。
   - `GatewayBudgetDispatchGuard` 受 `RUNTIME_GATEWAY_BUDGET_ENABLED` 与 `RUNTIME_USAGE_ENABLED` 控制，默认均为 `"false"`。
   - `TokenBudgetMiddleware` 默认 `RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR="error"`，未显式设为 `"end"` 时耗尽直接抛错而非软着陆。
2. **“换参报错”死循环盲区**：
   - `LoopDetectionMiddleware` 仅校验 `READ_TOOLS` 且要求参数签名与返回文本完全一致才计入重复（`WARN_THRESHOLD = 3`，`HARD_LIMIT = 5`）。当模型遇到工具报错后“微调参数再试”（参数不同但连续 `status="error"`）时，无法在早期拦截，只能等到步数或超时上限才停止。
3. **缺少通用工具级超时护栏**：
   - 模型侧已有 `ModelCallTimeoutMiddleware`（默认 600s），但普通工具与外部 MCP 工具没有统一的 `asyncio.timeout` 包装，慢工具可能长期占用协程并拖垮整体 `RunBudget`。

#### 优化方案
1. **生产环境基线配置收口**：
   - 在部署契约与配置校验中明确生产默认开启：`AGENT_LOOP_DETECTION_ENABLED=1`、`RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR=end`，并按环境推进开启网关预算护栏。
2. **增强死循环检测（新增连续报错熔断维度）**：
   - 在 `LoopDetectionMiddleware` 中增加连续错误计数状态：
     - 同一工具连续返回 `status="error"` 达 `3` 次（即使参数不同），注入高优先级系统提示禁止继续尝试该工具，要求基于已有信息收尾或转人工；
     - 任意工具累计连续报错达 `5` 次直接触发软收尾或终止，记录 `stop_reason="consecutive_tool_errors"`。
3. **新增统一 `ToolTimeoutMiddleware`**：
   - 在 `runtime_service/middlewares/` 新增 `tool_timeout.py`：
     - 为所有工具调用设置默认硬超时（如 `default_timeout_s = 30.0`，支持按工具名白名单覆盖长耗时工具如沙箱执行 `120.0`）。
     - 若存在 `RunBudget`，每次工具调用的超时取 `min(tool_timeout_s, max(1.0, budget.remaining_s - wrapup_reserve))`，避免单次工具吃光收尾时间。
     - 超时后捕获 `TimeoutError` 并返回结构化的 `ToolMessage(status="error", content="工具执行超时（>Xs），请勿重复等待，改用其他方式或直接总结。")`，让 Agent 有机会做容错决策。

---

### 2.2 输入输出强校验与自愈闭环

#### 现状与问题
1. **最终输出缺少运行时强制 Schema 约束**：
   - 部分业务模块（如 `eval_diagnosis`、`eval_copilot`）虽然定义了 Pydantic `schemas.py`，但未在运行时通过 `with_structured_output` / `ToolStrategy` 强制约束模型输出，也未在解析失败时触发自动修复闭环。
2. **校验失败直接炸掉或无法利用模型自愈**：
   - 当 Pydantic 校验失败时，若直接抛 `ValidationError` 给前端体验差；若把完整的 Pydantic traceback 塞回上下文又浪费大量 Token。
3. **异构模型兼容风险**：
   - 切换至不支持原生 `strict: true` JSON Schema 的备选模型时，若强行下发 strict 参数会导致 `runtime.model.fallback_incompatible` 或供应商 400 报错。

#### 优化方案
1. **构建三层输出防御中间件（`StructuredOutputGuardMiddleware`）**：
   - **L1（协议层）**：支持原生 Structured Outputs 的模型开启 `strict: true`；不支持的模型通过统一 `SchemaAdapter` 自动降级为普通 JSON 模式 + 正则/边界提取（剥离 Markdown 代码块等非 JSON 前后缀）。
   - **L2（业务与语义层）**：使用 Pydantic v2 执行 `model_validate_json`，校验字段格式、数值边界及跨字段逻辑（`@model_validator`）。
   - **L3（精简报错局部修复闭环）**：
     - 校验失败时，提取精简错误信息（仅保留 `loc` 与 `msg`，剥离 URL 与堆栈），追加一轮修复请求喂回模型重试（**最多 1~2 次，且计入 `ExecutionBudget` 与 `TokenBudget`**）。
     - 若超过修复次数仍失败，则记录诊断事件并返回一个带 `validation_failed` 标记的确定性兜底结构，绝不直接向终端用户吐出未校验的脏文本或 500 堆栈。
2. **工具写入类调用的前置业务权限校验**：
   - 在 `tool_access.py` 基础上，明确约定所有高危写操作（修改状态、外发消息、资源变更）工具内部必须基于运行时鉴权上下文（`principal` / `tenant_id` / `project_id`）二次校验参数中的资源归属，严禁信任模型传入的任意 ID。

---

### 2.3 降级策略、全局熔断与确定性规则链路

#### 现状与问题
1. **缺少跨请求的全局熔断器**：
   - `ModelResilienceMiddleware` 当前的 `cooldowns` 仅存在于单次请求 `_Invocation` 生命周期内。一旦主模型出现区域性故障或持续 429/5xx，后续每个新请求仍需先尝试主模型、等待超时或报错后才切到备选模型，导致 P99 延迟飙升并浪费重试预算。
2. **无 Tier 3 确定性规则兜底链路**：
   - 当主模型与备选模型全部不可用（`runtime.model.retry_exhausted`）时，当前系统只能记录错误并终止任务，核心高频路径（如问答检索、意图路由、结构化信息提交）缺少不依赖 LLM 的降级通道。

#### 优化方案
1. **引入进程级/共享态熔断器（`ModelCircuitBreaker`）**：
   - 挂载在 `ModelResilienceMiddleware` 外层，按 `(provider, model_id)` 维护滑动窗口状态（内存态起步，多实例可按需接 Redis）：
     - **CLOSED（正常）**：统计最近 `N` 次（如 20 次）调用的瞬态失败率，若错误率 `> 50%` 或连续超时/5xx 达 `5` 次，状态切为 `OPEN`。
     - **OPEN（熔断）**：持续 `30s~60s`（支持指数退避），期间新请求**零延迟跳过主模型**，直接路由至 `fallback_model`。
     - **HALF-OPEN（半开）**：冷却结束后放行 `1~2` 个探测请求；成功则恢复 `CLOSED`，失败则重新 `OPEN`。
   - **预算感知退避**：重试等待前检查 `RunBudget.remaining_s`，若剩余时间不足以完成退避等待 + 一次调用，直接跳过重试进入 Fallback。
2. **关键路径接入 Tier 3 确定性规则降级链路**：
   - 在运行时入口或 `ModelResilienceMiddleware` 最终兜底钩子中，允许按 Graph 注册 `DeterministicFallbackHandler`：
     - **知识问答 / 调研类（如 `dearflow_agent`、`platform_assistant`）**：主备模型全挂时，自动降级为直接调用知识库/文档检索返回 Top-K 原始片段与出处链接，并附带明确降级提示（“智能总结服务暂不可用，已为您检索到以下相关原始资料”）。
     - **意图路由 / 表单录入类**：降级为关键词/正则规则匹配或返回静态结构化表单/转人工工单入口。
   - **常态化演练**：在 CI 或 `eval-runner` 中增加模拟全模型故障的测试用例，确保 Tier 3 降级链路不会因长期不走而腐烂失效。

---

## 3. 可观测性对齐

为支撑上述护栏的线上运营与告警，需在现有 `observability/diagnostics.py`、`observability/usage.py` 与 `run_completion` 链路中确保每条 Run 结束时统一落盘以下关键字段：

- **`stop_reason`**：`completed` | `max_steps` | `tool_budget_exhausted` | `token_budget_exhausted` | `gateway_budget_exhausted` | `timeout_wrapup` | `run_timeout` | `doom_loop` | `consecutive_tool_errors` | `fallback_deterministic`
- **`fallback_tier`**：`tier1_primary` | `tier2_fallback_model` | `tier3_deterministic`
- **`circuit_breaker_state`**：记录本次调用是否因熔断器打开而跳过主模型
- **`validation_retry_count`**：输出强校验触发的局部修复重试次数（指标异常升高通常意味着 Prompt 或 Schema 存在歧义）

---

## 4. 建议实施优先级

1. **P0（配置与低成本加固）**：梳理生产环境变量，开启 `AGENT_LOOP_DETECTION_ENABLED=1` 与 `RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR=end`；补齐 `LoopDetectionMiddleware` 连续报错拦截与 `ToolTimeoutMiddleware`。
2. **P1（稳定性核心）**：在 `ModelResilienceMiddleware` 接入 `ModelCircuitBreaker` 跨请求熔断，消除主模型故障时的无谓等待。
3. **P2（业务质量与终极兜底）**：落地 `StructuredOutputGuardMiddleware`（含 `SchemaAdapter` 与精简报错自愈）；为核心问答/助理类 Graph 接入 Tier 3 确定性检索兜底链路。
