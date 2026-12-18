# 优化 L2 裁判防偏见下拉展示与打擂得分卡中英对照

- **日期：** 2026-12-18
- **类型：** 单项目前端改动（`platform-web`）

## 背景与问题

1. `CaseAdvancedDrawer` 中「L2 裁判防偏见设置」的指标选择与打分理由语言覆写下拉框宽度受限，且 `BaseSelect` 弹层宽度固定等于触发器宽度，导致下拉后仍被截断。
2. 打擂大厅「核心维度指标得分卡 (Metrics Breakdown)」仅展示英文指标 key，长 key 易被截断且不够直观。

## 改动内容

1. [apps/platform-web/src/components/base/BaseSelect.vue](../../src/components/base/BaseSelect.vue)：下拉弹层改为 `width: max-content` 并限制在视口最大可用宽度内且做左偏移保护；触发器文案补齐 `title` 悬停提示。
2. [apps/platform-web/src/modules/evaluation/components/CaseAdvancedDrawer.vue](../../src/modules/evaluation/components/CaseAdvancedDrawer.vue)：放宽防偏见指标选择器与打分理由语言覆写选择器宽度。
3. [apps/platform-web/src/modules/evaluation/utils/metricLabels.ts](../../src/modules/evaluation/utils/metricLabels.ts) 与 [apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue](../../src/modules/evaluation/components/RunEvidenceDetail.vue)：抽取共享评测指标中文映射，在得分卡中以「英文 key 主标题 + 中文解释副标题」展示。
