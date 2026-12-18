# 企业级 Agent 运行时公共组件治理与底座能力补齐

> **当前状态：** 已完成（done — 专题 01–05 已全部完成，5 图真机全栈端到端、原生 `docker + remote` 沙箱、`eval-runner` 巡检执行及三端总回归 `694 + 34 + 2 + 4 passed` 均已通过，经验已写入 `docs/lessons/runtime-service.md`，并已获人工批准提交与生产发布）。
> **改动分级：** 治理改动（涉及 `runtime-service` 公共架构分层与中间件契约、多图状态 Schema 兼容性、`eval-runner` 成本门禁，以及 `platform-api` / `platform-web` 定时巡检前后端适配）。

---

## 1. 业务背景与目标全景

平台已在 `docs/knowledge/` 沉淀了《企业级生产 Agent 架构设计与落地系列》，并在 `docs/decisions/` 形成了三份 2026-12-18 审计建议。当前项目存在三类实际工程痛点：

1. **公共组件与业务服务存在反向依赖**：平级服务直接导入 `dearflow_agent/modes.py`，`runtime/capabilities.py` 反向导出私有能力，`workspace/` 硬编码 `"dearflow_agent"`，`dynamic_context.py` 与公共 `turn_context.py` 重复实现；各组合根手抄十余个中间件导致专家图漏挂 `LoopDetectionMiddleware`、`dearflow_agent` 漏挂 `WorkingMemoryMiddleware`。
2. **企业级护栏与成本防线尚缺关键部件**：缺少 `ToolTimeoutMiddleware`（按工具分级超时）、跨请求 `ModelCircuitBreaker`（防止主模型故障时每个请求都撞超时）、`StructuredOutputGuardMiddleware`、`ReadOnlyToolCacheMiddleware`（租户隔离短 TTL 缓存）以及 `eval-runner` 成本门禁；同时明确**不重复包装原生已有能力的组件**（审批沿用 LangChain 原生 `HumanInTheLoopMiddleware` + `interrupt()`，取消混血中间件提案）。
3. **前后端定时巡检对齐需要补齐**：`eval-runner` 增加 `GateLimits` 成本上限与 `max_cost_spike_ratio` 后，`platform-api` 与 `platform-web` 的 `PatrolScheduleModal.vue` 需同步适配配置与展示。

**期望结果**：在不引入黑盒 `AgentBuilder`、不破坏任意现役生产图的前提下，建立单向清晰的公共组件层与透明切片复用机制，通过 5 个专题分阶段实施、独立验收并最终完成全栈 Final 联调。

---

## 2. 专题导航（多专题模板）

| 专题文档 | 核心范围 | 当前状态 | 依赖与启动条件 |
|---|---|---|---|
| [01-runtime-layer-decoupling-and-presets.md](01-runtime-layer-decoupling-and-presets.md) | `modes` / `capabilities` / `SandboxGraphProfile` 归位（含 Shim）、合并 `turn_context`、`presets.py` 透明切片与 AST 依赖守门测试 | 已完成（done） | 本地验证已通过（28 + 456 + 508 passed） |
| [02-guardrails-loop-timeout-and-circuit-breaker.md](02-guardrails-loop-timeout-and-circuit-breaker.md) | `LoopDetectionMiddleware` 扩展自定义工具表与连续报错拦截并接入专家图、`ToolTimeoutMiddleware` 分级超时（`180s`/`300s`）、进程内 `ModelCircuitBreaker` | 已完成（done） | 本地验证已通过（487 + 5 passed） |
| [03-context-working-memory-and-output-guard.md](03-context-working-memory-and-output-guard.md) | `dearflow_agent` 接入 `WorkingMemoryMiddleware`（保 Checkpoint 兼容）、`StructuredOutputGuardMiddleware`（挂载 `case_auditor`）、幂等辅助边界收口与 512 KB 体积/启动开关观测 | 已完成（done） | 本地验证已通过（`691 passed, 2 deselected`） |
| [04-tool-cache-eval-gates-and-web-alignment.md](04-tool-cache-eval-gates-and-web-alignment.md) | `ReadOnlyToolCacheMiddleware`、`eval-runner` 成本上限与 `max_cost_spike_ratio`、`platform-api` 与 `platform-web` 定时巡检弹窗适配 | 已完成（done） | 跨端单测与构建已通过（449 + 34 + 2 + 4 passed、`vue-tsc`/`vite build`） |
| [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md) | 生产环境基线开关核对、多模型 `modes` 扩展、Worktree 全栈隔离五图与巡检联调 Final 验收 | 已完成（done） | 5 图真机、远端 `docker+remote`、巡检 `eval-runner` 实跑及 `694+34+2+4` 回归全绿；已获人工批准收口与发布 |

**关联知识文档与前期审计决策：**
- 知识系列总览：[企业级生产 Agent 架构设计与落地系列](../../knowledge/README.md)
- 护栏审计决策：[20261218-agent-guardrails-and-deterministic-control-audit.md](../../decisions/20261218-agent-guardrails-and-deterministic-control-audit.md)
- 上下文审计决策：[20261218-agent-context-and-checkpointing-audit.md](../../decisions/20261218-agent-context-and-checkpointing-audit.md)
- 延迟与缓存审计决策：[20261218-agent-latency-cost-and-caching-audit.md](../../decisions/20261218-agent-latency-cost-and-caching-audit.md)

---

## 3. 待确认事项与下一步

1. **专题 01–05 已全部完成（done）**，详情与验证证据见 [专题 05：Final 全栈隔离验收与生产收口](05-final-acceptance-and-rollout.md)。
