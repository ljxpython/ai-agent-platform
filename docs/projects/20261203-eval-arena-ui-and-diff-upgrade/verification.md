# 验证记录

## 1. 验收范围与要求

- **后端契约**：`compare_runs` 返回原有字段完全兼容，同时正确产出 `tool_events`、`simulation`、`tool_diff` 与 `macro_summary`（含 `metric_diffs` 与 `win_tie_loss`），且跨项目越权访问仍返回 404。
- **前端打擂大厅**：默认仅展开第 1 个评测集；点击评测集整行可展开/收起；支持评测集下拉、关键词搜索、聚类/时间流水视图切换；同 `matrix_group_id` 正确聚合；勾选 1～4 场高亮卡片并弹出底部悬浮对比栏。
- **前端取证与深度对比**：单场取证展示子指标得分卡与题目对照摘要；深度对比弹窗展示 4 联战局卡、L1/L2 子指标差分、可折叠胜负榜、显式裁判理由与工具链归因 Diff；无控制台报错、TypeScript 类型检查与生产构建通过。
- **真实环境边界**：本地开发阶段使用 SQLite 内存库与 Vitest 测试桩；生产整体验收（Final）已在 `sshmy1`（`http://49.233.222.54`）使用真实 PostgreSQL 数据库历史打擂样本通过 `/browser` 实测完成（注：`matrix_group_id` 多模型组卡因当前线上库 `matrix_group_id` 计数为 0，在本地 Vitest 覆盖，线上实测覆盖了其余全部真实链路）。

---

## 2. 阶段验证记录（Phase）

### 2026-12-03 · Task 1：后端对比契约扩展与单测

- **范围**：`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py` 与 `apps/platform-api/tests/test_evaluation_studio.py`（SQLite 内存库 + TestClient）。
- **执行**：`cd apps/platform-api && uv run pytest tests/test_evaluation_studio.py -q`
- **结果**：`21 passed in 14.99s`；新增 `test_compare_runs_includes_tool_diff_and_macro_metric_diffs` 验证 `tool_diff`（`jaccard_similarity=0.3333`、共有/独占工具及无工具时 `1.0`）、精简版 `tool_events` 剥离巨型输出字段、`macro_summary.metric_diffs` 与 `win_tie_loss`。
- **未覆盖**：`ruff` 在本地 `.venv` 未安装（后续由 Git pre-commit `ruff` 与 `ruff-format` 检查通过）；本地单测未直连 PostgreSQL。

### 2026-12-03 · Task 2–Task 4：前端单元测试、ESLint 与生产构建

- **范围**：`apps/platform-web` 评测中心全部模块（`src/modules/evaluation`）及 10 个新增/改动源文件。
- **执行**：
  - `cd apps/platform-web && pnpm test:run src/modules/evaluation`
  - `cd apps/platform-web && pnpm exec eslint ...`
  - `cd apps/platform-web && pnpm build`（包含 `vue-tsc --noEmit && vite build`）
- **结果**：
  - Vitest：`11 passed (11)` 测试文件、`64 passed (64)` 用例全通过（雷达图边距修复后复跑 `TaskHallOptimization.spec.ts` `13 passed`）。
  - ESLint & Prettier：pre-commit 检查全部通过。
  - 构建：`vue-tsc --noEmit` 0 错误，`vite build` 成功。

---

## 3. 整体验收记录（Final）

### 2026-12-03 · `sshmy1` 生产部署与 `/browser` 真实浏览器端到端验收

- **环境与版本**：
  - Git 提交：`62d9d82d` 已推送 `origin/main`（含后续雷达图边距与折行修复随本轮收尾补齐推送）；
  - `sshmy1` 控制面：`studio_service.py` 同步上线并重启 `agent-platform-api`，三服务（`agent-platform-api` / `agent-runtime-api` / `agent-runtime-worker`）均为 `active`，`http://127.0.0.1:2142/_system/probes/ready` 返回 `{"status":"ready","database_ready":true}`；
  - `sshmy1` 前端：按生产 `.env.production` 参数构建产物并发布至 `/www/wwwroot/agent-platform`（静态包指纹 `EvaluationStudioPage-DJmuV-XZ.js`），`http://127.0.0.1/` 返回 `200`。
- **实测样本与操作（管理员 `admin`，项目 `test` `17bc3aa1-5248-4237-874f-ffdcaa327ce5`，共 7 个评测集、20 场真实打擂）**：
  1. **同评测集默认折叠与手工展开/收起**：进入打擂任务大厅后仅第 1 个评测集 `DearFlow_工具链与数据实战`（5 场）默认展开，其余 6 个评测集（`数星星`、`GAIA_Batch1_38题全集` 等）全部默认折叠；点击 `数星星`（7 场）头部顺利展开再收起；全量接口 HTTP 200，Console Error 为 0。
  2. **单场白盒取证指标卡与紧凑对照**：展开 `数星星` 最新未达标记录 `#c2af1e86`（69.2%），顶部直接呈现 `completion (100)`、`BusinessFacts (65)`、`ConversationalGEval (70)`、`EvidenceBoundary (40)`、`KnowledgeRetention (50)` 5 张 L1/L2 核心指标得分卡；未点击每题「白盒证据详情」前即并排显示「标准黄金答案 vs 模型实际回答」及打分药丸。
  3. **多选联动高亮与底部悬浮对比栏**：通过左侧复选框勾选 `#c2af1e86`、右侧 `+ 对比` 按钮选中 `#21b42958`（81.7%）和 `#283f1dcf`（80%），3 张卡片整卡紫色高亮且左右控件同步切换为 `✓ 已选对比`，底部中央正常浮现深色毛玻璃 `FloatingCompareDock`（`已选 3 场打擂`、`清空`、`🩺 AI 诊断已选`、`✨ 启动多维深度对比 (3)`）。
  4. **深度对比弹窗 3 场排行、Tab 1 宏观对决与雷达图回归**：点击启动对比打开 `ComparisonPkDialog`，`GET /api/evaluation/studio/runs/compare` 返回 HTTP 200；顶部渲染 3 组同屏排行榜（🏆 `#21b429` 81.7%、`#283f1d` 80%、`#c2af1e` 69.2%）与设为 A/B 切换按钮；Tab 1 展示 4 联战局卡、ECharts 雷达图与 7 维+5 项 L1/L2 子指标差分矩阵。首轮实测发现左侧 `ConversationalGEval` 略微贴边裁切，当场将雷达半径调至 `52%` 并增加 14 字符自动换行后重新构建部署并强刷复验，标签全部完整显示、无裁切。
  5. **Tab 2 用例胜负榜工具轨迹 Diff 与 Tab 3 性能剖析**：切换至 Tab 2 显示默认折叠的单行列表及工具重合徽标（`SX-NIGHT-SKY-STARS-01` 显示 `工具重合: 50%`、`63.3% → 93.3%`）；展开后双列清晰对照基线 `search_web`（2 步）与对比组 `search_web` + `B独占: fetch_page [executed]`（3 步），下方直接可见每项 L1/L2 得分与裁判理由原文；切换至 Tab 3「性能与时延剖析」Token、费用与耗时进度条正常渲染；全程零控制台报错、零失败请求。
- **未覆盖说明**：当前 `sshmy1` 线上库中暂无 `matrix_group_id` 非空的多模型并行组记录，矩阵组卡 `MatrixGroupCard` 聚合形态由本地 Vitest 覆盖验收。
