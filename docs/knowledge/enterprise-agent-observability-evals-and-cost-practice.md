# 可观测性、评估体系与延迟成本优化在本项目的落地实践（实践篇）

> **对应理论篇**：[enterprise-agent-observability-evals-and-cost-theory.md](./enterprise-agent-observability-evals-and-cost-theory.md)
> **关联决策文档**：
> - [20261218-eval-runner-refactoring-and-hardening.md](../decisions/20261218-eval-runner-refactoring-and-hardening.md)
> - [20261218-online-eval-and-observability-architecture.md](../decisions/20261218-online-eval-and-observability-architecture.md)
> - [20261218-agent-latency-cost-and-caching-audit.md](../decisions/20261218-agent-latency-cost-and-caching-audit.md)

---

## 1. 全链路 Trace 与 Eval 底座落地现状

本项目在可观测性与评估闭环上投入最深，已跑通从运行时追踪到离线门禁及在线诊断的完整链路：

| 能力域 | 本项目已实现组件 | 核心亮点与源码位置 |
| :--- | :--- | :--- |
| **多引擎 Fail-Soft Trace** | `mlflow_tracer.py`<br>`langfuse.py`<br>`otel.py` | 支持 `TRACING_PROVIDER` 切换 `langfuse` / `mlflow` / `both` / `none`；`otel.py` 使用 `_RecordingExporter` 吞掉上报异常不拖死 Run；`mlflow_tracer.py` 对重复状态做 `_chain_state_reference` 瘦身；`langfuse.py` 采集 `prompt_version`/`prompt_hash`/`policy_hash` 并内置 `_SENSITIVE_KEYS` 脱敏 |
| **离线混合 Eval 与门禁** | `eval-runner`：`rules.py`、`judge.py`、`gates.py` | [rules.py](../../apps/eval-runner/src/eval_runner/scorers/rules.py) 覆盖 L1 物理产物、工具轨迹、审批与合规规则；[judge.py](../../apps/eval-runner/src/eval_runner/scorers/judge.py) 内置 `repair_json_text` 与 `JudgeBudget`；[gates.py](../../apps/eval-runner/src/eval_runner/engine/gates.py) 对安全指标实施**一票否决（`safety_veto`）** |
| **在线巡检与飞轮** | `patrol.py` / `patrol_service.py`<br>`session_conversion.py`<br>`diagnosis_cleaner.py` | 支持 Cron 定时巡检与基线比对；`session_conversion.py` 实现生产会话脱敏转离线 `CaseUpsert`；`eval_diagnosis` 专家结合 `diagnosis_cleaner.py` 做 3 层 RCA 根因归因并反向评估裁判有效性 |

---

## 2. 延迟、成本与缓存优化落地现状

| 优化维度 | 本项目已实现组件 | 核心亮点与源码位置 |
| :--- | :--- | :--- |
| **分级模式与关思考** | `dearflow_agent/modes.py`<br>`title_summary.py` / `suggestions.py` | [modes.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/modes.py) 定义 `flash` / `standard` / `pro` / `ultra` 四档，并在 `flash` 模式下对 `deepseek-v4` 显式关闭 `thinking`；标题与建议拆为 8s 超时独立轻量端点 |
| **并发控制与流式保活** | `DelegationConcurrencyMiddleware`<br>`runtime_gateway` + `background_tasks` | [delegation.py](../../apps/runtime-service/src/runtime_service/middlewares/delegation.py) 用 `asyncio.Semaphore(3)` 限流并发子智能体；网关实现 `: heartbeat\n\n` 保活与 `Last-Event-ID` 续传 |
| **KV Cache 前缀保护** | `CurrentDateMiddleware`<br>`usage.py` / `usage_analytics.py` | [dynamic_context.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/dynamic_context.py)：通过 `with_turn_context` 将 `<current_date>` 作为临时 `HumanMessage` **插在最后一条用户消息前**，保护静态系统前缀不被破坏；`usage_analytics.py` 已统计 `cache_read_tokens` 与 `cache_read_ratio` |

---

## 3. 待补齐的优化项

对照理论篇，以下 4 项已规划为后续迭代重点：
1. **门禁（`gates.py` / `patrol.py`）补齐“成本异常飙升”卡点**：在 `GateLimits` 增加绝对成本上限与相对基线 `max_cost_spike_ratio`（对齐现有的 `ttft_spike_ratio`），拦截“靠疯狂多轮重试换通过率”的退化版本。
2. **新增只读工具结果缓存（`ReadOnlyToolCacheMiddleware`）**：目前 `runtime_service/tools/` 尚无工具结果缓存层，后续可针对知识库检索、文档/Research 只读工具增加带 `tenant_id + project_id` 隔离的短 TTL 缓存。
3. **推理控制与显式缓存断点扩展**：将 `modes.py` 的 `apply_reasoning()` 扩展支持 DeepSeek 之外的推理模型家族，并在接入 Anthropic 等模型时自动注入 `cache_control: {"type": "ephemeral"}`。
4. **在线异常自动采样闭环落地**：按 `20261218-online-eval-and-observability-architecture.md` 落地 `evaluation_feedback_events` 隐式负反馈埋点与旁路抽样告警。
