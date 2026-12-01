# AI 评测专家排障实战手册：从前端报错到 Trace、日志与源码契约的四层定位法

> **适用范围**：平台独立评测中台（`EvaluationStudioPage`）及背后链路 `platform-web → platform-api → runtime-service（eval_copilot / eval_diagnosis）→ MLflow Tracking`。
> **阅读收益**：还原真实生产故障是如何被一步步钉死的——不靠猜模型“抽风”，而是用可复现的四层排查漏斗，把表象、日志、Span 与源码边界严丝合缝地对上号。

---

## 一、核心原则：别被前端第一眼看到的报错带偏

在线上排障时，最容易浪费时间的动作是**“盯着前端气泡文字直接猜原因，或者直接去改 Prompt”**。

同一个表面异常，根因可能分布在四条完全不同的层面上：

| 表面现象 | 真实根因所在层 | 典型例子（本文实战案例） |
|---|---|---|
| 前端红字：`不存在或无权访问` / `请提供有效的巡检目标` | **控制面校验与允许列表**（`platform-api`） | 定时巡检先撞 404 权限收口，修完立刻暴露 `EVALUABLE_GRAPHS` 400 |
| 专家回答：`只带了会话上下文 ID，没有带具体的 run_id` | **前后端提示词契约 + 兼容正则** | 前端只塞 `[上下文关联ID: ...]` 导致模型误认，且老正则还依赖它 |
| 气泡开头粘连：`上一次提交被截断，重新生成完整方案卡：## ①...` | **模型工具参漂移 + 前端流式拼接边界** | 模型首轮传入 `"title": "占位"` 触发多轮续写，前端跨工具轮未插空行 |
| 思考两万多字后吐出：`Tool call limit reached: run limit exceeded (25/24 calls).` | **Runtime 中间件双预算错位** | 平行工具调用跑得快，24 次工具限额在模型步数预警前先触发硬截断 |

要把问题查实、一次改对，必须按**四层漏斗**从外向内收敛：

```text
[1] 前端现象与网络锚点（截图 / Request ID / HTTP 状态码 / #run前缀）
        │
        ▼
[2] 跨服务结构化日志（systemd journalctl：platform-api / runtime-api / runtime-worker）
        │
        ▼
[3] MLflow Trace 原子取证（按 run_id / thread_id 还原每个 CHAT_MODEL 与 TOOL Span）
        │
        ▼
[4] 源码契约对照与全仓影响面检索（grep 已有正则/协议/中间件挂载顺序）
```

---

## 二、四层漏斗实战操作说明

### 第 1 层：先拿“锚点”，再动命令

每次拿到报错截图或反馈，先提取三类最小锚点，后续所有查询都靠它们串联：

1. **HTTP 错误现场**：错误提示文案、浏览器 Network 中的接口路径 + 状态码（如 `POST /api/evaluation/studio/patrols` 返回 `404` 还是 `400`），以及页面报错 toast 附带的 **Request ID**（例如 `b2ba1762aa84458389b7398da40ee90c`）。
2. **专家抽屉头部关联号**：前端抽屉标题栏通常展示 `关联 #cf1217ad` 或 `关联 #16465851`，这 8 位十六进制短码正是目标评测 `run_id`（或 `suite_id`）的前缀。
3. **原始异常字面量**：像 `Tool call limit reached: run limit exceeded (25/24 calls).` 这种带固定英文格式的字符串，几乎一定来自某个底层框架或中间件，全仓/包内搜索字面量就能瞬间找到触发开关。

---

### 第 2 层：查远端跨服务日志（`journalctl`），锁定 `thread_id` 与 `run_id`

平台在生产主机（`sshmy1`）上以三个核心 `systemd` 服务承载评测专家主链：

- `agent-platform-api.service`：鉴权、权限校验、Evaluation Studio 路由、Loki/MLflow 聚合清洗
- `agent-runtime-api.service`：LangGraph 执行入口、线程状态接口、流式转发
- `agent-runtime-worker.service`：实际图调度、模型调用与重连重试日志

常用定位动作：

1. **按接口或 Request ID 抓控制面报错（HTTP 4xx/5xx）**：
   - 在 `agent-platform-api.service` 日志中检索时间窗口或接口路径（如 `/api/evaluation/studio/patrols`），区分到底是路由没部署、数据库外键/权限拦截（404），还是业务入参校验失败（400）。
2. **按时间窗口与图名称反查专家执行现场（`eval_diagnosis`）**：
   - 前端抽屉只显示 8 位短前缀（如 `#16465851`）或甚至用户只发了聊天截图时，先翻 `agent-runtime-api.service` / `agent-runtime-worker.service` 对应时间段的日志，提取完整 `thread_id` 和 `run_id`。
   - 重点盯几类事件：
     - `runtime.retry.completed`：一次执行走了多少轮模型调用、每一轮 `tool_messages` 字符数涨了多少；
     - `runtime.execution_failed` / `tool_call_limit` / `execution_budget`：是否触发了超时、重试或硬限制；
     - 若需从 8 位短前缀反查数据库全长 UUID，可直接对业务库相关表做前缀查询定位关联 `run_id` 或专家 `thread_id`。

> **避坑经验：Runtime 状态接口返回 `401` 怎么办？**
> 本次排查时，我们曾尝试直接在本机回环口请求 `GET http://127.0.0.1:8123/threads/{thread_id}/state` 读取检查点状态，结果收到 `401 Unauthorized`——这是因为 Runtime HTTP 端点强制校验委托签名/鉴权头。**不要在鉴权端点上硬撞或猜测头字段**；对于已经落盘的推理链路，直接切到第 3 层用 **MLflow Tracking SDK** 查 Trace，不仅免拼鉴权透传，还能拿到模型最原始的输入输出载荷。

