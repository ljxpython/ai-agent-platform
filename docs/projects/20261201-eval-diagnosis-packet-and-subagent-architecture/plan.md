# 架构设计方案：AI 诊断大师精确供数与自适应多智能体演进

> **项目定位**：解决多失败用例（如 5～38 题）场景下“单智能体看全必爆上下文、抽样又漏掉真凶”的矛盾，同时让模型聚焦评测业务核心（考题标准、裁判依据、完整对话上下文、429/503 高危异常），不再被几万字调用链流水表与 `200 OK` 心跳日志淹没。
> **改动分级**：涉及 `platform-api` 新增内部合成接口与清洗逻辑、`runtime-service` `eval_diagnosis` 主从多智能体编排与公共并发限制中间件、以及 `platform-web` 并行进度展示（可选），按 [AGENTS.md](../../../AGENTS.md) 归类为**链路改动**。

---

## 一、跨服务规范对齐核查

按 [跨服务规范健康表](../../standards/README.md) 核对本次相关契约：
- **错误响应 Envelope**（`active`，high）：内部合成接口沿用统一异常码与响应边界，跨项目读写继续走 HMAC 签名与 `project_id` 强隔离。
- **链路追踪传播**（`active`，high）：多智能体并行子图复用现有 `StartupDiagnostics`、`scope="subagent"` 标记与 MLflow / `platform_trace_id` 透传。
- **SSE 事件格式契约**（`draft`，medium）：复用既有自定义事件 / 进度通知渠道透出批处理进度，不擅自破坏前端既定事件结构（实际修改前以代码实现为准）。

---

## 二、当前结构详细剖析（As-Is）

目前线上运行的是我们在 [20261129-eval-experts-industrial-upgrade](../20261129-eval-experts-industrial-upgrade/README.md) 基础上加固后的**单智能体结构**：

| 层级 | 当前结构与职责 | 实测暴露的架构局限 |
|---|---|---|
| **控制面供数**（`platform-api`） | 提供分散的 7 个内部 HMAC 接口：`diagnosis-evidence`（原始 JSON 切片）、`diagnosis-cluster`（聚类 + Top-3 指标摘要）、`diagnosis-trace`（含全量 `waterfall[:50]` + 3 轮合并 Trace）、`diagnosis-logs`（支持 `level="ALL"` 返回 60 条含 `200 OK` 轮询） | 1. **业务核心信息分散**：考题 expectations、裁判 `reason`、被测 Agent 完整上下文、503/429 异常分散在 3 个不同接口；<br>2. **无用流水账过多**：`waterfall` 并非诊断首要所需却占大量体积；`ALL` 日志常带入内网健康轮询；<br>3. **多轮题目膨胀**：3 轮交互的 Trace 合并后曾达 `99,253` 字，超过 `14,000` 字分页即丢尾部 |
| **执行层推理**（`runtime-service`） | 单一 `create_agent`（`eval_diagnosis`），挂载 `ExecutionBudgetMiddleware(run_limit=12)` 与 `SoftToolCallBudgetMiddleware(run_limit=32, warning_calls=5)`，工具共 12 个（含 `list_diagnosis_skills`、`calculate`、`fetch_agent_runtime_logs` 等） | 1. **无法全量深度覆盖 5+ 失败题**：同一上下文内同时装 5 道完整多轮对话 + 评判标准（可达 5～10 万字）极易触发压缩失忆或逼近轮次上限；<br>2. **抽样局限**：Prompt 强制最多抽样 1～2 题，剩下 3 题的具体上下文缺陷可能被漏诊 |
| **前端展示**（`platform-web`） | 专家抽屉消费主图流式增量、工具结果摘要与结构化 `optimization_plan` 卡片 | 无多题并行解剖阶段提示；工具耗时 30 秒以上时用户缺少阶段进展反馈 |

---

## 三、演进后架构详细设计（To-Be）

本次演进坚持**不重复造轮子**：复用意图明确的 `CaseDiagnosisPacket` 替代零散取证，并复用仓库在 [dearflow_agent](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py) 验证成熟的 `SubAgent` + [DelegationConcurrencyMiddleware](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/delegation.py)（信号量限流 3 并发）与 `ExecutionBudgetMiddleware(scope="subagent")`。

### 1. 数据层演进：统一业务型 `CaseDiagnosisPacket`（`platform-api`）

新增内部接口 `POST /api/evaluation/internal/diagnosis-case-packet`，一次调用为单个 `case_key` 返回业务级精准证据包，彻底取代“先读 `read_evidence(case:)`、再拉 `waterfall`、再试探拉 `logs(ALL)`”的三连调：

