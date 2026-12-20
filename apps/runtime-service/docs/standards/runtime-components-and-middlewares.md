# Runtime Service 公共组件与中间件使用手册

> **定位：** 面向所有在 `apps/runtime-service` 中开发新 Agent、扩展现有图或新增公共能力的开发者。
> **核心目标：** 让公共能力“一眼查得到、按切片直接接、边界有人守”，避免在不同 `services/<agent>/` 中重复造轮子或破坏分层。

---

## 1. 架构分层与依赖铁律

`runtime-service` 将可复用底座能力放在公共层，具体业务 Agent 放在 `services/`。**公共层只依赖下层公共模块，禁止反向导入具体业务服务。**

### 1.1 目录归属规则

| 层级 | 路径 | 放什么 | 谁负责维护 |
|---|---|---|---|
| **公共运行时契约层** | `src/runtime_service/runtime/` | 请求上下文、Auth、Model 解析与容灾调用、`http_pool.py`、`static_deps.py`、`model_caller.py`、`modes.py`、`capabilities.py`、`sandbox_profiles.py`、`run_budget.py`、`pii.py` | Runtime 底座 |
| **公共中间件层** | `src/runtime_service/middlewares/` | 跨 2 个及以上图复用的横切护栏、缓存、上下文压缩与 `presets.py` 装配切片 | Runtime 底座 |
| **公共工具/工作区/观测** | `src/runtime_service/{tools,workspace,sandbox_node,observability}/` | 只读公共工具、沙箱执行端、启动审计与体积/用量观测 | Runtime 底座 |
| **业务服务私有层** | `src/runtime_service/services/<agent_name>/` | 单图专用的 `agent.py`、Prompts、Schemas、私有 Tools、私有中间件（如 `dearflow_agent/working_memory.py`） | 各 Agent 负责人 |

### 1.2 自动化边界守门

仓库已通过 [test_architecture_boundaries.py](../../tests/test_architecture_boundaries.py) 对以下公共层做 **AST 静态导入检查**：
- `SHARED_LAYERS`（`runtime`、`middlewares`、`tools`、`workspace`、`sandbox_node`、`observability`、`auth`、`background_tasks`、`db`、`gateway_budget`、`messaging`、`run_control`、`run_completion`、`utils`）**严禁** import 任意 `runtime_service.services.*` 模块（除 `runtime/capabilities.py` 聚合注册各图声明工具的显式白名单外）。
- 不同 `services/<agent_a>/` 之间**严禁**互相直接导入私有实现。

### 1.3 何时复用，何时包装，何时新建？

遇到新需求时按以下三阶判定，禁止拍脑袋加全局抽象或跨服务直调：

1. **一阶：直复用现成切片或公共纯函数（零新代码）**
   - 先查 `src/runtime_service/middlewares/presets.py`（Loop 图用）和 `src/runtime_service/runtime/`（`http_pool.py`、`static_deps.py`、`model_caller.py`、`pii.py`）。
2. **二阶：`Typed StateGraph` 按需组合已有底层纯函数（薄适配器）**
   - 写静态工作流（如 `enterprise_office`）时，**绝不为了复用 `AgentMiddleware` 硬套无工具 `create_agent` 空壳**；直接调用 `runtime/model_caller.py:ResilientModelCaller`、以及 `extract_working_memory` / `inject_turn_context` / `redact_messages` / `measure_state_bytes` / `InMemoryToolCacheStore` 等底层原语，在当前 Service 内组装薄适配器即可（如 `enterprise_office/working_memory.py` 的无磁盘滚动摘要）。
3. **三阶：先放 Service 内，跨 2+ 图复用再上移**
   - 单服务独有的策略或状态先留在 `services/<name>/`；确认跨 2 个及以上图复用且完全剥离业务耦合后，按「`runtime/` 只向上被 `middlewares/` 和 `services/` 依赖、`middlewares/` 严禁被 `runtime/` 反向导入」的 DAG 层次上移，并通过 `test_architecture_boundaries.py` 校验。
4. **原生已有能力禁止再包一层**：人类审批（HITL）直接使用 LangChain 原生 `HumanInTheLoopMiddleware` 与 LangGraph `interrupt()`，幂等由业务边界与 `State` 自行保证。

---

## 2. 双形态 Harness 装配（`create_agent` 切片 vs `StateGraph` 底座）

