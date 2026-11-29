# 专题 12：L2 裁判防偏见配置化（Position Swap + Few-shot 标尺闭环）

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：三端编码、单测/类型/构建及 `/browser` 真机全链路验收与 5 张关键截图全部通过，未部署生产）**

---

## 1. 业务背景与用户痛点

当前独立评测中台的 L2 语义裁判已在 `apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py` 中落实 CoT-first 与 4 档 Rubrics，并在底代码预留了 `position_swap` 参数，但距离白皮书 2.2.2 节要求的**“防偏见工程闭环”**仍有三处断层：

1. **Position Swap 能力沉睡且触发条件过窄**：前端考题抽屉与开考弹窗均未暴露开关；同时 `deepeval_adapter.py` 仅检查 `len(whitebox_context) > 1`（未覆盖多条 `retrieved_contexts`），且在 `CaseAdvancedDrawer.vue` 保存用例时只回传 `{ name }`，会丢失已有指标 `params`。
2. **Few-shot 黄金样例锚定缺失**：只靠通用文字 Rubric，不同模型或批次对“基本达标 / 完美”的边界理解容易漂移；需要轻量、不撑爆上下文的专家标定样例（摘要 + 理由，单指标上限 3 条）注入 `_build_criteria()`。
3. **L3 人工复核与 L2 裁判调优割裂**：业务专家在结果详情页标记 Pass/Fail 并填写理由后，无法一键把典型错判/高价值样本沉淀为该指标的 Few-shot 标尺。

**核心目标：**
**不新增 PG 表或数据库迁移**，完全复用 `Case.metrics[].params` 与 `EvalRun.target_snapshot_json`，贯通 `eval-runner` → `platform-api` → `platform-web` 三端，落地“单题/全局 Position Swap 按需开关 + 轻量 Few-shot 标尺配置 + L3 复核一键沉淀 Few-shot”完整闭环。

---

## 2. 方案与技术设计

### 2.1 零迁移数据契约设计

1. **指标级配置（`Case.metrics[].params`）**：
   - `position_swap?: boolean`：开启后对上下文/检索片段做正反序双向评判并取均值，在 `reason` 中输出 `[PositionSwap: Forward=..., Swapped=..., Avg=...]`。
   - `few_shot_examples?: Array<{ tier: string; input_summary: string; output_summary: string; rationale: string }>`：最多 3 条（控制裁判增量开销在 ~300 Token 内），在 `_build_criteria()` 中紧邻 4 档 Rubrics 之前注入 `【专家标定参考样例（Few-shot Anchor）】`。
   - 注：`few_shot_examples` 作用于全部基于 `GEval` 的 L2 指标（`TaskCompletion`、`EvidenceBoundary`、`BusinessFacts`、`RecommendationGrounding`、`ConversationalGEval`、`KnowledgeRetention`、`ToolCorrectness`、`ArgumentCorrectness`、`StepEfficiency`）；`position_swap` 作用于所有 `DEEPEVAL_METRICS`。
2. **批次级全局开关（`EvalRun.target_snapshot_json.judge_position_swap`）**：
   - `RunCreate` / `MatrixCreate` 新增可选字段 `judge_position_swap: bool = False`（默认关闭，不给日常回归翻倍费用）。
   - 控制面将其写入 `target_snapshot_json["judge_position_swap"]` 并在 `_serialize_run()` 透出。
   - `eval-runner` 的 `worker.py` 认领任务时读取该开关；若为 `True`，运行时为本次执行的所有 L2 指标注入 `params["position_swap"] = True`（不篡改冻结版本快照）。

### 2.2 L3 人工复核一键沉淀 Few-shot 闭环

- 新增控制面接口：`POST /api/evaluation/studio/run-cases/{run_case_id}/promote-few-shot`（需 `PROJECT_EVALUATION_MANAGE` 或 `PROJECT_EVALUATION_REVIEW` 权限，沿用项目隔离校验）。
- 请求体：`metric_name`、`tier`（默认按人类裁决映射 `"优秀 (0.9)"` 或 `"不及格 (0.4)"`）、`rationale`、可选 `input_summary` / `output_summary`（缺省时由控制面自动从冻结用例首轮输入与运行 `final_answer` 截断提炼）。
- 写入逻辑：定位同一 `suite_id` + `case_key` 的草稿 `EvalCase`，将新样例追加至目标指标的 `params.few_shot_examples`（最多保留最新 3 条，同 `rationale` 去重），提示“冻结发布新版本后生效”。

---

## 3. 本专题规划任务（实施与验证清单）

### Task 12.1：`eval-runner` 扩展 L2 Few-shot 注入、Position Swap 增强与全局透传
当前 `deepeval_adapter.py` 不支持 `few_shot_examples` 注入，且 `position_swap` 未覆盖仅多条 `retrieved_contexts` 的场景、`worker.py` 未读取批次级 `judge_position_swap` 开关。

