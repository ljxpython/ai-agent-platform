# 专题 03：上下文防迷失、结构化输出自愈与外部幂等边界收口

> **当前状态：** 已完成（done — 专题 03 本地实现与阶段回归验证全部通过，`691 passed, 2 deselected`；跨服务长会话与多端联动归入专题 05 Final 验收）。
> **关联决策：** [20261218-agent-context-and-checkpointing-audit.md](../../decisions/20261218-agent-context-and-checkpointing-audit.md) · [20261218-agent-guardrails-and-deterministic-control-audit.md](../../decisions/20261218-agent-guardrails-and-deterministic-control-audit.md)
> **验收归属：** 单元测试与历史 Checkpoint 快照兼容验证在本专题完成；跨服务长会话联调归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与架构决策收敛

1. **主助手 `dearflow_agent` 长会话易失忆**：三个专家图已通过 `WorkingMemoryProfile` 复用公共 `WorkingMemoryMiddleware`，但对话最长、文件探索最深的 `dearflow_agent` 尚未接入，历史摘要触发后容易丢失初始任务目标与关键路径实体。
2. **结构化输出缺少统一自愈护栏**：`eval_diagnosis`、`eval_copilot` 等需要返回严格 JSON 契约的图缺乏统一拦截与精简报错自愈闭环，同时需兼容不支持 `strict: true` 的备选模型。
3. **审批与幂等封装的务实评估（防过度设计）**：
   - **审批（Approval）不需要再包新中间件**：LangChain 原生 `HumanInTheLoopMiddleware`（`eval_copilot` / `dearflow_agent` 已使用）与 LangGraph 原生 `interrupt()` + `Command(resume=...)` 已是标准方案，且 [runtime-service-development-standard.md](../../../apps/runtime-service/docs/standards/runtime-service-development-standard.md) 明确禁止自建审批状态机。
   - **幂等（Idempotency）无需和审批绑死**：一般工具恢复由 LangGraph Checkpointer 天然保证不重放；唯一存在风险的是“调用外部花钱/不可逆写接口，且结果返回前进程崩溃、Checkpoint 尚未提交”的 `unknown` 窗口。`dearflow_agent` 已有硬核的 [external_task_storage.py](../../../apps/runtime-service/src/runtime_service/services/dearflow_agent/external_task_storage.py)（`intent -> unknown / succeeded` 事务记录）。因此**取消原混血 `ToolApprovalAndIdempotencyMiddleware` 提案**，改为按需将 `ExternalTaskStorage` 的确定性幂等模式抽为公共工具辅助层（`runtime/external_idempotency.py` 或 `tools/idempotency.py`），仅由真正有不可逆外部副作用的工具显式调用。
4. **缺少 Checkpoint 膨胀早期告警**：若有工具绕过 `ResultFilesystemMiddleware` 将大文本直接写进 State，目前缺少单条序列化体积告警。

---

## 2. 技术方案设计

### 2.1 `dearflow_agent` 接入 `WorkingMemoryMiddleware`（保 Checkpoint 兼容）

1. **定制 Profile**：在 `services/dearflow_agent/working_memory.py` 定义 `DearFlowWorkingMemoryProfile`（提取原始用户目标、最新意图、关键 `/workspace/` 路径与引用 ID），使用独立 `PrivateStateAttr` 字段。
2. **Schema 合并与探测一致**：将 `WorkingMemoryState` 与 `ConversationOffloadingMiddleware.state_schema` 合并为统一 `DearFlowAgentState`（保留 `DeltaChannel` 与父子图隔离属性），并在 `probe_only` 与执行分支同步使用，确保历史缺少 `working_memory` 字段的 PostgreSQL Checkpoint 能够零报错反序列化恢复。

### 2.2 `StructuredOutputGuardMiddleware` 与 `SchemaAdapter`

