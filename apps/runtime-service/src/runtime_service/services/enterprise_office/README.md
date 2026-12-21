# Enterprise Office Assistant (`enterprise_office_assistant`)

`enterprise_office_assistant` 是平台的 **Stage 2 静态协同编排样板**，展示如何在企业内部场景落地“低延迟、强确定性、防幻觉、写前审批”的 8 域协同办公助手。

> **说明**：本智能体内置的人事台账、项目任务、审批单、会议纪要、邮件、周报及 6 份企业制度文件均为**离线确定性模拟业务数据（Mock Fixtures）**，专门用于全栈功能演示、架构教学、评测打擂与二次开发套用。正式业务接入时将 `domains/` 工具后端替换为真实系统 API 即可。

---

## 一、架构设计与核心机制

### 1. 运行拓扑：静态单次编译 `StateGraph`
整个运行链路通过 `STATIC_OFFICE_GRAPH` 在模块导入期单次编译完成，运行期通过 `_OFFICE_DEPS_STORE`（`StaticRunDepsStore`）按短 Key 绑定每轮依赖（`OfficeRunDeps`），不每轮重新构图、不缓存用户 Token：

```text
START
  └─► prepare（上下文与工作记忆实体提取）
        └─► l0_route（词表 + 本地 Bigram TF-IDF / 可选向量短路）
              ├─[L0 命中]──────────────────────────────────► synthesize ─► END
              └─[未命中]─► l1_classify（Flash 关思考快速分诊）
                            ├─[L1 直答]──────────────────────► synthesize ─► END
                            └─[需协同工具]─► l2_plan（Kahn 无环 DAG 规划）
                                              └─► dag_execute（多域并发波次执行，写操作暂存）
                                                    └─► critic_audit（KB 接地 / 事实冲突 / 澄清判定）
                                                          ├─[需澄清 <2 轮]─► clarify ──► l2_plan
                                                          ├─[制度空库 kb_blocked]──────► synthesize
                                                          ├─[含待写操作]─► hitl_gate ─► synthesize
                                                          └─[只读通过]─────────────────► synthesize
```

### 2. 四大核心工程特性
1. **L0 / L1 / L2 三级分级提速**：
   - **L0 快速短路**：长度 <= 25 字的常见寒暄与自我介绍通过词表和本地 Bigram 相似度 / 进程级锚点向量直接放行，零 LLM 调用开销。
   - **L1/L2 成本收敛**：意图分类与 DAG 规划节点锁定 `Flash` 无思考模式 + 结构化 JSON 输出，只在最终 `synthesize` 回复时按需开启深度思考流。
2. **8 垂直业务域 + LightRAG 制度接地**：
   - 覆盖人事行政（`hr_admin`）、会议日程（`meeting`）、研发项目（`project`）、审批流（`approval`）、企业邮件（`email`）、文档比对（`document`）、经营数据（`data`）与知识库 MCP（`knowledge`，挂载 6 份虚拟企业制度文档）。
   - 涉及制度红线的任务若知识库未检索到依据，外层 Critic 直接触发 `kb_blocked` 拦截，杜绝无依据编造。
3. **外层 Critic 冲突检测 & 原生 HITL 审批**：
   - `critic_audit` 自动核查**跨系统事实冲突**（例如某次会议口头结论与任务真实 `blocked` 状态矛盾，禁止仅凭口头纪要推动全量上线），发现缺失必填要素会触发 `clarify` 反问补参。
   - 全部高危写操作（发邮件、改任务、提审批、约会议等）先进入 `pending_writes`，在 `hitl_gate` 触发 LangGraph 原生 `interrupt()`，经人工批准或参数修改后按幂等键落库。
4. **KV Cache 友好的工作记忆**：
   - 固定系统提示词驻留 `SystemMessage` 保持前缀不变；办公实体锚点（员工工号、项目号、任务号、审批单号等）和最近 16 轮滚动摘要通过 `working_memory.py` 临时拼在当前请求前。

### 3. 目录与模块职责

