# 自定义 StateGraph 与混合编排接入开发范式

> **适用对象**：需要手写多节点 `StateGraph`（Stage 2 静态 DAG、Stage 3 混合 DAG + 有界只读 Sub-Agent）而非直接调用 `create_agent` / `create_deep_agent` 的新服务。
> **核心底座**：[custom_graph_protocol.py](../../src/runtime_service/runtime/custom_graph_protocol.py)（公开导出于 `runtime_service.runtime`）、[static_deps.py](../../src/runtime_service/runtime/static_deps.py)、[model_caller.py](../../src/runtime_service/runtime/model_caller.py)、[capabilities.py](../../src/runtime_service/runtime/capabilities.py)。
> **生产参考实现**：[enterprise_workflow_hybrid](../../src/runtime_service/services/enterprise_workflow_hybrid/workflow.py)（Stage 3）与 [enterprise_office](../../src/runtime_service/services/enterprise_office/workflow.py)（Stage 2）。

---

## 1. 为什么手写自定义 `StateGraph` 必须走统一协议底座

`create_agent` 与 `create_deep_agent` 在单一 ReAct / 官方 `task` 子图骨架下自动满足了 LangGraph Agent Protocol、`langhost` 状态重建与 `platform-web` Chat UI 的隐性契约。而业务复杂度上升到**多阶段确定性路由 + 并发波次 DAG + 独立子代理 + 统一安全审批门**时，手写 `StateGraph` 节点若直接调用模型、写 `state` 字典或抛简略 `interrupt()`，会稳定触发以下 8 类工程缺陷：

| 常见坑点 | 直接表现 | 真实根因 | 底座一键解决方案 |
|---|---|---|---|
| **1. 工具调用卡片消失** | 执行了真实工具/子代理，前端只见最终答复不见工具卡片 | 确定性节点只写了内部 `dag_results`，未向 `messages` 写入成对 `AIMessage(tool_calls)` + `ToolMessage` | 调用 `emit_tool_evidence_messages(...)` 自动去重并配对输出 |
| **2. 内部 JSON 泄露气泡 / 思考块丢失** | L1 分类 JSON 或规划 JSON 闪进正文；`pro` 模式刷新后思考过程丢失 | 内部模型节点未打 `nostream` 标签；最终 `AIMessage` 重建时丢弃 `reasoning_content` | 内部调用必包 `with_internal_llm_tags()`；终态回复用 `build_reply_ai_message(...)` |
| **3. 多轮追问时旧回复正文中途复活** | 发送第 2 轮问题后，第 1 轮正文直接出现在第 2 轮问题下方，直到本轮结束 | 节点另起随机 UUID 构造终态 `AIMessage`，与流式 `lc_run--*` 产生双 ID 分裂；前端切运行态重算时将未落盘孤儿 `lc_run--*` 推到末尾 | 后端 `build_reply_ai_message()` 透传 `outcome_message.id` 与 `usage_metadata`；前端 `useTranscriptMessages.ts` 同步隔离过期孤儿流 ID |
| **4. 子智能体运行中黑盒、并发步号错乱** | 子智能体跑 30 秒页面只显示加载圈；并发 tool call 返回时出现 `#1 运行中 / #2 / #2` 串号，且看不到入参和返回内容 | 手写循环共用 `step_index` 计数器未绑定 `tool_call_id`；未向根 `custom` 通道推送结构化进度 | 直接调用 `stream_subagent_with_progress(...)`，自动按 `call_id -> step_index` 保序并推送入参/返回摘要；前端 `ChatSession.vue` 提供双层可折叠实时追踪 |
| **5. 完成后子智能体步骤被裁断或点不开详情** | 卡片标题写“共 15 步”，页面只露出前 4 步，且单行 JSON 被截成省略号看不到入参/输出 | 16KB 裁剪一刀切截断普通 list 至 10 项；结果框外层固定 `max-h-96` 限高；`subagent_steps` 缺少 `args`/`output` | 使用 `extract_subagent_steps(...)` 提取 `call_id`/`args`/`preview`/`output`，大包裁剪时保留 `subagent_steps`（≤24 步）；前端 `ToolResult.vue` 全展开并用 `<details>` 支持单步折叠查看入参与返回 |
| **6. 证据来源全显示“未知来源”或正文空白** | “核实的证据来源”列表全部显示“未知来源”，或只见标题不见任何条款/红线原文 | 子智能体返回自由格式（如 `type`/`ref`/`detail`）或仅填 `source_ref` + `title`，把正文写进了 `facts` 或步骤输出 | 调用 `normalize_evidence_sources(sources, facts=..., steps=...)` 自动对齐字段并从 `facts`/`steps` 回填具体正文；前端 `ToolResult.vue` 同步提供历史数据兼容与定位徽章兜底 |
| **7. HITL / 澄清卡片静默消失** | 后端 `interrupt()` 已暂停，但前端不渲染审批框或刷新后审批框消失 | 载荷缺少 `action_requests` / `review_configs` / `schema_version=1`；无鉴权 Probe 图裁减了 `hitl_gate`/`clarify` 节点 | 使用 `build_hitl_interrupt_payload()` 与 `build_clarification_interrupt_payload()`；Probe 分支必须使用 `probe_copy(STATIC_GRAPH)` |
| **8. JSON 守卫与工具预算提前介入冲突** | 复杂 Sub-Agent 报错 `<root>: Invalid JSON` | `SoftToolCallBudgetMiddleware` 剩余步数过多时注入中文报告收尾提示，打碎 `StructuredOutputGuardMiddleware` 的 JSON Schema | 对受结构化输出守卫保护的 Sub-Agent 放宽预算（如 `max_model_calls=20, max_tool_calls=24, warning_calls=2`） |