在 `middlewares/structured_output_guard.py` 实现按需插拔中间件（仅供声明了强结构化输出 Schema 的图挂载，不影响普通自由文本聊天图）：
1. **L1 协议层适配**：对支持原生 Structured Outputs 的模型启用 `strict: true`；对不支持的备选模型通过 `SchemaAdapter` 自动降级为普通 JSON 提取（剥离 Markdown 围栏与前后缀噪声）。
2. **L2/L3 Pydantic v2 校验与精简自愈**：
   - 使用 `model_validate_json` 执行业务/字段校验；
   - 校验失败时**绝不喂整段 Python traceback**，仅提取 `[{loc, msg}]` 精简摘要追加修复轮次（最多 1–2 次，计入 `ExecutionBudget` 与 `TokenBudget`）；仍失败则记录诊断并返回带明确降级标记的兜底结构。

### 2.3 外部不可逆工具幂等辅助收口 & Checkpoint 体积告警

1. **审批沿用原生，幂等轻量化公共化**：
   - 明确文档与组合规范：审批一律使用 `HumanInTheLoopMiddleware` + `runtime/access_policy.py`；
   - 评估将 `dearflow_agent/external_task_storage.py` 中与 `dear_*` 业务解耦的幂等键（`(tenant_id, project_id, thread_id, idem_key)` + `intent/unknown/succeeded`）提炼为公共辅助模式，供未来新增外部付费/写操作工具按需复用（不强迫无副作用工具接入）。
2. **Checkpoint 体积与开关基线观测**：
   - 在 `observability/` 增加单条 Checkpoint 序列化体积超限日志/指标告警（默认门槛如 `512KB`，待确认）；
   - 在 `StartupDiagnostics` / `webapp.py` 启动时记录关键护栏与上下文开关（`AGENT_CONTEXT_MANAGEMENT_ENABLED`、`AGENT_LOOP_DETECTION_ENABLED`、`RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR`）生效状态。

---

## 3. 任务清单

### Task 3.1：为 `dearflow_agent` 接入 `WorkingMemoryMiddleware` 并验证历史恢复兼容
**状态：** 已完成（done）。
**完成标准：** `DearFlowWorkingMemoryProfile` 与合并 `state_schema` 上线；无 `working_memory` 键的历史 Checkpoint 可正常恢复；子图不污染父图工作记忆。
**涉及位置：** `apps/runtime-service/src/runtime_service/services/dearflow_agent/working_memory.py`（新增）、`apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py`、`apps/runtime-service/tests/services/dearflow_agent/test_working_memory.py`（新增）。
- [x] 实现 `DEARFLOW_MEMORY_PROFILE`、`DearFlowWorkingMemoryMiddleware` 与合并 `DearFlowAgentState`（继承 `OffloadingState`，声明 `PrivateStateAttr` `working_memory`）
- [x] 在 `dearflow_agent` `probe_only` 与执行分支主图（primary `tail`）同步装配 `DearFlowWorkingMemoryMiddleware` 与 `state_schema=DearFlowAgentState`，并隔离 `researcher` 子图
- [x] 补充缺省旧 Checkpoint 恢复兼容、摘要后初始目标与 `/workspace/` 路径实体保留、父子图隔离测试（4 passed）

### Task 3.2：实现 `StructuredOutputGuardMiddleware` 与异构 `SchemaAdapter`
**状态：** 已完成（done — 按架构收敛确认：仅挂载至强结构化契约子智能体 `eval_diagnosis/case_auditor`，不挂载至 `dearflow_agent` 等自由文本对话主图）。
**完成标准：** 支持 JSON 围栏/杂文剥离与 Pydantic v2 校验；校验失败仅抽取紧凑 `[{loc, msg}]` 自愈最多 2 次且尊重低预算保护；超限走确定性兜底结构。
**涉及位置：** `apps/runtime-service/src/runtime_service/middlewares/structured_output_guard.py`（新增）、`apps/runtime-service/src/runtime_service/middlewares/__init__.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/schemas.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/subagents.py`、`apps/runtime-service/tests/middlewares/test_structured_output_guard.py`（新增）、`apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`。
- [x] 实现 `SchemaAdapter`、`extract_json_candidate`、`format_validation_errors` 与 `StructuredOutputGuardMiddleware`（同步/异步双链路）
- [x] 在 `eval_diagnosis/schemas.py` 新增 `CaseAuditReportSchema` 与 `build_case_audit_fallback`，并在 `build_case_auditor_subagent` 完成挂载
- [x] 补充 Markdown 围栏提取、坏 JSON 自动自愈、低预算跳过修复与超限兜底全套单测及 `case_auditor` 子智能体端到端测试

