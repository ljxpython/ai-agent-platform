# 验收计划与验证记录：AI 出题专家与 AI 诊断专家工业级改造

> 约定：阶段验证（Phase）与整体验收（Final）分开记录；不将本地夹具/可控模型测试冒充真实在线模型或生产验收。

## 一、整体验收标准（Final Acceptance Criteria）

1. **底座复用与代码规范**：无重复实现的 `InMemorySummarizationMiddleware`、`WorkingMemoryMiddleware`、评测内部 HTTP/计算器逻辑与前端推理折叠组件；`eval_copilot` 完成模块化拆解且淘汰硬编码工具表；`platform_assistant` 既有测试 100% 非回归。
2. **State 与上下文防线**：`eval_copilot` 与 `eval_diagnosis` 的 `probe` 与执行路径共享 `DeltaChannel` 状态结构；长上下文下自动触发虚拟折叠与无磁盘安全摘要；模拟 `ContextOverflowError` 可自动压缩重试而不锁死会话；多轮后仍准确保留 `suite_id`/`case_key`/`run_id`/`baseline_run_id` 与最初任务目标。
3. **语言、思考控制与精准归因**：`eval_copilot` 与 `eval_diagnosis` 全程输出简体中文且不裸露内部草稿；`eval_diagnosis` 能识别并利用 `error_stage` 与 `safe_error_summary` 定位流式/连接故障，并在预算约束内收敛交付。
4. **前端流式与交互完整**：多轮工具间隙 SSE 流式输出不被 `values` 帧覆盖，且不因 `content-block-finish` 重复累加正文；`reasoning` / `<think>` 独立折叠展示；`respondExpertInterrupt` 兼容双方结构化卡片。
5. **三端构建、真机浏览器实测与文档合规**：Runtime、Platform API 回归通过；Platform Web Vitest、`vue-tsc`、`vite build` 与目标 ESLint 零错误通过；本地全栈 `/browser` 对 `platform_assistant`、`eval_copilot`、`eval_diagnosis` 实测全部通过并留存关键截图；`python3 scripts/check_docs.py` 通过。

## 二、阶段验证矩阵（Phase Verification Plan）

| 阶段 | 对应任务 | 最低验证命令 / 场景 | 当前状态 |
|---|---|---|---|
| Phase 1：共享底座抽取与拆分 | Task 1 | `platform_assistant` 回归 + 评测工具契约与能力动态读取测试 | 已通过（2026-11-29） |
| Phase 2：双专家韧性与上下文治理 | Task 2 | `test_eval_experts.py` + `test_eval_diagnosis.py` + `ContextOverflowError` 自愈 + 长会话锚定 + `error_stage` 解读回归 | 已通过（2026-11-29） |
| Phase 3：前端统一流式与折叠展示 | Task 3 | `EvaluationExpertDrawer.spec.ts` + 评测与助手全套 Vitest + `vue-tsc` + `vite build` | 已通过（2026-11-29） |
| Phase 4：全栈联调、三 Agent 真机浏览器 E2E 与收口 | Task 4 | 三端自动化回归 + 本地全栈三 Agent `/browser` 实测 + `python3 scripts/check_docs.py` | 已通过（本地全栈范围，未部署生产） |

## 三、阶段验证记录（Phase）

### Phase 1：共享底座抽取与 `eval_copilot` 模块化拆解（Task 1，2026-11-29）

- **操作**：
  1. 提取 `middlewares/in_memory_summarization.py`（`InMemorySummarizationMiddleware`、`build_in_memory_summarization`）与 `middlewares/working_memory.py`（可配置 `WorkingMemoryProfile` / `WorkingMemoryMiddleware`），并重构 `platform_assistant/working_memory.py` 与 `platform_assistant/agent.py` 复用之。
  2. 提取 `services/eval_experts_common.py` 统一 `eval_internal_post`、`safe_eval_internal_post`、`safe_calculate` 与内置 Skill 读取 helper。
  3. 将原 906 行 `eval_copilot/agent.py` 拆分为 `capabilities.py` / `prompts.py` / `schemas.py` / `approval.py` / `tools.py` / `agent.py`，移除静态 `_GRAPH_KNOWN_TOOLS` 并切至 `runtime/capabilities.py` 的 `graph_tools()`。
- **验证命令与结果**：
  - `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/test_platform_assistant.py" -q`：`19 passed`（验证共享抽离对平台助手零回归）。
  - `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py" -q`：既存 `9 passed`。
- **适用范围**：Runtime 本地单元测试（可控制/Stub 模型）。

### Phase 2：双专家深度思考、上下文防线与预算收敛升级（Task 2，2026-11-29）

