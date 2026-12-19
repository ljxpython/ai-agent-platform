# 专题 06：内核 StateGraph 静态化与 MCP 跨机握手优化（优化 A + B）

> **当前状态：** 已完成（done · 本地范围，6/6）
> **改动级别：** 单服务内部优化（聚焦 `apps/runtime-service` 内部 `enterprise_office` 与 `tools/mcp.py`；不改动 `platform-api` / `platform-web` 对外契约及数据库结构）
> **前置基线：** 专题 01–05 已合并基线 `8b1f814c`（含 L0 锚点进程缓存、真实 Trajectory 耗时埋点及非 `run-create` 跳过外部 I/O）

---

## 1. 优化动机与架构判断

### 1.1 为什么不采用“完全去掉 `get_agent` 的纯 LangGraph No rebuild”？

LangGraph 官方支持两种部署形式：
- **纯 No rebuild**：`langgraph.json` 直接指向模块顶层编译好的 `CompiledStateGraph` 单例，请求间不经工厂函数。
- **工厂模式（`get_agent(config)`）**：每次执行前由平台调用工厂做配置绑定并返回 `Pregel`。

在本平台中，**不能直接砍掉 `get_agent(config)`**，原因是平台存在三条前置硬约束：
1. **入口零信任鉴权**：进入任何图节点前，`get_agent(config)` 必须执行 `reject_untrusted_configurable`、`verified_delegation_from_user`、`context_hash` 验签、`startup.authorize` 及无 `langgraph_auth_user` 时的 `probe_only` 拒跑兜底（见 [agent.py](../../../apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py)）。
2. **动态追踪与预算守卫绑定**：`with_langfuse_tracing` 与 `with_runtime_usage` 需要按当次运行的 `tenant_id` / `project_id` / `thread_id` / `run_id` 动态挂接 `Langfuse` / `MLflow` / `OTelDiagnosticsCallback`、`RuntimeUsageCallback`、`_TokenBudgetDispatchGuard` 及 `GatewayBudgetDispatchGuard`（见 [langfuse.py](../../../apps/runtime-service/src/runtime_service/observability/langfuse.py) 与 [usage.py](../../../apps/runtime-service/src/runtime_service/observability/usage.py)）。
3. **租户级动态模型与访问策略**：`fetch_model_bundle`、可用模型白名单、`denied_tool_names` 与 `access_policy` 均按每次请求实时决议。

### 1.2 正确架构：薄壳工厂 `get_agent` + 内核静态单次编译 `STATIC_OFFICE_GRAPH`

在 [workflow.py](../../../apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py) 中，`enterprise_office_assistant` 的 **9 个节点与 11 条边（含 `probe_only` 分支）拓扑完全固定**，真正因请求而异的只是运行时依赖实例（`registry`、`semantic_router`、`flash_model`、`pro_model`、`synthesize_agent`、`cache_store`、`tool_context`、`access_policy`）。

因此采用“**拓扑单次静态编译 + 运行时轻量依赖注入 + 幂等键状态化**”：
1. **模块级单次编译**：仅在首次导入 `workflow.py` 时执行一次 `StateGraph(...).compile()` 得到 `STATIC_OFFICE_GRAPH`；`build_office_graph(...)` 不再重新构图，而是将当次依赖封装为 `OfficeRunDeps` 存入有界进程注册表 `_RUN_DEPS`（上限 `512` 项 FIFO 自动淘汰，避免长驻内存增长），并返回 `STATIC_OFFICE_GRAPH.copy(update={"config": {"configurable": {"_office_dep_key": dep_key}}})`。
2. **绝不将不可序列化对象写入 `RuntimeContext` 或直接暴露给 Checkpointer**：`_office_dep_key` 仅为短字符串 ID；`RuntimeContext` 继续保留纯配置并受 `context_hash` 保护；未绑定有效 `dep_key` 的探测请求在节点入口立即抛出 `RuntimeAuthError("runtime.graph.probe_only")`。
3. **修复 `executed_idempotency_keys` 闭包隐患**：将原本绑定在 `build_office_graph` 闭包内存中的 `executed_idempotency_keys` 移入 `EnterpriseOfficeState`（`schemas.py`）。`prepare` 在每轮新对话开头重置为 `{}`，而 `hitl_gate` 通过 Checkpointer 在同一轮中断/恢复之间持久保存已执行幂等结果，Worker 重启也不会丢失幂等记录。

---

## 2. MCP 跨机握手优化设计（优化 A + 优化 B）

