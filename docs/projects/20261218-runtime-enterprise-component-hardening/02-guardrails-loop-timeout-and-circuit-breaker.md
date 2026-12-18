# 专题 02：确定性防失控护栏（Loop 增强、工具分级超时与跨请求熔断）

> **当前状态：** 已完成（done — Task 2.1–2.3 已全部实现并通过阶段回归；`observe_only` 与 `AGENT_LOOP_DETECTION_ENABLED` 沿用 `dearflow_agent` 环境变量模式，`ToolTimeoutMiddleware` 默认 `180s` / 慢工具 `300s`，`ModelCircuitBreaker` 采用纯进程内 20 样本滑窗与 `30s~120s` 指数退避）。
> **关联决策：** [20261218-agent-guardrails-and-deterministic-control-audit.md](../../decisions/20261218-agent-guardrails-and-deterministic-control-audit.md)
> **验收归属：** 单元测试与本地故障注入在本专题完成；多服务真实熔断/超时联调归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与问题剖析

对照《企业级生产 Agent 架构设计与落地系列 · 确定性控制与防失控护栏》的源码核对，当前护栏体系存在四处具体工程短板：

1. **`LoopDetectionMiddleware` 的两大盲区**：
   - 仅盯死 `READ_TOOLS`（`ls/read_file/glob/grep/read_reference/github_query`），而 `platform_assistant`、`eval_copilot`、`eval_diagnosis` 三个专家图目前既未挂载该中间件，且其自身只读工具（如 `inspect_incident`、`read_case_diagnosis_packet`、`fetch_cleaned_agent_trace`）也不在 `READ_TOOLS` 内——直接挂上去交集为空、等于白挂。
   - 仅拦截“参数完全一致且返回完全一致”的原地复读（正常改参数翻页不拦是对的），但缺少“同一工具微调参数后**连续返回 `status="error"`**”的死磕熔断轨道。
2. **缺少通用工具级超时兜底（`ToolTimeoutMiddleware`）**：
   - 目前只有模型层 `ModelCallTimeoutMiddleware`（默认 600s），普通/外部 MCP 工具没有统一协程超时包装；同时快工具（查库几秒）与慢工具（沙箱 `execute`、`parse_document`、`generate_image`）耗时差异极大，不能一刀切。
3. **缺少跨请求全局熔断器（`ModelCircuitBreaker`）**：
   - 当前 `ModelResilienceMiddleware` 的 `cooldowns` 绑定在单次请求的 `_Invocation` 实例上。主模型发生持续性 503/超时故障时，每个新请求仍需先傻等一次主模型超时再切 `fallback_model`。

---

## 2. 技术方案设计

### 2.1 `LoopDetectionMiddleware` 扩展与专家图接入

1. **支持显式传入自定义 `observed_tools`**：
   - 保留默认 `READ_TOOLS.intersection(tool_names)` 兼容行为，新增可选参数 `observed_tools: Iterable[str] | None = None`，允许每个专家图按需声明自己需要防复读的只读工具集。
2. **新增“换参连续报错”独立检测轨（不误杀正常翻页）**：
   - 正常变更参数且 `status="success"` 时，**绝对不拦截**；
   - 新增连续错误计数（保存在私有 `runtime_loop_state`）：同一工具连续返回 `status="error"`（即使参数每次微调不同）达 `error_warn_threshold`（如 3 次，待确认）时在下次模型请求注入警示，禁止继续调用该工具；任意工具累计连续报错达 `error_hard_limit`（如 5 次，待确认）触发软收尾或终止。
3. **三大专家图按需接入（先观察、再阻断）**：
   - `platform_assistant`、`eval_copilot`、`eval_diagnosis` 接入 `LoopDetectionMiddleware`，初期支持先以 `observe_only=True` 采集线上观察日志确认无误杀，再按确认窗口切换阻断模式。

### 2.2 `ToolTimeoutMiddleware`（三层分级超时 + `RunBudget` 约束）

