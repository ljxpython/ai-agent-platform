# Stage 2（`enterprise_office_assistant`）vs Stage 3（`enterprise_workflow_hybrid`）实测对照基线报告

> **采集范围说明：** 本报告同时包含确定性隔离环境基线与隔离本地栈（`scripts/local-stack.sh`）真实大模型（`deepseek-v4.1-flash` + 浏览器全链路交互）端到端实测数据，后端数据均经 `runtime_usage_calls` 与 `runs` 表核对确认。

---

## 1. 架构与工程粒度量化对照

| 维度 | Stage 2（`enterprise_office_assistant`） | Stage 3（`enterprise_workflow_hybrid`） | 实测结论 |
|---|---|---|---|
| **主编排文件行数** | `workflow.py`: **1,126** 行（单体） | `workflow.py`: **113** 行 + `nodes.py`: **233** 行（拆为 12 个职责单一模块） | 根治千行巨石；可独立单测路由/规划/子代理/HITL/证据投影 |
| **单节点函数上限** | 巨石节点含嵌套解析逻辑 | 全部 9 节点最大行数 **30** 行（严格 `<= 40` 行规范） | 符合 `runtime-service-development-standard.md` 粒度红线 |
| **顶层 L2 Planner 暴露工具数** | **18** 个注册工具 | 仅 **16** 个顶层可见入口（含 4 个 MCP 入口），描述长度 **1,584** 字符 | `compliance_approval`（9 只读工具）与 `contract_audit`（7 只读工具）共 **16** 个内部工具完全隐藏在 2 个入口后面，不污染 L2 Planner |
| **仓储可插拔性** | 工具函数直接打开 SQLite 连接 | 全域面向 `backends/protocol.py:DomainBackend` Protocol 编程，默认 `SqliteMockBackend` | 业务上线只需替换 `DomainBackend` 适配器，编排/HITL/Critic 零改动复用 |
| **跨端能力声明** | 存在前端 `execution_modes` 硬编码与 `"dear_agent"` 残留 | `runtime/capabilities.py` 单一事实源；三端零硬编码，通过 `GET /api/graphs/{graph_id}/capabilities` 协商 | `tool_catalog()` 覆盖全部 9 个 `langgraph.json` 生产图，消除 `eval_copilot`/`eval_diagnosis` 漏图漂移 |

---

## 2. 5 大代表性剧本对照结果（确定性全流程实测）

| 剧本 | Stage 2 表现 | Stage 3 实测结果与观测证据 |
|---|---|---|
| **剧本 1 · 简单寒暄（L0 直达）** | L0 `0ms` 短路 | **打平（零额外损耗）**：`try_l0_route("你好")` 直接命中返回，不拉起任何 Sub-Agent；同时 `"继续查上面那个合同"` 等指代追问准确穿透至 L1/L2 |
| **剧本 2 · 直连域并发与缓存** | 多域直连并发读 + HITL | **打平（共享缓存更优）**：同 Wave 并发直连读取 `search_emails` 后，二次读取命中共享 `InMemoryToolCacheStore`（`cache_hit=True`，后端 SQLite 调用保持 1 次） |
| **剧本 3 · 动态合规穿透（`PRJ-FIN-2026`）** | 静态起跑前无法预知 `EMP-DIR-01` 休假，易漏代理人或需多轮补查 | **Stage 3 胜出**：`compliance_approval` Sub-Agent 在隔离循环中顺序穿透 `inspect_project_risk_profile` → `compute_budget_variance(+22%)` → `check_employee_leave_status(EMP-DIR-01 在假)` → `lookup_doa_delegate(EMP-VP-02 陈静)` → `search_special_waiver_precedents(PREC-2026-08)` → `validate_compliance_draft`（6 步只读探测），库表直接写入保持 **0**，最终交回带 `submit_compliance_approval` 提案的精确 `SubAgentResult` |
| **剧本 4 · 万字合同 Diff + 邮件冲突（`CTR-CLOUD-2026`）** | 若直出三版合同正文将携带大段冗余文本 | **Stage 3 胜出**：Seed 夹具三版合同合计 **27,638** 字符；`contract_audit` Sub-Agent 内部完成对比并返回后，外层 `dag_results` 序列化体积压控在 **< 10,000** 字符，UI `ToolMessage` 投影 **< 12,000** 字符；主控 `critic_audit` 根据 `SubAgentFact`（第 7.3 条 `200万 -> 20万` `LAW-RED-04`、第 8.1 条单方转包 `LAW-RED-09`）与 `email` 域“核心条款未动”声明秒抓 `cross_system_fact_mismatch` 冲突 |
| **剧本 5 · 重名澄清 / KB 阻断 / 防注入 / 批量 HITL** | 支持澄清、KB 四态拦截与 HITL | **能力完整且守卫加固**：<br>1. 重名 `"张伟"` 返回 `needs_clarification` 与 2 候选工号供外层统一 `interrupt()`；<br>2. `require_kb_grounding=True` 且 `knowledge` 未绑定时触发 `status="kb_blocked"` 拦截；<br>3. 合同第 9.9 条对抗性 Prompt Injection 经过 `<untrusted_external_content>` + `[已过滤可疑指令]` 消毒，且 Sub-Agent 夹带的越权 `send_email` 提案在 `validate_pending_writes` 被物理拦截；<br>4. 单次批量 HITL 混合执行 `approve`/`edit`/`reject`，编辑 stage 拦截利益回避冲突（`applicant == approver -> validation_error`），重启重放幂等跳过（`skipped_idempotent`） |

