# Agent 设计与开发指南

> 适用范围：在本仓库 runtime-service 中新增或扩展 Agent。本文说明现有架构的使用方法，不新增权限或协议。
> 核对日期：2026-12-19。依据：当前 Graph 配置、组合根、`enterprise_office` 静态编译范式与测试源码；不代表本轮重新执行了全部运行验收。
> 配套：[开发规则](runtime-service-development-standard.md) · [案例与资料导航](runtime-service-reading-guide.md) · [运行与验证](runtime-service-onboarding-and-verification.md)。

## 1. 开发前先定义什么

在 Service README 或所属项目方案中回答以下问题，再选框架、工具和目录。单服务任务按根 AGENTS 判断是否需要轻量记录，不为每个 Agent 强制新建治理项目。

| 设计问题 | 必须明确的内容 |
|---|---|
| 业务目标 | Agent 为谁完成什么任务；哪些事情不做 |
| 输入与输出 | 聊天消息、附件或结构化输入；回复、文件或真实外部动作；失败如何表现 |
| 执行路径 | 由模型选择工具，还是由代码规定步骤/分支；哪里需要暂停和恢复 |
| 工具与副作用 | 每个工具读取/修改哪些资源；是否允许重试；结果未知时如何回查 |
| 权限与审批 | tenant/project/thread 范围，主/子角色工具集，哪些动作需要 HITL |
| 状态与资源 | 哪些进入 graph state，哪些放 Workspace；是否需要重启恢复/后台任务 |
| 平台能力 | 是否需要 Plan、附件、技能、子 Agent、调度、长期记忆；逐项选，不默认全开 |
| 验收 | 一个正常任务、一个拒绝/错误任务；有副作用时再补审批、恢复不重放和取消 |

例：只读“知识问答助手”先定义查询来源、项目权限、引用与无结果行为；不因为名称叫 Agent 就增加 shell、Workspace 写入、子 Agent 或专属 HTTP 服务。

## 2. 选择哪一种 Agent 与构图模式（静态图 vs Rebuild）

