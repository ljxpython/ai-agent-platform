# 生产级 Agent 上下文工程与状态持久化（Context & State）现状盘点与优化方案

- **状态**：待立项（Proposed）
- **日期**：2026-12-18
- **关联决策**：
  - [20261218-agent-guardrails-and-deterministic-control-audit.md](./20261218-agent-guardrails-and-deterministic-control-audit.md)
  - [20261216-message-storage-and-memory-architecture.md](./20261216-message-storage-and-memory-architecture.md)
- **关联源码**：
  - 工具输出截断与大结果落盘：`apps/runtime-service/src/runtime_service/middlewares/filesystem.py`
  - 历史工具输出动态剪枝：`apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py`
  - 长对话摘要压缩与归档：`apps/runtime-service/src/runtime_service/middlewares/conversation_offloading.py`、`apps/runtime-service/src/runtime_service/middlewares/in_memory_summarization.py`
  - 确定性工作记忆锚点：`apps/runtime-service/src/runtime_service/middlewares/working_memory.py`
  - 并发消息队列与持久化检查点：`apps/runtime-service/src/runtime_service/middlewares/message_queue.py`、`apps/runtime-service/src/runtime_service/webapp.py`、`apps/runtime-service/src/runtime_service/run_control/service.py`
  - HITL 中断与工具幂等：`apps/runtime-service/src/runtime_service/tools/plan_mode.py`、`apps/runtime-service/src/runtime_service/tools/human_input.py`、`apps/runtime-service/src/runtime_service/tools/media.py`
  - 主助手装配：`apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py`

---

## 1. 背景与总体评估

上下文窗口不是硬盘或垃圾桶，多轮工具调用与长程任务面临三大核心风险：
1. **Context 撑爆与延迟飙升**：网页源码、日志、大表查询结果直接塞入消息列表导致 `ContextOverflowError` 与 TTFT 劣化；
2. **Lost in the Middle**：海量中间工具噪声稀释系统核心指令与用户初始目标；
3. **长任务断点丢失与副作用重放**：服务重启、网络波动或等待人工审批挂起时，状态必须可持久化恢复，且恢复时不能重复执行有副作用的工具。

基于对当前代码库的审计，平台在上下文瘦身与 Postgres Checkpointing 上整体完成度较高，但存在**关键环境开关默认关闭**、**主助手缺少工作记忆锚点**、**HITL 与幂等检查未完全平台化**等短板。

| 维度 | 当前完成度 | 已具备能力 | 核心短板 / 待补齐项 |
| :--- | :---: | :--- | :--- |
| **工具输出截断 / 落盘 / 剪枝** | ~90% | `truncate_tool_output_text` Head+Tail 截断；`ResultFilesystemMiddleware` 大结果落盘至 `/large_tool_results/{digest}`；`ToolOutputPruningMiddleware` 在不破坏 Checkpoint 与 `tool_call_id` 配对的前提下动态折叠旧 `ToolMessage` | 1. 总开关 `AGENT_CONTEXT_MANAGEMENT_ENABLED` 默认关闭，未开启时 `dearflow_agent` 不挂载 `ResultFilesystemMiddleware` 与 `ConversationOffloadingMiddleware`<br>2. 未走落盘的大工具输出会直接进入 Postgres Checkpoint，存在膨胀风险 |
| **长对话摘要与工作记忆** | ~85% | `ConversationOffloadingMiddleware` 与 `InMemorySummarizationMiddleware`（带 PII 脱敏）；`MaintenanceSafeToolCallsMiddleware` 修补悬空 `tool_calls`；`WorkingMemoryMiddleware` 确定性锚定目标与实体 | 1. `eval_diagnosis`、`platform_assistant`、`eval_copilot` 已接入 `WorkingMemoryMiddleware`，但主助手 `dearflow_agent` 尚未接入 |
| **DB Checkpointing 与并发** | ~90% | 统一使用 `langgraph_runtime_pg.checkpoint.get_checkpointer()` 持久化到 PostgreSQL；`MessageQueueMiddleware` + `MessageInbox` + `reconcile_run` 控制并发消息顺序消费；网关/调度/后台任务全链路强制 `Idempotency-Key` | 1. 需确认各环境仅示例图（如 `workflow_demo`）使用 `InMemorySaver`，生产图全部走 PostgresSaver |
| **HITL 与副作用幂等** | ~70% | `plan_mode.py`、`human_input.py` 已使用 `interrupt()`；`media.py` 在工具内要求 `idempotency_key` | 1. 缺少平台级通用的高危工具审批拦截与幂等去重中间件，目前依赖单个工具各自实现，新增写工具易遗漏 |

