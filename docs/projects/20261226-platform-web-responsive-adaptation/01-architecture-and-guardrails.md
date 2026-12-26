# 专题 01：响应式底座架构与“写业务不用操心分辨率”防复发护栏

> **所属阶段：** 底座（优先于大屏/Mac 与手机端页面整改）
> **状态：** 已完成（4/4 完成）
> **相关规范：** [前端视觉基线](../../../apps/platform-web/docs/frontend-visual-baseline-standard.md)、[前端开发 Playbook](../../../apps/platform-web/docs/frontend-development-playbook.md)

## 1. 目标与核心问题

用户希望本次调整不只是“把现有几个丑页面临时修好”，而是要回答一个根本问题：**前端底座应该做什么调整，才能让后续开发新页面时只关心业务逻辑，不再每次都惦记大屏、Mac 和手机分辨率？**

答案是建立**五层防复发护栏**，把分辨率复杂性锁死在少数几个底座文件里，让业务页面退化为“选布局模板 + 填业务内容”。

## 2. 现状问题（基于源码核实）

- `apps/platform-web/tailwind.config.js` 只使用 Tailwind 3.4 默认断点（`sm/md/lg/xl/2xl`），没有容器查询插件，也没有超宽屏约束令牌。
- `apps/platform-web/src/styles/index.css` 中 `.pw-page-header` 到 `xl:`（`1280px`）才切换水平布局，字号和间距以固定档位跳变，缺乏容器宽度感知与流体缩放。
- `apps/platform-web/src/stores/ui.ts` 中 `sidebarCollapsed` 仅读写 `localStorage`，无法区分“大屏桌面”“Mac 紧凑视口”与“手机端”。
- 业务页面直接散落手写 `xl:grid-cols-[1.28fr_0.72fr]`、`w-[...]`、`min-w-[...]` 等硬编码尺寸，一旦侧边栏展开/收起或换到 Mac 笔记本，布局比例立刻失真。
- 仓库尚无“按钮重叠、文字裁切、横向溢出”的自动化检测命令，新页面上线前全靠人眼偶然发现。

## 3. 为什么推荐 `@tailwindcss/container-queries`

| 对比维度 | 官方 `@tailwindcss/container-queries`（推荐） | 纯手写原生 CSS `@container` |
| --- | --- | --- |
| 与 Tailwind 3.4.17 匹配度 | 极高，Tailwind v3 官方补齐插件（v4 才内置） | 需要跳出 Tailwind 体系另写 CSS 类 |
| 生产包体积影响 | **零运行时 JS 增量**，只作为 `devDependency`，仅生成用到的 CSS 规则 | 零 JS 增量 |
| 可读性与一致性 | 与现有 `@apply`/utility 一致（`@container`、`@lg:grid-cols-2`），新人零学习成本 | 容易在 `index.css` 与组件 `<style>` 中散落重复断点名 |
| 未来升级成本 | 后续升级 Tailwind v4 可直接平滑替代 | 需清理自定义容器 CSS 类 |
| 风险 | 新增 1 个官方轻量 dev 包，需确认 `pnpm` 锁文件同步 | 无新增依赖 |

结论：**推荐引入 `@tailwindcss/container-queries` 作为 `devDependency`**。它不是第二套 UI 框架，而是补齐 Tailwind 3.4 最关键的容器查询短板，精准解决“窗口是 1280px，但减去 256px 侧边栏后只剩不到 1000px”导致的 Mac 挤压问题。

## 4. 五层防复发护栏设计

### 第一层：全局外壳统一承接视口差异（Shell）
由 `WorkspaceLayout.vue`、`AppSidebar.vue`、`TopContextBar.vue` 独占处理：
- 视口断点切换与侧边栏智能收起
- 移动端侧滑抽屉导航
- `100dvh` 高度、iOS `safe-area-inset-*` 安全区
- 平台助手浮动球定位与移动端避让

**业务页面规则**：业务 SFC 严禁再写 `ml-64`、`h-screen`、`safe-area` 或固定全屏导航偏移。

### 第二层：自带响应能力的布局原语（Layout Primitives）
在 `apps/platform-web/src/components/layout/` 与 `src/components/platform/` 固化高频骨架，全部基于 `@container` 而非窗口 `@media`：

