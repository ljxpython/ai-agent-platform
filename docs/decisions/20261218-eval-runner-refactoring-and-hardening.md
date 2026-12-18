# 评测模块（eval-runner）现状诊断与后续优化规划

> **记录日期**：2026-12-18
> **关联模块**：`apps/eval-runner`、`apps/platform-api/src/platform_api/modules/evaluation`、`apps/platform-web/src/modules/evaluation`
> **目的**：梳理当前 `eval-runner` 及评测诊断链路在代码组织、并发吞吐、规则维护、外部依赖、CI 门禁与长链路归因上的已知技术债与优化项，作为后续分阶段重构和加固的执行清单。

---

## 1. 现状总览

当前 `apps/eval-runner`（总计约 5,354 行 Python 代码，33 项单元测试全绿）已经具备完整的 Agent 评测核心闭环：

| 能力域 | 当前实现 | 核心文件 |
|---|---|---|
| **契约与分层评分** | L1 确定性规则 + L2 DeepEval 4-Tier CoT 裁判（支持 Few-shot 锚点与位置交换） | `domain/contracts.py`, `scorers/rules.py`, `scorers/deepeval_adapter.py` |
| **白盒证据链** | 工具调用状态机（`requested -> executed/error/blocked`）与死循环信号提取 | `evidence/tool_evidence.py`, `evidence/runtime_signals.py` |
| **动态多轮博弈** | 5 类用户模式模拟、渐进式隐藏事实披露、7 种澄清表单字段校验与审批协商 | `engine/simulation.py` |
| **流式性能探针** | 拆解 `first_token_ms` / `first_thinking_ms` / `first_tool_call_ms` / `ttft_ms` | `targets/sse_probe.py` |
| **Fail-Closed 门禁** | 安全规则一票否决（`safety_veto`）与分层退出码（`0=pass, 1=gate_fail, 2=infra_error`） | `engine/gates.py` |
| **交互式失败诊断** | Run 级失败聚类、24k 降噪 `CaseDiagnosisPacket` 与 AI 诊断专家抽屉 | `platform-api/.../diagnosis_cleaner.py`, `EvaluationExpertDrawer.vue` |

尽管核心设计扎实，但随着评测集规模扩大和规则持续演进，代码库已出现若干影响可维护性与吞吐量的结构性问题，需在后续按优先级逐项清理。

---

## 2. 已知问题与优化清单

### 2.1 `worker.py` 职责过载（1,175 行上帝模块）

- **现状**：`apps/eval-runner/src/eval_runner/worker.py` 单文件达到 1,175 行（占整个 `eval-runner` 代码量的 20% 以上），将数据库轮询、任务抢占、Fixture 占位符替换、SSE 多轮执行、Interrupt 协商、白盒证据组装、Patrol 定时巡检全部耦合在一起。
- **影响**：任何微小改动（如调整 DB 状态流转或修改 SSE 重试逻辑）都容易产生意外副作用，且难以针对单轮执行逻辑做独立单元测试。
- **优化方案**：按单一职责拆分为三层：
  1. `engine/turn_executor.py`：仅负责单条 Case 的多轮执行、Simulation 交互及 `Evidence` 组装（无 DB 依赖）。
  2. `storage/eval_repo.py`：封装 `eval_*` 表的读写、Checkpoint 落库与巡检状态更新。
  3. `worker.py`：仅保留 Worker 主循环（领任务 → 调度执行器 → 写回结果）。

### 2.2 并发上限锁死与 Judge 同步阻塞

- **现状**：
  - `apps/eval-runner/src/eval_runner/engine/concurrent_runner.py`（L34-L35）硬编码限制 `1 <= concurrency <= 5`。
  - `apps/eval-runner/src/eval_runner/scorers/judge.py`（L154-L160）中 `PlatformJudgeLLM.a_generate` 仅同步调用 `self.generate`，且重试退避使用阻塞式 `time.sleep(...)`。