- **操作**：
  1. 为 `eval_copilot` 与 `eval_diagnosis` 对齐 `probe`/执行 `EvalCopilotState` / `EvalDiagnosisState`（保留 `DeltaChannel`），通过 `apply_reasoning(..., resolve_mode("pro"))` 启用深度思考（摘要模型采用 `flash`），接入 `InMemorySummarizationMiddleware`、`ToolOutputPruningMiddleware(keep_recent=4, min_chars=4096)`、`ModelResilienceMiddleware(..., context_recovery=True)`、`RuntimeModelRetryMiddleware` 与领域 `WorkingMemoryMiddleware`。
  2. 更新 `eval_diagnosis/prompts.py` 与 `skills/trace-and-log-analysis.md` 强制简体中文、解读 `error_stage`/`safe_error_summary`；并在首轮 `/browser` 发现 303 秒流式超时后，增设并行抽样上限（1~2 个失败 `case_key`）并收紧 `ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 与 `ToolCallLimitMiddleware(run_limit=24)`。
- **验证命令与结果**：
  - `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_platform_assistant.py" -q`：`34 passed`（含 `DeltaChannel` 探针、`pro` 思考参数、中间件装配、预算参数与 `ContextOverflowError` 降级锚定回归）。
  - 早前全量联合基线回归含 `test_r0_baseline.py` 共 `49 passed`。
- **适用范围**：Runtime 本地单测（使用 `BindableFakeMessagesChatModel` 夹具）。

### Phase 3：前端统一 SSE 去重流式、共享推理折叠与编译门禁（Task 3，2026-11-29）

- **操作**：
  1. 新增共享组件 `apps/platform-web/src/components/chat/ReasoningCollapse.vue` 并同时接入 `AssistantChatView.vue` 与 `EvaluationExpertDrawer.vue`。
  2. 重构 `studio.ts` 复用 `transcript.ts` 拆分 `reasoning` 与正文、`values` 仅扫描最后一条 `user/human` 之后的本轮消息且不覆盖已有流式增量，在 `useEvalExpertChat.ts` 的 `respondInterrupt` 补全 `parseOptimizationPlans`。
  3. 针对 `/browser` 发现的文本翻倍现象，修复 `studio.ts` 与 `usePlatformAssistantSession.ts` 中对 LangChain `content-block-finish` 等非 `content-block-delta` 生命周期事件的重复消费，并在 `EvaluationExpertDrawer.spec.ts` 新增回归单测。
- **验证命令与结果**：
  - `pnpm --dir "apps/platform-web" test --run "src/modules/evaluation" "src/modules/platform-assistant"`：19 个测试文件、`82 passed`（0 failed）。
  - 目标文件 `eslint`：0 errors（1 warning 为 `AssistantChatView.vue` 既有 `v-html` 提示）。
  - `pnpm --dir "apps/platform-web" build`（含 `vue-tsc --noEmit && vite build`）：退出码 0，构建成功。
- **适用范围**：前端单测（Mock `studioService`/SSE 流）、静态类型与 Vite 构建。

### Phase 4：三端回归、本地全栈三 Agent `/browser` 实测与文档收口（Task 4，2026-11-29）

