# 专题 01：跨服务 Capability-Driven 单一事实源改造与新图骨架注册

> **当前状态：** 已完成（4/4）。
> **所属阶段：** Phase 0（跨端架构除虫、能力单一事实源收口与新图零信任骨架）。
> **验收归属：** 本专题可在开发阶段通过 `runtime-service`、`platform-api`、`platform-web` 三端单元测试、`test_r0_baseline.py`、`test_tool_governance.py`（全量运行，不加 `-k` 跳过）与 `test_architecture_boundaries.py` 独立完成阶段验证。

---

## 1. 业务与架构问题拆解

当前平台新增一个正式生产图存在两类结构性缺陷：

1. **散弹枪式硬编码**：`langgraph.json`、`runtime/capabilities.py`、`platform-api` 的 `RESILIENT_GRAPH_IDS` / `PLAN_GRAPHS` / 队列集合 / `durability="sync"` 集合 / `dearflow_agent` 默认模式特判，以及 `platform-web` 的 `PLAN_MODE_SUPPORTED_GRAPHS` / `showExecutionMode` / `defaultExecutionMode` / `supportsQueue` 分散在 **3 个服务 6+ 处**。
2. **已发生的三处配置漂移**：
   - `runtime/capabilities.py:graph_capabilities("enterprise_office_assistant")` 返回 `execution_modes: []`，而前端 `useChatRunConfig.ts` 自行硬编码放行了 `enterprise_office_assistant`（还残留已废弃的 `"dear_agent"`）；
   - `runtime/capabilities.py:tool_catalog()` 硬编码只遍历 6 个图，漏掉了 `langgraph.json` 已注册的 `eval_copilot` 与 `eval_diagnosis`，导致 `tests/runtime/test_tool_governance.py::test_deployed_registry_matches_display_declarations` 常年失败；
   - `message_queue` 同时由 `runtime/capabilities.py`、`platform-api` 与 `platform-web` 三处独立维护。

本专题采用 **2B 彻底根治方案（不保留旧硬编码兜底）**：确立 `apps/runtime-service/src/runtime_service/runtime/capabilities.py` 为全部图能力声明的**唯一事实源**，`platform-api` 统一经由网关/Catalog 消费能力声明并向前端暴露图级能力端点，`platform-web` 无条件以服务端返回的能力为准；同时完成 `enterprise_workflow_hybrid` 的三端一等公民零信任骨架落地。

---

## 2. 具体技术改造蓝图（可直接按文件施工）

### 2.1 `runtime-service`：`runtime/capabilities.py` 与契约守门

**文件**：`apps/runtime-service/src/runtime_service/runtime/capabilities.py`

1. **统一图能力 Schema（扩展 `graph_capabilities(graph_id)` 返回字典）**：
   保留既有字段，并补齐此前缺失的运行契约字段（全部为纯 JSON 原语，不含任何用户授权）：
   ```python
   # 新增/补齐字段语义：
   # - "model_resilience": bool         -> 是否支持主备模型容灾配置（AgentEditorPage & API 校验依据）
   # - "sync_durability": bool          -> 创建 Run 时是否强制使用 durability="sync"
   # - "execution_modes": list[str]     -> 支持的运行档位，例如 ["flash", "standard", "pro", "ultra"]，不支持则为 []
   # - "default_execution_mode": str | None -> 默认档位（如 "flash" / "standard"），不支持则为 None
   # - "evaluable": bool                -> 是否开放给 EvalFlow 评测目标快照绑定（收口 EVALUABLE_GRAPHS 硬编码）
   ```
   各正式生产图的精确声明矩阵（覆盖 `langgraph.json` 全部 9 个图）：

   | `graph_id` | `plan_mode` | `message_queue` | `model_resilience` | `sync_durability` | `execution_modes` | `default_execution_mode` | `evaluable` |
   |---|---|---|---|---|---|---|---|
   | `reference_agent` | `True` | `True` | `True` | `True` | `[]` | `None` | `True` |
   | `workflow_demo` | `True` | `False` | `True` | `False` | `[]` | `None` | `True` |
   | `showcase_demo` | `True` | `True` | `True` | `True` | `[]` | `None` | `True` |
   | `dearflow_agent` | `True` | `True` | `True` | `True` | `["flash", "standard", "pro", "ultra"]` | `"standard"` | `True` |
   | `platform_assistant` | `False` | `True` | `False` | `False` | `[]` | `None` | `False` |
   | `eval_copilot` | `False` | `False` | `False` | `False` | `[]` | `None` | `False` |
   | `eval_diagnosis` | `False` | `False` | `False` | `False` | `[]` | `None` | `False` |
   | `enterprise_office_assistant` | `False` | `True` | `True` | `True` | `["flash", "standard", "pro", "ultra"]` | `"flash"` | `False` |
   | `enterprise_workflow_hybrid` | `False` | `True` | `True` | `True` | `["flash", "standard", "pro", "ultra"]` | `"flash"` | `False` |

