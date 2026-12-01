# 验收计划与验证记录：AI 诊断大师精确供数与自适应多智能体架构升级

> 约定：阶段验证（Phase）与整体验收（Final）分开记录；不将本地可控夹具测试等同于真实在线大模型全链路与生产容量验收。

## 一、整体验收标准（Final Acceptance Criteria）

1. **精确供数与 429/503 零漏检**：单题调用 `/api/evaluation/internal/diagnosis-case-packet` 即可获取完整考题标尺、裁判扣分 `reason`、按轮还原的干净对话轨迹及前置抽取的高危异常（429/503/超时），常规正常失败不掺 `200 OK` 内网轮询心跳，默认不含冗长 `waterfall` 流水账。
2. **多题隔离防爆窗**：1～2 题小规模走单智能体直通（0 子智能体启动）；3～6 题全覆盖并行派发 `case_auditor`；>6 题按聚类桶抽样封顶 6 题；每批并发严格受 `<= 3` 限制，避免诊断自身诱发网关 429。
3. **无二手传话失真**：`case_auditor` 统一返回带 `evidence_quotes` 原话摘录的结构化 `CaseAuditReport`，主大师结合真实目标工具声明消解冲突并输出 5 段式中文报告及方案卡。
4. **底座复用与零回归**：`DelegationConcurrencyMiddleware` 下沉复用不破坏 `dearflow_agent` 既有行为；不引入不安全沙箱/写工具到只读诊断图；三端自动化单测与 `scripts/check_docs.py` 全通过。

## 二、阶段验证矩阵

| 阶段 | 对应任务 | 最低验证命令 / 场景 | 当前状态 |
|---|---|---|---|
| Phase 1：控制面单题全貌包与异常前置提取 | Task 1 | `test_evaluation_diagnosis.py`（包体组装、45 轮对话 `<=24,000` 体积控制、429/503 提取、`200 OK` 剥离、跨项目 404 隔离） | 已通过（本地夹具） |
| Phase 2：公共并发底座与 `case_auditor` 子智能体 | Task 2 | `dearflow_agent` 并发限流测试 + `case_auditor` 隔离权限、预算与 `CaseAuditReport` 结构化输出单测 | 已通过（本地夹具） |
| Phase 3：主大师自适应分流与 Reduce 统合 | Task 3 | `test_eval_diagnosis.py`（`1` 题直通 `0 task` / `5` 题分批并行 `<=3` 并发 / `DeltaChannel` 与中间件挂载） | 已通过（可控模型仿真） |
| Phase 4：前端进度胶囊、三端回归与真模型实测 | Task 4 | 三端自动化回归 + 真实在线模型 5 题（含 429/503）混合失败全覆盖实测 + `python3 scripts/check_docs.py` | 部分完成（自动化与构建全通；真实模型实测待运行） |

## 三、阶段验证记录（Phase）

### Phase 1（`platform-api` 单题全貌包与路由鉴权）
- **命令**：`apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_diagnosis.py apps/platform-api/tests/test_evaluation_studio.py -q`
- **结果**：`27 passed in 11.59s`
- **核验要点**：
  - `test_clean_runtime_logs_strips_internal_polling_200_ok_even_in_all_level` 确认即便 `level="ALL"` 也会剥离 `GET /threads/... 200 OK` 及 `httpx` 内网轮询心跳，保留 HTTP `503` 高危异常；
  - `test_build_case_diagnosis_packet_preserves_rubric_errors_and_caps_24k` 确认 45 轮长对话包体压缩控制在 `<= 24,000` 字符、超长工具返回保留中间 `HTTP 429` 异常行与完整裁判 `reason`、`observation_id` 与密钥脱敏；
  - `test_internal_diagnosis_case_packet_route_and_cluster_estimate` 与 `test_diagnosis_internal_routes_bypass_bearer_auth_with_hmac` 确认 `auth_context.py` 放行、跨项目 `404` 隔离、聚类返回 `estimated_packet_chars`、且 `compact_metrics_summary` 不夹带 `waterfall`。
- **边界**：基于内存 SQLite 与 Fake Gateway 断言，未连接真实线上 Loki 集群。

### Phase 2 & 3（`runtime-service` 公共并发底座、`case_auditor` 与 Lead 自适应调度）
- **命令 1（最后修改后全量重跑）**：`apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py apps/runtime-service/tests/middlewares/test_execution_budget.py -q`
  - **结果**：`47 passed, 6 warnings in 13.19s`（覆盖 `make_case_auditor_tools` 物理隔离、`DelegationConcurrencyMiddleware(max_concurrent=3)` 5 路限流峰值严格 `== 3`、`case_auditor` 识别 HTTP 429 并输出合法 `CaseAuditReport`、Lead `1` 题直通 0 次 `task` 与 `5` 题同回合并行剖析并发峰值 `<= 3`）。
- **命令 2（公共底座兼容验证）**：`apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py apps/runtime-service/tests/middlewares/test_execution_budget.py apps/runtime-service/tests/services/dearflow_agent/test_subagents.py -k "eval_diagnosis or diagnosis or budget or concurrency" -q`
  - **结果**：`48 passed, 5 deselected, 6 warnings in 8.34s`（包含 `test_delegation_concurrency_allows_three_and_queues_fourth`）。
- **既有用例观察（未修改无关代码）**：完整运行 `dearflow_agent/test_subagents.py` 时，原有 `test_parallel_children_are_isolated_and_follow_parent_cancel[...]` 4 项因当日 `CurrentDateMiddleware` 注入 `<current_date>2026-12-01 UTC</current_date>` 导致其旧断言失败；属既有用例漂移，与 `DelegationConcurrencyMiddleware` 迁移无关。
- **边界**：智能体与子智能体交互使用可控 `BindableFakeMessagesChatModel` 仿真，`>6` 题分桶策略在 `SYSTEM_PROMPT` 与 `ToolCallLimitMiddleware(run_limit=8)` 落实但尚未执行真实大模型端到端跑测。

### Phase 4（`platform-web` 前端状态提示与全栈构建）
- **命令**：`pnpm --dir apps/platform-web exec vitest run src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts src/modules/evaluation/EvaluationStudioPage.spec.ts && pnpm --dir apps/platform-web build`
- **结果**：`Test Files 2 passed (2)`, `Tests 19 passed (19)`；`vue-tsc --noEmit && vite build` 成功退出 0（`✓ built in 49.81s`）。
- **核验要点**：验证 `consumeExpertSseResponse` 在 SSE `updates` 识别 5 个并行 `task` 调用并触发 `onToolActivity`、`EvaluationExpertDrawer.vue` 显示 `"正在并行剖析 5 道失败用例（case_auditor 每批 ≤ 3 并发）..."` 且流式完成后自动清零瞬态提示。

## 四、整体验收记录（Final）

*部分完成（partial）：三端代码改造与本地自动化测试已全部通过，尚缺真实在线大模型启动 5 题以上全覆盖（含 429/503 场景）端到端实测与人工确认，暂不宣称整体验收完成。*
