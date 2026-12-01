# 任务清单：AI 出题专家与 AI 诊断专家工业级改造

状态约定：待开始 / 进行中 / 已完成（done） / 部分完成（partial） / 等待条件（blocked） / 已暂缓（deferred）。

---

### Task 1：抽取 Runtime 无沙箱摘要、通用目标锚定与评测共享基础模块

当前 `platform_assistant`、`eval_copilot` 与 `eval_diagnosis` 存在大量共性底座需求，且 `eval_copilot` 与 `eval_diagnosis` 重复实现了 `eval_internal_post`、安全计算器与 Skill 读取，违背 DRY 原则与 `runtime-service` 模块化规范。需要先沉淀共享底座并按标准拆解 `eval_copilot`。

**状态：** 已完成（done）。
**完成标准：** 共享无磁盘 `InMemorySummarizationMiddleware` 与可配置领域键的 `WorkingMemoryMiddleware` 就绪（覆盖原有 `platform_assistant` 全部回归）；抽取评测专家共享内部客户端/计算器/Skill 读取模块；`eval_copilot` 拆分为符合规范的 `prompts.py` / `schemas.py` / `tools.py` / `approval.py` / `agent.py`，并由 `capabilities.graph_tools()` 替代静态 `_GRAPH_KNOWN_TOOLS`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/middlewares/in_memory_summarization.py`
- `apps/runtime-service/src/runtime_service/middlewares/working_memory.py`
- `apps/runtime-service/src/runtime_service/middlewares/__init__.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/working_memory.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
- `apps/runtime-service/src/runtime_service/services/eval_experts_common.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/{capabilities.py,prompts.py,schemas.py,approval.py,tools.py,agent.py}`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py`
- `apps/runtime-service/src/runtime_service/runtime/capabilities.py`

- [x] 下沉 `InMemorySummarizationMiddleware` 与可配置 `WorkingMemoryMiddleware` 并在 `platform_assistant` 复跑全部原有测试确认零回归
- [x] 抽取评测专家共享 HMAC 客户端、AST 计算器与 Skill 读取 helper，消除 `eval_copilot` 与 `eval_diagnosis` 重复代码
- [x] 按服务规范拆解 `eval_copilot/agent.py` 并切换至 `graph_tools()` 权威工具声明

**开发与验证进度：** 已实施完成。新增共享 `in_memory_summarization.py` 与 `working_memory.py` 并重构 `platform_assistant` 适配层（`test_platform_assistant.py` 19 passed）；新增 `eval_experts_common.py` 消除双专家重复逻辑；完成 `eval_copilot` 六模块拆解，并令 `runtime/capabilities.py` 返回 `eval_copilot/capabilities.py` 的 `DECLARED_GRAPH_TOOLS`（详见 [verification.md](verification.md)）。
**下一步：** 无。

---

### Task 2：双专家 Prompt 语言约束、思考控制、重试韧性与上下文防线升级

当前 `eval_copilot` 与 `eval_diagnosis` 均缺少上下文裁剪、溢出自愈、单模型重试与稳定目标锚定，且 `probe` 与执行分支 `state_schema` 未对齐。需要为两专家同步装配工业级中间件链与领域 Working Memory。

**状态：** 已完成（done）。
**完成标准：** `eval_copilot` 与 `eval_diagnosis` 的 `probe`/执行分支统一使用保留 `DeltaChannel` 的 `EvalCopilotState` / `EvalDiagnosisState`；接入 `ToolOutputPruningMiddleware`、共享 `InMemorySummarizationMiddleware`（配各自中文压缩模板）、`ModelResilienceMiddleware(..., context_recovery=True)`、`RuntimeModelRetryMiddleware` 与领域 `WorkingMemoryMiddleware`（分别锚定 `suite_id`/`case_key`/`trial_run_id` 与 `run_id`/`baseline_run_id`/`case_key`/`root_cause_layer`）；Prompts 强约束简体中文与禁吐英文草稿；单元测试覆盖溢出压缩恢复与多轮目标保持。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/{prompts.py,approval.py,agent.py}`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/{prompts.py,working_memory.py,agent.py,skills/trace-and-log-analysis.md}`
- `apps/runtime-service/tests/services/test_eval_experts.py`
- `apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`

- [x] 补齐 `eval_copilot` 与 `eval_diagnosis` 的简体中文强制规则、思考控制（双专家均通过 `apply_reasoning(..., resolve_mode("pro"))` 启用深度思考，`summary_model` 使用 `flash` 降低压缩开销）与 `RuntimeModelRetryMiddleware`
- [x] 对齐两专家 `probe` 与执行图的 `EvalCopilotState` / `EvalDiagnosisState`（保留 `DeltaChannel`），接入四层上下文防线与领域目标锚定
- [x] 在 `eval_diagnosis` 提示词/技能与 `diagnosis_cleaner.py` 联动透传并解读 `error_stage` / `safe_error_summary`；并依据 `/browser` 实测反馈补充并行抽样上限（1~2 个典型失败用例并发取证）与 `ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 收敛门禁
- [x] 补充单元测试验证多轮工具折叠、溢出降级恢复与目标锚定不丢失

