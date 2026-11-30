# 任务清单

### Task 1：后端 L3 标定汇总与 L2 标尺盘点/更新接口

**状态：** 已完成（done）。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`、`studio_service.py`、`studio_router.py`、`apps/platform-api/tests/test_evaluation_studio.py`

- [x] 实现 `list_human_reviews` 与 `GET /studio/reviews`（含汇总统计与过滤）
- [x] 实现 `list_suite_few_shots` / `update_case_few_shots` 及对应路由
- [x] 补充后端单元测试（`26 passed`）

**开发与验证进度：** 已实现并通过单测，已同步至 `sshmy1` 并重启 `agent-platform-api`。

---

### Task 2：定时巡检批次与数据分析弹窗

**状态：** 已完成（done）。
**涉及位置：** `apps/platform-web/src/modules/evaluation/components/PatrolHistoryAnalyticsDialog.vue`、`PatrolSchedulesPanel.vue`、`EvaluationStudioPage.vue`

- [x] 实现 `PatrolHistoryAnalyticsDialog.vue`（汇总 KPI、ECharts 趋势图、批次明细、详情跳转与 PK）
- [x] 接入 `PatrolSchedulesPanel.vue` 与 `EvaluationStudioPage.vue`

**开发与验证进度：** 已实现并通过 `vue-tsc` 与 `vite build`，已发布至 `sshmy1`。

---

### Task 3：L3 标定与 L2 标尺全局台账弹窗与表格徽章

**状态：** 已完成（done）。
**涉及位置：** `apps/platform-web/src/services/evaluation/studio.ts`、`components/CalibrationLedgerDialog.vue`、`components/CaseEditorPanel.vue`、`EvaluationStudioPage.vue`

- [x] 新增前端 API 调用
- [x] 实现 `CalibrationLedgerDialog.vue`（L3 台账 Tab + L2 标尺总览 Tab）与 `CaseEditorPanel.vue` 行内标尺徽章
- [x] 运行前端单测（`10 files / 46 passed`）、`vue-tsc` 与 `vite build`（`built in 52.14s`）并部署 `sshmy1`

**开发与验证进度：** 已完成全部开发、验证与线上发布。