| 布局原语 | 自动负责的响应式行为 | 业务开发者只需传什么 |
| --- | --- | --- |
| `PageHeader`（增强） | 按主内容区容器宽度自动决定标题与操作按钮同行或换行；按钮组自动 `flex-wrap` 防撞 | `title`、`description`、`#actions` |
| `SplitWorkbench`（新增） | 容器宽度充足时双栏（如表单 `1.28fr` + 预览 `0.72fr`），容器偏窄（Mac 展开侧边栏或分屏/手机）自动退化为单列纵排 | `#main`、`#aside` |
| `ResponsiveGrid`（新增或 CSS 类） | 使用 `grid-template-columns: repeat(auto-fit, minmax(min(100%, var(--card-min)), 1fr))` 自动算列数，绝不写死 3/4 列导致压扁 | 最小卡片宽度档位（如 `sm/md/lg`） |
| `FilterToolbar`（增强） | 筛选控件按容器宽度自动换行对齐，搜索框有 `min-w-0 flex-1` 保护，主操作不挤压 | 筛选控件与动作插槽 |
| `DataTable` + `PaginationBar`（增强） | 内部横向滚动且带边缘渐变提示；分页栏窄屏自动分行不溢出 | 列定义与数据源 |
| `BaseDialog`（增强） | 桌面居中限宽，手机自动贴边/近全高滚动并适配底部安全区 | `title`、`width`、内容插槽 |

### 第三层：流体设计令牌（Fluid Tokens）
在 `tailwind.config.js` / `src/styles/index.css` 中建立语义令牌，用 CSS `clamp()` 替代突变字号和写死边距：
- 页面标题字号、区块间距、卡片内边距随可用空间平滑缩放，消除 `1279px → 1280px` 的生硬跳变。
- 内容区最大阅读宽度（例如通用表单/总览在大屏下有合理 `max-w`，图表/数据大盘/对话工作台按场景放开宽度），避免 `1920px+` 过宽松散。
- 统一数字排版 `tabular-nums`，确保 KPI 卡片、表格金额、Token 用量与评测分数纵向对齐美观。

### 第四层：视口感知状态机（`useViewport`）
基于已安装的 `@vueuse/core`（`useBreakpoints` / `useMediaQuery`）新建轻量 `src/composables/useViewport.ts`，统一输出：
- `tier`: `'mobile' | 'tablet' | 'compact-desktop' | 'desktop' | 'wide'`
- `isMobile`（`< 1024px`）
- `isCompactDesktop`（`1024px ~ 1365px`，覆盖 `1280×800` 等紧凑笔记本）
- `isWide`（`>= 1920px`）
- 与 `useUiStore` 协作实现：大屏/主流 Mac 默认展开侧边栏、紧凑笔记本首次进入建议默认收起（**一旦用户手动点击展开/收起，尊重当前会话或用户偏好，不强制来回弹跳**）。

### 第五层：开发规范与自动化门禁
- 把“以后写页面必须遵守的 6 条底线”写进 `frontend-development-playbook.md` 与 `frontend-visual-baseline-standard.md`：
  1. 选 Archetype 用布局原语，不手写大段 `xl:grid-cols-[...]`。
  2. 弹性项必加 `min-w-0`，防止长文案/URL 撑破 Flex/Grid 容器。
  3. 禁写无 `max-w-full` 保护的固定宽度（如 `w-[480px]`）。
  4. 按钮文案优先精简或配合 `whitespace-nowrap` + 容器 `flex-wrap`，严禁按钮压按钮或文字挤成竖条。
  5. 数值与指标统一 `tabular-nums`，字体走平台统一系统字体栈（Mac 优先 `PingFang SC`）。
  6. 新页面/大改页面交付前跑一键多视口巡检脚本（详见 [专题 04](04-visual-audit-and-regression.md)）。
- **边界说明（不夸大）**：五层护栏能消除 90% 左右的日常分辨率适配负担；但如果业务页面硬塞 20 列宽表格、超大自定义 SVG/Canvas 或复杂拖拽画布，仍需按场景单独决定折叠、横向滚动或 P2 桌面优先降级。

## 5. 任务清单

### Task 1.1：接入 `@tailwindcss/container-queries` 并建立宽屏与流体令牌

当前 Tailwind 3.4 缺乏容器查询能力，页面组件只能根据窗口总宽度盲切布局，是 Mac 视口挤压的根因之一。

**状态：** 已完成（done）。
**完成标准：** 安装 `@tailwindcss/container-queries` 并注册到 `tailwind.config.js`；在 `src/styles/index.css` 补充容器宿主类（`.pw-content-container`）、超宽屏约束令牌与 `clamp()` 流体标题/间距变量；`pnpm typecheck` 通过，且现有页面无意外样式回归。
**涉及位置：** `apps/platform-web/package.json`、`apps/platform-web/pnpm-lock.yaml`、`apps/platform-web/tailwind.config.js`、`apps/platform-web/src/styles/index.css`

