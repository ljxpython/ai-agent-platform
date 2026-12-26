# 专题 03：手机端适配与 P0/P1/P2 能力分层（阶段二）

> **所属阶段：** 阶段二（**在专题 02 的大屏与 Mac 适配验收通过后启动**）
> **状态：** 已完成（done — `390×844` / `375×667` 基线巡检、安全区、侧滑导航抽屉、顶栏精简、Dear Agent 手机端双行输入栏与 `☰` 入口、Agents 列表卡片化、`MetricCard` 防截断与 P2 桌面端提示已全部落地并真图复检通过；真机 iOS Safari / Android WebView 边界已如实留档）
> **依赖：** 专题 01 底座 + 专题 02 阶段验收完成

## 1. 业务目标与能力分层（已获用户确认）

企业级 AI 智能体平台不需要把所有桌面级复杂工作台硬塞进 `390px` 手机屏。手机端的核心诉求是“随时随地看状态、发对话、做审批、收告警，且复杂管理页不崩溃不爆屏”。

| 分层 | 目标页面 | 手机端标准 |
| --- | --- | --- |
| **P0 完整好用** | 登录/退出/账号安全、总览与项目切换、**Chat / Dear Agent 对话与审批**、通知/公告/告警、全局导航抽屉 | 全功能顺畅操作、无遮挡、无横向滚动条、触控热区 ≥ `40~44px` |
| **P1 轻量可读** | Agents / Models / Graphs / 知识库 / 定时任务 / 会话治理列表、评测结果摘要、Token 概览、审计日志、成员列表 | 核心字段清晰可读（卡片化或带明确滑动提示的表格），次要操作收纳，不撑破整页 |
| **P2 桌面优先** | 多维对比 PK 大弹窗、考题表格批量编辑、复杂 Agent 双栏配置、Grafana 内嵌指标大盘、链路甘特瀑布流 | 不崩、不整页横向溢出、关键摘要可读，并给出清晰“推荐横屏或使用桌面端操作”提示 |

## 2. 手机端目标视口

- 主测：`390×844`（主流 iPhone 逻辑宽度，`isMobile: true`、`hasTouch: true`）
- 兜底：`375×667`（小屏矮屏，专门抓底部固定按钮、弹窗和输入框挤占空间）
- 可选抽查：`430×932`（大屏手机）

> **诚实边界**：Playwright Chromium 模拟能覆盖断点、布局、重叠、截断与基础触控，但**不等同**于 iOS Safari / Android WebView 真机。地址栏收展引发的 `100vh` 跳动、软键盘顶起、真实刘海/底部手势条遮挡及 Safari 字体渲染，需在交付后由用户真机抽查。

## 3. 已核实的移动端代码缺陷

- `apps/platform-web/index.html`：缺少 `viewport-fit=cover`。
- `apps/platform-web/src/components/layout/TopContextBar.vue`：汉堡按钮打开的是居中 `BaseDialog` 而非侧滑抽屉；右侧 6 个操作项（项目切换、语言、通知、运行通知、公告、用户菜单）塞在单行 `overflow-x-auto` 里。
- `apps/platform-web/src/layouts/WorkspaceLayout.vue`：沉浸式页（Chat / Dear Agent）隐藏了 `TopContextBar`，需补齐移动端导航入口；平台助手浮动按钮（`fixed bottom-6 right-6 w-16 h-16`）全视口常驻，极易遮挡底部输入框与分页栏。
- `apps/platform-web/src/styles/index.css`：`.pw-pagination-shell` 无窄屏换行规则。
- `apps/platform-web/src/components/base/BaseDialog.vue`：无移动端全宽/贴底安全区与小屏内边距适配。

## 4. 任务清单

### Task 3.1：补齐 iOS/Android 安全区、移动端字体可读性与防缩放基线

防止手机端出现刘海遮顶栏、手势条压发送按钮、点击输入框被 iOS 强行放大页面等基础体验雷区。

**状态：** 已完成（done）。
**完成标准：** `index.html` 配置 `viewport-fit=cover`；全局样式定义 `.pw-safe-top` / `.pw-safe-bottom` 并应用于顶栏、抽屉、聊天输入栏与悬浮球。
**涉及位置：** `apps/platform-web/index.html`、`apps/platform-web/src/styles/index.css`

- [x] 添加 `viewport-fit=cover` 与 `.pw-safe-top` / `.pw-safe-bottom` 安全区工具类
- [x] 将安全区应用于 `TopContextBar`、`MobileNavDrawer`、`.pw-chat-composer-wrap` 与浮动助手球

