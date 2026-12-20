# `enterprise_workflow_hybrid` — Stage 3 混合编排 + 只读 Sub-Agent 生产样板

本服务是 `enterprise_office`（Stage 2 纯静态 DAG）在面对**强动态条件分支**与**长上下文中间噪声**场景时的生产级 Stage 3 演进样板。

## 核心架构与文件职责

- **`agent.py`**：零信任组合根（Delegation JWT、Context Hash、模型包解析、`flash_caller` + `pro_caller`、按需懒加载 LightRAG MCP、`StaticRunDepsStore` 绑定）；无 `langgraph_auth_user` 时返回零副作用静态 `probe` 图。
- **`workflow.py`**：模块导入期单次编译 9 节点 `STATIC_HYBRID_GRAPH`。
- **`nodes.py`**：原子化图节点函数（每个节点严格 `<= 40` 行：`prepare` / `l0_route` / `l1_classify` / `l2_plan` / `dag_execute` / `critic_audit` / `clarify` / `hitl_gate` / `synthesize`）。
- **`schemas.py`**：图状态（含 `PrivateStateAttr` 工作记忆与滚动摘要）、`ExecutionPlan`、`SubAgentResult`、`SubAgentFact`、`ProposedWriteAction`、`PendingWriteAction`。
- **`router.py` / `planner.py` / `critic.py`**：L0 精确词表与 Bigram TF-IDF（带指代消解屏蔽）、L1 Flash 分类、L2 Kahn 无环 DAG 规划、外层 Critic（KB 四态阻断 + 跨直连/Sub-Agent 事实冲突检测 + 统一澄清汇聚）。
- **`subagent_runner.py` / `dag_executor.py`**：Wave 并发执行引擎；在波次内拉起有界只读 `create_agent`，透传脱敏 `RunnableConfig`（保证计费与 Langfuse/MLflow 子 Span 连续），共享 `ModelCircuitBreaker`、`RunBudget`、`InMemoryToolCacheStore`、`PiiRedactionConfig`、`LoopDetectionMiddleware`、`ExecutionBudgetMiddleware`、`SoftToolCallBudgetMiddleware`、`ToolOutputPruningMiddleware`、`ToolTimeoutMiddleware`、`StructuredOutputGuardMiddleware`，并对写提案执行白名单与可信上下文校验。
- **`hitl_parser.py` / `evidence.py` / `working_memory.py`**：单次批量 HITL 解析与 `edit` 二次 Pydantic Schema / 利益回避锁、`<untrusted_external_content>` 防注入隔离、`<= 16KB` 渐进 `ToolMessage` 投影与实体工作记忆锚点。
- **`backends/` & `mock_store/` & `domains/`**：`DomainBackend` Protocol 仓储抽象、线程隔离 WAL SQLite 默认实现及 5 直连域（`hr_admin`/`meeting`/`email`/`data`/`knowledge` MCP）+ 2 高复杂度只读 Sub-Agent 域（`compliance_approval` 9 只读探测 / `contract_audit` 7 只读核验）。

## 本地验证命令

```bash
cd apps/runtime-service
uv run --frozen pytest -q \
  tests/services/enterprise_workflow_hybrid \
  tests/runtime/test_tool_governance.py \
  tests/test_r0_baseline.py \
  tests/test_architecture_boundaries.py \
  tests/services/test_schema_introspection.py
```

## 与 Stage 2 的关键区别与边界

1. 简单直连域保持零额外 Sub-Agent LLM 损耗；仅复杂动态分支或万字合同噪声域使用只读 Sub-Agent；
2. Sub-Agent 绝不直接写库或调用内部 `interrupt()`，全部写提案统一收口至外层单次批量 HITL 按确定性 `idempotency_key` 幂等落库；
3. 本服务不跨包导入 `enterprise_office`，测试与模拟夹具完全自包含；正式业务接入时只需替换 `backends/protocol.py:DomainBackend` 实现。