**开发与验证进度：** 已实施完成。`eval_copilot` 与 `eval_diagnosis` 单测及 `platform_assistant` 联合回归 `34 passed`（叠加 `test_r0_baseline.py` 总计 `49 passed`），详见 [verification.md](verification.md)。
**下一步：** 无。

---

### Task 3：前端专家流式消费修复、推理折叠复用与历史恢复对齐

当前评测专家抽屉在 `studio.ts` 自研了文本提取，未过滤或折叠 `reasoning` / `<think>`，多轮工具间隙 `values` 帧存在覆盖当前输出风险，且审批恢复后漏掉了 `eval_diagnosis` 的优化方案卡解析。

**状态：** 已完成（done）。
**完成标准：** `studio.ts` 与 `useEvalExpertChat.ts` 复用 `transcript.ts` 分离正文与 `reasoning`，多轮工具间隙增量不覆盖不丢失且正确过滤 LangChain `content-block-finish` 等生命周期重复帧；`respondExpertInterrupt` 完整支持双方结构化卡片解析；`AssistantChatView.vue` 与 `EvaluationExpertDrawer.vue` 共用轻量推理折叠组件；Vitest、`vue-tsc`、ESLint 与 `vite build` 全通过。
**涉及位置：**
- `apps/platform-web/src/components/chat/ReasoningCollapse.vue`
- `apps/platform-web/src/services/evaluation/studio.ts`
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts`
- `apps/platform-web/src/modules/platform-assistant/components/AssistantChatView.vue`
- `apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts`

- [x] 复用 `transcript.ts` 重构 `studio.ts` SSE 解析与历史消息投影，修复 `values` 覆盖、`respondExpertInterrupt` 漏解析及 `/browser` 联调发现的 `content-block-finish` 文本重复累加缺陷（同步加固 `usePlatformAssistantSession.ts`）
- [x] 抽取共享 `ReasoningCollapse.vue` 组件并同时接入 `EvaluationExpertDrawer.vue` 与 `AssistantChatView.vue`
- [x] 补充前端 Vitest 单测覆盖多轮流式拼接、`<think>`/`reasoning-delta` 折叠、`content-block-finish` 去重与双专家审批/结构化卡恢复

**开发与验证进度：** 已实施完成。Vitest `src/modules/evaluation` 与 `src/modules/platform-assistant` 共 19 个测试文件 `82 passed`、`vue-tsc --noEmit` 0 错误、目标 ESLint 0 errors、`vite build` 构建成功（详见 [verification.md](verification.md)）。
**下一步：** 无。

---

### Task 4：双专家跨服务回归、三 Agent 真实浏览器联调与文档收口

完成 `runtime-service`、`platform-api` 与 `platform-web` 的专项回归、本地全栈三 Agent `/browser` 真实交互测试与关键场景截图，并同步仓库状态快照与功能总览。

**状态：** 已完成（done；本地全栈闭环与 `/browser` 验证完成，尚未部署生产）。
**完成标准：** Runtime、API、Web 三端专家相关测试与构建全部通过，`python3 scripts/check_docs.py` 无违规；本地全栈（`http://127.0.0.1:3000`）下完成 `platform_assistant`、`eval_copilot`、`eval_diagnosis` 三个 Agent 的真实端到端测试与截图留档；`verification.md`、仓库 `CONTEXT.md`、`FEATURES.md` 与 `CHANGELOG.md` 同步完成。
**涉及位置：**
- `apps/runtime-service/tests/`
- `apps/platform-api/tests/test_evaluation_diagnosis.py`、`apps/platform-api/tests/test_evaluation_studio.py`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts`
- `docs/projects/20261129-eval-experts-industrial-upgrade/{README.md,verification.md,screenshots/}`
- `docs/CONTEXT.md`、`docs/FEATURES.md`、`docs/CHANGELOG.md`

- [x] 运行三端全部专家相关单测、可观测/清洗回归及 `platform_assistant` 非回归验证
- [x] 构造长 Trace 爆窗模拟与多轮出题/诊断锚定场景验证工业级韧性
- [x] 本地重启全栈服务并用 `/browser` 对 `platform_assistant`、`eval_copilot`、`eval_diagnosis` 执行真实多轮端到端验证并留存 5 张关键场景截图
- [x] 更新 `verification.md` 与仓库全局状态文档并通过 `scripts/check_docs.py`

**开发与验证进度：** 已实施完成。三端自动化单测与构建全部通过，本地全栈 `/browser` 对三个 Agent 实测均通过并留存关键场景截图（详见 [verification.md](verification.md)）；`sshmy1` 生产环境尚未部署。
**下一步：** 无。

---

## 二期增量任务（2026-12-01 新增：诊断专家工具预算软收口与取证提效）

### Task 5：沉淀工具调用软预算收尾与双预算统一预警中间件

线上 `eval_diagnosis` 实测（Trace `tr-bd548598b6312c35eff938502c292f23`）在 265 秒、24 次工具调用后被框架 `ToolCallLimitMiddleware(run_limit=24, exit_behavior="end")` 直接硬截断并向用户输出英文报错，且 `ExecutionBudgetMiddleware(run_limit=12)` 因按模型轮数计数未能抢在工具撞墙前发出预警。需要在 Runtime 侧实现工具调用预算软收尾与双预算统一感知。

**状态：** 已完成（done；2026-12-01 本地实现并通过全部预算中间件与诊断回归）。
**完成标准：** Runtime 拥有可复用的工具软预算中间件（与 `execution_budget.py` 协同）；`eval_diagnosis` 临近工具调用上限时能向模型注入收敛提示并记录预算事件；达到工具上限时不直接丢弃已采集证据并吐英文报错，而是禁用工具保留最后一轮模型调用输出简体中文诊断报告（极端不配合模型兜底亦为明确简体中文提示）。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/middlewares/execution_budget.py`、`apps/runtime-service/src/runtime_service/middlewares/__init__.py`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`
- `apps/runtime-service/tests/middlewares/test_execution_budget.py`、`apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`

- [x] 设计并实现 `SoftToolCallBudgetMiddleware`（基于 `ToolCallLimitMiddleware(exit_behavior="continue")`），在到达软预警阈值（剩余 `<= 5`）时注入 `TOOL_APPROACHING_INSTRUCTION`，到达上限时复用 `disable_tool_calls` + `TOOL_WRAPUP_INSTRUCTION` 强制切换收尾一轮输出中文结论
- [x] 打通 `ExecutionBudgetMiddleware` 与 `SoftToolCallBudgetMiddleware` 的统一预警状态（共享 `runtime_budget_latches`、`runtime_budget_wrapup` 与 `_collect_budget_notices`），高并发并行工具调用下可提前预警并记录 `tool_call_limit_approaching`/`tool_call_limit_reached`
- [x] 在 `eval_diagnosis/agent.py` 用 `SoftToolCallBudgetMiddleware(run_limit=32, warning_calls=5)` 替换原 `ToolCallLimitMiddleware(run_limit=24, exit_behavior="end")`，并在可控模型单测中验证同步/异步提前预警、跨限软收尾与极端继续请求工具的中文拒绝兜底

**开发与验证进度：** 已完成。`test_execution_budget.py` + `test_eval_diagnosis.py` + `test_eval_experts.py` + `test_platform_assistant.py` + `test_middleware_order.py` 共 `81 passed`（可控夹具/模拟模型范围，详见 [verification.md](verification.md)）。
**下一步：** 无。

---

### Task 6：增强 `cluster_run_failures` 单题失败原因与错误摘要

当前 `analyze_run_failures` 调用后端 `cluster_run_failures` 时，`failing_cases_brief` 仅返回 `failed_metrics` 指标名称列表而缺乏原因摘要，导致用户询问“为什么失败”时诊断专家被迫对每道题再调用 `read_evidence(case:...)` 与多轮日志工具。

**状态：** 已完成（done）。
**完成标准：** `cluster_run_failures` 返回的每条 `failing_cases` 均包含有界截断的失败指标原因/分值摘要与错误摘要字段；总载荷受 `diagnosis_cleaner` / `studio_router` 分页安全约束，不因新增字段直接撑爆上下文；补充多失败类型单测覆盖。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py`
- `apps/platform-api/tests/test_evaluation_diagnosis.py`