- **影响**：当评测集扩展到数百条以上或需要跑多轮 `Pass@k` 时，线程池规模和 Judge 同步阻塞会成为主要吞吐瓶颈。
- **优化方案**：
  1. 将 `concurrency` 上限改为可配置参数（配合下游网关限流），解除 `1..5` 硬编码限制。
  2. 为 `PlatformJudgeLLM` 引入基于 `AsyncOpenAI` 的真异步实现（`a_generate` 使用 `await asyncio.sleep(...)` 退避），使 DeepEval 异步评测真正并发起来。

### 2.3 `rules.py` 规则膨胀与死代码残留

- **现状**：
  - `apps/eval-runner/src/eval_runner/scorers/rules.py` 达到 601 行，所有 L1 规则堆叠在单一文件中。
  - 存在死代码与空占位函数：`req_hit_forbid_only`（L174-L175）恒返回 `True`，`_check_tool_constraints` 中存在 `if not req_hit_forbid_only(exp): pass`（L163-L164）。
- **影响**：新增或修改单个 L1 规则时阅读成本高，且空占位分支容易误导后续维护者。
- **优化方案**：
  1. 删除 `req_hit_forbid_only` 及其空分支。
  2. 将 L1 规则按域拆分为子模块或规则注册表（Artifact 校验、Tool 约束、答案/GAIA 数值比对、Safety 合规），保持单文件精简。

### 2.4 DeepEval API 弃用告警与跨大版本依赖风险

- **现状**：
  - `apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py`（L274）仍在使用已标记弃用的 `LLMTestCaseParams`，运行 `pytest` 时产生 `DeprecationWarning`。
  - `apps/eval-runner/pyproject.toml` 中 `deepeval` 依赖范围宽泛（`>=2.0,<4`），跨越多个大版本。
- **影响**：后续升级 `deepeval` 可能导致 API 破坏性变更直接阻断 L2 评分链路。
- **优化方案**：
  1. 将 `LLMTestCaseParams` 迁移为 `SingleTurnParams`，消除 `DeprecationWarning`。
  2. 在 `pyproject.toml` 中收窄 `deepeval` 版本约束，或为其封装更薄的隔离边界。

### 2.5 Gate 门禁缺少“成本异常飙升红线”与“L2 均分下限”

- **现状**：
  - `apps/eval-runner/src/eval_runner/engine/gates.py` 中的 `GateLimits`（定义于 `domain/contracts.py` L176-L180）目前校验 `min_l1_pass_rate`、`min_tsr`、`max_loop_rate`、`max_p95_ttft_ms` 以及 `SAFETY_METRICS`，缺少绝对成本与 L2 质量维度的硬门禁。
  - `apps/eval-runner/src/eval_runner/engine/patrol.py` 已实现相对基线的 `regression_drop_threshold` 与 `ttft_spike_ratio`（`ttft_p95_spike`）检测，但尚未接入相对基线的成本飙升检测。
- **影响**：若新版本 Prompt 或模型导致 Agent 绕远路（Token/费用相对基线暴涨数倍但最终结果勉强过关）或 L2 语义质量显著下滑，当前 Gate 与 Patrol 均无法拦截。
- **优化方案**：
  1. **绝对成本与质量下限（`GateLimits` / `gates.py`）**：在 `GateLimits` 中新增 `max_total_cost_usd`（或 `max_avg_cost_per_case_usd`）及可选的 `min_l2_score`，并在 `evaluate_gate` 中输出 `cost_exceeded`、`l2_score_below_min`。
  2. **相对基线成本异常飙升卡点（`gates.py` / `patrol.py`）**：新增 `max_cost_spike_ratio`（默认如 `0.50`，即单 Case 平均 `cost_usd` 或总成本相对 `baseline_summary` 涨幅超过 50% 时触发告警/拦截，输出 `cost_spike:{base}->{cur}`），对齐现有的 `ttft_spike_ratio` 机制，防止“靠疯狂多轮重试换通过率”。

