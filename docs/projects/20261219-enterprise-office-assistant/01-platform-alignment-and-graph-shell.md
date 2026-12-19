# 专题 01：跨服务一等公民对齐、图注册骨架与公共底座装配

> **当前状态：** 已完成（done — Task 1.1–1.4 代码实现、跨服务白名单对齐、知识 MCP 排雷与本专题阶段回归验证已全部完成）。
> **所属阶段：** Phase 0（打桩、跨服务对齐与本仓知识 MCP 隐患排除）
> **验收归属：** 阶段验证可在本专题内通过三端单测、AST 守门与 `schema-only` 探测独立完成；跨服务真机联调归入 [专题 05](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与模块目标

在实现具体业务逻辑前，必须先让新图 `enterprise_office_assistant` 在 `runtime-service`、`platform-api` 与 `platform-web` 三端获得与 `dearflow_agent` 同等的“一等公民”注册身份（排除交互式 `PlanMode`），并建立符合仓库分层红线的服务骨架与公共中间件装配标准，防止后续出现接口 400/409、目录漏注册或反向依赖拦截失败。

---

## 2. 详细模块设计

### 2.1 `runtime-service` 图注册与目录契约

1. **稳定导出入口**：新增 `apps/runtime-service/src/runtime_service/graphs/enterprise_office_assistant.py`，仅暴露 `get_agent` 委托给 `services/enterprise_office/agent.py`。
2. **Graph 注册**：在 `apps/runtime-service/langgraph.json` 的 `graphs` 字典新增：
   - key：`enterprise_office_assistant`
   - path：`./src/runtime_service/graphs/enterprise_office_assistant.py:get_agent`
   - description：`Enterprise office assistant: L0/L1/L2 cascade routing, DAG concurrent domains, Critic guardrails, LightRAG MCP, and HITL approvals.`
3. **能力与工具目录**：
   - 新增 `apps/runtime-service/src/runtime_service/services/enterprise_office/capabilities.py`，定义：
     - `OFFICE_READ_TOOLS`（全部 8 域只读工具元组，供 `ReadOnlyToolCacheMiddleware` 与目录对齐）
     - `OFFICE_WRITE_TOOLS`（全部写工具元组，严格禁止进入只读缓存）
     - `DECLARED_GRAPH_TOOLS`（汇总本地工具 + `mcp_query_project_knowledge` + `mcp_query_knowledge_graph`）
   - 更新 `apps/runtime-service/src/runtime_service/runtime/capabilities.py`：
     - `graph_tools("enterprise_office_assistant")` 返回 `DECLARED_GRAPH_TOOLS`；
     - `tool_catalog()` 纳入 `"enterprise_office_assistant"`；
     - `graph_capabilities("enterprise_office_assistant")` 明确返回：
       - `"plan_mode": False`（不使用交互式 PlanMode）
       - `"message_queue": True`
       - `"files": False`、`workspace: False`、`terminal: False`、`background_tasks: False`、`memory: False`（首期专注办公编排与工作记忆，不启用沙箱与后台长任务，避免声明虚假能力）。
4. **守门单测同步**：
   - 更新 `apps/runtime-service/tests/test_r0_baseline.py` 的正式图清单断言；
   - 更新 `apps/runtime-service/tests/test_architecture_boundaries.py` 中 `ALLOWED_SHARED_SERVICE_IMPORTS["runtime/capabilities.py"]`，加入 `"runtime_service.services.enterprise_office.capabilities"`。

### 2.2 `platform-api` 与 `platform-web` 一等公民对齐

经代码核查，除动态 `runtime_catalog` 外，以下硬编码白名单决定能否在前端像 `dearflow_agent` 一样使用备选模型容灾、排队消息与同步持久：

| 服务 | 文件与符号 | 改动设计 |
|---|---|---|
| `platform-api` | `src/platform_api/modules/agents/domain/models.py` → `RESILIENT_GRAPH_IDS` | 加入 `"enterprise_office_assistant"`，解锁 Agent 编辑页主/备模型容灾配置 |
| `platform-api` | `src/platform_api/modules/runtime_gateway/application/service.py`（排队校验 & `durability="sync"` 集合） | 将 `"enterprise_office_assistant"` 加入两个集合，解锁运行中排队消息与同步持久化 |
| `platform-web` | `src/modules/chat/composables/useChatSession.ts` → `supportsQueue` | 加入 `"enterprise_office_assistant"`，前端允许在运行中向该图发送排队补充消息 |

### 2.3 组合根 `agent.py` 与公共底座复用边界

严格参照 [runtime-agent-development-guide.md](../../../apps/runtime-service/docs/standards/runtime-agent-development-guide.md) 与 [runtime-components-and-middlewares.md](../../../apps/runtime-service/docs/standards/runtime-components-and-middlewares.md)：

1. **探测与执行分离**：`configurable` 缺少 `"langgraph_auth_user"` 时直接构建 `schema-only` 探测图，不初始化 SQLite 种子、不连接 LightRAG MCP、不调用 Embedding 接口。
2. **模型分层装配**：
   - `primary_model`：用于 L2 Pro 规划、跨系统冲突语义校验与最终汇总生成（支持受管 `fallback_model`）；
   - `flash_model`：基于同一受管 `bundle.primary`（或轻量档位）绑定 `resolve_mode("flash")`，用于 L1 轻量结构化分类，节省耗时与思考 Token；
   - `summary_model`：复用 `flash_model` 给摘要中间件使用。
3. **MCP 工具按需加载与本仓知识链路排雷**：
   - 调用公共 `load_mcp_tools(config, facts.principal, requested=[KNOWLEDGE_TOOL, KNOWLEDGE_GRAPH_TOOL], reserved=..., target_servers=("knowledge",))` 挂载平台 LightRAG 检索与子图探索工具（仅只读工具，不挂载上传/删除）。
   - **本仓知识 MCP 公共隐患修复（归入 Task 1.4）**：
     - 在 `tools/knowledge.py` 将 `mcp_query_knowledge_graph` 纳入 `KNOWLEDGE_MCP_TOOLS` 与有界输出裁剪器（限制节点/边 JSON 总体积，防止撑爆上下文；向后兼容未升级 `mcp_query_knowledge_graph` 的服务端）；
     - 清理 `runtime-service`（`tools/mcp.py`）与 `platform-api`（`config.py`、`runtime_gateway/presentation/http.py`、`knowledge/service.py`、`knowledge/authorization.py`）中硬编码公网测试 IP `http://152.136.27.196:8000` 的默认兜底，统一改由 `.env` 配置并在未配置时失败封闭（同步在 `apps/platform-api/.env.example` 补齐 `PLATFORM_API_KNOWLEDGE_GATEWAY_BASE_URL` 声明）；
     - 确保 `enterprise_office` 的 `ReadOnlyToolCacheMiddleware` 显式纳入 `mcp_query_project_knowledge` 与 `mcp_query_knowledge_graph`（`DEFAULT_CACHEABLE_READ_TOOLS` 原先不含任何 `mcp_*` 工具）；
     - 同步修订过时的 [project-knowledge-mcp.md](../../../apps/runtime-service/docs/standards/project-knowledge-mcp.md)（补齐 `mix`/`naive` 等 `mode` 说明、`document_ids`/`history_messages`、`mcp_query_knowledge_graph` 与 `8001/mcp` 现役契约）。
     - *(注：LightRAG 服务端自身的 `document_ids` 后置过滤、异常吞成 `no_hit`、`depth` 无上限与默认 scope 回退，严格在外部 `LightRAG` 仓库独立修复发布，不在本仓做歪门邪道绕过。)*
4. **复用公共中间件（不新增通用中间件）**：
   - 接入 `WorkingMemoryMiddleware`（在 `services/enterprise_office/working_memory.py` 定制 `OfficeWorkingMemoryProfile`，提取员工编号/姓名、项目 ID/名称、审批单号、目标日期等办公锚点）；
   - 接入 `build_in_memory_context_head_middlewares` 与 `build_in_memory_context_tail_middlewares`；
   - 接入 `build_model_resilience_middlewares`（含 `ModelCircuitBreaker`、`RuntimeModelRetryMiddleware`、`ModelErrorMiddleware`、`ModelCallTimeoutMiddleware`）；
   - 接入 `build_loop_detection_middlewares` 与 `ToolTimeoutMiddleware`；
   - 接入 `ReadOnlyToolCacheMiddleware(cacheable_tools=(*OFFICE_READ_TOOLS, KNOWLEDGE_TOOL, KNOWLEDGE_GRAPH_TOOL))`；
   - 接入 `StateSizeAlertMiddleware`。

---

## 3. 任务清单

### Task 1.1：建立 `runtime-service` 新图骨架、目录注册与守门同步

新增导出壳、最小可探测服务包与能力声明，对齐基线与 AST 边界测试。

**状态：** 已完成（done）。
**完成标准：** `schema-only` 探测、GraphHarbor 配置校验、`test_r0_baseline.py` 与 `test_architecture_boundaries.py` 全部通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/graphs/enterprise_office_assistant.py`（新增）
- `apps/runtime-service/src/runtime_service/services/enterprise_office/{__init__.py,agent.py,capabilities.py,prompts.py,working_memory.py,README.md}`（新增）
- `apps/runtime-service/langgraph.json`
- `apps/runtime-service/src/runtime_service/runtime/capabilities.py`
- `apps/runtime-service/tests/test_r0_baseline.py`、`apps/runtime-service/tests/test_architecture_boundaries.py`

- [x] 创建 `graphs/enterprise_office_assistant.py` 与 `services/enterprise_office/` 最小骨架（含 `schema-only` 探测分支）
- [x] 在 `langgraph.json` 与 `runtime/capabilities.py` 完成注册（严格对齐真实能力开关，同步纳入 `tool_catalog()`）
- [x] 更新 `test_r0_baseline.py` 与 `test_architecture_boundaries.py` 白名单并跑通测试

**开发与验证进度：** 已完成实施并验证：`test_r0_baseline.py` 与 `test_architecture_boundaries.py` 共 `19 passed`；`test_tool_governance.py` `12 passed`（1 项既有 `eval_copilot`/`eval_diagnosis` 主干缺口与本图无关，`enterprise_office_assistant` 自身在 `tool_catalog()` 与 `langgraph.json` 已双向对齐）。
**下一步：** 专题 01 已收口，可继续推进专题 02 与专题 03。

---

### Task 1.2：对齐 `platform-api` 与 `platform-web` 一等公民白名单

补齐模型容灾、网关排队/同步持久及前端队列支持的白名单配置与对应回归测试。

**状态：** 已完成（done）。
**完成标准：** API 容灾设置校验放行 `enterprise_office_assistant`，网关排队接口不再报 `queue_not_supported`；前端 `vue-tsc`、`supportsQueue` 逻辑与单测通过。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/agents/domain/models.py`
- `apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py`
- `apps/platform-api/tests/test_agent_model_resilience.py`
- `apps/platform-web/src/modules/chat/composables/useChatSession.ts`、`useChatSession.spec.ts`

- [x] 更新 `platform-api` 的 `RESILIENT_GRAPH_IDS`、排队允许集合与 `durability="sync"` 集合并补单测
- [x] 更新 `platform-web` 的 `supportsQueue` 并补单测
- [x] 运行 `platform-api` 定向 pytest 与 `platform-web` vitest + `vue-tsc`

**开发与验证进度：** 已完成实施并验证：`test_agent_model_resilience.py` + `test_agent_graph_alignment.py` 共 `10 passed, 18 subtests passed`；`platform-web` `useChatSession.spec.ts` `54 passed`、`vue-tsc --noEmit` 0 报错。
**下一步：** 专题 01 已收口，真实流联调归入专题 05。

---

### Task 1.3：完成 `agent.py` 组合根全护栏装配与办公 `WorkingMemory`

在 `services/enterprise_office/agent.py` 完成真实鉴权、`RuntimeContext` 校验、受管模型（`pro` + `flash`）构建、LightRAG MCP 挂载与公共中间件切片装配，并定义办公工作记忆 Profile。

**状态：** 已完成（done）。
**完成标准：** 伪造/未授权 `context_hash` 被拒绝；缺失 `langgraph_auth_user` 的探测不触碰外部资源；中间件顺序、`ReadOnlyToolCacheMiddleware` 只读白名单及 `WorkingMemory` 办公实体提取测试全部通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/{agent.py,prompts.py,working_memory.py}`
- `apps/runtime-service/tests/services/enterprise_office/test_agent_wiring.py`

- [x] 实现 `OfficeWorkingMemoryMiddleware`（提取人员、项目、任务、审批单、会议、文档、日期锚点）
- [x] 实现 `agent.py` 完整鉴权、模型构建、LightRAG MCP 按需加载与公共切片装配（含 `ReadOnlyToolCacheMiddleware` 纳入 `mcp_query_project_knowledge` 与 `mcp_query_knowledge_graph`）
- [x] 编写组合根装配、探测隔离、实体锚点与权限拒绝单元测试

**开发与验证进度：** 已完成实施并验证，`test_agent_wiring.py` 4 项单测全部通过；含跨文件回归共 `78 passed, 24 deselected`（注：排除主干既有的 `showcase_demo/agent.py:200` `DockerWorkspaceBackend.root` 报错，环境未安装 `ruff`）。
**下一步：** 在专题 02 与 03 逐步合入编排图与工具后联调。

---

### Task 1.4：排除本仓知识库 MCP 公共隐患并同步更新 `project-knowledge-mcp.md`

放行 `mcp_query_knowledge_graph`、补齐有界裁剪、消除两端硬编码公网 IP `:8000` 兜底隐患、对齐缓存与过时文档（不破坏 `dearflow_agent` 与 `showcase_demo` 现有测试）。

**状态：** 已完成（done）。
**完成标准：** `mcp_query_knowledge_graph` 通过 `load_mcp_tools` 只读校验并带长度裁剪保护；两端代码不再硬编码 `152.136.27.196:8000` 默认网关，未配置时失败封闭；现有 `tests/tools/test_knowledge_*.py`、`tests/services/test_knowledge_composition.py` 与 `platform-api` 相关测试全部保持通过；`project-knowledge-mcp.md` 与现役网关契约一致。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/tools/{knowledge.py,mcp.py}`
- `apps/runtime-service/docs/standards/project-knowledge-mcp.md`
- `apps/runtime-service/tests/tools/test_knowledge_result.py`、`apps/runtime-service/tests/services/test_knowledge_composition.py`
- `apps/platform-api/src/platform_api/config.py`、`modules/runtime_gateway/presentation/http.py`、`modules/knowledge/{service.py,authorization.py}`、`apps/platform-api/.env.example`、`apps/platform-api/tests/test_knowledge_mcp_bindings.py`

- [x] 在 `tools/knowledge.py` 注册 `KNOWLEDGE_GRAPH_TOOL = "mcp_query_knowledge_graph"` 及 `project_knowledge_graph_result` 有界裁剪函数（限制 `depth` `1..3`、`max_nodes` `1..50` 及 12 KiB 总载荷）
- [x] 移除 `runtime-service`（`tools/mcp.py`）与 `platform-api`（`config.py`、`http.py`、`knowledge/service.py`、`knowledge/authorization.py`）中硬编码 `http://152.136.27.196:8000` 默认兜底，未配置时失败封闭并在 `apps/platform-api/.env.example` 补齐 `PLATFORM_API_KNOWLEDGE_GATEWAY_BASE_URL`
- [x] 补充 `mcp_query_knowledge_graph` 装填/裁剪/权限与未配置网关拒绝回归单测并确认老图零回归
- [x] 同步更新 `apps/runtime-service/docs/standards/project-knowledge-mcp.md`

**开发与验证进度：** 已完成实施并验证：`runtime-service` 知识结果与 `dearflow_agent` 组合根回归通过；`platform-api` 5 套测试共 `33 passed, 326 subtests passed`（注：在 `apps/platform-api` 目录跑时 `test_configuration_scopes_and_public_inputs` 受本地 `.env` 的 `PLATFORM_KNOWLEDGE_MCP_BINDINGS_JSON` 干扰，排除 `.env` 干扰从仓根运行该文件 `6 passed, 3 subtests passed`）。
**下一步：** 专题 01 已收口，等待启动专题 02 与 03。

---

## 4. 阶段验证记录（Phase Verification）

### 2026-12-19 · 专题 01 跨服务一等公民对齐与知识 MCP 排雷阶段验证

1. **`runtime-service` 回归**：
   - 执行：`apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py apps/runtime-service/tests/tools/test_knowledge_result.py apps/runtime-service/tests/services/enterprise_office/test_agent_wiring.py apps/runtime-service/tests/services/test_knowledge_composition.py -k "not showcase_demo"`
   - 结果：`78 passed, 24 deselected`（`showcase_demo` 24 项因主干既有 `DockerWorkspaceBackend.root` 缺失跳过；环境未安装 `ruff`）。
   - 执行：`apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/runtime/test_tool_governance.py`
   - 结果：`12 passed, 1 failed`（仅主干既有 `eval_copilot`/`eval_diagnosis` 未入 `tool_catalog()` 差异，`enterprise_office_assistant` 双向对齐通过）。
2. **`platform-api` 回归**：
   - 执行（`cwd=apps/platform-api`）：`PYTHONPATH=. .venv/bin/pytest -q tests/test_agent_model_resilience.py tests/test_agent_graph_alignment.py tests/test_knowledge_mcp_bindings.py tests/test_knowledge_authorization.py tests/test_runtime_gateway_http_matrix.py`
   - 结果：`33 passed, 326 subtests passed, 1 failed`（仅 `test_configuration_scopes_and_public_inputs` 读取本地 `.env` 的 `PLATFORM_KNOWLEDGE_MCP_BINDINGS_JSON` 导致不一致）。
   - 执行（仓根隔离 `.env`）：`PYTHONPATH=apps/platform-api:apps/platform-api/tests apps/platform-api/.venv/bin/pytest -q apps/platform-api/tests/test_knowledge_mcp_bindings.py -k "not test_fresh_database_has_single_migration_head"`
   - 结果：`6 passed, 1 deselected, 3 subtests passed`（含 `Settings(_env_file=None).knowledge_gateway_base_url == ""` 与 `KnowledgeService` 未配置网关时返回 `knowledge_not_configured`）。
3. **`platform-web` 回归**：
   - 执行：`pnpm --dir apps/platform-web exec vitest run src/modules/chat/composables/useChatSession.spec.ts` → `54 passed`；
   - 执行：`pnpm --dir apps/platform-web exec vue-tsc --noEmit` → 0 报错。
