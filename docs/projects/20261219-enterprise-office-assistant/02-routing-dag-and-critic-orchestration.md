# 专题 02：L0/L1/L2 级联路由、DAG 拓扑并发与 Critic 校验引擎

> **当前状态：** 已完成（done · 4/4 已完成）
> **所属阶段：** Phase 0（核心编排与护栏内核）
> **验收归属：** 阶段验证已在当前仓库通过确定性假模型与工具桩跑通 L0/L1/L2 路由、拓扑波次并发、Critic 三重校验、澄清中断与 HITL `approve`/`edit`/`reject` 三态及幂等重放；真实大模型与前端全链路联调归入 [专题 05](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与模块目标

本专题负责落地 [agent-routing-and-intent-engineering-design.md](../../knowledge/agent-routing-and-intent-engineering-design.md) 中的核心编排思想，与 LangGraph `StateGraph`、PostgreSQL Checkpointer 和平台原生 `interrupt()` HITL 协议深度整合，解决三大工程问题：

1. **避免单一 ReAct 串行瞎撞**：用 L0（极速锚点）→ L1（Flash 结构化分诊）→ L2（Pro 输出 `ExecutionPlan` DAG）分层分流，无依赖只读任务并发执行。
2. **杜绝“靠 Prompt 祈祷不瞎编”**：在输出汇总前嵌入确定性 + 轻语义 **Critic 校验节点**，硬代码拦截空制度证据，主动触发低置信度信息澄清，并显式标出跨系统事实矛盾。
3. **写动作集中收口审批、恢复不重放**：写操作在 DAG 阶段只攒批不落地，统一进入原生 `interrupt()` 审批卡片，批准后再带幂等键真实写入。

---

## 2. 详细模块与数据契约设计

### 2.1 状态契约（`EnterpriseOfficeState`）

在 `schemas.py` 中定义继承或兼容 `WorkingMemory` 体系的 LangGraph `TypedDict` 状态，注意 **Checkpointer 体积控制**：

| 状态字段 | 类型 | 用途与生命周期边界 |
|---|---|---|
| `messages` | `list[AnyMessage]` | 标准对话消息流 |
| `working_memory` | `dict[str, Any]` | `WorkingMemoryMiddleware` 维护的办公目标与实体锚点 |
| `route_trace` | `dict[str, Any]` | 记录本次经过的路由层级（`L0`/`L1`/`L2`）、命中域与降级标记（仅存摘要元数据，不存大向量） |
| `execution_plan` | `dict[str, Any] \| None` | L2 生成的 `ExecutionPlan` JSON |
| `dag_results` | `dict[str, Any]` | 各 `task_id` 只读执行结果摘要（受单条截断保护） |
| `pending_writes` | `list[dict[str, Any]]` | DAG 暂存的待审批写操作清单 |
| `critic_report` | `dict[str, Any] \| None` | Critic 校验结论（`status`、`kb_grounded`、`missing_fields`、`conflicts`） |
| `hitl_outcomes` | `list[dict[str, Any]]` | 人工审批结果与幂等落库回执 |

### 2.2 L0 `SemanticRouter`（`router.py`）

- **本地轻量模型部署原则（进程外独立 Sidecar，不污染 `runtime-service`）**：
  - 不往 `runtime-service/pyproject.toml` 塞 `torch`、`sentence-transformers` 或 `onnxruntime`，避免 API 与 Worker 双进程翻倍吃内存。
  - 在本地/独立端口运行超轻量推理服务（推荐 **`BAAI/bge-small-zh-v1.5`** ONNX INT8 `fastembed`/`infinity-emb` 容器，约 ~30 MB 磁盘 / ~150–220 MB RSS，CPU 单句 ~5–15ms；或本地 Ollama 跑同级别小模型，**严禁在 4GB 主机上部署 `bge-m3` 等 560M 级模型**），统一暴露标准 OpenAI-compatible `POST /v1/embeddings`。
  - 环境变量（均为可选，未配置时零报错降级）：
    - `OFFICE_L0_EMBEDDING_BASE_URL`、`OFFICE_L0_EMBEDDING_API_KEY`、`OFFICE_L0_EMBEDDING_MODEL`（默认空，可指向本地独立轻量 Embedding 服务或远端兼容端点）；
    - `OFFICE_L0_EMBEDDING_TIMEOUT_SECONDS`（默认 `2.0`，超时即切降级）；
    - `OFFICE_L0_CACHE_DIR`（可选本地锚点矩阵缓存路径）。
- **准入硬规则**：
  - 仅当 `len(query.strip()) <= 25` 时才执行 L0 匹配；长难句或包含连词的复合指令直接返回 `None` 进入 L1，杜绝误截断。
  - **两级降级实现**：
    1. 若配置了 Embedding 服务：启动/首次调用加载预计算的 8 域锚点归一化矩阵（~160 条 × 512 维，`float32` 约 ~320 KB），仅对当前短句发起 1 次单条嵌入请求后做内存矩阵点积；**最高分 `>= 0.90` 时命中对应高频确定性路径**。
    2. 若未配置 Embedding、服务未启动或超时报错：自动降级为纯 Python **中文单字 + Bigram TF-IDF 余弦相似度**（同样卡 `>= 0.90` 高阈值，且仅针对高把握单域/寒暄短句），低于阈值一律透传 L1。

### 2.3 L1 Flash 评估层（`router.py`）

- 调用 `flash_model` + `SchemaAdapter(L1Decision)`（失败最多修复 2 次，兜底自动升级 L2）：
- **`L1Decision` 字段契约**：
  ```python
  class L1Decision(BaseModel):
      is_multi_intent: bool
      needs_deep_reasoning: bool
      target_domain: OfficeDomain | None
      tool_name: str | None
      semantic_query: str = ""
      keywords: list[str] = Field(default_factory=list, max_length=8)
      require_kb_grounding: bool = False
      direct_reply_allowed: bool = False
  ```
- **升级条件**：只要 `is_multi_intent` 或 `needs_deep_reasoning` 为 `True`，或 `target_domain is None`，或目标域操作属于高危写操作（需要更严谨前置查证与参数校验），**无条件升级 Stage 3（L2 Pro Planner）**。

### 2.4 L2 Pro Planner 与 DAG 并发执行器（`planner.py` + `dag_executor.py`）

- **`ExecutionPlan` 与 `TaskNode` 契约**：
  ```python
  class TaskNode(BaseModel):
      task_id: str = Field(pattern=r"^t[0-9]{1,2}$")
      domain: OfficeDomain
      tool_name: str
      action_kind: Literal["read", "write"]
      args: dict[str, Any] = Field(default_factory=dict)
      semantic_query: str = ""
      keywords: list[str] = Field(default_factory=list, max_length=6)
      depends_on: list[str] = Field(default_factory=list)
      rationale: str = Field(max_length=200)

  class ExecutionPlan(BaseModel):
      tasks: list[TaskNode] = Field(min_length=1, max_length=12)
      require_kb_grounding: bool
      summary_goal: str = Field(max_length=300)
  ```
- **静态拓扑校验**：生成后立即检查：
  1. `tool_name` 是否合法存在于对应 `domain` 注册表（防幻觉编造工具名）；
  2. `depends_on` 是否全部引用存在的 `task_id` 且无环（Kahn / 拓扑环路检测，发现环路自动经 `SchemaAdapter` 纠正 1 次或降级报错）。
- **并发执行与变量绑定**：
  - `dag_executor.py` 按轮挑选前置依赖已全部完成的节点；
  - 本批内的 `read` 节点通过 `asyncio.gather` + `asyncio.Semaphore(4)` 并发调度各域执行器（若工具带有读缓存与超时保护，自动生效）；
  - 若 `write` 节点参数引用了前置只读节点的输出字段（支持受限模板占位或由参数补全小步骤从 `dag_results` 提取真实 `email` / `task_id` / `approver`），填充后暂存进 `pending_writes`，**不在本阶段写库**。

### 2.5 Critic 校验节点（`critic.py`）

位于 DAG 执行完成后、HITL 门禁与最终答复之前，输出 `CriticReport`：

1. **规则 1 · 空证据与异常硬拦截（纯代码确定性）**：
   - 若 `require_kb_grounding=True`，检查执行结果中 `knowledge`（LightRAG `mcp_query_project_knowledge` 与可选 `mcp_query_knowledge_graph`）是否实际执行且返回有效非空证据（`status == "ok"` 且 `len(sources) > 0`）。
   - 若未调用、返回 `no_hit`、`sources` 为空、知识库未绑定、或 LightRAG MCP 抛出检索错误（待 LightRAG 停止把 `aquery_data` 异常吞成 `no_hit` 后显式区分 `retrieval_failed` 与 `no_hit`）：设置 `kb_blocked = True`，**严禁最终生成节点凭模型记忆编造制度**，直接返回规范拒答/服务暂不可用提示与人工核实建议（若同时存在已查到的非制度事实，仅如实展示已查到的事实并标明“制度依据未能核实”）。
   - **知识工具调用模式收敛（防缓存击穿与过载）**：L1 单域明确条款查 `mcp_query_project_knowledge` 时代码层注入 `mode="naive"`；L2 复杂跨域规则推理注入 `mode="mix"`，并按需联动 `mcp_query_knowledge_graph(depth<=2, max_nodes<=30)`；且编排层禁止由模型自行填充 `history_messages` 字段，确保 `ReadOnlyToolCacheMiddleware` 命中率不被破坏。
2. **规则 2 · 缺失关键参数 / 重名消歧（低置信度 A）**：
   - 检查 `dag_results` 中的澄清信号（如 `hr_admin.lookup_employee` 命中多人重名）或 `pending_writes` 必填字段缺失；
   - 若命中，构造结构化澄清请求并触发原生 `interrupt()` 暂停，等用户补充精确人选或字段后再重新补全写参数。
3. **规则 3 · 跨系统事实冲突检测（低置信度 B）**：
   - 当本轮命中 `>= 2` 个域（如 `meeting` + `project`，或 `data` + `project`）时，调用一次轻量化结构化比对（结合确定性状态差异提示 + `SchemaAdapter(ConflictCheckResult)`），检查是否存在时间/进度/金额/责任人矛盾；
   - 若检测到冲突，将冲突摘要、双方来源引用（如 `meeting: M-20261212` vs `project: TASK-Q4-01`）写入 `critic_report.conflicts`，供后续最终答复和 HITL 审批卡片高亮展示。

### 2.6 原生 HITL 批次审批门禁（`workflow.py`）

严格对齐平台前端已验收的 `interrupt()` 数据结构（参考 `workflow_demo/workflow.py`）：
- 当 `pending_writes` 非空且当前线程 `access_policy != "full_access"` 时：
  - 将待执行的写动作（如更新项目任务、提交审批单、发送邮件）打包为标准 `action_requests` + `review_configs`（允许 `["approve", "edit", "reject"]`），并在提示 `message` 中附带 **前置已查明事实摘要** 与 **Critic 发现的冲突警示**；
  - 调用 LangGraph `interrupt(...)` 挂起；
  - 恢复后解析 `decision["decisions"]`：
    - `approve`：按每个动作的确定性 `idempotency_key = sha256(f"{thread_id}:{plan_hash}:{task_id}")` 调用写工具真实落库；
    - `edit`：校验用户修改后的参数合法性后幂等落库；
    - `reject`：记录拒绝原因，不触发任何数据库写入，并在最终回复中如实说明哪些操作已取消。

---

## 3. 任务清单

### Task 2.1：定义编排核心 Schema 与 `StateGraph` 骨架

建立 `schemas.py` 与 `workflow.py` 骨架节点及条件边，打通 Checkpoint 持久化兼容性（禁止把大型对象塞进 State）。

**状态：** 已完成（done）。
**完成标准：** `StateGraph` 可编译并完成基础状态流转；单轮状态序列化大小可控。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/schemas.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py`

- [x] 定义 `OfficeDomain`、`L1Decision`、`TaskNode`、`ExecutionPlan`、`CriticReport`、`EnterpriseOfficeState`
- [x] 在 `workflow.py` 搭建 9 节点编排图（`prepare` -> `l0_route` -> `l1_classify` -> `l2_plan` -> `dag_execute` -> `critic_audit` -> `clarify`/`hitl_gate` -> `synthesize`）与条件路由边

**开发与验证进度：** 已实施并完成校验。`schemas.py` 定义全部 8 个垂直域枚举 `ALL_OFFICE_DOMAINS` 与路由/DAG/Critic/HITL/State 数据结构；`workflow.py` 中的 `build_office_graph` 按 GraphHarbor 规范以 `name="enterprise_office_assistant"` 编译（不内置自定义 checkpointer），由单元测试挂载 `InMemorySaver()` 验证基础流转与状态序列化；在 `test_agent_wiring.py`、`test_routing_and_planner.py`、`test_hitl_and_idempotency.py` 中验证通过（整体回归 `60 passed`）。
**下一步：** 已归档收口。

---

### Task 2.2：实现 L0 可降级路由与 L1/L2 结构化规划器

实现 `router.py`（L0 `/v1/embeddings` + 锚点缓存 + Bigram TF-IDF 降级 + L1 Flash `SchemaAdapter`）与 `planner.py`（L2 Pro `ExecutionPlan` + 环路/白名单静态校验）。

**状态：** 已完成（done）。
**完成标准：** 覆盖“无配置降级”“超时降级”“短句高阈值命中”“长句跳过 L0”“L1 单意图直达 vs 升级”“L2 循环依赖/非法工具名拦截”全套单测。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domain_registry.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/router.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/planner.py`
- `apps/runtime-service/tests/services/enterprise_office/test_routing_and_planner.py`

- [x] 实现可降级 L0 `SemanticRouter`（OpenAI 兼容 `/v1/embeddings` + 磁盘缓存 + 中文 Unigram/Bigram TF-IDF 自动降级）与 `DomainRegistry` 注册表接口
- [x] 实现 L1 Flash 分类器与升级策略（复用 `SchemaAdapter` 自动修复结构化输出，并由 `should_escalate_to_l2` 校验跨域/读写条件）
- [x] 实现 L2 Pro `ExecutionPlan` 生成与静态拓扑/白名单校验（`validate_execution_plan` 校验唯一 `task_id`、域/工具白名单、`action_kind` 防伪造及 Kahn 拓扑无环性）
- [x] 补齐确定性单元测试

**开发与验证进度：** 已实施并完成校验。`test_routing_and_planner.py` 覆盖无配置降级、远程 `/v1/embeddings` 超时降级、短句（`<= 25` 字且相似度 `>= 0.90`）直达、`> 25` 字长句跳过 L0、L1 单意图直达与升级判定、以及 L2 循环依赖/非法工具名/`action_kind` 越权拦截。
**下一步：** 已归档收口。

---

### Task 2.3：实现 DAG 拓扑并发执行器与 Critic 校验引擎

实现分层异步并发调度与写动作暂存，落实空证据硬拦截、缺参/消歧信号识别与跨系统冲突比对。

**状态：** 已完成（done）。
**完成标准：** 无依赖只读任务真实并发耗时低于串行总和；`require_kb_grounding=True` 且无证据时硬阻断；多域事实冲突被精准提取并写入 `critic_report`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/dag_executor.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/critic.py`
- `apps/runtime-service/tests/services/enterprise_office/test_dag_and_critic.py`

- [x] 实现 `dag_executor.py` 拓扑波次并发调度（`asyncio.gather` + `asyncio.Semaphore`）、复⽤ `InMemoryToolCacheStore`、知识域强制 `mode` 约束与写动作参数回填暂存（含 `idempotency_key`）
- [x] 实现 `critic.py` 空证据硬拦截（`kb_blocked`）、缺失信息/歧义探测（`needs_clarification`）与跨系统冲突校验（确定性启发式 + 轻量模型 `ConflictCheckResult`）
- [x] 编写并发拓扑、死锁/环路防护、空证据拒答与冲突检测单元测试

**开发与验证进度：** 已实施并完成校验。`test_dag_and_critic.py` 验证 2 个无依赖耗时 0.08s 的只读任务并发执行总耗时 `< 0.14s`（显著低于串行 0.16s）、`InMemoryToolCacheStore` 命中复用、占位符 `{{t1.field}}` 跨波次解析、`kb_blocked` 硬拦截空证据/失败响应、以及跨系统冲突检测写入 `critic_report`。
**下一步：** 已归档收口。

---

### Task 2.4：实现原生 HITL 审批门禁、澄清中断与幂等恢复流

打通低置信度 A 的澄清 `interrupt()`、Stage 6 写动作批次审批 `interrupt()`，以及在 `access_policy` 约束下审批通过/编辑/拒绝与恢复重放不重复写库验证。

**状态：** 已完成（done）。
**完成标准：** `approve`/`edit`/`reject` 三路径及中断后重放恢复均正确；`access_policy="full_access"` 边界行为明确；与前端 `platform-web` HITL 载荷契约 100% 对齐。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py`
- `apps/runtime-service/tests/services/enterprise_office/test_hitl_and_idempotency.py`
- `apps/runtime-service/tests/services/enterprise_office/test_agent_wiring.py`

- [x] 实现低置信度 A 澄清 `interrupt()` 与参数回填重入
- [x] 实现 Stage 6 批次 HITL 载荷构造与 `approve`/`edit`/`reject` 决策解析执行（对齐 `workflow_demo.py` 与 `platform-web` 契约）
- [x] 编写中断、修改参数、拒绝与幂等重放测试（并在 `agent.py` 完成真实装配链路联调）

**开发与验证进度：** 已实施并完成校验。`test_hitl_and_idempotency.py` 验证了信息不足触发澄清中断及补充后自动完成执行、`approve` 真实落库一次且同一 `idempotency_key` 恢复重放不重复调用写工具、`edit` 改写参数后按新参数执行、`reject` 拒绝后不调用写工具且进入汇总说明、以及 `access_policy="full_access"` 自动放行（未触发人工审批；仍保留 L2 静态白名单校验）。
**下一步：** 启动 [专题 03](03-mock-store-and-core-domains.md)，落地 Mock SQLite 持久化底座、6 份示范制度文本与 6 大核心办公域工具。

---

## 4. 阶段验证记录（Phase Verification）

### Phase 0（专题 02）定向自动化回归（2026-12-19）

**执行命令：**
```bash
apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/services/enterprise_office apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py apps/runtime-service/tests/tools/test_knowledge_result.py
```

**观测结果：** `60 passed, 6 warnings in 8.41s`（exit code 0，无跳过、无放宽断言）。

**覆盖范围与边界：**
- **已验证：**
  - 编排骨架编译与组合根装配（`test_agent_wiring.py`）
  - L0 本地/远程 `/v1/embeddings` 缓存与 TF-IDF 降级、长度/阈值守卫、L1 Flash `SchemaAdapter` 修复与升级规则、L2 Pro `ExecutionPlan` 环路与工具/动作类型防越权校验（`test_routing_and_planner.py`）
  - DAG 波次异步并发调度、共享 `InMemoryToolCacheStore` 缓存、知识域 `mode` 约束与参数剥离、Critic 空证据硬拦截/缺参识别/跨系统冲突比对（`test_dag_and_critic.py`）
  - 低置信度 A 澄清中断重入、Stage 6 HITL `approve`/`edit`/`reject` 三路径、`idempotency_key` 重放幂等与 `access_policy="full_access"` 放行（`test_hitl_and_idempotency.py`）
  - R0 基线、AST 服务架构边界与 `knowledge` 工具裁剪回归（`test_r0_baseline.py`、`test_architecture_boundaries.py`、`test_knowledge_result.py`）
- **未覆盖（留待后续专题）：**
  - 使用了确定性假模型（fake runnable）与内存工具桩，未使用真实 LLM API 或独立 Embedding 服务实例；真实模型联调、浏览器 HITL 卡片渲染与整体验收归入 [专题 05](05-final-acceptance-and-rollout.md)。
  - 8 个业务域真实业务工具与 SQLite Mock DB 将在 [专题 03](03-mock-store-and-core-domains.md) 与 [专题 04](04-remaining-domains-and-polish.md) 实现。
