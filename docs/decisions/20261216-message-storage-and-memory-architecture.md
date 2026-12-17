# 对话消息存储、上下文压缩与内存复杂度现状分析

> **记录日期**：2026-12-17（初版 2026-12-16）
> **关联项目**：[长会话 Checkpoint 存储治理与 Delta 采用](../projects/20261120-checkpoint-storage-governance/README.md)
> **目的**：梳理当前平台在“UI 历史渲染、DeepAgents 上下文压缩、Checkpointer 存储治理”三层之间的真实耦合关系与空间复杂度现状，作为后续长会话内存优化与 UI/工作记忆解耦的设计基线。

---

## 1. 现状总结

| 维度 | 当前实现 | 复杂度 / 行为结论 |
|---|---|---|
| **UI 聊天记录数据源** | 前端直接读取 LangGraph Checkpointer 的 `state` / `history`；无独立的只追加 UI 消息表 | 与 Checkpointer `state["messages"]` 强绑定 |
| **上下文压缩机制** | DeepAgents `SummarizationMiddleware`（`awrap_model_call` 拦截器）通过私有字段 `_summarization_event` 构造模型视图 | **不会丢失 UI 历史**；发给 LLM 的上下文保持 $O(W)$ |
| **Postgres 落盘存储** | 主力 Agent 全部采用 `DeltaChannel`（`snapshot_frequency=50`）+ `GraphHarbor post50`（`journal-v1` + 引用安全 GC） | 从原版 $O(N^2)$ 降至 **$O(N^2 / 50) + O(N)$**（200 轮实测逻辑字节减少约 70%）；教学 Workflow 仍为 $O(N^2)$ |
| **Worker / API 运行期内存** | 反序列化最新 `state["messages"]` 时需加载完整历史；Redis 与进程内 Run 事件缓存按条数限长 | 仍为 **$O(N)$**，尚无活跃会话绝对内存上限 |

*(注：$N$ 为会话总消息数，$W$ 为模型上下文窗口上限常数，$K=50$ 为周期快照间隔。)*

---

## 2. UI 聊天框读取与消息表设计现状

### 2.1 前端渲染链路（无独立 UI 历史表）

当前平台前端聊天界面未设立独立的只追加（Append-only）消息表，而是直接消费 LangGraph Checkpointer 状态：

1. **会话连接**：`apps/platform-web/src/modules/chat/composables/useSessionConnection.ts` 通过 `@langchain/vue` 的 `useStream<ChatState>` 连接后端流式接口。
2. **消息渲染**：`apps/platform-web/src/modules/chat/components/ChatSession.vue` 调用 `useTranscriptMessages(stream)`（底层封装 `@langchain/vue` 的 `useMessages`），数据源直接来自 LangGraph 的 `threads/{id}/state` 与 `threads/{id}/history`（经 `apps/platform-api/src/platform_api/modules/langgraph/runtime_gateway_upstream.py` 转发）。
3. **关于 `messages.service.ts` 的区分**：`apps/platform-web/src/services/threads/messages.service.ts` 对应的 `/api/langgraph/threads/{threadId}/messages` 与 `MessageReceipt`（状态为 `queued` / `claimed` / `consumed` / `rejected` / `not_consumed`），仅用于**运行中排队/并发插入消息的投递回执追踪**，并非 UI 全量聊天记录表。`apps/platform-api/migrations/versions/` 下当前也不存在全量聊天消息表。

---

## 3. 上下文压缩的工作机制（为何不删 `state["messages"]` 仍能压缩）

`apps/runtime-service/src/runtime_service/middlewares/conversation_offloading.py` 中的 `ConversationOffloadingMiddleware` 与 `apps/runtime-service/src/runtime_service/middlewares/in_memory_summarization.py` 中的 `InMemorySummarizationMiddleware` 均继承自 DeepAgents 的 `SummarizationMiddleware`。

其核心机制是在 **`awrap_model_call`（模型调用拦截器）层做“视图与状态分离”**，而不是通过 `RemoveMessage` 修改 `state["messages"]`：