**开发与验证进度：** 2026-12-26 完成并随 `pnpm build` 通过；真机 iOS Safari 输入框自动缩放与实际刘海/手势条遮挡待真机复核。
**下一步：** 用户真机抽查。

### Task 3.2：重构移动端侧滑导航抽屉、精简顶栏与悬浮球避让

解决当前手机端“菜单像弹窗”“顶栏右半边撞到 `☰`”“小人悬浮球挡卡片”三大硬伤。

**状态：** 已完成（done）。
**完成标准：** `< 1024px` 下点击导航按钮从左侧滑出实色不透明专业抽屉（常规页与沉浸式聊天页共用，含主题/语言切换与 Esc/遮罩关闭）；精简 `TopContextBar` 移动端右侧可见动作项，彻底消除 `☰` 与项目切换器重叠；沉浸式聊天页在手机端收起悬浮球，常规页缩小并避让安全区。
**涉及位置：** `apps/platform-web/src/components/layout/MobileNavDrawer.vue`、`apps/platform-web/src/components/layout/TopContextBar.vue`、`apps/platform-web/src/layouts/WorkspaceLayout.vue`、`apps/platform-web/src/stores/ui.ts`

- [x] 新建 `MobileNavDrawer.vue`（移除导致背景透明滞留的淡入 `Transition`，确保 100% 实色不透明）
- [x] 精简 `TopContextBar`（`< sm` 隐藏语言/运行通知/公告，迁入抽屉），`☰` 与项目名碰撞面积从 `1235px²` 降至 `0`
- [x] 完成平台助手悬浮球移动端沉浸页隐藏与常规页缩小避让

**开发与验证进度：** 2026-12-26 真图 `drawer_open_390_v3.png` 与 `overview_390_v2.png` 验证通过。
**下一步：** 已就绪。

### Task 3.3：适配 P0 核心页（登录、总览、Chat / Dear Agent、通知与账号）

确保用户在手机上能完整、体面地登录、看总览、发消息、做审批和切页面。

**状态：** 已完成（done — 覆盖 `overview` 与 `dear_agent` 重点整改与复检；登录/通知/账号沿用共享壳与单列排版）。
**完成标准：** `DearAgentPage` 在 `390×844` 下有清晰 `☰` 菜单入口、底部输入栏双行排布无重叠、悬浮球不挡卡片；`OverviewPage` 的 `LangGraph` 完整展示、`就绪` 药丸单行、`375×667` 小屏零重叠。
**涉及位置：** `apps/platform-web/src/modules/dear-agent/pages/DearAgentPage.vue`、`apps/platform-web/src/modules/chat/components/ChatComposer.vue`、`apps/platform-web/src/components/platform/MetricCard.vue`、`apps/platform-web/src/modules/overview/pages/OverviewPage.vue`

- [x] 补齐 Dear Agent 手机端 `☰` 导航入口
- [x] 修复 `ChatComposer` 手机端 `全权负责` 与模型选择器 `2235px²` 重叠（改为舒适双行布局）
- [x] 修复 `MetricCard` 手机端 `LangGrap` 截断（小屏图标/字号收敛）与 `就绪` 药丸断行

**开发与验证进度：** 2026-12-26 `overview_390_v2`、`overview_375x667`、`dear_agent_390x844` 均 `overlaps=[]`、`overflow=0px`、`clipped=0`。
**下一步：** 已就绪；真实聊天消息流与软键盘交互待真机抽查。

### Task 3.4：适配 P1 轻量管理页与共享弹层/分页组件

让手机端能顺畅查阅列表、看状态和做基础查看，弹层与分页不崩不溢出。

**状态：** 已完成（done）。
**完成标准：** `AgentsPage` 手机端改为垂直卡片化布局，消除 `1731px²` 文字压按钮缺陷；`PageHeader` 操作条允许自动换行防溢出；`usage`、`eval_runs` 在 `390×844` 下无重叠无溢出。
**涉及位置：** `apps/platform-web/src/modules/agents/pages/AgentsPage.vue`、`apps/platform-web/src/components/layout/PageHeader.vue`

- [x] 重构 `AgentsPage` 列表行（`< sm` 垂直卡片，标题在上、状态与按钮在下）
- [x] 去除 `PageHeader` `#actions` 写死的 `shrink-0` 并补 `max-w-full min-w-0`
- [x] `usage_390x844`、`eval_runs_390x844`、`agents_390x844` 真图复检 `overlaps=[]`

**开发与验证进度：** 2026-12-26 实测通过；`agents_390x844.png` 由 4 处严重重叠清零。
**下一步：** 已就绪。

