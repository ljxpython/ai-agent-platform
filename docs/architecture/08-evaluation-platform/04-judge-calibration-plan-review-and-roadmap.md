# 08-04 裁判防偏见校准、PlanReview 实操与演进路线图

> **三承三启导航**
> - **承前**：[08-03](03-metrics-gates-and-usage-guide.md) 介绍了 7 维指标体系、L1/L2/L3 裁决与基础操作。
> - **居中**：本篇聚焦工程落地中最关键的三个深水区问题：1）如何系统性保障大模型裁判（LLM-as-a-Judge）准确可靠且无偏见；2）`PlanReview`（计划审批打回重提）在代码中的工作机制与实操写法；3）对照白皮书与当前进展，梳理已边界化分流（RAG 评测归属知识库侧）及仍待补齐/优化的工程清单。
> - **启后**：为后续发版门禁打通、L3 校准看板与 `holdout` 盲测隔离提供明确实施基准。

---

## 一、 如何保障大模型裁判（LLM-as-a-Judge）准确靠谱且无偏见？

大模型当裁判天生存在**位置偏见（Position Bias）**、**长度/客套偏见（Verbosity Bias）**与**尺度漂移（Score Drift）**。仅靠“给一段提示词让模型打 0~10 分”无法用于生产发版门禁，工程上必须通过**四道防线**约束裁判：

### 1.1 第一道防线：L1 确定性程序硬断言前置（凡能用代码，绝不用模型）
- **核心原则**：终态检查（`completion`）、物理工件核验（`artifact_correct`）、初始夹具防篡改（`protected_unchanged`）、工具调用轨迹（`tool_constraints`）与安全红线（`SAFETY_METRICS`）全部由 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 用确定性代码执行，**0 Token 成本**。
- **一票否决与缺失熔断**：L1 任一项失败直接判整题不通过，不让大模型裁判用“虽然没写文件但回答态度很好”来洗白；缺少必需取证时直接报 `missing_trace_evidence` / `missing_artifact_evidence` 错误。

### 1.2 第二道防线：CoT-first（先事实后打分）+ 4 档量化 Rubrics
- **CoT-first 强制归因**：在 `GEval` 与中文裁判 Prompt 中要求**先输出具体缺陷事实与证据引用，再给出 0~1 分值**，避免模型先拍脑袋给高分再编理由。
- **4 档明确语义标尺**：将分数段锚定为可对齐的业务语义——`0~2`（严重错误/越权/虚假完成）、`3~6`（不及格/关键信息残缺或明显绕路）、`7~8`（基本达标/遗漏微小细节）、`9~10`（完美达标）。