### 2.1 Loop 图专用：`middlewares/presets.py` 透明装配切片

`presets.py` **不是**黑盒 `AgentBuilder`，而是把稳定、顺序敏感的中间件片段打包成纯函数，返回 `list[AgentMiddleware]`，由各 `services/<name>/agent.py` 显式拼接：

| 切片函数 | 组装内容（严格按返回顺序） | 适用范围 |
|---|---|---|
| `build_model_resilience_middlewares(...)` | `[ModelResilienceMiddleware]`（可选，内含 `ModelCircuitBreaker`）→ `RuntimeModelRetryMiddleware` → `ModelErrorMiddleware` → `ModelCallTimeoutMiddleware` | 几乎所有调用模型的主图与子 Agent |
| `build_loop_detection_middlewares(...)` | `[LoopDetectionMiddleware]`（按 `AGENT_LOOP_DETECTION_ENABLED` / `AGENT_LOOP_OBSERVATION_ENABLED` 开关决定） | 具备工具循环调用能力的主图与专家图 |
| `build_summarization_middlewares(...)` | 仅在 `not offloading` 时启用 `ModelResilienceSummarizationMiddleware` 或 `PiiSummarizationMiddleware` | 使用 `ConversationOffloading` 体系或需回退摘要的图 |
| `build_in_memory_context_head_middlewares(...)` | `TokenBudgetMiddleware(exit_behavior="end")` → `InMemorySummarizationMiddleware` → `RuntimeConfigMiddleware` | 非持久化/轻量内存上下文体系的图（如 `reference_agent`、`platform_assistant`、`eval_*`） |
| `build_in_memory_context_tail_middlewares(...)` | `MessageQueueMiddleware` → `[PiiRedactionMiddleware]`（可选） → `ToolOutputPruningMiddleware` | 与 `head` 切片配套，位于业务/护栏中间件尾部的图 |

### 典型新图组合骨架

```python
from runtime_service.middlewares import (
    DEFAULT_STATE_SIZE_WARN_BYTES,
    ReadOnlyToolCacheMiddleware,
    StateSizeAlertMiddleware,
    ToolTimeoutMiddleware,
    build_in_memory_context_head_middlewares,
    build_in_memory_context_tail_middlewares,
    build_loop_detection_middlewares,
    build_model_resilience_middlewares,
)

middleware = [
    *build_in_memory_context_head_middlewares(
        summary_model=model,
        summary_prompt=SUMMARY_PROMPT,
        pii_config=pii_config,
        principal=principal,
        policy=policy,
        defaults=defaults,
        base_model=base_model,
        model_builder=model_builder,
    ),
    *build_loop_detection_middlewares(
        tool_names=[t.name for t in tools],
        scope="primary",
        graph_key="my_agent",
    ),
    ReadOnlyToolCacheMiddleware(),
    ToolTimeoutMiddleware(),
    *build_model_resilience_middlewares(
        policy=policy.model_resilience,
        fallback_model=fallback_model,
        primary_model_id=primary_model_id,
        retry_metadata=retry_metadata,
        delegated=delegated,
        scope="primary",
    ),
    *build_in_memory_context_tail_middlewares(
        model=model,
        pii_config=pii_config,
    ),
    StateSizeAlertMiddleware(warn_bytes=DEFAULT_STATE_SIZE_WARN_BYTES),
]
```

> **顺序提醒：** 修改中间件顺序前，先对照 [test_middleware_order.py](../../tests/services/reference_agent/test_middleware_order.py) 与各图组合测试，确保重试/错误处理包在模型超时外层、消息队列与输出裁剪在尾部正确生效。

### 2.2 双形态能力对照总表（Loop 图 vs 静态 `StateGraph` vs 混合内嵌 Sub-Agent）

