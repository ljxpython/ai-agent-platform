# 专题 02：大分辨率与 Mac 笔记本适配（阶段一 · 优先交付）

> **所属阶段：** 阶段一（**先做好 Mac 与大屏，再做手机端**）
> **状态：** 已完成（done — 大屏 `1920×1080` 与 Mac `1280×800` / `1440×900` 浅深双主题核心页面已全部完成整改、真图复检与生产构建验证；`dear_agent_1280` 双侧栏同时手动强开边界与既有 `WorkspaceLayout` 测试缺 `i18n` 已如实留档）
> **依赖：** 阶段零基线截图（[专题 04](04-visual-audit-and-regression.md)）+ 底座原语（[专题 01](01-architecture-and-guardrails.md)）

## 1. 业务目标与问题场景

用户此前主要在大屏显示器开发，在 Mac 笔记本上使用时，因为 Retina 屏的实际 CSS 逻辑宽度远小于物理像素（通常为 `1280×800`、`1440×900` 或 `1512×982`），固定 `256px` 的侧边栏再加上内外边距后，主内容区经常被挤到不足 `1000px`，出现：
- 标题与操作按钮挤在一起、过早断行或互相压盖
- 双栏配置表单（如 Agent 编辑器）右栏被压瘦、输入框宽度参差不齐
- 列表卡片与表格操作列挤叠、横向滚动条突然冒出
- 大屏（`1920×1080` / `2560×1440`）下部分页面又拉得太散、阅读行宽过长

## 2. 桌面与 Mac 目标视口

| 档位 | 分辨率（CSS 逻辑像素） | 典型设备 | 目标体验 |
| --- | --- | --- | --- |
| 大屏超宽 | `2560×1440`（抽查） | 2K 外接显示器 | 居中稳重、内容不松散撕裂、数据大盘合理铺开 |
| 大屏标准 | `1920×1080` | 1080p 外接显示器 | 主工作台宽敞均衡、双栏与表格无需横向滚动 |
| Mac 主流 | `1512×982` / `1440×900` | MacBook Pro 14" / Air 13"–15" | 主开发与日常使用基准，字号/留白/比例舒适 |
| Mac 压线 | `1280×800` | 13" 小屏 / 分屏窗口 | **重点攻坚档**：刚好卡在 `xl` 断点，不能挤压、不能重叠 |

## 3. 壳层与首批业务页整改顺序（已获用户确认）

严格按影响面从大到小推进，每完成一批立刻用 [专题 04](04-visual-audit-and-regression.md) 的 Playwright 截图复检并逐张看图对比：

1. **全局桌面壳层**：侧边栏宽度策略、主内容区容器宿主、顶栏间距与按钮组防撞、超宽屏最大宽度策略
2. **共享组件**：`PageHeader`、`FilterToolbar`、`DataTable`、`PaginationBar`、`BaseDialog`、`MetricCard` / `SurfaceCard`
3. **总览页**（`OverviewPage.vue`）
4. **Chat / Dear Agent 对话工作台**（`ChatPage.vue`、`DearAgentPage.vue`：含历史会话栏、主对话流、右侧工具/成果面板三栏在 `1280/1440` 下的协调比例）
5. **Agents 列表与双栏编辑器**（`AgentsPage.vue`、`AgentEditorPage.vue`）
6. **评测大厅**（`EvaluationStudioPage.vue` 及核心子面板）
7. **Token 看板**（`UsageDashboardPage.vue`，含 ECharts resize 自适应与图表卡片高度比例）
8. **链路诊断与指标大盘**（`TraceDiagnosticsPage.vue`、`ObservabilityDashboardPage.vue`）

## 4. 任务清单

### Task 2.1：桌面/Mac 壳层比例与智能侧边栏折叠策略

解决 `1280×800` 等紧凑笔记本下 `256px` 侧边栏过度侵占主内容区、以及 `TopContextBar` 右侧按钮组过挤的问题。

**状态：** 部分完成（核心策略、悬浮球避让与项目名放宽已实测通过；`WorkspaceLayout` 既有 `i18n` 单测缺失未越界改动）。
**完成标准：** 在 `WorkspaceLayout.vue` 主内容区挂载 `.pw-content-container`（`@container` 宿主）；紧凑桌面（`1024~1365px`）支持合理默认折叠侧边栏且完全尊重用户手动切换偏好；`TopContextBar` 在 `1280px` 与 `1920px` 下无按钮重叠或过度截断；悬浮球不覆盖沉浸式「发送」按钮与主操作。
**涉及位置：** `apps/platform-web/src/layouts/WorkspaceLayout.vue`、`apps/platform-web/src/components/platform/WorkspaceProjectSwitcher.vue`、`apps/platform-web/src/stores/ui.ts`、`apps/platform-web/src/styles/index.css`