现状问题拆解：
1. **冷启动全量拦路**：`get_agent()` 在进入 `l0_route` 前同步阻塞等待 `await load_mcp_tools(...)` 完成远端 `sshmy2:8001` 的 `tools/list`，导致连 L0 寒暄、查会议纪要、查邮件等**完全不需要知识库**的请求也要先白等 1~4 秒。
2. **双倍跨机握手**：`MultiServerMCPClient.get_tools()` 先建立 Session #1 执行 `tools/list` 后关闭；真正检索知识库时，`mcp_tool.ainvoke()` 再建立 Session #2 执行 `tools/call`。
3. **契约在 `enterprise_office` 已局部确定**：`domains/knowledge.py` 已定义强类型输入契约 `QueryProjectKnowledgeInput` 与 `QueryKnowledgeGraphInput`，且 L0/L1/L2 路由并不依赖远端动态 Schema。

### 2.1 优化 A：`enterprise_office` 知识域按需懒加载（Lazy MCP Resolution）

- **改动位置**：`services/enterprise_office/agent.py`、`services/enterprise_office/domains/knowledge.py`、`services/enterprise_office/domains/__init__.py`、`services/enterprise_office/dag_executor.py`。
- **执行机制**：
  - `get_agent(config)` 启动阶段**不再调用** `await load_mcp_tools(...)`，只计算静态允许名单 `requested_mcp`，构造一个异步懒加载回调 `mcp_loader`（内部带 `asyncio.Lock` 确保同轮单次触发，避免并发 Wave 重复拉取）传给 `build_office_domain_registry(mcp_loader=..., ...)`。
  - `registry.has_tool("knowledge", KNOWLEDGE_TOOL)` 与能力声明在启动期立即就绪（0 次网络请求）。
  - 仅当 `ExecutionPlan` 真正规划并执行 `knowledge` 域工具时，`domains/knowledge.py` 的处理器在执行前首次 `await mcp_loader()` 装配 `mcp_tools`；若同时存在同波次只读任务（如 `search_meetings`），`asyncio.gather` 会将其并发隐藏在第一波延迟中。
  - 非知识库请求与 L0 直答请求的 MCP 握手耗时**彻底降为 0ms**。

### 2.2 优化 B：公共 `tools/mcp.py` 作用域短 TTL 元数据缓存 + 自愈驱逐

与 2026-10-10 否决的 [F15 全局连接池/Reset API](../../projects/20260913-dearflow-agent/17-mcp-cache-reset-assessment.md) 明确区分：**本方案不建立常驻连接池、不缓存 `auth_token` 鉴权结果、不增加人工 Reset 接口**。

- **改动位置**：[tools/mcp.py](../../../apps/runtime-service/src/runtime_service/tools/mcp.py)、[agent.py](../../../apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py)。
- **安全与缓存规则**：
  1. **每次调用仍必须实时执行全量权限校验**：`resolve_resource_binding(config, principal, "mcp")`、`scope`（`tenant_id` / `project_id`）匹配、`allowed_tools` 交集、`target_servers` 过滤与当次 `binding.auth_token` 注入**永不跳过、永不缓存**。
  2. **可控启用与默认安全**：`load_mcp_tools(..., metadata_cache_ttl: float | None = None)` 当未显式传入 `metadata_cache_ttl` 时读取环境变量 `RUNTIME_MCP_METADATA_CACHE_TTL_SECONDS`（默认 `"0"`），确保现有 `dearflow_agent` 与既有离线故障恢复单测（`test_mcp_tools.py`）保持零缓存行为不变；`enterprise_office` 的懒加载器显式传入默认 `120.0` 秒（若部署设置 `RUNTIME_MCP_METADATA_CACHE_TTL_SECONDS` 则优先尊重环境变量）。
  3. **严格隔离的 Cache Key**：
     `(server_key, endpoint_or_command, binding.tenant_id, binding.project_id, tuple(sorted(names)), knowledge_sources_version(), knowledge_upload_enabled())`
     不包含、也不复用任何 `auth_token` 或 `headers`。
  4. **原生适配器重建 + 新鲜令牌注入**：命中缓存时，使用官方 `convert_mcp_tool_to_langchain_tool(None, cached_mcp_tool, connection=connection, server_name=server_key, tool_interceptors=...)` 基于缓存的纯 Schema 快照立即重建 `StructuredTool`，同时绑定**本次请求的最新 `connection`（含本次签发 JWT）**与完整拦截器链（`_read_only_transport`、`knowledge_result_interceptor`、`knowledge_upload_interceptor`），并再次执行只读 `readOnlyHint` 与 `_knowledge_schema()` 校验。
  5. **自愈驱逐（免 Reset API）**：为缓存生成的工具挂载自愈拦截器；一旦工具调用过程中触发传输异常或协议错误（如远端网关重启导致 Schema/工具列表变更），立即驱逐对应 `cache_key`，保证下一次请求自动回源 `tools/list` 刷新契约。

---

## 3. 任务清单

