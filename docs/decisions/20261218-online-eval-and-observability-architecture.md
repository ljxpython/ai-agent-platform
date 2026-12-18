# 在线评测（Online Eval）与生产质量监控架构设计

> **记录日期**：2026-12-18
> **关联模块**：`apps/platform-api/src/platform_api/modules/evaluation`、`apps/platform-api/src/platform_api/modules/runtime_gateway`、`apps/eval-runner`、`apps/platform-web`
> **目的**：在现有离线评测与 MLflow Tracing 基础上，设计一套“低侵入、零主链路阻塞、离线与在线共用一套 Scorer”的在线评测（Online Eval）体系，补齐真实用户反馈采集、异步旁路打分告警与线上灰度 A/B 能力。

---

## 1. 背景

当前平台已经具备较完善的**离线评测闭环**（`eval-runner` 的 L1/L2 双层评分、动态用户模拟器、`patrol.py` 定时回归巡检、MLflow Trace 追踪）。但仅有离线评测仍存在三类生产盲区：

1. **长尾真实输入不可预测**：真实用户的错别字、口语化指代、前后矛盾需求、异常文件格式以及恶意 Prompt 注入，很难在离线测试集中穷举。
2. **上游模型与环境静默漂移**：第三方模型供应商可能悄然微调权重或修改并发限流策略，导致线上质量在代码未变更的情况下突然滑坡。
3. **缺少真实用户体验闭环**：离线跑分高不代表用户买账，缺乏对线上真实用户满意度（显式点赞/点踩、隐式重新生成/中途中断/纠偏追问）的量化追踪，也无法在灰度发布时用真实流量做 A/B 决策。

---

## 2. 当前现状与技术选型决策

### 2.1 现状盘点

| 能力域 | 当前代码现状 | 核心缺口 |
|---|---|---|
| **定时巡检** | `eval-runner/engine/patrol.py` 按 Cron 定时跑离线固定测试集并对比 Baseline | 仅测合成/固定题库，不覆盖生产真实流量 |
| **用户反馈采集** | `platform-api/modules/evaluation/models.py` 已有 `evaluation_feedback_events` 表；`config.py` 有 `evaluation_feedback_enabled: bool = False` | 开关默认关闭；前端聊天界面未接入点赞/点踩埋点；完全缺失隐式负反馈采集 |
| **旁路异步打分** | 已有 `mlruns/` 与 `mlflow-skinny` Tracing 集成，以及 `eval-runner` 的 `rules.py` + `PlatformJudgeLLM` | `runtime_gateway` 运行结束时未触发异步抽样评分，无线上异常质量告警 |
| **灰度 / A/B 测试** | 仅支持离线两个 EvalRun 之间的 Diff 对比 | `runtime_gateway` 无流量切分路由与实验 Tag 透传，无法按线上实验组对比效果与成本 |

### 2.2 技术选型：为什么不引入 Langfuse，而是基于 MLflow + `eval-runner` 扩展？

业界常见开源方案中，**Langfuse** 提供开箱即用的在线旁路打分 UI 与 `Score` 模型，**MLflow**（3.x GenAI Tracing）同样支持 `mlflow.log_feedback()` 与 `mlflow.genai.scorers`。但结合本平台现状，做出如下架构决策：

1. **避免双 Trace 孤岛**：本平台已深度集成 MLflow Tracing（前端 `EvaluationExpertDrawer.vue` 已打通 MLflow Trace 跳转），若再引入 Langfuse，将导致 Trace 存储、鉴权与运维双倍膨胀。
2. **保证离线与在线标准一致**：`eval-runner` 已沉淀了贴合本平台业务语义的 L1 确定性规则（`ToolConstraint`、`runtime_signals.py`）与 L2 4-Tier CoT 裁判。直接复用 `eval-runner` 评分器做线上旁路评估，可确保**离线门禁与线上体检使用同一把尺子**。
3. **框架边界认知**：无论是 Langfuse 还是 MLflow，都不负责“前端隐式行为埋点”与“网关层 A/B 流量切分”。这两块本就必须在 `platform-web` 与 `runtime_gateway` 中自研。

---

## 3. 整体架构设计