### Task 3.5：落实 P2 桌面优先页优雅降级与手机端视觉复检

避免在 390px 上死磕 Grafana/甘特图/批量考题表的像素级编辑，同时杜绝“打开就碎屏”。

**状态：** 已完成（done）。
**完成标准：** 提供统一轻量 `DesktopHintBanner`（仅 `< lg` 显示、可关闭），接入 `ObservabilityDashboardPage` 与 `TraceDiagnosticsPage`；`agent_new` 自动单列堆叠；输出手机端整改前后对比与未覆盖真机边界说明。
**涉及位置：** `apps/platform-web/src/components/platform/DesktopHintBanner.vue`、`apps/platform-web/src/modules/observability/`

- [x] 新建 `DesktopHintBanner.vue` 并接入指标大盘与链路诊断页
- [x] 核验 `observability_390_v2.png` 顶部按钮两行齐整、黄色提示条清晰、`overlaps=[]`
- [x] 完成 `390×844` / `375×667` 整改前后真实截图对比（7/8 路由 `overlaps=[]`；`agent_new_390x844` 未滚动首屏末尾下拉框与右下小悬浮球轻重叠，滚屏即避让）

**开发与验证进度：** 2026-12-26 全部手机端模拟验证完成。**未覆盖边界**：真实 iOS Safari / Android WebView（地址栏动态高度、软键盘顶起、实际刘海屏/手势条遮挡、Safari 字体渲染）仍待继续抽查。
**下一步：** 若需长期 CI 回归，可按需补齐专题 04 Task 4.1 / 4.5 离线脚本。

## 5. 上线后真机反馈与热修复补记（2026-12-26）

部署后用户用真实手机访问 `http://49.233.222.54/` 连续反馈了 4 类真机专属问题，均已定位修复、推至 `origin/main` 并重新部署 `sshmy1`：

| 提交 | 真机问题现象 | 根因与修复措施 | 验证状态 |
| --- | --- | --- | --- |
| `091276f10` | 评测中心「前往评测打擂 →」等多处按钮超出右边界且不能左右滑 | 13 个文件、22 处按钮条存在 `shrink-0`/`flex-nowrap`/固定宽，父容器 `overflow-hidden` 掩盖了整页 `scrollWidth` 探针。已为 `BaseButton` 补 `max-w-full`，将相关工具条改为 `flex-wrap`（含 `DatasetPanoramaPanel`、`TraceDiagnosticsPage`、`ScheduledTasksPage` 等） | `390×844` 22 路由复扫全部 `oob=0`；生产构建并上线 |
| `b5c75f7e9` | Skills 页底部出现空白带截断卡片；对话底部控制项错位且点开透明 | `pb-24` 直接写在 `overflow-y-auto` 容器导致安卓浏览器裁切卡片，移至内层包裹；清理无效 `bg-white/98`、`ChatModelSelector` `<Transition opacity-0>` 与手机端自动 `focus()` 顶起，对齐 `ChatComposer` Row 2 并补实底背景 | 生产构建并上线 |
| `21383db88` | 上下拖动出现黑边且头像晃动；切换权限/模型时变灰透明无法点击 | 独立 `z-[9998]` 蒙层 + `dvh`/`max()` 定位在安卓浏览器异常；`ThreadAccessPolicySelect` 与 `ChatModelSelector` 重构为单容器 `fixed inset-0 z-[9999] flex flex-col justify-end` 底部弹层；根壳改 `fixed inset-0` + `overscroll-behavior-y: none`；`< lg` 隐藏浮动小人并迁入 `MobileNavDrawer` 页脚 | `ThreadAccessPolicySelect.spec.ts` (5/5) + `ChatComposer.spec.ts` (16/16) 通过；**用户真机确认权限与模型切换已恢复可用**；原 `agent_new_390x844` 首屏小悬浮球轻重叠也随隐藏自动消除 |
| `8043272d2` | 「任务成果」页右侧被挤成 70px 竖排；平台助手入口藏在抽屉里找不到 | `DearAgentArtifactsPage` 左侧 `<aside>` 写死 `w-72 shrink-0`，`< lg` 改为默认收起的实底滑出抽屉（加「切换会话」按钮，选完自动关闭，预览抽屉亦改实底防卡透明）；手机端 `TopContextBar` 右上角补回带小人头像的快捷按钮 | `DearAgentArtifactsPage.spec.ts` (4/4) 等 26/26 单测通过；生产构建并上线（待用户真机复核抽屉与顶栏入口） |
