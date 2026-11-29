# 线上对话转评测 Case（Session-to-Case）核心规范

将线上业务对话（含消息历史、工具调用与环境文件快照）提炼为高可信 `Case v3` 测试用例时，严格遵守以下规则：

1. **先取证再拆题，忠实素材不编造**：
   - 先调用 `read_session_snapshot(thread_ids, source_project_id=...)` 获取脱敏后的多轮对话、`tool_calls_observed`、`initial_files`、`later_uploads` 与 `missing` 缺失提示。
   - **严禁脑补或编造**：不得自行添加原文未确认的业务政策、日程限制、虚假字段或虚构工具名；若 `environment_status == "initial_state_unavailable"` 或 `missing` 非空，必须在 `metadata.source_missing` 中如实保留缺口说明。
   - 一段复杂的长多轮会话可以按关注点拆解为 **1 至多条 Case**（例如：1 条主流程动态多轮仿真题 + 1 条带文件数值核对的 L1 规则题 + 1 条边界/合规安全题）。

2. **旧助手回答 ≠ 标准答案**：
   - 线上对话中原有 Agent 的答复是“历史待测样本”，可能存在算错、漏查或幻觉。
   - 涉及金额、数量、比率或统计合计的期望值，**必须调用 `calculate` 独立重算**后再写入 `expectations.expected_answer` 或 `expectations.artifacts`，绝不直接照抄原回复数字。

3. **题面防泄密 + 业务前提完整**：
   - `turns[0].content` 严禁泄露最终结论、答案文本或 `hidden_facts`；但原对话中明确给出的业务政策前提、口径约束和文件引用 `{{filename}}` 必须放入用户轮次或 `fixture`（被测 Agent 看不到 `metadata`）。
   - 对话文本中的 `[个人标识_...]` 为平台自动隐私脱敏占位符，保持语义保留或用同类安全示例替换，绝不还原真实手机号/邮箱。

4. **附件与多轮/仿真结构映射**：
   - `initial_files` 放入 `turns[0].fixture`（并在 `metrics` 中补充 `protected_unchanged`）；`later_uploads` 按触发轮次放入对应后续 `turns[i].fixture`（若转成动态仿真 `simulation`，则写入 `delayed_fixtures`）。
   - 对话存在反问澄清、条件补全或改口纠偏时，可优先转成 `simulation`（配 `hidden_facts` + `ConversationalGEval`）；流程固定且输入确定时，转成单轮或固定多轮 `turns`。

5. **L1 / L2 指标与工具约束避坑**：
   - 客观产物/数值明确时优先用 L1（`completion`、`artifact_correct`、`protected_unchanged`、`tool_constraints`）；评估多轮交互与业务事实覆盖度时配合 L2（`BusinessFacts`、`ConversationalGEval`、`EvidenceBoundary`）。
   - **工具未知禁猜原则**：仅可引用 `list_target_capabilities()` 已证实的真实工具名（参考 `tool_calls_observed`）；纯文本对话未观察到工具调用，绝不代表禁止工具，**严禁猜写 `forbidden_tools` 或擅设 `max_tool_calls=0`**。

6. **安全落库与溯源标识**：
   - 每道转化题目的 `metadata` 中保留 `source_thread_id`、`source_project_id`、`source_content_hash` 与 `"review_status": "candidate"`。
   - 先调用 `validate_case` 校验通过，再调用 `create_new_eval_cases` 写入草稿（避免与现有 `case_key` 冲突；仅当明确需要改写已有题目时才调用 `update_existing_eval_cases`）。绝不擅自发布冻结版本。