2. **修复 `tool_catalog()` 漏图漂移**：
   - 将 `REGISTERED_GRAPH_TOOLS: dict[str, tuple[str, ...]]` 与 `graph_tools(graph_id)` 改为基于同一个映射表动态构造；
   - `tool_catalog()` 直接遍历 `REGISTERED_GRAPH_TOOLS` 的全部 key（包含 `eval_copilot`、`eval_diagnosis`、`enterprise_workflow_hybrid`），不再手动枚举 6 个图名；
   - 为工具个数为 0 或空声明的场景也保证逻辑自洽；核对 `EVAL_COPILOT_TOOLS` 与 `EVAL_DIAGNOSIS_TOOLS` 在 `capabilities.py` 均有非空工具列表。

3. **新增双向一致性守门单测**：
   - 在 `apps/runtime-service/tests/runtime/test_tool_governance.py` 保留并运行 `test_deployed_registry_matches_display_declarations`（全量跑通，不再跳过）；
   - 新增 `test_every_deployed_graph_declares_complete_capabilities()`：读取 `langgraph.json["graphs"]`，断言每个注册的 `graph_id` 调用 `graph_capabilities(graph_id)` 均包含全套必需字段（`plan_mode`、`message_queue`、`model_resilience`、`sync_durability`、`execution_modes`、`default_execution_mode`），且当 `execution_modes` 非空时 `default_execution_mode in execution_modes`；同时断言 `plan_mode == (graph_id in PLAN_GRAPHS)`。

### 2.2 `runtime-service`：`webapp.py` 能力查询与新图注册

1. **检查 `webapp.py` 与 `evaluation_hooks.py`**：
   - `GET /internal/capabilities/graphs/{graph_id}`（`apps/runtime-service/src/runtime_service/webapp.py:443`）目前校验 `runtime_scope.assistant_id == graph_id` 并返回 `graph_capabilities(graph_id)`；将其判断 `if graph_id in EVALUABLE_GRAPHS:` 改为优先读 `result.get("evaluable")`（同时在 `observability/evaluation_hooks.py` 消除孤立的 `EVALUABLE_GRAPHS` 硬编码集合，改由 `capabilities.evaluable` 控制，保持两边不冲突）。
   - `apps/platform-api/src/platform_api/modules/evaluation/targets.py` 中对 `EVALUABLE_GRAPHS` 的硬编码校验（若未超出本专项风险边界，同步改读 `get_graph_capabilities` 的 `evaluable` 字段；对于评测 `graph_features`，优先从 `capabilities["evaluation"]["graph_features"]` 获取，保留纯结构特性映射不写死业务图名）。