---

## 2. 公共原语清单（开箱即用）

全部原语位于 `runtime_service.runtime`（源文件 [custom_graph_protocol.py](../../src/runtime_service/runtime/custom_graph_protocol.py)），新图**直接导入调用，禁止在 `services/` 内复制粘贴同类适配逻辑**：

| 函数 / 常量 | 用途与输入输出 | 典型调用节点 |
|---|---|---|
| `with_internal_llm_tags(config)` | 给 `RunnableConfig` 拷贝并追加 `("nostream", "langsmith:nostream")`，隔绝内部 JSON 到主对话流 | `l0_route`、`l1_classify`、`l2_plan`、滚动摘要、Sub-Agent |
| `build_reply_ai_message(outcome_msg, *, content_text, fallback_text=...)` | 基于模型返回构造最终 `AIMessage`，保留原 `id`（防双 ID 分裂）、`reasoning_content` 与 `usage_metadata` | `synthesize` / 终端回复节点 |
| `emit_tool_evidence_messages(records, *, existing_messages=(), call_id_prefix="cg")` | 将执行证据投影为幂等、去重的 `[AIMessage(tool_calls), *ToolMessage]` | `dag_execute`、`hitl_gate`、`synthesize` |
| `emit_subagent_progress(...)` | 向根 `custom` 通道发送单条 `subagent_progress` 事件（测试/图外自动 no-op） | `subagent_runner` 启停与异常收口 |
| `stream_subagent_with_progress(...)` | 编译态 Sub-Agent 的标准执行器，内置 `call_id -> step_index` 映射与实时 `step_args`/`summary` 推流 | `subagent_runner` 执行主体 |
| `extract_subagent_steps(messages, *, max_steps=24, ...)` | 从 Sub-Agent `messages` 提取含 `call_id`、`tool`、`status`、`args`、`preview`、`output` 的结构化步骤数组 | `subagent_runner` 结果打包 |
| `normalize_evidence_sources(sources, *, facts=(), steps=())` | 将自由格式 `sources` 规范为 `EvidenceSourceItem`，缺 `preview` 时按条款/规则号从 `facts` 与 `steps` 回填正文 | `subagent_runner` / `dag_executor` |
| `build_hitl_interrupt_payload(...)` / `build_clarification_interrupt_payload(...)` | 构造前端 [approvals.ts](../../../platform-web/src/modules/chat/approvals.ts) 与 [human-input.ts](../../../platform-web/src/modules/chat/human-input.ts) 强校验的标准中断字典 | `hitl_gate` / `clarify` |
| `probe_copy(static_graph)` | 返回保留全拓扑节点与中断通道的浅拷贝，供无 `langgraph_auth_user` 探测与历史中断重建使用 | `agent.py:get_agent()` 探测分支 |

