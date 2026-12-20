# Runtime Service 开发范式与规则

这里是 `runtime-service` 的统一研发准入与架构基线文档，定位为**可落地的工程规则手册**，分为两层：
- **前半部分（通用开发强约束）**：所有新图、新工具与新模块在写第一行代码前必须满足；
- **后半部分（按能力触发的专项契约索引）**：仅当改动涉及对应平台子系统（如 Workspace 沙箱、Plan Mode、Token 额度、Run 取消）时按索引查阅对应红线与完整专项文档。

---

## 第一部分：通用开发强约束

### 1. 按需求选择案例与构图范式

构图选型硬规则详见 [Agent 设计与开发指南第 2 节](runtime-agent-development-guide.md#2-选择哪一种-agent-与构图模式静态图-vs-rebuild) 与 [第一性原理工程克制](../../../../docs/knowledge/enterprise-agent-architecture-first-principles-theory.md#32-工程实现克制四条生产红线)：

1. **三档模式按复杂度选型**：
   - **单一通用自治 Loop（`create_agent` / `create_deep_agent`）**：参考 `reference_agent`、`platform_assistant`、`eval_copilot`、`eval_diagnosis`、`dearflow_agent`、`showcase_demo`。
   - **Stage 2 纯静态多域 DAG（`Typed StateGraph`）**：所有域依赖可在起跑前静态规划、单域工具 `< 10` 且无长文噪声时使用，参考 `enterprise_office`。
   - **Stage 3 混合 DAG + 只读 Sub-Agent（`StateGraph` 波次内调度有界 `create_agent`）**：**仅当**至少一个业务域存在强动态条件分支（依赖上一步返回值决定下一步探索）或万字级中间噪声需隔离消化时升级使用；简单域继续保持直连零额外 LLM 损耗，高复杂域下沉为只读 Sub-Agent 并把写操作提案收口至外层单次 HITL，参考 `enterprise_workflow_hybrid`。
2. **StateGraph 模型调用必须受管**：自定义 `StateGraph` 节点统一通过 `runtime/model_caller.py:ResilientModelCaller` 调用模型（内置共享熔断器、有界重试、Fallback、PII 脱敏与 `RunBudget` 超时钳位）；**禁止节点裸调未经 PII/容灾保护的 `ainvoke`，也禁止在图尾硬套无工具 `create_agent` 空壳代跑中间件**。
3. **Sub-Agent 计费与链路透传铁律**：在 `StateGraph` 波次内拉起子智能体（`subagent_runner.py`）时，必须复制父图 `RunnableConfig` 中的 `callbacks`、`metadata`、`tags`（剥离静态依赖 Token 与 `_run_budget` 私有键），确保子调用进入 `RuntimeUsageCallback` 网关账本与 Langfuse/MLflow 子 Span；且必须无条件向上重抛 `(asyncio.CancelledError, GraphBubbleUp, TokenBudgetExceededError, TokenBudgetUnverifiableError)`。

### 2. 必须遵守的架构与安全红线

- **零信任组合根**：请求级授权、配置解析、模型解析与绑定只留在 `agent.py`（`get_agent`）或 `runtime/` 层，禁止信任客户端或静态常量提供的租户/项目/预算字段。
- **Capabilities 单一事实源（2B 零硬编码原则）**：全部生产图的布尔与枚举能力统一声明于 `apps/runtime-service/src/runtime_service/runtime/capabilities.py` 并由 `GET /internal/capabilities/graphs/{graph_id}` 暴露；**严禁在 `platform-api` 或 `platform-web` 任何文件内新增业务 `graph_id` 白名单或能力特判分支**。
- **依赖注入与单次编译**：高频自定义 `StateGraph` 须在模块导入期编译一次（如 `STATIC_HYBRID_GRAPH`），经由 `StaticRunDepsStore`（独立临时 Key Token）注入当次运行依赖，绝不把 API Key / 连接池 / DB 句柄写入 Checkpointer State。
- **自定义 `StateGraph` 前后端协议对齐硬约束（防 8 类契约断层，详单与模板见 [自定义 StateGraph 开发范式](custom-stategraph-integration.md)）**：手写多节点 `StateGraph` 不像 `create_agent` / `create_deep_agent` 天然自带协议适配器，必须统一复用 [custom_graph_protocol.py](../../src/runtime_service/runtime/custom_graph_protocol.py) 履行平台隐性契约：
  1. **工具卡片与去重配对**：`dag_execute` / `hitl_gate` 等确定性工具节点须通过 `emit_tool_evidence_messages(...)` 向 `messages` 写入成对 `[AIMessage(tool_calls=[...]), *ToolMessage(...)]`（带 `duration_ms` 与 `status`），大结果裁剪时必须保留 `subagent_steps` 完整步数，否则前端 Chat UI 无法渲染或展开步骤明细。
  2. **内部流隔离、同 ID 对齐与思维链留存**：L1 分类、L2 规划、滚动摘要与内嵌 Sub-Agent 的非终端文本模型调用必须挂载 `with_internal_llm_tags()`（`nostream` + `langsmith:nostream`）；最终用户回复须用 `build_reply_ai_message(...)` 构造，同时透传 `outcome_message.id`、`reasoning_content` 与 `usage_metadata`，防止双 ID 分裂引发跨轮流式错位及刷新丢失思考链。
  3. **轻量 Sub-Agent 实时进度与证据回填**：节点内调有界只读 Sub-Agent 时统一复用 `stream_subagent_with_progress(...)`（内置 `call_id -> step_index` 映射避免并发步号错乱，并转发入参与返回摘要）、`extract_subagent_steps(...)`（保留可展开 `args` + `output`）及 `normalize_evidence_sources(...)`（按 `source_ref`/条款号从 `facts` 与步骤输出自动补齐 `preview`，消除“未知来源”）。
  4. **HITL / 澄清强契约**：外层中断必须通过 `build_hitl_interrupt_payload(...)`（生成严格 `action_requests` + `review_configs`）与 `build_clarification_interrupt_payload(...)`（生成 `schema_version=1` + `fields`）发出，严禁手拼简略字典导致前端 `supported=false` 静默隐藏卡片。
  5. **Probe 拓扑同构要求**：无 `langgraph_auth_user` 探测分支必须通过 `probe_copy(STATIC_GRAPH)` 返回完整静态拓扑（依赖仍由 `StaticRunDepsStore.resolve()` 在执行入口 Fail-Closed 拦截）；**禁止**用缺节点假图占位，否则 `langhost` 服务 `GET /threads/{id}/state` 重建 Checkpoint 时因找不到 `hitl_gate`/`clarify` 节点返回空 `tasks`/`interrupts`，导致前端清空实时 HITL 审批面板。
- **五层缓存与隔离红线**：
  - 进程级 HTTP 连接池（`http_pool.py`）禁用跨请求 Cookie 与共享 Auth Header；
  - 图编译静态缓存与 `StaticRunDepsStore` 必须带 `(tenant_id, project_id)` 与短 TTL；
  - 进程级工具元数据（如 MCP `tools/list`）缓存须按 `(tenant_id, project_id, scope)` 分隔并在每次执行时实时重签当次 JWT；
  - 只读工具缓存（`InMemoryToolCacheStore`）仅缓存确定性只读结果，主图与内嵌 Sub-Agent 共享同一作用域实例；
  - 业务数据存储按 `thread_id` 隔离，域工具仅通过 `DomainBackend` Protocol 访问仓储，禁止在垂直域代码里硬编码 `sqlite3` 或文件路径。
- **非可信数据与写操作安全门**：外部文档、邮件正文、历史先例与网页摘要返回给模型前统一使用 `<untrusted_external_content>` 包裹并做可疑指令过滤；所有写操作经外层统一 `interrupt()` HITL 审核、编辑后执行 Pydantic 二次 Schema 校验与权限/回避锁定，并通过 `idempotency_key` 保证重放不重复落库。
- **隐私与取消语义**：PII 脱敏（`PiiRedactionConfig`）默认跟随策略，取消与预算异常禁止吞错降级，故障不得伪装为 `no_hit`。
- **代码边界守门**：`services/` 内部互不跨服务导入（除 AST 白名单 `eval_experts_common` 与 `runtime/capabilities.py` 聚合声明）；`shared layers` 不逆向依赖 `services/`。

### 3. 新增代码粒度与模块化拆解规范

1. **文件职责单一**：拒绝千行巨石 `workflow.py`。复杂混合工作流参考 `services/enterprise_workflow_hybrid/` 拆为 `schemas.py`、`domain_registry.py`、`working_memory.py`、`router.py`、`planner.py`、`subagent_runner.py`、`dag_executor.py`、`critic.py`、`hitl_parser.py`、`evidence.py`、`nodes.py`（仅薄胶水）、`workflow.py`（静态图编译与 `StaticRunDepsStore` 绑定）、`agent.py`（零信任组合根）及 `backends/` + `domains/`。
2. **节点与函数原子化**：LangGraph 节点函数控制在 **40 行以内**；核心业务逻辑拆为纯函数与领域模块，常规函数控制在 **60 行以内**，只做单层清晰职责（路由、拓扑校验、并发执行、冲突检查、解析）。
3. **参数与嵌套深度**：函数参数不超过 **4 个**（超限用 `@dataclass` 或 `TypedDict`/`BaseModel` 聚合）；嵌套深度不超过 **3 层**，优先 early return。
4. **信号而非硬阻**：以上粒度规范作为代码评审核心工程准绳（[开发指南](runtime-agent-development-guide.md#4-代码目录设计范式按档位选禁止过度建包)），不设为死板的构建阻断，防止产生无意义碎片文件。

### 4. 新功能与新图最短研发流程

1. 先按 [Agent 设计与开发指南第 6 节](runtime-agent-development-guide.md#6-capability-driven-零硬编码接入规范) 完成图与能力单源注册；
2. 用测试或真实复现锁定边界；
3. 补齐或修改契约测试（全量 `test_tool_governance.py` 不加 `-k`、`test_architecture_boundaries.py`、`test_r0_baseline.py` 及对应领域单测）后再收尾。

---

## 第二部分：按能力触发的专项契约索引

> 仅当需求触及以下专项子系统时，按需查阅对应红线与完整技术文档，避免日常开发被历史迁移细则干扰。

| 专项子系统 | 触发条件 | 核心红线摘要 | 权威文档入口 |
|---|---|---|---|
| **Workspace 沙箱与恢复** | 图声明 `workspace: true` 或接入 `Local`/`Docker` 沙箱执行 | `remote` 模式通过 HTTPS + mTLS 仅暴露白名单 RPC；Thread 目录清理默认仅 `report`，仅核实孤儿且无未决资源时执行 `mark`/`apply`；`reference` 与旧版不可盲用 `local` 混淆 | [远端沙箱专项](../../../../docs/projects/20261012-runtime-remote-docker-sandbox/README.md) · [运维手册](../../../../docs/runbooks/runtime-sandbox-node.md) |
| **通用文档读取（F10）** | 接入或修改 DOCX/PPTX/FileRef 上传与正文解析 | 仅 `Showcase` / `DearFlow` 普通主图授权，Plan 与子图不隐式继承权限；`Excel` 保留 `data-analysis`，OCR 与复杂旧格式后置 | [F10 专项](../../../../docs/projects/20261010-agent-document-reading/README.md) |
| **上下文窗口与工具输出治理（F04）** | 修改 `DSH` 摘要触发水位、Tool 防爆外置或历史折叠 | 默认 `DSH` 策略触发 `floor(min(0.8*W, W-O-B))`（`B=AGENT_CONTEXT_HEADROOM_TOKENS` 默认 `65536`）、保留 `floor(0.16*(W-O))`；工具大输出通过 `ResultFilesystemMiddleware` 带 SHA256 外置，`DearFlow` 主子共用官方 `task`；`AGENT_CONTEXT_MANAGEMENT_ENABLED` 默认关闭且当前仅支持 v6 Context | [预算对齐](../../../../docs/projects/20261028-subagent-fanout-and-prefix-caching/plan.md) · [F04 审查](../../../../docs/projects/20260913-dearflow-agent/15-tool-output-budget-review.md) · [上下文验证](../../../../docs/projects/20261006-agent-context-window-governance/verification.md) |
| **通用 Plan Mode** | 图声明 `plan_mode: true` | 双端 Context v6 校验，计划审批 Cycle ID 跨恢复保持；发布/回退须与 API 同步处理，严禁旧 Runtime 绕过计划状态保护 | [Plan Mode 专项](../../../../docs/projects/20261008-agent-plan-mode-governance/README.md) |
| **Run 时间预算与执行步数预算** | 涉及 `RunBudget`、`ExecutionBudgetMiddleware`、`SoftToolCallBudgetMiddleware` 或 `GraphHarbor` 引擎版本 | 依赖锁定在 `pyproject.toml`/`uv.lock`（至少 `post42` / `post48` 兼容基线）；软预算通过 `SoftToolCallBudgetMiddleware` 预警并注入中文收尾指令；回退须先暂停/drain 后连同源码一并恢复 | [执行预算专项](../../../../docs/projects/20261007-agent-execution-budget/README.md) |
| **网关 Token 账本与额度保护（F01）** | 修改模型调用计数、Decimal 费用核算、PG 迁移（`0004`/`0005`/`0012`/`0013`）或预算门禁 | 复用唯一 `RuntimeUsageCallback` 与 `runtime_usage_calls` 按 `model_call_id` 去重（启用时 SDK `max_retries=0`）；金额严格用 `Decimal`/PG 事务账本，禁用 Trace/Redis 浮点替代；超额必须上抛 `TokenBudgetExceededError` / `TokenBudgetUnverifiableError`；小时/日维度桶后台通过 Advisory Lock 增量更新；激活执行域粘性门禁前须先排空 running Runs | [F01 额度治理](../../../../docs/projects/20260913-dearflow-agent/15-token-budget-governance.md) · [网关运维手册](../../../../docs/projects/20261118-gateway-budget-and-governance/backend-runbook.md) · [用量聚合](../../../../docs/projects/20261011-token-usage-dashboard/02-runtime-aggregation.md) · [看板验证](../../../../docs/projects/20261011-token-usage-dashboard/05-delivery-and-verification.md) |
| **准备重试与通用会话停止（Cancel）** | 修改 `run_control/`、Inbox 屏障、Cancel 报告或运行准备重试 | Provider 终败统一映射为安全 `RuntimeExecutionError`；`run_control/` 仅通过官方 `cancel-active` 与固定回执接口协作，严禁直写引擎 `runs`/`lease` 表 | [运行准备与重试](../../../../docs/projects/20261007-agent-production-capabilities/README.md) · [会话取消专项](../../../../docs/projects/20261007-agent-run-cancellation/README.md) |
| **会话标题辅助调用（F07）** | 调整标题自动提炼 | Runtime 不直写引擎 Thread 表、不将标题写入 Graph State/SSE、不计入 Agent Usage；仅随 `usage_only_config` 旁路受控调用 | [F07 标题专项](../../../../docs/projects/20261009-agent-thread-auto-title/README.md) |