- **操作与验证命令**：
  1. `apps/platform-api/.venv/bin/pytest "apps/platform-api/tests/test_evaluation_diagnosis.py" "apps/platform-api/tests/test_evaluation_studio.py" -q`：`17 passed`。
  2. 重启本地栈 `runtime-api` 与 `runtime-worker`（`scripts/local-stack.sh` 5 项服务均为 `running` / `ready`，前端 `http://127.0.0.1:3000`），通过 `/browser` 子代理执行真实交互验证（仅访问 `http://127.0.0.1:3000`，`blocked_origins: none`）：
     - **`platform_assistant`（平台助手）**：在项目工作区完成两轮连续排查对话（第 1 轮调用内部工具与文档检索，返回简体中文结论与可点击证据徽章 `#a9f9cdf0`/`#d9316f7e`/`#389ae5ae`，`思考过程` 独立折叠；第 2 轮基于首轮上下文延续回答，保留全部历史消息与新证据 `#98d6a306`），截图见 [平台助手首轮](screenshots/01-platform-assistant-turn1.png) 与 [平台助手二轮](screenshots/02-platform-assistant-turn2.png)。
     - **`eval_copilot`（AI 出题专家）**：在项目 `助手连续链验收-1117-b1e0c2` 的 `V3 多轮澄清与安全白盒验证集` 抽屉发起新会话，调用 `list_target_capabilities`（31 个真实工具）并按规范设计 `G-DATA-09`、通过 `validate_case(graph_id="dearflow_agent")` 校验。首轮测试暴露出 `content-block-finish` 导致文本与 JSON 重复渲染 2 次（误识别 2 题）；修复后复测零重复、单次输出 1 段 JSON、`识别到 1 道候选考题`、独立折叠 `思考过程（15669 字）` 且全程 0 个 HTTP `>=400` 报错，截图见 [出题专家修复后通过](screenshots/03-eval-copilot-pass.png)。
     - **`eval_diagnosis`（AI 诊断专家）**：关联失败评测 Run `#040c171a`（`GAIA_Batch1_38题全集`）发起新会话。修复 SSE 去重前及未收紧预算前曾在第 303 秒触发 `Runtime execution failed`；在 `prompts.py` 增加并行抽样约束并收紧 `ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 后复测两轮：第 1 轮成功输出完整简体中文三层归因报告（引用真实失败数、耗时与 Span/Case 锚点）、独立折叠 `思考过程（10659 字）` 及结构化改造建议卡（`一键复制改造方案`）；第 2 轮紧扣首轮建议回答“只改 Prompt 最小改动”，Turn 1 完整保留、产出第 2 张方案卡，全程 0 错误提示与 0 个 HTTP `>=400` 请求，截图见 [诊断专家首轮通过](screenshots/04-eval-diagnosis-turn1-pass.png) 与 [诊断专家二轮追问通过](screenshots/05-eval-diagnosis-turn2-pass.png)。
  3. `python3 scripts/check_docs.py`：`Documentation checks passed.`。

## 四、整体验收记录（Final）

- **结论**：已完成（done — 覆盖本项全部批准开发范围与本地全栈三 Agent `/browser` 真机联调范围）。
- **核心验证结果汇总**：
  - `apps/runtime-service`：`34 passed`（`test_eval_diagnosis.py` + `test_eval_experts.py` + `test_platform_assistant.py`，最新编辑后执行）；早先合并 `test_r0_baseline.py` 为 `49 passed`。
  - `apps/platform-api`：`17 passed`（`test_evaluation_diagnosis.py` + `test_evaluation_studio.py`）。
  - `apps/platform-web`：Vitest 19 文件 `82 passed`、`vue-tsc --noEmit` 0 错误、ESLint 0 errors、`vite build` 成功。
  - 本地全栈 `/browser` E2E：`platform_assistant`、`eval_copilot`、`eval_diagnosis` 均完成真实多轮/工具/深度思考/结构化卡片端到端闭环（5 张实景截图留存）。
- **明确未覆盖范围（不属于本次阻塞）**：
  - 生产服务器 `sshmy1` 尚未部署本轮本地改造代码；
  - `test_platform_assistant_persistence.py` 的本地独立 PG 夹具（`ASSISTANT_LOCAL_POSTGRES_TEST=1`）未在本次单独复跑。

---

## 五、二期增量验收标准与阶段验证计划（Task 5–8）

> 约定：本节记录 2026-12-01 新增的二期「诊断专家工具预算软收口与取证提效」验收要求；阶段验证（Phase 5）与二期整体验收（Final）独立记账，不与一期已验收结论混写，不把本地夹具单测冒充真实在线模型复测。

### 1. 二期整体验收标准

1. **预算软收尾不硬杀**：模拟或实测 `eval_diagnosis` 触发工具调用上限时，不再直接覆盖全文并向用户返回英文 `Tool call limit reached: run limit exceeded`，而是提前触发收敛预警并在上限前禁用工具完成简体中文总结输出。
2. **双预算协同有效**：高并发并行工具调用场景下，模型步数预算与工具调用软预算任一逼近阈值均发出统一的 `runtime.budget.notice` 与收尾指令，不再互相遮蔽。
3. **宏观排查低步数收敛**：`cluster_run_failures` 返回的 `failing_cases` 含失败原因/分值与错误摘要且载荷有界；`calculate` 支持批量表达式，常规日志与 `waterfall` 去噪紧凑化后降低翻页频率，询问“到底都为什么失败”可在显著更少的工具轮次内收敛。

### 2. 二期阶段验证矩阵

| 阶段 | 对应任务 | 最低验证命令 / 场景 | 当前状态 |
|---|---|---|---|
| Phase 5A：工具软预算与协同预警 | Task 5 | Runtime 工具软预算同步/异步单测 + `eval_diagnosis` 装配与协调回归 | 已通过（本地可控夹具，2026-12-01） |
| Phase 5B：聚类摘要与载荷/批量工具优化 | Task 6、Task 7 | `test_evaluation_diagnosis.py`（聚类原因摘要、38 题载荷 `< 14000`、`repeat_count`）+ `test_eval_diagnosis.py` + `tests/observability` | 已通过（本地单元测试，2026-12-01） |
| Phase 5C：二期联调验证与文档收口 | Task 8 | Runtime + Platform API 联合回归 + 真实大模型全栈/`sshmy1` 复测 + `python3 scripts/check_docs.py` | 部分通过（本地自动化回归、文档校验与 `sshmy1` 三服务同步重启已过；待用户在线实测） |
| Phase 5D：跨助手软预算与链路诊断时间窗扩展 | Task 9 | Runtime（助手+双专家 `72 passed`）+ API 观测路由（`8 passed`）+ Web `TraceDiagnosticsPage.spec.ts`（`8 passed`）+ `vue-tsc`/`vite build` + `sshmy1` 三端部署 | 已通过（三端单测构建与 `sshmy1` 部署验活全通过） |

### 3. 二期阶段验证记录（Phase 5，2026-12-01）

- **范围与实现**：
  - `runtime-service`：`execution_budget.py` 新增 `SoftToolCallBudgetMiddleware`（同步/异步 `before_model`/`wrap_model_call`/`after_model` 软预警、禁用工具强收尾及顽固请求兜底中文拒绝）并与 `ExecutionBudgetMiddleware` 共享 `_collect_budget_notices`/`runtime_budget_latches`/`runtime_budget_wrapup`；`eval_diagnosis/agent.py` 切至 `SoftToolCallBudgetMiddleware(run_limit=32, warning_calls=5)`；`eval_experts_common.py` + `eval_diagnosis/tools.py` 增加 `calculate(expressions=[...])`；`prompts.py` 约束直奔聚类与按需直读 `<=1` 篇 Skill；`trace_cleaner.py` 过滤快速非错中间件 `CHAIN` Span 并收敛 `waterfall[:50]` / `events[:15]`。
  - `platform-api`：`diagnosis_cleaner.py` 为 `cluster_run_failures` 的 `failing_cases` 补齐脱敏截断 `failed_metric_reasons`（Top-3）与 `error_summary`，并增加按总字符上限动态保护（38 题重度失败全量聚类实测 `< 14000` 字符）；`clean_runtime_logs` 清理空 `None` 字段并统计 `repeat_count`。
- **实际执行命令与结果**：
  1. `apps/platform-api/.venv/bin/pytest "apps/platform-api/tests/test_evaluation_diagnosis.py" "apps/platform-api/tests/test_evaluation_studio.py" -q`：**`24 passed in 7.49s`**。
  2. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/middlewares/test_execution_budget.py" "apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_platform_assistant.py" "apps/runtime-service/tests/services/reference_agent/test_middleware_order.py" -q`：**`81 passed in 8.65s`**。
  3. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/observability" -q`：**`191 passed in 41.71s`**。
  4. `python3 "scripts/check_docs.py"`：**`Documentation checks passed.`**（稍后复检）。
  5. 二期扩展回归（Task 9，`platform_assistant`、`eval_copilot` 与链路诊断中心）：
     - `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/test_platform_assistant.py" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py" "apps/runtime-service/tests/middlewares/test_execution_budget.py" -q`：**`72 passed in 12.48s`**。
     - `apps/platform-api/.venv/bin/pytest "apps/platform-api/tests/test_observability_api.py" "apps/platform-api/tests/test_evaluation_diagnosis.py" -q`：**`8 passed in 3.44s`**。
     - `pnpm --dir "apps/platform-web" test --run "src/modules/observability/pages/TraceDiagnosticsPage.spec.ts"`：**`8 passed`**；`pnpm --dir "apps/platform-web" build`（`vue-tsc --noEmit && vite build`）：退出码 `0`（生产部署包按 `sshmy1` `.env.production` 参数重编发布至 `/www/wwwroot/agent-platform`，`web_80=200`、`8123/ok` `{"ok":true}`、`agent-platform-api`/`agent-runtime-api`/`agent-runtime-worker` 均 `active` / `NRestarts=0`）。
- **独立留存记录 / 未覆盖范围**：
  - 前置扩跑 `test_execution_budget_composition.py` 时，既有未修改的 `showcase_demo/agent.py:206` 存在 `AttributeError: 'LocalWorkspaceBackend' object has no attribute 'root'` 失败（不属于本次二期改动范围）；
  - 本次验证覆盖三端单测构建及 `sshmy1` 服务启动/端口/导入验活；真实大模型长对话效果待用户在 `sshmy1` 实测反馈。
