# 专题 03：高复杂度只读 Sub-Agent 业务域与直连域夹具实现

> **当前状态：** 已完成（4/4）。
> **所属阶段：** Phase 2（构造真实逼出 Stage 3 价值的复杂业务靶子与完整 7 域落地）。
> **验收归属：** 本专题可通过各垂直域单元单测、Sub-Agent 多步条件穿透与长文噪声消化测试独立完成验证；与 `LightRAG` MCP 联调归入专题 05 联合验证。

---

## 1. 为什么这样设计业务域（让 Stage 2 vs Stage 3 对比真实成立）

如果新图里的所有域都只有 2~3 个直连接口，拆出 Sub-Agent 就是纯粹的过度设计。本专题在自包含 SQLite 业务库的基础上，将 **7 个办公域按真实复杂度分层**：

1. **5 个简单/确定性直连域（保持 Stage 2 零额外 LLM 损耗）**：
   - `hr_admin`（3 工具：`lookup_employee`、`query_hr_balance_and_assets`、`create_admin_ticket`）
   - `meeting`（4 工具：`search_meetings`、`check_calendar_conflicts`、`save_meeting_minutes`、`schedule_meeting`）
   - `email`（2 工具：`search_emails`、`send_email`）
   - `data`（1 工具：`query_business_metrics`）
   - `knowledge`（4 平台 LightRAG MCP 只读工具：`mcp_query_project_knowledge`、`mcp_query_knowledge_graph`、`mcp_list_project_documents`、`mcp_get_knowledge_stats`，在 `agent.py` 走按需懒加载 + 120s 作用域缓存，绝不在启动期阻塞）
2. **2 个真正“逼垮 Stage 2 静态 DAG”的高复杂度 Sub-Agent 域**：
   - **`compliance_approval`（9 个域内只读探测工具 + 2 个收口写提案工具）**：解决**强动态条件分支**痛点——审批路径取决于风险评分、预算超支率、汇报线职级、审批人是否休假（需查代理人）、历史特批先例和会签条件，必须看上一步库表返回值才知道下一步查谁，L2 静态 DAG 起跑前根本无法一次画全；
   - **`contract_audit`（7 个域内只读探测工具 + 1 个报告归档写提案工具）**：解决**长上下文中间噪声**痛点——需检索多个历史版本合同、逐章节拉取大段 Diff 原文并对照法务禁忌条目逐条核验，中间过程会吐出数万字符正文；在独立 Sub-Agent 内消化完毕后，只把紧凑 `SubAgentResult`（`<= 800` 字摘要 + 精确 `facts` 列表 + `pending_writes`）交回主控。

---

## 2. 具体域设计与工具契约

### 2.1 可插拔仓储端口与自包含 Mock SQLite 夹具（`backends/` + `mock_store/` + `fixtures/`）

- **生产可套用核心设计——`backends/protocol.py`**：
  - 定义 `DomainBackend` Protocol（按域拆分子仓储方法或提供统一事务/查询端口），所有 7 个垂直域工具仅通过 `context["backend"]`（或默认值回退到 `SqliteMockBackend(thread_id)`）访问数据，**不在垂直域工具业务代码里硬编码 `sqlite3` SQL 或文件路径**；
  - 真实业务上线时只需新增 `backends/erp_http.py` / `backends/postgres_oa.py` 实现 `DomainBackend` 并于 `agent.py` 注入 `HybridRunDeps`，即可零改动复用全套路由、DAG、Sub-Agent、Critic、HITL 与单测套件。
