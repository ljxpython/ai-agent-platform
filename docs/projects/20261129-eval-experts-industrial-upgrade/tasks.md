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