- [x] **T6.1 方案与边界文档落盘**：完成专题 06 与 `apps/runtime-service/docs/changes/20261219-mcp-metadata-cache-and-static-office-graph.md`，更新项目总览导航。
- [x] **T6.2 内核 `StateGraph` 静态单次编译**：改造 `schemas.py`、`workflow.py`（`STATIC_OFFICE_GRAPH` + `_RUN_DEPS` + `executed_idempotency_keys` 进 State），保证现有 E2E/HITL/Wiring 单测全部兼容。
- [x] **T6.3 优化 A（`enterprise_office` 按需懒加载 MCP）**：`agent.py` 取消启动期同步 `load_mcp_tools`，`domains/knowledge.py` 按需触发带锁懒加载。
- [x] **T6.4 优化 B（`tools/mcp.py` 作用域短 TTL 契约缓存）**：实现带隔离 Key、原生重建与失败自愈驱逐的元数据缓存，并在 `enterprise_office` 默认启用 `120s` TTL。
- [x] **T6.5 验证与服务重启**：补齐静态编译复用、非知识库 0 MCP 握手、知识库懒加载与 `tools/mcp.py` 缓存命中/自愈驱逐单测；跑通全量相关单测 + `scripts/check_docs.py` + 重启 `runtime-api`/`runtime-worker`。

---

## 4. 验证记录

- **单元测试（覆盖 `enterprise_office`、知识 MCP 工具治理、`dearflow_agent` MCP、架构边界与基线）：**
  - `pytest -q apps/runtime-service/tests/services/enterprise_office apps/runtime-service/tests/tools/test_knowledge_result.py apps/runtime-service/tests/tools/test_knowledge_upload.py apps/runtime-service/tests/tools/test_knowledge_upload_http.py apps/runtime-service/tests/services/dearflow_agent/test_mcp_tools.py apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py` -> **`151 passed, 6 warnings in 18.91s`**
  - `pytest -q apps/runtime-service/tests/runtime/test_tool_governance.py -k "not test_deployed_registry_matches_display_declarations"` -> **`12 passed, 1 deselected, 5 warnings in 5.67s`**（注：排除的 `test_deployed_registry_matches_display_declarations` 为主分支既有 `eval_copilot`/`eval_diagnosis` 展示目录缺失导致，与本次改造无关）
- **关键实测信号：**
  - `test_authorized_wiring_mounts_knowledge_mcp_and_read_only_cache`：`get_agent` 阶段 `client.get_tools.await_count == 0`，`runtime.startup.completed` 耗时 **`22.7ms`**；`compiled.builder is STATIC_OFFICE_GRAPH.builder` 且 `compiled.nodes["prepare"] is STATIC_OFFICE_GRAPH.nodes["prepare"]`；知识域工具首次执行时懒加载仅触发 `1` 次 `get_tools()`；
  - `test_mcp_metadata_cache_isolates_scope_uses_fresh_jwt_and_self_evicts`：同租户同项目换发新 JWT 命中缓存（`discovery_calls == 1`）并注入最新 `Bearer` token，跨项目隔离（`discovery_calls == 2`），报错自愈驱逐缓存；
  - `test_real_mcp_binding_permissions_disconnect_and_close`：保持 `dearflow_agent` 零缓存默认行为，服务端离线时依然 fail-closed 返回 `[]`。
- **真机全栈耗时补充排查与追加优化（`runtime-worker` 日志实证）：**
  - 优化前提问 `"你好"` 出现 `startup=4,003.58ms` + `graph=3,771.12ms`（触发 L0 42 条锚点批计算 3s 超时退回 TF-IDF，且首次导入 `mlflow` 并同步执行 `set_experiment`）；
  - 追加 L0 `direct_reply` 精确匹配 0ms 短路 + 默认临时目录磁盘缓存（避免重启 Worker 后冷加载重算）+ 批量锚点放宽超时 + `MLflowFailSoftCallback` 进程级 `set_experiment` 实验缓存后，观测相关测试 `102 passed, 7 warnings in 24.18s`；
  - 真实会话日志对比：Worker 进程第 1 次执行触发 `mlflow` 模块冷导入时 `runtime.startup.completed = 3,418.8ms`（但 L0 图执行已压至 **`674.11ms`**）；同 Worker 第 2 轮起 `runtime.startup.completed` 稳定降至 **`65.4ms ~ 107.7ms`**。
  - **已修复与待定项：** (1) 已在 [workflow.py](../../../apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py) 修复 `L1_direct` 硬写死 `_DIRECT_REPLY_TEXT` 的问题，`L1_direct` 现改由上下文直答分支携带历史消息生成真实回复（新增 `test_l1_direct_uses_conversation_context_instead_of_static_greeting` 等回归 **`54 passed, 6 warnings in 12.21s`**）；(2) `graphharbor worker` 不运行 `webapp.py` lifespan，因此进程首轮仍会按需导入 `mlflow`；若生产确认关闭 Langfuse 仅开 `TRACING_PROVIDER=mlflow` 并在 graph 入口做进程暖加载，可进一步消除首轮 3.4s。