```mermaid
flowchart LR
    User["真实用户 (platform-web)"] -->|"1. 对话请求 / 显隐式操作"| GW["runtime_gateway (platform-api)"]
    GW -->|"2. A/B 实验分流打标 (experiment_id, variant)"| RT["runtime-service (LangGraph)"]
    RT -->|"3. 流式返回 (主链路零阻塞)"| User
    RT -.->|"4. 上报 Trace"| MLflow["MLflow Tracing"]

    GW -.->|"5. Run 结束异步事件 (Redis/Task, <5ms)"| Sampler["Online Eval Sampler"]
    User -.->|"6. 显式/隐式反馈事件"| FB["evaluation_feedback_events + mlflow.log_feedback"]
    FB -.->|"100% 高优触发"| Sampler

    Sampler -->|"7. 抽样 (5%~10% 正常 + 100% 报错/负反馈)"| Worker["eval-runner (Online Scorer)"]
    Worker -->|"8. 脱敏 -> L1 免费规则 -> 抽样 L2 Judge"| Worker
    Worker -->|"9. 回写评分"| MLflow
    Worker -->|"10. 滑动窗口异常率超限"| Alert["告警通知 (飞书/钉钉/Webhook)"]
    Worker -->|"11. 高价值 Bad Case 自动沉淀"| Flywheel["待审候选集 (EvalSuite Draft)"]
```

---

## 4. 三大核心子系统详细设计

### 4.1 显式 + 隐式用户信号采集（Feedback Signals）

直接复用现有 `evaluation_feedback_events` 表（`models.py` L19-L41），利用其 `payload: JSON` 字段与 `(thread_id, message_id, actor_id, revision)` 唯一约束承载所有反馈事件。

#### 1. 信号分类与 `payload` 标准契约

```json
{
  "signal_source": "explicit | implicit",
  "signal_type": "thumbs_up | thumbs_down | regenerate | user_stop | user_correction | plan_reject",
  "score": 1.0,
  "reason_code": "hallucination | incomplete | wrong_tool | slow | other",
  "comment": "用户可选补充说明",
  "run_id": "langgraph_run_id",
  "trace_id": "mlflow_trace_id",
  "experiment_variant": "exp_prompt_v2:candidate",
  "context_snippet": {
    "user_prompt_preview": "前200字脱敏预览",
    "follow_up_text": "若为 user_correction，记录下一轮纠偏原话"
  }
}
```

#### 2. 各信号触发时机（`platform-web` + `platform-api`）
- **显式信号**：在对话消息底部开放点赞（`thumbs_up` -> `score=1.0`）与点踩（`thumbs_down` -> `score=0.0` + 可选原因标签），开启 `evaluation_feedback_enabled=True`。
- **隐式信号（自动无感捕获）**：
  - `regenerate`：用户对某条助手回复点击“重新生成”时，自动为原 `message_id` 上报隐式负反馈（`score=0.2`）。
  - `user_stop`：用户在流式生成超过 3 秒后主动点击“停止生成”，记为 `user_stop`（排除纯误触的极短中断）。
  - `plan_reject`：在 `PlanReview.vue` 中选择 `request_changes` 或 `abandon` 时，自动记录打回原因。
  - `user_correction`（后端轻规则识别）：同一 `thread_id` 下用户在助手回复后 60 秒内发送下一条消息，若命中否定纠偏模式（如“不对”、“不是这个意思”、“我说的不是……”），异步标记一条 `user_correction` 信号。

#### 3. 双写同步
后端写入 `evaluation_feedback_events` 后，若该次 `run_id` 关联了 `mlflow_trace_id`，在 `BackgroundTasks` 中同步调用 `mlflow.log_feedback(...)` 挂载到对应 Trace，确保在 MLflow 界面也能按反馈过滤检索。

---

### 4.2 异步旁路打分与实时告警（Async Shadow Evaluation）

#### 1. 零阻塞接入点
在 `platform-api/modules/runtime_gateway/application/completion.py`（Run 终态落库位置）挂接非阻塞投递：
- 仅向 Redis Stream / 异步任务队列推送轻量指针 `{thread_id, run_id, trace_id, project_id, terminal_status, experiment_tag}`，**严禁在网关主链路同步执行评测或等待回执**。

#### 2. 分层采样策略（控制成本与抓重点）
为避免全量跑 L2 Judge 烧穿预算，采用**“全量规则扫描 + 重点语义抽样”**策略：

| 流量类型 | 采样率 | 执行评测层级 | 说明 |
|---|---|---|---|
| **报错 / 超时 / 死循环 Run** | **100%** | L1 规则 + L1 诊断归因 | 零 LLM 成本，全量捕获工程与工具异常 |
| **收到负反馈（点踩/重生成/打回）** | **100%** | L1 规则 + L2 Judge（带预算保护） | 精准定位真实用户不满的根因 |
| **普通成功流量** | **5% ~ 10%**（可配） | L1 规则（100% 或按比例） + L2 抽样（如 5%） | 监控静默质量退化与模型漂移 |

