# Case v3 规范与出题基本准则

1. **顶级字段结构**：
   - `case_key`: 唯一标识（仅允许字母、数字、下划线、连字符、点号，如 `G-REFUND-01`）。
   - `split`: `"dev"`（平时调试）或 `"holdout"`（上线盲测）。
   - `turns`: 固定首轮或静态多轮数组 `[{"role": "user", "content": "...", "fixture": {"orders.csv": "..."}}]`。如果用户上传了参考文件或需要沙箱数据（含故意损坏的配置文件如 `broken_config.json`），优先把样本数据放入顶层 `fixture` 或 `turns[0].fixture`（执行时会自动统一归集并绕过结构解析安全落盘），提示词里用 `{{orders.csv}}` 引用实际沙箱路径。
   - `simulation`: 动态多轮博弈配置（不开启则传 `null`）。
   - `expectations`: `expected_answer`（仅纯问答或 RAG 需要参考文本时填写，工具/写文件题可留空）、`answer_contains`（仅填写标准化字面关键词列表，严禁写正则）、`artifacts`（物理文件校验数组）、`tool_constraints`（工具调用与参数边界）。
   - `metrics`: 指标数组，至少包含 `["completion"]`。支持纯字符串（如 `["completion", "BusinessFacts"]`）或带防偏见参数的 `MetricSpec` 对象（如 `{"name": "BusinessFacts", "params": {"position_swap": true, "reason_language": "zh", "few_shot_examples": [{"tier": "不及格 (0.4)", "input_summary": "...", "output_summary": "...", "rationale": "..."}]}}`）。其中 `reason_language` 可选 `"zh"`（默认简体中文）或 `"en"`；`few_shot_examples` 单指标上限 3 条，且必须包含 `tier`、`input_summary`、`output_summary`、`rationale` 四个非空字段。修改已有题目时，未显式传入 `params` 的同名指标会自动保留其原有防偏见配置。

2. **关键红线**：
   - `turns[0].content` 里**绝对禁止泄漏答案、隐藏事实内容或预期文件具体结果**。
   - 引用 `{{filename}}` 占位符前，必须在 `fixture` 或 `delayed_fixtures` 中精确声明同名的 `filename`。
   - 涉及任何金额、比率、聚合计数或时间戳对比，必须先调用 `calculate` 核算精确结果再写入 `expected_answer` 或 `artifacts`。
   - 需要修改或生成文件时，默认输出目录为 `/workspace/work/...`。