2. **新增 `enterprise_workflow_hybrid` 最小可探测骨架**：
   - 新增 `apps/runtime-service/src/runtime_service/graphs/enterprise_workflow_hybrid.py`，仅暴露 `get_agent` 委托给 `services/enterprise_workflow_hybrid/agent.py`；
   - 新增 `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/{__init__.py,agent.py,capabilities.py,prompts.py,README.md}`，其中 `agent.py` 必须支持无 `langgraph_auth_user` 时走 `probe_only=True` 返回静态探测图（零外部 I/O）；
   - 在 `apps/runtime-service/langgraph.json` 新增 `enterprise_workflow_hybrid`；
   - 在 `apps/runtime-service/tests/test_r0_baseline.py` 更新正式图集合断言；
   - 在 `apps/runtime-service/tests/test_architecture_boundaries.py` 的 `ALLOWED_SHARED_SERVICE_IMPORTS["runtime/capabilities.py"]` 加入 `"runtime_service.services.enterprise_workflow_hybrid.capabilities"`，并在 `test_all_production_probe_graphs_compile` 加入 `enterprise_workflow_hybrid`。

### 2.3 `platform-api`：清除全部图名硬编码并暴露图级能力入口

1. **图级能力获取与进程内短 TTL 缓存**：
   - 在 `apps/platform-api/src/platform_api/modules/runtime_catalog/application/service.py` 新增 `async def get_graph_capabilities(self, *, actor: ActorContext, project_id: str, graph_id: str) -> dict[str, Any]`，复刻 `get_graph_schema` 的 project scope 鉴权与 `self._runtime_headers(actor=actor, project_id=project_id, assistant_id=graph_id)`，请求 Runtime `GET /internal/capabilities/graphs/{quote(graph_id, safe='')}`；
   - 在 `RuntimeGatewayService` / `RuntimeCatalogService` 中使用进程内只读缓存（`TTLCache` / `(runtime_id, graph_id)` keyed、TTL `30.0s`，仅缓存静态能力字段 `plan_mode`、`message_queue`、`model_resilience`、`sync_durability`、`execution_modes`、`default_execution_mode`、`workspace` 等；**绝不缓存与租户/项目有关的 `evaluation` 或 `restrictions` 结果**），避免 `create_run` / `queue` 高频路径每次多一次内网 RTT。
2. **新增面向前端的无 Thread 图能力端点**（供新建会话与 Agent 编辑器使用）：
   - 在 `apps/platform-api/src/platform_api/modules/agents/presentation/http.py` 新增 `GET /api/graphs/{graph_id}/capabilities`（需 `PROJECT_ASSISTANT_READ` 权限，强制 `X-Project-Id`），调用上述服务返回图能力 JSON；
   - 同时在 `AssistantsService.get_parameter_schema(...)`（`GET /api/graphs/{graph_id}/assistant-parameter-schema`）中顺带拉取图能力：
     - 将 `"supported": normalized_graph_id in RESILIENT_GRAPH_IDS` 替换为 `"supported": bool(capabilities.get("model_resilience"))`；
     - 在返回体顶层附带 `"capabilities": capabilities`，方便 `AgentEditorPage` 和新建对话直接消费。
3. **彻底拔除 `platform-api` 的 5 处图名白名单**：
   - `apps/platform-api/src/platform_api/modules/agents/domain/models.py`：**删除 `RESILIENT_GRAPH_IDS`**；
   - `apps/platform-api/src/platform_api/modules/agents/application/service.py`：`_with_model_resilience` 改为接收 `supports_model_resilience: bool`（由 `create_assistant` / `update_assistant` 先异步读取图能力传入；`update_assistant` 改为 `async def` 并在 HTTP 路由 `await`）；
   - `apps/platform-api/src/platform_api/modules/runtime_gateway/application/planning.py`：**删除 `PLAN_GRAPHS`**；
   - `apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py`：
     - `_merge_runtime_context` 附近（原 `if assistant_id == "dearflow_agent"`）：改为读取能力的 `default_execution_mode`，当 `default_mode := capabilities.get("default_execution_mode")` 非空且 `merged.get("execution_mode") is None` 时自动填入 `default_mode`；
     - 排队接口（原 `if agent_key not in {...}`）：改为查 `capabilities.get("message_queue") is True`，否则抛 `ConflictError(code="queue_not_supported", ...)`；
     - 创建 Run 接口（原 `if upstream_payload.get("assistant_id") in {...}`）：改为查 `capabilities.get("sync_durability") is True`，成立时设置 `"durability": "sync"`；
     - Plan Mode 校验（原 `if agent_key not in PLAN_GRAPHS:`）：删除该硬编码判断，直接保留后面的 `capabilities.get("plan_mode") is not True` 校验。