1. **触发压缩当轮**：
   - 当 token 估算超限（或捕获 `ContextOverflowError` 兜底）时，计算切分点 `cutoff_index`。
   - 将 `messages[:cutoff_index]` 生成摘要（`ConversationOffloadingMiddleware` 同时异步将原文归档至 Workspace 历史文件并记录 `file_path`），构造摘要消息 `summary_message`（`HumanMessage`）。
   - 构造临时消息列表 `modified_messages = [summary_message, *preserved_messages]`，通过 `handler(request.override(messages=modified_messages))` 仅替换**本次发往 LLM 的请求体**，不改动 `state["messages"]`。
   - 返回 `ExtendedModelResponse`，通过 `Command(update=...)` 仅更新标记为 `PrivateStateAttr` 的私有状态 `_summarization_event`（记录 `cutoff_index`、`summary_message`、`file_path`）。
   - *注：仅当 `ContextOverflowError` 兜底触发且保留尾部存在超大 `ToolMessage` 时，会触发 `_aclip_overflow_tail` 将该条 `ToolMessage` 内容卸载为文件引用并同 ID 更新，仍不使用 `RemoveMessage` 删除消息。*

2. **后续每轮调用 LLM**：
   - 每次进入 `awrap_model_call`，中间件读取 `request.state.get("_summarization_event")`，通过 `_apply_event_to_messages` 现场重建发给模型的消息视图：
     - `result = [event["summary_message"], *messages[event["cutoff_index"]:]]`
   - 若后续对话再次触发阈值，则在当前有效视图上继续切分，并将 `cutoff_index` 顺移（`prior_cutoff + effective_cutoff - 1`），用新摘要覆盖旧摘要。

3. **当前设计的双面性**：
   - **优点**：前端 UI 历史消息与时间旅行（fork）不会因触发压缩而丢失；且最近消息并非全部被压缩——`ConversationOffloadingMiddleware` 默认保留 `message_budget * 16%`（可通过 `AGENT_CONTEXT_KEEP_POLICY` 配置），`InMemorySummarizationMiddleware` 默认保留 `10%` token（无模型 profile 时保留最近 `6` 条），切分点通过 `_find_safe_cutoff_point` 保证不拆散 `AIMessage(tool_calls)` 与 `ToolMessage` 配对。
   - **前置折叠层**：在触发摘要前，`apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py` 中的 `ToolOutputPruningMiddleware` 会在每次请求前保留最近 `keep_recent=4` 条 `ToolMessage`、当前轮最后一个 `AIMessage` 与 `task` 子代理回报，将更早且超过 `8192` 字符的旧 `ToolMessage` 折叠为头尾片段（最多约 `5120` 字符）+ 归档路径提示；`ConversationOffloadingMiddleware` 亦配置了 `truncate_args_settings` 截断超长历史工具入参。
   - **代价**：`state["messages"]` 必须永久保留完整原文，无法在工作记忆层做物理裁剪。

---

## 4. 工业级上下文压缩漏斗与多次压缩防漂移设计

长会话与复杂任务的上下文膨胀，绝大多数并非来自“用户与 Agent 闲聊几十轮”，而是发生在**单次用户指令内的 ReAct 工具循环（Tool-calling Loop）**——Agent 连续执行数十步工具调用与结果观察，单轮 Run 内即可多次触及上下文阈值。

### 4.1 工业级 4 层压缩漏斗

