# 打擂任务大厅单题支持新标签页跳转项目原对话

- **日期：** 2026-12-18
- **类型：** 单项目前端改动（`platform-web`）

## 背景与需求

打擂任务大厅单题卡片已有「白盒证据详情」（结构化流水与裁判指标）与「MLflow Trace ↗」（底层 Span 树），缺少直达工作台真实对话页面的入口。

## 改动内容

1. 在 `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue` 新增 `openProjectChat(rc, projectId)`，当 `rc.thread_id` 与 `activeRun.target_project_id` 均存在时，在操作区展示「查看原对话 ↗」按钮。
2. 通过 `router.resolve({ name: "workspace-chat", params: { projectId, threadId } })` 解析完整路由，并调用 `window.open(href, "_blank", "noopener")` 在新标签页打开，避免打断当前打擂大厅浏览上下文。
3. 在 `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.spec.ts` 补充单测，验证按钮按条件显隐及点击后在新标签页打开对应项目对话链接。

## 边界说明

- 本次仅做前端入口跳转；跨用户/定时巡检评测 Thread 的只读共享权限及只读防误发提示按 YAGNI 暂不引入。
