# 上下文工程与状态持久化在本项目的落地实践（实践篇）

> **对应理论篇**：[enterprise-agent-context-and-state-theory.md](./enterprise-agent-context-and-state-theory.md)
> **审计与改造决策**：[20261218-agent-context-and-checkpointing-audit.md](../decisions/20261218-agent-context-and-checkpointing-audit.md)

---

## 1. 现有上下文与持久化能力全景映射

`ai-agent-platform` 在上下文防爆、虚拟折叠和 PostgreSQL 状态持久化上已具备完整且细腻的工程实现：

| 理论模块 | 本项目已实现组件 | 核心亮点与源码位置 |
| :--- | :--- | :--- |
| **输出截断与落盘** | `truncate_tool_output_text`<br>`ResultFilesystemMiddleware` | [filesystem.py](../../apps/runtime-service/src/runtime_service/middlewares/filesystem.py)：默认 `max_chars=16000` Head+Tail 截断（保留头尾各 50 行），自动提示用 `read_file` 分页或 `grep`；超大结果写入碰撞安全的 `/large_tool_results/{digest}` 前缀 |
| **历史工具虚拟剪枝** | `ToolOutputPruningMiddleware` | [tool_output_pruning.py](../../apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py)：采用 Virtual Context Folding，仅在发往 LLM 前折叠旧 `ToolMessage`（默认保留最近 `keep_recent=4` 个及当前轮 `task` 委派输出），**不篡改底层 Checkpoint**，且正则提取并保留 `/large_tool_results/...` 路径提示 |
| **摘要压缩与修补** | `ConversationOffloadingMiddleware`<br>`InMemorySummarizationMiddleware`<br>`MaintenanceSafeToolCallsMiddleware` | [conversation_offloading.py](../../apps/runtime-service/src/runtime_service/middlewares/conversation_offloading.py)、[in_memory_summarization.py](../../apps/runtime-service/src/runtime_service/middlewares/in_memory_summarization.py)：支持带 PII 脱敏的摘要压缩与会话归档，并自动修补悬空 `tool_calls` 防止 API 400 |
| **工作记忆锚点** | `WorkingMemoryMiddleware` | [working_memory.py](../../apps/runtime-service/src/runtime_service/middlewares/working_memory.py)：零模型开销的正则提取器，锚定 `original_goal`、`latest_user_intent` 与 `pinned_entities`，已在 `eval_diagnosis`、`platform_assistant`、`eval_copilot` 落地 |
| **DB Checkpointer** | `langgraph_runtime_pg.checkpoint` | [webapp.py](../../apps/runtime-service/src/runtime_service/webapp.py)、[run_control/service.py](../../apps/runtime-service/src/runtime_service/run_control/service.py)：生产图统一持久化到 PostgreSQL（仅 `workflow_demo` 等本地示例保留 `InMemorySaver`） |
| **HITL 挂起与并发** | `interrupt(...)`<br>`MessageQueueMiddleware` + `MessageInbox` | [plan_mode.py](../../apps/runtime-service/src/runtime_service/tools/plan_mode.py)、[human_input.py](../../apps/runtime-service/src/runtime_service/tools/human_input.py)、[message_queue.py](../../apps/runtime-service/src/runtime_service/middlewares/message_queue.py)：通过 `reconcile_run` 对账 Checkpoint 回执认领排队消息，避免同 `thread_id` 并发写花状态；网关与 `media.py` 强制校验 `Idempotency-Key` |

---

## 2. 对照理论篇：当前项目的 3 个核心短板

1. **主助手 `dearflow_agent` 尚未接入 `WorkingMemoryMiddleware`**：
   - 三个专项专家已经接入了确定性工作记忆锚点，但最常发生超长多轮对话的主助手 `dearflow_agent` 尚未挂载，历史摘要折叠后更容易丢失最初目标与关键实体。
2. **上下文管理总开关默认关闭（需依赖环境变量）**：
   - `context_management_enabled()` 依赖 `AGENT_CONTEXT_MANAGEMENT_ENABLED == "1"`（已在 `sshmy1` 确认开启），在 `dearflow_agent/agent.py` 中同时控制 `ResultFilesystemMiddleware` 与 `ConversationOffloadingMiddleware`。若新环境漏配，不仅失去摘要压缩，还会导致大工具结果直接写进 Postgres Checkpoint 引发数据库膨胀。
3. **高危工具的 HITL 与副作用幂等尚未“平台化收口”**：
   - 目前 `plan_mode.py`、`human_input.py` 与 `media.py` 都是在单个工具内部各自手写 `interrupt()` 或 `idempotency_key` 校验。未来接入新的外部写工具时容易遗漏，需抽成通用的 `ToolApprovalAndIdempotencyMiddleware` 统一兜底。

---

## 3. 后续落地优先级

- **P0（环境基线与体积监控）**：将 `AGENT_CONTEXT_MANAGEMENT_ENABLED=1` 设为所有生产环境的强制启动基线，并在 `observability` 中增加单条 Checkpoint 序列化体积告警（如 > 512KB），及时抓出绕过落盘的大对象。
- **P1（主助手防迷失）**：为 `dearflow_agent` 定制 `WorkingMemoryProfile` 并挂载 `WorkingMemoryMiddleware`。
- **P2（通用中间件收口）**：沉淀统一的 `ToolApprovalAndIdempotencyMiddleware`，基于 `(thread_id, checkpoint_ns, tool_call_id)` 自动派生幂等键并缓存已成功执行回执。
