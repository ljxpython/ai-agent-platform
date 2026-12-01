# 验收记录：出题大师防呆校验与 eval-runner 执行断言治理

> **验证原则：** 单元测试/Mock 故障注入（阶段验证 Phase）与真实环境/大模型重跑（整体验收 Final）严格分开记录，不混淆边界。线上部署与生产重跑须单独获得用户明确批准再执行。

---

## 1. 阶段验证记录（Phase Verification）

### 2026-12-01 · Phase 1–2 四端本地实现与自动化测试验证

- **范围：** 本地工作区 `runtime-service`、`platform-api`、`platform-web` 与 `eval-runner` 最新改动代码；所有单元测试与 HTTP ASGI 测试（未触及线上数据库与真实大模型计费）。
- **结论：** Task 1–Task 4 所涉及全部新增行为与针对性回归测试均通过；`runtime-service` 既有无关历史用例 `test_dear_artifact_types_errors_and_scope` 因 `/workspace/outputs/` 错误码基线差异（`file_not_found` vs `artifact_not_found`）失败，已在范围外剥离并如实记录。

#### 1) `platform-web`（对应 Task 2）
- **命令：**
  - `pnpm --dir "apps/platform-web" exec vitest run "src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts" "src/modules/evaluation/EvaluationStudioPage.spec.ts"`
  - `pnpm --dir "apps/platform-web" exec vue-tsc --noEmit`
  - `pnpm --dir "apps/platform-web" exec vite build`
- **结果：** `EvaluationExpertDrawer.spec.ts`（13 项，含新增 `parseCandidateCases` 在 `fixture`/题干含 ```` ```json ```` 时完整提取数组与 `{ cases }` 用例）与 `EvaluationStudioPage.spec.ts`（8 项）全部通过，总计 **2 files, 21 passed**；`vue-tsc --noEmit` 0 错误；`vite build` 成功输出生产构建包。

#### 2) `eval-runner`（对应 Task 3 & Task 4）
- **命令：** `apps/eval-runner/.venv/bin/pytest "apps/eval-runner/tests/test_eval_runner.py" -q`
- **结果：** **27 passed in 1.18s**（无跳过、无放松断言），验证覆盖：
  - `answer_contains` 对 `**95,800**` 与全角 `９５，８００` 正常通过，对 `95,801` 严格拒判；
  - `InternalExecutionClient.execute_turn` 连续 `503 BUDGET_ACCOUNTING_UNAVAILABLE` 时按 `[1.0, 2.0]` 退避且保持同一 `idempotency_key` 成功恢复；遇到 `429 BUDGET_LIMIT_EXCEEDED` 零重试并把 `[http_429] BUDGET_LIMIT_EXCEEDED ... (request_id=...)` 写入 `error_message`；
  - `worker.py` 合并 `turns[0].fixture` 与 `metadata.fixture` 为单次 `thread_setup(ensure_workspace=False)`，夹具失败立即中止不调被测 Agent；`ConcurrentEvalRunner` 正确将 `Evidence.errors` 写入 `results["error"]`。

#### 3) `platform-api`（对应 Task 4）
- **命令：** `uv --directory "apps/platform-api" run python -m pytest "tests/test_evaluation_studio.py" "tests/test_runtime_gateway_files.py" -q`
- **结果：** **27 passed in 12.12s**，验证 `internal_thread_setup` 上传普通文档夹具时透传 `raw=True` 至网关，且下游抛出 `422 invalid_document` 时结构化返回 `422 eval_fixture_setup_failed` 不再吞错返 `200`。

#### 4) `runtime-service`（对应 Task 1 & Task 4）
- **命令 1（首次含全文件）：** `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_workspace_http.py" "apps/runtime-service/tests/runtime/test_run_completion.py" -q`
  - **结果：** `38 passed, 1 failed`（失败项为既有用例 `test_dear_artifact_types_errors_and_scope` 在 `test_workspace_http.py:177` 期望 `'artifact_not_found'` 而当前输出 `'file_not_found'`）。
- **命令 2（叠加 `eval_diagnosis` 回归并剥离上述既有失败）：** `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/services/eval_diagnosis/" "apps/runtime-service/tests/runtime/test_run_completion.py" "apps/runtime-service/tests/test_workspace_http.py" -k "not test_dear_artifact_types_errors_and_scope" -q`
  - **结果：** **49 passed, 1 deselected in 10.53s**，验证 `validate_case_draft`（`answer_contains` 空列表/正则拦截、`metadata.fixture` 兼容、`no_write`/工具交集冲突）、`PUT /uploads/{sha256}`（无 `raw` 时 `422`，`raw=true` 时保持 `.json` 后缀 `200` 落盘）以及 `RuntimeUsageCallback._finish_collection` 保留活跃后台 `auxiliary` 调用租约。

---

## 2. 整体验收记录（Final — 待授权部署后实测）

待用户授权部署至目标环境后，以套件 `DearFlow_抗干扰与工具自愈` 作为回归靶标核对以下 5 项实测锚点（当前均**未验证**）：

1. [ ] **前端与出题大师实机检查**：在页面用 `eval_copilot` 生成包含代码块夹具的用例，确认卡片正常渲染且 `validate_case` 拦下正则形态 `answer_contains`。
2. [ ] **`df-resil-01`**：Agent 算出 `4.2%` 与 `95,800` 后，`answer_contains` 与 `ConversationalGEval` 同向通过（注意先核查线上版本中是否已将手工改坏的 `"95[,]?800"` 恢复为 `"95800"`）。
3. [ ] **`df-resil-03`**：`broken_config.json` 真实写入 `/workspace/uploads/*.json` 且无干扰性 `evaluation-workspace.txt`，Agent 可定位尾随逗号并生成合法 `/workspace/work/fixed_config.json`。
4. [ ] **`df-resil-02` & `df-resil-04`**：因后台 `memory_extraction` 租约不再被提前清除，连续评测不再出现 400ms 空跑 `run_id=null` / `error: None` 现象；即使人工注入阻断，`error` 字段亦可直观可读。
5. [ ] **诊断串联**：用 `eval_diagnosis` 对新跑 Run 与历史 Run `#16465851` 对比（不覆写 `#16465851` 历史数据），确认全部阻断闭环。
