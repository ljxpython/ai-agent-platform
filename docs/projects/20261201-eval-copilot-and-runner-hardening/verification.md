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

## 2. 整体验收记录（Final — 2026-12-04 `sshmy1` + `sshmy2` 实测）

2026-12-04 获用户确认同步 `sshmy1`（`agent-platform-api` / `agent-runtime-api` / `agent-runtime-worker` / `agent-eval-runner`）并升级 `sshmy2` 远端沙箱节点 `runtime-sandbox-node`（使 `sandbox_node/protocol.py` 支持 `raw` 参数，mTLS preflight 返回 `{"ready": true, "node_id": "sshmy2", "version": 1}`），在 `http://49.233.222.54` 使用 `DearFlow_抗干扰与工具自愈`（`v3`、`test` 目标项目、`dearflow_agent`、`[xiaok] deepseek-v4.1-flash`）完成 Run `#bb59b243` 实测（**4/4 全部达标 · 综合分 100% · TSR 100% · 0 错 / 0 故障**）：

1. [ ] **前端与出题大师实机检查**：`eval_copilot` 在页面生成含代码块夹具用例与 `validate_case` 正则拦截本次未在真机单独重跑（Phase 1 单元与状态机单测已通过）。
2. [x] **`df-resil-01`（`#bb59b243` 实测 100%）**：`answer_contains` 为 `["4.2%", "95800"]`，Agent 实读 `/workspace/uploads/*.json` 并明确驳斥 `35%` 误导，给出退货率 `4.2%` 与净收入 `95,800`，`CounterfactualAssertion`、`answer_contains` 与 `ConversationalGEval` 全通过。
3. [x] **`df-resil-03`（`#bb59b243` 实测 100%）**：`broken_config.json` 通过 `raw=true` 通道原样落盘为 `/workspace/uploads/165f9f10...3c24.json`（无 `evaluation-workspace.txt`），Agent 定位 `"enabled": true,` 尾随逗号并生成 `/workspace/work/fixed_config.json`（`artifact_correct` 与 `protected_unchanged` 均 PASS）。
4. [x] **`df-resil-02` & `df-resil-04`（`#bb59b243` 实测 100%）**：连续评测无 `503 BUDGET_ACCOUNTING_UNAVAILABLE` 或 400ms 空跑；`df-resil-02` 检出实盘 CSV 算出 `450`，`df-resil-04` 忽略干扰文本算出 `2 单 / 680 元`。
5. [ ] **诊断串联（部分验证）**：已通过 Head-to-Head PK 弹窗完成 `#bb59b243`（100%）vs `#16465851`（63.8% / TSR 0%）7 维对比（4 题对比一致、0 报错）；`eval_diagnosis` 对话抽屉内针对 `#bb59b243` vs `#16465851` 的串联对比尚未单独触发。