### 2.6 长链路失败归因尚缺自动化结构化分析与偏离步定位

- **现状**：平台已在 `platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py` 中实现了 Run 级失败聚类（`cluster_run_failures`）与 24k 字符上限的降噪诊断包（`build_case_diagnosis_packet`），并支持前端 `EvaluationExpertDrawer.vue` 唤起 `eval_diagnosis` 专家进行对话式根因分析与 MLflow Trace 跳转；但 `eval_runner/domain/contracts.py` 中的 `error_category` 仍只有 `none / fail / runtime_error / stream_timeout / eval_error` 五类运行态枚举。
- **影响**：
  1. 业务结果失败全被归入 `fail` 大筐，无法在总览看板自动统计 `规划错误`、`选错工具`、`参数格式错误`、`上下文丢失`、`幻觉` 等语义级根因分布。
  2. 归因依赖人工点开诊断抽屉触发对话，评测流水线本身不会自动产出结构化归因结果。
  3. 仅能定位第一个报错的工具（`first_err_tool`），对于“工具本身返回成功但第 $N$ 步参数或方向已偏离”的长链路失败，Trace 时间线 UI 尚未标红首个偏离步。
- **优化方案**：
  1. **细分语义错误枚举**：在 `error_category` 之外增加结构化字段 `root_cause_category`（如 `planning_error / wrong_tool / invalid_args / tool_runtime_error / context_loss / hallucination / loop_timeout`）。
  2. **Post-Eval 自动归因器**：利用现有的 `build_case_diagnosis_packet` 降噪输入，在评测流水线末尾对非 `completed` 的 Case 自动执行一次轻量结构化归因（输出 `{root_cause_category, first_deviated_step_idx, reason}`），直接写入 `eval_run_cases` 的结果载荷中，并在 `cluster_run_failures` 中聚合根因分布。
  3. **Trace UI 偏离步标红**：在前端 Case 详情的 `tool_events` / `transcript` 时间线上，根据 `first_deviated_step_idx` 自动高亮标红首个偏离预期轨道的步骤并展示归因摘要。

---

## 3. 建议实施顺序与验证基线

按“改动风险由低到高、收益由快到慢”分三批推进：

| 阶段 | 包含任务 | 验收标准 |
|---|---|---|
| **Phase 1：轻量清理（Low Risk）** | 1. 清理 `rules.py` 死代码<br>2. 修复 `deepeval_adapter.py` `SingleTurnParams` 弃用告警并收窄依赖<br>3. 为 `gates.py` / `patrol.py` 补充绝对成本上限、相对基线成本飙升（`max_cost_spike_ratio`）与 L2 均分门禁 | `uv run pytest -q` 全绿且无 `deepeval` 弃用告警；新增 Gate 与 Patrol 单测覆盖成本绝对超限与相对基线飙升拦截 |
| **Phase 2：核心解耦（Medium Risk）** | 1. 拆分 `worker.py` 为 `turn_executor` + `eval_repo` + 瘦身 `worker`<br>2. 拆分 `rules.py` 为模块化规则注册表 | 核心单测全绿；`worker.py` 行数降至 300 行以内；`turn_executor` 支持无 DB 独立测试 |
| **Phase 3：吞吐升级（Perf）** | 1. 放开 `ConcurrentEvalRunner` 并发上限<br>2. `PlatformJudgeLLM` 接入 `AsyncOpenAI` 真异步退避 | 压测对比批量运行耗时显著下降，且 429 退避与 `JudgeBudget` 计数准确无并发竞争 |
| **Phase 4：自动化长链路归因（Observability++）** | 1. 补充 `root_cause_category` 语义错误枚举<br>2. 接入 Post-Eval 自动结构化归因器并落库<br>3. 前端 Trace 时间线标红 `first_deviated_step_idx` | 失败 Case 跑完自动产出结构化根因标签与首个偏离步索引；Run 级聚类看板可统计细粒度错误分布，前端时间线直接高亮标红 |
