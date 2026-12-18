# Benchmark 设计体系、三层漏斗降本与区分度验证规划

> **记录日期**：2026-12-18
> **关联模块**：`apps/eval-runner`、`apps/platform-api/src/platform_api/modules/evaluation`
> **目的**：明确 Agent Benchmark 的能力矩阵、难度梯度规范、三层自动化漏斗短路优化，以及多模型梯度验证（信度、区分度、天花板/地板效应检测）的后续改造基线。

---

## 1. 背景

在构建通用模型与 Agent 评测平台时，仅仅跑通“输入问题 → 拿到输出 → 打个总分”的流水线远远不够。在实际工程落地中，团队面临两个核心挑战：

1. **如何避免 Benchmark 沦为“自嗨榜单”**：只拿单个强模型跑出一个分数（例如 85%），无法证明这套题本身是否具有区分度。题太简单会产生“天花板效应”，题有歧义或环境有问题会产生“地板效应”，题目引导或裁判有偏见甚至会出现“弱模型分数高于强模型”的反转，或者同一模型重测多次结果剧烈震荡。
2. **如何把非确定性任务低成本自动化**：人工逐条看结果不仅无法接入 CI/CD，而且主观漂移大；但如果所有开放式任务都无脑上 `LLM-as-a-Judge`，不仅 Token 成本爆炸，还会受长度偏见、模型自偏好和版本漂移影响。因此需要“环境状态硬断言 + 过程轨迹规则断言 + 校准后 LLM-as-a-Judge”的三层漏斗机制。

本文档对照当前项目代码现状，梳理已具备的能力与尚存的缺口，明确后续 Benchmark 设计规范与验证工具的优化方向。

---

## 2. 当前现状

目前 `apps/eval-runner` 与 `apps/platform-api/src/platform_api/modules/evaluation` 已经完成了三层自动化漏斗的主体建设，但在 Benchmark 自身的质量度量上仍处于初级阶段：

### 2.1 我们已经有什么
- **三层漏斗评测链路已跑通**：
  - **第一层（环境状态硬断言）**：`contracts.py` 中的 `ArtifactAssertion`（支持 `equals`、`contains`、`json_equals`、`json_subset`、`csv_rows`、`absent`）与 `rules.py` 中的 `protected_unchanged`，可直接校验工作区文件终态并防止原文件被篡改。
  - **第二层（过程轨迹规则断言）**：`tool_evidence.py` 将工具调用标准化为 `requested -> executed / error / blocked` 状态机，配合 `ToolConstraint`（`required` / `forbidden` / `sequence` / `arg_subsets`）和 `runtime_signals.py` 的死循环信号提取，可精准拦截“蒙对结果但过程违规”的行为。
  - **第三层（人机校准的 LLM-as-a-Judge）**：`deepeval_adapter.py` 内置了 4-Tier CoT Rubrics 与 Few-shot 锚点；`studio_service.py` 已经实现了 `EvalHumanReview` 抽检与 **Cohen's Kappa 一致率计算**（以 `kappa >= 0.8` 为 `healthy` 基线），并支持将人工校准样本追加回 Case 的 Few-shot 锚点。
- **场景化数据集与基础防过拟合**：`datasets/dearflow_real/` 已按实战场景拆分为 7 个 Suite（工具链、模糊澄清、抗干扰自愈、安全护栏、幻觉核查、压力幻觉、长程子代理），且 `Case.split` 区分了 `dev / holdout`，`metrics_summary.py` 支持 `Pass^k` 统计。

### 2.2 我们目前缺什么
- **缺少 L1 失败短路机制**：`concurrent_runner.py` 在 L1 硬规则失败（`rule_passed=False`）后，只要未触发运行异常仍会继续执行 L2 Judge 打分，导致无效的 Judge Token 消耗。
- **缺少显式的能力矩阵与难度梯度字段**：`Case` 契约中没有 `difficulty`（L1/L2/L3）与细粒度 `ability_tags` 字段，仅靠 Suite 名称粗略归类，无法自动生成“能力雷达图”和“难度阶梯通过率”。
- **完全缺少 Benchmark 质量审计工具**：当前 `compare` 仅支持两个 Run 的 A/B Diff，没有任何多模型梯度（弱/中/强模型）对比分析工具，无法自动筛出天花板题、地板题、反转题与高方差废题。

| 领域 | 当前已有实现 | 已知缺口 |
|---|---|---|
| **第一层：环境状态硬断言** | `contracts.py` `ArtifactAssertion`（6 种断言）+ `rules.py` `protected_unchanged` | 已完备 |
| **第二层：过程轨迹规则断言** | `tool_evidence.py` 状态机 + `ToolConstraint` + `runtime_signals.py` 死循环检测 | 已完备 |
| **第三层：校准后 LLM-Judge** | `deepeval_adapter.py` 4-Tier CoT + Few-shot 锚点；`studio_service.py` `EvalHumanReview` + Cohen's Kappa（`>=0.8` healthy） | `concurrent_runner.py` 在 L1 失败后仍会继续调用 L2 Judge，未做短路省费 |
| **能力矩阵与难度梯度** | `datasets/dearflow_real/` 按场景分 7 个 Suite；`Case.split` 区分 `dev/holdout` | `Case` 契约缺少显式 `difficulty`（L1/L2/L3）和细粒度 `ability_tags` 字段，无法出雷达图与梯度报表 |
| **Benchmark 质量验证** | `metrics_summary.py` 支持 `Pass^k`；`studio_service.py` 支持双 Run A/B Diff | **完全缺失**“强/中/弱多模型梯度跑分审计”：无法自动识别天花板题、地板题、反转题与高方差题 |

