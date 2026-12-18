# 企业级 Agent 架构第一性原理在本项目的落地实践（实践篇）

> **对应理论篇**：[enterprise-agent-architecture-first-principles-theory.md](./enterprise-agent-architecture-first-principles-theory.md)
> **架构全景图**：[arch-system-overview.html](../diagrams/arch-system-overview.html)

---

## 1. 总体映射：本项目如何构建“确定性笼子”

在 `ai-agent-platform` 中，核心架构严格遵循了**“控制面确定性裁决 + 运行时分层护栏隔离”**的思路：
- **控制面（`apps/platform-api`）**：掌握所有真实身份（JWT / RBAC）、模型目录（`runtime_catalog`）、访问策略（`access_policy`）、预算账本以及评测门禁。每次向运行时发起请求时，由网关将受管策略打包下发，**不信任前端透传或模型自行声明的权限上下文**。
- **运行时（`apps/runtime-service`）**：围绕 LangGraph / DeepAgents 构建了一套可插拔的中间件管线（`runtime_service/middlewares/`），将步数、时间、Token、死循环、重试熔断、上下文瘦身、PII 脱敏和沙箱隔离全部外置在模型推理循环之外。

---

## 2. 架构克制在本项目的四大源码实证

本项目没有盲目追求“全自由度 Multi-Agent 群聊”，而是在多处关键路径上体现了明确的架构克制：

### 2.1 确定性代码能干的，绝不调大模型
- **无模型的工作记忆锚点（[working_memory.py](../../apps/runtime-service/src/runtime_service/middlewares/working_memory.py)）**：
  - `WorkingMemoryMiddleware` 通过确定性正则表达式（`WorkingMemoryProfile`）直接从消息中抽取 `original_goal`、`latest_user_intent` 与关键 UUID/实体，**零额外模型调用、零幻觉风险**，已在 `eval_diagnosis`、`platform_assistant`、`eval_copilot` 中落地。
- **辅助功能从主循环剥离（[title_summary.py](../../apps/runtime-service/src/runtime_service/http/title_summary.py) / `suggestions.py`）**：
  - 会话标题生成与下一轮推荐问题被拆分为独立、受 8 秒超时限制的轻量单步 HTTP 端点，不塞进主 Agent 的 ReAct 循环里浪费步数。

### 2.2 固定流程走 Workflow DAG，不放任自由循环
- **显式状态图编排（[workflow_demo/workflow.py](../../apps/runtime-service/src/runtime_service/services/demo/workflow_demo/workflow.py)）**：
  - 对于步骤清晰的审批流与确定性编排场景，直接使用 LangGraph `StateGraph` 明确定义节点与边，结合 `interrupt(...)` 实现确定性断点审批，而不是让模型自己猜下一步。

### 2.3 主从受限协同，严禁平级自由群聊
- **只读子智能体权限覆盖（[researcher.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/subagents/researcher.py)）**：
  - 主助手 `dearflow_agent` 在启用委派时，明确覆盖了框架默认的 `general-purpose` 子智能体角色（源码注释：`Override the implicit general-purpose role; do not leave an unrestricted fallback`）。
  - 子智能体仅被授予只读检索工具子集（`ls`、`read_file`、`glob`、`grep`、`search_web`、`fetch_page`、`github_query`），禁止发文件、执行命令或二次委派，并由 `DelegationConcurrencyMiddleware` 限制并发度（`max_concurrent=3`）及 `ToolCallLimitMiddleware` 限制单 Run 最多 10 次 `task` 委派。

### 2.4 围绕概率模型打好“五大支柱”桩子
- **防失控护栏**：`ExecutionBudgetMiddleware`、`SoftToolCallBudgetMiddleware`、`TimeoutWrapupMiddleware`、`ModelCallTimeoutMiddleware`、`TokenBudgetMiddleware`、`LoopDetectionMiddleware`、`ModelResilienceMiddleware`（流式吐字后严禁重入）。
- **上下文与持久化**：`ResultFilesystemMiddleware`（大输出落盘）、`ToolOutputPruningMiddleware`（虚拟折叠保配对）、`ConversationOffloadingMiddleware`（摘要归档）、`langgraph_runtime_pg` Postgres Checkpointer。
- **权限与沙箱**：服务端强注入 `access_policy`（`review` / `workspace_write` / `full_access`）、`HumanInTheLoopMiddleware`、`docker_policy.py`（`--network=none`、`--cap-drop=ALL`、非 root）与 `Engine.inspect_facts()` 运行前 `docker inspect` 验身。
- **可观测与评估**：Langfuse / MLflow / OTel 三引擎 Fail-Soft 上报、`eval-runner` 混合评分与安全一票否决门禁（`gates.py`）。

---

## 3. 当前项目仍需持续收口的边界（待优化项）

对照理论篇的上线 Checklist，当前项目在后续演进中需重点补齐以下收口动作（详见 `docs/decisions/20261218-*` 系列决策文档）：
1. **生产默认开关对齐**：确保线上环境显式开启 `AGENT_LOOP_DETECTION_ENABLED=1`（目前 `sshmy1` 现场核查尚未配置，处于默认关闭态）与 `AGENT_CONTEXT_MANAGEMENT_ENABLED=1`。
2. **主助手工作记忆补齐**：为长程对话最频繁的 `dearflow_agent` 接入 `WorkingMemoryMiddleware`。
3. **跨请求熔断与输出闭环**：为 `ModelResilienceMiddleware` 补齐跨请求的全局熔断器，为需要结构化输出的业务 Agent 补齐 `ValidationError` 自愈闭环，以及为 `eval-runner` 门禁补齐相对基线成本飙升拦截。