### 2.4 `platform-web`：完全由 Capabilities 驱动，删除硬编码与 `dear_agent` 残留

1. **类型与服务扩展**：
   - 在 `apps/platform-web/src/types/workspace.ts` 扩充 `WorkspaceCapabilities`（或提取别名 `RuntimeGraphCapabilities` 并由 `WorkspaceCapabilities` 继承）：新增 `message_queue?: boolean`、`model_resilience?: boolean`、`execution_modes?: string[]`、`default_execution_mode?: string | null`；
   - 在 `apps/platform-web/src/services/threads/workspace.service.ts`（或 `services/agents/agents.service.ts`）新增 `getGraphCapabilities(projectId: string, graphId: string, signal?: AbortSignal)` 请求 `GET /api/graphs/${encodeURIComponent(graphId)}/capabilities`。
2. **清除两处前端硬编码与历史残留**：
   - `apps/platform-web/src/modules/chat/components/ChatSession.vue`：当 `threadId` 存在时调 `getWorkspaceCapabilities(projectId, threadId)`，**当 `threadId` 为空（新建对话首屏）时调 `getGraphCapabilities(projectId, props.graphId)`**，保证 `capabilities` 始终有权威数据，并把 `capabilities` 传给 `useChatRunConfig(...)`；
   - `apps/platform-web/src/modules/chat/composables/useChatRunConfig.ts`：
     - **删除 `PLAN_MODE_SUPPORTED_GRAPHS`**，`isPlanModeSupported` 严格读 `Boolean(capabilities?.plan_mode)`；
     - **删除 `["dear_agent", "dearflow_agent", "enterprise_office_assistant"].includes(options.graphId)`** 与 `options.graphId === "enterprise_office_assistant"`，改由 `capabilities?.execution_modes`（长度 `> 0` 才显示模式切换）与 `capabilities?.default_execution_mode` 驱动（`enableExecutionMode` 测试/外部显式 prop 覆盖保留）；
   - `apps/platform-web/src/modules/chat/composables/useChatSession.ts`：**删除 5 元组硬编码 `supportsQueue`**，改由传入的 `capabilities?.value?.message_queue === true`（或 `computed(() => Boolean(options.capabilities?.value?.message_queue))`）响应式计算；更新相关单测。

---

## 3. 任务清单

### Task 1.1：`runtime-service` 能力目录单一事实源收口与飘移修复

补齐 `runtime/capabilities.py` 能力字段、动态对齐 `tool_catalog()`，并修复 `test_tool_governance.py` 常年跳过的校验。

