# 企业工作流混合编排助手（`enterprise_workflow_hybrid` · Stage 3 演进样板与能力治理）

> **当前状态：** 已完成（专题 01–05、三端 Capability-Driven 零硬编码改造、确定性测试与隔离本地栈真实模型 + 浏览器 7 大用例实测全部完成并核验留证；本地联调范围，未触发 Git 提交或生产部署）。
> **改动级别：** 链路改动（涉及 `runtime-service` 能力目录扩充与新正式图 `enterprise_workflow_hybrid`、`platform-api` 移除硬编码白名单转为 Capabilities 驱动并暴露图级能力端点、`platform-web` 消费服务端 Capabilities 消除前端硬编码、以及 `apps/runtime-service/docs/standards/` 方法论升级；不改动 `platform-api` 数据库表结构，不跨导入 `enterprise_office` 代码）。

---

## 1. 业务背景与完整执行过程

仓库此前交付了 [enterprise_office_assistant](../20261219-enterprise-office-assistant/README.md)，证明了 [multi-agent-orchestrator-vs-subagent-architecture.md](../../knowledge/multi-agent-orchestrator-vs-subagent-architecture.md) 中的 **Stage 2（L0/L1/L2 + 静态编译 `StateGraph` + 拓扑并发 DAG + 后置 Critic + 统一 HITL）** 架构在高频多域场景下的稳定性与低延迟优势。但随着企业业务复杂度继续上升，两类典型痛点会让纯 Stage 2 静态 DAG 撞墙：

1. **域内强动态条件分支**：例如高风险项目变更或特批申请，必须先查项目风险等级，再视超支比例查汇报线、若上级休假则再查代理人矩阵和历史特批先例才能确定最终 DOA 审批链。下一步调什么强依赖上一步返回结果，起跑前无法在 L2 静态一次性画全 DAG。
2. **域内长上下文噪声**：例如多版本合同或方案比对，需要连续检索目录、拉取长文 Diff 并逐条核对法务禁忌条款，产生数万字中间过程噪声；若全部塞入主控 DAG 上下文，会直接稀释主控推理与 Critic 冲突校验质量。

与此同时，跨三端新增一个正式图时暴露出“散弹枪式硬编码”问题（`runtime-service`、`platform-api`、`platform-web` 共 6+ 处硬编码白名单且已出现 `execution_modes` 和 `tool_catalog()` 漂移），且 `apps/runtime-service/docs/standards/` 存在文档过载、缺混合架构范式与缺跨端接线清单等摩擦点。

本项目旨在一次完成三件事：
1. **根治跨服务能力硬编码与配置漂移（方案 2B，不保留旧硬编码兜底）**，建立由 `runtime-service` 单一事实源驱动的 Capability-Driven 注册机制；
2. **构建 Stage 3 混合编排正式图 `enterprise_workflow_hybrid`**（自包含实现，不跨导入 `enterprise_office`），在同一张外层静态 `StateGraph` 中实现“简单确定性域直连工具 + 复杂域下沉为只读有界 Sub-Agent”；
3. **升级 `apps/runtime-service/docs/standards/` 开发方法论**，使后续新 Agent 开发能够直接按规范、零硬编码、低摩擦落地。

### 完整业务执行过程（端到端视角）

1. **接入与能力协商**：用户打开 `platform-web` 新建对话或切换 Agent 时，前端先通过 `platform-api` 透明拉取 `enterprise_workflow_hybrid` 的服务端 `capabilities`（`execution_modes`、`default_execution_mode`、`message_queue`、`model_resilience`、`plan_mode` 等），无需任何前端图名硬编码即可展示模式开关与队列入口。
2. **级联分诊（L0 → L1 → L2）**：简单问候或单域确定性查询（如查员工、查会议、查指标）由 L0 语义/精确词表或 L1 Flash 秒级直达，零 Sub-Agent 开销；跨系统复合任务升级至 L2 Pro Planner 输出 `ExecutionPlan` DAG。
3. **混合并发调度（Direct Tools + Read-Only Sub-Agents）**：
   - `hr_admin`、`meeting`、`email`、`data` 与平台 `knowledge`（LightRAG MCP）继续作为直连工具，零额外 LLM 损耗并发执行；
   - `compliance_approval`（9 工具动态分支）与 `contract_audit`（7 工具长文 Diff 噪声消化）作为 `execution_mode="subagent"` 域，在隔离上下文内运行有界只读 `create_agent` 循环，由 `StructuredOutputGuardMiddleware` 强制收敛为 `SubAgentResult`（含 `summary`、`facts`、`sources`、`pending_writes`），**绝不直接写库，也不在子图内弹 `interrupt()`**。