---

### 第 3 层：用 MLflow SDK 原子还原 Span（关键证据层）

结构化日志只能告诉你“一共跑了几轮、总耗时多少秒、最后有没有报错”，却看不见**模型在每一轮脑子里发起了什么参数、工具返回了多少脏数据**。这时候必须用 MLflow SDK 按 `thread_id` 或 `run_id` 拉出完整 Trace。

标准排查脚本思路如下（仅依赖 `apps/runtime-service/.env` 中的 `MLFLOW_TRACKING_URI` 等既有环境变量）：

1. 初始化 `MlflowClient()`，按目标时间窗口搜索对应实验（`project-{project_id}`）下的 Trace，并用 tag/metadata 过滤目标 `thread_id` 或 `run_id`（例如拿到 `tr-5a87ed63f6a5186363625b1bf3e540fd` 或 `tr-bd548598b6312c35eff938502c292f23`）。
2. 从 `trace.data.spans` 取出全部 Span，按 `start_time_ns` 升序排列。
3. 重点过滤两类 Span 逐个打印核心指标（避免直接打印几十 KB 原文淹没终端）：
   - **`CHAT_MODEL` Span**：打印耗时、`finish_reason`、返回 `content` 的字符数及首尾摘要、以及 `tool_calls` 中每个工具的名称与入参字段；
   - **`TOOL` Span**：打印工具名、耗时、输出文本字符长度，以及是否包含 `error` / 截断提示（例如 `offset` 提示）。

这一步一旦跑出来，绝大多数“玄学问题”都会当场现形——到底是模型传入了离谱参数，还是某个工具一次吐了近 10 万字符把上下文挤爆，数字不会说谎。

---

### 第 4 层：源码契约对照与全仓影响面检索（防止“修 A 坏 B”）

拿到 Trace 证据后，动源码前必须做两件事：

1. **确认调用链真实代码**：顺着中间件、工具定义、路由器与前端 SSE 消费函数读原文，确认是不是当前分支最新逻辑。
2. **对改动关键词做全仓检索（`grep`）**：只要涉及消息协议格式、状态标识、前后端前缀约定，先搜一遍还有谁在消费它，绝不凭“我觉得没用”直接替换或删除旧字段。

---

## 三、四起真实故障逐案复盘

下面四起案例均取自真实排查记录，展示上述四层漏斗如何逐层配合。

### 案例 1：保存定时巡检先后报 404 与 400——“修掉一个挡路检查，才会暴露下一个真实约束”

