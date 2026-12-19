# 企业智能办公助手（多 Agent 协同编排样板）

> **当前状态：** 已完成（done · 本地跨服务全栈联调验收范围；专题 01–05 全部完成，`runtime-service` 回归 `80 passed`，真实 Ollama `office-bge-m3` + 远端 LightRAG 6 份制度图库 + 三端真实浏览器 5 大剧本闭环已验证；外部 `sshmy2` 热修提交与生产部署待用户确认）。
> **改动级别：** 链路改动（涉及 `runtime-service` 新增正式生产图 `enterprise_office_assistant`、`platform-api` 模型容灾与网关队列白名单对齐、`platform-web` 聊天队列白名单对齐；不涉及 `platform-api` PostgreSQL 主库结构变更，不新建 `eval-runner` 评测集）。

---

## 1. 业务背景与完整执行过程

当前平台已经具备企业级运行时护栏（预算、死循环检测、模型熔断、工具超时、只读缓存、结构化输出守卫、State 体积观测）、三层记忆、LightRAG 图知识库 MCP 与全链路 Trace 观测，但缺少一个**端到端展现“多域办公协同 + 分诊路由 + 并发编排 + 反思校验 + 人工审批”**的正式生产级样板 Agent，用于对外证明平台框架能够支撑真实复杂办公场景。

在真实企业办公场景中，用户提出复合任务（例如：*“整理上周 Q4 项目的复盘会议纪要，核对进度台账里滞后的任务，按公司制度看是否需要发起项目变更审批，并给相关负责人起草提醒邮件”*）时，完整业务过程如下：

1. **统一接入与权限/记忆注入**：用户在 `platform-web` 选中「企业智能办公助手」发起对话；`platform-api` 注入经过服务端校验的租户/项目权限与 `access_policy`，`WorkingMemoryMiddleware` 锚定初始目标。
2. **级联分诊（L0 → L1 → L2）**：高频短句（如查年假余量）经 L0 可降级语义路由或 L1 Flash 单域秒级直达；跨系统复合任务自动升级到 L2 Pro Planner，直接生成带 `depends_on` 的有向无环图 `ExecutionPlan`（不使用交互式 `PlanMode`）。
3. **拓扑并发查数与 LightRAG 图知识库联动**：DAG 执行器对无依赖只读节点使用 `asyncio.gather` 并发调度各垂直域工具；涉及企业规章制度的 `knowledge` 域直接复用平台现有的 **LightRAG 图知识库 MCP（`mcp_query_project_knowledge` 支持 `mix`/`naive` 分级检索 + `mcp_query_knowledge_graph` 实体关系子图探索）**，不在 Agent 运行时内部重造图数据库。
4. **Critic 校验与低置信度三级保护**：
   - **A（信息不足）**：如重名员工消歧或审批字段缺失，触发澄清 `interrupt()` 引导用户补充；
   - **B（空证据拦截与冲突标注）**：要求制度依据但 LightRAG 返回 `no_hit`、检索报错或未绑定知识库时，代码层硬拦截禁止幻觉；发现会议纪要口头口径与项目台账状态矛盾时，显式标红双方出处；
   - **C（敏感写操作审批）**：所有变更台账、提交审批、发送邮件动作汇总至原生 `interrupt()` HITL 审批面板，用户批准或修改参数后按 `(thread_id, idempotency_key)` 幂等写入线程隔离的 Mock SQLite 业务库。
5. **观测与复用验证**：全过程可在平台 Trace 瀑布流与 Token 账单中复核；Phase 2 横向扩入 `document` 与 `data` 两域，验证新增垂直域无需改动核心调度逻辑。

---

## 2. 方案核心边界与跨仓库职责划分

1. **复用已有基础设施，不重复造轮子**：
   - 知识域（`knowledge`）直接对接平台既有 `load_mcp_tools(..., target_servers=("knowledge",))` → `mcp_query_project_knowledge` 与 `mcp_query_knowledge_graph`（LightRAG 图知识库），并准备 6 份交叉引用的复杂企业制度文档供上传至平台「知识中台」；
   - 运行时护栏直接复用 `middlewares/presets.py`、`ToolTimeoutMiddleware`、`ReadOnlyToolCacheMiddleware`、`StructuredOutputGuardMiddleware`、`WorkingMemoryMiddleware`、`StateSizeAlertMiddleware`；
   - 人工审批直接复用 LangGraph 原生 `interrupt()` 与平台已有 HITL 恢复格式。
