# 平台前端多分辨率适配与视觉巡检优化（多专题工程规划）

> **状态：** 已完成（engineering done — 阶段一 Mac/大屏适配、阶段二手机端适配、多轮真机热修复、桌面端可拖动平台助手、`FilterToolbar` 增强及离线 Playwright `pnpm audit:viewports` 回归门禁均已完成交付；线上前端运行 `748cfe79c`；真实 iOS Safari / Android WebView 多机型软键盘/刘海边界及既有 `WorkspaceLayout` 测试缺 `i18n` 已如实留档）
> **启动日期：** 2026-12-26
> **最近同步：** 2026-12-26（已对齐 `d258f87df` ～ `748cfe79c` 实际代码与上线状态）
> **影响范围：** `apps/platform-web`（前端单服务内的布局壳层、共享布局原语、Tailwind 容器查询配置、移动端热修复、规范文档与 `browser-skill` 多视口视觉巡检；不涉及后端接口、数据库或运行时契约变更）

## 业务背景与目标

此前前端主要在大分辨率显示器上开发，在 Mac 笔记本（实际 CSS 逻辑宽度多为 `1280px`、`1440px`、`1512px`）上查看时，部分页面存在挤压、换行错位和视觉失衡；手机端尚未系统体验，也未明确移动端应承接的能力边界。

本工程包含三个核心目标：

1. **分阶段把多端体验做好**：**先完成 Mac 笔记本与大分辨率适配和视觉验收，再推进手机端适配与视觉验收**。
2. **建立“以后只管写业务逻辑”的防复发底座**：通过容器查询、自适应布局原语、视口感知壳层、流体令牌和自动化巡检规范，让后续新增页面天然具备多分辨率适配能力，不再每次手动修断点。
3. **真实截图 + 视觉审阅闭环**：每次整改都基于多视口真实截图，结合 DOM 几何重叠检测与逐张看图审阅（检查字体美观、元素与功能按键重叠、截断、溢出与留白比例），修完再截图对比。

## 已确认的关键决策

| 决策项 | 结论 | 来源 |
| --- | --- | --- |
| 实施顺序 | **先 Mac + 大分辨率，后手机端** | 用户于 2026-12-26 确认 |
| 手机端范围 | 采用 P0（完整好用）/ P1（轻量可读）/ P2（桌面优先优雅降级）分层 | 用户于 2026-12-26 同意 |
| 首批整改顺序 | 壳层与共享原语 → 总览 → Chat / Dear Agent → Agents 列表与编辑 → 评测大厅 → Token 看板 → 链路诊断 / 指标大盘 | 用户于 2026-12-26 同意 |
| 视觉验证方式 | 必须产出真实截图并逐张看图检查字体美观度、功能按键重叠及分辨率异常 | 用户于 2026-12-26 明确要求 |
| 容器查询方案 | 已安装官方轻量 dev 依赖 `@tailwindcss/container-queries@0.1.1` 并注册至 `tailwind.config.js` | 用户于 2026-12-26 确认 |
| 规范固化 | 五层防复发护栏已写入 `frontend-development-playbook.md` 第 8 节与 `frontend-visual-baseline-standard.md` | 用户于 2026-12-26 要求 |
| 实时浏览器巡检工具 | 采用已连通 Chrome 的 `browser-skill`（`bsk 0.7.1`，支持自定义 `--width/--height/--dpr` 与手机预设模拟）；Playwright 仅作后续离线/CI 长期回归可选补齐 | AI 实测核验（2026-12-26） |
| 平台助手入口策略 | 手机端（`< lg`）收拢至顶栏右上角小人快捷按钮与左侧 `MobileNavDrawer` 页脚；桌面端（`lg+`）所有页面默认统一停靠右下角且支持自由拖拽记忆位置 | 用户于 2026-12-26 验收迭代确认 |

## 交付与热修复提交记录（`origin/main` 与 `sshmy1`）

