# 专题 18：出题专家（Eval Copilot）防坑规范升级与写库前静态校验

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**部分完成（partial：2026-12-05 Task 18.1–18.3 本地实现与单测 `10 passed` 全部通过，`v4` 已上线；`eval_copilot` 改动待随批次部署 `sshmy1` 并实机复验）**

---

## 1. 业务背景与要解决的问题

在 2026-12-05 `sshmy1` 复验打擂（`#03c10f5d`，`DearFlow_模糊澄清与多轮博弈` `v3`）中，`df-clarify-01` 与 `df-clarify-05` 先后暴露出“题目本身设计有歧义或约束自相矛盾，导致被测 Agent 逻辑正确却在 L1 硬断言挂掉”的出题侧隐患：

1. **未向被测 Agent 说明 JSON/CSV 期望结构，却用 `json_subset` 硬卡顶层 Key**：
   - `df-clarify-05` 题干仅要求“按区域汇总写入 `/workspace/work/cny_summary.json`（保留两位小数）”，未给出 JSON 结构示例。Agent 按常规工程规范生成了带 `currency`、`regions`、`total` 与 `amount_cny_display` 的结构（L2 `GEval` 给予 1.0 满分），但 `expectations.artifacts` 却硬断言顶层必须为 `{"east": 720.0, "north": 1440.0}`，导致 `artifact_correct` 失败。
2. **小表读写场景无脑强绑 `execute`，与沙箱审批白名单冲突**：
   - `df-clarify-05` 仅处理 2 行 CSV 与 1 行 JSON，`read_file` + `write_file` 即可完成；但题库强行设置了 `tool_constraints: {"required": ["execute"]}`。而沙箱审批仅放行白名单路径写入，Agent 第 1 轮调用 `execute` 找文件被拒绝后改用 `read_file` + `write_file` 完成任务，反而被 `missing=['execute']` 判负。
3. **题干使用相对时间词，随真实系统日期推移产生额外歧义**：
   - `df-clarify-01` 原题干使用“上个月”，进入 `2026-12-05` 后与仅含 `2026-08`/`2026-09` 的 `sales_q3.csv` 产生时间锚点冲突。
4. **`eval_copilot` 既有规范与写库校验尚未覆盖上述防坑点**：
   - 当前 [metrics-and-anti-pitfalls.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md) 与 [validate_case_draft](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) 尚未对“JSON Schema 显式告知”“`execute` 仅用于必须跑命令场景”“禁止相对时间词”做规范约束与写库前校验。

---

## 2. 技术方案

### 2.1 补齐 `eval_copilot` 出题防坑 Skill 规范

更新 [metrics-and-anti-pitfalls.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md)（并按需对齐 [code-and-tool-scenarios.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/code-and-tool-scenarios.md)），新增 4 条硬规范：

1. **防 Schema 盲猜**：凡 `expectations.artifacts` 使用 `json_equals`、`json_subset` 或 `csv_rows` 时，必须在 `turns`、`simulation.goal` 或 `hidden_facts` 中显式给出字段名与层级结构示例；当预期值为 JSON 浮点数时，避免在题干写“保留两位小数”（JSON number 不区分 `720.0` 与 `720.00`，易诱导模型额外包装字符串展示字段）。
2. **防滥用 `execute`**：`tool_constraints.required` 中的 `execute` 仅用于必须执行代码、脚本或测试命令（如 `pytest`）的场景；小规模 CSV/JSON 读取与四则汇总题禁止强制要求 `execute`。
3. **防相对时间漂移**：禁止在 `turns` 或 `simulation.goal` 中使用“昨天 / 上个月 / 本周 / 今年”等依赖评测运行当天系统日期的相对时间词（除非题干附带固定基准日期），一律改用绝对时间或无时间锚点问法。
4. **明确 `clarification_requested` 边界**：仅在明确考察结构化澄清（且目标 Graph 具备 `clarification` 能力）时勾选 `clarification_requested`，并在 `rubric` 中写明需通过 `request_information` 追问。

### 2.2 在 `validate_case_draft` 增加写库前静态校验

在 [schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) 的 `validate_case_draft` 中增加轻量静态检查（不阻塞合法用例，仅精准拦截或告警高危出题错误）：

- **Schema 显式性校验**：当 `expectations.artifacts` 存在 `json_equals` / `json_subset`（预期为 `dict` 且含顶层 key）时，检查题干（`turns`、`simulation.goal`、`simulation.hidden_facts`）是否至少提及预期顶层 key 或明确 JSON 结构说明；缺失时给出明确校验错误或强提醒，要求出题专家补全格式说明后再落库。
- **相对时间词告警**：检测 `turns` 与 `simulation.goal` 是否包含“上个月 / 上周 / 昨天 / 今天 / 本周 / 本月”等相对时间词（且未提供基准日期），在校验结果 `warnings` 中提示替换为绝对时间或无时间锚点表述。