#### 3. 脱敏与复用 `eval-runner` 评分器
- 旁路 Worker 拉取对话快照后，**必须先经过 `diagnosis_cleaner.py` 的脱敏规则（`redact_text` / `sanitize_structured`）** 擦除 API Key、手机号、邮箱与本地路径，再构建轻量 `Evidence` 对象。
- 直接复用 `eval-runner` 现有的：
  - L1 规则：工具调用闭环完整性、安全越权检测（`no_write` / `approval`）、`runtime_signals.py` 死循环信号、TTFT/耗时阈值。
  - L2 裁判：针对在线场景配置专用的 `OnlineQuality`（幻觉/答非所问/指令遵循）与 `SafetyCompliance` 指标，使用 `PlatformJudgeLLM` 打分。

#### 4. 预算熔断与滑动窗口告警
- **预算熔断**：全局配置 `online_eval_daily_budget_usd`（每日线上旁路 Judge 费用上限），超额自动降级为“仅跑免费 L1 规则，暂停 L2 Judge”。
- **滑动窗口告警**：基于最近 $N$ 分钟（如 15 分钟，至少 20 条样本）的滑动窗口统计：
  - 线上安全红线触发 $\ge 1$ 次 → **P0 立即告警**；
  - 工具连续报错率或死循环率 $> 10\%$ → **P1 告警**；
  - 抽样 L2 均分相比过去 7 天基线跌破阈值（如跌幅 $\ge 10\%$）或 TTFT P95 暴涨 $\ge 50\%$ → **P1 退化告警**。
- **飞轮自动沉淀**：旁路评分低于阈值（如 $< 0.5$）或触发用户负反馈的 Trace，自动写入 `eval_online_candidates` 候选池（或标记为待审材料），供研发一键采纳进离线 `EvalSuite` 回归集。

---

### 4.3 线上灰度与 A/B 测试（Online Canary & A/B）

#### 1. 实验配置模型（`eval_online_experiments`）
新增轻量实验配置表，绑定目标 `project_id` 与 `graph_id`：
- `experiment_id`, `name`, `status`（`draft | running | paused | concluded`）
- `control_config`（对照组：`{model_id, prompt_version, graph_config}`）
- `treatment_config`（实验组：`{model_id, prompt_version, graph_config}`）
- `traffic_percent`（实验组切流比例，如 `10` 表示 10% 流量进实验组）
- `sticky_key`（粘性键，默认按 `thread_id` 或 `user_id` 哈希，保证同一多轮会话不来回跳变）

#### 2. 确定性切流与透传（`runtime_gateway`）
1. 请求进入 `runtime_gateway` 时，若当前项目存在 `running` 状态的实验，计算 `bucket = crc32(f"{experiment_id}:{sticky_value}") % 100`。
2. `bucket < traffic_percent` 路由至 `treatment_config`，否则走 `control_config`。
3. 将 `experiment_id` 与 `variant`（`control` / `treatment`）注入：
   - 下游 `runtime-service` 请求上下文；
   - MLflow Trace Tags（`eval.experiment_id`、`eval.variant`）；
   - `token_usage` 计量记录与 `evaluation_feedback_events.payload`。

#### 3. A/B 效果对比看板
聚合查询按 `(experiment_id, variant)` 分组输出 5 个核心对比指标：
1. **显/隐式满意度**（点赞率、点踩率、重新生成率）
2. **线上旁路质量分**（L1 异常率、抽样 L2 均分）
3. **工程性能**（TTFT P50/P95、端到端耗时）
4. **成本效率**（单次对话平均 Token 消耗与 USD 成本）
5. **显著性提示**：当实验组样本量不足（如 $< 100$ 条）时标注 `insufficient_samples`，防止过早下结论。

---

## 5. 建议实施顺序与验收标准

| 阶段 | 包含任务 | 验收标准 |
|---|---|---|
| **Phase 1：用户反馈闭环** | 1. 开启 `evaluation_feedback_enabled`，前端接入点赞/点踩与 `regenerate` / `user_stop` 隐式埋点<br>2. 后端双写 `evaluation_feedback_events` 与 `mlflow.log_feedback()` | 聊天操作可稳定落库且不阻塞对话；MLflow Trace 页面可直接看到对应反馈分值 |
| **Phase 2：旁路抽样与告警** | 1. `runtime_gateway` 结束事件异步投递采样队列<br>2. `eval-runner` 实现 `online-sampler`（脱敏 + L1 全量 + L2 抽样 + 日预算熔断）<br>3. 接入滑动窗口告警与候选 Bad Case 沉淀 | 模拟主链路延迟增量 $< 5\text{ms}$；注入高危/报错流量可在窗口内触发告警；日预算耗尽后自动降级为纯 L1 |
| **Phase 3：线上灰度 A/B** | 1. 实现 `eval_online_experiments` 与 `runtime_gateway` 确定性切流<br>2. 透传实验 Tag 至 MLflow 与费用/反馈表<br>3. 补充 A/B 对比统计接口 | 同一 `thread_id` 多次请求稳定命中同一变体；看板可按 `control` vs `treatment` 对比满意度、旁路得分、TTFT 与成本 |