- [x] 安装 `@tailwindcss/container-queries`（`0.1.1`，devDependencies）并启用插件
- [x] 定义 `.pw-content-container`、`.pw-tabular`、`.pw-responsive-grid` 与 `clamp()` 流体 `pw-page-title`
- [x] 验证 `vue-tsc --noEmit` 通过与真实页面渲染正常

**开发与验证进度：** 2026-12-26 完成插件安装、流体令牌与容器宿主类落地，`vue-tsc --noEmit` 零报错；真实截图显示 `Agent 管理`、`新建 Agent`、`打擂任务大厅`、`Token 看板` 的 `h1` 均已统一为 `25.44px`（`Overview` 保持 compact `20px`）。
**下一步：** 随 Phase 2 收尾补齐生产构建验证。

### Task 1.2：封装轻量 `useViewport` Composable 并接入视口感知策略

各组件目前各自猜宽度或完全不感知视口，需要统一、可测试的视口分档入口。

**状态：** 已完成（done）。
**完成标准：** 新增 `src/composables/useViewport.ts`（复用 `@vueuse/core`，不自造 resize 监听器）；正确区分 `mobile / tablet / compact-desktop / desktop / wide`；单元测试覆盖各断点边界。
**涉及位置：** `apps/platform-web/src/composables/useViewport.ts`、`apps/platform-web/src/composables/useViewport.spec.ts`

- [x] 实现 `useViewport()` 并导出稳定语义状态
- [x] 编写边界单元测试并跑绿（1/1 passed）

**开发与验证进度：** 2026-12-26 已完成并接入 `WorkspaceLayout.vue`（`isCompactDesktop` 默认折叠逻辑），`vitest run src/composables/useViewport.spec.ts` 通过。
**下一步：** 已可被阶段二手机端直接复用。

### Task 1.3：沉淀容器查询版布局原语（`SplitWorkbench` / `ResponsiveGrid` / 增强 `PageHeader` 与 `FilterToolbar`）

让后续新页面直接复用带容器查询的骨架，不必手写脆弱的窗口断点组合。

**状态：** 已完成（done）。
**完成标准：** 提供 `SplitWorkbench.vue`（双栏自动退化）、通用 `ResponsiveGrid` 类，并升级 `PageHeader`、`FilterToolbar` 使其感知父容器宽度；不强制一次性重构所有未出问题的旧页面。
**涉及位置：** `apps/platform-web/src/components/layout/SplitWorkbench.vue`、`apps/platform-web/src/styles/index.css`、`apps/platform-web/src/components/platform/FilterToolbar.vue`、`apps/platform-web/src/components/platform/FilterToolbar.spec.ts`

- [x] 实现 `SplitWorkbench.vue`（`@4xl` / `@6xl` 双栏切换）与 `.pw-responsive-grid`
- [x] 将 `.pw-page-header` 切换为 `@4xl` 容器宽度驱动并支持 `text-wrap: balance`
- [x] 增强 `FilterToolbar` 窄容器弹性换行（保留默认插槽 100% 兼容既有 `grid` 页面，新增 `@container` 与可选 `#actions` 弹性插槽）并补充组件单测

**开发与验证进度：** 2026-12-26 `SplitWorkbench` 已在 `AgentEditorPage.vue` 实际接入并完成 `1280×800` 展开/折叠双态截图验证；`FilterToolbar.vue` 已升级 `@container` 与 `#actions` 响应式槽位，`FilterToolbar.spec.ts` 2/2 通过。
**下一步：** 已收口，后续新页面直接复用。

### Task 1.4：更新前端开发 Playbook 与视觉基线防复发条款

只有代码没有规范，后续改动仍会回退成散装 `xl:grid-cols-[...]` 和固定像素宽。

**状态：** 已完成（done）。
**完成标准：** 在 `frontend-development-playbook.md` 与 `frontend-visual-baseline-standard.md` 中补齐“多视口与容器查询使用规则”“6 条防复发底线”“禁用反模式对照表”以及巡检自检要求；通过 `python3 scripts/check_docs.py`。
**涉及位置：** `apps/platform-web/docs/frontend-development-playbook.md`、`apps/platform-web/docs/frontend-visual-baseline-standard.md`

- [x] 补充五层防复发护栏、6 条新页面底线与禁用反模式
- [x] 补充最终固化的多视口回归命令（`pnpm --dir apps/platform-web audit:viewports`）与使用说明
- [x] 运行文档校验脚本通过

**开发与验证进度：** 2026-12-26 已将五层防复发护栏、容器查询规则、反模式禁令及 `pnpm audit:viewports` 一键回归命令写入 Playbook 第 8 节与视觉基线规范。
**下一步：** 已收口。
