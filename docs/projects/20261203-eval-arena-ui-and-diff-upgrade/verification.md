# 验证记录

## 1. 验收范围与要求

- **后端契约**：`compare_runs` 返回原有字段完全兼容，同时正确产出 `tool_events`、`simulation`、`tool_diff` 与 `macro_summary`（含 `metric_diffs` 与 `win_tie_loss`），且跨项目越权访问仍返回 404。
- **前端打擂大厅**：默认仅展开第 1 个评测集；点击评测集整行可展开/收起；支持评测集下拉、关键词搜索、聚类/时间流水视图切换；同 `matrix_group_id` 正确聚合；勾选 1～4 场高亮卡片并弹出底部悬浮对比栏。
- **前端取证与深度对比**：单场取证展示子指标得分卡与题目对照摘要；深度对比弹窗展示 4 联战局卡、L1/L2 子指标差分、可折叠胜负榜、显式裁判理由与工具链归因 Diff；无控制台报错、TypeScript 类型检查与生产构建通过。
- **真实环境边界**：本地阶段验证使用 SQLite 内存库 / Vitest 组件挂载与 Mock；尚未执行独立栈真实浏览器端到端验收。

---

## 2. 阶段验证记录（Phase）

### 2026-12-03 · Task 1：后端对比契约扩展与单测

- **范围**：`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py` 与 `apps/platform-api/tests/test_evaluation_studio.py`（SQLite 内存库 + TestClient）。
- **执行**：`cd apps/platform-api && uv run pytest tests/test_evaluation_studio.py -q`
- **结果**：`21 passed in 14.99s`；新增 `test_compare_runs_includes_tool_diff_and_macro_metric_diffs` 验证 `tool_diff`（`jaccard_similarity=0.3333`、共有/独占工具及无工具时 `1.0`）、精简版 `tool_events` 剥离巨型输出字段、`macro_summary.metric_diffs` 与 `win_tie_loss`。
- **未覆盖**：`ruff` 在当前 `.venv` 中未安装，未能执行后端 Python linter；未连接真实 PostgreSQL 实库。

### 2026-12-03 · Task 2–Task 4：前端单元测试、ESLint 与生产构建

- **范围**：`apps/platform-web` 评测中心全部模块（`src/modules/evaluation`）及 10 个新增/改动源文件。
- **执行**：
  - `cd apps/platform-web && pnpm test:run src/modules/evaluation`
  - `cd apps/platform-web && pnpm exec eslint src/services/evaluation/studio.ts src/modules/evaluation/EvaluationStudioPage.vue src/modules/evaluation/utils/runMetrics.ts src/modules/evaluation/components/FloatingCompareDock.vue src/modules/evaluation/components/MatrixGroupCard.vue src/modules/evaluation/components/MultiRunMatrixOverview.vue src/modules/evaluation/components/RunResultsPanel.vue src/modules/evaluation/components/RunEvidenceDetail.vue src/modules/evaluation/components/ComparisonPkDialog.vue src/modules/evaluation/components/TaskHallOptimization.spec.ts`
  - `cd apps/platform-web && pnpm build`（包含 `vue-tsc --noEmit && vite build`）
- **结果**：
  - Vitest：`11 passed (11)` 测试文件、`64 passed (64)` 用例全通过（其中 `TaskHallOptimization.spec.ts` 13 项覆盖首组默认展开及状态保留、`matrix_group_id` 聚合、底部悬浮对比栏、`metrics_breakdown` 得分卡、4 联战局卡与工具轨迹 Diff）。
  - ESLint：`No issues found`。
  - 构建：`vue-tsc --noEmit` 0 错误，`vite build` 成功（`built in 49.74s`）。
- **未覆盖**：前端单测中 ECharts 与部分弹窗/网络请求使用测试桩与 Mock 数据，未在真实浏览器针对线上或本地隔离栈运行 `/browser` 端到端。

---

## 3. 整体验收记录（Final）

- **状态**：待补验（当前本地开发与自动化阶段验证均已通过，待本地隔离栈或线上部署后执行真实浏览器与真实对比数据 Final 验收）。
