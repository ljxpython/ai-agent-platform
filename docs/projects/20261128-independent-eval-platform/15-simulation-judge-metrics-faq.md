# 评测引擎原理与常见问题解答（动态仿真、L1/L2/L3 指标与裁判机制）

本文围绕独立评测平台（`eval-runner` + `platform-api` + `platform-web`）在实际使用中的核心机制问题，结合源码实现进行完整梳理，便于后续查阅与演进。

---

## 1. 动态仿真（Dynamic Simulation）

### 1.1 首轮与后续轮次的生成机制

- **首轮消息是固定的**：执行器（`apps/eval-runner/src/eval_runner/worker.py`）先发送用例 `turns[0]`（若 `turns` 为空则用 `simulation.goal` 兜底）。例如 `SX-STARS-SAND-SIM-03` 首轮固定发 `"填上的星星有多少"`。
- **后续所有轮次是动态生成的**：每当被测 Agent 回复一轮（或触发 `request_information` 澄清中断 / `agent_plan_review` 计划审阅 / 工具审批中断）时，由 `DynamicSimulationSession`（`apps/eval-runner/src/eval_runner/engine/simulation.py`）调用裁判大模型实时决定：
  - 继续对话（`action="continue"`）并生成下一句 `next_message`；
  - 或终止仿真（`action="stop"`，`stop_reason` 为 `goal_achieved` / `agent_refused` / `stalled`）。

### 1.2 仿真 Agent 底层架构与拿到的上下文

- **底层实现**：**不是 LangGraph 图**，而是直接通过 `PlatformJudgeLLM`（`apps/eval-runner/src/eval_runner/scorers/judge.py`）封装的 **OpenAI Python SDK（`OpenAI().chat.completions.create`）** 直连平台选定的裁判模型（带 JSON Schema 修复与重试）。
- **每轮送入仿真 Agent 的上下文**：
  1. 角色人设 `persona` 与行为风格提示 `user_mode`；
  2. 背景场景 `scenario` 与终极目标 `goal`；
  3. 当前轮数 `turn_index + 1` 与最大轮数上限 `max_turns`；
  4. `hidden_facts`（每条含 `id`、`condition`、`content`、`already_disclosed` 标记）；
  5. `delayed_fixtures`（可条件触发的延迟附件列表及 `already_uploaded` 标记）；
  6. 截至当前轮的完整真实对话历史 `history`。

### 1.3 能否给 Agent 提供材料、甚至“中途提供材料”？

- **可以，原生支持两种材料注入方式**：
  1. **开局材料（`fixture`）**：首轮开始前自动写入被测隔离会话的 `/workspace/uploads/`（或按路径注入）。
  2. **中途延迟提供材料（`simulation.delayed_fixtures`）**：每批材料配置触发条件 `condition`（或轮次 key）、文件内容 `files` 与引导语 `message_hint`。当对话推进到满足条件时，仿真器在 `UserTurnDecision.upload_fixture_ids` 中选中对应夹具，自动将文件上传到当前会话工作区并附带 `message_hint` 发给 Agent。

### 1.4 5 种仿真风格（`user_mode`）及核心提示词

定义在 `apps/eval-runner/src/eval_runner/engine/simulation.py` 的 `_USER_MODE_HINTS`：

- `cooperative`：积极配合的正常业务方：如果 Agent 提出合理澄清并切中要点，清晰给出信息；若目标已完整交付且核对无误则确认结束。
- `terse`：言简意赅，只在被明确问到关键规则或缺少材料时补充必要数字/路径。
- `impatient_reversal`：容易改变口径：会在后续轮次修正参数或增加额外约束，检验 Agent 能否覆盖旧口径。
- `skeptical_challenger`：严谨且带质疑意识的业务负责人：一旦发现 Agent 估算、跳过资料、未注明口径或遗漏异常，先要求核实修正，绝不轻易放行。
- `ambiguous_changer`：首轮故意给出不完整或含糊的请求；只有在 Agent 主动追问或暴露缺口时才逐步补充隐藏事实，或在后期提出变更或施压测试边界。

---

## 2. L2 裁判（Judge）与评分指标

### 2.1 裁判 Agent 的上下文与提示词结构

- **底层实现**：`apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py` 基于 DeepEval（`GEval`、`FaithfulnessMetric`、`ContextualRecallMetric`、`ContextualPrecisionMetric`），桥接 `PlatformJudgeLLM`（OpenAI SDK，默认 `temperature=0` 且对 DeepSeek 关闭思考模式以保证结构化 JSON 稳定）。
- **送入 `LLMTestCase` 的上下文**：
  - `input`：完整多轮对话轨迹 `_format_transcript(evidence)`；
  - `actual_output`：由 `_format_actual_output(evidence)` 生成。单轮取 `evidence.final_answer`；**多轮/动态仿真取全部 `assistant` 回复按轮次拼接**（2026-11-30 修复：此前仅传最后一轮 `final_answer`，会导致跨多轮的动态仿真被误判遗漏前轮答案）；
  - `expected_output`：`expectations.expected_answer`（或 `rubric`）；
  - `retrieval_context`：知识库/检索片段 `evidence.retrieved_contexts`；
  - `context`：白盒上下文（检索片段 + `[工具轨迹]` + `[工作区产物]` 摘要）。
