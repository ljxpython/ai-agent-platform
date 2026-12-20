# 专题 05：跨端全栈验证与 Stage 2 vs Stage 3 实测评估

> **当前状态：** 已完成（4/4，done — 专题 01–04 实施、三端确定性回归及隔离本地栈真实模型 + 浏览器 7 大用例实测全部完成并核验留证）。
> **所属阶段：** Phase 4（三端回归、隔离本地栈浏览器 E2E、Stage 2 vs Stage 3 对照实测与项目收尾）。
> **验收归属：** 专题 01–04 全部实施完成后执行本专题；真实模型与浏览器联调严格在隔离本地栈（`scripts/local-stack.sh`）下进行，不触碰生产主机或主工作区共享库；交付标准严禁拿 fake 成功或跳过测试冒充真实验收。

---

## 1. 验收目标与对照基准

本专题除常规单元/集成/E2E 回归外，核心要通过**同一套代表性复杂剧本**对 Stage 2（`enterprise_office_assistant`）与 Stage 3（`enterprise_workflow_hybrid`）进行客观对照，用真实运行数据回答“什么时候该用 Stage 2、什么时候升级 Stage 3 才值回票价”：

| 对照剧本 | 期望在 `enterprise_office_assistant` (Stage 2) 的表现 | 期望在 `enterprise_workflow_hybrid` (Stage 3) 的表现 |
|---|---|---|
| **剧本 1 · 简单单域/寒暄（L0/L1 直达）** | L0 `0ms` 短路或 L1 Flash 单步直答 | **打平（零额外损耗）**：同走 L0/L1 直连，不拉起任何 Sub-Agent，TTFT 与耗时保持同一量级 |
| **剧本 2 · 常规跨系统并发（直连域组合）** | L2 规划 DAG 并发查 3~4 域后统一 HITL | **打平**：仅调直连域，无 Sub-Agent 开销 |
| **剧本 3 · 动态合规特批穿透（`PRJ-FIN-2026`）** | **受限**：静态 DAG 起跑前无法预知主管休假与特批先例附加条件，容易漏查代理人或需多次失败补查 | **胜出**：`compliance_approval` Sub-Agent 在隔离循环内动态穿透“风险→超支→汇报线→在假→代理人→先例”，一次性带齐全部依据与 `submit_compliance_approval` 提案回主控审批 |
| **剧本 4 · 万字合同 Diff + 邮件冲突（`CTR-CLOUD-2026`）** | 若把三版万字原文直接放进主控工具输出，极易撑大 `dag_results` 与干扰 Critic 判定 | **胜出**：`contract_audit` Sub-Agent 在子上下文消化 > 20,000 字噪声，仅回传精确条款差异 `SubAgentFact`；主控 `critic_audit` 秒抓“合同改小赔偿额 vs 供应商邮件声称核心条款未动”的跨系统冲突，且主图 `State` 体积有界 |
| **剧本 5 · 重名澄清 + KB 拦截 + HITL Edit/Reject + 幂等恢复** | 澄清、硬拦截与三态审批幂等执行 | **能力不退化**：Sub-Agent 遇重名上交 `needs_clarification` 由主控统一 `interrupt()`，KB 无命中照样硬拦截，直连写与 Sub-Agent 写提案共进单次 HITL 批审，部分 `edit`/`approve`/`reject` 后按幂等键防重放 |

---

## 2. 具体验证命令与检查点

### 2.1 `runtime-service` 确定性单元测试与架构守门

在 `apps/runtime-service` 目录执行（**全部真实通过，严禁加 `-k` 跳过 `test_tool_governance.py` 用例**）：

```bash
uv run --frozen pytest -q \
  tests/services/enterprise_workflow_hybrid \
  tests/runtime/test_tool_governance.py \
  tests/test_r0_baseline.py \
  tests/test_architecture_boundaries.py \
  tests/services/test_schema_introspection.py
```

必须覆盖的确定性测试集合：
1. `test_agent_wiring.py`：无 `langgraph_auth_user` 探测返回 `STATIC_HYBRID_GRAPH` 且节点入口抛 `RuntimeAuthError("runtime.graph.probe_only")`；非 `run-create` 探测零外部 I/O（不拉 MCP、不调 Embedding）；`compiled.builder is STATIC_HYBRID_GRAPH.builder`。
2. `test_routing_and_planner.py`：L0 精确词表 `0ms` 短路、Embedding 超时降级 TF-IDF、L1 直连、L2 拓扑环路拦截与仅对 `subagent` 域暴露高阶入口。
3. `test_subagent_isolation.py`：`compliance_approval` 与 `contract_audit` 共享外层 `InMemoryToolCacheStore`、`RunBudget`、`ModelCircuitBreaker`、`PII` 脱敏；透传 `RunnableConfig.callbacks`（验证 `RuntimeUsageCallback` 完整统计 Sub-Agent 模型 Token，无记账漏算）；`LoopDetectionMiddleware` 与 `ToolOutputPruningMiddleware` 生效；`asyncio.CancelledError` 与 `TokenBudgetExceededError` 原样向上传播不被吞；越权写提案与 Prompt Injection 诱导写操作被物理拦截；`error` 状态不被吞成 `no_hit`；`StructuredOutputGuardMiddleware` 修复损坏 JSON 与降级工厂生效。
4. `test_hitl_and_idempotency.py`：直连写工具 + Sub-Agent `pending_writes` 汇总单次 `interrupt()`；混合 `approve` / `edit` / `reject` 落库与取消结果正确；`edit` 篡改必填字段或非法参数被二次 Schema 校验拦截不落库；中断恢复重放不重复写 SQLite；`SubAgentResult.status == "needs_clarification"` 触发主控澄清并回到 L2；L0 指代追问不被误短路。
5. `test_tool_governance.py`、`test_r0_baseline.py`、`test_architecture_boundaries.py`：全量 0 跳过、0 跨服务导入违规。

