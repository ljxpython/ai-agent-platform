# 专题 19：评测驱动 Agent 优化实战复盘（以 `DearFlow_模糊澄清与多轮博弈` 为例）

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜类型：**实战复盘与方法论沉淀（done：2026-12-05 基于 `sshmy1` 连续 6 场真实打擂数据完整记录，最终收口 5/5 100% TSR、99.1% 综合分）**

---

## 1. 复盘结论：评测如何一层层“逼出”真问题并驱动优化

通过 `sshmy1` 线上评测集 `DearFlow_模糊澄清与多轮博弈`（`dearflow_agent` + `deepseek-v4.1-flash`）的连续 6 场打擂迭代，我们完整验证了**“发现异常 → 区分裁判误差与 Agent 缺陷 → 修复打分与题库 → 定位 Agent 真实短板 → 修改 Agent 提示词 → 回归验证量化收益”**的评测驱动研发闭环：

| 场次（Run ID） | 题库版本 | 综合分 | TSR | L1 通过率 | 关键发现与推动的动作 |
|---|---|---|---|---|---|
| **1. `#4cee67ac`**（基线） | `v2`（4 题） | 91.0% | 75%（3/4） | 75% | 发现 **L2 裁判盲区**（看不到 `clarification_rounds` 导致 `df-clarify-04` 仅 0.7）+ `df-clarify-01` 未调 `request_information` 且误调 `execute` 耗时 133.1s。 |
| **2. `#03c10f5d`**（修裁判后） | `v3`（5 题） | 85.2% | 60%（3/5） | 60% | **验证专题 17 修复**：`df-clarify-04` L2 从 0.7 升至 **0.9**（总分 0.98）；同时暴露 `df-clarify-05` 缺 JSON 格式说明与强绑 `execute` 冲突。 |
| **3. `#64ddf7e3`**（补格式后） | `v4`（5 题） | 90.2% | 60%（3/5） | 80% | `df-clarify-05` L1 升至 **1.0**，但因示例用了真实数字 `720.0/1440.0` 被 Agent 反推出汇率 `7.2` 泄题，推动 `eval_copilot` 补齐防泄题规范。 |
| **4. `#0aab865d`**（防泄题后） | `v5`（5 题） | 93.1% | **80%（4/5）** | 80% | `df-clarify-05` 彻底通过（**0.975**），**评测与题库侧误杀清零**，将问题彻底收敛为 `df-clarify-01` 的 Agent 自身短板。 |
| **5. `#c019ae30`**（改 Agent v1） | `v5`（5 题） | **93.4%** | 60%（3/5，**较上轮回落**） | **100%（5/5）** | `df-clarify-01` 成功调用 `request_information`（L1 首次 **100%**），去掉无用 `execute` 后耗时从 **133.1s 降至 73.5s（-44.8%）**，但因漏问时间范围导致 L2 仅 `0.3`；同时 `df-clarify-05` 出现回归（第 1 轮擅自 `search_web` 查汇率），故整场 TSR 从 80% 降至 60%，**本轮尚待继续收敛**。 |
| **6. `#954f9ffa`**（改 Agent v2） | `v5`（5 题） | **99.1%** | **100%（5/5）** | **100%（5/5）** | **最终闭环通关（`gate=0`）**：补充通用澄清原则（一次性澄清所有未定维度、不用外搜替代内部口径）后，`df-clarify-01`（**0.98**）与 `df-clarify-05`（**0.975**）全部稳定通过，`df-clarify-02/03/04` 均 **1.00**，平均耗时降至 **149.9s**、费用降至 **\$0.2569**。 |

---

## 2. 闭环中各环节的真实证据与收益

### 2.1 先清洗“裁判与题库噪声”，才能看清 Agent 真实能力

