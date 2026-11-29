# 验收计划与验证记录：平台助手工业级改造与架构沉淀

> 约定：阶段验证（Phase）与整体验收（Final）分开记录；不得编造或提前勾选未实际执行的验证。

## 一、整体验收标准（Final Acceptance Criteria）

1. **首轮表达与思考控制**：发送含英文字段的故障诊断数据包（如 `c6ea365d` 同类 `model_call_failed` 场景），平台助手首轮即输出结构化简体中文结论，无裸露英文思维链或截断现象。
2. **故障精准定位**：在严格保持“不暴露原始堆栈、连接串、聊天正文”的前提下，助手能通过 `inspect_run_incident` / `read_run_diagnostics` 准确识别 `error_stage` 与 `safe_error_summary`（如 `stream_body` / `Upstream request failed`），不再停留在“需要人工查底层异常”。
3. **长对话稳定性与目标锚定**：在连续 20 轮以上、包含多次大体积日志/表结构返回的测试对话中，触发虚拟折叠与滚动摘要后不发生 `context_too_long` 不可恢复报错；模拟 `ContextOverflowError` 时可自动降级压缩重试，且最终仍能准确复述或围绕第 1 轮原始问题作答。
4. **前端流式与交互完整**：多轮工具调用交替期间 SSE 流式打字不丢帧、不覆盖；`reasoning` / `<think>` 内容自动收拢为折叠卡片；审批恢复流支持实时输出。
5. **跨服务安全与边界**：ACL、撤权拦截、HMAC 签名校验、PII 脱敏、敏感关键字剔除测试全通过。
6. **文档与知识交付**：`industrial-agent-core-capabilities.md` 与 `platform-assistant-industrial-practice.md` 成稿，且 `python scripts/check_docs.py` 全量通过。

## 二、阶段验证矩阵（Phase Verification Plan）

| 阶段 | 对应任务 | 最低验证命令 / 场景 | 当前状态 |
|---|---|---|---|
| Phase 1：架构文章交付 | Task 1 | 成稿审读 + `python scripts/check_docs.py` | 已通过（2026-11-29） |
| Phase 2：Runtime Prompt/韧性/上下文治理 | Task 2, Task 3 | `pytest` 覆盖 `platform_assistant`、`test_platform_assistant_persistence.py` 及溢出恢复/长对话模拟测试 | 已通过（2026-11-29，18 passed） |
| Phase 3：跨服务排障增强契约 | Task 4 | `platform-api` 与 `runtime-service` 单元及真实 HTTP HMAC 回调联调测试 + 脱敏/越权测试 | 已通过（2026-11-29，Runtime 55 passed / API 101 passed） |
| Phase 4：前端流式与折叠渲染 | Task 5 | `platform-web` Vitest 助手单测 + `vue-tsc` + `vite build` | 已通过（2026-11-29，40 passed / 0 errors） |
| Phase 5：端到端与实践沉淀 | Task 6, Task 7 | 跨进程联调 + 全套回归 + 本地全栈 `/browser` 实测 + 实践文章 + `python scripts/check_docs.py` | 部分通过（本地全栈 `/browser` 真实模型两轮实测通过；`sshmy1` 生产与 PG 持久化夹具未执行） |

## 三、阶段验证记录（Phase）

### Phase 1：架构文章交付（Task 1，2026-11-29）

- **操作**：完成 `docs/knowledge/industrial-agent-core-capabilities.md` 成稿，覆盖六大核心能力支柱、四层上下文治理与目标锚定机制、“快准排障”的三个工程代差以及生产落地核对清单。
- **验证命令与结果**：`python3 scripts/check_docs.py` 返回 `Documentation checks passed.`（退出码 0），确认全仓库无绝对路径硬编码与断链。
- **适用范围**：知识文章已完成并合入项目规划进度，不涉及产品代码运行时行为变更。

### Phase 2：Runtime Prompt / 思考控制 / 重试韧性与上下文治理（Task 2, Task 3，2026-11-29）

- **操作**：
  1. 更新 `prompts.py`（`platform-assistant-v2`）锁定简体中文回答并新增 `ASSISTANT_SUMMARY_PROMPT`。
  2. 新增 `working_memory.py` 实现 `AssistantState` 与 `WorkingMemoryMiddleware`，`approval.py` 对齐 `probe` 与执行图 State。
  3. 更新 `agent.py` 复用 `apply_reasoning` 关闭支持的思考模型输出，挂接 `RuntimeModelRetryMiddleware`、`_InMemorySummarizationMiddleware`、`ToolOutputPruningMiddleware` 及 `ModelResilienceMiddleware(context_recovery=True)`。
- **验证命令与结果**：`apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/test_platform_assistant.py -q` 返回 `18 passed`（含新增中文锚点、思考禁用、工作记忆跨轮保持及 `ContextOverflowError` 降级压缩重试用例）。
- **适用范围**：Runtime 本地单测（使用可控模型夹具），真实 PG 持久化恢复与三端联合测试将在 Phase 5 统一验证。