2. **双仓职责清晰隔离（顺手排除既查出的全部隐患）**：
   - **`LightRAG` 外部仓库独立修改并发布**：`mode` 枚举与参数描述、`document_ids` 过滤前置/扩池修正、停止将 `aquery_data` 异常伪装为 `no_hit`、`mcp_query_knowledge_graph` 参数上限 clamp、消除 `_get_current_scope()` 默退默认项目的隐患；
   - **本仓（`ai-agent-platform`）修改**：放行 `mcp_query_knowledge_graph`（含输出裁剪保护）、清理旧 `:8000/mcp` 默认兜底隐患、显式纳入只读工具缓存并屏蔽 `history_messages` 对缓存的污染、同步更新过时的 `project-knowledge-mcp.md`。
3. **不强行提升单图编排代码进 `middlewares/`**：L0/L1/L2 路由、DAG 拓扑执行与 Critic 节点属于图控制流且仅服务本图，统一落在 `services/enterprise_office/`。
4. **不做项与轻量 Embedding 约定**：不启用交互式 `PlanModeMiddleware`（`plan_task`）、不新建配套 `eval-runner` 评测集、不搭建独立向量数据库；L0 采用**独立轻量本地 Embedding 服务（推荐 `BAAI/bge-small-zh-v1.5` ONNX INT8 或 Ollama 暴露 `/v1/embeddings`，零依赖污染 `runtime-service`）**，未启动或超时时自动降级本地 Bigram TF-IDF。

---

## 3. 专题导航（多专题模板）

| 专题文档 | 核心范围 | 当前状态 | 依赖关系 |
|---|---|---|---|
| [01-platform-alignment-and-graph-shell.md](01-platform-alignment-and-graph-shell.md) | 跨服务一等公民注册（`runtime-service` + `platform-api` + `platform-web`）、本仓知识 MCP 隐患排除与规范同步、`agent.py` 组合根装配 | 已完成（done · 4/4） | Phase 0 起点，已通过三端单测与 AST 守门 |
| [02-routing-dag-and-critic-orchestration.md](02-routing-dag-and-critic-orchestration.md) | `StateGraph` 编排内核：L0 本地轻量 Embedding 可降级路由、L1 Flash、L2 Pro DAG、并发执行器、Critic 护栏与 HITL 审批契约 | 已完成（done · 4/4） | 依赖专题 01 骨架；已通过 `60 passed` 定向回归 |
| [03-mock-store-and-core-domains.md](03-mock-store-and-core-domains.md) | 线程隔离 Mock SQLite 引擎 + 6 份复杂企业制度套件 + 6 大核心联动域（`hr_admin` / `knowledge`(LightRAG MCP) / `meeting` / `project` / `approval` / `email`） | 已完成（done · 4/4） | Phase 1 核心，依赖专题 01/02；已通过 `72 passed` 定向回归 |
| [04-domain-extension-document-and-data.md](04-domain-extension-document-and-data.md) | Phase 2 横向扩展剩余 2 域（`document` / `data`），验证零改调度内核的扩展性 | 已完成（done · 2/2） | 依赖专题 03 闭环；已通过 `77 passed` 全 8 域协同回归 |
| [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md) | Phase 3 `LightRAG` 侧修复清单对照、本地轻量 Embedding 部署、6 份制度上传与三服务真机联调 Final 验收 | 已完成（done · 本地全栈范围，1/1） | 依赖专题 01–04 全部完成及 LightRAG 网关发版 |
| [06-static-graph-and-mcp-optimization.md](06-static-graph-and-mcp-optimization.md) | 内核 `StateGraph` 单次静态编译、幂等键状态化、优化 A（MCP 懒加载）与优化 B（`tools/mcp.py` 短 TTL 契约缓存） | 已完成（done · 本地范围，5/5） | 承接基线 `8b1f814c`，聚焦 `runtime-service` 启动与握手延迟治理 |
| [manual-acceptance.md](manual-acceptance.md) | 本次全部开发资产清单、7 组真实对话验收 Case、操作步骤与逐项预期勾选表 | 验收手册（供人工逐条验收） | 汇总专题 01–05，可直接对照浏览器端实测 |

> 注：早期单篇模板草稿 [plan.md](plan.md)、[tasks.md](tasks.md)、[verification.md](verification.md) 已标注废弃并迁移至上述 `01`–`05` 专题，后续不再维护两套进度。

---

## 4. 下一步

1. 专题 01–05 与外部 `LightRAG` 两笔修复（`747a607`、`4ce997e`）均已收口；请对照 [逐项人工验收清单](manual-acceptance.md) 在 `http://127.0.0.1:3000` 逐条验收，全部认可后再指令推进代码提交或生产部署。