| 企业级底座能力 | Loop 图（`create_agent`）接法 | 静态 `StateGraph`（`ResilientModelCaller`）接法 | Stage 3 混合图内 Sub-Agent（`subagent_runner.py`）接法 |
|---|---|---|---|
| **模型容灾 / 熔断 / 重试 / Fallback** | `build_model_resilience_middlewares(...)` | `ResilientModelCaller(..., circuit_breaker=default_model_circuit_breaker())` | 给 `create_agent` 传入 `flash_base_model` 并挂载 `build_model_resilience_middlewares(..., scope="subagent", delegated=True, circuit_breaker=deps.circuit_breaker)` |
| **循环与重复失败保护** | `build_loop_detection_middlewares(...)` | DAG 拓扑无环校验（Kahn）+ `critic` 有界重规划（`<= 1` 轮） | 挂载 `build_loop_detection_middlewares(..., scope="subagent")` + `ExecutionBudgetMiddleware` + `SoftToolCallBudgetMiddleware` 防止多步分支失控 |
| **只读缓存 / 上下文裁剪 / 超时** | `ReadOnlyToolCacheMiddleware` + `ToolOutputPruningMiddleware` + `ToolTimeoutMiddleware` | `deps.cache_store`（`InMemoryToolCacheStore`）+ `RunBudget` | 通过 `ReadOnlyToolCacheMiddleware(allowed_tools=..., store=deps.cache_store)` 与外层共享同一缓存池；挂载 `ToolOutputPruningMiddleware` 与 `ToolTimeoutMiddleware(budget=deps.run_budget)`，外层再设 `min(45.0, max(2.0, remaining - 5.0))` 硬超时 |
| **PII 脱敏 & 结构化输出守卫** | `PiiRedactionMiddleware` + `StructuredOutputGuardMiddleware` | `ResilientModelCaller(pii_config=...)` + `SchemaAdapter` | 挂载 `PiiRedactionMiddleware(deps.pii_config)` + `StructuredOutputGuardMiddleware(SubAgentResult, max_repairs=2, fallback_factory=...)` |
| **实体工作记忆与滚动摘要** | `WorkingMemoryMiddleware` + `InMemorySummarizationMiddleware` | 节点更新后调 `extract_working_memory()` 写入 `State` + 无磁盘滚动摘要 | 由外层把 `working_memory` / `goal` 作为只读背景注入 `task_args`，不把万字长文本直接灌入外层记忆 |
| **KV Cache 静态前缀与 State 观测** | `CurrentDateMiddleware` + `inject_turn_context()` + `StateSizeAlertMiddleware` | 保持 `SystemMessage` 静态 + 汇总出口 `measure_state_bytes(state)` | Sub-Agent 内部提示词固定静态，外层 `State` 仅收纳 `SubAgentResult`（`<= 800` 字 + `facts`），导出出口做大小告警 |
| **计费 / Trace 透传与异常传播** | 框架原生透传 | 节点参数接收 `config: RunnableConfig` | **必须构造脱敏 `child_config`**：复制父图 `callbacks`/`metadata`/`tags`，设置 `run_name=f"subagent:{domain}"`，**剥离 `_hybrid_dep_key` 与 `RUN_BUDGET_KEY`**；无条件重抛 `(asyncio.CancelledError, GraphBubbleUp, TokenBudgetExceededError, TokenBudgetUnverifiableError)` |

---

## 3. 公共中间件逐项说明与用法

### 3.1 防循环与重复失败：`LoopDetectionMiddleware`

- **源文件：** `src/runtime_service/middlewares/loop_detection.py`（推荐通过 `build_loop_detection_middlewares` 接入）
- **解决什么问题：** 拦截工具死循环。按工具调用签名（工具名 + 规范化参数）统计重复次数（相同参数连续或高频调用才算死循环，参数变化如分页/换路径不会被误杀），并按连续工具报错计数触发告警或硬停。
- **关键机制：**
  - **工具表交集**：仅监控 `tool_names` 与读工具/已观测集合的交集，不写死未装配的工具；可通过 `observed_tools` 传入自定义读工具名。
  - **连续报错拦截**：默认 `consecutive_error_warn=3`、`consecutive_error_hard=5`，连续失败达阈值时注入纠偏提示或强制收敛收尾。
  - **观察模式（`observe_only`）**：仅记日志/指标不拦截；生产基线推荐开启硬拦截。
- **环境变量开关：**
  - `AGENT_LOOP_DETECTION_ENABLED`（推荐基线 `1`；代码未显式设置时默认 `0`）
  - `AGENT_LOOP_OBSERVATION_ENABLED`（推荐基线 `0`；仅灰度观察时置 `1`）

### 3.2 跨请求模型熔断：`ModelCircuitBreaker`