### Phase 3：安全异常摘要透传与聚合排障契约（Task 4，2026-11-29）

- **操作**：
  1. 在 `errors.py`、`diagnostics.py`、`query.py` 与 `platform-api` 的 `ModelFailure`/`logs.py` 打通 `error_stage` 与白名单 `safe_error_summary`（绝不导出未知异常原文）。
  2. 在 `contracts.py`、`service.py`、`capabilities.py`、`tools.py` 实现 `inspect_incident` / `inspect_run_incident` 单次聚合排障，并在 `materials.py` 优化 `search_source` 上下文切片与 `next_line`。
- **验证命令与结果**：
  - `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/test_platform_assistant.py apps/runtime-service/tests/observability/test_diagnostics.py -q`：`55 passed`
  - `apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_platform_assistant.py apps/platform-api/tests/test_platform_assistant_diagnostics.py apps/platform-api/tests/test_run_diagnostics.py -q`：`101 passed`
- **适用范围**：单元与模块联调（覆盖异常脱敏防泄密、组合排障聚合与源码切片），跨进程真实 HTTP 回调与 E2E 将在 Phase 5 补充验证。

### Phase 4：前端流式消费与推理折叠（Task 5，2026-11-29）

- **操作**：重构 `usePlatformAssistantSession.ts` 为共享 `consumeAssistantStream()`，复用 `transcript.ts` 拆分 `reasoning` 与正文，并在 `AssistantChatView.vue` 增加折叠卡片与「一键排障」摘要。
- **验证命令与结果**：
  - `pnpm --dir apps/platform-web exec vitest run src/modules/platform-assistant/`：9 文件 `40 passed`
  - `pnpm --dir apps/platform-web typecheck`：`vue-tsc --noEmit` 0 错误
  - `pnpm --dir apps/platform-web exec eslint ...`：0 errors（1 warning 为既有 `v-html` markdown 渲染）
  - `pnpm --dir apps/platform-web exec vite build`：构建成功
- **适用范围**：前端单测与构建；未在真实浏览器交互中点击验证。

### Phase 5：本地跨进程联调、全面回归与知识沉淀（Task 6, Task 7，2026-11-29）

- **操作**：
  1. 在 `assistant_validation_server.py` 与 `test_platform_assistant_diagnostics_chain.py` 加入 `inspect_run_incident` 透传 `error_stage` 与 `safe_error_summary` 的真实 HTTP HMAC 回调验证。
  2. 完成实践文章 `docs/knowledge/platform-assistant-industrial-practice.md` 撰写及仓库状态更新。
- **验证命令与结果**：
  - `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/test_platform_assistant.py apps/runtime-service/tests/test_platform_assistant_diagnostics_chain.py -q`：`20 passed`
  - `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/observability/ -q`：`189 passed`
  - `apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_platform_assistant.py apps/platform-api/tests/test_platform_assistant_diagnostics.py apps/platform-api/tests/test_run_diagnostics.py -q`：`101 passed`
  - `python3 scripts/check_docs.py`：`Documentation checks passed.`
  3. 2026-11-29 晚间随[双专家工业级改造](../20261129-eval-experts-industrial-upgrade/verification.md)在本地全栈（`http://127.0.0.1:3000`）补充完成：
     - 将无沙箱摘要与工作记忆抽离为公共底座 `InMemorySummarizationMiddleware` / `WorkingMemoryMiddleware`，并将 `AssistantChatView.vue` 推理折叠组件抽离为共享 `ReasoningCollapse.vue`，同时加固 `usePlatformAssistantSession.ts` 的 `content-block-finish` 过滤；
     - 复跑 `test_platform_assistant.py`（`19 passed`）、联合前端 Vitest（19 文件 `82 passed`）与 `vite build`；
     - 完成 `/browser` 真实模型（`deepseek-v4.1-flash`）两轮连续排障：首轮输出简体中文结构化结论、独立折叠 `思考过程` 与可点击证据徽章 `#a9f9cdf0`/`#d9316f7e`/`#389ae5ae`，二轮延续首轮上下文给出可执行建议与新证据 `#98d6a306`（截图见 [首轮截图](../20261129-eval-experts-industrial-upgrade/screenshots/01-platform-assistant-turn1.png) 与 [二轮截图](../20261129-eval-experts-industrial-upgrade/screenshots/02-platform-assistant-turn2.png)）。
- **未覆盖范围**：`test_platform_assistant_persistence.py` 本地 PG 夹具（`ASSISTANT_LOCAL_POSTGRES_TEST=1`）与 `sshmy1` 生产部署尚未执行。

## 四、整体验收记录（Final）

_当前状态为部分完成（partial）：本地代码改造、共享底座重构、单元/可观测回归、跨进程 HTTP HMAC 联调、前端构建、本地全栈 `/browser` 真实模型两轮验收及两篇知识文档已交付通过；待 `sshmy1` 生产部署窗口确认并完成线上读回后可闭环 Final。_