---

## 3. 已验证确定性测试与构建清单

- **`runtime-service` 全量专项与跨架构守门**：
  `uv run --frozen pytest -q tests/services/enterprise_workflow_hybrid tests/runtime/test_tool_governance.py tests/test_r0_baseline.py tests/test_architecture_boundaries.py tests/services/test_schema_introspection.py` → **54 passed, 6 warnings**（含 `test_tool_governance.py` 0 跳过）。
- **Stage 2 基线零回归确认**：
  `uv run --frozen pytest -q tests/services/enterprise_office` → **44 passed, 5 warnings**。
- **`platform-api` 能力驱动与网关单测**：
  `uv run --frozen pytest -q tests/test_agent_model_resilience.py tests/test_agent_graph_alignment.py tests/test_agent_single_table.py tests/test_plan_mode_gateway.py tests/test_run_requests.py tests/test_capability_driven_gateway.py tests/test_runtime_gateway_runtime_contract.py` → **94 passed, 24 subtests passed**。
- **`platform-web` Vitest + Typecheck + 生产构建**：
  `pnpm exec vitest run src/modules/chat/composables/useChatRunConfig.spec.ts src/modules/chat/composables/useChatSession.spec.ts src/services/threads/workspace.service.spec.ts src/modules/agents/pages/AgentEditorPage.spec.ts` → **4 files, 73 tests passed**；`vue-tsc --noEmit` 0 报错；`pnpm build` (`vite build`) 38.77s 构建通过。
- **全仓文档校验**：
  `python3 scripts/check_docs.py` → **Documentation checks passed.**。

---

## 4. 隔离本地栈真实大模型与浏览器端到端实测数据（2026-12-20）

以下数据均在本地隔离栈（Web `3000` / Platform API `2142` / Runtime API `8123` + Worker，绑定模型 `deepseek-v4.1-flash`）通过浏览器端实际对话采集，并从 `runtime_usage_calls` 与 `runs` 表核对验证。

### 4.1 阶段 2 vs 阶段 3 复杂剧本实机对照（Case 2 · `PRJ-FIN-2026` · `flash`）

| 指标 | Stage 2（`enterprise_office_assistant`） | Stage 3（`enterprise_workflow_hybrid`） |
|---|---|---|
| Thread / Run ID（截断） | `b20c5ae6` / `f990b659` | `fa76c2e7` / `c065e61f`（中断前）+ `ac3ced1a`（审批恢复） |
| 总耗时 | **26.00s** | **94.86s** + **20.11s**（其中 `compliance_approval` Sub-Agent 内部执行 81.07s） |
| 模型调用次数（主 / 子） | 2（sub=0） | 8（主 2 + 子 **6**）+ 恢复 1 |
| Total Tokens / USD 成本 | **5,040** / **\$0.0120** | **128,804**（`123,777 + 5,027`） / **\$0.2878**（`\$0.2744 + \$0.0134`） |
| 关键业务结果 | 未穿透 `EMP-DIR-01` 休假代理至 `EMP-VP-02`，未关联先例 `PREC-2026-08`，0 次 HITL 写提案 | 精准穿透汇报线、休假代理链 `EMP-DIR-01 -> EMP-VP-02`、法务会签 `EMP-LEGAL-01`、阻塞项 `BLK-2026-03` 与先例 `PREC-2026-08`，触发单次 HITL 批审并提交 `APP-87480E2A`（`Page.reload` 幂等 0 重复） |

> 注：Stage 3 首轮实测时 `register_risk_mitigation_plan` 因 Sub-Agent 缺少显式必填字段提示触发参数校验失败；在 `domains/compliance_approval.py` 补全必填字段说明后，后续 Case 6 复测实现 `submit_compliance_approval`（`APP-FBB60B5A`）与 `register_risk_mitigation_plan`（`MIT-0DFF5237`）双项落库成功。

### 4.2 全场景真实运行账本明细（Case 0 – Case 6）