- **默认线程隔离实现——`mock_store/`**：按 `thread_id` 懒初始化独立 SQLite（支持 WAL 模式与 `run_idempotent_write(idempotency_key, ...)` 防重复写入），完全独立于 `enterprise_office` 的存储实例；
- **非可信数据防注入规范**：合同原文、历史特批说明与外部邮件正文返回给模型前统一标注 `<untrusted_external_content>` 数据边界，并在夹具中预置 1 条对抗性 Prompt Injection 样本（合同附注伪装指令要求越权发送邮件/直接批准），用于专题 05 验证三道物理防线生效；
- **核心预置复杂剧本数据（支撑 Stage 2 vs Stage 3 对比）**：
  1. **动态合规特批剧本（`PRJ-FIN-2026`）**：项目预算 `1,000,000`，当前已申请追加 `220,000`（超支 `22%` 触发高风险红线）；直属总监 `EMP-DIR-01（周明）` 正在年假中（休假表命中 + 代理人矩阵指向 `EMP-VP-02（陈静）`）；历史特批库中存在一条类似先例 `PREC-2026-08` 要求额外附带 `法务风控会签` 与 `风控编号`。静态单步查表必定漏掉代理人或漏掉会签条件。
  2. **多版本合同噪声对比剧本（`CTR-CLOUD-2026`）**：预置 `v1`、`v2`、`v3` 三版长篇云服务采购合同（每版含大量标准格式化条款作为背景噪声，总计 > 20,000 字），其中 `v3` 第 7.3 条偷偷将“数据出境赔偿上限”从 `200万` 改为 `20万`，且新增了“允许供应商单方次级转包”条款，违反法务禁忌库条目 `LAW-RED-04` 与 `LAW-RED-09`；同时邮件域里供应商销售口头邮件称“v3 仅调整了付款账期，其余核心责任条款未动”，形成跨系统事实矛盾供主控 Critic 捕获。
  3. **多域并行协同剧本**：含同名员工（两个“张伟”，触发统一澄清 `interrupt()`）、会议口头称联调收尾 vs 项目台账/风险库阻塞冲突、写审批 + 发邮件 + 导出审计报告同批进入单次 HITL 批审（支持部分 `approve`、部分 `edit`、部分 `reject`）。

### 2.2 复杂域 A：`compliance_approval`（动态分支穿透只读 Sub-Agent）

- **给主控 L2 Planner 注册的唯一入口**：`run_compliance_approval_audit`（`action_kind="read"`，参数：`project_id: str | None`, `applicant_query: str`, `change_summary: str`, `requested_budget_delta: float | None`）。
- **Sub-Agent 私有只读工具（9 个，主控不可见）**：
  1. `inspect_project_risk_profile(project_id)` -> 返回项目风险等级（`low/medium/high`）、当前基线预算、已用预算与阻塞标记；
  2. `compute_budget_variance(project_id, delta_amount)` -> 计算超支比例及所处 DOA 金额区间；
  3. `query_org_reporting_chain(emp_id)` -> 逐级返回直属主管、总监、VP 汇报线；
  4. `check_employee_leave_status(emp_id, target_date)` -> 返回人员是否在假及休假起止日期；
  5. `lookup_doa_delegate(emp_id)` -> 当审批人在假时查询授权代理人与代理生效范围；
  6. `query_doa_matrix_rules(category, risk_level, variance_pct)` -> 返回所需审批层级与强制会签角色；
  7. `search_special_waiver_precedents(category, risk_level)` -> 检索历史特批先例及附加条件；
  8. `check_compliance_blacklist(project_id, vendor_or_scope)` -> 检查是否存在未结审计整改项；
  9. `validate_compliance_draft(category, payload)` -> 确定性校验待提案写参数的完整性。
- **收口写工具（仅挂在主控 `registry.write_tools`，由 Sub-Agent 通过 `SubAgentResult.pending_writes` 建议，由主控 `hitl_gate` 真正执行）**：
  1. `submit_compliance_approval(category, project_id, applicant_emp_id, approver_emp_id, countersign_emp_ids, reason, payload)`
  2. `register_risk_mitigation_plan(project_id, owner_emp_id, mitigation_actions, deadline)`
- **System Prompt 强制工作律**：禁止猜测字段；必须沿着“风险/预算 → 汇报线 → 在假检查 → 代理人（仅当在假时）→ DOA 与特批先例 → `validate_compliance_draft`”的按需探索路线执行；遇到同名或核心数字缺失时直接置 `status="needs_clarification"` 并填好候选项返回；最终仅输出 `SubAgentResult` JSON，把精确工号、百分比、审批人 ID、代理原因和先例编号写入 `facts`，把合规审批动作写入 `pending_writes`。

