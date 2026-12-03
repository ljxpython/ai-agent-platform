# 任务清单

> 进度唯一来源。按 Task 1 → Task 4 顺序推进。

---

### Task 1：扩展 `platform-api` 对比接口契约与单元测试

用户在「用例胜负榜」和「宏观概览对决」需要看到 Agent 工具调用轨迹重合度与 L1/L2 各子指标差分，当前后端 `compare_runs` 未返回 `tool_events`、`simulation`、`tool_diff` 与 `macro_summary.metric_diffs`。

**状态：** 已完成（done）。
**完成标准：** `GET /api/evaluation/studio/runs/compare` 在保持原有字段兼容的前提下返回 `tool_events`、`simulation`、`tool_diff` 与 `macro_summary`，且相关后端单测通过。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`、`apps/platform-api/tests/test_evaluation_studio.py`

- [x] `_serialize_compare_side` 增加 `tool_events` 与 `simulation` 提取
- [x] 在 `studio_service.py` 实现工具轨迹归因计算 helper（`jaccard_similarity`、`shared_tools`、`baseline_unique_tools`、`candidate_unique_tools`）与子指标差分汇总（`macro_summary.metric_diffs` 及 `win_tie_loss`）
- [x] 在 `test_evaluation_studio.py` 补充工具轨迹 Diff、无工具空态与指标差分断言并运行 `pytest` 验证

**开发与验证进度：** 已完成后端 `studio_service.py` 增量扩展与契约测试补齐；执行 `uv run pytest "tests/test_evaluation_studio.py" -q` 实测 `21 passed`。
**下一步：** 已推进至 Task 2（前端打擂任务大厅重构）。

---

### Task 2：重构打擂任务大厅（默认折叠、筛选双视图、矩阵聚合与底部悬浮对比栏）

用户在打擂任务大厅当前会看到所有评测集默认全展开、缺少搜索与时间流水视图、多模型矩阵打擂散落成单条，且勾选对比时没有底部悬浮操作栏。

**状态：** 已完成（done）。
**完成标准：** 首次加载仅展开第 1 个评测集且头部整行可点折叠；工具栏支持题库/关键词筛选、聚类/时间流水视图切换与发起新打擂；同 `matrix_group_id` 聚合成战报主卡；支持勾选 1～4 场并由底部悬浮栏发起对比或 AI 诊断。
**涉及位置：** `apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/utils/runMetrics.ts`、`apps/platform-web/src/modules/evaluation/components/FloatingCompareDock.vue`、`apps/platform-web/src/modules/evaluation/components/MatrixGroupCard.vue`、`apps/platform-web/src/modules/evaluation/components/RunResultsPanel.vue`

- [x] 更新 `studio.ts` 类型定义以匹配后端新增 `tool_events`、`tool_diff`、`macro_summary` 字段
- [x] 在 `RunResultsPanel.vue` 实现首组默认展开（轮询不覆盖用户折叠）、整行可点头部、金杯最优分胶囊与工具栏筛选/双视图
- [x] 抽离 `MatrixGroupCard.vue` 按 `matrix_group_id` 聚合多模型并行打擂，支持切换查看成员取证与组内一键对比
- [x] 抽离 `FloatingCompareDock.vue` 并联动左侧自定义勾选框与右侧「+ 对比 / ✓ 已选对比」按钮，支持 1～4 场选中高亮与底部悬浮操作栏

**开发与验证进度：** 已完成编码实现与 Vitest 行为验证（首组默认展开保留用户折叠态、`matrix_group_id` 聚合与 `FloatingCompareDock` 均已通过测试），ESLint 与 `vue-tsc` 通过，详见 [verification.md](verification.md)。
**下一步：** 已推进至整体验收准备（待按需启动本地全栈或部署后做真实浏览器 Final 复验）。

---

### Task 3：升级单场取证展开与多维深度对比弹窗

用户展开单场打擂希望先看到各指标得分与核心答案对照，进入深度对比弹窗希望看到战局 KPI 四联卡、可折叠的逐题胜负榜、显式裁判理由以及 Agent 工具调用链 Diff。

**状态：** 已完成（done）。
**完成标准：** `RunEvidenceDetail.vue` 展示 `metrics_breakdown` 得分卡并在题单层直接呈现黄金答案 vs 模型回答（可展开全文）；`ComparisonPkDialog.vue` 支持 2～4 场矩阵总览 + 1v1 精细对比（含战局四联卡、子指标差分、可折叠用例胜负榜、工具轨迹重合/独占归因及显式裁判理由）。
**涉及位置：** `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue`、`apps/platform-web/src/modules/evaluation/components/MultiRunMatrixOverview.vue`、`apps/platform-web/src/modules/evaluation/components/ComparisonPkDialog.vue`、`apps/platform-web/src/modules/evaluation/EvaluationStudioPage.vue`

- [x] 升级 `RunEvidenceDetail.vue`：增加 `metrics_breakdown` 指标得分卡与题单折叠层紧凑对照区（黄金答案 vs 模型回答 + 展开全文）
- [x] 升级 `ComparisonPkDialog.vue`：支持可选传入 2～4 场 `selectedRunIds` 展示 `MultiRunMatrixOverview` 多模型矩阵总览表，增强顶栏选择器标签（含模型名与综合分）
- [x] 升级 `ComparisonPkDialog.vue` Tab 1（4 联战局 KPI 卡 + L1/L2 子指标差分矩阵）与 Tab 2（默认折叠单行列表 + 展开双列工具链归因 + 显式裁判理由）

**开发与验证进度：** 已完成全部组件编码、Vitest 组件测试（`RunEvidenceDetail` 指标卡与对照、`ComparisonPkDialog` 4 联 KPI + 工具重合 33% + 显式裁判理由）、ESLint 与生产构建，详见 [verification.md](verification.md)。
**下一步：** 待真实浏览器端到端复验。

---

### Task 4：补充/更新单元测试并执行全量静态检查与文档校验

改动跨越前后端多个组件与接口，需验证行为符合预期、存量测试兼容且文档无违禁绝对路径。

**状态：** 已完成（done）。
**完成标准：** `platform-api` 评测单测通过；`platform-web` 评测单测（含新增折叠/悬浮对比/矩阵聚合/工具 Diff 用例）、`vue-tsc`、`vite build` 全部通过；`python scripts/check_docs.py` 校验通过，并更新 `docs/CONTEXT.md` 与 `docs/FEATURES.md`。
**涉及位置：** `apps/platform-web/src/modules/evaluation/components/TaskHallOptimization.spec.ts`、`apps/platform-api/tests/test_evaluation_studio.py`、`docs/CONTEXT.md`、`docs/FEATURES.md`、`docs/CHANGELOG.md`

- [x] 补充覆盖评测集默认折叠、悬浮对比栏、`matrix_group_id` 聚合、单场指标卡及深度对比工具轨迹 Diff 的前端 Vitest 用例
- [x] 运行 `platform-api` 目标 `pytest` 与 `platform-web` `vitest` / `eslint` / `vue-tsc` / `vite build`
- [x] 运行 `python scripts/check_docs.py` 校验文档规范，更新 `CONTEXT.md` / `FEATURES.md` / `CHANGELOG.md`

**开发与验证进度：** 后端 `test_evaluation_studio.py` 21 passed；前端 `src/modules/evaluation` 11 文件 65 passed、ESLint 0 issues、`vue-tsc` 0 错误、`vite build` 成功；文档检查已同步更新，详见 [verification.md](verification.md)。
**下一步：** 已完成 `sshmy1` 生产部署与 `/browser` 全链路（含标准答案去重、折叠态内联附件预览下载与显式失败归因）真实样本验收收口。
