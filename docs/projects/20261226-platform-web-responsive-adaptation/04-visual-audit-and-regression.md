# 专题 04：Playwright 多视口视觉巡检、看图审阅协议与防回退门禁

> **所属阶段：** 全程贯穿（Phase 0 基线 → Phase 2 Mac/大屏复检 → Phase 3 手机复检 → Phase 4 固化命令）
> **状态：** 已完成（5/5 工程任务完成；真实 iOS Safari / Android WebView 多机型真机边界已如实留档）
> **说明：** 本专题把用户明确要求的“**真实截图 → 逐张看图检查字体美观度、功能按键重叠及分辨率异常**”固化成可执行、可重复的工程协议。

## 1. 双轨检验机制（机器探测 + AI 真实看图）

只靠程序断言抓不住“丑、挤、字体不协调、留白怪”；只靠肉眼抽查又容易漏掉细微溢出和重叠。因此必须双轨并行：

### 轨道 A：Playwright 程序化几何与状态探测
在每个 `(路由, 视口, 主题)` 组合下自动采集：
1. **整页横向溢出**：`document.documentElement.scrollWidth > window.innerWidth + 1`（区分内部表格合法横向滚动 vs 整页爆屏）。
2. **可交互元素重叠检测（AABB 碰撞）**：遍历当前可见的 `button, a[href], input, select, textarea, [role="button"]`，排除父子包含关系与隐藏/离屏元素，检测两两矩形交集面积 > 阈值（如 `> 4px²`）的功能按键/控件冲突。
3. **悬浮元素遮挡检测**：单独检查平台助手悬浮球、固定底栏、toast 等 `position: fixed` 元素是否盖住了可见主操作按钮、发送键或分页按钮。
4. **文本裁切与异常竖排**：检查按钮/标题/标签是否 `scrollWidth > clientWidth + 2`（无省略号硬切）或单行短按钮异常折成 3+ 行竖条。
5. **字体与渲染基线采样**：记录 `body`、`h1`、`button`、表格单元的 `font-family`、`font-size`、`line-height`、`font-weight` 计算值，确保 Mac 下正确命中系统中文无衬线字体且字号层级不倒挂。
6. **运行健康**：捕获 `console.error`、`pageerror` 与破图（`img.complete && naturalWidth === 0`）。

### 轨道 B：真实高清截图 + AI 逐张看图审阅
使用图像读取能力逐张查看 Playwright 落盘的 PNG 截图（必要时分段截取长页与弹窗展开态），按以下 5 项清单出具结论（绝不口头脑补）：

| 审阅维度 | 重点看什么 | 缺陷分级 |
| --- | --- | --- |
| **1. 功能按键与元素重叠** | 顶栏按钮是否互压、页头按钮是否撞标题、表格操作列是否挤叠、悬浮球是否挡住输入框/发送键/分页、下拉菜单或弹窗是否被裁剪 | **严重（P0 必改）** |
| **2. 溢出错位与截断** | 整页横向滚动条、长文案/ID 撑破卡片、关键文案被截断到看不懂含义、滚动条出现在反常位置 | **严重 / 一般** |
| **3. 字体美观度与层级** | 字体是否发虚/回退成难看宋体、标题/正文/微标签对比度与粗细比例是否和谐、数字是否对齐、中英文混排间距是否舒适 | **一般 / 体验** |
| **4. 空间比例与留白均衡** | Mac `1280/1440` 下侧边栏与正文是否头重脚轻、双栏表单右栏是否瘦成一条、大屏 `1920/2560` 是否松散失焦、卡片是否留白不均 | **一般 / 体验** |
| **5. 主题与交互态完整** | 浅色/深色关键页面对比度、弹窗高度是否超屏（尤其 `1280×800` 和 `375×667`）、加载态/空态视觉是否体面 | **严重 / 一般** |

## 2. 巡检工具分工：`browser-skill`（实测主力）与 Playwright（长期门禁）

2026-12-26 已实测核验 `bsk 0.7.1`（Chrome 159 已连接，`emulate` 支持自定义 `--width/--height/--dpr` 与 `iphone-14` / `iphone-se` 等内置手机预设，`screenshot`、`evaluate`、`console`、`network` 均可用）：

