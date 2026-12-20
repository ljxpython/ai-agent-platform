# 专题 02：`enterprise_workflow_hybrid` 混合编排内核与 Sub-Agent 契约

> **当前状态：** 已完成（4/4）。
> **所属阶段：** Phase 1（Stage 3 混合编排内核、模块瘦身拆分与统一 HITL 门禁）。
> **验收归属：** 本专题可在 `runtime-service` 内通过确定性假模型与模拟域句柄独立验证：L0/L1/L2 级联路由、直连工具 + 只读 Sub-Agent 同波次并发、`SubAgentResult` 结构化合流、主控 Critic 冲突/缺证校验、单次 `interrupt()` HITL 三态与幂等恢复、以及 `schema-only` 探测隔离。

---

## 1. 架构目标与关键改进

在复刻并演进 Stage 2 编排思想时，明确遵守以下三项工程改进，**绝不直接照抄 `enterprise_office` 的 1126 行 `workflow.py` 巨石与跨服务导入**：

1. **严格自包含**：`services/enterprise_workflow_hybrid/` 独立实现自身的调度与域模块，绝不 `import runtime_service.services.enterprise_office.*`；公共能力仅复用 `runtime/`（`StaticRunDepsStore`、`ResilientModelCaller`、`modes`、`http_pool`、`run_budget`、`pii`）和 `middlewares/`（`SchemaAdapter`、`StructuredOutputGuardMiddleware`、`InMemoryToolCacheStore`、`extract_working_memory`、`inject_turn_context`、`measure_state_bytes`、`build_model_resilience_middlewares`、`ExecutionBudgetMiddleware`、`SoftToolCallBudgetMiddleware`）。
2. **文件与节点原子化（落实代码粒度规范）**：
   - 将原巨石文件按单一职责拆为：`schemas.py`（契约与 State）、`working_memory.py`（实体锚点与滚动摘要）、`router.py`（L0/L1）、`planner.py`（L2 DAG 规划与静态校验）、`subagent_runner.py`（只读有界 Sub-Agent 适配器）、`dag_executor.py`（混合拓扑波次并发）、`critic.py`（交叉冲突与接地守卫）、`hitl_parser.py`（澄清与审批输入解析）、`evidence.py`（UI `ToolMessage` 投影与有界证据序列化）、`nodes.py`（每个 LangGraph 节点函数严格控制在 `<= 40` 行）、`workflow.py`（仅保留 `STATIC_HYBRID_GRAPH` 模块级单次编译与 `HybridRunDeps` 绑定）。
3. **Stage 3 混合架构两条硬边界**：
   - **只读不写、无内部弹窗**：`execution_mode == "subagent"` 的复杂域在隔离上下文中跑多步只读探测，只能通过 `SubAgentResult.pending_writes` 提交写操作建议，绝不直接改库，绝不在 Sub-Agent 内调 `interrupt()`；
   - **结构化事实保真**：`SubAgentResult` 强制携带 `facts: list[SubAgentFact]`（精确 `entity_id`、`field`、`value`、`source_ref`），保证外层 Critic 能够跨直连域与 Sub-Agent 域进行确定性对比与冲突标红，不被模糊自然语言摘要掩盖。

---

## 2. 核心契约与模块详细设计

### 2.1 数据契约与图状态（`schemas.py`）

```python
HybridDomain = Literal[
    "hr_admin",
    "knowledge",
    "meeting",
    "email",
    "data",
    "compliance_approval",  # Stage 3 复杂域 A：动态分支穿透 Sub-Agent
    "contract_audit",       # Stage 3 复杂域 B：长文噪声消化 Sub-Agent
]

class SubAgentFact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str = Field(min_length=1, max_length=120)
    field: str = Field(min_length=1, max_length=80)
    value: Any
    source_ref: str = Field(min_length=1, max_length=200)

class ProposedWriteAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: HybridDomain
    tool_name: str = Field(min_length=1, max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(default="", max_length=400)

class SubAgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "no_hit", "needs_clarification", "error"]
    summary: str = Field(max_length=800)
    facts: list[SubAgentFact] = Field(default_factory=list, max_length=32)
    sources: list[dict[str, Any]] = Field(default_factory=list, max_length=16)
    pending_writes: list[ProposedWriteAction] = Field(default_factory=list, max_length=8)
    clarification_prompt: str | None = Field(default=None, max_length=500)
    clarification_options: list[str] = Field(default_factory=list, max_length=10)
    error_detail: str | None = Field(default=None, max_length=300)
```