---

## 3. 规划任务清单

### Task 18.1：纠偏 `df-clarify-05` 题干与约束并发布题库 `v4`

解决 `df-clarify-05` 因缺失 JSON 结构说明及强绑 `execute` 导致的误杀问题。

**状态：** 已完成（done：2026-12-05 已修改本地数据集、`eval-runner` `31 passed`、同步 `sshmy1` 并发布线上 `v4`）。
**完成标准：**
- [02_dearflow_clarification_multiturn.json](../../../apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json) 中 `df-clarify-05` 的 `simulation.goal` 明确给出 `{"east": 720.0, "north": 1440.0}` 格式示例，并移除 `tool_constraints`；
- `eval-runner` 单测通过，且线上 `DearFlow_模糊澄清与多轮博弈` 已冻结发布 `v4`。

**涉及位置：**
- `apps/eval-runner/datasets/dearflow_real/02_dearflow_clarification_multiturn.json`

- [x] 补全 `df-clarify-05` JSON 格式示例并移除多余 `execute` 约束。
- [x] 运行 `pytest -q tests/test_eval_runner.py`（`31 passed`）并同步 `sshmy1` 发布 `v4`（`c8436b2e-6156-4730-ac95-4e8aab08931b`）。

**开发与验证进度：** 已完成并上线 `v4`，待用户重跑 `v4` 验证 `df-clarify-05` 结果。
**下一步：** 已收口。

---

### Task 18.2：更新 `eval_copilot` Skill 防坑规范

把防 Schema 盲猜、防滥用 `execute`、防相对时间漂移及 `clarification_requested` 边界固化到出题专家 Skill 中。

**状态：** 已完成（done：本地 Skill 文档已更新，待随批次部署 `sshmy1`）。
**完成标准：**
- [metrics-and-anti-pitfalls.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md) 与 [code-and-tool-scenarios.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/code-and-tool-scenarios.md) 补充完整上述 4 条规范；
- 规范表述清晰、无与现有 Skill 冲突的条款。

**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/skills/code-and-tool-scenarios.md`

- [x] 更新两份 Skill 文档补齐 4 条防坑规范。

**开发与验证进度：** 已在 `metrics-and-anti-pitfalls.md` 与 `code-and-tool-scenarios.md` 补齐 JSON/CSV 显式结构要求、`execute` 仅用于跑命令场景、禁止相对时间词及 `clarification_requested` 边界说明。
**下一步：** 待随 `runtime-service` 同步部署 `sshmy1`。

---

### Task 18.3：在 `validate_case_draft` 补齐写库前静态校验并新增单测

让出题专家写库前由代码自动拦截/提示“缺 JSON 结构说明”和“相对时间词”，不完全依赖模型自觉。

**状态：** 已完成（done：本地实现与 `test_eval_experts.py` `10 passed` 通过；待随批次部署 `sshmy1`）。
**完成标准：**
- [schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) 的 `validate_case_draft` 实现 JSON 期望结构显式性检查与相对时间词告警；
- `apps/runtime-service/tests/services/test_eval_experts.py` 新增正反例单测并全部通过。

**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py`
- `apps/runtime-service/tests/services/test_eval_experts.py`

- [x] 在 `validate_case_draft` 中实现 JSON 顶层 key 显式性检查与相对时间词检测。
- [x] 在 `test_eval_experts.py` 补充对应单测并运行 `pytest` 验证通过。

**开发与验证进度：** 已在 `schemas.py` 实现 `_RELATIVE_DATE_RE` / `_ANCHOR_DATE_RE` 与 `json_equals`/`json_subset` 顶层字段显式性告警，并在 `test_eval_experts.py` 新增 `test_copilot_validate_case_draft_schema_and_relative_date_warnings`；执行 `apps/runtime-service/.venv/bin/pytest -q tests/services/test_eval_experts.py` 全套 `10 passed`。
**下一步：** 待获准同步至 `sshmy1` 并执行出题实机复验。

---

## 4. 验证计划（阶段验证与整体验收边界）

1. **阶段验证（Phase）**：
   - `runtime-service`：`pytest apps/runtime-service/tests/services/test_eval_experts.py -q` 验证 `eval_copilot` Skill 读取与 `validate_case_draft` 新增正反例校验全部通过。
2. **整体验收（Final）**：
   - 在 `sshmy1` 使用 `DearFlow_模糊澄清与多轮博弈` `v4` 重跑打擂验证 `df-clarify-05`；
   - 在获准部署 `runtime-service` 后，通过出题专家实际生成一题带 `json_subset` 产物的用例，验证写库前校验可拦截漏写 Schema 说明或相对时间词的草稿。
