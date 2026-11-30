# 设计方案：定时巡检批次分析与 L3 标定/L2 标尺台账

## 1. 定时巡检批次与数据分析（前端为主，复用现有 Run 列表数据）

- 现有 `GET /api/evaluation/studio/runs` 已返回 `trigger_type`、`patrol_schedule_id`、`patrol_name`、`gate_exit_code`、`summary_metrics`、`created_at`、`finished_at` 等完整字段。
- 新增 `PatrolHistoryAnalyticsDialog.vue`：
  - 按 `patrol.id` 过滤 `runs`，计算并展示汇总指标（总场次、门禁通过率、平均综合分、平均首 Token TTFT、累计成本）。
  - 使用 ECharts 渲染历次巡检的 **综合分（%）/ TSR（%）与平均 TTFT（ms）趋势图**。
  - 展示该巡检规则的全部历史批次明细表，支持点击某一场跳转到「打擂任务大厅」查看详情，以及勾选任意两场直接触发 PK 对比。
- 在 `PatrolSchedulesPanel.vue` 的每条巡检规则卡片增加 **「批次与分析 (N 场)」** 按钮（点击规则标题也可打开）。

## 2. L3 人工抽检标定与 L2 标尺全局台账

### 2.1 后端接口（`apps/platform-api`）

1. **L3 标定台账查询**：`GET /api/evaluation/studio/reviews`
   - 支持可选查询参数：`suite_id`、`run_id`、`verdict`（`pass` | `fail`）、`override_only`（仅看 `aligned_with_judge == False`）。
   - 返回当前项目有权限访问的（`owner_project_id == pid` 或 `target_project_id == pid`）所有 `EvalHumanReview` 明细（附带 `suite_id`、`suite_name`、`run_id`、`case_key`、`overall_score`、`run_created_at`）以及统计摘要 `summary`（`total`、`pass_count`、`fail_count`、`aligned_count`、`override_count`、`alignment_rate`）。
2. **L2 标尺全局盘点与原地更新**：
   - `GET /api/evaluation/studio/suites/{suite_id}/few-shots`：返回该评测集草稿中所有配置了 `few_shot_examples` 的题目与指标列表（含 `case_key`、`metric_name`、`examples`、`count`、`latest_version_num`）。
   - `PATCH /api/evaluation/studio/suites/{suite_id}/cases/{case_key}/few-shots`：允许归属项目按 `metric_name` 更新或清空 `few_shot_examples`（最多 3 条），无需拼装整题 `CaseUpsert`。

### 2.2 前端视图（`apps/platform-web`）

- 新增 `CalibrationLedgerDialog.vue`（支持从「打擂任务大厅」与「考题表格汇总」顶部打开）：
  - **Tab 1：L3 人工标定台账**：顶部展示统计卡（累计抽检、通过/失败、人机一致率、人工纠偏数），支持筛选「仅看人工纠偏」「通过/失败」，每行支持原地改标、撤销标定及定位到原场 Run 详情。
  - **Tab 2：L2 黄金标尺总览（单题单指标独立标尺）**：按评测集展示所有已沉淀标尺的考题、指标、槽位占用（`N/3`）、分档、输入/输出摘要与理由，支持原地删除单条标尺，并提示前往「考题表格汇总 → 冻结发布」生效。
- 在 `CaseEditorPanel.vue` 考题表格行增加 `📌 标尺 N 条` 徽章，直观呈现各题标尺配置状态。