**`DomainRegistry` 混合扩展（`domain_registry.py`）**：
- `DomainSpec` 新增 `execution_mode: Literal["direct", "subagent"] = "direct"` 与可选 `subagent_entry_tool: str | None = None`（例如 `compliance_approval` 暴露给顶层 Planner 的唯一高阶只读入口工具名 `run_compliance_approval_audit`，`contract_audit` 暴露 `run_contract_audit`）；
- `DomainSpec` 同时维护 `write_tools: tuple[DomainToolSpec, ...]`（顶层直连写工具 + 由 Sub-Agent 提出、由 `hitl_gate` 真正执行的写工具，必须注册在主控 `registry` 中供 `hitl_gate` 校验和幂等落库，但 Sub-Agent 内部不可见这些写工具）。
- **给顶层 L2 Planner 看的目录优化**：对于 `execution_mode == "subagent"` 的域，`registry.describe_catalog()` **不再把这 9+7=16 个底层原子只读工具平铺进 L2 Planner Prompt**，而是只向顶层暴露 1 个域级 Sub-Agent 只读入口（如 `run_compliance_approval_audit` / `run_contract_audit`）+ 域边界说明，从而把顶层 Planner 的工具列表压到 10 个以内，根本性降低选错工具和填错参数概率。

### 2.2 混合执行器与 Sub-Agent 适配器（`dag_executor.py` + `subagent_runner.py`）

1. **`subagent_runner.py`（在 `StateGraph` 波次内安全拉起有界 `create_agent`）**：
   - 输入：`subagent_spec`（角色名、系统提示词、域内只读 `StructuredTool` 列表、可选写工具白名单描述、最大模型步数/工具步数）、任务目标 `goal`（来自 `TaskNode.args` + `semantic_query` + `keywords`）、运行期透传上下文 `SubAgentRuntimeDeps` 与**父图 `RunnableConfig`**；
   - **可观测与计费账本透传（生产生死线）**：
     - 构造 `child_config`：复制父图 `RunnableConfig` 中的 **`callbacks`**（含 `RuntimeUsageCallback`、Langfuse/MLflow/OTel Callback）、`metadata` 与 `tags`，同时**剥离 `_hybrid_dep_key` 与 `RUN_BUDGET_KEY`**，并附加 `run_name=f"subagent:{domain}"` 与 `tags=[*parent_tags, "subagent", f"domain:{domain}"]`；
     - 调用 `await sub_agent.ainvoke(sub_input, config=child_config)`，保证 Sub-Agent 内部每一次模型与工具调用都被 `RuntimeUsageCallback` 计入 Token/USD 网关账本，并在 Langfuse/MLflow 中以正常子 Span 挂在主 Run 下，**绝不产生“黑洞消耗”**；
   - **共享底座能力接法（严格对齐双形态标准）**：
     - 模型：使用 `flash_base_model`（原始 `BaseChatModel`，控制面关闭思考）+ 挂载 `build_model_resilience_middlewares(..., scope="subagent", policy=bundle.policy, fallback_model=flash_fallback_base)`（自动复用同一全局 `default_model_circuit_breaker()`！）；
     - 死循环与预算防御：挂载 `build_loop_detection_middlewares(..., scope="subagent", graph_key="enterprise_workflow_hybrid")` + `ExecutionBudgetMiddleware(run_limit=8, warning_calls=2, exit_behavior="end", scope="subagent", graph_key="enterprise_workflow_hybrid")` + `SoftToolCallBudgetMiddleware(run_limit=7, warning_calls=2, scope="subagent", graph_key="enterprise_workflow_hybrid")`；
     - 上下文防爆防御：挂载 `ToolOutputPruningMiddleware`（或 `build_in_memory_context_tail_middlewares` + 单工具返回字符硬上限裁剪），防止 `contract_audit` 拉取多版万字合同后内部撑爆模型输入窗口；
     - 缓存与受控超时：`ReadOnlyToolCacheMiddleware(store=deps.cache_store, cacheable_tools=subagent_read_tool_names)`（**主图与子图共享同一个 `InMemoryToolCacheStore`**）+ `ToolTimeoutMiddleware()`；外层使用 `subagent_timeout = min(45.0, max(2.0, remaining_run_budget - 5.0))`（为外层 Critic 与 Synthesize 保留至少 5s 收尾窗口），通过 `async with asyncio.timeout(subagent_timeout):` 包裹；
     - 隐私与输出守卫：`PiiRedactionMiddleware(pii_config)`（启用时）+ `StructuredOutputGuardMiddleware(SubAgentResult, max_repairs=2, fallback_factory=...)`；
   - **异常与控制流传播铁律**：
     - `(asyncio.CancelledError, GraphBubbleUp, TokenBudgetExceededError, TokenBudgetUnverifiableError)` **必须无条件向上重抛**，绝不吞掉用户取消或网关/Token 预算熔断；
     - 仅单次 Sub-Agent 超时或模型调用耗尽异常降级为 `SubAgentResult(status="error", error_detail=...)`，**不炸毁同波次并发的兄弟域结果**；
   - **写提案合法性二次校验**：收到 `SubAgentResult` 后，代码层强校验 `pending_writes` 中的每条 `tool_name` 是否确实属于该域注册的合法写工具，过滤未知/越权工具，并绑定服务端可信 `tenant_id` / `project_id` / `applicant_emp_id`（拒绝模型伪造跨租户/跨项目参数），按确定性哈希 `compute_idempotency_key(thread_id, plan, f"{task_id}:{idx}:{pw.tool_name}")` 转换为主控 `PendingWriteAction`。
   - **轨迹透明化**：从 Sub-Agent 最终返回的内部 `messages` 中提取精简 `subagent_steps`（工具名、参数摘要、耗时、状态），写入 `dag_results[task_id]["subagent_steps"]`，由 `evidence.py` 投影为标准前端工具卡摘要，用户无需翻后台日志即可在 UI 看清 Sub-Agent 执行路径。

