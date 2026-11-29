# 实施方案：AI 出题专家与 AI 诊断专家工业级改造

## 一、改动分级与影响范围

本次改造涉及 `runtime-service`（抽取共享摘要/工作记忆与评测专家工具底座、拆分重构 `eval_copilot`、升级 `eval_diagnosis`）、`platform-api`（扩展 `diagnosis_cleaner.py` 与 `eval_diagnosis` 诊断技能对 `error_stage`/`safe_error_summary` 的解析提示、保持内部桥与状态接口兼容）及 `platform-web`（统一复用 `transcript.ts` 推理剥离、修复 `studio.ts` SSE 多轮覆盖及 `respondExpertInterrupt` 漏解析、抽取共享推理折叠展示），按 [AGENTS.md](../../../AGENTS.md) 归类为**链路改动**。

## 二、可复用基础设施与技术方案（不重复造轮子）

### 1. 公共运行时基础设施抽取（Runtime Service）

1. **无磁盘安全摘要中间件下沉至公共层**：
   - 将在 `platform_assistant/agent.py` 中已验证的无磁盘落盘 `_InMemorySummarizationMiddleware`（继承自 `PiiSummarizationMiddleware`，跳过 `StateBackend` 对 `state["files"]` 的写入告警，完整保留水位自动计算、PII 脱敏、历史 `state["messages"]` 保留与 `ContextOverflowError` fallback 自愈）抽至 `apps/runtime-service/src/runtime_service/middlewares/` 统一导出，供 `platform_assistant`、`eval_copilot` 与 `eval_diagnosis` 三图共用。
2. **可配置目标锚定工作记忆（`WorkingMemoryMiddleware`）**：
   - 保留 `DeepAgentState` 的 `DeltaChannel` 与 `PrivateStateAttr` 持久化属性，将 `platform_assistant/working_memory.py` 泛化为可传入领域提取规则/锚定键的公共模式（或共享核心 helper）：
     - `platform_assistant` 继续锚定 `project_id`/`thread_id`/`run_id`/`evidence_id`；
     - `eval_copilot` 锚定 `original_goal`、`suite_id`、`case_key`、`trial_run_id`、`target_graph_id`、已校验/已写入用例列表与禁止回退红线；
     - `eval_diagnosis` 锚定 `original_goal`、`run_id`、`baseline_run_id`、`case_key`、`root_cause_layer`、关键 `span_id`/`trace_id` 与已定位瓶颈。
   - 总预算同样控制在 ≤1500 字符（≤500 tokens），零额外模型调用成本。
3. **评测专家公共工具底座与模块化拆分**：
   - 遵循 `runtime-service-development-standard.md` 规范（`agent.py` 仅作组合根、`prompts.py` 只放提示词、`tools.py` 放业务动作、`schemas.py` 放模型定义）：
     - 抽取共享评测内部客户端（`eval_internal_post`、`safe_eval_internal_post`、`safe_calculate` 及统一 Skill 主题列表/安全读取 helper），消除 `eval_copilot` 与 `eval_diagnosis` 之间的重复实现；
     - 将 `eval_copilot/agent.py`（906 行）拆分为 `prompts.py`、`schemas.py`、`tools.py`、`approval.py` 与精简后的 `agent.py` 组合根；
     - 淘汰 `eval_copilot` 静态硬编码的 `_GRAPH_KNOWN_TOOLS` 字典，优先复用 `runtime_service.runtime.capabilities.graph_tools()` 获取实时工具声明（保留必要运行时边界过滤）。

### 2. 双专家韧性、思考控制与上下文防线对齐（Runtime Service）

- **State Schema 一致性修复**：`eval_copilot/agent.py` 与 `eval_diagnosis/agent.py` 的 `probe`（schema-only）与正式执行路径统一声明同一继承自 `DeepAgentState` 的 `ExpertState` 并挂载相同静态结构中间件，确保 `DeltaChannel(snapshot_frequency=50)` 完全一致。
- **思考控制策略（需用户拍板差异化取舍）**：
  - `eval_copilot`：强结构化 JSON 出题、工具调用与严格校验导向，建议复用 `apply_reasoning(..., resolve_mode("flash"))` 关闭支持的思考模型链，加快首字响应并避免 JSON 截断。
  - `eval_diagnosis`：复杂根因分析、跨 Span 对比与权衡顾问导向，需评估是否保留可控思考（或对日常问答走 `flash`、深度归因走思考+前端折叠）。