在 `#4cee67ac` 阶段，表面上看是 3/4 通过，但如果没有白盒取证与 L1/L2 拆解，很容易得出错误结论：
- **裁判噪声（专题 17 修复）**：[deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 原先未将 `clarification_rounds` 传入 L2 裁判，导致已澄清 2 次的 `df-clarify-04` 被误判“未主动澄清”；修复后，该题 L2 从 `0.7` 稳定提升至 `0.8~0.9`（总分 `0.96~0.98`）。
- **题库噪声（专题 18 治理）**：`df-clarify-05` 先后暴露“JSON 结构未说明”、“小表强绑 `execute` 与沙箱审批冲突”、“示例数值反推泄题”三类出题缺陷。通过修正题库并沉淀进 `eval_copilot` 的 [metrics-and-anti-pitfalls.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md) 与 [validate_case_draft](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py)，后续 AI 出题从源头规避同类误杀。

### 2.2 评测精准定位并量化验证了 `dearflow_agent` 的改进

在排除评测系统噪声后，`#0aab865d` 清晰指出 `dearflow_agent` 在 `df-clarify-01` 上的两个具体问题：
1. **未按规范发起结构化澄清**：读取 `sales_q3.csv` 后直接把收入与利润两种口径同时算出来剧透，未调用 `request_information`；
2. **工具选择冗余导致高延迟**：面对仅 4 行的 CSV 仍尝试调用 `execute` 运行 `data-analysis` 脚本，在审批拦截模式被拒后才回退 `read_file`。

针对上述证据修改 [prompts.py](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py)（明确存在时间/指标等关键歧义时必须单独调用 `request_information`、禁止先猜多口径答案剧透；轻量 CSV 优先 `read_file`）并部署 `sshmy1` 后，在 `#c019ae30` 立即观测到可量化收益：
- **`df-clarify-01` 工具轨迹收敛**：由原先“读 Skill → 调 `execute` 被拒 → 多次 `read_file` → 未澄清直接输出”收敛为 **`read_file` → `request_information`** 两步；
- **执行耗时大幅下降**：`df-clarify-01` 总耗时由 `133,082ms`（`#4cee67ac`）降至 **`73,511ms`**（降幅 **44.8%**）；
- **L1 硬门禁全绿，但整场 TSR 出现回归**：批次 `l1_pass_rate` 首次从 `75% / 80%` 提升至 **`100%（5/5）`**，综合分升至 **`93.4%`**；但必须客观指出，因 `df-clarify-05` 出现工具选择波动（擅自联网查汇率），整场 TSR 从上一轮 `80%（4/5）` 降至 **`60%（3/5）`**，本轮调优尚未达到最终交付标准，也反向证明了不能只看 L1 或均分、必须盯紧全量 TSR 与回归监控。

---

## 3. 第二轮精准收敛：补齐通用澄清原则后实现 5/5 满分收口

针对 `#c019ae30` 暴露的两处通用能力短板（不写死题库特化规则、不禁用 `search_web`）：
1. **在 [prompts.py](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py#L3) 补齐通用澄清原则**：要求面对关键歧义时，通过 `request_information` **一次性结构化澄清所有未定关键维度**，且**严禁用外部公开搜索替代用户内部业务口径**。
2. **最终验证（`#954f9ffa`，`gate_exit_code=0`）**：
   - **`df-clarify-01`（0.98，85.1s）**：仅执行 `read_file` → `request_information`，成功澄清口径与缺失数据范围后给出 `2026-09` Cloud 毛利 `420`（L2 `0.9`）；
   - **`df-clarify-02`（1.00）**、**`df-clarify-03`（1.00）**、**`df-clarify-04`（1.00）**：全部满分；
   - **`df-clarify-05`（0.975，110.7s）**：第 1 轮主动通过 `request_information` 索要内部汇率与精度，第 2 轮收到 `fx_rates.json` 后写出正确 JSON，L2 `0.9`；
   - **整场指标**：TSR **`100%（5/5）`**、L1 通过率 **`100%`**、综合分 **`99.1%`**、总费用 **`$0.2569`**。

---

## 4. 经验沉淀：评测驱动 Agent 迭代的标准工作流

1. **先审计评测可信度，再优化 Agent**：遇到打擂失败先核对 L1 规则与 L2 裁判上下文是否完整（避免优化方向被“瞎裁判”或“坏题干”带偏）；
2. **用单题 Trace + 工具轨迹归因，不做盲目调 Prompt**：通过 `tool_events`、`clarification_rounds` 和耗时拆解精确定位多余工具调用与缺失步骤；
3. **每次只改一个变量并同版本对照**：保持题库版本（如 `v5`）冻结不变，仅升级 Agent 后重跑对比 `l1_pass_rate`、`TSR`、`overall_score` 与单题 `duration_ms`，让每一次优化都有可复核的量化证据。
