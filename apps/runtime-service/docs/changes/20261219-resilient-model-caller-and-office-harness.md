# 2026-12-19 Runtime 统一容灾模型调用器、Office 方案 A 实战与开发规范全面升级

## 背景

1. `middlewares/` 下原有模型熔断、重试、Fallback 与 PII 脱敏组件仅面向 `create_agent` 循环形态（`AgentMiddleware`），导致 `Typed StateGraph` 静态工作流（如 `enterprise_office`）被迫在图尾挂空壳 `create_agent`，前序分诊/规划/Critic 节点缺乏容灾保护，且主图多轮实体工作记忆与上下文压缩停留在末尾合成节点空转。
2. 团队需要在 `apps/runtime-service/docs/standards/` 中给出清晰的选型指导（纯代码 / `create_agent` / `StateGraph` / `create_deep_agent`、动态 vs 静态、单 Agent vs 主从多 Agent）、Harness 双形态装配规范、5 层缓存边界与三档代码目录设计范式。

## 改了什么

- 新增 `src/runtime_service/runtime/model_caller.py` 并同步 `middlewares/circuit_breaker.py`、`middlewares/model_resilience.py`：
  - 将 `ModelCircuitBreaker` 与瞬态错误分类收口进 `runtime/model_caller.py`（保持向上单项依赖，公共 `middlewares` 模块无损重导出共享同一进程内熔断器）；
  - 提供面向 `StateGraph` 节点的 `ResilientModelCaller` / `invoke_resilient_model()`（出站 `redact_messages` PII 脱敏、滑窗熔断、有界重试、Fallback 故障转移、`RunBudget` 超时钳位与非provider控制流透传）。
- 落地 `enterprise_office` 方案 A 实战改造：
  - `agent.py`：移除空壳 `synthesize_agent = create_agent(tools=[], ...)`，装配受保护的 `flash_caller` 与 `pro_caller`；
  - `schemas.py` & `working_memory.py`：新增 `conversation_summary` / `summarized_until_count`，主图 `_prepare` / `_dag_execute` / `_hitl_gate` 零 LLM 成本提取合并 `office_working_memory`，长会话超阈值（> 16 条）增量滚动摘要，并通过 `inject_turn_context()` 置入末条真人类消息前（保住 `SystemMessage` 静态 KV Cache 前缀）；
  - `router.py` / `planner.py` / `workflow.py`：全部模型节点统一消费工作记忆+滚动摘要并受 `ResilientModelCaller` 保护，`_synthesize` 记录 `route_trace["model_resilience"]` 并运行 `measure_state_bytes()` 告警，`_dag_execute` 按 `RunBudget` 剩余软限钳位工具超时。
- 全面升级 `apps/runtime-service/docs/standards/`：
  - `runtime-agent-development-guide.md`：补全 4 关架构选型（含单/多 Agent、静态/动态）、6 大支柱 Harness 速查表与三档代码目录设计范式；
  - `runtime-components-and-middlewares.md`：升级为 Loop 图 vs 静态 `StateGraph` 双形态对照手册、三阶复用/自建判定与 5 层缓存隔离规范；
  - `runtime-service-development-standard.md` 与 `runtime-service-reading-guide.md` 同步硬约束与样板索引。

## 涉及文件

- `apps/runtime-service/src/runtime_service/runtime/model_caller.py`
- `apps/runtime-service/src/runtime_service/runtime/__init__.py`
- `apps/runtime-service/src/runtime_service/middlewares/circuit_breaker.py`
- `apps/runtime-service/src/runtime_service/middlewares/model_resilience.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/schemas.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/working_memory.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/router.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/planner.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py`
- `apps/runtime-service/tests/runtime/test_model_caller.py`
- `apps/runtime-service/tests/services/enterprise_office/test_agent_wiring.py`
- `apps/runtime-service/docs/standards/{runtime-agent-development-guide,runtime-components-and-middlewares,runtime-service-development-standard,runtime-service-reading-guide}.md`
