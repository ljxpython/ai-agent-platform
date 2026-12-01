# 任务清单：出题大师防呆校验与 eval-runner 评测执行/断言根因治理

> **状态约定：** 任务勾选只用 `[ ]` / `[x]`；阶段验证与线上真机整体验收（Final）分开记录。
> **当前进度：** Phase 1（Task 1–Task 2）与 Phase 2（Task 3–Task 4）编码及阶段自动化验证已全部完成；待用户授权部署后执行 Final 真机与大模型整体验收。

---

### Task 1：加固 AI 出题大师（`eval_copilot`）草稿校验与防呆规范

线上发现出题校验缺口：`validate_case_draft` 未校验 `answer_contains` 是否为空或错写正则元字符、未识别旧题的 `metadata.fixture` 导致误报未声明占位符，也缺少“禁写工具 vs 产物断言”“必需 vs 禁用工具重叠”等常见语义互斥检查。本任务在服务端出题工具层兜住这些低级配置错误，并同步修正内置出题指南。

**状态：** 已完成（done，Phase 1 本地单测已通过；待后续整包部署后作线上页面复核）。
**完成标准：** `validate_case_draft` 能精准拦截空 `answer_contains` 及正则陷阱（按边界 1 选项 A 直接 `error` 拦截）、兼容识别 `metadata.fixture` 与字典形态 `delayed_fixtures`、报出 4 类语义互斥错误/告警，并有完整 `pytest` 单测覆盖。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/skills/case-v3-schema.md`
- `apps/runtime-service/tests/services/test_eval_experts.py`

- [x] 补齐 `answer_contains` 校验逻辑（选中该指标时要求非空列表，并直接以 `error` 拦截正则元字符，对千位逗号数字给出规范提示）
- [x] 扩展 `_collect_declared_fixtures` 兼容 `metadata.fixture` 与字典形态 `delayed_fixtures`，避免老用例修改时误报 `undeclared_fixture_placeholders`
- [x] 增加语义互斥校验：`no_write` / 禁用 `write_file` 与非 `absent` 产物冲突、`required` 与 `forbidden` 工具重叠、无夹具却选 `protected_unchanged`、产物路径覆盖 `/workspace/uploads/`
- [x] 同步更新 `metrics-and-anti-pitfalls.md` 与 `case-v3-schema.md` 出题 Skill 说明
- [x] 补充 `test_copilot_validates_answer_contains_metadata_fixture_and_conflicts` 并随 `test_eval_experts.py` 全部跑通

**开发与验证进度：** 已实施完成并通过验证：在 [schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) 实装 `_REGEX_SYNTAX_RE`、`_COMMA_NUMBER_RE` 与 `_collect_declared_fixtures()` 并更新两份内置 Skill，运行 `apps/runtime-service/tests/services/test_eval_experts.py` 共 `9 passed`（详情见 [verification.md](verification.md)）。线上 `eval_copilot` 对话流抽查待后续获批部署后纳入 Final。
**下一步：** 待整单获批部署至目标环境后做页面端复验。

---

### Task 2：修复前端 `eval_copilot` 候选题目卡片解析（`parseCandidateCases`）

用户与 `eval_copilot` 对话生成多题或带 JSON 示例的 `fixture` 题目时，前端 `parseCandidateCases` 仍使用正则截取 ```` ```json ````，会在字符串内嵌套代码块围栏时截断 JSON、导致「采纳为用例」卡片静默消失。本任务复用同文件已验证过的词法状态机 `extractJsonCandidates` 彻底修复该解析缺陷。

