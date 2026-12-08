# 模型恢复策略（Model Resilience）V2 优化方向决策备忘

- **状态**：待立项（Proposed）
- **日期**：2026-12-08
- **关联源码与文档**：
  - 恢复策略中间件：`apps/runtime-service/src/runtime_service/middlewares/model_resilience.py`
  - 单次调用超时中间件：`apps/runtime-service/src/runtime_service/middlewares/model_call_timeout.py`
  - 默认兜底重试：`apps/runtime-service/src/runtime_service/middlewares/retry.py`
  - 前端智能体配置页：`apps/platform-web/src/modules/agents/pages/AgentEditorPage.vue`
  - 一期项目档案：`docs/projects/20261006-agent-model-resilience/README.md`

---

## 1. 背景与当前现状

当前模型恢复策略（Model Resilience）V1 已具备安全底线：

- **流式半截中断保护**：通过 `_OutputObserver` 观测到任意正文、思考片段（`reasoning` / `thinking`）或工具调用块后，禁止自动重试或切备，直接返回 `runtime.model.stream_interrupted`，由前端保留已生成内容并提示用户。
- **错误分类与退避**：仅对瞬时错误（408/429/500/502/503/504/529 及连接/超时异常）触发 LangChain `ModelRetryMiddleware`（指数退避：1s 起步、`2x` 倍增、±25% 抖动、上限 30s），并尊重上游 `Retry-After` 响应头。
- **总预算与兼容性校验**：外层通过 `total_timeout_seconds`（默认 900s，上限 1200s）限制整次预算，切备用模型前校验工具调用、多模态与 thinking 块兼容性。

但在实际产品使用与架构审视中，当前 V1 实现存在 3 个明显反直觉或影响高可用体验的问题，需要作为 V2 迭代重点解决。

---

## 2. 已识别的核心问题与 V2 优化方案

### 2.1 降级后不回头：修正“主备共池交替”的重试顺序

- **现状问题**：当前 `ModelResilienceMiddleware` 将无状态的 `ModelFallbackMiddleware` 套在 `ModelRetryMiddleware` 内部。每次触发重试都会重新执行“先主模型、后备用模型”，且主模型与备用模型共用同一个 `max_attempts`（1～5 次）计数池。
  - 一是主模型已失败后，下一轮重试仍会再次请求已知故障的主模型，浪费耗时与超时预算；
  - 二是在默认 `max_attempts = 3` 时，第 3 次额度被主模型消耗，导致备用模型只被尝试 1 次即报错结束。
- **目标方案**：
  - 将策略改为 **“降级后锁定备用（不回头）”**：主模型失败并切入备用模型后，当前请求生命周期内的剩余重试次数直接锁定在备用模型上，不再回退调用主模型；
  - 或在交互与配置层明确拆分为“主模型重试次数”与“备用模型兜底次数”，消除计数心智歧义。

### 2.2 拆分超时模型：引入“首字 / 流式空闲超时（Chunk Idle Timeout）”

- **现状问题**：当前 `ModelCallTimeoutMiddleware` 仅提供从请求发出到完整回复结束的整次墙钟超时（`attempt_timeout_seconds`，默认 600s）。
  - 若调小到 30s 以期望快速故障切换，深度思考（Thinking）或长文本输出模型在正常思考/输出过程中超过 30s 就会被强行掐断（且因已有部分输出而触发 `stream_interrupted` 无法切备）；
  - 若保持 600s，主模型遇到挂起假死时又必须干等 600s 才能切到备用模型。
- **目标方案**：
  - 将单次超时拆分为两层：**首包 / 流式空闲超时**（例如连续 30s 未收到任何新 token 或思考片段才判定卡死并中断）+ **整次调用硬上限**（兜底超长生成），兼顾深度推理模型与快速故障转移。

### 2.3 跨请求轻量级熔断器（Circuit Breaker）

- **现状问题**：`_Invocation` 仅存在于单次模型调用作用域内，跨请求完全无状态。主模型厂商持续故障期间，每一个新用户请求仍会先撞一次主模型（若为假死超时，还需等待单次超时耗尽）才会切到备用模型。
- **目标方案**：
  - 基于进程内存滑窗或 Redis 记录主模型近期的连续失败/超时状态；
  - 达到阈值后开启短时熔断（如 30～60s），冷却期内新请求直接走备用模型，冷却到期后放行单次探测请求验证主模型是否恢复。

### 2.4 前端配置与可观测性同步

- **目标方案**：
  - 随上述后端能力升级，在 `AgentEditorPage.vue` 同步补充空闲超时配置、主备独立次数说明或熔断状态透出；
  - 在 `platform_model_resilience` 摘要与诊断事件中保留明确的降级/熔断原因标记，方便排查。

---

## 3. 范围边界

- 本文件为讨论结论与架构决策备忘，**不直接触发代码实现**；后续正式立项时，需按 `AGENTS.md` 跨服务链路/治理流程进入 `docs/projects/{YYYYMMDD}-{project-name}/` 规划与验收。
- 本次同步已完成的前端展示优化（`5dc83182`：下拉框展示 `provider` 并去重、备用模型提示语动态化、超时文案明确为调用超时与指数退避说明）已独立交付并部署至 `sshmy1`。