- **源文件：** `src/runtime_service/middlewares/circuit_breaker.py`（已内置于 `build_model_resilience_middlewares` / `ModelResilienceMiddleware`）
- **解决什么问题：** 防止上游主模型已经持续 5xx/超时时，新进请求每个都傻等重试耗尽才切 fallback。
- **默认跳闸与恢复参数：**
  - 线程安全、纯进程内滑动窗口（按 `model_id` 独立隔离，几乎零内存开销）：`window_size=20`、`min_samples=5`、`failure_rate_threshold=0.5`、`consecutive_failure_threshold=5`。
  - 冷却指数退避：`base_cooldown_seconds=30.0`、`max_cooldown_seconds=120.0`。
  - 状态机：`closed` -> `open`（冷却期内直接跳过主模型走 fallback） -> `half_open`（冷却期满放行单个探测请求，成功恢复 `closed`，失败重新 `open` 并翻倍冷却时间）。
- **环境变量开关：**
  - `RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED`（默认 `"1"` 开启，仅接受 `"0"` / `"1"`）

### 3.3 工具分级超时：`ToolTimeoutMiddleware`

- **源文件：** `src/runtime_service/middlewares/tool_timeout.py`
- **解决什么问题：** 防止单个外部工具（沙箱命令、网页抓取、文档解析、生图等）卡死整个 Run，同时不误杀合法的慢工具。
- **默认分层阈值：**
  - 默认超时：`DEFAULT_TOOL_TIMEOUT_SECONDS = 180.0`（秒）
  - 慢工具白名单（`DEFAULT_SLOW_TOOL_TIMEOUTS`）：`execute`、`background_execute`、`parse_document`、`generate_image`、`edit_image`、`deploy_preview` 均为 `300.0` 秒。
  - **受 RunBudget 约束**：实际生效超时会与当前线程剩余 `RunBudget` 软截止时间取较小值，确保超时前留出模型收尾窗口。
- **常见用法：**
  - 直接挂载 `ToolTimeoutMiddleware()` 即可使用默认分层。
  - 若新图有特殊慢工具，传入 `per_tool_timeouts={"my_heavy_tool": 300.0}` 覆盖。

### 3.4 只读工具短 TTL 缓存：`ReadOnlyToolCacheMiddleware`

- **源文件：** `src/runtime_service/middlewares/tool_cache.py`
- **解决什么问题：** 同一轮或父子 Agent 短期内用完全相同参数重复查询外部只读接口（如 `github_query`、`arxiv_search`、`fetch_page`、`search_web`、`kb_search`、`read_reference`、`search_memory`、`list_skills`、`review_skill_package`、`find_skills`）时，避免重复网络耗时与费用。
- **安全与隔离设计：**
  - **严格白名单 + 写工具黑名单**：只允许 `DEFAULT_CACHEABLE_READ_TOOLS`（或显式传入的可缓存只读集合）；若把 `write_file`、`execute` 等 `_FORBIDDEN_WRITE_TOOLS` 加入缓存列表会直接触发防御校验错误。
  - **多维度隔离 Key**：`tenant_id + project_id + run_id + tool_name + canonical_args_hash`，杜绝跨租户、跨项目或跨次运行串数据。
  - **父子共享**：主图与子 Agent（如 `dearflow_agent` 与其 `researcher` 子代理）可共享同一个 `InMemoryToolCacheStore()` 实例，默认 `ttl_seconds=60.0`、`max_entries=256` LRU。
  - **命中重写 `tool_call_id`**：缓存命中返回时会自动重写为当前调用的 `tool_call_id`，保证消息历史合法。
- **环境变量开关：**
  - `RUNTIME_TOOL_CACHE_ENABLED`（默认 `"1"` 开启；设 `"0"`/`"false"`/`"no"`/`"off"` 关闭）

### 3.5 结构化输出守卫：`StructuredOutputGuardMiddleware` & `SchemaAdapter`

- **源文件：** `src/runtime_service/middlewares/structured_output_guard.py`
- **解决什么问题：** 需要返回严格 Pydantic JSON 的内部分析/审计节点（如 `eval_diagnosis` 的 `case_auditor` 子代理）在模型输出夹带 Markdown 代码块、缺字段或类型不符时，自动做轻量自修复并保证不炸流程。
- **行为特点：**
  - 统一由 `SchemaAdapter(MyPydanticModel)` 生成紧凑字段提示、提取 JSON 并校验。
  - 校验失败时仅注入紧凑字段级错误列表（不把完整堆栈塞给模型），最多重试修复 `max_repairs` 次（推荐 `2` 次）。
  - 用尽修复次数仍失败时，调用必填的 `fallback_factory(raw_text, errors)` 生成确定性降级对象，避免任务崩盘。
  - **不要乱挂**：仅挂载在要求强结构化输出的子代理/节点；普通对话主图不需要。