---

## 3. 标准接入骨架（新图直接照此组装）

### 3.1 静态图、Probe 与零信任组合根（`workflow.py` + `agent.py`）

```python
from langgraph.graph import StateGraph
from runtime_service.runtime import (
    ResilientModelCaller,
    StaticRunDepsStore,
    probe_copy,
)

# 1. 模块导入期仅编译一次静态骨架；运行期绝不将模型/连接句柄写入 Checkpointer
STATIC_GRAPH = build_static_builder().compile()
DEPS_STORE = StaticRunDepsStore(max_entries=512, ttl_seconds=3600.0)


def get_agent(config: RunnableConfig | None = None):
    conf = (config or {}).get("configurable") or {}
    user = conf.get("langgraph_auth_user")
    if not user:
        # 2. 必须保留全节点拓扑以支持 GET /threads/{id}/state 重建中断；执行时 Fail-Closed
        return probe_copy(STATIC_GRAPH)

    # 3. 零信任校验：身份、模型、预算、ResilientModelCaller 全在组合根装配
    deps = build_run_deps(config)
    return DEPS_STORE.bind(STATIC_GRAPH, deps)
```

### 3.2 内部推理与终态回复（`nodes.py` + `evidence.py`）

```python
from runtime_service.runtime import (
    build_reply_ai_message,
    emit_tool_evidence_messages,
    with_internal_llm_tags,
)

# 内部规划/分类节点：必须挂 nostream 标签，防止 JSON 闪入正文气泡
plan_outcome = await flash_caller.ainvoke_with_outcome(
    messages, config=with_internal_llm_tags(config)
)

# 终端汇报节点：先投影工具证据，再构建保留 id + reasoning + usage 的终态回复
evidence_msgs = emit_tool_evidence_messages(
    records, existing_messages=state.get("messages") or []
)
reply_msg = build_reply_ai_message(
    final_outcome.message,
    content_text=message_text(final_outcome.message),
    fallback_text="已完成处理，请查看上方工具证据。",
)
return {"messages": [*evidence_msgs, reply_msg], "status": "completed"}
```

> **ToolMessage 体积裁剪注意**：若业务层自定义了大 JSON 压缩器（如限制 16KB），务必对 `"subagent_steps"` 字段保留最多 24 步并只压缩单步内字段长度，禁止落入通用 `list[:10]` 一刀切逻辑。

### 3.3 有界只读 Sub-Agent（`subagent_runner.py`）

```python
from runtime_service.runtime import (
    CUSTOM_GRAPH_INTERNAL_TAGS,
    emit_subagent_progress,
    extract_subagent_steps,
    normalize_evidence_sources,
    stream_subagent_with_progress,
)

# 1. 复制父 callbacks/metadata 并叠加 nostream 标签，剥离静态依赖 key 与 run_budget key
child_config = build_sanitized_child_config(parent_config, domain)

# 2. 推流执行（自动按 call_id 防串号并转发入参/返回值摘要到 custom 通道）
emit_subagent_progress(
    task_id=task_id,
    domain=domain,
    tool_name=entry_tool_name,
    status="started",
    run_id=run_id,
)
output = await stream_subagent_with_progress(
    sub_agent=sub_agent,
    sub_prompt=sub_prompt,
    child_config=child_config,
    task_id=task_id,
    domain=domain,
    entry_tool_name=entry_tool_name,
    run_id=run_id,
)

# 3. 提取可折叠步骤与规范化证据来源（缺 preview 自动从 facts/steps 回填）
steps = extract_subagent_steps(output.get("messages") or [])
normalized_sources = normalize_evidence_sources(
    parsed_result.sources, facts=parsed_result.facts, steps=steps
)
```

### 3.4 中断与恢复防重放（`hitl_gate` / `clarify`）