| 提交 | 内容摘要 |
| --- | --- |
| `d258f87df` | 完成 Phase 0 基线、Phase 1 底座、Phase 2 大屏/Mac（D-01～D-11）与 Phase 3 手机端适配；注：含 `AgentEditorPage.vue`（忽略空白实质约 50 行，其余为 Prettier 重排）与 `tailwind.config.js` 格式化变更 |
| `091276f10` | 手机端按钮条换行热修复（13 个文件、22 处 `shrink-0`/`flex-nowrap`/固定宽），消除 `overflow-hidden` 下按钮裁切（如评测中心「前往评测打擂 →」与 `TraceDiagnosticsPage` 工具条） |
| `b5c75f7e9` | 将 `pb-24` 从 `WorkspaceLayout` 滚动容器迁入内层包裹消除底部空白条；修复 `ChatModelSelector` 无效 `bg-white/98` 与 `<Transition opacity-0>`、手机端自动 focus 顶起与 `ChatComposer` 行对齐 |
| `21383db88` | 权限与模型选择改为单容器 `fixed inset-0` 手机底部弹层（真机确认恢复可切换）；根壳改为 `fixed inset-0` 防上下拖动露黑边；`< lg` 隐藏浮动小人并接入 `MobileNavDrawer` 页脚 |
| `8043272d2` | 将 `DearAgentArtifactsPage` 左侧 `w-72 shrink-0` 会话栏在 `< lg` 收纳为实底滑出抽屉（消除手机主区压成竖条）；手机端 `TopContextBar` 右上角补回显眼「平台助手」快捷按钮 |
| `6964d2a41` | 桌面端平台助手悬浮入口新增 Pointer Events 拖拽避让、6px 防误触阈值与视口边界 clamp |
| `748cfe79c` | 按用户确认移除对话页右侧居中分支，桌面端所有页面默认统一停靠右下角（`bottom-4 right-4`），拖拽坐标全站共享 `localStorage`（当前线上版本） |

> **遗留关注点（如实留档）：** `748cfe79c` 将对话页默认位置改回右下角后，在 `1280×800` / `1440×900` 极窄对话态下需留意是否重新蹭到 `ChatComposer` 右下「发送」按钮（原 D-01）；目前用户可随时拖开避让并持久化记忆，后续真机/Mac 抽查若仍有遮挡再评估微调默认留白。

## 专题导航与总体状态

| 专题文档 | 核心范围 | 阶段 | 当前状态 |
| --- | --- | --- | --- |
| [01-architecture-and-guardrails.md](01-architecture-and-guardrails.md) | 响应式底座架构、容器查询选型、**五层防复发护栏**与业务开发规范 | 底座 | **已完成（done — 4/4）** |
| [02-desktop-and-mac-adaptation.md](02-desktop-and-mac-adaptation.md) | **第一优先级**：大屏（`1920/2560`）与 Mac（`1280/1440/1512`）壳层、共享组件与重点业务页适配 | 阶段一 | **已完成（done — 仅 Task 2.1 既有 `WorkspaceLayout` 测试缺 `i18n` 未越界修）**，浅深双主题复检通过 |
| [03-mobile-adaptation.md](03-mobile-adaptation.md) | **第二优先级**：手机端（`390/375`）P0/P1/P2 分层体验、侧滑抽屉、沉浸式页导航、热修复与安全区 | 阶段二 | **已完成（done）**，模拟器复检与多轮真机热修复已上线；真机剩余边界待抽查 |
| [04-visual-audit-and-regression.md](04-visual-audit-and-regression.md) | `browser-skill` / Playwright 多视口巡检、几何重叠/截断检测、**真实截图视觉审阅协议**与防回退门禁 | 全程贯穿 | **已完成（done — 5/5；`audit:viewports` 已实跑通过）** |

> 原标准模板文件 [plan.md](plan.md)、[tasks.md](tasks.md)、[verification.md](verification.md) 已升级迁入上述 4 篇专题，不再维护活跃进度。

## 执行路线图与当前位置

```text
Phase 0（基线取证）   已完成（30 组折叠 + 5 组展开，D-01～D-12）
        ↓
Phase 1（底座护栏）   已完成（含 FilterToolbar @container/#actions 增强与 Playbook 命令说明）
        ↓
Phase 2（Mac + 大屏） 已完成（浅深双主题复检通过；后续 build 覆盖 TraceDiagnosticsPage）
        ↓
Phase 3（手机端）     已完成（含 4 轮真机热修复并部署至 sshmy1 748cfe79c）
        ↓
Phase 4（收口固化）   已完成（audit:viewports 一键多视口回归脚本已落地并实跑通过）
```
