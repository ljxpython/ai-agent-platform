# Platform Web Frontend Development Playbook

- 文档类型：Current Leaf Standard
- Owning locus：`apps/platform-web`

本文定义页面 archetype、UI composition 和复用边界。正式控制面页面的
service/state/permission/audit 规则仍由 `control-plane-page-standard.md` 管理。

## 1. Source Of Truth

- 功能、路由和当前实现：`apps/platform-web`
- 视觉与交互基线：当前 `apps/platform-web` 壳层和共享组件
- 外部参考 `../research/open-swe` 只借鉴交互；正式构建不内嵌参考源码
- Chat 的 live messages/tools/interrupt/loading/error/lifecycle 由官方 SDK controller 维护；线程
  列表、历史快照和当前流订阅分离，页面不得再建立第二套运行状态机。

## 2. 先选页面 Archetype

新增页面先归类：

1. list
2. detail
3. create/edit
4. workspace
5. resource/help

优先复用同类当前页面和共享组件，不为单页建立新的布局体系。

## 3. 页面基本结构

### List

`PageHeader -> optional summary/filter -> DataTable -> PaginationBar`

搜索、空态、分页、排序和批量操作优先复用现有组件。

### Detail

`PageHeader -> summary -> grouped content -> related resources/activity`

先展示上下文和摘要，不把所有字段堆成一张长表单。

### Create/Edit

`PageHeader -> [Form (左) + Live Inspector / Preview (右)] -> actions`

- **表单布局**：字段较多（≥4 个）时严禁单列空洞平铺，优先采用双栏工作台布局：
  - **左侧 (约 1.25fr)**：按领域将输入项收敛入独立 `SurfaceCard`（如基础信息、推理参数、能力权限），下拉统一强制使用 `<BaseSelect>`，范围微调使用滑块双向联动，大额数字提供药丸预设。
  - **右侧 (约 0.75fr)**：所见即所得呈现当前实体的实时卡片预览、绑定底层资源特性及审计元数据，消灭空白留白。
- **字段契约**：字段、默认值和失败语义必须来自 leaf contract，不在页面里自行发明。
- **标杆代码样本**：
  - 创建/编辑页标杆：`src/modules/agents/pages/AgentEditorPage.vue`（双栏、BaseSelect、滑块、Token预设、实时卡片透视）
  - 列表页标杆：`src/modules/agents/pages/AgentsPage.vue`（防挤压搜索、卡片列表、首字母头像、权限按钮）

### Workspace

`context/navigation -> primary work area -> optional inspector`

工作区保持主任务突出，调试信息不能变成正式用户主界面。

## 4. Reuse Rules

- 使用现有 shell、tokens、forms、tables、feedback 和 navigation primitives
- 新抽象至少要解决两个真实调用点
- 业务语义留在 module 内，共享组件只承载稳定 UI 行为
- 不整页复制历史参考应用

## 5. Verification

按改动范围选择：

- 单项目：对应测试、lint、类型检查。
- 链路：加上 `platform-web -> platform-api -> runtime-service` 最短链。
- 治理：按 `docs/projects/20260910-platform-web-refactor/06-delivery-and-acceptance.md` 的关键链路、安全、性能和回退门禁验收。

页面完成必须同时满足响应式布局、错误态、空态、加载态和基本可访问性。多视口适配与防复发规则见下文「8. 多分辨率适配与五层防复发护栏」。

HTTP错误统一经 `src/utils/http-error.ts` 解析；SDK嵌套 `error` 对象和 `extra` 不得覆盖。只有合法请求ID追加到可见文案，Thread创建结果未知时先按平台UUID对账。完整边界见[错误出口标准](../../../docs/standards/error-envelope.md)。

## 6. Chat 实现边界

`ChatPage` 负责 URL/目标/列表；`ChatSession` 与 `useChatSession` 绑定固定身份/项目/Thread，官方 SDK 持有实时投影；`run-actions` 只持有动作幂等快照。`Transcript` 保留消息顺序和稳定 ID，`SubtaskDetail` 展开时订阅 scoped 数据，详情只用一个 Inspector。

普通消息、审批 resume、运行中消息入队是三个动作。审批禁止覆盖运行配置；入队 ACK 不等于消费，unknown 必须复用原 ID/key/body。历史 checkpoint 只在用户打开时读取，不覆盖实时消息。

## 7. 新增代码粒度规范

> **适用范围：仅约束新增代码。存量代码不在此规范的覆盖范围内，不得借此规范触发对旧代码的"顺手重构"。**

### SFC（单文件组件）

| 部分                  | 新增目标 | 超出信号                               |
| --------------------- | -------- | -------------------------------------- |
| `<script setup>`      | ≤ 150 行 | 超出时抽 Composable                    |
| `<template>` 嵌套层数 | ≤ 5 层   | 超出时提取子组件                       |
| Props 数量            | ≤ 6 个   | 超出时用 object prop 或 provide/inject |

### Composable（`use*.ts`）

- 一个 Composable 只管一个关注点（状态、数据请求、事件处理三类不混用）
- 新增 Composable 内单个函数目标 ≤ 60 行
- 暴露的返回值保持最小：只导出调用方真正用到的 ref / 函数，不把内部状态全量暴露

### 函数原子化