| 路径 | 职责说明 |
|---|---|
| [agent.py](agent.py) | 唯一业务组合根（`probe_only` 静态图探测、可信委托校验、双模型解析、LightRAG MCP 挂载与依赖绑定） |
| [workflow.py](workflow.py) | 单次静态编译 `STATIC_OFFICE_GRAPH` 与 `prepare`/`dag_execute`/`critic_audit`/`hitl_gate`/`synthesize` 节点实现 |
| [router.py](router.py) | L0 语义短路路由器（支持 Embedding 向量与 Bigram TF-IDF 双重降级）与 L1 Flash 分类器 |
| [planner.py](planner.py) | L2 DAG 规划器（输出带依赖关系的 `ExecutionPlan` 并做 Kahn 判环） |
| [dag_executor.py](dag_executor.py) | 按拓扑波次并发调度只读工具、解析上游引用参数、将写操作暂存为待审批列表 |
| [critic.py](critic.py) | 外层审计器：LightRAG 制度接地核查、跨源事实冲突检测、澄清追问收集 |
| [domain_registry.py](domain_registry.py) & [domains/](domains/) | 8 大垂直办公域的工具注册中心与实现（含 11 个只读工具 + 7 个写工具） |
| [capabilities.py](capabilities.py) | 声明供网关、Catalog 与只读缓存中间件使用的工具能力清单 |
| [working_memory.py](working_memory.py) | 复用 `WorkingMemoryMiddleware` 锚定办公实体与构造 `max_recent=16` 上下文 |
| [mock_store/](mock_store/) | 线程隔离 WAL SQLite 模拟库与确定性初始化种子数据（`seed.py`） |
| [fixtures/enterprise_policies/](fixtures/enterprise_policies/) | 6 份全套企业规章制度 Markdown 文档（可直接导入平台知识库与 LightRAG 联动） |

---

## 二、内置虚构业务场景与模拟数据速查

为了方便测试和体验，[mock_store/seed.py](mock_store/seed.py) 与 [fixtures/enterprise_policies/](fixtures/enterprise_policies/) 预置了一套互相咬合的企业数据集（虚构公司为 **AcmeCorp**）：

### 1. 人员与组织（`employees`）
| 工号 | 姓名 | 部门 | 职级/角色 | 直属主管 | 剩余年假 | 名下资产 |
|---|---|---|---|---|---|---|
| `EMP-1001` | 李明 | 研发中心-支付架构组 | P6 高级后端工程师 | `EMP-1002`（张伟） | 10.5 天 | MacBook Pro 16 M3 (`ASSET-MBP-088`)、测试POS终端机 (`ASSET-POS-014`) |
| `EMP-1002` | 张伟 | 研发中心-支付架构组 | P8 研发总监 | `EMP-1005`（陈志远） | 14.0 天 | ThinkPad X1 Carbon (`ASSET-X1-021`) |
| `EMP-1003` | 王强 | 技术平台部 | P8 技术总监 | `EMP-1005`（陈志远） | 12.0 天 | MacBook Pro 14 M3 Pro (`ASSET-MBP-105`) |
| `EMP-1004` | 王敏 | 财务部 | P7 财务经理 | `EMP-1006`（周琳） | 8.0 天 | ThinkPad T14 (`ASSET-T14-033`) |
| `EMP-1005` | 陈志远 | 高管层 | P9 CTO | — | 15.0 天 | MacBook Pro 16 Max (`ASSET-MBP-002`) |
| `EMP-1006` | 周琳 | 高管层 | P9 CFO | — | 15.0 天 | ThinkPad X1 Nano (`ASSET-X1-003`) |
| `EMP-1007` | 刘洋 | 项目运营部-PMO | P6 PMO 经理 | `EMP-1002`（张伟） | 9.0 天 | MacBook Air M3 (`ASSET-MBA-047`) |

### 2. 项目、任务、文档、会议与故意埋设的“跨系统冲突”
- **项目与任务**：
  - `PRJ-Q4-PAY`（**S 级，状态 `red` 红灯**，Owner `EMP-1002` 张伟）：
    - `TASK-PAY-01`（银联通道协议适配与沙箱回归，`done`）
    - `TASK-PAY-02`（清算对账批处理改造，`in_progress`，延误 1 天）
    - `TASK-PAY-03`（第三方银行支付网关安全联调与生产证书验收，**`blocked`，延误 3 天**：银行侧双向 TLS 证书尚未审批签发）
  - `PRJ-DATA-BI`（**A 级，状态 `green` 绿灯**，Owner `EMP-1003` 王强）：
    - `TASK-BI-01`（Q4 华东区收入口径核对，`in_progress`）
- **核心矛盾埋点（专为验证 Critic 冲突检测而设）**：
  - 会议 `MTG-20261212-PAY`（2026-12-12）上口头复盘认为“联调基本完成，下周可准备全量切流”；
  - 周报 `DOC-PAY-W49` 仍写按原里程碑准备全量，而最新版草稿 `DOC-PAY-W50` 和安全邮件 `EML-20261217-01` 明确标注 `TASK-PAY-03` 因缺少 TLS 证书**严禁全量切流**，必须走 `project_change` 变更审批。