```json
{
  "case_key": "df-resil-03",
  "eval_rubric": {
    "turns": [{"role": "user", "content": "..."}],
    "expectations": {"required_tools": ["..."], "forbidden": ["..."]},
    "overall_score": 0.4,
    "status": "failed",
    "error_category": "fail",
    "metrics": [
      {"name": "tool_constraints", "passed": false, "score": 0.0, "reason": "完整裁判扣分理由..."}
    ]
  },
  "agent_execution_transcript": [
    {
      "turn": 1,
      "user_input": "...",
      "assistant_thinking_or_reply": "...",
      "tool_calls": [
        {"name": "read_file", "args_summary": "...", "status": "ok", "output_preview": "保留头尾与报错关键行的清洗输出"}
      ],
      "final_answer": "..."
    }
  ],
  "infra_and_error_signals": {
    "has_runtime_anomaly": true,
    "model_errors": [{"error_stage": "model_call", "safe_error_summary": "HTTP 429 / 503 ..."}],
    "retries": [...],
    "critical_logs": ["仅抽取 ERROR / WARN / 4xx / 5xx / Timeout / OOM，严格剔除一切 200 OK 轮询心跳"]
  },
  "compact_metrics_summary": {
    "total_duration_ms": 31176.98,
    "ttft_ms": 1120,
    "token_usage": {"input": 12400, "output": 820, "cache_read": 9600},
    "loop_signals": 0
  },
  "packet_meta": {"total_chars": 7840, "truncated_turns": []}
}
```

**关键清洗与截断策略（保证精确且不爆单题）**：
1. **默认不带 `waterfall`**：去掉几百行底层框架 Span 列表；原 `fetch_cleaned_agent_trace(..., focus="span_detail")` 作为极少数情况按 `span_id` 钻取的冷路径保留。
2. **日志聚焦高危异常（专保 503/429）**：后端自动合并 `runtime_diagnostics.model_errors` 与 Loki/`eval_run_logs` 中**仅属于 `WARN`/`ERROR`/HTTP `4xx`/`5xx`/`timeout`/`oom`** 的条目直接内联进 `infra_and_error_signals`；同步严格过滤内部 `GET /threads/... 200 OK`、`[httpx] ... 200 OK` 心跳流水账。
3. **单条超长工具输出智能裁剪**：当被测 Agent 对话中某次工具返回（如读取长文件/网页）超过单条预算（建议 `1,200～1,500` 字符）时，采用 **头尾保留 + 异常行优先保留**，完整留住用户问句、Agent 决策与最终回答，保住上下文骨架。
4. **`analyze_run_failures` 增加体积预估**：在 `cluster_run_failures` 为每个失败用例追加 `estimated_packet_chars`，方便主智能体据此决定是否开启多智能体。

### 2. 智能体编排演进：自适应“阈值分流 + 有界 Map-Reduce”架构（`runtime-service`）

将 `eval_diagnosis` 升级为 **Lead（主诊断总控） + Case Auditor（单题侦探子智能体）** 双角色：

| 角色 | 运行模式 / 模型 | 职责边界 | 工具权限（最小化原则） | 预算与并发约束 |
|---|---|---|---|---|
| **`eval_diagnosis_lead`**<br>（主诊断大师） | 深度思考模式（`pro`） | 1. 宏观聚类评估规模与分布；<br>2. `<=2` 题直通自查；`>=3` 题派发 `case_auditor` 并行剖析；<br>3. Reduce 汇总归因、校验真实工具列表、消解改造冲突、产出 5 段报告与方案卡 | `analyze_run_failures`、`summarize_group_runs`、`read_case_diagnosis_packet`（用于直通/抽检）、`inspect_case_definition_and_capabilities`、`compare_eval_runs`、`list_suite_run_history`、`calculate`、`emit_optimization_plan`、`task`（子智能体调度） | `ExecutionBudgetMiddleware(run_limit=12)` + `SoftToolCallBudgetMiddleware(run_limit=32, warning_calls=5)` + `DelegationConcurrencyMiddleware(max_concurrent=3)` + `ToolCallLimitMiddleware(tool_name="task", run_limit=8)` |
| **`case_auditor`**<br>（单题侦探 Subagent） | 快速经济模式（`flash`，无超长思考） | **一次只负责 1 道 `case_key`**：<br>1. 物理隔离读取该题完整 `CaseDiagnosisPacket`；<br>2. 对照考题标尺、裁判 `reason`、对话轨迹和 429/503 异常查清根本死因；<br>3. 返回严格结构化 JSON 档案（附原话铁证） | **仅 2 个单题只读工具**：<br>`read_case_diagnosis_packet(run_id, case_key)`、`fetch_span_or_error_detail`（兜底精查）；**物理隔离禁用**跨题聚类/全集列表/方案提交工具 | `scope="subagent"`、`ExecutionBudgetMiddleware(run_limit=5)` + `SoftToolCallBudgetMiddleware(run_limit=4, warning_calls=1)`，**每批最多并发 3 个** |