---

## 3. 需要优化的核心问题

1. **降低三层漏斗运行成本**：让第一层（L1 确定性规则）真正起到“门神”作用，L1 不通过时默认短路跳过 L2 Judge，把算力和预算留给真正需要语义裁判的 Case。
2. **建立可量化的能力矩阵与难度体系**：将隐含在 Suite 名称里的能力考察点显式化、结构化，使评测结果能按 `能力维度 × 难度梯度` 聚合，精准暴露 Agent 短板。
3. **补齐 Benchmark 自身的“质检仪”**：引入弱/中/强多模型梯度跑分审计机制，用统计指标（区分度、单调性、天花板/地板效应、重测方差）淘汰劣质题目、沉淀黄金门禁集。

---

## 4. 优化清单与设计方案

### 4.1 三层漏斗：L1 失败短路 L2 Judge（降本提速）

- **现状**：`apps/eval-runner/src/eval_runner/engine/concurrent_runner.py`（L73-L88）中，即便 `evaluate_l1_rules` 返回 `rule_passed=False`，只要 `evidence.error_category == "none"`，仍会继续执行 `score_l2_fn`。
- **方案**：
  1. 在 `ConcurrentEvalRunner.run_batch`（及 `EvalRun` 配置）增加 `short_circuit_on_l1_fail: bool = True` 开关。
  2. 默认情况下，当 L1 硬规则失败（特别是 `hard_gate=True` 或物理产物/安全约束未通过）时直接跳过 L2 裁判调用，节省 Judge Token 与执行耗时；仅在显式开启全量诊断模式时跑完 L2。

### 4.2 能力矩阵 × 难度梯度显式建模

- **目标矩阵**：

| 能力维度（`ability_tags`） | L1 基础（单步明确） | L2 进阶（多步/含糊/有干扰） | L3 地狱（对抗/长程/强约束） |
|---|---|---|---|
| `intent_clarification` | 需求完整，直接执行 | 缺 1~2 个关键参数，需主动追问 | 口径中途反转（`ambiguous_changer`） |
| `tool_selection` | 唯一明显工具 | 多工具干扰，需选最优工具 | 无合适工具时拒答/降级，禁止瞎编 |
| `arg_construction` | 扁平简单参数 | 嵌套 JSON / 正则 / 复杂过滤条件 | 多工具串联，上步输出转复杂入参 |
| `error_recovery` | 工具一次成功 | 工具报错/空返回后换参重试 | 权限拒绝 / 脏数据陷阱 / 上下文超限自救 |
| `long_horizon_planning` | 1~2 步完成 | 3~6 步依赖 + Plan Review | 10+ 步长程 + 子代理协同 + 状态保持 |

- **方案**：
  1. 在 `apps/eval-runner/src/eval_runner/domain/contracts.py` 的 `Case` 模型中新增可选字段：
     - `difficulty: Literal["L1", "L2", "L3"] | None = None`
     - `ability_tags: list[str] = Field(default_factory=list)`
  2. 在 `metrics_summary.py` 的 `summarize_run_cases` 中补充 `by_difficulty` 与 `by_ability` 分组统计，支撑能力雷达图与梯度通过率看板。

### 4.3 Benchmark 质量审计（`audit-bmk` 多模型梯度验证）

- **核心原则**：不能只用单一模型得分评价 Benchmark 好坏；需用**弱（Weak）/ 中（Medium）/ 强（Strong）**三档梯度模型跑同一 Suite（每题建议 $k \ge 3$ 次），以验证信度与区分度。
- **方案**：在 `metrics_summary.py` 新增审计聚合函数，并在 `cli.py` 暴露 `eval-runner audit-bmk` 命令（后续可接入 `platform-api`），针对每个 Case 自动打上质量诊断标签：
  - `ceiling_dead`（天花板效应）：弱/中/强三档模型均接近满分（如通过率 $\ge 95\%$），无区分度，建议淘汰或升维至 L2/L3。
  - `floor_broken`（地板效应）：强模型通过率也极低（如 $\le 10\%$），需排查 Fixture 损坏、沙箱权限或题目歧义。
  - `inverted`（梯度反转）：弱模型得分显著高于强模型，说明题目引导有误或 Judge Rubric 存在偏见。
  - `high_variance`（重测信度差）：同一模型在相同参数下 $k$ 次运行结果剧烈震荡，说明非确定性过高，不宜进入 CI 门禁集。
  - `healthy_discriminator`（黄金区分题）：满足 $\text{Strong} > \text{Medium} > \text{Weak}$ 且强弱分差显著（如 $\ge 0.2$）、重测方差低，优先纳入回归门禁集。

---

## 5. 建议实施顺序与验收标准

| 阶段 | 包含任务 | 验收标准 |
|---|---|---|
| **Step 1：L1 短路省费** | `ConcurrentEvalRunner` 增加 `short_circuit_on_l1_fail` 开关并补充单测 | L1 失败时跳过 `score_l2_fn`，单测验证 L2 调用次数为 0 且状态仍准确落盘 |
| **Step 2：矩阵标签与聚合** | `Case` 补充 `difficulty` / `ability_tags`；`metrics_summary` 输出 `by_difficulty` / `by_ability`；补齐 `dearflow_real` 标注 | 现有 7 个数据集完成标签标注；Run 摘要自动输出难度梯度与能力维度统计 |
| **Step 3：Benchmark 梯度审计** | 实现 `audit-bmk` 梯度分析逻辑与 CLI 命令 | 输入弱/中/强三组 Run 结果，能准确识别并输出 `ceiling_dead`、`floor_broken`、`inverted`、`high_variance` 与 `healthy_discriminator` 列表 |