4. **主控 Critic 核验与统一 HITL 幂等落库**：外层 `critic_audit` 基于结构化 `facts` 交叉对比直连域与 Sub-Agent 域的事实冲突、拦截无制度依据的编造并触发必要的重名/缺参澄清；所有来自直连域与 Sub-Agent 的写操作提案统一汇总至单次原生 `interrupt()` 审批面板，批准或修改参数后按 `State` 持久化的幂等键落库。
5. **Stage 2 vs Stage 3 实测对照**：通过相同复杂剧本对比 `enterprise_office_assistant` 与 `enterprise_workflow_hybrid`，给出可量化的架构演进实证。

---

## 2. 核心设计约束与不做项

1. **严格自包含，禁止 `services/` 跨目录导入**：`services/enterprise_workflow_hybrid/` 不导入 `services/enterprise_office/` 的任何模块，通过 `tests/test_architecture_boundaries.py` AST 校验；通用运行时能力只复用既有 `runtime/` 与 `middlewares/` 原语（`StaticRunDepsStore`、`ResilientModelCaller`、`SchemaAdapter`、`StructuredOutputGuardMiddleware`、`InMemoryToolCacheStore`、`extract_working_memory`、`inject_turn_context`、`measure_state_bytes`、`load_mcp_tools` 等），**不为本次样板强行在公共层再造万能 DAG 引擎**。
2. **可插拔生产级仓储端口（Domain Backend Protocol）**：垂直域工具不直接在工具体里硬编码 SQLite 连接，而是面向 `backends/protocol.py` 定义的业务仓储协议编程；默认装配线程隔离 `SqliteMockBackend`，实际生产落地时只需注入真实 ERP/OA/HR 适配器即可零改动复用整套编排、Sub-Agent、Critic、HITL 与幂等框架。
3. **能力驱动 2B 根治，不做兼容保留**：彻底移除 `platform-api` 的 `RESILIENT_GRAPH_IDS`、`PLAN_GRAPHS`、队列/同步持久硬编码集合、`dearflow_agent` 特判及 `EVALUABLE_GRAPHS` 孤立硬编码，彻底移除 `platform-web` 的 `PLAN_MODE_SUPPORTED_GRAPHS`、`supportsQueue`、默认模式与 `showExecutionMode` 图名白名单（同时清理历史残留 `"dear_agent"`）。
4. **Sub-Agent 生产级五条铁律**：
   - **只读不写、无内部弹窗**：Sub-Agent 仅拥有只读工具集，写操作必须封装成 `ProposedWriteAction` 上交 `pending_writes`，由外层唯一 `hitl_gate` 集中审批与二次强校验后按幂等键落库；
   - **计费与链路透传**：Sub-Agent 调用必须透传脱敏 `RunnableConfig`（含 `callbacks`、`metadata`、`tags`），确保 `RuntimeUsageCallback`（Token 与 USD 网关账本）、Langfuse/MLflow 父子 Span 完整记账，且 `CancelledError` / `TokenBudgetExceededError` 必须原样传播；
   - **上下文防爆与死循环防御**：Sub-Agent 独立挂载 `LoopDetectionMiddleware`、`ToolOutputPruningMiddleware`、步数/工具预算与受 `RunBudget` 钳位的超时熔断；
   - **非可信数据防注入**：外部文档与邮件正文作为 `<untrusted_external_content>` 隔离处理，写动作受到工具白名单 + Pydantic Schema 强校验 + 不可篡改租户/项目绑定 + HITL 人工确认四重物理保护；
   - **严禁平级多 Agent 自由群聊**。
