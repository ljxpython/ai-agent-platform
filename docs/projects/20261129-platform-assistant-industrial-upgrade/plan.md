# 实施方案：平台助手工业级改造与架构沉淀

## 一、改动分级与影响范围

本次改造涉及 `runtime-service`（助手图装配、Prompt、中间件、工具与错误脱敏字段）、`platform-api`（`platform_assistant` 内部只读契约、聚合排障与脱敏日志/源码切片投影）及 `platform-web`（平台助手流式消费与推理块折叠渲染），并新增两篇 `docs/knowledge/` 技术文章，按 [AGENTS.md](../../../AGENTS.md) 归类为**链路改动**。

## 二、核心技术方案

### 1. 模型表达控制与执行韧性（Runtime Service）

- **语言与格式强约束**：在 `apps/runtime-service/src/runtime_service/services/platform_assistant/prompts.py` 明确锁定全链路以简体中文组织分析与最终答复；严禁在正文输出内部猜测或英文思维草稿；严格保持“先一两句结论，再列事实证据与最少行动建议”的输出结构。
- **思考模式治理**：参考 `apps/runtime-service/src/runtime_service/services/dearflow_agent/modes.py`，在 `platform_assistant/agent.py` 构建模型时，对支持 `thinking` 控制的参数族（如 `ChatDeepSeek` 下的 `deepseek-v4*`）显式设置非思考直出或分离推理通道，避免思维链耗尽输出预算导致中途截断。
- **调用重试补全**：在 `platform_assistant/agent.py` 中间件链补充 `RuntimeModelRetryMiddleware`（并保留现有 `ModelResilienceMiddleware`、`ModelErrorMiddleware`），使未开启备用模型策略时也具备瞬时失败恢复能力。

### 2. 上下文全生命周期治理与无限对话目标锚定

平台助手运行在无 Workspace 磁盘沙箱模式（`create_platform_agent`），因此不能照搬依赖文件落盘的 `ConversationOffloadingMiddleware`，采用专为无沙箱对话设计的多层防御组合：

1. **源头有界与分页（Platform API + Runtime Tools）**：
   - 将 `apps/runtime-service/src/runtime_service/services/platform_assistant/tools.py` 原本遇到 `>256000` 字节即抛 `ToolException("assistant_response_too_large")` 的硬断行为，配合 `platform-api` 改造为“有界载荷 + 截断元数据（`truncated`、`returned_count`、`next_cursor` / `next_line`）”，确保工具返回既安全可控又支持按需翻页续读。
2. **零成本虚拟折叠（`ToolOutputPruningMiddleware`）**：
   - 接入 `apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py`，只读投影请求给 LLM 前的上下文视图：保留最近数条 `ToolMessage` 原文，将更早的大体积工具输出折叠为头尾摘要（80% 头 + 20% 尾），不修改持久 Checkpoint，也不消耗额外摘要 Token。
3. **内存滚动摘要与溢出自愈（`Summarization` + `context_recovery`）**：
   - 挂载无文件系统依赖的 `SummarizationMiddleware`（或轻量内存摘要中间件，配合 `PiiRedactionConfig` 脱敏保护），当历史消息逼近模型上下文阈值时触发压缩，仅保留近期工作窗口原文。
   - 在 `ModelResilienceMiddleware` 开启 `context_recovery=True`；当意外命中 `ContextOverflowError` 时自动砍半旧历史重新压缩并重试一次，消除单 Thread 永久死锁风险。
4. **结构化目标锚定（Pinned Working Memory）**：
   - 在图 State 中新增不参与历史滑动裁剪的轻量结构化状态（`assistant_working_memory`，严格限定条目与字节预算），记录：
     - `original_goal`：本会话用户最初的核心问题（仅在用户明确开启新诉求时刷新）；
     - `pinned_entities`：已锁定的 `project_id`、`thread_id`、`run_id`、目标时间窗；
     - `verified_facts`：已取证结论及对应 `evidence_id`；
     - `open_gaps`：尚未查清的关键缺口。
   - 同时参考 `conversation_offloading.py` 保留首条目标/前置摘要机制，确保即使经过多轮摘要压缩，模型在每轮调用前都能看到清晰锚定的初始问题与取证进展。

### 3. 精准排障能力升级（对齐高效工程排查模式）