### Task 3.3：收口外部工具幂等辅助规范、Checkpoint 体积告警与启动开关审计
**状态：** 已完成（done — 确认 512 KB 阈值仅做后台观测告警，不影响前端 UI 或中断对话；审批与幂等坚持不造混血中间件）。
**完成标准：** 审批规范明确沿用原生 `HumanInTheLoopMiddleware`；外部不可逆写工具复用 `ExternalTaskStorage` 事务模式；512 KB State 体积告警与启动开关审计日志可测可见。
**涉及位置：** `apps/runtime-service/src/runtime_service/middlewares/state_size_alert.py`（新增）、`apps/runtime-service/src/runtime_service/middlewares/__init__.py`、`apps/runtime-service/src/runtime_service/observability/startup.py`、`apps/runtime-service/src/runtime_service/webapp.py`、四大现役主图 `agent.py`、`apps/runtime-service/tests/observability/test_state_size_and_startup_audit.py`（新增）。
- [x] 实现 `StateSizeAlertMiddleware`（默认阈值 `524288` 字节 / `RUNTIME_STATE_SIZE_WARN_BYTES` 可配，fail-soft 仅写 `runtime.checkpoint.size_warning` 后台日志）并接入 `dearflow_agent`、`eval_copilot`、`eval_diagnosis`、`platform_assistant` 主图
- [x] 在 `observability/startup.py` 实现 `collect_guardrail_flags()` 与 `log_guardrail_startup_audit()` 并在 `webapp.py:lifespan` 启动时记录 `runtime.startup.guardrail_audit`
- [x] 审计结论落账：审批一律沿用 `HumanInTheLoopMiddleware` + `interrupt()` + `runtime/access_policy.py`；常规工具由 LangGraph Checkpointer 保障恢复不重放；未来新增外部付费/不可逆写工具统一参考 `services/dearflow_agent/external_task_storage.py` 的 `intent -> unknown -> succeeded` PostgreSQL 幂等事务记录，暂不预建空表与迁移

---

## 4. 阶段验证要求（Phase 3-A Verification）

- `apps/runtime-service/.venv/bin/python -m py_compile`（12 个新增/修改源码模块）：通过（exit code 0）。
- `apps/runtime-service/.venv/bin/pytest -q "apps/runtime-service/tests/services/dearflow_agent/test_working_memory.py"`：`4 passed`。
- `apps/runtime-service/.venv/bin/pytest -q "apps/runtime-service/tests/middlewares/test_structured_output_guard.py" "apps/runtime-service/tests/services/eval_diagnosis"`：`17 passed`。
- 完整阶段回归：`apps/runtime-service/.venv/bin/pytest -q -k "not showcase" "apps/runtime-service/tests/middlewares" "apps/runtime-service/tests/observability" "apps/runtime-service/tests/test_architecture_boundaries.py" "apps/runtime-service/tests/test_r0_baseline.py" "apps/runtime-service/tests/services/reference_agent/test_middleware_order.py" "apps/runtime-service/tests/services/test_execution_budget_composition.py" "apps/runtime-service/tests/services/dearflow_agent/test_agent.py" "apps/runtime-service/tests/services/dearflow_agent/test_working_memory.py" "apps/runtime-service/tests/services/eval_diagnosis" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_platform_assistant.py"` -> **`691 passed, 2 deselected`**（仅按 `not showcase` 排除主分支既有 `LocalWorkspaceBackend.root` 故障）。
- **未覆盖边界**：真实 PostgreSQL Checkpointer 超大序列化 State 日志实机观察与五图全栈联调归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)。