5. **不做项**：不修改 `platform-api` PostgreSQL 表结构与迁移；不改造现有 `enterprise_office` 业务代码（保留其作为纯粹 Stage 2 对照基线）；不触发 Git 提交、推送或生产环境 `sshmy1`/`sshmy2` 部署（本地隔离栈验证通过后由用户人工决定后续交付）。

---

## 3. 专题导航（多专题模板）

| 专题文档 | 核心范围 | 当前状态 | 依赖关系 |
|---|---|---|---|
| [01-capability-driven-registry-and-drift-fix.md](01-capability-driven-registry-and-drift-fix.md) | 跨服务 Capabilities 单一事实源改造（2B 根治）：`runtime/capabilities.py` 补全与 `tool_catalog()` 自动对齐、`platform-api` 清除全量硬编码并暴露图能力接口、`platform-web` 动态消费能力声明、注册 `enterprise_workflow_hybrid` 图骨架 | 已完成（4/4，done） | 全项目底座起点，已通过三端单测与守门校验 |
| [02-hybrid-orchestrator-core-and-subagent-contract.md](02-hybrid-orchestrator-core-and-subagent-contract.md) | `enterprise_workflow_hybrid` 静态单次编译混合内核：拆分式节点模块（每节点 `<= 40` 行）、`SubAgentResult` 契约、L0/L1/L2 路由、直连+Sub-Agent 混合 `dag_executor`、主控 `Critic` 与统一 `HITL` 幂等门禁 | 已完成（4/4，done） | 依赖专题 01 骨架；已通过内核单测与假模型组合回归 |
| [03-complex-subagent-domains-and-fixtures.md](03-complex-subagent-domains-and-fixtures.md) | 线程隔离 Mock SQLite 业务库 + 5 个直连域（含 LightRAG MCP 懒加载）+ 2 个高复杂只读 Sub-Agent 域（`compliance_approval` 9 工具动态分支穿透、`contract_audit` 7 工具长文 Diff 噪声消化） | 已完成（4/4，done） | 依赖专题 02 契约与执行器；已通过域单测与 Sub-Agent 预算/防注入测试 |
| [04-runtime-standards-and-methodology-upgrade.md](04-runtime-standards-and-methodology-upgrade.md) | 治理 `apps/runtime-service/docs/standards/` 4 个摩擦点：瘦身开发规范、新增「档位 B+ 混合 DAG + 只读 Sub-Agent」范式、补齐 Capability-Driven 零硬编码接入清单与双形态共享护栏接法、同步 `FEATURES.md` 与 `check_docs.py` | 已完成（4/4，done） | 文档与实际源码已核对对齐，`check_docs.py` 退出码 0 |
| [05-e2e-verification-and-stage2-vs-stage3-eval.md](05-e2e-verification-and-stage2-vs-stage3-eval.md) | 三端跨服务回归、隔离本地栈（`local-stack.sh`）真实浏览器全链路 E2E 验收、Stage 2（`enterprise_office_assistant`）vs Stage 3（`enterprise_workflow_hybrid`）复杂剧本对照实测与项目收尾 | 已完成（4/4，done） | 全量回归（`98 passed` / `94 passed` / `73 passed`）与真实模型 + 浏览器 7 用例实测及账本核对均已完成（见 [benchmark](implementation/stage2-vs-stage3-benchmark.md)） |

---

## 4. 下一步

1. 当前批准开发与本地全栈验证范围已全部完成；决定是否保留本地运行栈及是否执行 Git 提交/生产部署；
2. 审核新增经验库沉淀提案（见专题 05 收尾总结：`Probe` 静态图须保留完整节点拓扑以确保 `/state` 正确重建中断、内部结构化节点加 `nostream` 标签与 `SoftToolCallBudgetMiddleware` 步数避让结构化 Sub-Agent、`pro` 外层合成 `AIMessage` 持久化 `reasoning_content` 等可选优化）。