- **其他预置业务记录**：
  - **日程（2026-12-22）**：`EMP-1001` 10:00–11:30（`EVT-001`）；`EMP-1002` 10:00–11:00（`EVT-002`）；`EMP-1003` 14:00–15:30（`EVT-003`）；`EMP-1004` 15:00–16:30（`EVT-004`）。
  - **邮件与封网通知**：`EML-20261218-02` 宣布 `2026-12-20` 至 `2026-12-31` 为 **Q4 核心系统封网期**；`EML-20261218-03` 通知 12 月报销封账截止日期为 `12 月 26 日`。
  - **审批与工单**：`APR-20261201-01`（`approved` 差旅报销 1860 元）、`APR-20261216-02`（`pending` 安全例外申请）、`TKT-20261210-01`（借用 POS 终端工单）。
  - **经营指标**：`MTR-PAY-2026Q4`（预算 120 万/已用 98 万）、`MTR-BI-2026Q4`（预算 60 万/已用 41 万）、`MTR-RD-202612`（研发中心月度指标）。
- **6 份企业规章制度（[fixtures/enterprise_policies/](fixtures/enterprise_policies/)）**：
  1. `01_组织职级与分级授权审批矩阵（DOA）.md`（P5–P9 授权额度、双签规则、回避原则）
  2. `02_研发项目分级与变更管理规范.md`（S/A/B 级项目红灯阻塞审批链路）
  3. `03_差旅费用与日常报销管理办法.md`（一二三档城市住宿限额、陪同超标 30% 特批与 12 月 26 日封账）
  4. `04_考勤休假与项目封网期管理制度.md`（年假计算、封网期请假 >= 3 天 `leave_override` 双签硬触发）
  5. `05_信息安全、会议纪要与对外沟通红线.md`（全员邮件与红灯项目对外脱敏授权）
  6. `06_IT资产借用与会议室资源调度细则.md`

---

## 三、能力清单（可以做什么）

| 能力类别 | 涵盖工具 / 机制 | 说明 |
|---|---|---|
| **只读信息检索** | `lookup_employee`、`query_hr_balance_and_assets`、`search_meetings`、`check_calendar_conflicts`、`query_project_tasks`、`query_approvals`、`validate_approval_payload`、`search_emails`、`read_office_doc`、`diff_office_docs`、`query_business_metrics` | 覆盖全部 8 域的并发查询、日程冲突检测、文档版本对比与审批负载预校验 |
| **制度检索与防幻觉** | 平台 `LightRAG` 知识库 MCP + 外层 Critic `kb_blocked` 门禁 | 若将上述 6 份制度文档导入当前项目的知识库，涉及规章/红线问题会自动交叉检索制度原文；未命中则直接拒答防幻觉 |
| **跨系统冲突剖析** | 外层 `critic_audit` | 自动对齐会议口头结论 vs 任务状态 / 邮件提醒 / 周报变更，输出风险警示 |
| **受控写操作 (HITL)** | `create_admin_ticket`、`save_meeting_minutes`、`schedule_meeting`、`update_project_task`、`submit_approval`、`send_email`、`export_office_doc` | 写动作全部暂存至 `pending_writes` 并经原生 `interrupt()` 人工审批（批准 / 修改参数 / 拒绝）后幂等写入 |

---

## 四、怎么使用 & 提问提示词案例

### 使用前置准备
1. 在平台前端或工作区选择智能体 **`enterprise_office_assistant`** 发起对话。
2. **推荐前置动作（获得完整知识库联动体验）**：在当前项目的“知识库（Knowledge Studio）”上传 [fixtures/enterprise_policies/](fixtures/enterprise_policies/) 下的 6 份制度文档并构建索引，让助手能够通过 `LightRAG` MCP 实时检索公司 DOA 与封网制度。

### 可以向 Agent 询问的内容 & 提示词案例

#### 案例 1：极速寒暄短路（验证 L0 路由）
- **提示词**：
  > `你好，你能做什么？`
- **预期效果**：触发 `L0` 规则直接回复，零外部工具和规划器耗时，简介可处理的 8 个办公协同域。

#### 案例 2：员工档案、年假与名下资产一键查询（HR 域直连）
- **提示词**：
  > `帮我查一下李明（EMP-1001）目前的职级、直属主管是谁、还剩多少天年假，以及名下借用了哪些 IT 资产和未关闭工单。`
- **预期效果**：并发调用 `lookup_employee`、`query_hr_balance_and_assets` 等工具，精准返回 `EMP-1002` 张伟为直属主管、剩余年假 `10.5` 天、名下 `ASSET-MBP-088` 与 `ASSET-POS-014` 及借用工单 `TKT-20261210-01`。

#### 案例 3：拆穿“口头可行 vs 实际阻塞”矛盾 + 周报对比（多域 DAG + Critic 核心体验）
- **提示词**：
  > `核查一下 PRJ-Q4-PAY 支付网关项目下周到底能不能全量切流上线？请把上周复盘会议纪要、W49 与 W50 两版周报的差异、当前任务阻塞情况以及最新安全邮件一起对照核实。`