**状态：** 已完成（done）。
**完成标准：** `contracts.py`、`deepeval_adapter.py` 与 `worker.py` 支持 `few_shot_examples`（上限 3 条）和 `position_swap`（用例级 + 批次级合并），单元测试验证通过。
**涉及位置：**
- `apps/eval-runner/src/eval_runner/domain/contracts.py`
- `apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py`
- `apps/eval-runner/src/eval_runner/worker.py`
- `apps/eval-runner/tests/test_eval_runner.py`

- [x] 在 `contracts.py` 增加 `FewShotExample` 模型及 `parse_few_shot_examples()` 校验辅助（上限 3 条，保留向前兼容）。
- [x] 在 `deepeval_adapter.py` 的 `_build_criteria()` 注入 `few_shot_examples`，完善 `position_swap` 触发条件（兼容 `len(whitebox_context) > 1` 或 `len(retrieved_contexts) > 1`）与正反序得分日志。
- [x] 在 `worker.py` 读取 `target_snapshot_json.judge_position_swap` 并在调用 L2 裁判前合并至 `Case.metrics`。
- [x] 补充 `eval-runner` 单元测试（`test_l2_few_shot_anchor_and_position_swap_and_global_override`，全套 `18 passed`）。

### Task 12.2：`platform-api` 控制面支持 `judge_position_swap` 透传与 L3 沉淀 Few-shot 接口
用户需要能在单配置开考和矩阵打擂时开启全局 Position Swap，并能从结果页直接把人工复核意见沉淀为用例指标的 Few-shot 标尺。

**状态：** 已完成（done）。
**完成标准：** `RunCreate`/`MatrixCreate` 支持 `judge_position_swap` 并经 `target_snapshot_json` 透出；`POST /studio/run-cases/{run_case_id}/promote-few-shot` 实现并通过 pytest 校验。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`
- `apps/platform-api/tests/test_evaluation_studio.py`

- [x] 在 `studio_schemas.py` 扩展 `RunCreate`、`MatrixCreate` 与新增 `PromoteFewShotRequest`。
- [x] 在 `studio_router.py` 与 `studio_service.py` 透传并序列化 `judge_position_swap`，实现 `promote_few_shot_example()`（含 3 条上限、按 `rationale` 去重与 `PROJECT_EVALUATION_MANAGE` 鉴权）。
- [x] 补充 `platform-api` pytest 单元测试（`test_l2_position_swap_and_promote_few_shot`，全套 `4 passed`）。

### Task 12.3：`platform-web` 实装防偏见配置抽屉、开考开关与 L3 沉淀按钮
前端目前保存用例时会丢弃 `metrics[].params`，且缺少配置 Few-shot、`position_swap` 与 L3 一键沉淀的界面。

**状态：** 已完成（done）。
**完成标准：** `CaseAdvancedDrawer.vue` 保留现有 `MetricSpec` 参数并可编辑 `position_swap` 与最多 3 条 `few_shot_examples`；`LaunchRunModal.vue` 支持勾选 `judge_position_swap`；`RunEvidenceDetail.vue` 展示 Position Swap 标记与「沉淀为 L2 标尺」交互；Vitest 单测、`vue-tsc`、`vite build` 通过。
**涉及位置：**
- `apps/platform-web/src/services/evaluation/studio.ts`
- `apps/platform-web/src/modules/evaluation/components/CaseAdvancedDrawer.vue`
- `apps/platform-web/src/modules/evaluation/components/LaunchRunModal.vue`
- `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue`
- `apps/platform-web/src/modules/evaluation/components/RunResultsPanel.vue`
- `apps/platform-web/src/modules/evaluation/composables/useEvaluationStudio.ts`
- `apps/platform-web/src/modules/evaluation/EvaluationStudioPage.vue`
- `apps/platform-web/src/modules/evaluation/components/L2AntiBiasConfig.spec.ts`

- [x] 更新 `studio.ts` 类型与 `promoteFewShotExample` API 客户端。
- [x] 修复 `CaseAdvancedDrawer.vue` 保存丢 `params` 问题，增加 L2 防偏见设置区（`position_swap` 开关 + 最多 3 条 Few-shot 样例增删）。
- [x] 在 `LaunchRunModal.vue` 增加「启用全局 L2 Position Swap 双向位置校验」选项并透传至单配置与矩阵开考。
- [x] 在 `RunEvidenceDetail.vue` / `RunResultsPanel.vue` / `useEvaluationStudio.ts` / `EvaluationStudioPage.vue` 增加 `PositionSwap 已开启` 徽标与「📌 沉淀为 L2 标尺」操作。
- [x] 补充前端 Vitest 单元测试（`L2AntiBiasConfig.spec.ts` 3 项 + 关联评测组件共 12 passed）并通过 `vue-tsc --noEmit` 与 `vite build`。

### Task 12.4：真实全栈 `/browser` 端到端验收与关键步骤截图
在本地全栈运行环境（`http://127.0.0.1:3000`）验证配置、开考、L2 防偏见打分、结果展示及 L3 沉淀闭环。