- 一个函数只做一件事：要么计算/转换数据，要么触发副作用，不混用
- 新增函数参数目标 ≤ 4 个；超过时用 options object 包裹
- 嵌套层数目标 ≤ 3 层；优先用 early return 扁平化

### 信号而非硬阻

上述数字是设计目标，不是 CI 门禁。若某组件确需更多行（如复杂表单编排、富文本渲染），在文件顶部注释说明原因。

## 8. 多分辨率适配与五层防复发护栏

目标是让后续新增页面**只关注业务逻辑**，不再在每个业务 SFC 里重复算侧边栏宽度和屏幕断点。所有新页面及大改页面必须遵守以下五层护栏：

1. **第一层 · 全局外壳独占视口差异（Shell）**
   - 侧边栏宽度/智能折叠、移动端侧滑抽屉、`100dvh` 高度、iOS `safe-area-inset-*` 安全区与平台助手悬浮球避让，统一由 `WorkspaceLayout.vue`、`AppSidebar.vue`、`TopContextBar.vue` 处理。
   - **禁止**业务页面自行编写 `ml-64`、`h-screen`、`safe-area` 或全局固定导航偏移。
2. **第二层 · 容器查询版布局原语（Layout Primitives）**
   - 高频骨架优先复用共享布局原语（`PageHeader`、`SplitWorkbench`、自适应卡片网格、`FilterToolbar`、`DataTable` + `PaginationBar`、`BaseDialog`），业务页面只选 Archetype 并填充插槽。
   - **禁止**在业务页裸写依赖窗口断点的复杂分栏（如 `xl:grid-cols-[1.28fr_0.72fr]`），避免侧边栏展开/收起或分屏时比例失真。
3. **第三层 · 容器查询（`@tailwindcss/container-queries`）**
   - 已作为 dev 依赖接入 Tailwind CSS 3.4（零运行时 JS 增量）。表单、卡片、工具栏一律按**父容器真实可用宽度**（`@container` / `@lg:` / `@xl:`）切列，而不是只看浏览器窗口总宽度。
4. **第四层 · 流体设计令牌与视口感知（Fluid Tokens & `useViewport`）**
   - 标题字号、区块间距、卡片内边距统一消费共享语义类（内部采用 `clamp()` 平滑过渡），避免 `1279px → 1280px` 跳变；大屏下普通表单与阅读区遵循最大宽度约束；指标与数值统一 `tabular-nums`。
   - 需要感知视口分档的壳层逻辑统一复用基于 `@vueuse/core` 的 `useViewport()`，禁止各组件散装绑定 `window.resize`。
5. **第五层 · 交付前多视口视觉门禁（双轨检验）**
   - 目标视口矩阵：大屏 `1920×1080`（抽查 `2560×1440`）、Mac `1512×982` / `1440×900` / `1280×800`、手机 `390×844` / `375×667`。
   - 交付前通过浏览器巡检（`browser-skill` 或 Playwright 多视口脚本）同时完成：
     - **程序化探测**：整页横向溢出、交互元素/按钮 AABB 重叠、悬浮元素遮挡、文本裁切、字体计算值采样与 `console.error` / 破图检查。
     - **真实截图看图复核**：逐张审阅字体美观度、功能按键重叠、截断与留白比例。
   - **一键离线回归命令**（默认输出至已 gitignore 的 `apps/platform-web/test-results/viewport-audit/`）：

     ```bash
     # 仅检查登录页（desktop 组：1920/1440/1280）
     pnpm --dir apps/platform-web audit:viewports -- --group=desktop --base-url=http://127.0.0.1:3000 --routes=/login

     # 携带登录态检查多路由与全视口（desktop + mobile），发现问题返回非零退出码
     pnpm --dir apps/platform-web audit:viewports -- --group=all --base-url=http://127.0.0.1:3000 --routes=/workspace/overview,/login --storage-state=.local-stack/auth.json --fail-on-issue
     ```

     注：`--storage-state` 仅传外部登录态文件，禁止将账号密码写入仓库脚本。

   - 手机端按 **P0（完整好用）/ P1（轻量可读）/ P2（桌面优先优雅降级）** 分层验收，不在 `390px` 强塞桌面级复杂工作台。

### 新页面 6 条底线自查

- 是否复用了布局原语，而非手写大段 `xl:grid-cols-[...]`？
- Flex/Grid 子项是否加了 `min-w-0`，防止长文案/ID 撑破布局？
- 是否避免了无 `max-w-full` 保护的固定像素宽度（如 `w-[480px]`）？
- 按钮是否配合 `whitespace-nowrap` 与父容器 `flex-wrap`，杜绝按钮重叠或挤成竖条？
- 数值与统计指标是否使用 `tabular-nums`，字体是否走统一系统无衬线栈？
- 是否已在目标视口真实截图确认无溢出、无重叠、无破版？

> **诚实边界**：五层护栏能消除绝大多数日常 CRUD、列表、表单、详情页的分辨率心智负担；超宽多列数据表、大型自定义画布或内嵌 Grafana 仍需按场景配置横向滚动、列折叠或 P2 桌面端提示。

完整演进方案与多视口验收进度见[平台前端多分辨率适配项目](../../../docs/projects/20261226-platform-web-responsive-adaptation/README.md)。
