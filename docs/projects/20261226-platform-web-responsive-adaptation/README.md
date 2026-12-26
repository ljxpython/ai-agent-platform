# 平台前端多分辨率适配与视觉巡检优化（多专题工程规划）

> **状态：** 规划中（技术方向、优先顺序、手机端分层与首批整改顺序已获用户确认；待确认巡检环境/账号后进入实施）
> **启动日期：** 2026-12-26
> **影响范围：** `apps/platform-web`（前端单服务内的布局壳层、共享布局原语、Tailwind 容器查询配置、规范文档与 Playwright 多视口视觉巡检；不涉及后端接口、数据库或运行时契约变更）

## 业务背景与目标

此前前端主要在大分辨率显示器上开发，在 Mac 笔记本（实际 CSS 逻辑宽度多为 `1280px`、`1440px`、`1512px`）上查看时，部分页面存在挤压、换行错位和视觉失衡；手机端尚未系统体验，也未明确移动端应承接的能力边界。

本工程包含三个核心目标：

1. **分阶段把多端体验做好**：**先完成 Mac 笔记本与大分辨率适配和视觉验收，再推进手机端适配与视觉验收**。
2. **建立“以后只管写业务逻辑”的防复发底座**：通过容器查询、自适应布局原语、视口感知壳层、流体令牌和自动化巡检门禁，让后续新增页面天然具备多分辨率适配能力，不再每次手动修断点。
3. **真实截图 + 视觉审阅闭环**：每次整改都基于 Playwright 多视口真实截图，结合 DOM 几何重叠检测与人工/AI 逐张看图审阅（检查字体美观、元素与功能按键重叠、截断、溢出与留白比例），修完再截图对比。

## 已确认的关键决策

| 决策项 | 结论 | 来源 |
| --- | --- | --- |
| 实施顺序 | **先 Mac + 大分辨率，后手机端** | 用户于 2026-12-26 确认 |
| 手机端范围 | 采用 P0（完整好用）/ P1（轻量可读）/ P2（桌面优先优雅降级）分层 | 用户于 2026-12-26 同意 |
| 首批整改顺序 | 壳层与共享原语 → 总览 → Chat / Dear Agent → Agents 列表与编辑 → 评测大厅 → Token 看板 → 链路诊断 / 指标大盘 | 用户于 2026-12-26 同意 |
| 视觉验证方式 | 必须产出真实截图并逐张看图检查字体美观度、功能按键重叠及分辨率异常 | 用户于 2026-12-26 明确要求 |
| 容器查询方案 | 已安装官方轻量 dev 依赖 `@tailwindcss/container-queries@0.1.1` 并注册至 `tailwind.config.js` | 用户于 2026-12-26 确认 |
| 规范固化 | 五层防复发护栏已写入 `frontend-development-playbook.md` 第 8 节与 `frontend-visual-baseline-standard.md` | 用户于 2026-12-26 要求 |
| 实时浏览器巡检工具 | 优先采用已连通 Chrome 的 `browser-skill`（`bsk 0.7.1`，支持自定义 `--width/--height/--dpr` 与手机预设模拟）；Playwright 仅作后续离线/CI 长期回归可选补齐 | AI 实测核验（2026-12-26） |

## 环境核查事实（2026-12-26）

- **`scripts/local-stack.sh status`**：当前为 `primary` 环境（Web `127.0.0.1:3000` / API `127.0.0.1:2142` / Runtime `127.0.0.1:8123`），5 个服务（`runtime-api`、`runtime-worker`、`platform-api`、`eval-runner`、`platform-web`）当前均处于 **`stopped`** 状态。
- **本机 Mac 主屏**：`2560 x 1600 Retina`（默认 2× 逻辑分辨率为 `1280×800`，正好压在 Tailwind `xl` 断点边界上）。
- **`browser-skill` 状态**：`bsk 0.7.1` daemon 运行中，已连接 Chrome 159（协议 2.1，无版本偏差），支持 `emulate` 任意视口和手机预设、`screenshot`、`evaluate`、`console`、`network` 及人工协助登录（`request-help`）。

## 待确认项（阻塞启动 Phase 0 基线截图）

- **是否启动本地 `primary` 栈并确认登录方式**：是否由我执行 `scripts/local-stack.sh start` 拉起本地服务并用你的浏览器登录态（或 `request-help` 由你完成一次登录）进行 `browser-skill` 多视口巡检？

## 专题导航与总体状态

| 专题文档 | 核心范围 | 阶段 | 当前状态 |
| --- | --- | --- | --- |
| [01-architecture-and-guardrails.md](01-architecture-and-guardrails.md) | 响应式底座架构、容器查询选型、**五层防复发护栏**与业务开发规范 | 底座 | 进行中（2/4 done，2/4 partial） |
| [02-desktop-and-mac-adaptation.md](02-desktop-and-mac-adaptation.md) | **第一优先级**：大屏（`1920/2560`）与 Mac（`1280/1440/1512`）壳层、共享组件与重点业务页适配 | 阶段一 | **已完成（done）**，浅深双主题复检通过 |
| [03-mobile-adaptation.md](03-mobile-adaptation.md) | **第二优先级**：手机端（`390/375`）P0/P1/P2 分层体验、侧滑抽屉、沉浸式页导航、悬浮球与安全区 | 阶段二 | **已完成（done）**，`390/375` 模拟复检通过 |
| [04-visual-audit-and-regression.md](04-visual-audit-and-regression.md) | `browser-skill` / Playwright 多视口巡检、几何重叠/截断检测、**真实截图视觉审阅协议**与防回退门禁 | 全程贯穿 | 进行中（Phase 0/2/3 均已完成；仅 Task 4.5 离线 CI 门禁按需固化） |

> 原标准模板文件 [plan.md](plan.md)、[tasks.md](tasks.md)、[verification.md](verification.md) 已升级迁入上述 4 篇专题，不再维护活跃进度。

## 执行路线图

```text
Phase 0（基线取证）  04 搭建多视口巡检与重叠检测 → 产出 Mac + 大屏改造前真实截图与缺陷清单
        ↓
Phase 1（底座护栏）  01 落地容器查询、流体令牌、useViewport 与布局原语
        ↓
Phase 2（Mac + 大屏）02 升级桌面壳层与共享组件 → 按首批顺序整改重点页面 → 04 逐张看图复检对比
        ↓
Phase 3（手机端）    03 补安全区、侧滑抽屉、沉浸式导航、悬浮球避让与 P0/P1/P2 分层 → 04 手机截图复检
        ↓
Phase 4（收口固化）  01 同步 Playbook/视觉基线规范 + 04 固化一键回归命令 + 全量测试构建与真机边界说明
```