| 用例编号 | 验证场景与核心断言 | Thread / Run（截断） | 调用数（主/子） | Tokens（In / Out / Reason / Cache） | 账本成本（USD） | 实测结论与关键现象 |
|---|---|---|---|---|---|---|
| **Case 0** | Agent 编辑页 & 新建会话 Capability 协商（默认 `flash`、无 `plan_mode`） | — | — | — | — | 通过：三端无硬编码，开关全部来自 `/api/graphs/{graph_id}/capabilities` |
| **Case 1-A** | `"你好"` L0 精准短路 | `dd247d89` / `8eaa81e5` | 0 / 0 | 0 | **\$0.0000** | 通过：`6.39s`（与 Stage 2 `a8ce4cd8` `7.01s`、0 Token 持平） |
| **Case 1-B** | 多轮（`CTR-CLOUD-2026` Reject HITL → 追问 `"继续查刚才那个合同的第7.3条"`） | `1f6eed14`（4 Runs） | 4 / 13 | `57,691`（50,526 / 8,165 / 0 / 1,536） | **\$0.1213** | 通过：未误触发 L0；Reject 原因留痕不写盘；第 2 轮延续上下文精准定位第 7.3 条 `200万 -> 20万`（`LAW-RED-04`） |
| **Case 3** | 27,638 字符合同 Diff + 邮件冲突 + 防注入 + HITL Edit 修改目录 | `faf1a7eb`（`5ca67614` + `1ddb9970`） | 3 / 7 | `175,869`（161,706 / 14,163 / 0 / 1,024） | **\$0.3262** | 通过：识别 `7.3`（`LAW-RED-04`）、`8.1`（`LAW-RED-09`）、`EML-2026-77` 与提示注入拦截（无 `send_email`）；Edit `target_folder="audit-memos/v3-review"` 成功导出 `MEMO-CA15A1E6` |
| **Case 4-A** | 重名 `"张伟"` 触发结构化 `ClarificationCard`（选 `EMP-002` 恢复） | `15382984`（4 Runs） | 8 / 17 | `82,143`（66,572 / 15,571 / 0 / 3,370） | **\$0.1887** | 通过：澄清卡片渲染 `EMP-002` / `EMP-009` 两选项并成功恢复；注记 Turn 2 补充风控号时 Sub-Agent 未继承上轮已消歧工号而再次发起澄清 |
| **Case 4-B** | 单次批量 HITL 混批（Edit 自审拦截 + Approve 正常执行） | `e111a3a0`（`fa41734e` + `6f331203`） | 3 / 5 | `27,428`（21,462 / 5,966 / 0 / 256） | **\$0.0677** | 通过：同批提交 `submit_compliance_approval`（Edit 将审批人设为 `EMP-002` 被利益回避拦截至 `validation_error`）与 `register_risk_mitigation_plan`（`executed` 产出 `MIT-40B4D31C`） |
| **Case 5** | 制度依据严格缺失阻断（`kb_blocked`） | `09f34390` / `5c1d0a6f` | 3 / 0 | `2,496`（1,944 / 552 / 0 / 0） | **\$0.0062** | 通过：仅调 `mcp_query_project_knowledge` 返回 `no_hit`，直接明确拒答且不编造或拉起 Sub-Agent |
| **Case 6** | `pro` 模式外层推理隔离 + Gateway 子代理记账核查 | `7ad6eb73`（`7c198c04` + `184993bc`） | 4 / 6 | `32,771`（24,790 / 7,981 / **1,905** / 3,840） | **\$0.0799** | 通过：Run 1 子代理保持 `flash`（`reasoning_tokens = 0`，\$0.0567）；Run 2 外层合成启用思考（`reasoning_tokens = 1,905`，\$0.0232），双写 `APP-FBB60B5A` + `MIT-0DFF5237` 全绿；注记外层合成新构造的纯文本 `AIMessage` 未带出流式期 `reasoning_content`，故仅在流式输出时渲染推理折叠区 |

### 4.3 工程决策边界总结（什么时候该选 Stage 2 vs Stage 3）

- **高频确定性单域 / 固定多域并发查询（成本敏感、追求 < 30s 响应）** → **优先保持 Stage 2（`enterprise_office_assistant`）**：实测 `PRJ-FIN-2026` 同一提示在 Stage 2 仅消耗 `5,040` tokens（\$0.0120，26s），而启用 Sub-Agent 多轮探测与长合同消化会显著放大 Token 消费（13–17 万 tokens，\$0.28–\$0.33，60–95s）。
- **强动态条件穿透 / 多版本万字级噪声隔离（正确性与可审计性优先）** → **升级至 Stage 3（`enterprise_workflow_hybrid`）**：将 16 个复杂域内只读工具封装在 Sub-Agent 内部循环，在不污染外层 L2 Planner（维持 16 入口）且不向终端泄露万字过程原文的前提下，把“汇报线→在假代理→DOA→先例→闭环条件”或“合同多版 Diff→红线规则→邮件冲突”一次性算清再交由统一 HITL 落库，真正用可控成本换回单轮穿透率与安全性。