**状态：** 已完成（done）。
**完成标准：** 服务代码生效后，通过 `/browser` 完成考题高级配置保存 -> 开启 `judge_position_swap` 发起真实模型评测 -> 查看 `PositionSwap` 得分证据 -> 填写人工意见并沉淀为 Few-shot 标尺 -> 回到考题抽屉核验已落库，留存关键步骤截图。
**涉及位置：** `docs/projects/20261128-independent-eval-platform/12-l2-anti-bias-configuration.md`

- [x] 重启受影响后端服务（`platform-api` / `eval-runner`）并确认全栈健康检查通过。
- [x] 使用 `/browser` 执行全链路真实操作并截取 5 张关键步骤截图（全程中文，控制台与请求 0 报错）。
- [x] 记录实际验证结果与限制，同步更新 `README.md`、`docs/CONTEXT.md`、`docs/FEATURES.md` 与 `docs/CHANGELOG.md`。

---

## 4. 阶段验证与整体验收记录

### 2026-11-29 · 单元测试与构建验证
- `eval-runner`：`apps/eval-runner/.venv/bin/pytest apps/eval-runner/tests/test_eval_runner.py -q` → `18 passed`
- `platform-api`：`apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_studio.py -q` → `4 passed`
- `platform-web`：`pnpm --dir apps/platform-web exec vitest run src/modules/evaluation/components/L2AntiBiasConfig.spec.ts src/modules/evaluation/components/SelectiveEvaluation.spec.ts src/modules/evaluation/EvaluationStudioPage.spec.ts` → `3 files, 12 passed`；`pnpm --dir apps/platform-web run build`（`vue-tsc --noEmit && vite build`）通过。

### 2026-11-29 · `/browser` 真实全栈端到端验收（会话 `b7c3725c-f9f7-4465-a2de-b1ebcd1ed00b`）
- **环境**：本地全栈（`platform-web` `127.0.0.1:3000`、`platform-api` `127.0.0.1:2142`、`runtime-service` `127.0.0.1:8123`、`eval-runner`）；被测 Graph `dearflow_agent`，推理与裁判模型 `[chickener] Chickener DeepSeek (deepseek-v4.1-flash)`。
- **执行链路与真实观察**：
  1. 新建「`L2防偏见E2E验证集`」与用例 `case_001`，在 `CaseAdvancedDrawer` 勾选 `BusinessFacts` 与 `EvidenceBoundary`，开启 `Position Swap` 并添加第 1 条 Few-shot 样例（`不及格 (0.4)`），保存并冻结发布。
  2. 在开考弹窗勾选「启用全局 L2 Position Swap 双向位置校验」后先后提交开考（首轮 `v1` 批次 `#5035c3b7` 因题干未给订单号触发 `request_information` 中断记 `failed`；补充明确工具调用题干冻结 `v2` 后，批次 `#9c6d21c0` 以 `completed` 收口，综合 `97%`、`TSR 100%`、`0 错 / 0 故障`）。
  3. 展开 `#9c6d21c0` 取证详情，批次头显示 `PositionSwap 已开启` 徽标；`[L2] BusinessFacts` 得 `PASS (1)`（`[PositionSwap: Forward=1.00, Swapped=1.00, Avg=1.00]`），`[L2] EvidenceBoundary` 得 `PASS (0.9)`（`[PositionSwap: Forward=0.90, Swapped=0.90, Avg=0.90]`）。
  4. 填写 L3 人工复核理由后点击「📌 沉淀为 L2 标尺」，接口 `POST /api/evaluation/studio/run-cases/3900bd72-8942-48e1-bcab-f2f7f2b4478b/promote-few-shot` 返回 `200 OK`，提示 `已沉淀至「case_001」的 BusinessFacts 标尺（共 2 条，冻结发布新版本后生效）`。
  5. 切回「考题表格汇总」重新打开 `case_001` 高级抽屉，确认 `专家标定 Few-shot 黄金样例 (2/3)` 已持久化保存。
- **留存截图与说明**：保留 5 张关键步骤截图（`step_28_shot_1.png`、`step_45_shot_1_key_screenshot_2.png`、`step_67_shot_1_key_screenshot_3.png`、`step_69_shot_1_key_screenshot_4.png`、`step_71_shot_1_key_screenshot_5.png`），浏览器控制台与网络请求失败数为 0；验收后已同步补齐：1）`useEvaluationStudio.ts` 不可变数组替换修复表格浅监听刷新；2）`eval_copilot` 防偏见参数规范同步与 `copilot_save_cases` 同名指标参数继承保护；3）L2 裁判打分理由语言可配置参数（`judge_reason_language` / `params.reason_language`，默认 `"zh"` 简体中文，可选 `"en"`），四端单测与构建全绿（新增参数部分由单测/构建覆盖）；本轮未部署生产。
