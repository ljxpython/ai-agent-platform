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

---

## 四、二期增量规划：诊断专家工具预算软收口与取证提效（2026-12-01）

> **立项动因（真实生产证据）**：2026-12-01 线上排查 `eval_diagnosis` 会话（`#16465851`，`thread_id=f0347d06-bef9-47e9-b057-2d5f68e17350`、`run_id=47aa7559-df0c-4d0a-badd-4d1497c05e1a`，MLflow Trace `tr-bd548598b6312c35eff938502c292f23`）时，专家深度思考 26,799 字、累计执行 24 次工具调用并耗时约 265.4 秒后，在第 25 次工具调用直接被 `ToolCallLimitMiddleware(run_limit=24, exit_behavior="end")` 硬中断，正文仅返回英文报错 `Tool call limit reached: run limit exceeded (25/24 calls).`，此前收集的全部聚类、日志与 Trace 证据白白作废。完整排查复盘见 [AI 评测专家排障实战手册](../../knowledge/eval-diagnosis-troubleshooting-playbook.md)。

### 1. 根因拆解（为什么 24 次工具调用会被耗尽且没有软收尾）

1. **工具调用上限硬杀且无软收尾**：[eval_diagnosis/agent.py](../../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py#L153-L157) 中 `ToolCallLimitMiddleware(run_limit=24, exit_behavior="end")` 来自框架硬截断，一旦到点立即抛回英文固定提示，完全绕开 [execution_budget.py](../../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py) 已实现的 `disable_tool_calls` + `add_wrapup_instruction` 中文收尾机制。
2. **模型步数预警与工具步数限额口径错位**：`ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 按模型调用轮数预警（剩余 `<= 3` 轮才提醒收敛），而诊断专家每轮常并行发起 4~5 个工具调用，才跑到第 5~6 轮模型就把 24 次工具限额撞穿，导致模型步数预警与收尾指令根本没机会触发。
3. **`analyze_run_failures`（`cluster_run_failures`）缺失败原因摘要**：[diagnosis_cleaner.py](../../../apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py#L361-L377) 生成的 `failing_cases_brief` 只返回 `failed_metrics` 指标名称列表，缺少具体的失败 `reason`/分值/异常摘要；用户问“到底都为什么失败”时，专家被迫逐题调用 `read_evidence(case:...)`（本次连续 4 题）并多次追加 `fetch_agent_runtime_logs`。
4. **零散工具轮次与单次载荷偏胖**：`calculate(expression: str)` 每次只能算 1 条表达式（本次连调 3 次）；专家开场先 `list_diagnosis_skills` 再连读 2 篇 Skill；`fetch_agent_runtime_logs`（单次 24,642 字符）与 `fetch_cleaned_agent_trace(waterfall)`（单次 99,253 字符）在 [studio_router.py](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py#L1685-L1802) 按 `limit=14000` 切片后极易触发 `offset` 二次翻页（本次消耗到第 21 次仍只在翻日志）。

### 2. 二期优化方案与改动分级

按 [AGENTS.md](../../../AGENTS.md)，本轮新增优化涉及 `runtime-service` 中间件/工具/提示词及 `platform-api` `diagnosis_cleaner.py` 与路由载荷裁剪，属于在既有链路项目下的增量工程完善：

1. **工具调用预算软收口与双预算协同预警（Runtime 公共中间件）**：
   - 取消 `eval_diagnosis` 对上游硬杀型 `ToolCallLimitMiddleware(exit_behavior="end")` 的直接依赖，沉淀共享 `SoftToolCallBudgetMiddleware`（放在 `apps/runtime-service/src/runtime_service/middlewares/` 供诊断专家及需要软收尾的图复用）：
     - 合理放宽工具调用上限（初步建议 `eval_diagnosis` 提升至 `32~36` 次），并在接近上限（如剩余 `<= 5` 次工具调用）时通过系统提示/状态标记触发软预警，明确要求“停止扩大排查范围，立即整合现有证据调用 `emit_optimization_plan` 输出中文报告”；
     - 一旦到达最终工具收尾阈值，复用 `execution_budget.py` 的 `disable_tool_calls` 与 `add_wrapup_instruction`，强行留出最后 1 次无工具模型调用完成简体中文结构化输出（仅当模型无视 `tool_choice=none` 仍强行返回 `tool_calls` 时，兜底跳转结束并返回简体中文说明，严禁再向前端吐英文 `Tool call limit reached`）。
   - 与 `ExecutionBudgetMiddleware` 协同：同时监控剩余 `model_calls` 与剩余 `tool_calls`，任一先接近阈值均触发统一的 `runtime.budget.notice` 与收尾标志，避免互相掩盖。
2. **增强 `analyze_run_failures`（`cluster_run_failures`）单题失败摘要（Platform API）**：
   - 在 [diagnosis_cleaner.py](../../../apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py#L320-L430) 的 `cluster_run_failures` 中，为 `failing_cases_brief` 每条失败用例补充精简且头尾截断的失败原因摘要（如不通过指标 Top-3 的 `reason`/得分与异常摘要），并控制整体响应体积在 `14000` 字符分页预算内。目标让专家在回答“到底为什么失败”这类宏观归纳问题时，**单次 `analyze_run_failures` 即可看清全局各题失败主因**，不再被迫盲目逐题调 `read_evidence(case:...)` 与循环翻日志。
3. **压缩无效工具步数与长日志/长 Trace 膨胀（Runtime + Platform API）**：
   - **批量计算**：升级 [eval_diagnosis/tools.py](../../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py#L213-L217) 的 `calculate`，支持传入 `expressions: list[str]` 批量计算（同时保留 `expression: str` 向后兼容），把多指标差值/占比从 3~5 次工具调用压成 1 次；
   - **Skill 按需直读**：收紧 [eval_diagnosis/prompts.py](../../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py#L13) 开场指导，要求常规失败聚类优先直奔 `analyze_run_failures`，仅在针对具体优化方案需要处方参考时直接按已知主题名读取 **1 篇**最相关的 Skill，避免开场固定消耗 `list_diagnosis_skills` + 2 次以上 `read_diagnosis_skill`；
   - **日志与瀑布流紧凑化**：审视 `diagnosis_cleaner.py` 对 `fetch_agent_runtime_logs` 与 `fetch_cleaned_agent_trace(focus="waterfall")` 的噪声折叠与去重（例如对重复噪声日志聚合计数、对 `waterfall` 非关键成功节点做进一步摘要压容），减少动辄 `24,642` / `99,253` 字符引发的 `offset` 二次翻页浪费。

### 3. 已确认设计边界（2026-12-01 用户确认）

以下边界已获用户明确确认，按此直接实施：

1. **工具调用上限与软预警阈值（已确认）**：将 `eval_diagnosis` 工具调用软限设在 `run_limit=32`、剩余 `<= 5` 次发起软收尾提示（`ExecutionBudgetMiddleware` 模型轮次维持 `run_limit=12, warning_calls=3`），到达工具上限后强制禁工具留最后 1 轮输出完整简体中文答复。
2. **`cluster_run_failures` 摘要体积控制（已确认）**：每道失败用例附带的失败指标原因截断上限为单条 `<= 160~200` 字符、单题最多附 Top-3 失败指标原因，并附错误摘要，确保总响应受 `14000` 字符分页线保护。
3. **中间件复用范围（已确认）**：在 `middlewares/` 沉淀可复用的 `SoftToolCallBudgetMiddleware`，二期先接入 `eval_diagnosis`（`eval_copilot` 保持既有预算行为不变以控制回归面）。