1. **安全异常子分类与脱敏摘要（`error_stage` + `safe_error_summary`）**：
   - 在 `apps/runtime-service/src/runtime_service/observability/errors.py` 的 `model_error_fields()` 与运行时错误事件中新增：
     - `error_stage`：枚举异常发生阶段（如 `connect` / `response_headers` / `stream_body` / `unknown`）；
     - `safe_error_summary`：经白名单清洗与敏感模式剔除（移除 URL、IP、Authorization、Bearer、API Key、绝对宿主路径）后的短文本摘要（长度上限 200 字符，例如 `Upstream request failed`）。
   - `apps/platform-api/src/platform_api/modules/platform_assistant/diagnostics.py` 与 `logs.py` 在白名单内透传这两个字段，既守住“绝不暴露原始堆栈、连接串和对话正文”的红线，又能让助手在 `provider_status=null` 时直接分辨是流式上游失败还是连接/认证故障。
2. **组合排障工具 `inspect_run_incident`**：
   - 在 `platform-api` 与 `runtime-service` 增加聚合只读操作，一次调用并发拉取 Run 快照、诊断摘要与关联错误日志窗（共享现有 ACL、撤权保护与单条审计留痕），将原本 3–4 轮顺序工具调用收敛为 1 次调用，并在 `prompts.py` 固化排查剧本（Playbook）。
3. **源码检索切片增强（`search_source`）**：
   - 保持仅对 `assistant_source_users` 白名单及已发布快照开放的权限边界，增加按关键字/符号命中返回**匹配行及前后上下文窗口**（类似 `grep -n -C` 切片），避免一次性吐出大文件触及载荷上限。

### 4. 前端流式消费与推理展示修复（Platform Web）

- 修复 `apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts`：
  - `values` 事件到来时，仅当其中确实包含对应本轮最新 `assistantMsg` 的真实产出时才同步内容，避免因历史轮次已有 `assistant` 消息而把多轮工具调用间隙的新 `assistant` 占位替换掉，导致后续 `messages` 流式 token 丢失。
  - 在流式 `messages` 与 `normalizeRawMessages` 中复用主聊天区（`src/modules/chat/transcript.ts`）的推理字段与 `<think>` 标签拆分能力，将思考内容收拢到折叠卡片，不再裸露于正式回答气泡。
  - 为 `submitReview` 审批恢复流程补齐 `messages` 流式监听。

### 5. 两篇可发表技术文章规划

| 文章 | 目标路径 | 核心定位与时机 |
|---|---|---|
| 文章一（架构与方法论） | `docs/knowledge/industrial-agent-core-capabilities.md` | 系统阐述工业级 Agent 六大核心能力、上下文治理数学直觉与目标锚定原理，结合平台主 Agent 与助手对比分析；可在实施前/并行阶段成稿 |
| 文章二（工程改造实践） | `docs/knowledge/platform-assistant-industrial-practice.md` | 完整复盘从真实线上报错（`c6ea365d` / `APIError`）出发诊断助手短板，到五层上下文防线、安全异常脱敏与效果对比评测的全过程；在全部验收完成后成稿 |

## 三、技术取舍与安全边界（已获用户批准）

以下边界已于 2026-11-29 获用户明确批准执行：

1. **异常摘要透出范围（安全/契约边界，已批准）**：批准在 `errors.py` 与 `platform_assistant` 诊断/日志投影中新增 `error_stage` 与严格脱敏截断的 `safe_error_summary`（≤200 字符，严禁包含堆栈、URL、IP 与凭据），仅暴露给通过 ACL 校验的诊断调用方。
2. **上下文裁剪与目标锚定存储边界（已同意）**：`assistant_working_memory`（结构化工作记忆）持久化在助手自身专属项目的 LangGraph Checkpoint 中并受 `PiiRedactionMiddleware` 约束，不向外部 `thread_activity` 暴露，采用“State 内轻量化 JSON 锚点（≤500 tokens）”而非独立外部数据库表。
3. **工作流与交付节奏（已确认）**：不重复造轮子、严格遵守各子项目开发规范；优先输出文章一《工业级 Agent 核心能力架构》，随后按 `tasks.md` 顺序完成三端代码改造、评测回归与文章二《实践篇》。