**状态：** 已完成（done）。
**完成标准：** `tool_catalog()` 覆盖 `langgraph.json` 全部 9 个生产图，`graph_capabilities()` 返回完整字段矩阵，`test_tool_governance.py`（不加 `-k`）与新建能力守门测试 100% 通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/runtime/capabilities.py`
- `apps/runtime-service/src/runtime_service/webapp.py`
- `apps/runtime-service/src/runtime_service/observability/evaluation_hooks.py`
- `apps/runtime-service/tests/runtime/test_tool_governance.py`

- [x] 在 `runtime/capabilities.py` 为全部注册图补齐 `model_resilience`、`sync_durability`、`default_execution_mode`、`evaluable` 与各图准确的 `execution_modes`
- [x] 重构 `tool_catalog()` 自动遍历 `REGISTERED_GRAPH_TOOLS` 全部生产图（纳入 `eval_copilot`、`eval_diagnosis` 与 `enterprise_workflow_hybrid`），并在 `webapp.py` 与 `evaluation_hooks.py` 收口 `EVALUABLE_GRAPHS`
- [x] 在 `test_tool_governance.py` 补充 `test_every_deployed_graph_declares_complete_capabilities`，并验证全文件无需 `-k` 全部通过

**开发与验证进度：** 已完成实施并验证通过。执行 `cd "apps/runtime-service" && uv run --frozen pytest -q "tests/test_r0_baseline.py" "tests/test_architecture_boundaries.py" "tests/runtime/test_tool_governance.py"`（不带 `-k`），结果：`33 passed, 6 warnings in 11.40s`。
**下一步：** 已并入 Phase 0 完成收口，进入专题 02。

---

### Task 1.2：`platform-api` 移除全部图名白名单硬编码并暴露图能力接口

删除 `RESILIENT_GRAPH_IDS`、`PLAN_GRAPHS`、队列/同步持久/默认运行模式硬编码，全部切换至 `get_graph_capabilities` 驱动。

**状态：** 已完成（done）。
**完成标准：** `platform-api` 代码库中不再存在上述图能力硬编码白名单；新增 `GET /api/graphs/{graph_id}/capabilities`；API 全量与能力驱动回归单测通过。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/runtime_catalog/application/service.py`
- `apps/platform-api/src/platform_api/adapters/langgraph/parameter_schema.py`
- `apps/platform-api/src/platform_api/modules/agents/domain/models.py`
- `apps/platform-api/src/platform_api/modules/agents/application/ports.py`
- `apps/platform-api/src/platform_api/modules/agents/application/service.py`
- `apps/platform-api/src/platform_api/modules/agents/presentation/http.py`
- `apps/platform-api/src/platform_api/modules/runtime_gateway/application/planning.py`
- `apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py`
- `apps/platform-api/tests/test_agent_model_resilience.py`、`test_agent_graph_alignment.py`、`test_agent_single_table.py`、`test_plan_mode_gateway.py`、`test_capability_driven_gateway.py`

- [x] 在 `RuntimeCatalogService` 实现 `get_graph_capabilities`（带 30s 进程内静态字段缓存，不缓存项目动态评估/策略覆盖）
- [x] 在 `agents/presentation/http.py` 新增 `GET /api/graphs/{graph_id}/capabilities`，并在 `get_parameter_schema` 消费 `capabilities["model_resilience"]` 且移除 `RESILIENT_GRAPH_IDS`
- [x] 在 `runtime_gateway` 删除 `PLAN_GRAPHS`、队列图名集合、`sync` 图名集合与 `assistant_id == "dearflow_agent"` 特判，改为读取 `capabilities` 字段
- [x] 更新并补齐 `platform-api` 能力驱动单元测试（含正例放行、capabilities 为 false 时 400/409 拦截、非静态字段不跨项目串缓存）

**开发与验证进度：** 已完成实施并验证通过。执行 `cd "apps/platform-api" && uv run --frozen pytest -q "tests/test_agent_model_resilience.py" "tests/test_agent_graph_alignment.py" "tests/test_agent_single_table.py" "tests/test_plan_mode_gateway.py" "tests/test_run_requests.py" "tests/test_capability_driven_gateway.py" "tests/test_runtime_gateway_runtime_contract.py"`，结果：`94 passed, 24 subtests passed in 14.24s`。
**下一步：** 已完成阶段验证，后续纳入专题 05 联合回归。

---

### Task 1.3：`platform-web` 消费服务端 Capabilities 消除前端硬编码