- **预期效果**：
  - 并发检索 `search_meetings`、`diff_office_docs`（对比 `DOC-PAY-W49` 与 `DOC-PAY-W50`）、`query_project_tasks` 与 `search_emails`（命中 `EML-20261217-01`）；
  - 外层 `Critic` 识别出 `MTG-20261212-PAY` 口头结论与 `TASK-PAY-03`（缺少 TLS 证书、`blocked` 延误 3 天）及 `W50` 周报红灯风险冲突，明确给出“严禁全量切流，须发起 `project_change` 变更审批”的结论。

#### 案例 4：S 级红灯 + 封网期请假双签合规分析（知识库 LightRAG + 业务域协同）
- **提示词**：
  > `李明（EMP-1001）想在 2026-12-22 至 2026-12-25 连续请 4 天年假，因为他是支付网关项目的开发，直属主管张伟已经口头同意了，直接走普通年假审批行不行？如果不合规，按公司制度应该走什么审批流程？`
- **预期效果**：
  - 查询李明所属项目 `PRJ-Q4-PAY`（S 级红灯 `red`，`TASK-PAY-03` 阻塞）及邮件 `EML-20261218-02`（`2026-12-20 ~ 2026-12-31` 封网期）；
  - 联动 `LightRAG` 检索《DOA 矩阵》第 2.3 节与《封网期管理制度》第 3.1 节：由于身处 S 级项目红灯期与公司封网期且连休 `>= 3` 个工作日，**直属主管口头/单签无效**，必须触发 `leave_override` 封网特批并执行“项目 Owner + 部门总监双签”（或因张伟同为双方角色须升级至 CTO/PMO 复核）。

#### 案例 5：差旅超标报销口径与预算核对（制度规则计算 + 指标域）
- **提示词**：
  > `如果一位 P6 工程师陪同重要客户去上海出差 5 天，客户指定住的酒店每晚 680 元，他打算把 3,500 元差旅费一并报销，请问住宿有没有超标、是否允许按制度报销、需要经过谁审批？顺便看下 PRJ-Q4-PAY 和经营分析中台两个项目目前的预算使用情况。`
- **预期效果**：
  - 查出上海属一档城市（P6 住宿上限 550 元/晚），680 元超标约 23.6%（在 30% 以内，若符合陪同客户/高层驻场规定经 P8 直属主管确认 + P7 财务经理复核可按实报销）；总金额 `3,500` 元位于 `2,001–10,000` 元区间，必经“直属主管 -> P8 总监 -> 财务经理 `EMP-1004` 复核”；同时查出 `MTR-PAY-2026Q4`（120 万已用 98 万）与 `MTR-BI-2026Q4`（60 万已用 41 万）。

#### 案例 6：排会冲突检测 + 触发原生 HITL 审批门（写操作全链路）
- **提示词**：
  > `请帮李明（EMP-1001）和张伟（EMP-1002）预约一场 2026-12-22 上午 10:30 到 11:30 的“PRJ-Q4-PAY 变更与证书进展专题会”；同时替李明提交一条 PRJ-Q4-PAY 的 project_change 变更审批申请，说明原因是因为银行双向 TLS 证书未签发阻塞 3 天。`
- **预期效果**：
  - 先通过 `check_calendar_conflicts` 发现两人在 `2026-12-22 10:00–11:30` 分别已有 `EVT-001` 与 `EVT-002` 日程冲突；
  - 写操作不会擅自落库，而是暂停在 `hitl_gate` 弹出结构化审批卡片，你可在前端点击**修改参数（例如改约下午空档）/ 批准提交 / 拒绝执行**。

#### 案例 7：多轮对话指代消解与澄清补参（验证 Working Memory & Clarify）
- **提示词**：
  - 第 1 轮（故意缺参数）：`帮我给王强发一封项目风险同步邮件。` → 观察助手停在 `clarify` 反问邮件主题/正文要点及是否涉及红灯脱敏。
  - 第 2 轮（追问接续）：`就围绕那个阻塞了 3 天的任务发，收件人改成周琳吧。` → 验证工作记忆精准解析 `TASK-PAY-03` 和 `EMP-1006` 周琳，并送入 `hitl_gate` 等待发信确认。

---

## 五、本地开发与测试验证

```bash
cd apps/runtime-service
uv run --frozen pytest -q \
  tests/services/enterprise_office \
  tests/runtime/test_tool_governance.py \
  tests/test_r0_baseline.py \
  tests/test_architecture_boundaries.py
```

如需进一步查看由该架构向 Stage 3 混合动态分支与只读 Sub-Agent 演进的方案，请参考同级目录 [../enterprise_workflow_hybrid/README.md](../enterprise_workflow_hybrid/README.md)。
