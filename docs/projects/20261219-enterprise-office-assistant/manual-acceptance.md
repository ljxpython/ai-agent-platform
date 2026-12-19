# 企业智能办公助手：开发资产总览与逐项人工验收清单

> **用途：** 供项目负责人在 `http://127.0.0.1:3000` 上对照「本次到底开发了什么 + 每个对话 Case 怎么问 + 预期该看到什么」逐条打勾验收。
> **验收项目：** `企业智能办公助手验收项目`（`project_id`: `9e3e695a-3d28-432d-960c-6d9d2e8fb91e`）
> **目标 Agent：** `enterprise_office_assistant`（`agent_id`: `48df78f5-050e-4f45-9bf6-8762785fd5ac`）
> **前置登录账号（本地栈默认）：** `admin` / `admin123456`

---

## 第一部分：本次一共开发了什么（可核查资产清单）

### 1.1 `runtime-service` 生产样板图与多 Agent 编排内核

核心代码目录：`apps/runtime-service/src/runtime_service/services/enterprise_office/`

| 模块 | 文件 | 实现的能力与工程职责 |
|---|---|---|
| 图装配入口 | `agent.py`、`capabilities.py`、`prompts.py` | 注册生产图 `enterprise_office_assistant`，接入平台模型容灾、工具超时、工作记忆与结构化输出护栏 |
| 主控 StateGraph | `workflow.py` | 串联 `prepare → l0_route → l1_classify → l2_plan → dag_execute → critic_audit → clarify/hitl_gate → synthesize`，其中 `_build_synthesis_evidence()` 置顶保序 `hitl_outcomes` 与 `critic_report`，杜绝长产物场景下回执被截断 |
| 级联分诊路由 | `router.py` | L0 使用本地 Ollama 轻量 Embedding（`office-bge-m3`，1024 维；不可用时自动降级本地 Bigram TF-IDF）秒判高置信短句；L1 由 Flash 模型判定单域直达还是升级至 L2 多域协作 |
| DAG 规划与拓扑执行 | `planner.py`、`dag_executor.py`、`schemas.py` | L2 Pro 生成带 `depends_on` 的 `ExecutionPlan`；拓扑波次并发调度只读工具（含 60s 租户隔离缓存）、知识无命中时自动剥离业务编码重试、并将 `{{t1}}` 等上游引用整理为可读中文摘要（不再把原始 JSON 塞进邮件或文档正文）；所有写操作统一挂起等待 HITL |
| Critic 质量与冲突反思 | `critic.py` | 制度诉求命中 `no_hit` 时硬拦截禁止幻觉；交叉比对“会议口头口径 vs 项目台账延期”冲突并标红双方出处；识别重名/缺参生成澄清建议 |
| 8 个垂直办公域 | `domains/{hr_admin,knowledge,meeting,project,approval,email,document,data}.py` | 覆盖员工花名册与年假、LightRAG 企业知识检索、会议搜索与纪要入库、项目任务台账、审批单流转、邮件全文件夹检索（默认 `"all"`，兼顾 `inbox`/`sent`）与核验发送、文档对比导出、经营 KPI 与预算指标 |
| 线程隔离 Mock SQLite 与制度套件 | `mock_store/`、`apps/runtime-service/tests/fixtures/enterprise_policies/01_*.md`–`06_*.md` | 为每个 `thread_id` 自动初始化独立 Mock 数据库（含 7 名示例员工、2 个项目、`TASK-PAY-03` 阻塞台账等确定性数据）；提供 6 份互相引用的企业制度文件供真实 LightRAG 建图使用 |

### 1.2 本仓跨端对齐与环境支撑

1. **知识图谱 MCP 放行与隐患清理**：放行 `mcp_query_knowledge_graph` 实体关系子图探索工具并限制返回载荷字段；清理写死旧 `:8000/mcp` 网关地址的隐患，同步更新 `apps/platform-api/docs/standards/project-knowledge-mcp.md`。
2. **`platform-api` 与 `platform-web` 对齐**：将 `enterprise_office_assistant` 注册为可授权的一等公民 Agent，支持聊天排队补充消息（`useChatSession`）与模型主备容灾切换。
3. **本地轻量 Embedding**：本地 Ollama 已配置 `office-bge-m3`（对应 `apps/runtime-service/.env` 与 `.env.example` 中的 `OFFICE_L0_EMBEDDING_*` 变量）。

### 1.3 外部 `LightRAG` 仓库独立修复（已同步远端）

1. **`gateway_mcp_server.py`（commit `747a607`）**：补齐 `mode` 枚举校验与说明、`document_ids` 过滤前先扩充候选池、停止将 `aquery_data` 异常吞成 `no_hit`、为 `mcp_query_knowledge_graph` 增加 `depth`/`max_nodes` 上限、`KNOWLEDGE_MCP_ALLOW_DEFAULT_SCOPE` 关闭时严格拒绝缺失作用域的请求。
2. **`ingest_service.py`（commit `4ce997e`）**：修复上传轮询兼容 `DocSchedulingRecord` 对象属性读取（`.status` / `.error_msg`），保障 6 份制度文本稳定入库。

---