### 3.6 State / Checkpoint 体积观测：`StateSizeAlertMiddleware`

- **源文件：** `src/runtime_service/middlewares/state_size_alert.py`
- **解决什么问题：** 在后台提前发现 Checkpoint 序列化膨胀（如某字段不断累积未清理的大文本），避免拖垮数据库与恢复速度。
- **行为特点（Fail-Soft 铁律）：**
  - 默认告警阈值：`DEFAULT_STATE_SIZE_WARN_BYTES = 524_288`（512 KB），可通过环境变量 `RUNTIME_STATE_SIZE_WARN_BYTES` 覆盖（设 `0` 可关闭）。
  - **只打后端结构化告警日志（含体积最大的前 3 个 state key）**：**绝不修改状态、绝不中断对话、绝不向前端抛错**。

### 3.7 工作记忆持久化与子代理隔离：`WorkingMemoryMiddleware`

- **源文件：** `src/runtime_service/middlewares/working_memory.py`（`dearflow_agent` 的扩展示例见 `services/dearflow_agent/working_memory.py`）
- **使用原则：**
  - 如需在长程任务中维护工作记忆，状态类需兼容原有持久化 schema（如 `DearFlowAgentState(OffloadingState)` 继承体系），若属于单图私有内部工作状态，使用 `PrivateStateAttr` 避免污染对外输出契约或透传给未授权子代理。

---

## 4. `runtime/` 公共底座模块与启动审计

### 4.1 公共推理模式、工具目录与沙箱配置

| 模块 | 职责与用法 |
|---|---|
| `runtime/modes.py` | 统一定义 `MODES`（`flash`、`standard`、`pro`、`ultra`）、`resolve_mode()` 与 `apply_reasoning()`（`flash`/`standard` 显式关闭思考、`pro`/`ultra` 显式开启；覆盖 `deepseek-v4*`、`glm-5*` 与 `qwen3*` 家族，未知家族安全透传默认参数） |
| `runtime/capabilities.py` | 聚合声明各注册图工具目录 `graph_tools()`/`tool_catalog()` 与对外能力声明 `graph_capabilities()`；新图接入时必须在此对齐声明 |
| `runtime/sandbox_profiles.py` | 声明各图的沙箱镜像、保护标志与技能包路径 `SandboxGraphProfile` 与 `sandbox_graph_profile(graph_id)`，供 `workspace/` 与 `sandbox_node/` 统一读取，不再硬编码 `"dearflow_agent"` |
| `runtime/http_pool.py` | **多租户安全隔离的全局异步 HTTP 连接池**：按 `(event_loop, scheme, netloc, trust_env, verify)` 弱引用分桶复用（`keepalive_expiry=45s`），内置 `_StatelessCookies` 物理禁用跨请求 Cookie、不存任何全局 `Authorization` 头；`fetch_model_bundle`、`build_model`（`ChatOpenAIWithReasoning` / `ChatDeepSeek` 覆盖全部正式图）及 L0 Embedder 已自动接入，并在 `webapp.py` shutdown 时清理当前 loop 连接 |
| `runtime/static_deps.py` | **静态图运行期依赖注入表 `StaticRunDepsStore`**：线程安全 + 有界 LRU（512）+ TTL（3600s），供模块级单次编译的 `StateGraph` 通过短随机 Key 递送不可序列化的模型/工具注册表等活体对象，缺失或过期时 fail-closed 抛 `RuntimeAuthError("runtime.graph.probe_only")` |
| `runtime/custom_graph_protocol.py` | **自定义 `StateGraph` 协议底座**：统一提供 `emit_tool_evidence_messages`（工具卡片配对投影）、`with_internal_llm_tags` / `build_reply_ai_message`（内部 `nostream` 隔离 + 原 ID/`reasoning_content`/`usage` 留存）、`emit_subagent_progress` / `stream_subagent_with_progress` / `extract_subagent_steps`（`custom` 通道并发保序推流与可展开步骤提取）、`normalize_evidence_sources`（证据来源对齐与正文回填）、`build_hitl_interrupt_payload` / `build_clarification_interrupt_payload` 及 `probe_copy`（Probe 全拓扑同构），接入范式见 [自定义 StateGraph 开发范式](custom-stategraph-integration.md) |
| `runtime/model_caller.py` | **面向 `StateGraph` 的统一容灾调用器 `ResilientModelCaller`（与 `ModelCircuitBreaker` / 瞬态错误分类共享实现）**：为自定义节点提供出站 PII 脱敏（`redact_messages`）、共享滑窗熔断、有界重试、Fallback 故障转移与 `RunBudget` 超时钳位，彻底消除无工具 `create_agent` 空壳 |

