# 专题 03：状态化 Mock 办公底座与 6 大核心联动域（Phase 1）

> **当前状态：** 已完成（done · 4/4 已完成）
> **所属阶段：** Phase 1（核心协同闭环）
> **验收归属：** 阶段验证已在当前仓库通过真实线程隔离 SQLite 库 + 假模型 + LightRAG MCP 返回桩完整跑通 6 域工具单测、幂等重启防重与端到端闭环（72 passed）；真实 LightRAG 在线服务与浏览器联调归入 [专题 05](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与模块目标

打通 Phase 0 编排骨架后，本专题先行注入互相咬合最紧的 **6 个核心垂直办公域**：
- **`hr_admin`（HR/行政域）**：组织通讯录、汇报线与假勤资产基准；
- **`knowledge`（知识域）**：**直接复用平台现有的 LightRAG 图知识库 MCP（`mcp_query_project_knowledge`）**，不在 Agent 内重复建设或私自造假图数据库；
- **`meeting`（会议域）**：会议纪要、转写与日程冲突；
- **`project`（项目域）**：WBS 任务台账与延期状态；
- **`approval`（审批域）**：审批规则校验、单据流转与发起；
- **`email`（邮件域）**：收件箱查询与通知发送。

通过这 6 个域，立即跑通企业级智能办公最核心的“跨系统只读并发取证 → LightRAG 制度接地 → Critic 冲突发现 → HITL 批次审批 → 持久化变更”闭环。

---

## 2. 详细模块与数据设计

### 2.1 线程隔离 Mock SQLite 引擎（`mock_store/`）

- **存储位置与隔离方式**：按 `thread_id` 在运行时数据目录下初始化独立 SQLite 文件（或同库按 `thread_id` 主键分片隔离），首轮进入线程时惰性写入一套完整的企业测试种子数据；**不修改平台控制面 PostgreSQL 主库表结构**。
- **核心表结构设计**：
  1. `employees(emp_id, name, email, department, role_title, manager_emp_id, annual_leave_days, assets_json)`
  2. `meetings(meeting_id, project_id, title, meeting_date, attendees_json, summary, transcript_excerpt, action_items_json)`
  3. `calendar_events(event_id, emp_id, title, start_at, end_at)`
  4. `projects(project_id, name, owner_emp_id, status)`
  5. `project_tasks(task_id, project_id, title, assignee_emp_id, status, delay_days, notes, updated_at)`
  6. `approval_requests(approval_id, project_id, applicant_emp_id, approver_emp_id, category, payload_json, status, created_at)`
  7. `emails(email_id, folder, sender_email, recipients_json, subject, body, sent_at)`
  8. `admin_tickets(ticket_id, emp_id, category, detail, status, created_at)`
  9. `action_executions(thread_id, idempotency_key, tool_name, result_json, executed_at)`（联合唯一索引防 HITL 恢复重放重复写入）。
- **预设“埋坑”种子数据（支撑真实演示剧本）**：
  - **组织通讯录**：预置普通员工、直属主管（用于审批人解析），以及**两位姓“王”的同事（王强-技术总监、王敏-财务经理）**用于稳定触发低置信度 A 重名消歧。
  - **跨系统事实冲突**：项目 `PRJ-Q4-PAY`（Q4 支付网关重构）在 `meetings` 中有一条上周复盘纪要记录口头表述*“支付网关联调已基本完成，下周可全量”*；但 `project_tasks` 中对应任务 `TASK-PAY-03` 真实状态仍为 `blocked`、且 `delay_days = 3`（阻塞原因：银行侧联调证书未批）。

### 2.2 知识域（`knowledge`）：直连平台 LightRAG 图知识库 MCP（`mix`/`naive` + 子图探索）

- **工程架构定位**：企业级生产中，图知识库属于独立外部服务，通过受管 Streamable HTTP MCP 暴露给运行时，实现多租户权限集中守门与 4GB 宿主机内存解耦（并同步在专题 01 更新 [project-knowledge-mcp.md](../../../apps/runtime-service/docs/standards/project-knowledge-mcp.md)）。
- **本专题接入方式**：
  1. **运行期真实调用**：`agent.py` 通过 `load_mcp_tools(..., target_servers=("knowledge",))` 挂载平台绑定的 `mcp_query_project_knowledge` 与 `mcp_query_knowledge_graph`。`knowledge` 域执行器在代码层受控透传 `query=semantic_query`、`top_k=8`、`mode=("naive" if L1简单查询 else "mix")`（不透传模型自填的 `history_messages`，确保 `ReadOnlyToolCacheMiddleware` 稳定命中）；需要沿着实体摸多层审批链或项目关联约束时，调度 `mcp_query_knowledge_graph(entity_name, depth<=2, max_nodes<=30)`。
  2. **无绑定/空命中/检索异常防护**：如果当前项目未绑定知识库、LightRAG 返回 `no_hit` / `sources == []`，或 MCP 返回 `knowledge_retrieval_failed`，`knowledge` 域返回显式结构化状态 `{"status": "no_hit" | "unbound" | "error", "sources": []}`，交由专题 02 的 Critic 规则 1 硬拦截，**绝不在代码里伪造假制度文本**。
  3. **企业制度演示套件（6 份复杂交叉引用文档，供上传至 LightRAG 知识中台）**：在 `services/enterprise_office/fixtures/enterprise_policies/` 下沉淀一套贴近真实大厂复杂度的中文企业制度体系（总计约 1.5 万～2.5 万字，包含分级表格、例外条款与跨文档引用，真正发挥 LightRAG `mix` 与图谱推理优势）：
     - `01_组织职级与分级授权审批矩阵（DOA）.md`：P5~P9 职级、汇报线、金额阶梯权限表、缺席代签与跨部门安全/财务会签规则；
     - `02_研发项目分级与变更管理规范.md`：S/A/B 级项目定义、红黄绿灯标准、关键任务阻塞 `>= 3` 天或预算偏差 `>= 10%` 必须发起《项目变更审批》及知会干系人规则（交叉引用 `01`）；
     - `03_差旅费用与日常报销管理办法.md`：城市分档与职级限额表、客户陪同超标特批例外条款、连差补贴与发票核销时限；
     - `04_考勤休假与项目封网期管理制度.md`：司龄年假阶梯、调休规则，以及“S/A 级项目红灯阻塞期/上线前 7 天请假 `>= 3` 天需项目 Owner + 总监双签”跨文档约束（交叉引用 `02`）；
     - `05_信息安全、会议纪要与对外沟通红线.md`：内部受限信息分级、全员邮件抄送审批红线与纪要脱敏发送要求；
     - `06_IT资产借用与会议室资源调度细则.md`：测试设备借用与归还罚则、大会议室抢占仲裁优先级规则。
     *(单测使用该 6 份制度对应的标准化 MCP 返回桩；真机联调时全部上传至平台「知识中台」由 LightRAG 真实建图索引。)*

### 2.3 核心 6 域工具契约与分工

每个域以独立模块注册进域注册表（含 L0 锚点短语、域描述、只读工具列表、写工具列表与参数校验 Schema）：

1. **`hr_admin`（`domains/hr_admin.py`）**：
   - `lookup_employee(query: str)` [只读]：按姓名/邮箱/岗位检索，若命中多个同姓/模糊匹配返回 `ambiguous=True` 与候选列表以触发澄清；
   - `query_hr_balance_and_assets(emp_id: str)` [只读]：查询年假余量与名下资产；
   - `create_admin_ticket(emp_id: str, category: str, detail: str)` [写 · HITL]。
2. **`knowledge`（`domains/knowledge.py`）**：
   - 适配封装 `mcp_query_project_knowledge` 的域调用入口与结构化证据归一化（提取 `title`、`preview`、`locator`、`status`）。
3. **`meeting`（`domains/meeting.py`）**：
   - `search_meetings(project_id: str | None, keyword: str | None, limit: int = 5)` [只读]；
   - `check_calendar_conflicts(emp_ids: list[str], start_at: str, end_at: str)` [只读]；
   - `save_meeting_minutes(project_id: str, title: str, summary: str, action_items: list[str])` [写 · HITL]；
   - `schedule_meeting(title: str, attendee_emp_ids: list[str], start_at: str, end_at: str)` [写 · HITL]。
4. **`project`（`domains/project.py`）**：
   - `query_project_tasks(project_id: str | None, status: str | None = None, min_delay_days: int | None = None)` [只读]；
   - `update_project_task(task_id: str, status: str, delay_days: int | None = None, notes: str | None = None)` [写 · HITL]。
5. **`approval`（`domains/approval.py`）**：
   - `query_approvals(applicant_emp_id: str | None = None, status: str | None = None)` [只读]；
   - `validate_approval_payload(category: str, payload: dict)` [只读]：确定性校验发起审批所需的必填要素（项目 ID、超期天数、原因说明、直属审批人 ID）；
   - `submit_approval(category: str, project_id: str | None, applicant_emp_id: str, approver_emp_id: str, reason: str, payload: dict)` [写 · HITL]。
6. **`email`（`domains/email.py`）**：
   - `search_emails(folder: str = "inbox", keyword: str | None = None, limit: int = 5)` [只读]；
   - `send_email(to_emails: list[str], cc_emails: list[str], subject: str, body: str)` [写 · HITL]：校验收件人邮箱存在性（禁止瞎编邮箱）。

---

## 3. 任务清单

### Task 3.1：实现线程隔离 Mock SQLite 引擎、种子数据与 6 份复杂制度套件

完成 `mock_store/` 表结构、按 `thread_id` 懒初始化、幂等写入封装，并编写 6 份互相交叉引用的复杂中文企业制度文本供平台 LightRAG 上传。

**状态：** 已完成（done）。
**完成标准：** 不同 `thread_id` 状态完全隔离；同一 `(thread_id, idempotency_key)` 重放不重复插入；种子数据与 6 份制度文档在项目等级、职级矩阵、阻塞规则、例外条款上完全一致。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/mock_store/{__init__.py,db.py,seed.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/fixtures/enterprise_policies/01_*.md` ～ `06_*.md`
- `apps/runtime-service/pyproject.toml`
- `apps/runtime-service/tests/services/enterprise_office/test_mock_store.py`

- [x] 实现线程隔离 SQLite 连接管理（9 张核心表、WAL + 线程安全锁）、DDL 初始化与 `action_executions` 持久幂等事务封装
- [x] 编写高拟真企业种子数据（含 `PRJ-Q4-PAY` / `TASK-PAY-03` 跨系统冲突与重名消歧人物王强/王敏）及 6 份复杂中文企业制度文档（含 DOA 矩阵、封网双签、安全脱敏等跨文档引用）
- [x] 通过线程隔离、不重复灌库与跨实例重放幂等防重单元测试

**开发与验证进度：** 已实施并通过验证。`test_mock_store.py` 4 项测试全部通过；已校验 6 份制度总长度及与种子数据一致的规则口径，同步将 `fixtures/enterprise_policies/*.md` 加入 `pyproject.toml` 打包清单。
**下一步：** 已归档收口。

---

### Task 3.2：实现 `hr_admin` 与 `knowledge`（LightRAG `mix`/`naive` + 图谱探索）

落地组织通讯录/汇报线/假勤工具，以及适配平台 `mcp_query_project_knowledge`（代码层控制 `mode` 与屏蔽 `history_messages`）和 `mcp_query_knowledge_graph`（`depth<=2, max_nodes<=30`）的知识域检索通道。

**状态：** 已完成（done）。
**完成标准：** `hr_admin` 重名可触发 `ambiguous` 澄清信号；`knowledge` 支持按 L1/L2 路由透传 `naive`/`mix` 及图谱子图探索，在未挂载、`no_hit` 或检索错误时稳定触发 Critic 硬拦截。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domains/{_helpers.py,hr_admin.py,knowledge.py}`
- `apps/runtime-service/tests/services/enterprise_office/test_domains_phase1.py`

- [x] 实现 `hr_admin` 三工具（`lookup_employee`、`query_hr_balance_and_assets`、`create_admin_ticket`）及尊称剥离重名消歧结构化返回
- [x] 实现 `knowledge` 对 `mcp_query_project_knowledge`（`naive`/`mix` 切换、屏蔽 `history_messages`）与 `mcp_query_knowledge_graph`（`depth<=2, max_nodes<=30`）的适配及 `unbound`/`no_hit`/`error` 态归一化
- [x] 补齐单元测试

**开发与验证进度：** 已实施并通过验证。未挂载知识库 MCP 时稳定返回 `status="unbound"` 不编造条款；挂载 MCP 时规范解析返回 `sources` 与图谱节点/边。
**下一步：** 已归档收口。

---

### Task 3.3：实现 `meeting`、`project`、`approval`、`email` 四大协同域

完成会议、项目台账、审批与邮件工具及领域注册 Spec（含 L0 锚点短语），同步登记只读工具白名单至 `capabilities.py`。

**状态：** 已完成（done）。
**完成标准：** 4 域全部读写工具输入输出通过 Pydantic 严格校验；写工具拒绝直接绕过 HITL 执行；`capabilities.py` 工具声明与实际装配 100% 一致。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domains/{meeting.py,project.py,approval.py,email.py,__init__.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/capabilities.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/agent.py`
- `apps/runtime-service/tests/services/enterprise_office/test_domains_phase1.py`

- [x] 实现 `meeting`（4 工具，含日程重叠区间校验）与 `project`（2 工具，含任务阻塞台账读写）域工具及 Spec
- [x] 实现 `approval`（3 工具，含分类要素校验与 DOA 利益冲突回避）与 `email`（2 工具，含通讯录实名邮箱校验）域工具及 Spec
- [x] 更新 `capabilities.py` 与 `agent.py` 组合根装配，跑通 6 域工具与 `denied_tool_names` 过滤单元测试

**开发与验证进度：** 已实施并通过验证。`agent.py` 统一调用 `build_office_domain_registry(...)` 装配 6 域工具并过滤策略禁用列表，`capabilities.py` 与 `DomainRegistry` 声明一致。
**下一步：** 已归档收口。

---

### Task 3.4：完成 Phase 1 六域协同集成测试（确定性闭合验证）

使用假模型与 LightRAG MCP 返回桩驱动完整编译后的 `enterprise_office_assistant` 图，验证四大核心剧本（L0/L1 秒答、L2 并发+Critic 冲突+HITL 写审批、重名消歧、空制度硬拦截）。

**状态：** 已完成（done）。
**完成标准：** `test_agent_phase1_e2e.py` 全部通过；验证并发读命中 `ReadOnlyToolCacheMiddleware`、拒绝审批不写库、批准审批真实落库且可二次查出。
**涉及位置：**
- `apps/runtime-service/tests/services/enterprise_office/test_agent_phase1_e2e.py`

- [x] 覆盖 L0/L1 简单查询快路径（`mode="naive"`）与 `InMemoryToolCacheStore` 缓存命中测试
- [x] 覆盖 Q4 跨 6 域并发取证 + Critic 冲突发现 + HITL 批准/拒绝与 SQLite 持久幂等重启不重放测试
- [x] 覆盖重名消歧（低置信度 A）与 LightRAG `no_hit` 硬拦截不调 synthesis（低置信度 B）测试

**开发与验证进度：** 已实施并通过验证（`test_agent_phase1_e2e.py` 4 项端到端剧本全绿）。
**下一步：** 阶段验证已通过，启动 [专题 04](04-domain-extension-document-and-data.md)（Phase 2 横向扩入 `document` 与 `data` 两域）。

---

## 4. 阶段验证记录（Phase Verification）

### Phase 1（专题 03）定向自动化回归（2026-12-19）

**执行命令：**
```bash
apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/services/enterprise_office apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py apps/runtime-service/tests/tools/test_knowledge_result.py
```

**观测结果：** `72 passed, 6 warnings in 8.87s`（exit code 0，无跳过、无放宽断言）。

**覆盖范围与边界：**
- **已验证：**
  - `test_mock_store.py`（4 项）：`thread_id` SQLite 分片隔离、防重复灌库、冲突/重名种子一致、`(thread_id, idempotency_key)` 重建实例不重放、6 份企业制度文本读取与总长度校验。
  - `test_domains_phase1.py`（4 项）：6 域读写工具 Pydantic 校验、重名消歧、未绑定/MCP 知识结果归一化、日程冲突、DOA 回避、防编造邮箱与 `denied_tool_names` 过滤。
  - `test_agent_phase1_e2e.py`（4 项）：L0 `naive` 秒答与缓存命中、Q4 跨 6 域并发+Critic 冲突+HITL 审批/拒绝+SQLite 幂等重启、`王总` 重名消歧澄清重入、知识库 `no_hit` 硬阻断不调大模型。
  - R0 基线、AST 架构边界、知识 MCP 裁剪与 Phase 0 编排全部回归同步通过。
- **未覆盖（留待后续专题）：**
  - `document` 与 `data` 域尚未落地（归入 [专题 04](04-domain-extension-document-and-data.md)）。
  - 真实大模型、独立本地 Embedding 服务、真实 LightRAG 服务端及 `platform-web` 浏览器渲染联调归入 [专题 05](05-final-acceptance-and-rollout.md)。