2. **`dag_executor.py` 波次并发调度**：
   - `TaskNode` 执行时，若工具属于 `direct` 域且 `action_kind == "read"`：直接并发执行，写缓存；
   - 若工具属于 `subagent` 入口（本质也是 `action_kind == "read"` 的异步任务）：与同一波次的其他只读任务通过 `asyncio.gather` + `asyncio.Semaphore(4)` 并发跑；
   - 执行完成后，把 `SubAgentResult` 写入 `dag_results[task_id]`（保留 `status`、`summary`、`facts`、`sources`、`subagent_trace`），并把合法化后的 `pending_writes` 追加到本轮 `DagExecutionOutput.pending_writes`；
   - 若 `SubAgentResult.status == "needs_clarification"`，将其转化为 `clarification` 信号交由外层 `critic_audit` 统一触发一次 `interrupt()`，不在 Sub-Agent 内中断；
   - **重要保护**：若 `SubAgentResult.status == "error"`，严禁伪装成 `no_hit`，如实保留 `status="error"` 与 `error_detail` 供 Critic 与最终汇报披露。

### 2.3 主控 `critic.py`、`hitl_gate` 与 `STATIC_HYBRID_GRAPH`

1. **`critic.py` 跨直连域与 Sub-Agent 域联合核验**：
   - **KB 接地硬拦截**：沿用四态语义（`ok` / `no_hit` / `unbound` / `error`），`require_kb_grounding=True` 且无有效证据时置 `status="kb_blocked"`；
   - **统一澄清门禁**：同时扫描直连域返回中的 `ambiguous` 信号、Sub-Agent 返回的 `status == "needs_clarification"` 以及所有待审批 `pending_writes` 的 `required_args` 缺失或未解析占位符；
   - **1 轮有界补查（`needs_replan`）**：仅在 `tier == "L2"` 且 `replan_count < 1` 时允许追加只读补查任务（直连或 Sub-Agent）；
   - **基于结构化 `facts` 的冲突检测**：把直连域输出与所有 `SubAgentResult.facts` 合并送入轻量化冲突核验（先跑确定性规则如日程冲突/会议口头完成 vs 台账阻塞/Sub-Agent 提取金额或风险等级 vs 其它域事实不一致，再按需跑 `SchemaAdapter(ConflictCheckResult)`）。