- [x] 挂载 `.pw-content-container` 并给常规滚区增加 `pb-24` 避让；沉浸式页悬浮球改为右侧中部停靠
- [x] 实现 `isCompactDesktop` 未显式偏好时默认收起侧边栏（`persist: false`，不覆盖手动偏好）
- [x] 放宽 `WorkspaceProjectSwitcher` 桌面最大宽度，`1280/1920` 下「企业智能办公助手验收项目」完整显示
- [x] `.pw-sidebar-nav` 增加 `pb-8` 底部缓冲

**开发与验证进度：** 2026-12-26 真实截图复核通过：`dear_agent_1280_col_v2` 当时采用右侧中部停靠实现悬浮球零遮挡；`overview_1280_col` 与 `overview_1920_real` 顶栏项目名完整且无重叠。随后按用户确认，在 `6964d2a41` 与 `748cfe79c` 中将桌面端平台助手改为**全站统一默认右下角（`bottom-4 right-4`）并支持 Pointer Events 自由拖拽、防误触（6px 阈值）、全站共享记忆坐标与视口缩放 clamp**；需留意 `1280×800` 对话页若输入框靠右边缘仍可能靠近「发送」按钮，届时可直接拖开避让并持久化。既有 `WorkspaceLayout.spec.ts` / `WorkspaceLayout.access.spec.ts` 因测试未挂载 `i18n`（`BaseDrawer.vue` 调 `useI18n()`）失败，属改动前既有问题，未越界修改。
**下一步：** 随用户 Mac 实测确认右下角默认位与拖拽手感。

### Task 2.2：升级桌面/Mac 共享组件排版（页头、筛选、表格、分页与弹窗）

修复跨 22 个模块复用的视觉痛点，一次性消除绝大多数 Mac 拥挤和重叠。

**状态：** 已完成（done）。
**完成标准：** `PageHeader` 操作按钮在 Mac `1280px` 下不撞标题；`FilterToolbar` 具备 `min-w-0` 防撑破；`BaseDialog` 使用 `100dvh` 高度上限与内部滚动、底部按钮可换行，适配 `1280×800` 矮屏。
**涉及位置：** `apps/platform-web/src/styles/index.css`、`apps/platform-web/src/components/base/BaseDialog.vue`

- [x] 按容器查询调整 `.pw-page-header` 与 `.pw-pagination-shell` 弹性换行，`.pw-filter-bar` 补 `min-w-0`
- [x] `BaseDialog` 切至 `max-h-[calc(100dvh-1.5rem)]` / `sm:max-h-[calc(100dvh-2.5rem)]` 并给 footer 补 `flex-wrap gap-2`
- [x] 浅深双主题字体层级与对比度经 8 张真实截图复核通过

**开发与验证进度：** 2026-12-26 完成并经 `vue-tsc --noEmit && vite build` 通过（`built in 48.88s`）。
**下一步：** 手机端 `BaseDialog` 贴边/安全区细节在专题 03 Task 3.4 衔接。

### Task 2.3：整改总览页与 Chat / Dear Agent 对话工作台

重点解决三栏聊天工作台（会话列表 + 主对话流 + 预览/Inspector）在 Mac `1280×800` 高度和宽度双双受限时，输入框矮、消息区被挤扁、工具栏按钮重叠的问题。

**状态：** 已完成（done — `d258f87df` 实际落地并通过 Phase 2 复检；`dear_agent_1280` 双侧栏同时手动强开边界保留）。
**完成标准：** 总览页 KPI 卡片在 `1280/1440/1920/2560` 下均匀成行不留孤儿空洞；Chat / Dear Agent 页面在 `1280×800` 下消息流保有舒适可视高度、历史栏与右侧面板可顺畅收起/适配、顶栏按钮无重叠、Markdown 图表/代码块不撑破气泡。
**涉及位置：** `apps/platform-web/src/modules/overview/`、`apps/platform-web/src/modules/chat/`、`apps/platform-web/src/modules/dear-agent/`

- [x] 按阶段零截图问题整改总览页栅格与卡片排版（`OverviewPage.vue`，收紧卡片密度与 UUID 展示）
- [x] 整改 Chat / Dear Agent 侧栏宽度、`1280×800` 高度分配与输入栏适配（`DearAgentPage.vue`、`DearAgentThreadSidebar.vue`、`ChatComposer.vue`）
- [x] 回归相关单测与截图复核（`ChatComposer.spec.ts` 16/16 通过；`overview_1280_col`、`dear_agent_1280_col_v2` 与深色模式复检通过）

**开发与验证进度：** 2026-12-26 随 `d258f87df` 完成整改与复检；`dear_agent_1280_exp_v2` 在左右双侧栏同时手动强开时物理宽度偏窄属已知边界。
**下一步：** 已交付，待后续可选抽查 `ChatPage` 独立长消息流。

### Task 2.4：整改 Agents 列表与双栏编辑器

`AgentEditorPage.vue` 是 Playbook 指定的双栏表单标杆，目前直接用 `xl:grid-cols-[1.28fr_0.72fr]`，在 `1280px` 展开侧边栏时右栏被严重压缩，必须改造成容器查询示范标杆。