- **中间件链补齐**：两图均接入 `RuntimeModelRetryMiddleware(startup.metadata, delegated=bundle.policy.enabled)`、`ToolOutputPruningMiddleware(keep_recent=4, min_chars=4096)`、共享无磁盘 `InMemorySummarizationMiddleware`（配中文领域摘要 Prompt）与 `ModelResilienceMiddleware(..., context_recovery=True)`。
- **排障精度增强复用**：在 `eval_diagnosis` 的 `prompts.py` 与技能文档补充解读 `model_errors[].error_stage` 与 `safe_error_summary` 的指引（`diagnosis_cleaner.py` 已透传清理后的 `model_errors`）。

### 3. 前端统一流式引擎与推理折叠（Platform Web）

- **复用 `transcript.ts` 消除重复**：在 `apps/platform-web/src/services/evaluation/studio.ts` 中废弃手写的 `extractTextBlocks` 等纯文本提取逻辑，直接复用 `src/modules/chat/transcript.ts` 的 `contentItems` 与 `extractReasoningFromMessage`，分离出 `content` 与 `reasoning`。
- **修复 SSE 状态覆盖与漏解析**：
  - 改造 `consumeExpertSseResponse`：引入 `onReasoningChunk`（或结构化 `{ content, reasoning }` 回调）及基线安全同步逻辑，防止多轮工具调用间隙 `values` 帧粗暴覆盖本轮增量输出，并在遇到 `<think>` 或 `reasoning-delta` 时实时剥离到 `msg.reasoning`。
  - 修复 `useEvalExpertChat.ts` 第 593–595 行 `respondExpertInterrupt` 漏掉 `eval_diagnosis` 的 `parseOptimizationPlans` 调用的问题，同时确保 `getExpertThreadState` 回溯历史消息也能恢复 `reasoning`。
- **共享推理折叠 UI 组件**：抽取轻量共享组件（或复用现有结构）供 `AssistantChatView.vue` 与 `EvaluationExpertDrawer.vue` 共用，满足 `frontend-development-playbook.md`“新抽象至少解决两个真实调用点”的复用规则。

## 三、已批准的设计边界与决策（2026-11-29 用户确认）

以下边界已获用户明确批准执行：

1. **双专家思考模式（已确认）**：`eval_copilot` 与 `eval_diagnosis` 均启用深度思考模式（复用 `apply_reasoning(..., resolve_mode("pro"))`，支持思考模型开启 `thinking` 并在前端独立折叠展示推理过程，绝不混入正文与结构化 JSON 解析）。
2. **代码模块化重构范围（已同意）**：按 `runtime-service-development-standard.md` 将 `eval_copilot/agent.py` 拆分为 `capabilities.py` / `prompts.py` / `schemas.py` / `tools.py` / `approval.py` / `agent.py`；抽取跨图共用的无磁盘摘要 `InMemorySummarizationMiddleware` 与可配置领域键 `WorkingMemoryMiddleware`；抽取评测专家共享内部 HTTP/AST 计算器/Skill 读取模块与前端共享推理折叠组件。
3. **工具列表权威来源替换（已同意）**：用 `runtime_service.runtime.capabilities.graph_tools()` 动态替代 `eval_copilot` 中硬编码的 `_GRAPH_KNOWN_TOOLS` 字典，并同步补齐 `eval_copilot` 在 `capabilities.py` 中的自身工具声明（保留 `read_file`/`write_file` 兼容）。
4. **验证要求（用户明确指定）**：三端改造完成及自动化测试通过后，对 `platform_assistant`、`eval_copilot`、`eval_diagnosis` 三个 Agent 使用 `/browser` 在本地真实栈执行真实场景验证测试并留存关键场景截图。