在 `middlewares/tool_timeout.py` 实现独立可插拔中间件（在 `awrap_tool_call` 执行）：
1. **三层动态超时计算**：
   - 默认通用超时 `default_timeout_s = 180.0`（已确认）；
   - 按工具名覆盖字典 `per_tool_timeouts`：慢工具（如 `execute`、`parse_document`、`generate_image`、`edit_image`、`deploy_preview` 等）设为 `300.0s`（已确认），后台异步派发/取消工具可按需保持或放宽；
   - 若上下文存在 `RunBudget`，有效超时取 `min(configured_timeout, max(1.0, soft_deadline_monotonic - now))`，防止单次慢工具耗尽收尾预留时间。
2. **异常控制流铁律**：
   - `asyncio.CancelledError` 必须原样穿透传播（严禁吞掉用户会话 Stop）；
   - 仅捕获 `TimeoutError`（含 `asyncio.TimeoutError`），返回结构化 `ToolMessage(status="error", content="...")`，引导模型换路径或总结现有证据收尾。

### 2.3 `ModelCircuitBreaker`（轻量跨请求断路器，含资源开销评估）

在 `ModelResilienceMiddleware` 外层嵌入可开关的 `ModelCircuitBreaker`（按 `(provider, model_id)` 隔离）：
1. **三态流转**：
   - `CLOSED`：滑动窗口（如 `deque(maxlen=20)`）统计 `is_transient_model_error(exc)` 瞬态错误率或连续超时次数（`ContextOverflowError`、参数错、额度硬错误不触发熔断）；超阈值切为 `OPEN`。
   - `OPEN`：冷却窗口（如 `30s–60s`，支持指数退避）内新请求在进入主模型前先检查熔断器；若存在通过 `_check_fallback_capabilities` 校验的 `fallback_model`，**0 延迟直切 `fallback_model`**。
   - `HALF-OPEN`：冷却到期后仅放行 1 个并发探测请求（防惊群）；成功恢复 `CLOSED`，失败打回 `OPEN`。
2. **预算感知退避**：等待 `Retry-After` 前检查 `RunBudget` 剩余时间，不足以覆盖等待 + 单次尝试时直接跳过等待切 Fallback。
3. **资源开销评估与存储选型（已确认采用纯进程内模式）**：
   - **进程内内存滑动窗口（已确认）**：每个 `(provider, model_id)` 仅维护 1 个固定长度队列和数个标量字段，常驻内存 **< 5 KB**，查询复杂度 **O(1)（< 0.01ms）**，零额外网络 I/O（多实例共享 Redis 暂不启用）。

---

## 3. 任务清单

### Task 2.1：增强 `LoopDetectionMiddleware` 并为三大专家图按需补挂
**状态：** 已完成（done）。
**完成标准：** 支持自定义 `observed_tools` 与“同工具换参连续报错”熔断；正常改参翻页测试不误杀；三大专家图已挂载并通过装配及行为测试。
**涉及位置：** `middlewares/loop_detection.py`、`middlewares/presets.py`、`services/{dearflow_agent,platform_assistant,eval_copilot,eval_diagnosis}/agent.py`、`tests/middlewares/test_loop_detection_errors_and_experts.py`。
- [x] 为 `LoopDetectionMiddleware` 增加 `observed_tools` 参数与同工具连续 `status="error"` 检测逻辑（3 次预警 / 5 次阻断；默认保持 `None` 兼容既有 6 次分页误差探测单测）
- [x] 通过 `build_loop_detection_middlewares` 在 `dearflow_agent`、`platform_assistant`、`eval_copilot`、`eval_diagnosis` 按环境变量开关统一接入（由 `AGENT_LOOP_DETECTION_ENABLED` / `AGENT_LOOP_OBSERVATION_ENABLED` 控制 `observe_only`）
- [x] 补齐“正常改参翻页放行”、“同工具换参连续报错拦截”、“观察模式只记日志不拦截”、“专家图自定义只读工具拦截”单测

**开发与验证进度：** 已完成实施并验证：`test_loop_detection.py` 与 `test_loop_detection_errors_and_experts.py` 全通过。