#### 自适应调度分流策略

```text
失败用例数 N 与预估体积
├── N <= 2 且预估总字数 <= 20,000：主大师直通（0 Subagent 冷启动）
├── 3 <= N <= 6（如 5 题评测集）：主大师按 1 题 1 个全覆盖派发 case_auditor（分 1~2 批，每批最多 3 并发）
└── N > 6（如 38 题大评测集）：主大师按失败指标 / error_category 分桶，每桶挑 1~2 题，上限封顶 6 个 Subagent（用户点名追问单题再按需补派）
```

#### 防二手传话失真的强制输出契约（`CaseAuditReport`）

每个 `case_auditor` 必须返回以下结构化 JSON（禁止只写几句模糊散文）：

```json
{
  "case_key": "df-resil-03",
  "root_cause_layer": "eval_artifact_issue | infra_error | data_gap | retrieval_gap | reasoning_gap",
  "judge_validity": "accurate | too_strict | standard_mismatch",
  "broken_turn": "第 2 轮调用 request_information 时未识别工具返回报错，或 HTTP 429 重试耗尽",
  "evidence_quotes": [
    "裁判 reason 原文: ...",
    "被测 Agent 回复或 429/503 报错关键片段 (总计 <= 300 字)"
  ],
  "minimal_fix_target": "具体需调整的 System Prompt 条目 / Tool 参数 / 考题断言描述"
}
```

### 3. 工程细节与已知风险权衡

1. **为什么不用普通工具并发调一次 LLM 代替 `SubAgent`，而优先基于框架 `SubAgent`？**
   - 复用仓库现有的 `SubAgent` + `DelegationConcurrencyMiddleware` + `scope="subagent"` 中间件底座，无需手写一套线程池+异常重试+Trace 挂载逻辑；且 Subagent 在个别超大单题（超过单页限制）或遭遇复杂 `503` 需要二次查细节时能自主多走 1 轮，灵活性高得多。
   - **唯一实现前提**：`eval_diagnosis` 当前走轻量 `create_agent`（无执行沙箱/磁盘），接入子智能体时只引入只读 `SubAgent` 工具编排（不挂载文件系统/终端执行工具），保持纯内存安全边界（见 [runtime-service-development-standard.md](../../../apps/runtime-service/docs/standards/runtime-service-development-standard.md)）。
2. **防“排查 429 时自己并发打出 429”**：
   - 将 [DelegationConcurrencyMiddleware](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/delegation.py) 提取至 `middlewares/`，并发槽位严格锁死 `<= 3`（可配），且 `case_auditor` 使用 `flash` 快速模式，避免多路高消耗思考并发冲击模型网关。
3. **前端等待体验（可选增强）**：
   - 5 题分两批并发约耗时 25～40 秒；建议同步在前端 `EvaluationExpertDrawer.vue` 利用流式状态展示当前并行派发的阶段提示（如“正在并行剖析 5 道失败用例…”），避免用户以为卡死。

---

## 四、已确认设计边界（按以下口径冻结实现）

以下边界已结合架构稳定性与接口兼容原则明确冻结：

1. **多智能体触发阈值与扇出上限**：
   - `N <= 2`（且预估总字数 `<= 20,000`）走单 Agent 直通、`3 <= N <= 6` 全覆盖并行、`N > 6` 按桶抽样封顶 `6` 题、每批最大并发数 `3`。
2. **单题全貌包字符上限与超长对话裁剪策略**：
   - 单条长 Tool 输出按 `1,200～1,500` 字（默认 `1,400` 字）头尾+异常行保留截断，整包上限 `24,000` 字（超出时优先保 `eval_rubric`、`infra_and_error_signals`、首轮背景与末轮/失败轮次，提示支持按轮分页查缺口）。
3. **旧工具去留口径**：
   - `read_evidence`、`fetch_cleaned_agent_trace` 与 `fetch_agent_runtime_logs` 保留为仅限冷路径兜底的只读能力（`capabilities.py` 保持声明向后兼容），主流程 Prompt 明确禁止常规分析中调用 `waterfall` 与 `ALL` 全量日志。
4. **前端进度条展示**：
   - 一并检查 `EvaluationExpertDrawer.vue` 与 `useEvalExpertChat.ts`，在保证现有 SSE 流式去重契约的前提下补齐轻量化“并行剖析/工具阶段提示”（不强改消息持久化协议）。
