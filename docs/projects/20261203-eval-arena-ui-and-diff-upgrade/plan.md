# 技术方案与跨服务契约设计

## 1. 改动范围与原则

- **涉及服务**：`apps/platform-api`、`apps/platform-web`
- **不涉及**：数据库 Schema 迁移、`runtime-service`、`eval-runner`、鉴权与权限范围变更
- **兼容性原则**：`GET /api/evaluation/studio/runs/compare` 仅增量补充字段，保留现有全部顶层与单题字段，不破坏存量调用方与测试。

---

## 2. 后端契约扩展（`platform-api`）

改动位置：`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`

1. **`_serialize_compare_side` 补充 Agent 白盒数据**：
   - `tool_events`：从 `rc.results_json.get("tool_events")` 读取列表（默认 `[]`）；
   - `simulation`：从 `rc.results_json.get("simulation")` 读取摘要字典（默认 `None`）。
2. **`compare_runs` 逐题补充工具轨迹归因 `tool_diff`**：
   - 提取 `baseline` 与 `candidate` 的工具调用名序列（去重并保留状态摘要）；
   - 计算 `jaccard_similarity`（当双方均无工具调用时记 `1.0`）、`shared_tools`、`baseline_unique_tools`、`candidate_unique_tools`。
3. **`compare_runs` 顶层补充宏观汇总 `macro_summary`**：
   - `metric_diffs`：聚合 `baseline` 与 `candidate` 的 `summary_metrics.metrics_breakdown`（各指标 `layer`、`baseline`、`candidate`、`delta`、`percentage_delta`）；
   - `win_tie_loss`：`total_cases`、`candidate_won`、`baseline_won`、`tie`、`regressed`、`improved`（便于前端直接展示胜负平战局卡，同时兼容前端已有 `counts`）。

---

## 3. 前端架构与组件拆分（`platform-web`）

改动范围：`apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/`。

为遵守前端新增代码粒度规范，避免继续膨胀单文件组件，新增聚焦子组件与纯计算工具：

1. **打擂任务大厅（`RunResultsPanel.vue` + `components/FloatingCompareDock.vue` + `components/MatrixGroupCard.vue`）**：
   - **按评测集默认折叠**：用 `hasInitializedCollapse` 仅在首次拿到数据时展开第 1 个评测集，后续轮询保留用户手动折叠状态；评测集整行头部支持点击展开/收起。
   - **筛选与双视图**：工具栏增加评测集下拉框、关键词搜索框（匹配题库名、模型名、Graph、巡检名、Run ID）、视图切换（`评测集聚类` vs `时间流水`）、触发类型筛选与「发起新打擂」直达入口。
   - **矩阵组聚合（`MatrixGroupCard.vue`）**：在评测集聚类列表与时间流水中，将同一 `matrix_group_id` 下的多场 Run 聚合成一张矩阵战报卡，展示参战模型/配置小卡横向得分与延迟对比，支持单场选中对比、切换查看某模型取证或一键发起组内对比。
   - **选中对比与底部悬浮栏（`FloatingCompareDock.vue`）**：左侧自定义圆角复选框与右侧「+ 对比 / ✓ 已选对比」按钮完全同步状态，选中时整张卡片高亮；支持勾选 1～4 场，选满 1 场及以上即在屏幕底部居中显示悬浮操作栏（已选胶囊可单独移除、清空、AI 诊断已选、启动深度对比）。
2. **单场白盒取证升级（`RunEvidenceDetail.vue`）**：
   - 在 4 个通用统计卡下方新增「核心维度指标得分卡（Metrics Breakdown）」，展示 `summary_metrics.metrics_breakdown` 各指标平均分、通过率与分层（L1/L2）；
   - 题目卡片默认直接展示「标准黄金答案 / 判定要点 vs 模型实际回答（限 3 行可就地展开全文）」与 L1/L2 得分药丸，点击「白盒证据详情」再展开多轮对话流水、工具链、仿真轴与 L3 人工标定。
3. **多维深度对比工坊升级（`ComparisonPkDialog.vue` + `utils/compareMetrics.ts`）**：
   - **支持 2～4 组对比视图**：若从悬浮栏传入 3～4 个 Run ID（或由同 `matrix_group_id` 打开），弹窗顶部展示 N 路横向总览对照表（标明各项冠军 🏆），下方保持任意两方深度 1v1 Diff（通过顶栏基准/对比下拉选择器随时切换，下拉项显示 `#ID · 题库 · 模型 [综合分]`，默认高亮同题库场次）；
   - **Tab 1 宏观概览对决**：顶部新增 4 联战局 KPI 卡（综合得分差、TSR 通过率差、胜负平战况、退化预警），下方展示 ECharts 雷达图与「7 维执行效能 + L1/L2 子指标差分矩阵」；
   - **Tab 2 用例胜负榜**：默认改为单行紧凑折叠条（胜负状态、`case_key`、题目摘要、`工具重合: XX%` 徽标、得分变化、TTFT 变化），点击展开双列深度对比：黄金答案、A/B 工具调用链归因（共有/A独占/B独占 + 状态）、输出正文、以及**直接可见的 L1/L2 逐项裁判理由原文**。

---

## 4. 风险与边界说明

- **向后兼容**：历史旧数据若没有 `tool_events` 或 `metrics_breakdown`，前端按空数组/缺失占位渲染，不报错；旧有 `TaskHallOptimization.spec.ts` 中对按钮名称和基础交互的断言在重构中需兼容或明确同步更新。
- **本地验证与真实环境区分**：本地开发以 `pytest`、`vitest`、`vue-tsc`、`vite build` 为阶段验证；跨服务真实浏览器联调与大模型实跑需视隔离环境就绪情况另行验证。