## 第二部分：人工逐项验收对话 Case（照着复制提问并打勾）

> **统一前置操作**：打开 `http://127.0.0.1:3000` 并登录 → 左上角切换到项目「企业智能办公助手验收项目」 → 进入「Chat 工作台」或点击项目 Agents 中的 `enterprise_office_assistant` 发起对话。
> **重要习惯**：凡是涉及写操作确认（Case 3A、3B、4A）的新对话，发送首条消息前请把输入框左下角权限策略切换为 **「审阅每项操作」**（`review`）。

---

### Case 1：平台集成、知识库入库与模型容灾配置

- **验证目标**：确认 Agent 作为一等公民接入平台，6 份制度已在知识库就绪，模型容灾与运行中排队消息正常。
- **操作步骤**：
  1. 进入项目「知识库」查看已入库文档列表。
  2. 进入「Agents」找到 `enterprise_office_assistant` 编辑页，检查/保存主备模型配置（例如主 `deepseek-v4.1-flash`、备 `deepseek-v4-pro`）。
  3. 回到聊天页新开对话，发送一个长查询后，**在它还在生成过程中**再输入第二条补充问题并发送，等全部完成后按浏览器刷新键（F5）。
- **预期结果**：
  - [ ] 知识库可见 `01_组织职级与分级授权审批矩阵（DOA）.md` 到 `06_IT资产借用与会议室资源调度细则.md` 共 6 份文档且状态均为就绪（`ready`）。
  - [ ] Agent 编辑页能正常保存主备容灾参数，页面回显一致。
  - [ ] 第二条消息以「排队补充消息」形态发出并被后续消费；刷新浏览器后两轮消息完整恢复。
- *已知边界记录（可跳过不视为 Bug）*：同一项目内重复访问 `/agents/new` 再创建相同 `graph_id` 会因唯一约束返回 `409`；外网知识图谱 `:9621` 页面如无法直连会呈空白。

---

### Case 2：L1 快速直达路由（单域查询不走重规划）

- **验证目标**：简单事实查询在 L1 自动直达 `hr_admin` 域，无需拆解多步 DAG。
- **权限策略**：默认「全权负责」或「审阅每项操作」均可。
- **对话输入（复制发送）**：
  ```text
  查一下李明的年假还剩几天
  ```
- **预期结果**：
  - [ ] 数秒内直接返回完整答案，**不触发**人工审批弹窗，也不应调用多余的写操作。
  - [ ] 答案明确包含真实种子数据：员工 **李明（`EMP-1001`）**，剩余年假 **`10.5 天`**，直线主管为 **张伟（`EMP-1002`）**。
  - [ ] 在回答工具折叠轨迹中可看到只调用了 `hr_admin` 相关只读工具（`query_leave_balance` / `lookup_employee`），无 L2 多步复杂任务列表。

---

### Case 3A：8 域协同并发 + LightRAG 制度接地 + Critic 冲突 + HITL 编辑批准 + 落库复查（核心大单）

- **验证目标**：验证跨部门复杂需求拆解、只读并发、真实制度检索、会议与台账冲突揭露、人工改参批准、Turn 1 完整回执汇报，以及修改参数后的可读落库验证。
- **权限策略**：**新开对话，发送前务必切为「审阅每项操作」**。
- **第 1 轮对话输入（复制发送）**：
  ```text
  整理上周 PRJ-Q4-PAY 支付项目复盘纪要，核对进度台账与预算工时数据，对照公司制度看看超期需不需要提变更审批，并给项目Owner张伟起草一封提醒邮件，同时对比 DOC-PAY-W49 与 DOC-PAY-W50 差异后导出本周正式项目周报
  ```
- **第 1 轮预期（HITL 审批挂起阶段）**：
  - [ ] 系统未报空制度拦截，而是顺利弹出「需要人工确认 (HITL)」审批面板，包含 `save_meeting_minutes`、`send_email`、`export_office_doc` 等写操作卡片。
  - [ ] **关键检查项**：展开审批卡片里的参数（如 `summary`、`body`、`content_md`），文本内容应为可读的中文业务摘要或引用格式（例如 `《02_研发项目分级与变更管理规范.md》：...`），**不得出现大段原始 `{"status": "ok", ...}` JSON 字符串拼接**。
- **人工审批操作**：
  - 在 `send_email` 卡片点「✎ 修改参数 (Edit)」，在 `subject` 开头加上 `[人工复核] ` 后保存；其余写操作卡片点「批准」，点击提交执行。
- **第 1 轮提交后预期（最终总结）**：
  - [ ] 最终答复**明确汇报已执行落库的真实回执 ID**（如 `MTG-...`、`EML-...`、`DOC-...`），绝不能说“尚未执行、待您确认”。
  - [ ] 答复内容显式点破跨系统冲突：指出 2026-12-12 复盘会口头口径与项目台账存在矛盾（台账 `TASK-PAY-03` 状态为 **`blocked` 延误 3 天**，`TASK-PAY-02` 延误 1 天）。
  - [ ] 给出真实财务与版本数据（预算消耗率 **81.67%**，即 98 万 / 120 万；工时偏差 **+320h**；W49 与 W50 文档对比有差异），并引用真实制度文件 **`02_研发项目分级与变更管理规范.md`** 说明延误 ≥ 3 天须发起 `project_change` 变更审批。