> **前置减法：先确认是否真要上 Agent**（详见 [企业级 Agent 架构设计第一性原理](../../../../docs/knowledge/enterprise-agent-architecture-first-principles-theory.md#3-架构克制什么时候死都别用-agent)）：
>
> | 任务特征 | 首选架构 | 禁止做法 |
> |---|---|---|
> | 规则明确、分支可枚举（鉴权、状态机、格式转换） | **纯确定性代码**（`if/else` / API） | 写 Prompt 让模型猜结果 |
> | 流程固定、仅部分环节需语义抽取或结构化决策 | **静态 `StateGraph` + 单步受控模型调用**（参考 `enterprise_office_assistant`） | 上自由循环 ReAct Agent 或每次请求 Rebuild |
> | 探索路径不可穷举、须看中间结果动态决策 | **单主控受控 Agent**（`create_agent` / `create_deep_agent`） | 无预算/防循环边界的 `while True` |
> | 多领域复杂任务且可拆独立子问题 | **主从编排 / DAG 并发**（`Orchestrator-Worker`） | 多个 Agent 平级自由群聊互发消息 |

### 2.1 按交互形态选 Agent（含单 Agent vs 多 Agent）

| 需求 | 起点与协同形态 | 优先参考 |
|---|---|---|
| 模型按问题自主调用少量业务工具（单轮/短会话） | **单 Agent**：`create_agent` | `reference_agent`、`platform_assistant` |
| 明确步骤、条件分支、审批/恢复点、高频客服或跨系统分诊 | **静态 `Typed StateGraph` + DAG 并发编排**（`Compile Once`，主控调度只读域/写审批） | `enterprise_office_assistant`（标准样板）、`workflow_demo` |
| 文件工作、按需 Skills、Docker 沙箱、动态 MCP 工具集、需拆解只读子调研 | **主从多 Agent**：`create_deep_agent` + 受限只读 Subagent（**按 Run 动态装配 Rebuild**） | `showcase_demo`、`dearflow_agent`、`eval_diagnosis` |
| 为现有图增加一种业务动作 | 先扩展该 Service 的工具/垂直域与装配 | 原图组合根及对应测试 |

> **单 Agent vs 多 Agent 的硬约束**：能用一个单 Loop Agent（`create_agent`）或一个静态 `StateGraph` 串起来的问题，绝不为了“显得高级”拆成多个 Agent；**确定要多 Agent 协作时，只允许「主从式（Orchestrator-Worker / DAG 并发）」或「显式状态移交（StateGraph 节点）」，严禁平级多 Agent 自由群聊互发消息**。不要仅为“以后可能复杂”采用 Deep Agent，也不要用 Prompt 模拟必须可靠执行的业务流程。官方概念见[资料导航](runtime-service-reading-guide.md#官方资料怎么查)。

### 2.2 按负载与定制性选构图模式：高频静态图 vs 动态 Rebuild

平台全部图均通过 `get_agent(config)` 暴露统一鉴权与观测入口，但**内部构图必须按场景区分**：

| 场景特征 | 推荐构图模式 | 参考实现 | 硬性前提与边界 |
|---|---|---|---|
| **高频短响应、拓扑固定、工具/域名稳定**（企业客服、标准工单、多域协同分诊、固定审批流） | **薄壳入口 `get_agent` + 内核静态单次编译（Compile Once）** | `enterprise_office/workflow.py` + `runtime/static_deps.py`（`STATIC_OFFICE_GRAPH` + `StaticRunDepsStore`） | **严禁去掉 `get_agent` 入口鉴权**（不可裸暴露纯无鉴权 LangGraph）；图结构只在模块导入时 `.compile()` 一次；HTTP/LLM 底层连接自动复用 `runtime/http_pool.py`；外部重资源（如远端 MCP）在执行节点按需懒加载 + 短 TTL 契约缓存，不在启动期全量阻塞 |
| **开放自主型任务、拓扑/工具 Schema/沙箱/Skills 随用户与会话实时变化** | **按 Run 动态装配（Rebuild）** | `dearflow_agent`、`showcase_demo` | 通过 `facts.scope.operation == "run-create"` 门禁确保非执行探测零外部 I/O；不缓存带着某用户专属凭据、沙箱挂载或连接实例的图 |

> **为什么企业客服/确定性协同场景不要每轮 Rebuild？**
> 在高频场景下，每次重新 `StateGraph.compile()`、同步握手远端 MCP、现建底层 HTTP/模型客户端以及按轮触发观测 SDK 同步查询，会把数百毫秒到数秒全浪费在初始化上。将**拓扑骨架、HTTP 传输连接池（`runtime/http_pool.py` 按 loop+origin 安全复用、禁用 Cookie 且不存密钥）、L0 锚点向量、模型/工具契约元数据**分别按明确边界复用，同时保留**每次请求的鉴权、Context 验签、`auth_token` 注入与 State 持久化**，才能兼具极速响应与多租户安全隔离。进一步架构克制四条生产红线见 [第一性原理：工程实现克制](../../../../docs/knowledge/enterprise-agent-architecture-first-principles-theory.md#32-工程实现克制四条生产红线)。

### 2.3 六大企业级支柱 Harness 装配速查（先看双形态，再写业务代码）

写新 Agent 前对照下表决定每一层怎么接（详细调用与 5 层缓存规则见 [公共组件与中间件使用手册](runtime-components-and-middlewares.md)）：

| 生产支柱 | Loop 图（`create_agent` / `create_deep_agent`）直接用 | 静态工作流（`Typed StateGraph`）直接调 |
|---|---|---|
| **1. 确定性控制与护栏** | `build_model_resilience_middlewares(...)`、`ExecutionBudgetMiddleware`、`LoopDetectionMiddleware`、`ToolTimeoutMiddleware` | `runtime/model_caller.py:ResilientModelCaller`（共享熔断+重试+Fallback+预算）、`SchemaAdapter`、DAG `asyncio.timeout`、确定性拓扑校验 |
| **2. 上下文工程与记忆** | `build_in_memory_context_head_middlewares` / `build_summarization_middlewares`、`ToolOutputPruningMiddleware`、`WorkingMemoryMiddleware` | `extract_working_memory` + `format_working_memory_anchor`、`inject_turn_context`、无磁盘滚动摘要、`measure_state_bytes`、Checkpointer `State` 持久化 |
| **3. 工具安全与权限边界** | `PiiRedactionMiddleware`、`HumanInTheLoopMiddleware`、服务端 `ResourceBinding` | `ResilientModelCaller` 内置 `redact_messages`、服务端注入上下文、高危写动作 `interrupt()` + `State` 幂等键、只读三段式可自愈报错 |
| **4. 5 层分层缓存** | `http_pool.py` + `turn_context.py`（KV 前缀） + `ReadOnlyToolCacheMiddleware` | `http_pool.py` + `STATIC_GRAPH`/`StaticRunDepsStore` + `inject_turn_context`（KV 前缀） + `InMemoryToolCacheStore`/MCP 120s TTL + `MLflow` 实验缓存 |
| **5. 可观测与延迟成本** | `StartupDiagnostics`、`with_langfuse_tracing`、`runtime/modes.py`（Flash/Pro） | 同左 + 节点级真实 `route_trace`（含模型降级与耗时）、L0 0ms 词表短路 + `flash`/`pro` 分级、`TRACING_PROVIDER` 单选 |

### 2.4 思考模式（Thinking / Reasoning）开启与关闭准则

是否开启推理思考（`thinking` / `reasoning_effort`）直接决定首字时间（TTFT）、总延迟和 Token 成本，开发与装配时必须按“**控制面与交付面分离**”的原则严格区分：

1. **必须关闭思考（`flash` / `standard`：`thinking={"type": "disabled"}` 或 `enable_thinking=False`）的场景**：
   - **全部控制面与结构化输出节点**：意图路由/分诊（`l1_classify`）、DAG 任务编排（`l2_plan`）、结构化冲突校验（`critic_audit`）、对话滚动摘要与标题/追问建议等。此类调用只需吐出受 Schema 约束的 JSON 或精简摘要，开启思考会带来数秒至二十余秒的无效延时；建议同时绑定 `response_format={"type": "json_object"}` 降低格式校验重试。
   - **高频低时延客服与确定性查询/建单主路径**：如 `enterprise_office_assistant` 默认 `execution_mode="flash"`，确保常规检索与单据办理秒级反馈。
2. **建议按需开启思考（`pro` / `ultra`，`thinking={"type": "enabled"}`）的场景**：
   - **开放式深度分析、跨文档综合推理、长程代码/架构排障**的最终生成阶段或自主 `deep_agent` 主循环。
   - **控制面与交付面隔离铁律**：即使前端切换为 `pro` / `ultra`，也只应开启**最终面客生成节点**的思考流（在根图 `namespace=[]` 实时吐出供前端 `ReasoningCollapse` 折叠展示），内部 `l1`/`l2`/`critic`/摘要节点仍应锁定 `flash`。
3. **跨协议与中转站适配验证**：
   - 走 `openai-compatible` 中转站（`ChatOpenAIWithReasoning`）的模型同样经由 `runtime/modes.py:apply_reasoning()` 控制 `extra_body`。接入新推理模型或新代理站前，必须发一次探测请求核对 `reasoning_tokens == 0`，确认关思考参数确实生效，而不是静默退回默认慢思考。

## 3. 当前模块架构

```text
Platform API：身份、项目策略、模型目录和受管调用
    ↓ 受信委托 / Context / 模型连接引用
GraphHarbor：Graph 加载、Thread / Run / checkpoint / Worker
    ↓ langgraph*.json 中的 graphs.<graph_id>.path
runtime_service/graphs/<graph_id>.py：稳定部署入口
    ↓ get_agent(config)
runtime_service/services/<service>/agent.py：业务组合根
    ├── runtime/：Context、身份/策略解析、模型连接、能力声明
    ├── middlewares/：授权执行、预算、恢复/错误、隐私等横切能力
    ├── tools/、workspace/、observability/：可复用的平台能力
    └── 本 Service 的 prompts / tools / schemas / workflow / subagents / skills
```

这不是一条必须按图中顺序调用每个模块的固定流水线；具体生命周期由所选组合根和测试约束。

| 模块 | 负责什么 | 新 Agent 不应放在这里的内容 |
|---|---|---|
| `graphs/` | 对外稳定的 Python 导出；按需接入现有调度/后台完成包装 | 业务工具实现、大型 Prompt、第二套构图逻辑 |
| `services/<service>/agent.py` | 身份/Context/模型解析，显式装配图、工具、middleware、资源及追踪 | 把所有业务操作、HTTP client 和数据处理揉进组合根 |
| `runtime/` | 不可变运行值、策略解析、受管模型连接、能力声明 | Service 专有业务流程、模型生成的授权 |
| `middlewares/` | 跨调用/跨工具的统一运行约束 | 某个工具独有的业务动作 |
| `tools/` | 多个 Agent 已复用的文档、图片、知识等工具 | 为一次使用提前抽象出的万能工具层 |
| `workspace/` | 线程资源、文件引用、执行位置与沙箱边界 | 通过任意宿主路径绕过当前线程绑定 |
| `observability/` | 统一追踪、诊断和用量 | 打印密钥、原始身份令牌或私有运行配置 |
| `http/`、`webapp.py` | Runtime 专属公共 HTTP 接口和应用生命周期 | 每新增 Agent 就再建一个 FastAPI 服务 |

**业务边界：** Platform API 管理策略与目录，Runtime 验证并执行；GraphHarbor 持有运行/恢复事实。业务 Agent 不重建用户管理、模型配置中心、Run 队列或 checkpoint 状态机。

## 4. 代码目录设计范式（按三档规模选，禁止过度建包）

不要一来就建齐十几个目录；按前面选定的架构形态套用下面三档之一，**按需新增，不预留空文件**：

```text
# 档位 A：轻量工具 Agent（create_agent，参考 reference_agent / platform_assistant）
services/<service_name>/
├── __init__.py
├── agent.py           # get_agent：组合根（鉴权、模型、presets 中间件切片、create_agent）
├── prompts.py         # 静态提示词（严禁读 env 或发网络请求）
├── tools.py           # 仅少量私有只读/业务工具
├── capabilities.py    # 声明工具目录，供 runtime/capabilities.py 聚合
└── README.md

# 档位 B：高频静态工作流 / Stage 2 纯静态 DAG（Typed StateGraph，参考 enterprise_office）
services/<service_name>/
├── __init__.py
├── agent.py           # get_agent：鉴权、ResilientModelCaller、MCP 懒加载，绑定 StaticRunDepsStore
├── workflow.py        # 模块级 STATIC_GRAPH = graph.compile(...)、节点编排、State 汇总与体积预警
├── schemas.py         # TypedDict Graph State（含工作记忆/摘要/幂等键）与 Pydantic 契约
├── router.py / planner.py / critic.py / dag_executor.py  # 路由、DAG 规划校验、并发执行、后置护栏
├── working_memory.py  # 领域实体正则锚点、KV Cache 安全的消息装配与无磁盘滚动摘要
├── domain_registry.py + domains/  # 垂直域工具表（多域超过 3 个工具模块时再拆目录）
└── capabilities.py + prompts.py + README.md

# 档位 B+：Stage 3 混合 DAG + 只读 Sub-Agent（生产级拆分范式，参考 enterprise_workflow_hybrid）
services/<service_name>/
├── __init__.py
├── agent.py             # get_agent：鉴权、ResilientModelCaller + base_model、MCP 懒加载，绑定 StaticRunDepsStore
├── workflow.py          # 模块级 STATIC_GRAPH = graph.compile(...)（仅装配图与依赖解析）
├── nodes.py             # 原子化图节点函数（每个节点 <= 40 行）
├── schemas.py           # TypedDict State + ExecutionPlan + SubAgentResult / SubAgentFact / ProposedWriteAction
├── router.py / planner.py / critic.py
├── dag_executor.py      # 直连与 Sub-Agent 混合拓扑波次并发调度
├── subagent_runner.py   # 在静态图波次内拉起有界只读 create_agent（透传 callbacks/tags，共享熔断/循环/裁剪/预算/缓存/PII）
├── hitl_parser.py + evidence.py + working_memory.py
├── backends/            # DomainBackend 仓储协议（Mock 与真实实现解耦）
├── domain_registry.py + domains/  # 区分 direct 域与 subagent 域（写工具统一外层注册执行）
├── mock_store/          # 线程隔离本地测试仓储
└── capabilities.py + prompts.py + README.md

# 档位 C：复杂自主长程 Agent（create_deep_agent，参考 dearflow_agent / showcase_demo）
services/<service_name>/
├── __init__.py
├── agent.py           # get_agent：按 run-create 装配 Sandbox/Skills/Subagents 与全套切片
├── backend.py         # 线程作用域 Workspace / Sandbox 适配
├── subagents.py       # 最小权限声明式只读子代理
├── working_memory.py  # 状态与摘要锚点适配
├── tools/             # 领域工具包（单一 tools.py 超过 ~300 行再拆包）
└── skills/            # 按需静态技能资产（必须同步纳入 pyproject.toml）

tests/services/<service_name>/   # 单元测试 + 组合校验 + 探测隔离 + 审批/幂等覆盖
```

- 正式业务 Service 放 `services/<service_name>/`；机制教学示例放 `services/demo/`。
- 入口遵循 `async def get_agent(config: RunnableConfig) -> Pregel`。保持 `graphs/<graph_id>.py` 只做稳定导出与通用包装（`scheduled` / `background_completion`），业务装配留在 Service 内。
- **文件职责红线**：
  - `prompts.py` 只放静态文本或纯渲染函数，绝不拼动态记忆或读环境变量；
  - `schemas.py` 放序列化契约与 `State`，绝不混入 HTTP 客户端或模型实例；
  - `workflow.py` 只写节点路由与编排，单节点超过 ~40 行拆出 `router.py`/`planner.py`/`critic.py`；
  - 业务工具先放本 Service；已有公共能力直接复用，**禁止 `services/<a/>` 直接导入 `services/<b/>` 的私有实现**（仅共享多图且剥离业务耦合后才按[公共组件手册](runtime-components-and-middlewares.md#13-何时复用何时包装何时新建)上移到公共层）。
- 目录与函数粒度的详细信号见[代码粒度规则](runtime-service-development-standard.md#新增代码粒度规范)。

## 5. 组合根必须理解的生命周期

先读 [reference_agent/agent.py](../../src/runtime_service/services/reference_agent/agent.py)（普通静态/池化参考）与 [enterprise_office/workflow.py](../../src/runtime_service/services/enterprise_office/workflow.py)（静态单次编译 `StateGraph` 标准参考），再按需要读 `dearflow_agent` / `showcase_demo`。

1. **区分探测与执行（`probe_only` / `operation != "run-create"`）。** 缺少 `langgraph_auth_user` 时必须通过 `runtime/custom_graph_protocol.py:probe_copy(STATIC_GRAPH)` 返回保留完整节点与 State 通道的静态图拷贝，节点入口在尝试执行时由 `StaticRunDepsStore.resolve()` 立即 `raise RuntimeAuthError("runtime.graph.probe_only")`；**禁止构建仅含 `prepare` 的残缺 Probe 假图**，否则 `langhost` 在无用户鉴权态读取 `/threads/{id}/state` 重建中断时找不到 `hitl_gate`/`clarify` 节点会丢弃全部活跃中断；`threads.read` / `assistants.read` 等非执行请求不得拉取远程 MCP 或初始化 Embedding。
2. **取得可信运行事实。** 使用现有身份/Context 解析与校验；不能从模型输入、客户端任意 configurable 或 Prompt 创建权限。
3. **静态图怎么传递请求级依赖与装配 Harness（标准范式）。**
   - 保持 `STATIC_GRAPH = graph.compile(...)` 在模块级只编译一次；
   - **严禁把模型实例、工具客户端、锁等不可序列化对象塞进 `RuntimeContext` 或持久化进 Checkpointer**：`RuntimeContext` 受 `context_hash` 签名保护且只承载纯参数；
   - **严禁为了蹭 `AgentMiddleware` 在 `StateGraph` 末尾硬套一个 `tools=[]` 的空壳 `create_agent`**：这会让前序分类/规划/Critic 节点全部裸奔；静态图统一在 `get_agent` 创建 `runtime/model_caller.py:ResilientModelCaller`（内置 `ModelCircuitBreaker` + 重试 + Fallback + `redact_messages` PII 脱敏 + `RunBudget` 超时），供全部推理节点统一调用；
   - **正确递送活体依赖（多租户平台标准）**：在 `get_agent(config)` 完成全部零信任鉴权、预算检查与 `fetch_model_bundle`（提前 fail-closed），将请求级活体依赖（`registry`、`router`、`ResilientModelCaller`、`cache_store`、`tool_context`、`access_policy`、`run_budget`）封装后交给公共 `runtime/static_deps.py:StaticRunDepsStore`（有界 LRU + TTL + `RLock`），仅通过 `store.bind(STATIC_GRAPH, deps)` 把短随机字符串 Key 挂到 `graph.copy(...)` 上，并在导出对外 `configurable` 前剥离该内部 Key；
   - **什么时候可以不用 `StaticRunDepsStore`？** 仅当系统是单租户且全局模型/工具从启动环境变量固定不变时，才能直接在模块级绑定全局实例；多租户平台仍以“`get_agent` 组合根 + `StaticRunDepsStore`”为准；
   - 幂等键、工作记忆实体锚点、滚动摘要与中断上下文等**业务运行状态必须放进 `State`（随 Checkpointer 按 `thread_id` 持久化）**，严禁保存在工厂闭包局部变量里。
4. **高频场景启动与观测防抖规则。**
   - L0 快速路由优先执行精确词表 `0ms` 短路，向量锚点启用进程内缓存 + 磁盘持久化（大批量初始化放宽超时），严禁与 L1 上下文直答（`L1_direct`）混用固定欢迎语；
   - 外部远端 MCP 工具在固定拓扑图内优先采用“执行节点按需懒加载 + 带作用域校验与自愈驱逐的短 TTL 元数据缓存”，绝不缓存 `auth_token` 鉴权结果；
   - 注意 `graphharbor worker` 独立队列进程不执行 `webapp.py` lifespan：观测客户端（如 MLflow/Langfuse）避免每次构建 Callback 时对已知 `project_id` 重复执行同步网络 `set_experiment()`，按环境单开对应 `TRACING_PROVIDER` 避免无谓双开开销。
5. **按实际角色装配能力。** 工具实例、声明名称、执行授权、Plan 白名单、子角色能力保持一致；声明工具存在不等于授予用户权限。知识域同时区分“语义正文检索（RAG）”与“目录列举/统计（list/stats）”工具。
6. **返回图并接统一追踪。** 私有运行信息保持私有，真实身份元数据从受信事实获取；不把凭据写回图状态。

不要把“静态图单次编译”理解为可以跨用户缓存带着某租户模型凭据或授权状态的执行快照：**静态复用的是图拓扑与只读结构元数据，身份鉴权、凭据绑定与策略校验仍必须每轮执行。**

Workflow 教学例的 `workflow.py:build_graph()` 目前仍显式使用 `InMemorySaver()`，内层 `checkpointer=True`；这是需要识别的案例限制，不是生产持久化的推荐方式。新生产 Workflow 不应照搬这个本地 saver；必须核对底座生命周期并验证跨进程恢复，不能因图已注册就宣称持久化已通过。

Middleware 的顺序影响 before/after/wrap 行为。先定位现有装配测试，例如 [reference 顺序测试](../../tests/services/reference_agent/test_middleware_order.py)，再有针对性地调整；不要按名称随意排序，也不要给所有 Agent 机械复制同一个列表。

## 6. Capability-Driven 零硬编码接入规范

**严禁跨端散弹枪式硬编码**：平台所有生产图的布尔/枚举能力（`plan_mode`、`message_queue`、`model_resilience`、`sync_durability`、`execution_modes`、`default_execution_mode`、`evaluable`、`workspace` 等）以 `apps/runtime-service/src/runtime_service/runtime/capabilities.py` 为**唯一事实源**。**严令禁止**在 `platform-api` 或 `platform-web` 新增任何业务 `graph_id` 白名单、判断分支或能力常量（两服务统一经由 `GET /internal/capabilities/graphs/{graph_id}` 与 `GET /api/graphs/{graph_id}/capabilities` 动态读取驱动）。

新增正式生产图只需完成 **4 步注册 + 3 项守门验证**：

1. **`services/<name>/capabilities.py`**：导出本服务工具清单元组（只读/Sub-Agent 入口/写工具）。
2. **`runtime/capabilities.py`**：在单一事实源补全新图的全部能力矩阵并纳入 `REGISTERED_GRAPH_TOOLS` 映射表（`tool_catalog()` 自动遍历该映射，不再手写分支枚举）。
3. **`graphs/<graph_id>.py` + `langgraph.json`**：暴露薄代理入口 `get_agent`（无 `langgraph_auth_user` 时返回静态零 I/O `probe` 图）并注册进部署清单；若服务包内含数据夹具目录，同步声明进 `pyproject.toml`。
4. **边界与基线同步**：在 `tests/test_architecture_boundaries.py` 的 `ALLOWED_SHARED_SERVICE_IMPORTS["runtime/capabilities.py"]` 放行该服务 `capabilities.py`，在 `test_all_production_probe_graphs_compile` 补充探针验证，并更新 [test_r0_baseline.py](../../tests/test_r0_baseline.py) 正式图清单。

**必跑守门测试（不得使用 `-k` 跳过）**：
- `cd "apps/runtime-service" && uv run --frozen pytest -q "tests/test_r0_baseline.py" "tests/test_architecture_boundaries.py" "tests/runtime/test_tool_governance.py"`（含 `test_deployed_registry_matches_display_declarations` 与 `test_every_deployed_graph_declares_complete_capabilities`）
- `cd "apps/platform-api" && uv run --frozen pytest -q "tests/test_capability_driven_gateway.py" "tests/test_agent_model_resilience.py" "tests/test_plan_mode_gateway.py"`
- `cd "apps/platform-web" && pnpm exec vitest run "src/modules/chat/composables/useChatRunConfig.spec.ts" "src/modules/chat/composables/useChatSession.spec.ts" "src/services/threads/workspace.service.spec.ts" && pnpm exec vue-tsc --noEmit`

| 需要的能力 | 额外检查什么 |
|---|---|
| Plan Mode | `runtime/capabilities.py:graph_capabilities(graph_id)["plan_mode"]`、Runtime `runtime/planning.py:PLAN_GRAPHS`、只读工具实例和审批恢复（`platform-api` 与 `platform-web` 不另设硬编码白名单） |
| 定时或后台完成接续 | 查看 DearFlow/Showcase 的 graphs 包装及 `runtime/scheduled.py`、`runtime/background_completion.py`；不要对所有新图无条件添加包装 |
| 文件、附件、执行 | 公共 Workspace、FileRef、资源注册与清理；构图探测不初始化资源；local 与 Docker/remote 验证边界不同 |
| 上下文治理/子 Agent | 当前 schema、摘要/输出预算、父子状态隔离和角色权限；不能只打开开关就宣称支持 |
| 共享 Skills | 安装包资源与当前技能装配；检查 `pyproject.toml` package-data，不能只在源码目录里能读到 |
| 平台可用 | 目录发现、项目授权、实际运行与所声明 UI 能力；只修改 JSON 不代表已完整接入 |

## 7. 工具、Skills、子 Agent 和流程的规则

| 对象 | 设计与开发要求 |
|---|---|
| 业务 Tool | 一个清楚的业务动作，明确参数/schema、权限范围和副作用；敏感运行信息由受信链路注入，不让模型填写凭据或租户授权 |
| 只读与写工具 | 同时控制模型可见性和实际执行；重试只用于已确认安全的操作；外部写入结果未知时不盲目重放 |
| Skills | 按需读取的任务知识/资源，不是执行权限；不能因为加载了 Skill 就自动获得 shell、网络或写权限 |
| Subagent | 明确任务、输入、输出、工具集和预算；使用父图审查过的最小角色，不默认继承所有主图能力或无限递归 |
| Workflow | 明确 State、节点输入输出、边和恢复点；HITL 沿现有 interrupt/resume；副作用需考虑重放，不另建审批状态机 |
| Backend/Workspace | 状态文件与真实持久文件的边界写清；不把 StateBackend 演示当作生产沙箱/多租户隔离证明 |

最重要的约束：

- 身份、Context 哈希、租户/项目/线程、工具策略在执行边界校验；审批不替代授权。
- 取消和中断保持控制流，未知缺陷不能伪装成成功；不要用兜底 `except Exception` 吞掉所有情况。
- 文件和命令执行使用现有资源边界；Docker/remote 失败不能回退宿主 shell。local 仅限受信开发，不提供生产 shell 隔离。
- 输出、调用和耗时有明确边界；公共工具已有外置/截断能力时复用，不把完整大文件反复塞入上下文。
- 不自建 Agent 循环、工具 Registry、Run 状态机或通用 Agent Builder；写新公共组件或装配中间件前先查阅[公共组件与中间件使用手册](runtime-components-and-middlewares.md)，并通过 [架构边界测试](../../tests/test_architecture_boundaries.py) 校验单向依赖。
- 详细规则见[现行开发规范](runtime-service-development-standard.md)。安全/权限/契约描述与实现不一致时记录差异，交由人工判断，不能自行降低校验。

## 8. 按什么顺序看案例

1. 普通工具 Agent：`reference_agent` 当前 `agent.py` → 私有工具 → 对应 Service 测试。
2. 高频客服 / 固定拓扑协同：`enterprise_office` 的 `workflow.py`（`STATIC_OFFICE_GRAPH` + `StaticRunDepsStore`）→ `router.py` → `agent.py` → `tests/services/enterprise_office/`；最小同步机制入门另可先看 `workflow_demo`。
3. 需要文件/Skills/委派：先看 `deep_agent_demo` 或 `backend_demo` 的机制，再看 `showcase_demo` 的实际资源与权限装配。
4. 需要更复杂动态全能力：`dearflow_agent` 组合根、工具及测试（不整包复制记忆/媒体/调研能力）。

完整路径与限制见[案例选择表](runtime-service-reading-guide.md#案例选择表)。特别注意：小 Demo 的 fake/进程内资源只证明机制；案例 README 中的旧版本、旧 Context 字段和旧部署描述不作为新 Agent 的契约。

## 9. 怎样验证和交付

先做当前 Service 的确定性单元/组合验证，再按引入的边界补真实资源验证。命令和环境要求见[运行与验证](runtime-service-onboarding-and-verification.md)。

交付前逐项说明：

- [ ] Service 用途、输入输出、目录职责、选型理由和不支持范围已写清。
- [ ] Graph 注册、工具目录、能力声明、包内资源和实际装配一致。
- [ ] 正常任务可完成；非法输入、越权、失败和空结果有明确结果。
- [ ] schema 探测不触发外部副作用，也不能执行真实任务。
- [ ] 自定义 `StateGraph` 已接入 `runtime/custom_graph_protocol.py`（全拓扑 `probe_copy`、内部调用 `with_internal_llm_tags`、工具证据配对投影、`build_reply_ai_message` 保留思考、`build_hitl_interrupt_payload`/`build_clarification_interrupt_payload` 标准载荷及子代理 `emit_subagent_progress`）。
- [ ] 有审批时覆盖批准/拒绝/resume；有写操作时检查恢复不重复执行。
- [ ] 子角色不能获得未声明权限；取消、预算或隐私失败不会被成功包装。
- [ ] 使用 Workspace/数据库/外部 MCP 时补对应真实集成证据；需要平台使用时跑完整受管调用链。
- [ ] 记录实际命令、环境、通过/失败/跳过与未验证边界。fake 成功、skip 或服务健康不能冒充真实业务验收。

在关联 Worktree 开发时，先读根级[资源隔离规范](../../../../docs/standards/worktree-development.md)，只使用本环境依赖、地址和资源。本文不授权创建生产资源、迁移生产数据或发布。