### Task 2.2：实现 `ToolTimeoutMiddleware` 分级工具超时组件
**状态：** 已完成（done，`default_timeout_seconds=180.0`、慢工具 `300.0`）。
**完成标准：** 支持按工具名分级覆盖与 `RunBudget` 剩余寿命裁剪；`CancelledError` 穿透；`TimeoutError` 返回可控错误 `ToolMessage`。
**涉及位置：** `middlewares/tool_timeout.py`（新增）、`middlewares/__init__.py`、`services/{dearflow_agent,platform_assistant,eval_copilot,eval_diagnosis}/agent.py`、`tests/middlewares/test_tool_timeout.py`。
- [x] 实现 `ToolTimeoutMiddleware` 及分级超时解析逻辑（默认 `180s`，`execute`/`background_execute`/`parse_document`/`generate_image`/`edit_image`/`deploy_preview` `300s`，并受 `RunBudget` 剩余寿命裁剪）
- [x] 验证 `CancelledError` 不被吞噬、超时后模型能收到结构化错误并继续收尾
- [x] 在 `dearflow_agent`、`platform_assistant`、`eval_copilot`（位于 HITL 之后防止审批等待超时）、`eval_diagnosis` 挂载并跑通回归

**开发与验证进度：** 已完成实施并验证：`test_tool_timeout.py` 全部通过。

### Task 2.3：实现轻量 `ModelCircuitBreaker` 并嵌入 `ModelResilienceMiddleware`
**状态：** 已完成（done，纯进程内滑动窗口：`window=20`, `min_samples=5`, `rate>50%` 或连续 5 次瞬态失败跳闸 `30s~120s`）。
**完成标准：** 主模型 `OPEN` 期间新请求 0ms 直切兼容的 `fallback_model`；`HALF-OPEN` 并发探测仅放行 1 路；流式已输出防重入红线保持 100% 有效。
**涉及位置：** `middlewares/circuit_breaker.py`（新增）、`middlewares/model_resilience.py`、`middlewares/presets.py`、`middlewares/__init__.py`、`tests/middlewares/test_circuit_breaker.py`。
- [x] 实现线程/协程安全的进程内 `ModelCircuitBreaker` 三态机（由 `RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED` 控制，默认 `"1"`，由 `presets.py` 注入生产图，同时不污染隔离单测）
- [x] 集成进 `ModelResilienceMiddleware` 并加入 `RunBudget` 感知退避判断与状态日志（`model_circuit_bypassed_primary` / `model_circuit_open_no_fallback`）
- [x] 补齐三态切换、并发半开防惊群、取消探测释放占位、`OPEN` 直切备选与无备选快速失败单测

**开发与验证进度：** 已完成实施并验证：`test_circuit_breaker.py` 与 `test_model_resilience.py` 全部通过。

---

## 4. 阶段验证记录（Phase 2 Verification）

### 2026-12-18 · 专题 02 确定性护栏扩展、分级超时与熔断验证

- **范围**：`apps/runtime-service` 本地工作区（单元测试、组合根装配与回归验证；线上真实流量与生产 `AGENT_LOOP_DETECTION_ENABLED` 开启窗口归入专题 05 Final）。
- **已执行命令与真实结果**：
  1. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/middlewares/" "apps/runtime-service/tests/test_architecture_boundaries.py" "apps/runtime-service/tests/test_r0_baseline.py" "apps/runtime-service/tests/services/reference_agent/test_middleware_order.py" "apps/runtime-service/tests/services/test_execution_budget_composition.py" -k "not showcase" "apps/runtime-service/tests/services/eval_diagnosis/" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_platform_assistant.py" "apps/runtime-service/tests/services/dearflow_agent/test_agent.py" -q`
     - 结果：**487 passed, 2 deselected**（注：`test_execution_budget_composition.py` 中 `showcase` 用例因主干既有 `showcase_demo/agent.py:200` `LocalWorkspaceBackend.root` 缺失剥离，未动无关旧代码）。
  2. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/middlewares/test_loop_detection_errors_and_experts.py" -v -q`
     - 结果：**5 passed in 4.78s**（最终补加环境变量接线单测后独立复跑全部通过）。