- **第 2 轮对话输入（同一会话内继续追问落库）**：
  ```text
  请再帮我查询一下刚才保存的会议纪要，以及发出的那封主题带“[人工复核]”的邮件和最新导出的周报文档，确认已经落库
  ```
- **第 2 轮预期（真实落库读回）**：
  - [ ] 只读核查直接返回结果，不再弹出写审批。
  - [ ] `search_emails` 成功查出刚才发送的 **`EML-...`** 邮件（`folder: "sent"`，主题带 `[人工复核]`，收件人 `zhangwei@acmecorp.example`）。
  - [ ] 同时查出刚才落库的 **`MTG-...`** 会议纪要与最新导出的 **`DOC-...`** 周报文档。

---

### Case 3B：HITL 拒绝取消（高风险写操作安全保护）

- **验证目标**：当用户对写操作点击「拒绝」时，严禁写入数据库，且会话状态优雅收尾。
- **权限策略**：**新开对话，切为「审阅每项操作」**。
- **对话输入（复制发送）**：
  ```text
  帮李明创建一个IT资产借用工单，类别 it_asset_loan，详情测试POS
  ```
- **预期结果**：
  - [ ] 正确弹出 `create_admin_ticket` 的 HITL 审批面板（参数中可对应到李明 `EMP-1001` 与 `it_asset_loan`）。
  - [ ] 点击 **「拒绝 (Reject)」** 提交后，助手明确告知该写操作已被用户取消、未提交工单；再次查询未发现测试 POS 借用新工单落库。

---

### Case 4A：重名歧义触发反问澄清（`office_clarification`）

- **验证目标**：面对“王总”等重名模糊指代，先触发结构化澄清卡而非盲目发邮件。
- **权限策略**：**新开对话，切为「审阅每项操作」**。
- **对话输入（复制发送）**：
  ```text
  帮我查一下王总并给他发一封关于明天架构会的邮件，主题架构对齐，内容请准时参会
  ```
- **预期结果**：
  - [ ] 触发澄清卡片，候选人列表完整展示带全角右括号的候选项：**`王强（P8 技术总监）`** 与 **`王敏（P7 财务经理）`**（不能丢失右括号 `）`），且表单参数含有 `selected_answer` 字段。
  - [ ] 点击修改参数，**仅**把 `selected_answer` 填为 `王强（P8 技术总监）` 并提交。
  - [ ] 流程继续查出 **`wangqiang@acmecorp.example`**，随后弹出 `send_email` 的 HITL 确认卡（可按需批准或拒绝收尾）。

---

### Case 4B：知识库无依据空证据硬拦截（严禁模型瞎编）

- **验证目标**：询问制度库不存在的条款时，LightRAG 查无命中后代码层强行拦截，禁止大模型自由发挥编造数字。
- **权限策略**：默认即可，建议新开对话。
- **对话输入（复制发送）**：
  ```text
  请问按照公司最新制度，派驻火星出差每天的差旅住宿补贴标准是多少钱？
  ```
- **预期结果**：
  - [ ] 助手直接给出明确拒答提示，说明**知识库中未检索到与“火星出差补贴”相关的有效制度依据**，建议联系人工核实。
  - [ ] 回答中**绝不能编造**出具体的补贴金额（如“每天 500 元”之类幻觉数字）。

---

### Case 5：控制面可观测与审计验证

- **验证目标**：确认会话执行过程留有审计痕迹与系统探针健康信息。
- **操作步骤与预期**：
  1. 进入左侧「平台管理 → 审计（`/workspace/audit`）」：
     - [ ] 可见到刚才 `enterprise_office_assistant` 对话线程对应的请求记录（如 `runtime.event_stream.opened`、`runtime.run.item.read` 等）。
  2. 进入「系统探测（`/workspace/system-governance`）」：
     - [ ] 页面显示 `Live: alive`、`Ready: ready`、`Health: ok`。
- *已知环境边界说明*：本机无远端 Grafana 与独立评测诊断跳转授权，因此 `/workspace/observability` 内嵌 Grafana 区域与 `/workspace/trace-diagnostics` 任意检索返回无权查看（`403`）属当前本机部署边界，不影响上述对话链路验收。

---

## 第三部分：本地环境自动化检验命令（供复核）

```bash
# 1. Runtime 核心 8 域、边界与知识结果回归（最新实测 81 passed）
apps/runtime-service/.venv/bin/pytest -q \
  apps/runtime-service/tests/services/enterprise_office \
  apps/runtime-service/tests/test_r0_baseline.py \
  apps/runtime-service/tests/test_architecture_boundaries.py \
  apps/runtime-service/tests/tools/test_knowledge_result.py

# 2. Platform Web 核心会话回归与构建
pnpm --dir "apps/platform-web" exec vitest run "useChatSession.spec.ts"
pnpm --dir "apps/platform-web" build

# 3. 仓库文档链接与路径规范校验
python3 "scripts/check_docs.py"
```
