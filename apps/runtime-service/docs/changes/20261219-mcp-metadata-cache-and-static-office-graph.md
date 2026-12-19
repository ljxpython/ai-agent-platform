# Runtime Service 内部变更：MCP 作用域契约元数据缓存与办公助手静态图编译

## 背景

在 `enterprise_office_assistant` 基线交付后，排查发现启动期存在两处主要耗时：
1. 每次请求都会重新执行 `StateGraph(...).compile()` 构图，并将仅在单次构图闭包内存活的 `executed_idempotency_keys` 与模型/工具绑定在闭包内；
2. 每次请求进入 `l0_route` 前都要同步阻塞等待 `load_mcp_tools()` 向远端 `LightRAG` 网关握手并执行 `tools/list`，导致不需要检索知识库的请求也白白等待 1~4 秒，而需要检索知识库时又会在 `tools/list` 与 `tools/call` 间经历两次独立握手。

## 改动内容

1. **`enterprise_office` 内核静态单次编译**：
   - 将 `StateGraph` 拓扑提取为模块级单例 `STATIC_OFFICE_GRAPH`（仅编译一次），运行时依赖通过短 ID `_office_dep_key` 从有界进程表 `_RUN_DEPS` 获取；
   - 将 `executed_idempotency_keys` 从闭包移入 `EnterpriseOfficeState`，由 LangGraph Checkpointer 在单轮中断/恢复期间持久化并在 `prepare` 阶段按轮次重置。
2. **`enterprise_office` MCP 懒加载（优化 A）**：
   - `get_agent(config)` 启动期不再阻塞调用 `load_mcp_tools()`，仅注入按需带锁加载器至 `knowledge` 域处理器；
   - L0 直答及非知识库垂直域请求全程 0 次远端 MCP 握手。
3. **公共 `tools/mcp.py` 作用域短 TTL 契约元数据缓存（优化 B）**：
   - 在 `load_mcp_tools(..., metadata_cache_ttl=None)` 中支持按 `(server_key, endpoint_or_command, tenant_id, project_id, tool_names, sources_version, upload_enabled)` 短 TTL 缓存纯工具 Schema/annotations 快照，并附带错误自愈驱逐；
   - 明确边界：与 2026-10-10 F15 决策保持一致，**不引入全局常驻 MCP Client 连接池、不缓存 `auth_token` 或租户权限判断、不新增人工 Reset API**；每次调用仍实时校验资源绑定与当次签发 JWT；未显式配置或 `RUNTIME_MCP_METADATA_CACHE_TTL_SECONDS=0` 时保持零缓存默认行为，`enterprise_office` 懒加载默认启用 120 秒 TTL。

## 涉及文件

- `apps/runtime-service/src/runtime_service/tools/mcp.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/schemas.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domains/__init__.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domains/knowledge.py`
- `apps/runtime-service/tests/services/enterprise_office/test_agent_wiring.py`
- `apps/runtime-service/tests/services/enterprise_office/test_routing_and_planner.py`
- `apps/runtime-service/tests/tools/test_knowledge_result.py`