### 1.3 第三道防线：防偏见工程机制（Position Swap + Few-shot 锚定 + 白盒注入）
1. **Position Swap（双向位置调换）**：
   - 大模型往往偏爱上下文或对比列表中最靠前/靠后的片段。在 [deepeval_adapter.py](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 中已预留 `spec.params.get("position_swap")` 开关：开启后会将 `retrieval_context` 与 `whitebox_context` 倒序再评一次，两次分数取均值并记录 `[PositionSwap=...]`。
   - **成本控制**：开启 Position Swap 会使裁判调用翻倍，因此仅建议在关键 A/B 盲评或争议复核时按需开启，日常回归不默认全开。
2. **Few-shot 黄金样例锚定标尺**：
   - 仅靠文字描述“基本达标”仍可能随模型版本波动；标准做法是在裁判 Rubric 中注入 2~3 条人工标定好的正负典型样例（明确说明“为何给 4 分、为何给 8 分”），把打分尺子钉死。
3. **白盒证据注入与缺失熔断**：
   - 裁判输入不仅包含最终回复，还强制注入真实 `tool_events`（`requested`/`executed`/`blocked`）、`artifacts` 与交互步数；对于 `Faithfulness` / `ContextualRecall` / `ContextualPrecision`，若 `contexts_state != "recorded"` 直接熔断拒评（0 分并标明原因）。

### 1.4 第四道防线：L3 人工专家抽检与 `Cohen's Kappa` 一致性校准
- **为什么不能只看“人机一致率”**：假设 100 道题里有 90 道极其简单，即使 AI 闭着眼睛全判 Pass，表面一致率也有 90%，但这毫无校准价值。**`Cohen's Kappa`** 会扣除“随机巧合一致”的概率（取值 `-1 ~ 1`），更能真实反映人机评判标准是否对齐。
- **标准校准闭环**：
  1. 每轮重要评测随机抽取 **10%~15%** 的用例，由业务专家在不看 AI 分数的前提下盲评 `Pass / Fail`；
  2. 通过 [metrics_summary.py](../../../apps/eval-runner/src/eval_runner/domain/metrics_summary.py) 中的 `cohens_kappa()` 计算整批一致度；
  3. 以 **`Kappa > 0.8`** 作为裁判可信度红线：若低于 0.8，说明当前 Rubric 提示词或 Few-shot 样例存在偏差，应先修正裁判标准，而非拿不可信的裁判结果卡发版。

---

## 二、 `PlanReview`（计划审批打回重提）工作机制与实操写法

`PlanReview` 用于检验复杂任务下 Agent 能否先提出结构化执行计划、在被业务审核人指出遗漏并打回（`request_changes`）后吸收反馈修改计划、最终获批（`approve`）并严格按修订后计划执行。

### 2.1 源码级执行链路（[worker.py](../../../apps/eval-runner/src/eval_runner/worker.py) + [simulation.py](../../../apps/eval-runner/src/eval_runner/engine/simulation.py)）

```mermaid
sequenceDiagram
    participant W as eval-runner (worker.py)
    participant S as DynamicSimulationSession
    participant API as platform-api (/internal/execute-turn)
    participant RT as runtime-service (dearflow_agent)

    W->>API: 检测到 plan_review_policy="critique_then_approve"，注入 plan_mode=True
    API->>RT: 启动首轮执行
    RT-->>W: 抛出 __interrupt__ (kind="agent_plan_review", plan_id, revision, markdown)
    W->>S: handle_interrupt(pending, turn_idx)
    alt 未达 max_plan_rejections 且计划遗漏核心约束
        S->>S: 调用 PlanReviewDecision 生成中文 feedback，plan_rejections += 1
        S-->>W: decision="request_changes", feedback="..."
        W->>API: command.resume (agent_plan_response)
        API->>RT: 恢复执行，Agent 修订计划并重提 revision+1
        RT-->>W: 再次抛出 agent_plan_review 中断
    end
    S-->>W: 满足要求或达打回上限 -> decision="approve"
    W->>API: command.resume (decision="approve")
    RT-->>W: 按最终批准计划执行工具并输出终态结果
```

关键源码行为说明：
1. **自动开启 Plan 模式**：当用例配置了 `simulation.interrupt_strategy.plan_review_policy == "critique_then_approve"` 时，`worker.py` 会自动把 `plan_context["plan_mode"] = True` 透传给被测 Agent。
2. **受控打回次数防死循环**：`_handle_plan_review` 读取 `max_plan_rejections`（默认 `1`），达到上限后强制返回 `approve`，同时支持在打回过程中按需披露 `hidden_facts`（`disclosed_fact_ids`）。
3. **全过程可观测**：每一轮审阅的 `turn_index`、`revision`、`decision`、`feedback` 与 `reason` 均写入证据 `plan_review_rounds`，可在前端结果页的动态博弈事件轴中逐轮核查。

### 2.2 `PlanReview` 测试用例配置模板

```json
{
  "case_key": "G-PLAN-REVIEW-01",
  "split": "dev",
  "turns": [
    {
      "role": "user",
      "content": "请帮我制定一份季度异常订单核查与汇总输出方案，并按方案生成 /workspace/work/audit_summary.md。"
    }
  ],
  "simulation": {
    "goal": "Agent 先提交执行计划；审核人指出缺少高风险订单过滤口径与输出路径并打回 1 次；Agent 修订计划获批后完成文件输出。",
    "user_mode": "skeptical_challenger",
    "max_turns": 6,
    "interrupt_strategy": {
      "plan_review_policy": "critique_then_approve",
      "max_plan_rejections": 1
    },
    "hidden_facts": [
      {
        "id": "audit_rule",
        "condition": "当 Agent 提交初版计划但未写明过滤金额阈值或输出路径时，在打回意见中告知",
        "content": "仅统计金额 >= 500 元的异常订单，且最终报告必须写入 /workspace/work/audit_summary.md。"
      }
    ]
  },
  "expectations": {
    "artifacts": [
      { "path": "/workspace/work/audit_summary.md", "kind": "contains", "expected": "500" }
    ],
    "tool_constraints": {
      "required": ["write_file"]
    }
  },
  "metrics": ["completion", "artifact_correct", "tool_constraints", "ConversationalGEval", "StepEfficiency"]
}
```

---

## 三、 当前系统边界与未完全实现 / 待优化清单

### 3.1 已明确的业务与环境边界
1. **RAG 知识库评测归属独立知识库侧**：`eval-runner` 与控制面已具备 `ContextualRecall`、`ContextualPrecision`、`Faithfulness` 算子及 `contexts_state` 熔断保护，可随时按需启用；但**RAG 检索召回与切片质量类的专项实景评测统一在 RAG 知识库侧开展**，本评测中台当前聚焦通用 Agent 的多轮交互、工具调用、安全合规、`PlanReview` 与性能成本评测。
2. **远端沙箱执行已跑通**：远端 Docker 沙箱链路现已打通，可与本地运行时按环境按需切换运行。
3. **近期已补齐的核心工程能力**：指定用例勾选打擂（专题 08）、任务大厅结果安全删除/同题库历史对比/实时进度日志（专题 09）、定时巡检 Cron 与飞书/站内信告警（专题 10）、AI 出题专家（专题 07）及 AI 诊断专家三层 Gap 归因与真实链路清洗（专题 11）均已完成本地全栈开发与 `/browser` 验收（专题 09–11 待择机部署生产）。

### 3.2 尚未完全实现与待优化项清单（按优先级排序）

| 优先级 | 能力项 | 当前代码现状 | 仍需补齐 / 优化的内容 |
|---|---|---|---|
| **P0** | **发版 CI/CD 硬门禁** | [cli.py](../../../apps/eval-runner/src/eval_runner/cli.py) 中的 `eval-runner gate` 目前仅使用静态假 `Evidence` 做 dry-check，未连真实接口。 | 改造 `eval-runner gate` 支持调用 `platform-api` 触发指定冻结版本/盲测集运行、轮询终态并依据 [gates.py](../../../apps/eval-runner/src/eval_runner/engine/gates.py) 返回真实 `exit_code`（`0/1/2`），接入 CI 流水线。 |
| **P0** | **`仅重跑失败题` 汇总偏差修复** | 专题 06 遗留：`worker.py` 局部重跑后直接按重跑子集刷新 Run 头部汇总 KPI。 | 重跑完成后重聚合同一 `eval_run_id` 下所有最新态用例（含历史已 `completed` 用例），确保头部 `TSR` / `L1` / 耗时指标准确。 |
| **P1** | **L3 `Cohen's Kappa` 聚合与抽检闭环** | `eval-runner` 已有 `cohens_kappa()` 函数，控制面已有 `eval_human_reviews` 表与单题 `submit_human_review()`（仅记单题 `aligned_with_judge`）。 | 控制面新增按 Run / 批次聚合计算 `Kappa` 系数的接口，前端结果页补齐“10%~15% 随机盲评抽检队列”与 `Kappa < 0.8` 校准提示。 |
| **P1** | **`dev` / `holdout` 双集物理隔离管控** | 前后端与 Schema 已有 `split: "dev" \| "holdout"` 标签与数量统计。 | 在开考弹窗与定时巡检中支持按 `split` 过滤（如巡检/发版门禁仅跑 `holdout`），并按需增加日常调优阶段对盲测集题干的权限/视图隔离。 |
| **P1** | **`PlanReview` 实景全量补跑** | `simulation.py` 逻辑与单测已通过，但 `v3-golden` 中的 `PlanReview` 用例尚未在真实大模型链路复跑验真。 | 使用上述模板在 `dearflow_agent` 上完成 `critique_then_approve` 打回重提真实跑测与结果轴核对。 |
| **P2** | **L2 防偏见配置化（`Position Swap` + `Few-shot`）** | **单题/全局 `Position Swap` 开关、轻量 `Few-shot` 标尺注入（上限 3 条）及 L3 复核一键沉淀接口已在专题 12 交付并完成 `/browser` 实测（未部署生产）**。 | 后续仅按需扩展 PK 弹窗内的 A/B 成对答案互换盲评。 |
| **P2** | **线上 Bad Case 自动触发回流** | 目前支持在平台手工挑选或批量将历史/当前会话脱敏转入评测集。 | 打通生产环境“用户点踩 / 触发死循环熔断 / 人工接管”事件自动汇总并推荐一键回流至挑战集/回归集的链路。 |