- **本工程实测与看图评审优先使用 `browser-skill`**：可直接复用浏览器会话登录态（无需把凭据写死进脚本），遇到需要登录时可走 `request-help` 由用户手动登录一次，随后自动遍历路由、切换大屏/Mac/手机视口、运行 AABB 重叠与横向溢出 JS 探针并落盘 PNG 截图。
- **注意一项限制**：`bsk screenshot --full-page` 不支持嵌套滚动容器与虚拟列表（例如 `ChatPage` 消息流），这类页面需改用视口截图 + 滚屏分段截图。
- **Playwright 的定位**：作为后续可选的 CI / 无头离线自动回归脚本固化到仓库（非本轮启动前提）。

## 3. 视口与路由覆盖矩阵

| 阶段 | 视口 | 路由抽样范围 |
| --- | --- | --- |
| 阶段一（Mac + 大屏） | `1920×1080`、`1440×900`、`1280×800`（按需抽查 `2560×1440`、`1512×982`） | 登录、总览、Chat、Dear Agent、Agents 列表、Agent 编辑器、评测中心（含主要 Tab 与对比弹窗）、Token 看板、链路诊断、指标大盘、知识库（重点抽查浅色 + 深色） |
| 阶段二（手机端） | `390×844`、`375×667`（`isMobile: true`、`hasTouch: true`） | 全部 P0 页面完整路径（含打开侧滑抽屉与聊天历史抽屉）+ P1/P2 代表页面（检查无爆屏与降级提示） |

## 4. 任务清单

### Task 4.1：搭建多视口 Playwright 巡检与几何重叠探测脚本

现有 `playwright.config.ts` 只有单一 `Desktop Chrome` 项目，缺少可复用的多视口截图和自动重叠检测脚本。

**状态：** 已完成（done）。
**完成标准：** 提供可重复执行的巡检脚本与 `package.json` 快捷命令（`pnpm audit:viewports`），支持按 `--group=desktop|mobile|all` 分批运行，产出结构化 JSON 报告与按 `视口/路由.png` 命名的截图目录（默认落盘已 gitignore 的 `test-results/viewport-audit/`）。
**涉及位置：** `apps/platform-web/scripts/audit-viewports.mjs`、`apps/platform-web/package.json`

- [x] 新增支持视口参数与登录态复用的多视口巡检脚本（`scripts/audit-viewports.mjs`，不硬编码账号密码）
- [x] 实现横向溢出、交互元素重叠、悬浮元素遮挡、文本裁切、字体采样、破图与 console 报错检测
- [x] 验证 `desktop` + `mobile`（`--group=all`）5 档视口对着 `http://49.233.222.54/login` 均可独立跑出 PNG 与 `report.json`（均 0 问题）

**开发与验证进度：** 2026-12-26 已落地并实跑通过（20s 完成 1920/1440/1280/390/375 五档截图与探测，报告落盘于 `apps/platform-web/test-results/viewport-audit/report.json`）。注：未在脚本内硬编码登录凭据，鉴权路由通过 `--storage-state` 传入外部登录态文件执行。
**下一步：** 已收口。

### Task 4.2：Phase 0 —— 产出大屏与 Mac 改造前基线截图并逐张视觉审阅

在动任何业务样式前，先用真实图片把“现在究竟哪些地方丑、哪里重叠、字体哪里别扭”全部固定下来。

**状态：** 已完成（done）。
**完成标准：** 覆盖全部首批重点路由 ×（`1920×1080`、`1440×900`、`1280×800`）+ 关键展开态补抓；AI 逐张读取 PNG 完成视觉评审，在 `implementation/` 下输出带路由、视口、缺陷级别与根因方向的基线报告。
**涉及位置：** [phase0-desktop-mac-baseline.md](implementation/phase0-desktop-mac-baseline.md)

- [x] 跑通改造前大屏与 Mac 30 组折叠态截图/探针及 5 组 `1280×800` 展开态截图
- [x] AI 逐张查看截图，汇总字体美观度、按钮重叠、截断与比例问题分级清单（D-01 ~ D-12）

**开发与验证进度：** 2026-12-26 已完成 Phase 0 采集与看图审阅，控制台错误 0、破图 0；发现 3 项 P0 严重缺陷（悬浮球 100% 盖死 Dear Agent「发送」按钮并压住 Agents/Overview 按钮、Dear Agent 展开态顶栏挤飞用户菜单且「附件」截断成「附」、Token 看板 `1280×800` 折叠态右侧硬裁剪）、5 项 P1 一般缺陷与 4 项 P2 体验缺陷。详见 [phase0-desktop-mac-baseline.md](implementation/phase0-desktop-mac-baseline.md)。注：本阶段仅覆盖浅色模式大屏与 Mac，深色模式及手机端分别留待 Phase 2 复检与 Phase 3。
**下一步：** 启动 Phase 1（专题 01 底座：`useViewport`、流体令牌与布局原语）与 Phase 2（专题 02 大屏与 Mac 整改）。