**状态：** 已完成（done，Phase 1 Vitest 单测、类型检查与 Vite 构建已通过）。
**完成标准：** `parseCandidateCases` 使用 `extractJsonCandidates` 解析单题对象、`{ cases: [...] }` 包装与 `[...]` 数组候选；当生成用例字符串中内嵌 ```` ```json ... ``` ```` 时仍能完整渲染候选卡片，并经 Vitest 单测和 `vue-tsc` 验证通过。
**涉及位置：**
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts`

- [x] 升级 `extractJsonCandidates` 支持顶层 `{` 与 `[` 围栏及原始 `case_key`/`cases`/`case` 块，将 `parseCandidateCases` 切换为词法状态机解析并保留 `schema_version` / `required_capabilities` / 顶层 `fixture` / `metadata` 并按 `case_key` 去重
- [x] 新增 `EvaluationExpertDrawer.spec.ts` 回归测试，覆盖数组及 `{ cases: [...] }` 内嵌 ```` ```json ```` 字符串围栏的用例提取
- [x] 运行 `platform-web` 评测相关 Vitest、`vue-tsc --noEmit` 与 `vite build` 全部通过

**开发与验证进度：** 已实施完成并通过验证：`EvaluationExpertDrawer.spec.ts`（13 项）与 `EvaluationStudioPage.spec.ts`（8 项）共 `21 passed`，`vue-tsc --noEmit` 与 `vite build` 均正常退出（详情见 [verification.md](verification.md)）。
**下一步：** 待用户授权发布前端静态包至生产网关。

---

### Task 3：对齐 `eval-runner` 的 `answer_contains` 断言标准化与测试夹具归一化

线上 `df-resil-01` 被测 Agent 已答出 `4.2%` 和 `**95,800**`（裁判评为 1.0），却因 `rules.py` 仅做原始字面子串比对及用例期望值写成了 `"95[,]?800"` 导致误判 `0.0`；同时 `worker.py` 未把 `turns[0].fixture` / `metadata.fixture` 与顶层 `fixture` 统一归集，导致多发一次 `thread_setup` 并错误生成占位文件 `evaluation-workspace.txt`。

**状态：** 已完成（done，Phase 2 本地 `eval-runner` 单测全部通过；线上重跑 `#16465851` 同款套件待部署后验收）。
**完成标准：** `rules.py` 按边界 1 选项 A 完成轻标准化升级，正负例回归完备；`worker.py` 在 Turn 0 前统一合并全部静态夹具，真实夹具存在时不生成多余 `evaluation-workspace.txt`；仓库示例题集与新口径一致。
**涉及位置：**
- `apps/eval-runner/src/eval_runner/scorers/rules.py`
- `apps/eval-runner/src/eval_runner/worker.py`
- `apps/eval-runner/src/eval_runner/domain/contracts.py`
- `apps/eval-runner/datasets/dearflow_real/03_dearflow_resilience_recovery.json`
- `apps/eval-runner/tests/test_eval_runner.py`

- [x] 在 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 实装 `normalize_answer_text`（NFKC 全角转半角、去除成对加粗 `**`/`__`、去除数字内部千位分隔逗号），并补充 `**95,800**`/全角正例与错数负例测试
- [x] 在 [contracts.py](../../../apps/eval-runner/src/eval_runner/domain/contracts.py) 为 `Case` 补齐 `metadata` 字段保留，并在 [worker.py](../../../apps/eval-runner/src/eval_runner/worker.py) 于 Turn 0 前合并 `metadata.fixture`、`case.fixture`、`turns[0].fixture` 为单次 `thread_setup`（不再触发 `ensure_workspace=True`）
- [x] 核查 `apps/eval-runner/datasets/` 全量 `answer_contains` 用例，确认全部为纯净关键字格式（`df-resil-01` 本仓原文即 `["4.2%", "95800"]`；线上 `sshmy1` 历史手工修改版重跑前需人工同步改回）
- [x] 运行 `apps/eval-runner/tests/test_eval_runner.py` 全部通过（27 passed）

**开发与验证进度：** 已实施完成并经 `pytest` 全量验证（详情见 [verification.md](verification.md)）。
**下一步：** 待用户授权部署 `eval-runner` 并复核线上 `DearFlow_抗干扰与工具自愈` 版本中 `df-resil-01` 的 `answer_contains` 字段无 `"95[,]?800"` 残留。

---

### Task 4：消除 `422` 夹具静默吞错、透传 `503` 错误详情并根除后台提取导致的账务假性 `unverifiable`

线上 `df-resil-03` 因故意损坏的 `broken_config.json` 触发 `runtime-service` `422` 而被 `platform-api` 静默吞掉；`df-resil-02`/`df-resil-04` 因连续评测触发 `BudgetService.preflight()` 抛出 `503 BUDGET_ACCOUNTING_UNAVAILABLE` 而被 `eval-runner` 吞掉错误正文显示 `error: None`。经进一步深度排查 `sshmy1` 的 `runtime_usage_calls` 与源码，确认为后台 `memory_extraction` 与主图共用租约回收周期导致其调用期间租约被提前删除。本任务从“夹具安全通道 + 失败快速暴露 + 租约回收修补 + 503 重试透传”四层全链路收口。

**状态：** 已完成（done，四端实现及本地单元/HTTP 故障注入测试已全部通过；线上 `sshmy1` 真机与大模型重跑待后续获批执行）。
**完成标准：** 故意损坏的 `.json` 评测夹具可通过内部受控 `raw=true` 保持 `.json` 扩展名安全落盘，常规用户上传仍严格拦截 `422`；夹具预置失败不再返回假 `200`，直接阻断运行并输出明确失败原因；`execute_turn` 具备 `503` 同幂等键 3 次退避重试且不再丢失状态码/错误码/`request_id`；`RuntimeUsageCallback._finish_collection` 不再提前释放仍在运行中的后台 `auxiliary` 模型调用租约。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/workspace/documents.py` 与 `apps/runtime-service/src/runtime_service/http/documents.py`
- `apps/runtime-service/src/runtime_service/observability/usage.py`
- `apps/platform-api/src/platform_api/adapters/langgraph/runtime_gateway_upstream.py`、`apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py` 与 `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/eval-runner/src/eval_runner/targets/sse_probe.py`、`apps/eval-runner/src/eval_runner/targets/platform_client.py`、`apps/eval-runner/src/eval_runner/worker.py` 与 `apps/eval-runner/src/eval_runner/engine/concurrent_runner.py`
- `apps/runtime-service/tests/test_workspace_http.py`、`apps/runtime-service/tests/runtime/test_run_completion.py`、`apps/platform-api/tests/test_evaluation_studio.py` 与 `apps/eval-runner/tests/test_eval_runner.py`

- [x] 只读排查 `sshmy1` 数据库 `runtime_usage_calls` 与 `usage.py`，实锤 `df-resil-02`（`17:28:00.368`）与 `df-resil-04`（`17:29:16.128`）触发 `503` 时均恰有前一轮的后台 `auxiliary`/`memory_extraction` 调用在运行，根因系 `RuntimeUsageCallback._finish_collection()` 在主图结束后循环 `release()` 提前删除了仍在跑的后台调用租约，导致 `ledger.status()` 误判 `l.expires_at IS NULL`；已在 `_finish_collection()` 修复并补齐单测
- [x] 在 `runtime-service` `PUT /uploads/{sha256}` 与 `validate_document()` 新增仅向内部评测流程开放的 `raw=true` 通道，在 `platform-api` `internal_thread_setup` 启用 `raw=True` 并彻底移除吞错 `except Exception: continue`，失败统一结构化抛出 `422 eval_fixture_setup_failed`
- [x] 在 `eval-runner` `platform_client.py` / `sse_probe.py` / `worker.py` / `concurrent_runner.py` 实现 `SseProbeResult.error_message`、HTTP 状态码/`{code, message}`/`request_id` 完整解析、`503` 复用固定 `idempotency_key` 最多 3 次退避重试（`1s / 2s / 4s`，绝不重试 `429`）、`thread_setup` fail-fast 中止及 `results["error"]` 落库透传
- [x] 补齐并通过 `runtime-service`、`platform-api`、`eval-runner` 全部故障注入与契约测试（具体用例与结果见 [verification.md](verification.md)）

**开发与验证进度：** 本地编码及单元/HTTP 故障注入验证已全部完成（`eval-runner` `27 passed`、`platform-api` `27 passed`、`runtime-service` 目标回归 `49 passed` 含新增 `raw=true`/`422` 与租约保护测试，注：`test_workspace_http.py` 存在与本改动无关的既有失败 `test_dear_artifact_types_errors_and_scope`）。
**下一步：** 待用户授权将四端代码同步部署至 `sshmy1`，并在评测中心重跑 `DearFlow_抗干扰与工具自愈` 完成 Final 整体验收。
