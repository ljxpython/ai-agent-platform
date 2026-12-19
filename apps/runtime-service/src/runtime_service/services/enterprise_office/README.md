# Enterprise Office Assistant (`enterprise_office_assistant`)

企业智能办公助手服务包：采用 L0（可降级轻量语义路由）→ L1（Flash 结构化评估）→ L2（Pro DAG 并发编排）→ Critic 校验 → 原生 HITL 审批门禁的混合编排架构，覆盖 8 个垂直办公域与平台 LightRAG 图知识库 MCP。

## 模块职责（分阶段推进）

- `agent.py`：唯一业务组合根（`schema-only` 探测、可信委托校验、模型解析、LightRAG MCP 挂载、公共护栏切片装配）。
- `capabilities.py`：声明 8 域读写工具目录，供 `runtime/capabilities.py` 聚合与 `ReadOnlyToolCacheMiddleware` 白名单使用。
- `working_memory.py`：复用 `WorkingMemoryMiddleware`，零模型开销锚定办公实体（员工、项目、任务、审批单、会议、文档、日期）。
- `prompts.py`：系统提示词与状态内摘要提示词。
- 专题 02–04 将在此目录逐步落地 `schemas.py`、`router.py`、`planner.py`、`dag_executor.py`、`critic.py`、`workflow.py`、`mock_store/` 与 `domains/`。