- 写审批中断必须经过 `build_hitl_interrupt_payload(pending_actions=..., message=..., extra=...)`；人工补充信息必须经过 `build_clarification_interrupt_payload(question=..., options=...)`。
- 写动作必须携带基于 `(thread_id, plan_fingerprint, suffix)` 生成的确定性 `idempotency_key`，并在恢复后按幂等键去重落库，绝不在 resume 回放时重复执行外部副作用。
- 严格区分“执行级异常处理”与“控制流异常”：`(asyncio.CancelledError, GraphBubbleUp, TokenBudgetExceededError, TokenBudgetUnverifiableError)` 必须无条件向上重抛。

### 3.5 Capability-Driven 零硬编码注册

新图注册严禁修改 `platform-api` / `platform-web` 的任何业务 `graph_id` 分支，只维护 Runtime 单一事实源（详情见 [Agent 设计与开发指南第 6 节](runtime-agent-development-guide.md#6-capability-driven-零硬编码接入规范)）：

1. `services/<name>/capabilities.py` 声明工具清单元组；
2. `runtime/capabilities.py` 注册能力矩阵并挂入 `REGISTERED_GRAPH_TOOLS`；
3. `graphs/<graph_id>.py` + `langgraph.json` 暴露薄入口；
4. `tests/test_architecture_boundaries.py` 与 `tests/test_r0_baseline.py` 放行单源聚合导入并校验 Probe 同构。

---

## 4. 平台前端通用保障（开箱即用，无需重复改造）

只要严格通过上述 `runtime/custom_graph_protocol.py` 输出事件与消息，平台前端已具备通用承载能力：

- **跨轮流式对齐（[useTranscriptMessages.ts](../../../platform-web/src/modules/chat/composables/useTranscriptMessages.ts)）**：自动隔离已完成轮次残留或回放的未落盘流式 `lc_run--*` ID，配合后端 `build_reply_ai_message()` 透传 ID，杜绝新回合开始时旧轮正文重现。
- **双层可折叠实时追踪（[subagent-progress.ts](../../../platform-web/src/modules/chat/subagent-progress.ts) + [ChatSession.vue](../../../platform-web/src/modules/chat/components/ChatSession.vue)）**：运行中按 `callId` 更新步骤状态与返回值摘要，外层面板和单个工具步骤均支持即时折叠/展开查看格式化参数与返回值。
- **完成后步骤时间线与证据卡片（[ToolResult.vue](../../../platform-web/src/modules/chat/components/ToolResult.vue)）**：完整展示全部 `subagent_steps`（不限高截断，按步 `<details>` 展开入参与输出），并对缺省字段的 `sources` 自动联动 `facts` / `subagent_steps` 回填原文。

---

## 5. 接入验收清单与必跑检查

交付任何新自定义 `StateGraph` 前，逐项验证并通过以下检查：

- [ ] **拓扑与边界**：Probe 图全节点与静态图一致；`services/` 无跨服务导入。
- [ ] **工具与证据**：主图工具卡片成对渲染；Sub-Agent 工具超 10 步不被截断；“核实的证据来源”均带明确名称与正文凭据，无“未知来源”或空摘要卡片。
- [ ] **流式与多轮**：内部分类/规划不闪屏；`pro` 模式思考块刷新留存；连续第 2 轮追问发送瞬间无第 1 轮正文错位。
- [ ] **实时过程**：运行中并发工具步号不串号，可自由折叠/展开查看每步入参与返回值。
- [ ] **审批与恢复**：无鉴权刷新恢复仍展示活跃 HITL 卡片；批准/编辑/拒绝及幂等重放不重复落库。

```bash
# 1. Runtime 底座、架构边界与治理契约
rtk uv --directory "apps/runtime-service" run pytest -q \
  "tests/runtime/test_custom_graph_protocol.py" \
  "tests/test_architecture_boundaries.py" \
  "tests/runtime/test_tool_governance.py" \
  "tests/test_r0_baseline.py"

# 2. 新建领域测试（替换为你的 service 目录）
rtk uv --directory "apps/runtime-service" run pytest -q "tests/services/<your_service>"

# 3. 文档相对路径与链接检查
rtk python3 "scripts/check_docs.py"
```
