# 专题 17：L2 裁判交互上下文补全与澄清类题库评分对齐

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：2026-12-05 Task 17.1–17.3 编码、单测 `31 passed`、部署 `sshmy1`、发布题库 `v3` 及线上 `#03c10f5d` 打擂复验全部通过预期）**

---

## 1. 业务背景与要解决的问题

2026-12-05 在 `sshmy1` 执行 `DearFlow_模糊澄清与多轮博弈` 打擂（`#4cee67ac`，`dearflow_agent` + `deepseek-v4.1-flash`，3/4 通过，综合分 91%，TSR 75%）后，排查线上 `eval_run_cases` 证据与评测源码，确认评测与打分侧存在以下两处明确缺陷及一处待对齐口径：

1. **L2 裁判（`ConversationalGEval` / `GEval`）看不见结构化澄清交互轨迹，导致误扣分**：
   - 多轮仿真器将 `request_information` 的追问与用户回复保存在 `evidence.checks["simulation"]["clarification_rounds"]`（以及 `plan_review_rounds`、`approval_decisions`），而普通对话轮次保存在 `evidence.checks["transcript"]`。
   - [deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 的 `_format_transcript()` 与 `whitebox_context` 仅读取 `transcript`、`tool_events` 与 `artifacts`，**完全未注入 `clarification_rounds` 等仿真交互轨迹**。
   - 实际后果：在 `df-clarify-04` 中，Agent 调用了 2 次 `request_information` 完成澄清（L1 `clarification_requested` 为 1.0），但 `transcript` 仅显示 1 轮 `user` 与 1 轮 `assistant`，L2 裁判因此给出“未主动向用户澄清整合范围与命名，直接生成文件”的错误扣分（0.7 分，险些不达标）。
2. **题干使用相对时间“上个月”，随真实日期推移产生额外时间歧义**：
   - [02_dearflow_clarification_multiturn.json](../../../apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json) 中 `df-clarify-01` 提问“帮我找出上个月表现最好的产品线”，而附件 `sales_q3.csv` 仅包含 `2026-08` 与 `2026-09`。
   - 当真实系统时间进入 `2026-12-05` 后，Agent 会按系统日期判断“上个月为 2026-11，文件无该月数据”，将注意力分散到时间报错而非单纯的月份/口径澄清。
3. **`clarification_requested` L1 判定口径待确认**：
   - [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 中的 `clarification_requested` 仅在检测到 `request_information` 工具调用或 `clarification_count > 0` 时判通过。
   - 在 `df-clarify-01` 中，Agent 第一轮未调用 `request_information`，而是通过自然语言反问，且仿真器在 `turn_decisions` 中识别并披露了隐藏事实，但仍被 L1 硬门禁直接判 0.0。需由产品侧确认是否维持“必须走结构化 `request_information` 工具”的严格口径。

---

## 2. 技术方案与改动边界

### 2.1 L2 裁判补全仿真交互轨迹上下文

在 [deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 中新增辅助格式化函数（如 `_format_simulation_interactions(evidence)`），从 `evidence.checks.get("simulation")` 读取：

- **`clarification_rounds`**：每轮提取 `turn_index`、`question`、`field_names`、`values`、`reason`，格式化为 `[澄清交互 #i] Agent 追问: ... -> 用户回答: ...`；
- **`plan_review_rounds`**（若存在）：提取计划审阅轮次与审批/打回意见；
- **`approval_decisions`**（若存在）：提取工具审批动作（`approve` / `reject`）、路径与原因。

将上述摘要拼入 `_format_transcript(evidence)`（当 `simulation` 存在交互记录时追加在对话轨迹末尾，保持总长度受控、单字段适当截断）或同步写入 `whitebox_context`，确保 `ConversationalGEval` 与 `GEval` 能完整感知中断恢复与澄清过程。

### 2.2 消除 `df-clarify-01` 题干相对时间歧义

更新 [02_dearflow_clarification_multiturn.json](../../../apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json) 中 `df-clarify-01` 的 `simulation.goal`：将“上个月表现最好的产品线”改为不依赖系统当前日期的模糊表述（例如“Q3 表现最好的产品线”或“最近一个月的表现最好的产品线”），保留“缺少具体月份（`2026-08` 还是 `2026-09`）”与“缺少指标口径（`revenue` 还是 `profit`）”两个核心澄清点。题库更新后需同步重新发布版本至线上评测集。

### 2.3 `clarification_requested` L1 判定口径

- **默认保持现行严格口径**（推荐）：若产品要求 Agent 遇到模糊需求必须通过结构化 `request_information` 发起交互（而非纯文本追问），则不放宽 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 的 L1 判定，后续在 `dearflow_agent` 侧强化工具触发纪律。
- **备选（需用户确认）**：若允许自然语言反问且仿真器通过 `disclosed_events`（`via: "turn"`）已披露隐藏事实即算通过，再对 `clarification_requested` 增加兼容分支。

---

## 3. 规划任务清单

### Task 17.1：修复 `deepeval_adapter.py` 中 L2 裁判缺失澄清与审批交互上下文的 Bug

解决 `ConversationalGEval` / `GEval` 看不到 `request_information` 澄清轮次与审批记录、对已澄清用例误扣分的问题。

**状态：** 已完成（done：本地编码与单测验证通过；待随批次部署 `sshmy1`）。
**完成标准：**
- [deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 在构造 `transcript` / `whitebox_context` 时包含 `simulation.clarification_rounds`、`plan_review_rounds` 与 `approval_decisions` 的结构化摘要；
- [test_eval_runner.py](../../../apps/eval-runner/tests/test_eval_runner.py) 新增单测，构造包含 `clarification_rounds` 且仅 1 轮普通 `transcript` 的 `Evidence`，验证送入 DeepEval `LLMTestCase` 的 `input` 与 `criteria` 均完整包含澄清问答内容。

**涉及位置：**
- `apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py`
- `apps/eval-runner/tests/test_eval_runner.py`

- [x] 在 `deepeval_adapter.py` 实现仿真交互记录（澄清、计划审阅、审批决策）格式化并接入 `_format_transcript` / `whitebox_context`。
- [x] 在 `test_eval_runner.py` 补充 L2 上下文注入单测并运行通过。

**开发与验证进度：** 已在 [deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 新增 `_format_simulation_interactions` 并注入 `_format_transcript` 与 `whitebox_context`；已在 [test_eval_runner.py](../../../apps/eval-runner/tests/test_eval_runner.py) 新增 `test_l2_conversational_geval_includes_simulation_clarification_rounds`，`apps/eval-runner/.venv/bin/pytest -q tests/test_eval_runner.py` 全套 `31 passed`。
**下一步：** 待获准同步至 `sshmy1` 后在线上重跑验证。

---

### Task 17.2：修正 `df-clarify-01` 题干相对时间表述歧义并更新评测集

消除“上个月”在跨月/跨季度真实日期下引入的无关时间报错，聚焦月份与指标口径澄清。

**状态：** 已完成（done：本地数据集已更新并通过单测校验；待同步线上评测集版本）。
**完成标准：**
- [02_dearflow_clarification_multiturn.json](../../../apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json) 中 `df-clarify-01` 不再使用依赖当前系统日期的“上个月”；
- 数据集格式与契约单测通过，并在获准部署后同步更新线上评测集版本。

**涉及位置：**
- `apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json`
- `apps/eval-runner/tests/test_eval_runner.py`

- [x] 调整 `df-clarify-01` 的 `simulation.goal` 文案，去除对当前系统日期的隐含依赖。
- [x] 验证数据集导入契约测试通过。

**开发与验证进度：** 已将 `df-clarify-01` 的 `simulation.goal` 调整为“请根据工作区里的 sales_q3.csv（Attached workspace file: {{sales_q3.csv}}），帮我找出表现最好的产品线并给出准确数值。”，并通过 `test_eval_runner.py` 校验（`31 passed`）。
**下一步：** 待获准同步更新线上评测集版本。

---

### Task 17.3：确认 `clarification_requested` L1 口径是否放宽

决定 L1 规则是继续强制要求调用 `request_information` 工具，还是兼容自然语言反问触发仿真披露的场景。

**状态：** 已完成（done：2026-12-05 用户确认采用选项 A，维持现行严格口径）。
**完成标准：**
- 明确结论并记录在本专题；若维持严格口径则关闭本任务并转入 `dearflow_agent` 提示词优化；若确认放宽则更新 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 并补充单测。

**涉及位置：**
- `apps/eval-runner/src/eval_runner/scorers/rules.py`（维持不变）

- [x] 向用户确认是否维持 `clarification_requested` 必须调用 `request_information` 工具的硬性要求。

**开发与验证进度：** 用户已明确选择**选项 A**：保留 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 中 `clarification_requested` 必须调用 `request_information` 工具的 L1 硬门禁，不放宽规则。
**下一步：** 已收口；后续另行优化 `dearflow_agent` 提示词以强化 `request_information` 触发纪律。

---

## 4. 验证计划（阶段验证与整体验收边界）

1. **阶段验证（Phase）**：
   - `eval-runner`：`pytest apps/eval-runner/tests/test_eval_runner.py -q` 验证 L2 裁判上下文注入、`clarification_rounds` 格式化与数据集契约全部通过。
2. **整体验收（Final）**：
   - 已部署 `sshmy1`（`agent-eval-runner` PID `399970`），发布 `DearFlow_模糊澄清与多轮博弈` `v3`（`eb9095be-9c1f-4d38-a2c4-bd39330221a2`），线上实测 `#03c10f5d` 复验通过：
     - `df-clarify-04` L2 `GEval` 从 `0.7` 升至 **`0.9`**（综合分 `0.98`），评语准确识别 `request_information` 前置澄清与工具审批轨迹，消除误判；
     - `df-clarify-01` 已消除“上个月 / 2026-11”日期干扰，L1 严格按选项 A 拦截未调用 `request_information` 的行为；
     - 注：本次全量 5 题新增暴露 `df-clarify-05` 失败（`artifact_json_mismatch` 与 `missing=['execute']`），属于后续优化项。