- [x] 在 `cluster_run_failures` 为每条失败用例提取 Top-3 不通过指标的 `failed_metric_reasons`（敏感脱敏 + `head_tail_truncate(..., max_chars=180)`）及 `error_summary`（回落提取失败工具预览并脱敏截断）
- [x] 为 `failing_cases` 增加动态总体字节预算控制（38 道重度失败题序列化实测保持 `< 14,000` 字符，超限尾部降级为 `reasons_omitted_for_budget=True`），并补充 `test_cluster_run_failures_unit` 与 `test_cluster_run_failures_respects_inline_budget` 验证

**开发与验证进度：** 已完成。`apps/platform-api/tests/test_evaluation_diagnosis.py` 与 `test_evaluation_studio.py` 共 `24 passed`。
**下一步：** 无。

---

### Task 7：优化日志/Trace 信息密度与批量 `calculate` / Skill 纪律

针对线上 Trace 暴露出的 3 个无谓步数与载荷膨胀源（连调 3 次单条 `calculate`、开场连读多篇 Skill、24,642 字符日志与 99,253 字符 `waterfall` 引发 `offset` 二次翻页），统一压缩取证轮次与单次工具返回值体积。

**状态：** 已完成（done）。
**完成标准：** `calculate` 支持批量表达式 `expressions: list[str]`（兼容 `expression: str`）；`eval_diagnosis/prompts.py` 明确按需直读单篇 Skill、避免开场无效工具步数；`clean_runtime_logs` 与 `waterfall` 清洗对重复日志与非瓶颈节点进行有效去重压缩，降低 `offset` 翻页触发率，三端关联回归通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_experts_common.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py`
- `apps/runtime-service/src/runtime_service/observability/trace_cleaner.py`
- `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py`
- `apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`、`apps/platform-api/tests/test_evaluation_diagnosis.py`

- [x] 在 `eval_experts_common.py` 新增 `safe_calculate_batch`，并在 `eval_diagnosis/tools.py` 的 `calculate` 增加 `expressions: list[str] | None` 批量入参（兼容单条 `expression: str`）
- [x] 更新 `eval_diagnosis/prompts.py` 约束开场直奔 `analyze_run_failures` 与 `failed_metric_reasons` 归纳、仅按需直读 `<= 1` 篇相关 Skill、批量计算优先使用 `calculate(expressions=[...])`
- [x] 优化 `clean_runtime_logs`（去除空 `None` 字段、`max_entries=60`、`max_chars=400` 并叠加重复项 `repeat_count` 计数）与 `clean_mlflow_spans`（过滤非错快速中间件 `CHAIN` 胶水 Span 并收敛 `waterfall[:50]` / `events[:15]`），并通过 `tests/observability/` `191 passed`、`test_eval_diagnosis.py` 与 `test_evaluation_diagnosis.py` 回归

**开发与验证进度：** 已完成。
**下一步：** 无。

---

### Task 8：二期联合回归验证与文档收口

完成 Task 5–7 后，围绕真实多失败用例排查与工具预算逼近极限场景执行 Runtime / Platform API 联合回归及真实交互验收，并同步更新项目 `verification.md`、仓库 `CONTEXT.md` 与 `CHANGELOG.md`。

**状态：** 部分完成（partial；Runtime 与 Platform API 自动化回归全部通过，且已于 2026-12-01 同步部署至 `sshmy1` 并重启三端服务；等待用户真机/在线模型复测后收口）。
**完成标准：** `runtime-service` 与 `platform-api` 评测/诊断专项单测全通过；在可控长调用与真实全栈交互下验证 `eval_diagnosis` 询问“到底都为什么失败”能在低步数内收敛且超限场景强制输出简体中文总结；`python3 scripts/check_docs.py` 无错误且项目状态归档清晰。
**涉及位置：**
- `apps/runtime-service/tests/`、`apps/platform-api/tests/test_evaluation_diagnosis.py`
- `docs/projects/20261129-eval-experts-industrial-upgrade/verification.md`、`README.md`、`docs/CONTEXT.md`、`docs/CHANGELOG.md`、`docs/FEATURES.md`

- [x] 运行 `runtime-service`（`81 passed` + `observability` `191 passed`）与 `platform-api`（`24 passed`）全部专家/诊断/中间件回归；注：另有非本次改动范围的 `test_execution_budget_composition.py` 中既有 `showcase_demo` `LocalWorkspaceBackend.root` 报错保持独立未动
- [ ] 在 `sshmy1` 生产环境复测典型多失败 Run（“到底都为什么失败”）真实模型步数与预算软收尾表现并留档证据（2026-12-01 已同步并重启三服务，待用户实测反馈）
- [x] 按项目文档规范同步更新 `verification.md`、`README.md`、`CONTEXT.md`、`FEATURES.md`、`CHANGELOG.md` 并通过 `scripts/check_docs.py`

**开发与验证进度：** 部分完成（本地编码与单元/可控回归已通过，且已同步 `sshmy1` 并重启 `agent-platform-api` / `agent-runtime-api` / `agent-runtime-worker`；待用户线上复测验证）。
**下一步：** 等待用户在 `sshmy1` 实测 `#16465851` 同类场次，确认效果后补齐 Phase 5C 实测证据并收口 `Task 8`。