**状态：** 已完成（done — `d258f87df` 实际落地并通过 Phase 2 复检）。
**完成标准：** 将双栏表单迁入 `SplitWorkbench`（或等价容器查询），在 `1280px`（展开/收起双态）、`1440px`、`1512px`、`1920px` 下左右栏比例均衡、滑块/药丸预设/多选卡片网格均无重叠和断行；`AgentsPage` 卡片网格与搜索栏顺滑适配。
**涉及位置：** `apps/platform-web/src/modules/agents/pages/AgentsPage.vue`、`apps/platform-web/src/modules/agents/pages/AgentEditorPage.vue`

- [x] 改造 `AgentEditorPage` 接入 `SplitWorkbench` 容器查询双栏工作台（注：该文件总 diff 1524 行，忽略空白 `-w` 实质改动约 50 行，其余为 Prettier 格式重排）
- [x] 校准 `AgentsPage` 列表行布局与响应式操作栏
- [x] 复检 `1280` 展开/收起、`1440`、`1920` 与深色模式效果

**开发与验证进度：** 2026-12-26 随 `d258f87df` 完成整改与浅深双主题复检；`agent_new` 与 `agents` 在 `1280×800` 均零裁切零重叠。
**下一步：** 已交付。

### Task 2.5：整改评测大厅与 Token 看板

评测大厅信息密度高、Tab 和筛选栏多；Token 看板包含 ECharts 图表，需要验证窗口缩放、侧边栏折叠后图表是否及时 resize、图例是否互相覆盖。

**状态：** 已完成（done — `d258f87df` 实际落地并通过 Phase 2 复检）。
**完成标准：** 评测大厅（资产全景、考题表、打擂大厅、定时巡检）与 `ComparisonPkDialog` 在 `1280×800` 与 `1440×900` 下工具条不重叠、卡片信息不截断到无法识别；Token 看板所有 ECharts 在视口与侧边栏变化后正常重绘，无图例压字或坐标轴截断。
**涉及位置：** `apps/platform-web/src/modules/evaluation/`、`apps/platform-web/src/modules/usage/`

- [x] 修复评测大厅顶栏与标题排版（`EvaluationStudioPage.vue` 消除孤字断行与挤压）
- [x] 修复 Token 看板容器裁剪、筛选工具条与 KPI 卡片图标保护（`UsageDashboardPage.vue`、`GatewayFilterToolbar.vue`、`GatewaySummaryCards.vue`）
- [x] 跑通评测与用量相关单测（`UsageDashboardPage.spec.ts` 3/3 通过）

**开发与验证进度：** 2026-12-26 随 `d258f87df` 完成整改与浅深双主题复检；后续 `091276f10` 另补齐评测中心子面板（`DatasetPanoramaPanel`、`CaseEditorPanel`、`RunResultsPanel` 等）手机端按钮换行。
**下一步：** 已交付。

### Task 2.6：整改链路诊断、指标大盘并完成阶段一视觉验收

保证排障大屏与内嵌 Grafana 在 Mac `1280/1440` 与大屏 `1920/2560` 下可读、无溢出、四联指标卡与瀑布流不挤爆。

**状态：** 已完成（done）。
**完成标准：** `TraceDiagnosticsPage` 与 `ObservabilityDashboardPage` 在 `1280×800` 浅深双主题下结构清晰、高度收口在首屏内；`BaseGatewayChart` 确认已接入 `useResizeObserver`；阶段一重点页面全部完成修复前后截图对比。
**涉及位置：** `apps/platform-web/src/modules/observability/pages/ObservabilityDashboardPage.vue`、`apps/platform-web/src/modules/observability/pages/TraceDiagnosticsPage.vue`

- [x] `ObservabilityDashboardPage` 高度从 `h-[calc(100vh-4rem)]` 修正为 `h-[calc(100dvh-9rem)] min-h-[480px]`，动作条取消 `sm:flex-nowrap`
- [x] `TraceDiagnosticsPage` 高度修正为 `min-h-[calc(100dvh-9rem)]` 并加 `max-w-[1600px] mx-auto`
- [x] 核验 `BaseGatewayChart.vue` 已通过 `@vueuse/core` `useResizeObserver` 实现容器尺寸变更重绘
- [x] 补抓 `observability` / `trace_diag` 浅色与 6 张核心页面 `1280×800` 深色模式截图并逐张看图确认通过

**开发与验证进度：** 2026-12-26 全部 8 张复检截图均清晰均衡、零裁切、零重叠；`ObservabilityDashboardPage` 内嵌框稳稳收口在 `1280×800` 首屏内。后续热修复提交（`091276f10` ～ `748cfe79c`）已多次完整重跑 `vue-tsc --noEmit && vite build`（已包含 `TraceDiagnosticsPage` 最新高度 class 与工具条换行调整）并部署至 `sshmy1`。
**下一步：** 阶段一与阶段二主流程均已交付。