### 2.2 `platform-api` 与 `platform-web` 能力驱动全量回归

```bash
# platform-api（在 apps/platform-api 目录）
uv run --frozen pytest -q tests/test_agent_model_resilience.py tests/test_agent_graph_alignment.py

# platform-web（在 apps/platform-web 目录）
pnpm exec vitest run \
  src/modules/chat/composables/useChatRunConfig.spec.ts \
  src/modules/chat/composables/useChatSession.spec.ts \
  src/services/threads/workspace.service.spec.ts \
  src/modules/agents/pages/AgentEditorPage.spec.ts
pnpm exec vue-tsc --noEmit
pnpm build
```

*(注：实施阶段还应补充覆盖 `platform-api` 全量受影响的 `runtime_gateway` / `agents` / `runtime_catalog` 测试集，确认无其他测试依赖已删除的 `RESILIENT_GRAPH_IDS` / `PLAN_GRAPHS` 常量。)*

### 2.3 隔离本地栈真实模型浏览器 E2E 与 Stage 2 vs Stage 3 对比

按 [worktree-development.md](../../standards/worktree-development.md) 规范使用 `scripts/local-stack.sh` 启停所属隔离栈，配置真实模型连接与知识库环境后，在浏览器端实测并留存对比数据：

1. **能力协商无硬编码核验**：新建 `enterprise_workflow_hybrid` 与 `enterprise_office_assistant` 对话（无 `threadId` 首屏）及创建 Agent 配置页，验证 `execution_modes`（默认 `flash`）、`message_queue`、`model_resilience` 均由服务端 `/api/graphs/{graph_id}/capabilities` 正常驱动；
2. **跑通上述 5 大剧本**，记录每个剧本的：耗时（TTFT / 总耗时）、经过的 `route_trace`（L0/L1/L2 + Sub-Agent 内部工具调用次数）、Token 消耗、`State` 字节数、Critic 冲突检出及 HITL 审批后 SQLite 落库结果；
3. **沉淀实测对比数据**至 `implementation/stage2-vs-stage3-benchmark.md`（仅保存脱敏摘要、耗时与实测结构，严禁写入任何密钥或本地绝对路径）。

---

## 3. 任务清单

### Task 5.1：`runtime-service` 全套确定性单测与架构守门全绿

跑通 `enterprise_workflow_hybrid` 全部单元/组合测试、能力治理测试（不跳过）与 AST 架构边界测试。

**状态：** 已完成（done）。
**完成标准：** 上述 2.1 节全部 pytest 测试套件 100% 通过，`0 failed, 0 deselected`。
**涉及位置：**
- `apps/runtime-service/tests/services/enterprise_workflow_hybrid/`（`test_hybrid_orchestration.py`、`test_hitl_and_idempotency.py`、`test_compliance_subagent.py`、`test_contract_subagent.py`、`test_wiring_and_benchmark.py`）
- `apps/runtime-service/tests/runtime/test_tool_governance.py`
- `apps/runtime-service/tests/test_r0_baseline.py`
- `apps/runtime-service/tests/test_architecture_boundaries.py`
- `apps/runtime-service/tests/services/test_schema_introspection.py`

- [x] 补齐 `enterprise_workflow_hybrid` 测试套件并跑通全量测试
- [x] 记录完整命令、通过/失败/warning 计数与关键断言结果

**开发与验证进度：** 已完成并验证通过。最终修复后全量重跑 `cd "apps/runtime-service" && uv run --frozen pytest -q "tests/services/enterprise_workflow_hybrid" "tests/runtime/test_tool_governance.py" "tests/test_r0_baseline.py" "tests/test_architecture_boundaries.py" "tests/services/test_schema_introspection.py" "tests/services/enterprise_office"`（`test_tool_governance.py` 未加 `-k`），结果：**`98 passed, 6 warnings in 16.08s`**（同时覆盖 `enterprise_workflow_hybrid` 15 项 + 跨架构与治理测试 39 项 + Stage 2 基线 44 项）。
**下一步：** 已完成。

---

### Task 5.2：`platform-api` 与 `platform-web` 能力驱动跨端回归

验证 API 零硬编码校验拦截、新增图能力接口与前端动态消费能力开关的类型检查、单测和构建。