| 层级 | 机制 | 目标与代价 | 本平台现状 |
|---|---|---|---|
| **L1：零成本确定性裁剪** | 折叠早期超大 `ToolMessage`、截断历史工具入参、过滤冗余思考块 | 不调模型、不改 Checkpointer，毫秒级降低无效 token | 已实现（`ToolOutputPruningMiddleware` + `truncate_args_settings`） |
| **L2：外部化卸载** | 将大输出、历史消息原文归档到 Workspace 文件，上下文仅留路径 | 支持后续 `read_file` 按需反查原文 | 已实现（`ConversationOffloadingMiddleware` 归档与 `_aclip_overflow_tail`） |
| **L3：结构化工作记忆锚定** | 无模型或轻量抽取不可变目标、关键实体 ID、已核实事实与缺口 | **核心防漂移层**：避免关键信息在多次摘要中被改写 | 部分覆盖（`WorkingMemoryMiddleware` 已用于平台助手 / 评测诊断 / 评测 Copilot） |
| **L4：带保护窗口的滚动摘要** | 保留最近 $K$ 条或一定比例完整对话，仅总结更早步骤，保持前缀稳定 | 维持最近推理链条与 Prompt Cache 命中率 | 已实现（`SummarizationMiddleware` + `_summarization_event`） |

### 4.2 多次压缩防漂移的 4 个关键机制

1. **防“摘要套摘要”滚雪球失真**：连续多次压缩时，若将旧自由文本摘要直接重写，早期约束、路径、数字易被逐步稀释。应将**不可变约束与精确标识**留在独立结构化状态中，摘要仅做**分槽位增量合并（目标约束 / 已确认事实与路径 / 已完成步骤 / 未决问题）**。
2. **防单次长循环内的“失忆重跑”与“支线偏航”**：在单次 30–80 步的工具循环中，模型可能因中间报错或早期发现被压缩而重复调用相同工具或偏离主任务。`apps/runtime-service/src/runtime_service/middlewares/working_memory.py` 中的 `WorkingMemoryMiddleware` 通过 `abefore_agent` 与每次工具调用后的 `after_model` 钩子，确定性提取 `original_goal`（首条真实 `HumanMessage`，仅命中 `reset_markers` 时重置）、`latest_user_intent`、`pinned_entities`（UUID 等正则提取）、`verified_facts` 与 `open_gaps`，并在每轮注入 `_turn_anchor`（上限 `1500` 字符）。
3. **防关键标识幻觉**：摘要中附带归档文件路径 `file_path`（`ConversationOffloadingMiddleware` 已实现），配合锚点约束“不得编造未列出的证据”，引导模型在细节缺失时通过 `read_file` 回查原文。
4. **前缀稳定（Prompt Cache 友好）**：仅在跨越触发阈值时更新 `_summarization_event`，常规步保持 `[System + 摘要前缀]` 稳定追加新消息，兼顾稳定性与缓存命中。

---

## 5. 存储与运行时空间复杂度分析

### 5.1 跨框架架构对比

| 架构类型 | 运行时内存复杂度 | 落盘存储复杂度 | 说明 |
|---|---|---|---|
| **只追加日志型**（如 `pi`、Claude Code JSONL、自研 `messages` 表） | $O(W)$ 或 $O(N)$ | **严格 $O(N)$** | 每轮只 `APPEND` 新增消息，不复制历史；若无内置状态机，时间旅行需自行实现指针/重放。 |
| **原版 LangGraph**（`BinaryOperatorAggregate` + `PostgresSaver`） | $O(N)$（若 `RemoveMessage` 则 $O(W)$） | **$O(N^2)$** | 每轮 `messages` 变更即往 `checkpoint_blobs` 写入包含 `1..k` 的完整列表新 blob。 |
| **本平台当前架构**（`DeltaChannel` + `GraphHarbor post50` + DeepAgents） | LLM 输入：$O(W)$<br>Worker/API/UI：$O(N)$ | **$O(N^2 / 50) + O(N)$** | 平时仅落盘增量 Delta，每 50 轮打一次完整快照；活跃期未开启自动 `prune`。 |

### 5.2 本平台已解决与未解决的瓶颈