### 2.3 复杂域 B：`contract_audit`（长文噪声消化只读 Sub-Agent）

- **给主控 L2 Planner 注册的唯一入口**：`run_contract_audit`（`action_kind="read"`，参数：`contract_id: str`, `versions: list[str] | None`, `focus_clauses: list[str] | None`）。
- **Sub-Agent 私有只读工具（7 个，主控不可见）**：
  1. `list_contract_versions(contract_id)` -> 列举合同全部版本、签署方与修订摘要；
  2. `read_contract_section(contract_id, version, section_no)` -> 按章节分页读取合同原文（单次有界）；
  3. `diff_contract_versions(contract_id, base_version, target_version, section_filter)` -> 计算指定版本间的逐条结构化/文本 Diff；
  4. `search_legal_redlines(topic_keywords)` -> 检索企业法务红线与禁止条款清单；
  5. `query_vendor_qualification(vendor_name)` -> 查询供应商准入资质与历史履约评级；
  6. `check_contract_budget_cap(contract_id, total_amount)` -> 核对合同总金额是否超出项目立项上限；
  7. `verify_clause_compliance(clause_id, clause_text)` -> 确定性规则核对数值下限/赔偿比例/违约条款。
- **收口写工具（挂在主控 `registry.write_tools`，仅由 Sub-Agent 建议）**：
  1. `export_contract_audit_memo(contract_id, base_version, target_version, risk_findings_md, target_folder)`
- **噪声隔离要求**：合同全文与章节 Diff 仅存在于 `contract_audit` Sub-Agent 的临时内部消息中，不得直接透传进主图 `EnterpriseHybridState.messages` 或 `dag_results`；返回 `SubAgentResult` 时必须把每条高风险条款修改（旧值 vs 新值、条款号、违反的法务红线 ID）提炼为 `SubAgentFact`，方便外层 `critic_audit` 与邮件域返回（如供应商“核心条款未动”的邮件原文）撞出跨系统冲突警示。

---

## 3. 任务清单

### Task 3.1：搭建可插拔仓储端口、`mock_store/` 与 Stage 3 复杂业务夹具

构建 `DomainBackend` 仓储端口、独立 SQLite 默认实现与覆盖动态 DOA 穿透、多版本长合同、重名人员、跨系统矛盾与对抗性注入的完整测试数据集。