前端在新建会话和已有会话均拉取服务端 Capabilities，彻底删除 `PLAN_MODE_SUPPORTED_GRAPHS`、`supportsQueue` 与 `execution_modes` 硬编码及 `dear_agent` 残留。

**状态：** 已完成（done）。
**完成标准：** `useChatRunConfig.ts` 与 `useChatSession.ts` 无任何写死的业务图名数组；`vue-tsc --noEmit` 0 报错；相关 Vitest 单测全部通过。
**涉及位置：**
- `apps/platform-web/src/types/workspace.ts`
- `apps/platform-web/src/services/threads/workspace.service.ts`、`workspace.service.spec.ts`
- `apps/platform-web/src/modules/chat/components/ChatSession.vue`
- `apps/platform-web/src/modules/chat/composables/useChatRunConfig.ts`、`useChatRunConfig.spec.ts`
- `apps/platform-web/src/modules/chat/composables/useChatSession.ts`、`useChatSession.spec.ts`

- [x] 扩展 `WorkspaceCapabilities` 类型并新增 `getGraphCapabilities(projectId, graphId)` 服务方法
- [x] 在 `ChatSession.vue` 实现“无 `threadId` 查图能力、有 `threadId` 查 Thread 能力”并传入 `useChatRunConfig` 与 `useChatSession`
- [x] 清理 `useChatRunConfig.ts` 与 `useChatSession.ts` 中所有硬编码图名列表与 `dear_agent` 历史残留
- [x] 同步更新 `workspace.service.spec.ts`、`useChatRunConfig.spec.ts`、`useChatSession.spec.ts` 并运行 `vitest` 与 `vue-tsc`

**开发与验证进度：** 已完成实施并验证通过。执行 `cd "apps/platform-web" && pnpm exec vitest run "src/modules/chat/composables/useChatRunConfig.spec.ts" "src/modules/chat/composables/useChatSession.spec.ts" "src/services/threads/workspace.service.spec.ts" && pnpm exec vue-tsc --noEmit`，结果：3 个测试文件共 69 项单测全部通过（`workspace.service.spec.ts` 10、`useChatRunConfig.spec.ts` 5、`useChatSession.spec.ts` 54），`vue-tsc --noEmit` 0 报错退出。
**下一步：** 已完成阶段验证，后续纳入专题 05 全量前端构建回归。

---

### Task 1.4：注册 `enterprise_workflow_hybrid` 最小零信任骨架与守门同步

建立新服务最小包与稳定导出入口，注册进 `langgraph.json`、`pyproject.toml` 与 AST/基线单测。

**状态：** 已完成（done）。
**完成标准：** `enterprise_workflow_hybrid` 可通过 `schema-only` 无副作用探测，通过 `test_r0_baseline.py` 与 `test_architecture_boundaries.py`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/graphs/enterprise_workflow_hybrid.py`（新增）
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/{__init__.py,agent.py,capabilities.py,prompts.py,README.md}`（新增）
- `apps/runtime-service/langgraph.json`、`apps/runtime-service/pyproject.toml`
- `apps/runtime-service/tests/test_r0_baseline.py`、`apps/runtime-service/tests/test_architecture_boundaries.py`

- [x] 新增 `graphs/enterprise_workflow_hybrid.py` 及 `services/enterprise_workflow_hybrid/` 最小组合根（含 `probe_only` 分支）
- [x] 更新 `langgraph.json`、`pyproject.toml`（声明 `fixtures/` 数据包）、`test_r0_baseline.py` 与 `test_architecture_boundaries.py`
- [x] 跑通 `uv run --frozen pytest -q tests/test_r0_baseline.py tests/test_architecture_boundaries.py tests/runtime/test_tool_governance.py`

**开发与验证进度：** 已完成实施并验证通过，`33 passed, 6 warnings in 11.40s`。
**下一步：** 专题 01 全部 4 项任务已完成，进入专题 02。