**已通过 `20261120-checkpoint-storage-governance` 解决：**
- **消息增量存储**：在 `apps/runtime-service/pyproject.toml` 锁定 `langgraph-checkpoint==4.3.2`、`langgraph-checkpoint-postgres==3.2.1` 与 `graphharbor==0.13.0.post50`。除教学 Workflow 仍保留 `BinaryOperatorAggregate` 外，主力 Agent 均通过 `DeepAgentState` 使用 `DeltaChannel`（`snapshot_frequency=50`）。
- **回滚基线去重**：`GraphHarbor post50` 以 `journal-v1` 运行边界与反向 JSON Patch 撤销日志替代了原本每次 Run 复制全量历史基线的 `capture_baseline()`（引擎边界实测最大 `330B`）。
- **引用安全 GC**：`prune` 已支持安全回收无引用的 `checkpoint_blobs`（万条历史 `prune` 实测 `708.201ms`）。

**尚未解决（留作后续优化）：**
1. **活跃会话未开启自动裁剪**：当前仅对闲置 30 天（`idle 30 天`）的会话执行生命周期清理，未对活跃 Thread 启用 `keep_latest` 自动 `prune`。超长活跃会话超过 50 轮后仍会按 $O(N^2/50)$ 累积周期快照。
2. **Worker / API 运行期 $O(N)$ 内存**：由于 UI 依赖 `state["messages"]`，`DeltaChannel` 只优化了落盘字节，Worker 反序列化最新状态及 API 投影时仍需加载全量 $N$ 条消息。
3. **Redis 与进程内 Run 事件缓存**：`post50` 未覆盖 Redis 及进程内事件缓存，其仍保存完整事件正文并仅按条数限长，缺少字节级预算。

---

## 6. 后续演进建议（待立项时评估）

### 6.1 存储与内存解耦方向

1. **彻底解耦 UI 历史与 LLM 工作记忆（当长会话 Worker 内存成为瓶颈时）**：
   - 在 `platform-api` 新增只追加的 UI 消息表（严格 $O(N)$ 落盘 + 分页按需加载），前端聊天列表与历史回放不再直连 Checkpointer `state`。
   - 解耦后，`runtime-service` 可在摘要完成时安全使用 `RemoveMessage` 真正裁剪 `state["messages"]`，将 Worker 运行期状态内存从 $O(N)$ 压降至 $O(W)$。
2. **活跃长会话的恢复点窗口策略**：
   - 在明确产品层的“可 fork 深度”与“评测来源保留边界”后，对活跃 Thread 引入有界保留窗口（如保留最近 $M$ 个恢复点并定期触发引用安全 `prune`），将静态落盘复杂度从 $O(N^2/50)$ 进一步收敛至 $O(N)$。
3. **Redis / Run 事件缓存字节预算**：
   - 为进程内与 Redis 事件缓存补齐单 Run / 单 Thread 字节上限，避免大工具输出或长会话下缓存先于 Postgres 触发 OOM。

### 6.2 长循环压缩与防漂移优化方向

4. **`WorkingMemoryMiddleware` 推广至通用长会话 Agent**：
   - 目前 `WorkingMemoryMiddleware` 主要装配在 `platform_assistant`、`eval_diagnosis`、`eval_copilot` 等专用 Agent；通用长会话 Agent（如 `dearflow_agent`）仍主要依赖 `ConversationOffloadingMiddleware` 的自由文本摘要，后续应评估为通用长循环 Agent 接入或提供可配置的确定性实体/事实锚定（尤其是工具调用路径、已执行失败的命令去重、初始任务约束）。
5. **摘要提示词升级为“分槽位增量合并”**：
   - 将当前偏自由段落式的 `summary_prompt` 升级为固定结构化槽位（`[核心目标与约束] [关键路径与实体 ID] [已核实结论与产物] [当前阻塞与下一步]`），明确禁止摘要模型在多次滚动压缩中改写或丢失已有精确路径与标识符。
6. **超长任务循环的进度外置**：
   - 对于单次 Run 内跨度数十步的复杂工程任务，进一步强化结构化任务清单（如 `todos` / `runtime_plan` 或 Workspace 持久化计划文件）与压缩锚点的联动，避免模型在多次压缩后依靠自然语言摘要猜测执行进度或重复已完成的步骤。