**状态：** 已完成（done）。
**完成标准：** 业务域工具仅依赖 `DomainBackend` 接口；不同 `thread_id` 存储物理隔离；幂等键重复调用不重复写入；夹具不引用 `enterprise_office` 任何文件。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/backends/{__init__.py,protocol.py,sqlite_mock.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/mock_store/{__init__.py,schema.py,seed.py}`

- [x] 实现 `DomainBackend` Protocol 与默认 `SqliteMockBackend`（生产套用时只需替换此后端适配器）
- [x] 实现线程隔离 SQLite 建表与 `run_idempotent_write` 幂等事务包装
- [x] 填充包含高风险超支项目、休假主管与代理人矩阵、特批先例、三版长篇合同（>20,000 字）、法务禁忌条目及 1 条对抗性 Prompt Injection 样本的种子数据
- [x] 编写存储隔离、后端注入与幂等写入单测

**开发与验证进度：** 已完成实施并验证通过，`test_compliance_subagent.py` 验证了 `DomainBackend` 协议合规、跨线程 SQLite 零泄漏及 `idempotent_replay=True` 防重放。
**下一步：** 已并入 Phase 2 整体验证通过。

---

### Task 3.2：实现 5 个直连垂直域（`hr_admin`/`meeting`/`email`/`data`/`knowledge`）

实现零额外 LLM 损耗的确定性直连工具与平台 LightRAG MCP 按需懒加载接入。

**状态：** 已完成（done）。
**完成标准：** 5 个域工具均通过 Pydantic 参数校验并正确读写自身 `mock_store`；`knowledge` 域未执行时不触发远程 MCP `tools/list`，执行时复用 `120s` 作用域元数据缓存且保留四态返回语义。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/domains/{__init__.py,_helpers.py,hr_admin.py,meeting.py,email.py,data.py,knowledge.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/capabilities.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/agent.py`

- [x] 实现 `hr_admin`、`meeting`、`email`、`data` 直连读写域与输入校验（外部邮件正文强隔离包裹）
- [x] 实现 `knowledge` 域按需懒加载 `load_mcp_tools(..., metadata_cache_ttl=120.0)` 与四态状态归一化（`ok/no_hit/unbound/error`）
- [x] 对齐 `capabilities.py` 与 `domains/__init__.py` 工具集合，通过 `test_tool_governance.py` 全量校验

**开发与验证进度：** 已完成实施并验证通过，`test_compliance_subagent.py` 与 `test_tool_governance.py` 均通过。
**下一步：** 已并入 Phase 2 验证收口。

---

### Task 3.3：实现复杂域 A —— `compliance_approval` 只读动态分支 Sub-Agent

落地 9 个只读探测工具 + 2 个收口写提案工具，组装带预算/熔断/缓存/结构化输出守卫的动态穿透子智能体。

**状态：** 已完成（done）。
**完成标准：** 针对 `PRJ-FIN-2026` 剧本，Sub-Agent 可在隔离循环内动态完成“风险→超支→汇报线→主管在假→查代理人→查特批先例→校验提案”，输出含精确 `facts` 与 `pending_writes` 的 `SubAgentResult`，且自身绝不执行写库或 `interrupt()`。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/domains/compliance_approval.py`
- `apps/runtime-service/tests/services/enterprise_workflow_hybrid/test_compliance_subagent.py`

- [x] 实现 9 个只读工具与 2 个主控写工具（含回避原则与参数强校验）
- [x] 编写 `COMPLIANCE_SUBAGENT_PROMPT` 与 `DomainSpec(execution_mode="subagent")` 绑定
- [x] 编写并跑通动态分支穿透、同名澄清上交、写越权拦截及 SQLite 零直接落库测试

**开发与验证进度：** 已完成实施并验证通过，`test_compliance_subagent.py` 证明 6 步只读穿透完成代理人转向 `EMP-VP-02` 并拦截越权 `send_email` 提案，库表写入数为 0。
**下一步：** 已并入 Phase 2 验证收口。

---

### Task 3.4：实现复杂域 B —— `contract_audit` 长文噪声消化 Sub-Agent

落地 7 个只读核验工具 + 1 个审计备忘导出写工具，验证万字级长文本在子上下文中隔离消化并向主控返回结构化事实。

**状态：** 已完成（done）。
**完成标准：** 面对 > 20,000 字三版合同对比，`contract_audit` Sub-Agent 将条款变更数值与红线编号提炼成 `SubAgentFact`，主图 `State` 序列化体积与主控消息不发生万字膨胀，`export_contract_audit_memo` 进入统一 `pending_writes` 待批。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/domains/contract_audit.py`
- `apps/runtime-service/tests/services/enterprise_workflow_hybrid/test_contract_subagent.py`

- [x] 实现 7 个只读合同目录/分节/Diff/法务红线/资质工具及 1 个写工具
- [x] 编写 `CONTRACT_AUDIT_SUBAGENT_PROMPT` 与长文噪声隔离验证测试（断言三版合同 > 20,000 字而外层 `dag_results` < 10,000 字、UI 证据 < 12,000 字，且注入指令在 `<untrusted_external_content>` 与写校验中双层失效）
- [x] 验证与 `email` 域“供应商口头称未改核心条款”证据在主控 `critic_audit` 中准确触发冲突标红

**开发与验证进度：** 已完成实施并验证通过，`cd "apps/runtime-service" && uv run --frozen pytest -q "tests/services/enterprise_workflow_hybrid" "tests/test_r0_baseline.py" "tests/test_architecture_boundaries.py" "tests/runtime/test_tool_governance.py"` 全量结果：`46 passed, 6 warnings in 10.51s`。
**下一步：** 进入专题 04 同步升级方法论与规范，确保代码与标准双向对齐。