---

## 2. 分模块问题剖析与优化方案

### 2.1 上下文瘦身与防污染

#### 现状与问题
1. **核心开关默认关闭风险**：
   - `conversation_offloading.py` 中的 `context_management_enabled()` 要求 `AGENT_CONTEXT_MANAGEMENT_ENABLED == "1"`。
   - 在 `dearflow_agent/agent.py` 中，该开关同时控制了 `ResultFilesystemMiddleware` 与 `ConversationOffloadingMiddleware` 的装配。一旦线上漏配，主助手将失去大结果落盘和超限历史摘要能力，并直接导致大工具结果写入数据库 Checkpoint。
2. **主助手缺少确定性工作记忆锚点**：
   - `WorkingMemoryMiddleware` 通过无模型开销的正则提取 `original_goal`、`latest_user_intent`、`pinned_entities` 并持续注入上下文，有效对抗长对话折叠后的 Lost in the Middle。目前仅三个专项专家接入，长程调研最频繁的 `dearflow_agent` 尚未接入。

#### 优化方案
1. **部署契约强制校验与默认开启**：
   - 在生产部署契约与启动自检中将 `AGENT_CONTEXT_MANAGEMENT_ENABLED=1` 列为必选基线（或将默认行为改为开启、仅允许显式置 `"0"` 关闭）。
2. **为 `dearflow_agent` 接入 `WorkingMemoryMiddleware`**：
   - 在 `services/dearflow_agent/` 定义主助手专用的 `WorkingMemoryProfile`（提取用户原始任务目标、关键文件路径、项目/数据源标识、已验证结论锚点），挂载到主助手中间件链中，确保长对话摘要后关键上下文不丢失。
3. **兜底防 Checkpoint 膨胀**：
   - 保持 `ToolOutputPruningMiddleware` 的“只折叠发送视图、不改写 Checkpoint”语义的同时，确保所有返回可能超过 `16KB` 的工具均受 `ResultFilesystemMiddleware` 约束，禁止原始大文本直接落入持久化 State。

---

### 2.2 状态机、断点恢复与副作用幂等

#### 现状与问题
1. **高危写工具的 HITL 审批与幂等去重未中间件化**：
   - 当前仅 `plan_mode.py`、`human_input.py` 与 `media.py` 各自实现了 `interrupt()` 或 `idempotency_key` 校验。如果后续新增外部写操作工具（如发送通知、修改外部系统状态、写库），开发者若未手动编写幂等逻辑，在进程重启或断点恢复重跑当前节点时可能触发重复副作用。

#### 优化方案
1. **抽象通用的 `ToolApprovalAndIdempotencyMiddleware`**：
   - **HITL 审批拦截**：支持通过配置/工具元数据声明高危写操作清单，在 `awrap_tool_call` 中统一拦截并生成标准化 `interrupt` 审批载荷，审批通过后再放行执行。
   - **确定性幂等键派生与去重**：对标记为有外部副作用的工具，基于 `(thread_id, checkpoint_ns, tool_call_id)` 自动派生确定性 `idempotency_key`，并在执行前检查持久化的工具执行回执表/状态记录；若已成功执行过则直接返回缓存结果，避免恢复时重复调用外部系统。
2. **定期审计 State 体积**：
   - 在 `observability` 中增加单次 Checkpoint 序列化体积监控告警（如单条超过 `512KB` 告警），及时发现绕过 `ResultFilesystemMiddleware` 的大对象污染源。

---

## 3. 建议实施优先级

1. **P0（线上配置核验与收口）**：确认部署环境（含 `sshmy1` 等生产/预发节点）已开启 `AGENT_CONTEXT_MANAGEMENT_ENABLED=1`，并排查是否有工具绕过 `ResultFilesystemMiddleware` 返回超大文本。
2. **P1（主助手防迷失加固）**：为 `dearflow_agent` 适配并挂载 `WorkingMemoryMiddleware`。
3. **P2（平台化 HITL 与幂等）**：沉淀统一的 `ToolApprovalAndIdempotencyMiddleware`，将高危工具审批与副作用幂等从单工具硬编码收口到运行时中间件层。