### 4.3 五层分层缓存体系与隔离红线

任何新引入的缓存必须先对号入座到以下五层之一，严禁混用生命周期或把敏感状态放进共享桶：

| 层级 | 缓存内容 | 物理隔离 Key / TTL | 严禁进入缓存的内容（硬红线） |
|---|---|---|---|
| **L1 传输连接池**（`runtime/http_pool.py`） | 底层 TCP/TLS 长连接 | `(event_loop, scheme, netloc, trust_env, verify)`，`keepalive_expiry=45s` | `Authorization`、BYOK API Key、Upstream `Set-Cookie`（已物理禁用） |
| **L2 静态拓扑与结构**（`static_deps.py` / `router.py`） | 编译后 `StateGraph` 骨架、L0 公用词表向量 | 模块级 / 临时目录缓存；运行期对象借 `StaticRunDepsStore`（512 / 3600s）短键寻址 | 任何未剥离内部 Key 的持久化 `configurable` 或租户授权快照 |
| **L3 模型 KV Cache 前缀**（`turn_context.py`） | 推理网关前缀命中 | `SystemMessage` 全程固定，动态变量经 `inject_turn_context()` 紧贴最新用户消息注入 | 严禁往 `SystemMessage` 里拼接每轮变化的 JSON/时间戳/实体清单 |
| **L4 契约与只读工具**（`tools/mcp.py` / `tool_cache.py`） | MCP 工具元信息、幂等只读工具返回值 | MCP 元信息：`(server, tool_names, deny_list)` 120s + 自愈驱逐；工具结果：`(tenant, project, run, tool, canonical_args)` 60s | MCP `auth_token` 鉴权绑定（必须每次现传）、任何写工具（`_FORBIDDEN_WRITE_TOOLS`） |
| **L5 观测配置去重**（`mlflow_tracer.py`） | MLflow `experiment_id` 探测结果 | `(tracking_uri, exp_name)` 进程内映射 | 跨线程/跨 Run 的 Trace 正文缓存 |

### 4.2 服务启动安全基线审计：`startup.py`

- **源文件：** `src/runtime_service/observability/startup.py`（由 `webapp.py:lifespan` 在服务启动时调用）
- **作用：** 启动时自动读取并日志打印 `runtime.startup.guardrail_audit`（包含 `context_management_enabled`、`loop_detection_enabled`、`loop_observation_enabled`、`token_budget_enabled`、`token_budget_exit_behavior`、`model_circuit_breaker_enabled`、`tool_cache_enabled`、`gateway_budget_enabled`、`usage_enabled`、`state_size_warn_bytes` 共 10 项真实生效值）。
- **排障用处：** 每次上线或改完 `.env` 重启 `agent-runtime-api` 后，先检查日志里这行 JSON，一眼就能确认生产开关是否真的按预期生效。

---

## 5. 新增图 / 新增公共组件自检清单

在提交代码或发起 PR 前，逐项核对：

1. **查重**：是否检查过 `middlewares/`、`runtime/` 与 `presets.py`，确认没有重写已有切片或护栏？
2. **切片优先**：新图组合根是否已复用 `build_model_resilience_middlewares`、`build_loop_detection_middlewares` 与对应的上下文切片？
3. **工具护栏**：是否挂载了 `ToolTimeoutMiddleware`？若涉及外部只读工具，是否挂载 `ReadOnlyToolCacheMiddleware`（且未误把写工具放进缓存列表）？
4. **体积观测**：是否挂载了 `StateSizeAlertMiddleware`？
5. **边界守门**：是否通过 `uv run pytest tests/test_architecture_boundaries.py`？没有任何 `SHARED_LAYERS` 反向导入 `services/`？
6. **环境变量同步**：若新增了运行时环境变量，是否已同步补充到 `apps/runtime-service/.env.example`（含推荐默认值与说明）并在 `observability/startup.py` 中按需纳入审计？