- **第 1 层现象**：用户点击创建定时巡检，页面报错“不存在或无权访问”，请求 ID 为 `b2ba1762aa84458389b7398da40ee90c`。
- **第 4 层源码对照**：检索错误文案定位到 [patrol_service.py](../../apps/platform-api/src/platform_api/modules/evaluation/patrol_service.py#L273-L287) 原本直接硬校验 `suite.owner_project_id != project_id` 抛 `NotFoundError`。同租户下的 `shared` 评测集跨项目使用时必挂。改为复用 `_require_readable_suite` 并上线后，用户再次保存却仍失败。
- **第 2 层日志二次定位**：立刻查看 `sshmy1` 的 `agent-platform-api.service` `journalctl` 日志，发现 `POST /api/evaluation/studio/patrols` 已经不再报 `404`，而是变成了 `HTTP 400`（错误码 `evaluation_target_invalid`）。
- **第 4 层闭环结论**：回查 `patrol_service.py` 的 `_resolve_target_graph`（第 215–235 行）与 [targets.py](../../apps/platform-api/src/platform_api/modules/evaluation/targets.py#L24-L26)，发现 `EVALUABLE_GRAPHS` 仅允许 `{"dearflow_agent", "showcase_demo", "reference_agent", "workflow_demo"}`，而用户在下拉框里选了未纳入可评测白名单的 `platform_assistant`，导致触发 400 校验拦截。

> **方法论小结**：修复了一个错误之后如果用户依然说“还是失败”，**绝对不要凭第一印象以为刚才没部署生效**；再看一眼接口状态码，往往已经越过了第一道门、撞在了第二道业务校验上。

---

### 案例 2：诊断专家回复“没有带具体的 run_id”——全仓 `grep` 保住下游契约

- **第 1 层现象**：前端抽屉头部明明写着 `关联 #cf1217ad`，专家回复却说“当前请求只带了会话上下文 ID（`cf1217ad-...`），没有带具体的 `run_id`”。
- **第 4 层检索与边界发现**：全仓搜索前端注入前缀 `[上下文关联ID:`：
  - 源头在前端 `useEvalExpertChat.ts`，它用固定模板 `[上下文关联ID: ${refId}]` 包装了关联对象，模型在 `eval_diagnosis` 里把它当成了“会话线程 ID”；
  - 但直接替换掉这个前缀险些踩雷——全仓 `grep` 显示 [eval_copilot/approval.py](../../apps/runtime-service/src/runtime_service/services/eval_copilot/approval.py) 的 `_SUITE_CTX_RE` 以及 [studio_router.py](../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py) 读取历史对话时的前缀剥离逻辑都强依赖 `[上下文关联ID:`。
- **稳妥解法**：保留原有 `[上下文关联ID: ...]` 头部以兼容出题专家和历史清理，同时根据场景显式追加 `[当前评测 run_id: ...]` / `[当前题库 suite_id: ...]`，并在 [eval_diagnosis/prompts.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py#L15) 和 `studio_router.py` 剥离规则中同步对齐。

---

### 案例 3：“上一次提交被截断，重新生成完整方案卡：”——日志 + MLflow Span 揭露双因叠加

- **第 1 层现象**：提问“哪些具体 case 需要改评测标准”后，回复卡片第一行突兀地写着 `上一次提交被截断，重新生成完整方案卡：## ① 结论速览：4 条里只有 3 条需要改标准，df-resil-04 不能动`。用户怀疑“是不是代码截断了输出？”
- **第 2 层日志线索**：在 `sshmy1` 的 `agent-runtime-worker.service` 日志中定位对应对话：`thread_id=75594af5-9397-4e5d-b6f0-f093e1e2f0aa`、`run_id=497d7008-2021-4e86-88c6-9cf9bf5d9553`，看到同一轮内连续有 5 条 `runtime.retry.completed`，工具消息体从第 4 轮后几乎没再新增数据（`128144` → `128152` 字符）。尝试直连 `:8123` 拉状态吃到 `401`，立即切换第 3 层 MLflow。
- **第 3 层 MLflow Trace 破案**：拉出 Trace `tr-5a87ed63f6a5186363625b1bf3e540fd` 并打印所有 `CHAT_MODEL` Span：
  - Span `[11]` / `[16]`（`finish_reason: tool_calls`）：**根本不是系统截断**！而是模型自己先调了一次 `emit_optimization_plan`，并在参数里主动填了 `"title": "占位"`、`"summary": "占位"`；
  - 随后在 Span `[23]` / `[28]`，模型意识到了或自以为需要重发完整版，于是一边把完整 8 条结构化参数塞给 `emit_optimization_plan`，一边在 `content` 里吐出一句过渡废话：`上一次提交被截断，重新生成完整方案卡：`；
  - 紧接着模型输出正文 `## ① 结论速览...`。
- **第 4 层前端代码验证**：查阅 [studio.ts](../../apps/platform-web/src/services/evaluation/studio.ts#L1685-L1697) 的 `consumeExpertSseResponse`，发现旧代码在不同轮 `messages` 增量之间直接执行 `rawStreamText += textDelta`，导致前一轮的过渡句和下一轮的 `## ① 结论速览` 在同一行无缝粘连。
- **三点联动修复**：后端 `tools.py` 显式拒绝 `"占位"`/`"placeholder"`/`"todo"`/`"tbd"` 并返回纠错提示；`prompts.py` 禁止在过渡工具轮输出过程性自言自语；前端 `studio.ts` 通过 `lastStreamMessageId` 与 `sawToolBetweenText` 在跨轮正文衔接时自动补插 `\n\n`。

---

### 案例 4：思考 26,799 字后报错 `Tool call limit reached: run limit exceeded (25/24 calls).`

- **第 1 层现象**：用户在 `#16465851` 下仅问了一句“帮我看下这次的结果，到底都为什么失败？”，专家深度思考了 26,799 字后，正文只留下一句冰冷英文报错 `Tool call limit reached: run limit exceeded (25/24 calls).`。
- **第 2 层日志锚定**：经远端 `journalctl` 定位完整身份：`thread_id=f0347d06-bef9-47e9-b057-2d5f68e17350`、`run_id=47aa7559-df0c-4d0a-badd-4d1497c05e1a`，总执行耗时高达 `265,430 ms`（约 265.4 秒）。
- **第 3 层 Trace 24 次工具调用全账本还原**：从 MLflow Trace `tr-bd548598b6312c35eff938502c292f23` 导出全量 Span 序列，发现模型把 24 次调用额度全烧在了“逐题精查 + 翻页 + 零散算数”上：
  - `[01]` `list_diagnosis_skills` + `[04][05]` 连读 2 篇 Skill；
  - `[02]` `read_evidence(overview)` + `[03]` `analyze_run_failures`；
  - `[06]` `inspect_case_definition_and_capabilities`；
  - `[08]–[11]` 逐题拉取 `read_evidence(case:df-resil-01~04)` 共 4 次；
  - `[07], [12]–[13], [15]–[17], [20]–[21]` 累计调用 8 次 `fetch_agent_runtime_logs`（其中单次日志输出达 `24,642` 字符，因后端分页上限 `14000` 被迫再传 `offset=13000` 翻页）；
  - `[14], [18], [19]` 调用 3 次 `fetch_cleaned_agent_trace`（单次瀑布流高达 `99,253` 字符触发截断）；
  - `[22]–[24]` 连续调用 3 次 `calculate` 分别算 3 组数字；
  - 到第 25 次准备继续调用工具时被当场掐死，265 秒内攒下的证据和 2.6 万字思考全部作废。
- **第 4 层源码拆解**：对照 [eval_diagnosis/agent.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py#L153-L157) 与 [execution_budget.py](../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py#L189-L353)，立刻看清四层深层设计缺陷：
  1. **`ToolCallLimitMiddleware(run_limit=24, exit_behavior="end")` 没有软收尾机制**：来自框架的硬截断在达到上限后直接终止图并返回英文错误串，完全绕过了我们自己写的 `disable_tool_calls` + `add_wrapup_instruction` 优雅收尾通道；
  2. **双预算口径打架**：`ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 按**模型调用轮数**预警，而专家每轮常并行发起 4~5 个工具调用，才跑 5~6 轮模型就把 24 次工具限额撞穿，导致预算预警（剩余 `<= 3` 轮）从未有机会生效；
  3. **宏观聚类摘要缺失败原因**：查看 [diagnosis_cleaner.py](../../apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py#L361-L377)，`cluster_run_failures` 返回的 `failing_cases_brief` 只列出了 `failed_metrics` 指标名称，**没带具体的失败 `reason` 和 `error_summary`**，导致专家为了回答“为什么失败”被迫挨个调单题工具；
  4. **单次算术与日志载荷低效**：`calculate(expression: str)` 只能单次算一条公式，且 [studio_router.py](../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py#L1685-L1802) 统一按 `limit=14000` 切片，原始载荷过胖极易诱发二次 `offset` 翻页。

---

## 四、手把手实操实录：`#16465851` 的日志、关键字与 Trace 是怎么一步步挖出来的？

光讲“四层漏斗”概念还不够解渴。这一节直接把案例 4（思考 26,799 字后报错 `Tool call limit reached: run limit exceeded (25/24 calls).`）当时真正敲出去的命令、过滤关键字、原始返回字段和反推逻辑原样摊开。

### 第 1 步：先从用户截图里提取初始线索

用户发来一张前端报错截图，界面上只有 4 个可见信息：

1. **图名**：标题栏显示 `AI 诊断分析师 · Eval Diagnosis` → 对应代码里的 `graph_id = "eval_diagnosis"`；
2. **业务关联短号**：`关联 #16465851` → 它是**被诊断对象**（那场失败评测 Run）的 UUID 前 8 位，**不是**这次专家对话自身的 `thread_id`；
3. **发生时间**：提问时间为当前刚过去几分钟内 → 日志搜索可以直接用近 20 分钟窗口缩小范围；
4. **报错正文**：`Tool call limit reached: run limit exceeded (25/24 calls).` → 一看就是中间件限次拦截。

> **关键认知先立住**：前端只给你 `#16465851`（被测 Run），不给你专家对话的 `thread_id`。要把这次专家执行的日志和 Trace 调出来，**第一跳必须先按“图名 + 时间窗”找专家自己的 `thread_id` 和 `run_id`**，再通过 Trace 里面的工具入参去和 `16465851` 对齐。

---

### 第 2 步：在 `sshmy1` 用 `journalctl` 反查专家身份与耗时

#### 真实执行的命令与关键字

```bash
ssh sshmy1 'journalctl -u agent-runtime-api.service -u agent-runtime-worker.service --since "20 minutes ago" --no-pager | grep "eval_diagnosis" | grep -E "graph.started|graph.completed" | tail -n 10'
```

**为什么要选这几个关键字？**

| 参数 / 关键字 | 作用解释 |
|---|---|
| `-u agent-runtime-api.service -u agent-runtime-worker.service` | 专家图请求入口在 Runtime API，实际跑图节点与模型调用在 Runtime Worker，两份日志必须一起扫 |
| `--since "20 minutes ago"` | 砍掉历史陈年日志，只聚焦刚发生的那一阵 |
| `grep "eval_diagnosis"` | 从大量平台助手、出题专家、`dearflow_agent` 日志里只留下诊断专家图 |
| `grep -E "graph.started\|graph.completed"` | Runtime 在每次图开始和结束都会输出两条标准结构化 JSON 事件：`runtime.graph.started` 与 `runtime.graph.completed` |

#### 命中的真实日志原件（两行直接锁定全部身份）

```json
Dec 01 17:30:43 VM-0-13-debian run_production_service.sh[1133681]: {"schema_version":1,"event":"runtime.graph.started","run_id":"47aa7559-df0c-4d0a-badd-4d1497c05e1a","thread_id":"f0347d06-bef9-47e9-b057-2d5f68e17350","graph_id":"eval_diagnosis","tenant_id":"__default","project_id":"17bc3aa1-5248-4237-874f-ffdcaa327ce5","model_id":"9417eebb-fa77-438c-9123-f882706871d8","request_id":"6edcddfa6c1e407e9c72d956d5188fa6","platform_trace_id":"6edcddfa6c1e407e9c72d956d5188fa6","factory_id":"dd36eb1e-a2e9-435c-91de-568a337f38f3","callback_run_id":"01a230f1-31cb-7552-bea4-fb11a92d97f1"}

Dec 01 17:35:08 VM-0-13-debian run_production_service.sh[1133681]: {"schema_version":1,"event":"runtime.graph.completed","run_id":"47aa7559-df0c-4d0a-badd-4d1497c05e1a","thread_id":"f0347d06-bef9-47e9-b057-2d5f68e17350","graph_id":"eval_diagnosis","tenant_id":"__default","project_id":"17bc3aa1-5248-4237-874f-ffdcaa327ce5","model_id":"9417eebb-fa77-438c-9123-f882706871d8","request_id":"6edcddfa6c1e407e9c72d956d5188fa6","platform_trace_id":"6edcddfa6c1e407e9c72d956d5188fa6","factory_id":"dd36eb1e-a2e9-435c-91de-568a337f38f3","callback_run_id":"01a230f1-31cb-7552-bea4-fb11a92d97f1","outcome":"success","duration_ms":265426.32}
```

从这两行日志里，我们一次性拿齐了所有身份与基础事实：

- **`thread_id`**：`f0347d06-bef9-47e9-b057-2d5f68e17350`（专家对话会话 ID，下一跳查 MLflow Trace 靠它）
- **`run_id`**：`47aa7559-df0c-4d0a-badd-4d1497c05e1a`（本次专家执行自己的 Runtime Run ID）
- **`request_id` / `platform_trace_id`**：`6edcddfa6c1e407e9c72d956d5188fa6`（用于贯穿 Platform API、Runtime、Loki 的全链路请求 ID）
- **精确时间与耗时**：`17:30:43` 启动 → `17:35:08` 结束，`duration_ms: 265426.32`（约 265.4 秒）

> **特别注意一个容易看走眼的点**：`runtime.graph.completed` 上的 `"outcome"` 居然写的是 **`"success"`**！
> 因为 `ToolCallLimitMiddleware(exit_behavior="end")` 在收到第 25 个工具调用请求时，走的是 LangGraph 正常状态跳转（`jump_to="end"` + 插入一条 `AIMessage`），并**没有**抛出未捕获 Python 异常！所以外层 Runtime 认为图“正常走到终点了”。这也是为什么**只看外层日志状态看不出故障原因，必须往下查 MLflow Span**。

---

### 第 3 步：用 `thread_id` 去 MLflow 捞出 `tr-bd548598...` 并核验 `#16465851`

拿到 `thread_id = f0347d06-bef9-47e9-b057-2d5f68e17350` 后，在远端读取 `apps/runtime-service/.env` 中的 `MLFLOW_TRACKING_URI`，运行一段精简的 Python 查询脚本，核心过滤条件是 **`metadata.`mlflow.trace.session` = '<thread_id>'`**：

```python
import os
from dotenv import load_dotenv
load_dotenv("apps/runtime-service/.env")
import mlflow

mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
client = mlflow.tracking.MlflowClient()
exps = [e.experiment_id for e in client.search_experiments()]
traces = client.search_traces(
    locations=exps,
    filter_string="metadata.`mlflow.trace.session` = 'f0347d06-bef9-47e9-b057-2d5f68e17350'",
    max_results=5,
)
print("found traces:", len(traces))
for tr in traces:
    # tr.info.request_id 就是 MLflow Trace ID（例如 tr-bd548598b6312c35eff938502c292f23）
    # tr.info.execution_time_ms 就是总执行毫秒数（265430）
    print("=== Trace:", tr.info.request_id, tr.info.state, tr.info.execution_time_ms)
    spans = sorted(tr.data.spans, key=lambda s: s.start_time_ns)
    tool_idx = 0
    for sp in spans:
        if sp.span_type == "TOOL":
            tool_idx += 1
            inp = str(sp.inputs or "")[:140].replace("\n", " ")
            out = str(sp.outputs or "")[:140].replace("\n", " ")
            print(f"  [{tool_idx:02d}] {sp.name} ({sp.status.status_code}) in={inp} | out={out}")
```

**执行结果直接把四边线索严丝合缝地扣死了**：

1. 返回唯一 Trace：`tr-bd548598b6312c35eff938502c292f23`，状态 `OK`，总耗时 `265430` ms（与日志里的 `265426.32` ms 差 4ms，完全吻合）；
2. `[02] read_evidence`、`[03] analyze_run_failures` 等入参里清清楚楚写着：
   `'run_id': '16465851-b22c-4fa2-a903-2ce5d0102bab'` —— 正式确认这条 Trace 对应的正是前端截图顶栏的 **`#16465851`**；
3. 遍历完 `[01]` 到 `[24]` 所有 `TOOL` Span 后，完整看清了 24 次工具额度是被谁吃掉的：
   - `[01][04][05]`：开场先 `list_diagnosis_skills` 又连读 2 篇 Skill（烧 3 次）；
   - `[02][03][06]`：`read_evidence(overview)` + `analyze_run_failures` + `inspect_case_definition_and_capabilities`（烧 3 次）；
   - `[08]~[11]`：`read_evidence(case:df-resil-01~04)` 逐题拉一遍（烧 4 次）；
   - `[07][12][13][15][16][17][20][21]`：累计 8 次 `fetch_agent_runtime_logs`，其中 `[20]`、`[21]` 带着 `offset=13000` 在翻 `24,642` 字符长日志的下一页；
   - `[14][18][19]`：3 次 `fetch_cleaned_agent_trace`，其中 `[18]` 返回 `trace:df-resil-03#1:waterfall` 总长度达 **`99,253` 字符**导致被后端截断；
   - `[22][23][24]`：连调 3 次 `calculate` 算 3 条表达式，正好凑满 24 次。

### 完整线索映射关系总表（方便记忆）

```text
截图前缀 #16465851 + 图名 eval_diagnosis + 刚发生的 20 分钟窗口
   │
   ▼  journalctl（过滤 eval_diagnosis + graph.started/completed）
thread_id = f0347d06-bef9-47e9-b057-2d5f68e17350
run_id    = 47aa7559-df0c-4d0a-badd-4d1497c05e1a（专家图本次执行 ID）
request_id= 6edcddfa6c1e407e9c72d956d5188fa6
duration  = 265,426.32 ms
   │
   ▼  MLflow search_traces（metadata.`mlflow.trace.session` = thread_id）
Trace ID  = tr-bd548598b6312c35eff938502c292f23（265,430 ms）
Tool Span [02]~[21] 入参出现：'run_id': '16465851-b22c-4fa2-a903-2ce5d0102bab' ✅
```

### 进阶场景：如果没有精确时间点，或者线上高并发干扰极多，怎么精准定位日志？

如果拿到的是一张几天前的旧截图，或者同一秒在线有几十个并发请求，“按最近 20 分钟查 `eval_diagnosis`”就会捞出一堆无关会话。这个时候，页面上的 **`#16465851` 反而是最硬的抗干扰锚点**——因为每次创建专家对话时，后端 [create_expert_thread](../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py#L1856-L1883) 都会把完整的 `eval_run_id` 写入线程元数据 `metadata.ref_id`：

1. **最省事的 UI 路径（零命令行）**：
   - 在抽屉右上角直接点 **`Trace ↗`**（或先点 `历史会话` 切回那次对话再点 `Trace ↗`），前端会调用 `fetchThreadTraces(threadId)` 直接跳到 MLflow 唯一 Trace（例如 `tr-bd548598...`）；或者打开浏览器 F12 Network 面板，看请求 URL `/api/evaluation/studio/experts/threads/{thread_id}/runs/stream` 或列表接口 `/api/evaluation/studio/experts/threads?graph_id=eval_diagnosis&ref_id=<完整run_id>`，直接拿到唯一 `thread_id`。
2. **服务端精确反查路径（100% 抗并发干扰）**：
   - 先用 `#16465851` 在数据库 `eval_runs` 表里反查完整 UUID 与准确创建/结束时间戳：`SELECT id, suite_id, created_at, finished_at FROM eval_runs WHERE id LIKE '16465851%';` → 拿到 `16465851-b22c-4fa2-a903-2ce5d0102bab`；
   - 再按 `metadata.ref_id`（对应 Checkpoint / Thread 表的 `metadata` 字段，或者直接通过 `GET /api/evaluation/studio/experts/threads?graph_id=eval_diagnosis&ref_id=16465851-...`）唯一反查出对应专家会话 `thread_id`；
   - 最后拿着全局唯一的 `thread_id`（或从 `graph.started` 提取的 `request_id`/`platform_trace_id`）去查 `journalctl`、Loki 或 MLflow：
     - `journalctl` 直接过滤 `thread_id` 或 `platform_trace_id`；
     - 前端「链路诊断中心」支持按 `1h / 6h / 24h`（默认 `6h`）拉取极速时间轴，超过 `24h` 可直接点 **`Grafana Explore (深度透视)`** 在 Grafana 右上角任意放宽时间区间搜索 `{job=~"systemd-journal|app-file-logs"} |= "<platform_trace_id>"`。

> **重要提醒**：`链路诊断中心` 的 `极速时间轴` 在旧版本里默认写死了“最近 1 小时”，如果排查发生在 1 小时之前的请求（例如 17:35 的请求 19:01 去查）就会显示空列表；升级后默认 `6h` 且支持切换 `1h / 6h / 24h`（更早日志使用同页面的 `Grafana Explore` 视图）。

---

## 五、针对此案的核心代码优化：Before / After 全景对照

找到病灶后，二期共做了 5 处精准改造（对应 [20261129-eval-experts-industrial-upgrade](../../projects/20261129-eval-experts-industrial-upgrade/README.md) Task 5–7）。下面贴出每一处**改之前 vs 改之后**的真实代码对比，方便对照理解。

### 优化 1：工具调用上限从“硬杀吐英文”改为“提前预警 + 禁工具强收尾”（Task 5）

**文件**：[eval_diagnosis/agent.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py) 与 [execution_budget.py](../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py)

**优化前（Before）**：直接挂 LangChain 内置硬截断，24 次一到第 25 次直接 `jump_to="end"` 并覆盖全文为英文错误：

```python
# apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py
from langchain.agents.middleware import ToolCallLimitMiddleware

middleware = [
    ...,
    ExecutionBudgetMiddleware(
        run_limit=12, warning_calls=3, exit_behavior="end", graph_key=GRAPH_ID
    ),
    ToolCallLimitMiddleware(run_limit=24, exit_behavior="end"),
    ...,
]
```

**优化后（After）**：在 [agent.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py#L152-L158) 切到我们自己的公共中间件 `SoftToolCallBudgetMiddleware`：

```python
# apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py
from runtime_service.middlewares import SoftToolCallBudgetMiddleware

middleware = [
    ...,
    ExecutionBudgetMiddleware(
        run_limit=12, warning_calls=3, exit_behavior="end", graph_key=GRAPH_ID
    ),
    SoftToolCallBudgetMiddleware(
        run_limit=32, warning_calls=5, graph_key=GRAPH_ID
    ),
    ...,
]
```

**`SoftToolCallBudgetMiddleware` 核心实现机制**（位于 [execution_budget.py](../../apps/runtime-service/src/runtime_service/middlewares/execution_budget.py#L404-L535)）：

```python
class SoftToolCallBudgetMiddleware(ToolCallLimitMiddleware):
    state_schema = ToolBudgetState

    def __init__(self, *, run_limit: int | None = None, warning_calls: int = 5, **kwargs) -> None:
        # 关键 1：底层使用 exit_behavior="continue"，不让框架直接一刀切死图执行
        super().__init__(run_limit=run_limit, exit_behavior="continue", ...)
        self.warning_calls = warning_calls

    def before_model(self, state, runtime):
        if self._is_exhausted(state):
            latches, _ = self._tool_notices(state, runtime, reached=True)
            return {"runtime_budget_latches": latches, "runtime_budget_wrapup": True}
        if self._is_approaching(state):
            # 关键 2：剩余 <= 5 次工具调用时提前发预警、写共享 wrapup 标志，与 ExecutionBudgetMiddleware 协同
            latches, _ = self._tool_notices(state, runtime, reached=False)
            return {"runtime_budget_latches": latches, "runtime_budget_wrapup": True}
        return None

    def _delivery_request(self, request: ModelRequest) -> ModelRequest:
        if self._is_exhausted(request.state):
            # 关键 3：触达工具上限后的下一轮，直接禁调工具 + 注入强制简体中文收尾指令
            return add_wrapup_instruction(
                disable_tool_calls(request), TOOL_WRAPUP_INSTRUCTION
            )
        if self._is_approaching(request.state):
            return add_wrapup_instruction(request, TOOL_APPROACHING_INSTRUCTION)
        if request.state.get("runtime_budget_wrapup"):
            return add_wrapup_instruction(request)
        return request

    @hook_config(can_jump_to=["end"])
    def after_model(self, state, runtime):
        prior_exhausted = self._is_exhausted(state)
        last_ai = next((m for m in reversed(state.get("messages", [])) if isinstance(m, AIMessage)), None)
        # 关键 4：如果已在禁用工具的收尾轮，模型仍顽固返回 tool_calls，拒绝执行并给简体中文兜底
        if prior_exhausted and last_ai is not None and getattr(last_ai, "tool_calls", None):
            latches, notices = self._tool_notices(state, runtime, reached=True)
            return {
                "jump_to": "end",
                "runtime_budget_latches": latches,
                "messages": [
                    AIMessage(
                        id=last_ai.id,
                        content="工具调用额度已耗尽；收尾响应仍请求工具，已拒绝执行。本次任务尚未完成。",
                        additional_kwargs={"runtime_budget_notice": notices[0]} if notices else {},
                    )
                ],
            }
        update = super().after_model(state, runtime)
        if update is None:
            return None
        # 若并行工具批次越过上限，将框架生成的英文 ToolMessage 替换为清晰中文收敛提醒
        if update.get("messages"):
            update["messages"] = [
                msg.model_copy(
                    update={"content": "工具调用已达本轮上限，该次调用未执行；请立即停止扩查并基于已有证据输出最终简体中文总结。"}
                ) if isinstance(msg, ToolMessage) else msg
                for msg in update["messages"]
            ]
        return update
```

---

### 优化 2：`cluster_run_failures` 补齐单题失败原因与整体预算保护（Task 6）

**文件**：[diagnosis_cleaner.py](../../apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py#L346-L485)

**优化前（Before）**：只给不通过指标的名称，不给 `reason` 和报错预览，模型只能逐题重新查：

```python
failing_cases_brief.append(
    {
        "case_key": case_key,
        "attempt_idx": c.get("attempt_idx"),
        "status": c.get("status"),
        "error_category": c.get("error_category"),
        "overall_score": c.get("overall_score"),
        "ttft_ms": c.get("ttft_ms"),
        "duration_ms": c.get("duration_ms"),
        "failed_metrics": bad_metrics,  # 只有名字列表，没有 reason！
        "loop_signals": res.get("loop_signals", 0),
        "has_trace": bool(c.get("thread_id") and (c.get("trace_ids") or [])),
    }
)
return { ..., "failing_cases": failing_cases_brief[:40] }
```

**优化后（After）**：每题提取 Top-3 不通过指标的脱敏截断 `reason` + 首条错误工具预览 `error_summary`，并用动态字节预算保证 38 题全失败也不会撑爆 `14,000` 字符分页线：

```python
# 1) 提取不通过指标原因（单题最多 3 条，脱敏 + 截断 <= 180 字符）
if len(bad_metric_details) < 3:
    raw_reason = str(m.get("reason") or "").strip()
    red_reason, _ = redact_text(raw_reason)
    trunc_reason, _ = head_tail_truncate(red_reason, max_chars=180)
    detail_item: dict[str, Any] = {"metric": mname}
    if m.get("score") is not None:
        detail_item["score"] = m.get("score")
    if trunc_reason:
        detail_item["reason"] = trunc_reason
    bad_metric_details.append(detail_item)

# 2) 组装单题 brief 与 error_summary（优先取 error_message/safe_error_summary，否则回落首条出错工具）
brief_item = {
    ...,
    "failed_metrics": bad_metrics,
    "failed_metric_reasons": bad_metric_details,
    ...
}
if err_summary:
    brief_item["error_summary"] = err_summary

# 3) 按 12,500 字符安全线动态分配详情配额，防止 40 题大集群撑爆上下文
detail_budget = max(0, 12500 - base_len - sum(compact_lens))
for item, compact_item, compact_len in zip(raw_items, compact_items, compact_lens):
    full_len = len(json.dumps(item, ensure_ascii=False, default=str)) + 2
    extra = max(0, full_len - compact_len)
    if extra <= detail_budget:
        bounded_failing_cases.append(item)
        detail_budget -= extra
    else:
        # compact_item 带 "reasons_omitted_for_budget": True，保住基础轮廓
        bounded_failing_cases.append(compact_item)
```

---

### 优化 3：`calculate` 升级支持批量表达式 + Prompt 行为纪律（Task 7）

**文件**：[eval_experts_common.py](../../apps/runtime-service/src/runtime_service/services/eval_experts_common.py#L140-L146)、[eval_diagnosis/tools.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py#L215-L223)、[eval_diagnosis/prompts.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py#L13-L21)

**优化前（Before）**：只能一次算 1 条，刚才案例 4 连着烧了 3 次工具调用：

```python
@tool
def calculate(expression: str) -> str:
    """安全数学计算器：用于精确核算退化幅度、Token 降幅、缓存命中率或耗时占比，严禁心算。"""
    return safe_calculate(expression)
```

**优化后（After）**：兼容旧 `expression` 参数的同时，新增批量 `expressions: list[str]`：

```python
@tool
def calculate(
    expression: str = "",
    expressions: list[str] | None = None,
) -> str | dict[str, Any]:
    """安全数学计算器：支持单条 `expression` 或批量 `expressions` 列表（一次算完多个退化幅度/百分比/均值，严禁拆多次调用），严禁心算。"""
    if expressions:
        return {"results": safe_calculate_batch(expressions)}
    return safe_calculate(expression)
```

同时在 [eval_diagnosis/prompts.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py#L13-L21) 收紧三条纪律：
- 常规失败排查**直接调用 `analyze_run_failures`**，不要开场先调用 `list_diagnosis_skills` + 连读多篇 Skill（仅需开方时直读 `<= 1` 篇）；
- 优先直接用 `failing_cases` 里的 `failed_metric_reasons` / `error_summary` 归纳原因，禁止逐题盲目扫 `read_evidence(case:...)` 与循环拉日志；
- 多组算数必须通过 `calculate(expressions=[...])` 一次算完。

---

### 优化 4：`clean_runtime_logs` 去掉空字段并叠加重复日志计数（Task 7）

**文件**：[diagnosis_cleaner.py](../../apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py#L109-L170)

**优化前（Before）**：每条日志都输出 `"event": null, "span_id": null, "duration_ms": null`，上限 100 条、单条 600 字符，极易突破 `14,000` 触发 `offset` 翻页；重复错误被静默丢弃：

```python
def clean_runtime_logs(..., max_entries: int = 100):
    seen_hashes: set[str] = set()
    ...
    trunc_msg, _ = head_tail_truncate(red_msg, max_chars=600)
    if dedup_key in seen_hashes:
        dropped_noise += 1
        return
    clean_extra, e_cnt = sanitize_structured(extra, max_chars=240)
    normalized.append({"timestamp": ts, ..., **clean_extra})
```

**优化后（After）**：剥除空 `None` 字段、控紧 `max_entries=60` / `max_chars=400`，并把重复次数显式记入 `repeat_count`：

```python
def clean_runtime_logs(..., max_entries: int = 60):
    seen_entries: dict[str, dict[str, Any]] = {}
    ...
    trunc_msg, _ = head_tail_truncate(red_msg, max_chars=400)
    existing = seen_entries.get(dedup_key)
    if existing is not None:
        dropped_noise += 1
        existing["repeat_count"] = int(existing.get("repeat_count") or 1) + 1
        return
    compact_extra = {k: v for k, v in extra.items() if v not in (None, "")}
    clean_extra, e_cnt = sanitize_structured(compact_extra, max_chars=200)
    entry = {"timestamp": ts, ..., **clean_extra}
    seen_entries[dedup_key] = entry
    normalized.append(entry)
```

---

### 优化 5：`trace_cleaner` 过滤中间件胶水 `CHAIN` Span（Task 7）

**文件**：[trace_cleaner.py](../../apps/runtime-service/src/runtime_service/observability/trace_cleaner.py#L190-L234)

**优化前（Before）**：只过滤不到 2ms 的 4 个 LangGraph 基础节点，中间件切面 Span（如 `ExecutionBudgetMiddleware.before_model`、`PatchToolCallsMiddleware` 等）大量挤占 `waterfall[:80]`：

```python
def _is_noise_span(name: str, span_type: str, duration_ms: float, status: str) -> bool:
    if status.upper() == "ERROR":
        return False
    if span_type.upper() == "CHAIN" and duration_ms < 2.0 and name in {
        "ChannelWrite", "RunnableSequence", "RunnableLambda", "_write",
    }:
        return True
    return False
```

**优化后（After）**：保留全部根 Span、`CHAT_MODEL`/`LLM`、`TOOL` 和报错 Span，过滤非错快速内部 `CHAIN` 与中间件钩子，同时收敛 `waterfall[:50]` / `events[:15]` 并省略 `"parent_id": null`：

```python
def _is_noise_span(
    name: str, span_type: str, duration_ms: float, status: str, *, parent_id: str | None = None,
) -> bool:
    if status.upper() == "ERROR" or span_type.upper() != "CHAIN":
        return False
    if duration_ms < 2.0 and name in {
        "ChannelWrite", "RunnableSequence", "RunnableLambda",
        "RunnableCallable", "RunnablePassthrough", "_write",
    }:
        return True
    if parent_id is not None and (
        duration_ms < 15.0
        or (
            duration_ms < 50.0
            and any(m in name for m in (
                "before_model", "after_model", "wrap_model_call",
                "before_agent", "after_agent", "PatchToolCallsMiddleware",
            ))
        )
    ):
        return True
    return False
```

---

## 六、给研发的日常自检清单

下次遇到评测中台或专家 Agent 表现反常时，可以按下面 6 步直接动手：

1. **先抓 3 个 ID**：截图上的 `Request ID`、`#8位短号`、报错原始文案；HTTP 状态码分清是 `404`（权/资源）还是 `400`（参数/白名单）。
2. **先看 `journalctl` 再下结论**：同一时间窗检查 `agent-platform-api` 与 `agent-runtime-worker`，确认真实 `thread_id`、`run_id`、实际执行耗时和模型重试次数。
3. **看到 Runtime `:8123` 报 `401` 就切 MLflow**：不要在受保护端口瞎试认证头，用 `MLFLOW_TRACKING_URI` 配合 `MlflowClient` 直接读 Trace Span。
4. **Trace 先看账本再看正文**：先统计每个 `CHAT_MODEL` Span 的 `finish_reason` / `tool_calls` 入参和每个 `TOOL` Span 的返回字符数，再决定读哪一轮的完整文本。
5. **动手改前全仓 `grep` 一遍前缀/常量**：尤其是 `[上下文关联ID:`、`limit=14000`、`exit_behavior` 这类被多方共用的协议边界。
6. **区分“模型犯懒/漂移”与“架构没兜住”**：模型乱传 `"占位"` 要靠后端工具 Schema 拒收 + Prompt 约束，但 265 秒硬爆 `Tool call limit reached` 则是预算中间件缺软收尾与聚类信息不够导致的结构性缺陷，必须从平台机制根治。