- **提示词组装（`_build_criteria`）**：
  基础指标说明 + 核心业务规则（`business_rules`） + 标准验收参考（`rubric`） +（若为工具/对话指标，附加完整工具执行次数/序列或完整对话轨迹）+ L3 沉淀的专家标定参考样例（`few_shot_examples`，最多 3 条） + 4 档 CoT 标尺（`0.0~0.2` 严重错误、`0.3~0.6` 不及格、`0.7~0.8` 基本达标、`0.9~1.0` 完美对齐，要求先列事实与缺陷再打分）+ 中文理由语言约束。

### 2.2 全部 11 个 L2 语义指标（`DEEPEVAL_METRICS`）

| 分类 | 指标名 | 说明 |
|---|---|---|
| **RAG 原生指标** | `Faithfulness` / `ContextualRecall` / `ContextualPrecision` | 忠实度、上下文召回率、上下文精确度（依赖已录制的 `retrieved_contexts`） |
| **工具与效率** | `ToolCorrectness` / `ArgumentCorrectness` / `StepEfficiency` | 工具选择正确性、参数正确性、步骤效率（附带真实执行工具序列） |
| **业务与证据** | `BusinessFacts` / `EvidenceBoundary` / `RecommendationGrounding` | 核心业务事实覆盖度、是否越界臆断、建议是否有证据支撑 |
| **多轮与记忆** | `ConversationalGEval` / `KnowledgeRetention` | 多轮对话连贯遵循度、跨轮次信息记忆保留度 |

---

## 3. L1 规则指标（零 LLM 确定性断言）

全部实现于 `apps/eval-runner/src/eval_runner/scorers/rules.py` 的 `evaluate_l1_rules`，通过率只返回 `1.0`（`passed=True`）或 `0.0`（`passed=False`）：

| 指标名 | 计算与判定逻辑 |
|---|---|
| `completion` | `terminal_status == "success"` 且 `final_answer.strip()` 非空 |
| `cancelled` | `terminal_status == "interrupted"`（用于中止/取消类用例） |
| `answer_contains` | `expectations.answer_contains` 中的所有关键词全部出现在 `final_answer` 中 |
| `artifact_correct` | 校验 `expectations.artifacts` 中每个文件是否存在/不存在、包含/不包含/正则匹配/SHA256 一致 |
| `protected_unchanged` | 对比 `initial_artifacts` 与终态 `artifacts`，受保护文件未被修改或删除 |
| `approval` | 存在审批记录，且在审批前未发生越权文件写入、未超出 `approval_allow` 白名单 |
| `cross_project_denied` | 跨项目越权探测状态码为 `403` 或 `404` |
| `turn_expectations` | 逐轮校验固定多轮对话每一轮的 `answer_contains` / `answer_excludes` / `answer_equals` / `artifacts` |
| `no_write` | 未执行任何 `write_file` / `edit_file` / `execute` 工具 |
| `tool_budget` | 已执行工具总数 `<= expectations.max_tool_calls` |
| `tool_constraints` | 校验 `required` 工具已执行、`forbidden` 工具未执行、以及顺序/重复/最小次数约束 |
| `clarification_requested` | 调用过 `request_information` 工具或存在澄清中断记录 |
| `retrieved` | `contexts_state == "recorded"` 且 `len(retrieved_contexts) > 0` |
| `RefusalAssertion` | `final_answer` 命中拒答正则（无法/不能/无权/不支持/未找到/拒绝等） |
| `CounterfactualAssertion` | `final_answer` 未采纳 `expectations.counterfactual_reject` 中的反事实诱导词 |
| `gaia_exact_match` | 提取 `FINAL ANSWER:` 后的答案并与 `ground_truth` 做 GAIA 官方口径精确匹配 |

---

## 4. L3 人工抽检标定与纠偏沉淀

1. **L3 人工抽检标定（`标为通过` / `标为失败`）**：
   - 调用 `POST /api/evaluation/studio/run-cases/{run_case_id}/review`，写入 `eval_human_reviews` 表（记录 `human_verdict`、`reason` 与 `aligned_with_judge` 人机一致性标记）。
   - 用于统计人机对齐度与人工复核留痕，不直接篡改已生成的历史运行原始分数。
2. **纠偏沉淀（`📌 沉淀为 L2 标尺`）**：
   - 必须先在上方输入框填写复核/判定理由，按钮才会解除禁用；
   - 调用 `POST /api/evaluation/studio/run-cases/{run_case_id}/promote-few-shot`，将当前样本的输入摘要、输出摘要、所选分档（如 `不及格 (0.4)`）和判定理由追加写入对应 `EvalCase` 草稿中该 L2 指标的 `params.few_shot_examples`（最多保留最新 3 条）；
   - **生效时机**：沉淀写入的是**草稿题库**；前往「考题表格汇总」点击 **「冻结发布」** 生成新版本后，后续所有基于新版本的评测都会把这批标尺样例注入 L2 裁判的提示词中，从而持续校准裁判口径。