2. **`workflow.py`（`STATIC_HYBRID_GRAPH` + `StaticRunDepsStore`）与生产控制流细节**：
   - 模块导入时单次编译 9 节点图（`prepare` → `l0_route` → `l1_classify` → `l2_plan` → `dag_execute` → `critic_audit` → `clarify` / `hitl_gate` → `synthesize`）；
   - 组合根 `agent.py` 在 `facts.scope.operation == "run-create"` 外（即探测与 `threads.read`）不做任何远程 MCP 或 Embedding 请求；
   - `HybridRunDeps` 同时保存用于主图节点的 `flash_caller`/`pro_caller`（`ResilientModelCaller`）、用于 Sub-Agent `create_agent` 的原始 `flash_base_model`/`flash_fallback_base`/`bundle_policy`/`pii_config`/`run_budget`/`cache_store`，以及注入进工具的 `backend: DomainBackend`；
   - **L0 指代消解与队列续接保护（`router.py`）**：L0 精确词表与语义匹配必须拦截含指代/追问词（如 `刚才`、`上面`、`这个`、`那个`、`继续`、`重新`、`为什么`）及长度 `> 25` 的问句，强制透传 L1/L2 结合 `working_memory` 多轮续接；
   - **控制面与交付面思考流隔离**：所有控制节点（L1/L2/Critic）与内部 Sub-Agent 强制绑定 `flash`（关闭慢思考）；仅最终面向用户的 `_synthesize` 节点尊重请求 `execution_mode`（`pro`/`ultra` 时在根图 `namespace=[]` 流式吐出思考过程供前端 `ReasoningCollapse` 展示）；
   - **HITL `edit` 二次 Schema 与权限强校验（`hitl_gate`）**：用户编辑待审批写参数后，绝不直接透传落库，必须先经对应写工具 Pydantic `input_model` 校验字段完整与类型合法，并强制锁死不可篡改的 `tenant_id` / `project_id` 与利益回避规则（`applicant != approver`）；校验失败则拒绝落库并在 `hitl_outcomes` 如实标出 `validation_error`；
   - **`State` 体积防爆与幂等恢复**：`prepare` 在每轮新提问开头清理上一轮临时 `execution_plan` / `dag_results` / `pending_writes` / `critic_report` / `executed_idempotency_keys`；`_synthesize` 入口调用 `measure_state_bytes(state)` 对比阈值告警（fail-soft 仅记日志）；`executed_idempotency_keys` 随 Checkpointer 持久化，确保中断恢复绝不重复写库。

---

## 3. 任务清单

### Task 2.1：建立混合契约 `schemas.py`、`domain_registry.py` 与工作记忆适配器

定义 `HybridDomain`、`SubAgentFact`、`ProposedWriteAction`、`SubAgentResult`、`EnterpriseHybridState` 及支持 `direct`/`subagent` 双模式的 `DomainRegistry`。

**状态：** 已完成（done）。
**完成标准：** 所有 Pydantic Schema 可严格序列化进 LangGraph Checkpointer；`DomainRegistry.describe_catalog()` 对 `subagent` 域仅暴露高阶入口不铺开底层只读工具；状态工作记忆正则锚点与无磁盘滚动摘要单测通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/schemas.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/domain_registry.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/working_memory.py`

- [x] 编写 `schemas.py` 与 `SubAgentResult`（`extra="forbid"`，严格约束长度与字段）
- [x] 编写 `domain_registry.py` 区分 `execution_mode="direct" | "subagent"` 与独立注册 `write_tools`
- [x] 编写 `working_memory.py`（复用 `extract_working_memory`、`inject_turn_context`、`maybe_roll_summary` 与指代词保护）及配套单测

**开发与验证进度：** 已完成实施并通过 `test_hybrid_orchestration.py`（工作记忆正则提取、L0 指代词拦截、目录隐藏子代理只读工具）。
**下一步：** 已并入 Phase 1 整体验证通过，进入专题 03。

---

### Task 2.2：实现拆分式节点与辅助模块（杜绝千行巨石 `workflow.py`）

按职责拆分路由、规划、证据投影、HITL 解析、节点函数与静态单次编译装配。

**状态：** 已完成（done）。
**完成标准：** `nodes.py` 中每个节点函数不超过 ~40 行；`workflow.py` 仅负责图编译与 `StaticRunDepsStore` 绑定；无 `langgraph_auth_user` 探测必抛 `RuntimeAuthError("runtime.graph.probe_only")`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/{router.py,planner.py,hitl_parser.py,evidence.py,nodes.py,workflow.py,agent.py}`