---

### Task 9：扩展工具软预算至 `platform_assistant` / `eval_copilot` 及链路诊断中心时间窗

核查另外两个 Agent 后确认：`platform_assistant` 使用 `ToolCallLimitMiddleware(run_limit=30, exit_behavior="error")` 会在超限时直接抛错中断，`eval_copilot` 使用 `ToolCallLimitMiddleware(run_limit=48, exit_behavior="end")` 会硬截断吐英文且 `calculate` 仍仅单条；同时前端「链路诊断中心」极速时间轴默认仅查最近 1 小时导致排查更早 `trace_id` 易返回空。

**状态：** 已完成（done；2026-12-01 本地三端编码、单元测试与前端构建全部通过，且已按 `sshmy1` 生产配置重编前端发布至 `/www/wwwroot/agent-platform` 并重启三项后端服务验证通过）。
**完成标准：** `platform_assistant`（`run_limit=30, warning_calls=5`）与 `eval_copilot`（`run_limit=48, warning_calls=6`）均接入 `SoftToolCallBudgetMiddleware`，`eval_copilot` `calculate` 支持批量 `expressions: list[str]`；`GET /api/v1/observability/traces/{trace_id}/logs` 支持可选 `hours`（`1~24`），`TraceDiagnosticsPage.vue` 默认 `6h` 并支持 `1h / 6h / 24h` 切换；三端关联测试与构建全通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/{agent.py,tools.py}`
- `apps/platform-api/src/platform_api/modules/observability/router.py`
- `apps/platform-web/src/modules/observability/pages/TraceDiagnosticsPage.vue`
- `apps/runtime-service/tests/{test_platform_assistant.py,services/test_eval_experts.py}`、`apps/platform-api/tests/test_observability_api.py`、`apps/platform-web/src/modules/observability/pages/TraceDiagnosticsPage.spec.ts`

- [x] `platform_assistant` 与 `eval_copilot` 替换硬中断 `ToolCallLimitMiddleware` 为 `SoftToolCallBudgetMiddleware`，并为 `eval_copilot` `calculate` 复用 `safe_calculate_batch`
- [x] `observability/router.py` 支持可选 `hours`（`1~24`）时间窗透传，`TraceDiagnosticsPage.vue` 默认 `6h`（对齐 `Grafana Explore` `now-6h`）并新增 `1h / 6h / 24h` 切换器
- [x] 补齐三端测试与前端全量构建（Runtime `72 passed`、API `8 passed`、Web Vitest `8 passed` + `vue-tsc`/`vite build` 成功）

**开发与验证进度：** 已完成（2026-12-01 已部署至 `sshmy1`：三项后端服务 `active` / `NRestarts=0`、`8123/ok` `200`、Web 首页 `200`、生产产物已含 `49.233.222.54:9128` 及 `hours` 参数，详见 [verification.md](verification.md)）。
**下一步：** 等待用户在线复测收口 `Task 8`。