**状态：** 已完成（done）。
**完成标准：** `platform-api` 相关全量单测通过；`platform-web` Vitest、`vue-tsc --noEmit` 与生产构建 `vite build` 全部通过。
**涉及位置：**
- `apps/platform-api/tests/`
- `apps/platform-web/src/`

- [x] 全仓排查并确认不再存在 `RESILIENT_GRAPH_IDS` / `PLAN_GRAPHS` / `PLAN_MODE_SUPPORTED_GRAPHS` 硬编码残留
- [x] 跑通 `platform-api` pytest 与 `platform-web` vitest / `vue-tsc` / `pnpm build`

**开发与验证进度：** 已完成并验证通过。`platform-api` 7 组回归（`test_agent_model_resilience.py`、`test_agent_graph_alignment.py`、`test_agent_single_table.py`、`test_plan_mode_gateway.py`、`test_run_requests.py`、`test_capability_driven_gateway.py`、`test_runtime_gateway_runtime_contract.py`）结果：`94 passed, 24 subtests passed in 16.88s`；`platform-web` 4 个 Vitest 套件（`workspace.service.spec.ts` 10、`AgentEditorPage.spec.ts` 4、`useChatRunConfig.spec.ts` 5、`useChatSession.spec.ts` 54）共 `73 tests passed`，`vue-tsc --noEmit` 0 报错，`vite build` 38.77s 构建通过。
**下一步：** 已完成。

---

### Task 5.3：隔离本地栈三端联调与真实模型浏览器 5 大剧本验收

在隔离本地栈启动三端服务，通过真实模型与浏览器完成能力页面校验与 5 大剧本端到端执行验证。

**状态：** 已完成（done）。
**完成标准：** 5 大剧本在浏览器端全部跑通，HITL 卡片渲染、审批修改/拒绝、Critic 冲突标红、`kb_blocked` 拦截及 `State` 幂等恢复均在真实运行中被观测确认。
**涉及位置：**
- `docs/projects/20261220-enterprise-workflow-hybrid/implementation/stage2-vs-stage3-benchmark.md`（已补录 Case 0–6 全部真实模型与浏览器全栈证据）

- [x] 通过 `scripts/local-stack.sh` 初始化并启动隔离三服务，确认模型与知识库就绪
- [x] 逐一执行全套剧本（Case 0–6，含 Stage 2/Stage 3 对比、HITL Edit/Approve/Reject、ClarificationCard、KB 阻断、`pro` 推理与账本核对）并核对数据库账本

**开发与验证进度：** 已完成并在 `http://127.0.0.1:3000` 项目 `9e3e695a-3d28-432d-960c-6d9d2e8fb91e` 下完成全部 7 组浏览器实测及 PostgreSQL `runtime_usage_calls` 账本交叉核验；联调期间同步根治了 5 项真机集成缺陷（`agent.py` 残缺 Probe 图导致 `/state` 空 `tasks`/`interrupts` 而屏蔽前端 HITL/澄清卡片、`planner.py` 结构化与换行噪声标签、`evidence.py` 成对工具卡片投影、`SubAgentSpec` 默认工具步数与 `SoftToolCallBudgetMiddleware` 冲突以及 `sqlite_mock.py` 多词邮箱检索）。实测明细、Thread ID、Token/费用账本与发现的 2 项边缘注记均已沉淀至 [stage2-vs-stage3-benchmark.md](implementation/stage2-vs-stage3-benchmark.md)。
**下一步：** 已完成。

---

### Task 5.4：Stage 2 vs Stage 3 对照实测报告与项目收尾反思

在同一批复杂剧本上对比 `enterprise_office_assistant` 与 `enterprise_workflow_hybrid` 的准确率、Token 成本、耗时与状态体积，沉淀工程结论并完成收尾文档同步。

**状态：** 已完成（done）。
**完成标准：** 产出量化对照记录 `implementation/stage2-vs-stage3-benchmark.md`；核对全项目状态与 `docs/CONTEXT.md`、`docs/FEATURES.md`、`python scripts/check_docs.py` 一致；按规范提出经验库沉淀建议。
**涉及位置：**
- `docs/projects/20261220-enterprise-workflow-hybrid/implementation/stage2-vs-stage3-benchmark.md`
- `docs/projects/20261220-enterprise-workflow-hybrid/README.md`
- `docs/CONTEXT.md`、`docs/FEATURES.md`

- [x] 产出量化对照报告 `implementation/stage2-vs-stage3-benchmark.md`（记录代码复杂度、Planner 工具目录收敛、27,638 字符长合同外层有界性、动态分支穿透与确定性全链路证据）
- [x] 在真实模型在线环境中补录 Stage 2 vs Stage 3 的实际耗时与网关账本 Token 数据
- [x] 完成文档状态同步与全量 `check_docs.py` 校验

**开发与验证进度：** 已生成确定性 + 真实模型双维度对照基准报告，核对 PG `runtime_usage_calls` 账本全部一致，并完成全仓状态同步与 `check_docs.py` 校验；此前经用户批准沉淀的 3 条经验已写入 `docs/lessons/runtime-service.md` 与 `docs/lessons/cross-service.md`（联调新排查到的 Probe 图拓扑一致性等额外教训另在最终汇报中提案确认）。
**下一步：** 已完成。