- [x] 实现 `router.py`（L0 `0ms` 精确词表短路 + Bigram TF-IDF + 指代屏蔽 + L1 Flash 分类）与 `planner.py`（L2 DAG + Kahn 环路校验）
- [x] 实现 `hitl_parser.py`、`evidence.py`（`ToolMessage` 投影与 `16KB` 渐进压缩）和原子化 `nodes.py`（每个节点均 `<= 40` 行）
- [x] 实现 `workflow.py`（`STATIC_HYBRID_GRAPH` 单次编译 + `StaticRunDepsStore`）与 `agent.py`（双模型与 `HybridRunDeps` 装配）

**开发与验证进度：** 已完成实施并验证通过（`test_architecture_boundaries.py` 零跨服务导入违规、`test_probe_only_fails_closed` 通过）。
**下一步：** 已并入 Phase 1 验证通过，进入专题 03。

---

### Task 2.3：实现 `subagent_runner.py` 与混合并发 `dag_executor.py`

实现 `StateGraph` 波次内并发拉起有界只读 Sub-Agent 的标准适配器，将 `SubAgentResult` 与 `pending_writes` 无缝接入主控流。

**状态：** 已完成（done）。
**完成标准：** 直连任务与 Sub-Agent 任务可在同一 Wave 并发执行；Sub-Agent 共享 `cache_store`、`RunBudget`、`ModelCircuitBreaker`、`PII` 脱敏，具备步数与工具熔断，且越权写提案被拦截；`error` 不被静默吞成 `no_hit`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/subagent_runner.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/dag_executor.py`

- [x] 实现 `subagent_runner.py`：组装 `create_agent` + 计费/链路子 Span `RunnableConfig` 透传 + `build_model_resilience_middlewares` + `ExecutionBudgetMiddleware` + `SoftToolCallBudgetMiddleware` + `ToolOutputPruningMiddleware` + `ReadOnlyToolCacheMiddleware` + `ToolTimeoutMiddleware` + `PiiRedactionMiddleware` + `StructuredOutputGuardMiddleware(SubAgentResult)`
- [x] 实现 `dag_executor.py`：支持 `direct` 与 `subagent` 混合波次执行、占位符解析、写提案校验与确定性幂等键计算
- [x] 编写并跑通 Sub-Agent 越权写提案拦截、`TokenBudgetExceededError` 向上透传、运行异常保留 `status="error"` 与共享缓存命中测试

**开发与验证进度：** 已完成实施并验证通过，`tests/services/enterprise_workflow_hybrid` 与 `tests/test_architecture_boundaries.py` 合计 `13 passed, 6 warnings in 6.55s`。
**下一步：** 进入专题 03 建设 7 个垂直域与自包含后端夹具。

---

### Task 2.4：实现主控 `critic.py` 与单次批量 `hitl_gate`

完成跨直连域与 Sub-Agent 结构化 `facts` 的冲突检查、KB 四态硬拦截、统一澄清、单次 HITL 批审与幂等执行验证。

**状态：** 已完成（done）。
**完成标准：** 直连写动作与 Sub-Agent 提出的 `pending_writes` 汇总进同一次 `interrupt()`；覆盖 `approve`、`edit`、`reject` 三态及中断重放幂等不重复落库；`SubAgentResult.status == "needs_clarification"` 能触发统一澄清中断并回到 L2。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/critic.py`
- `apps/runtime-service/tests/services/enterprise_workflow_hybrid/test_hybrid_orchestration.py`
- `apps/runtime-service/tests/services/enterprise_workflow_hybrid/test_hitl_and_idempotency.py`

- [x] 实现 `critic.py`：合并直连域输出与 `SubAgentResult.facts` 做冲突检验、KB 接地拦截、`needs_clarification` 汇聚
- [x] 编写完整组合测试：直连+Sub-Agent 混合并发、跨系统冲突标红、Sub-Agent 提澄清、HITL 多 write 动作混合批准/拒绝/编辑（含利益回避 `validation_error` 拦截）与重启幂等恢复

**开发与验证进度：** 已完成实施并验证通过，`tests/services/enterprise_workflow_hybrid` 与 `tests/test_architecture_boundaries.py` 合计 `13 passed, 6 warnings in 6.55s`。
**下一步：** 进入专题 03 建设高复杂业务域与夹具。