### Task 4.3：Phase 2 —— 大屏与 Mac 整改后复检对比验收

验证专题 02 整改确实让 Mac 与大屏变美观且未引入新重叠/错位。

**状态：** 已完成（done）。
**完成标准：** 对所有已修改路由重跑相同视口与浅深双主题截图，AI 逐张对比修复前后图片，确认严重/一般级重叠、挤压与截断清零，字体与留白比例协调。
**涉及位置：** [phase0-desktop-mac-baseline.md](implementation/phase0-desktop-mac-baseline.md)（基线）

- [x] 重跑大屏与 Mac 第一刀 12 组 + 补充 3 组复检截图与探针（`1280×800` 核心页 `overlaps=[]`、`overflow=0px`、`clipped=0`）
- [x] 补跑第二刀 8 张截图（`observability` / `trace_diag` 浅色修正 + 6 张核心页面 `1280×800` 深色模式）并逐张看图通过
- [x] 如实留档 `dear_agent_1280_exp_v2` 双侧栏同时强开物理窄界与既有 `WorkspaceLayout` 测试缺 `i18n` 问题

**开发与验证进度：** 2026-12-26 全部 Phase 2 视觉复检完成，浅深双主题下 `overview`、`dear_agent`（默认折叠）、`usage`、`eval_runs`、`agent_new`、`agents`、`observability`、`trace_diag` 均干净均衡。
**下一步：** 进入 Task 4.4（Phase 3 手机端基线与整改复检）。

### Task 4.4：Phase 3 —— 手机端基线取证与整改后复检对比

按同样双轨标准验证专题 03 手机端效果（`390×844` / `375×667`），并明确标注模拟与真机的差异边界。

**状态：** 已完成（done）。
**完成标准：** 跑通手机端改造前/后截图（含侧滑抽屉打开态、聊天页输入态）；AI 逐张看图检查无按钮重叠、无整页横向溢出、字体清晰；如实记录需真机复核的项目。
**涉及位置：** [03-mobile-adaptation.md](03-mobile-adaptation.md)

- [x] 跑通手机端改造前 8 组基线 + 改造后 9 组 + 3 组收尾补检截图与探针（`overview`、`dear_agent`、`agents`、`usage`、`eval_runs`、`observability`、`overview_375x667` 均 `overlaps=[]`、`overflow=0px`、`clipped=0`）
- [x] AI 逐张审阅并现场捕获并修复 `MobileNavDrawer` 淡入半透明重影、`PageHeader` 按钮溢出、`MetricCard` `LangGrap` 截断
- [x] 记录真机补测边界（iOS Safari / Android WebView 地址栏高度、软键盘顶起、真实刘海/手势条）

**开发与验证进度：** 2026-12-26 全部 Phase 3 模拟验证与构建校验完成。
**下一步：** 若需长期无人值守 CI 回归，可单独推进 Task 4.5 Playwright 固化。

### Task 4.5：固化一键多视口回归门禁与项目整体验收

把本次巡检能力变成项目长期资产，避免以后新需求把分辨率适配再次写烂。

**状态：** 已完成（done — 工程收口与文档同步已完成；真机 iOS Safari / Android WebView 多机型软键盘与刘海安全区边界、既有 `WorkspaceLayout` 测试缺 `i18n` 及 `748cfe79c` 对话页右下角默认位实测关注点已如实留档）。
**完成标准：** 巡检命令与使用说明写入 `apps/platform-web/docs/frontend-development-playbook.md`；通过类型检查、相关单测、生产构建与 `python3 scripts/check_docs.py`；同步 `docs/CONTEXT.md`、`README.md` 与各专题状态。
**涉及位置：** `apps/platform-web/`、`docs/projects/20261226-platform-web-responsive-adaptation/`、`docs/CONTEXT.md`

- [x] 固化多视口回归命令（`pnpm audit:viewports`）与 Playbook 验收说明
- [x] 运行类型检查、相关单测、生产构建与文档校验
- [x] 汇总最终工程收口状态（严格区分已验范围、既有失败测试与未覆盖真机边界）

**开发与验证进度：** 2026-12-26 全部工程收口项已完成，等待后续用户按需真机抽查。
**下一步：** 项目工程交付收口；后续仅需用户真机确认体验细节。
