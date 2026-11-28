# 专题 11：AI 诊断分析师（Eval Diagnosis）能力升级、真实链路日志清洗与优化指导方案

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：Task 11.1–11.6 编码、三端单测、类型检查、生产构建及多轮 `/browser` 全链路真实问答复验与 5 张关键步骤截图留存全部通过，未部署生产）**
> 改动分级：**链路改动（跨 `platform-api` 内部取证/清洗桥、`runtime-service` `eval_diagnosis` Graph 与 Skills 体系、`platform-web` 多入口诊断穿透与建议卡联动）**

---

## 1. 业务背景与当前能力盘点（现状介绍）

在专题 01–10 中，平台已经建成了评测题库（`eval_suites` / `eval_cases`）、AI 出题专家（`eval_copilot`，含 4 篇 Skills + 资料读取 + 试跑修复闭环）、并发打擂引擎（`apps/eval-runner`，产出 7 维评分、SSE TTFT、工具白盒事件与产出物证据）、横向对比 PK（`ComparisonPkDialog.vue`）以及定时巡检告警闭环。

**当前 AI 诊断分析师（`eval_diagnosis`）已具备的基础：**
- 运行载体已就位：作为独立 LangGraph 注册于 `apps/runtime-service/langgraph.json` 与 `apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`，复用 `eval_shared.build_eval_expert_graph`（包含统一模型路由、预算/超时控制、PII 中间件与 Langfuse/MLflow 追踪）。
- 交互抽屉已复用：`platform-web` 的 `EvaluationExpertDrawer.vue`（`kind="eval_diagnosis"`）支持在打擂任务大厅展开单场运行后呼出，具备多轮流式对话、历史会话保存与模型切换能力。
- 最小静态取证桥已接通：通过 `read_evidence(run_id, ref, offset)` 经 HMAC 调用 `POST /api/evaluation/internal/diagnosis-evidence`，可分页读取 PostgreSQL 中 `eval_runs` 与 `eval_run_cases` 的静态结果快照（`overview`、`list_cases`、`case:<case_key>`，按 `14000` 字符切片）。

### 当前 Agent 存在的 7 大核心能力不足（代码事实核查）

对照现有代码实现与真实排障需求，当前 `eval_diagnosis` 仍停留在“静态成绩单播报员”水平，距离“能拿真实链路日志做数据清理分析、懂系统优化、能与研发深度讨论改造方案”存在以下 7 项明确缺口：

| 序号 | 能力维度 | 代码现状（已核实事实） | 对用户的实际影响 |
|---|---|---|---|
| **1** | **优化知识体系（Skills）** | `eval_diagnosis/agent.py` 全文仅 62 行，`SYSTEM_PROMPT` 只有 8 行规则；仅列出了 `infra_error` 与三层 Gap 名词，没有任何 `skills/` 目录或按需加载机制。 | 只能贴出“这是 `reasoning_gap`”，无法针对 Prompt 结构、Tool Docstring、RAG 切片重排、上下文窗口或模型路由给出具体、可执行的改造方案与利弊分析。 |
| **2** | **真实 Agent 链路日志获取** | 虽然 `eval_run_cases` 已落库 `thread_id` 与 `trace_ids_json`，且平台已有 MLflow `project-{project_id}` Span 树、`runtime_gateway.get_thread_run_diagnostics`、`ObservabilityService`（Loki）及 `eval_run_logs` 表，但 `eval_diagnosis` **全部未接入**。 | 专家看不到 LLM/Tool/Retriever 各 Span 的耗时瀑布流、中间步骤报错、模型重试/限流记录、死循环触发点，也看不到 Loki 系统错误日志，排障全靠猜。 |
| **3** | **链路日志数据清理与聚合** | `read_diagnosis_evidence_slice` 仅将 `EvalRunCase` 原始 JSON `json.dumps` 后按 `14000` 字符硬切；无噪声剔除、无敏感信息脱敏、无重复消息折叠、无统计聚类。 | 一旦面对几十个 Span 或超长工具输出，不仅反复 `offset` 翻页迅速耗尽 `run_limit=24` 预算，还会被冗余历史消息淹没上下文，或暴露未脱敏片段。 |
| **4** | **多场 PK 与题库定义核对** | 没有接入 `studio_service.compare_runs`，也无法查询 `EvalSuiteVersion.frozen_cases_json` 原题定义和目标 Graph 真实可用工具列表。 | 用户问“为什么新模型/新 Prompt 分数掉了或 TTFT 变慢”时无法横向对比；面对假失败时也分不清是“Agent 缺陷”还是“考题期望/工具名写错了”。 |
| **5** | **全局失败聚类与数值计算** | 缺少批量扫描聚合工具，也缺少 `eval_copilot` 同款的 `calculate` AST 安全计算器。 | 多题批量失败时只能一题题盲查，无法识别共性根因（如 80% 失败集中在同一工具报错）；计算退化比例、缓存命中率或 TTFT 涨幅时容易大模型心算出错。 |
| **6** | **指导优化与协同讨论机制** | 输出格式自由散漫，无结构化“根因 → Diff 改法 → Tradeoff → 验证方案”对话脚手架，也无法沉淀优化清单转交出题专家补建回归。 | 只能单向给泛泛建议（“建议优化提示词”），缺少可直接讨论取舍的 Concrete Diff，无法形成“诊断 → 讨论改法 → 回归验证”闭环。 |
| **7** | **前端上下文穿透与工程健壮性** | 仅支持在 `RunResultsPanel` 展开单场 Run 后点诊断（只传 `run_id`）；`ComparisonPkDialog.vue` 与单题取证区缺少呼出入口；`capabilities.py` 漏注册 `eval_diagnosis`，工具也未统一开启 `handle_tool_error=True`。 | 看横向 PK 弹窗或某道具体失败题时无法一键带着 `case_key` / `baseline_run_id` 找专家深挖；局部工具异常时缺乏友好容错说明。 |

---

## 2. 期望的业务使用过程

1. **一键带着上下文呼出诊断**：研发在「打擂大厅」看到某场评测失败或 TTFT 飙升、在「单题白盒取证」看到某个 Case 死循环、或在「横向对比 PK 弹窗」发现新版退化时，点击「AI 白盒诊断」，自动把当前 `run_id`（及可选 `case_key` 或 `baseline_run_id`）带入专家会话。
2. **先聚类后深挖，自动获取并清理真实链路日志**：
   - 诊断专家先加载全局失败聚类（`analyze_run_failures`）或两场对比数据（`compare_eval_runs`），快速锁定异常集中点；
   - 再针对关键失败用例调用 `fetch_cleaned_agent_trace` 与 `fetch_agent_runtime_logs`，后端**先完成敏感脱敏、冗余历史消息折叠、系统噪音剔除与 Span 瀑布流计算**，把干净、紧凑的链路证据交给专家；
   - 如需核查特定节点输入输出，专家按 `span_id` 分页精读清洗后的局部详情，并对照 `inspect_case_definition_and_capabilities` 排除考题配置误伤。
3. **加载优化知识库，输出可落地的 Agent 改造方案并与用户讨论**：
   - 专家按需加载 `eval_diagnosis/skills/*.md` 中的优化知识（如 Prompt 结构重构、Tool Docstring 自愈改造、RAG 重排调优、TTFT/前缀缓存优化），给出**有真实 Span 证据支撑的归因结论 + 具体 Agent 改造方案（含 Before/After Prompt、Tool Schema 或配置 Diff）+ 副作用评估**；
   - 用户可以继续围绕改法与专家多轮探讨（例如“加了这个约束会不会影响正常多轮对话？”“这段新 Prompt 怎么改能顺便压低 Token？”），专家结合同评测集历史运行与已有通过用例推演利弊。
4. **聚焦优化沉淀与回归复测**：讨论达成共识后，专家可输出结构化 Agent 优化建议卡（支持一键复制完整改造清单与 Prompt/参数 Diff），由研发修改被测 Agent 后重新发起打擂验证前后对比效果。

---

## 3. 架构设计与核心升级方案

```mermaid
flowchart LR
    User["研发 / 评测人员\n(单场 Run / 单题 Case / PK 弹窗)"] --> Drawer["EvaluationExpertDrawer.vue\n(eval_diagnosis 模式 + 上下文穿透 + 优化建议卡)"]
    Drawer --> DiagAgent["eval_diagnosis Graph\n(DeepAgentState + 按需 Skills + 10 项只读/分析工具)"]

    DiagAgent -->|1. 学诊断与优化知识| Skills["list_diagnosis_skills / read_diagnosis_skill\n(6 篇结构化优化方法论 Skill)"]
    DiagAgent -->|2. 静态结果/聚类/对比/题库| StatTools["read_evidence / analyze_run_failures\ncompare_eval_runs / list_suite_run_history\ninspect_case_definition_and_capabilities"]
    DiagAgent -->|3. 真实链路与系统日志| TraceTools["fetch_cleaned_agent_trace\nfetch_agent_runtime_logs"]
    DiagAgent -->|4. 精确计算与收敛卡片| LocalTools["calculate / emit_optimization_plan"]

    StatTools & TraceTools -->|"X-Eval-Signature (HMAC)\n仅限当前 project_id 授权资产"| Bridge["platform-api\n/api/evaluation/internal/diagnosis-*"]

    Bridge --> CleanPipe["TraceLogCleaner 确定性清洗引擎\n脱敏 · 去重折叠 · 降噪 · 瀑布流 · 边界截断"]
    CleanPipe --> PG[("PostgreSQL\neval_runs / eval_run_cases\neval_run_logs / frozen_cases")]
    CleanPipe --> MLflow["MLflow Trace Store\n(project-{target_project_id} Span 树)"]
    CleanPipe --> Loki["Loki / Runtime Diagnostics\n(跨服务结构化日志 & 异常快照)"]
```

### 3.1 `eval_diagnosis` 专用领域知识库（`skills/` 按需加载）

延续 `eval_copilot/skills/` 的渐进披露设计，在 `apps/runtime-service/src/runtime_service/services/eval_diagnosis/skills/` 下建设 **6 篇模块化诊断与优化指南**，配合 `list_diagnosis_skills` 与 `read_diagnosis_skill(topic)` 由专家按当前故障形态按需加载，不撑爆基础 `SYSTEM_PROMPT`：

| Skill 主题标识 | 覆盖知识与优化方法论 | 触发加载场景 |
|---|---|---|
| `trace-and-log-analysis` | 四步漏斗取证法（全局聚类 → 瀑布定位 → 局部 Span → 系统日志）、MLflow Span 类型（`CHAIN`/`LLM`/`TOOL`/`RETRIEVER`）与 `SpanEvent` 解读、四维异常分层（`fail` / `runtime_error` / `stream_timeout` / `eval_error`）判据 | 每次开始诊断或读取 `fetch_cleaned_agent_trace` / `fetch_agent_runtime_logs` 前 |
| `three-layer-rca-and-case-audit` | 严格区分 `infra_error`、`eval_artifact_issue`（考题/断言/工具名写错或裁判误判）、`data_gap`、`retrieval_gap`、`reasoning_gap` 的核查清单与防甩锅红线 | 需要给出最终归因定性、怀疑题目或裁判自身有问题时 |
| `prompt-and-instruction-tuning` | Prompt 结构工程（约束前置、Lost-in-the-Middle 规避）、澄清触发与防盲猜规则、多轮改口终态覆盖指令、间接注入防护（Data vs Instruction 分离）、**Before/After Prompt Diff 写法** | 归因为 `reasoning_gap` 中的指令遵循偏差、未主动追问、被注入或回答偏离时 |
| `tool-and-execution-hardening` | Tool Docstring 精准化模板（适用范围+反例+参数约束）、Schema 收敛、自愈型工具错误返回设计、死循环（`loop_signals >= 3`）断路与参数去重改造 | 出现 `ToolCorrectness`/`ArgumentCorrectness`/`tool_constraints` 失败或工具死循环时 |
| `rag-data-and-retrieval-tuning` | `data_gap`（补全结构化 FAQ/表格规整/上下文夹具）vs `retrieval_gap`（Chunk 大小与重叠、多轮指代 Query 改写、Top-K 与 Rerank 重排、元数据过滤放宽）决策树 | 涉及 `Faithfulness`、`ContextualRecall`、`ContextualPrecision`、`retrieved` 失败时 |
| `latency-cost-and-model-routing` | 启动阶段（`factory.mcp_tools`/工作区）vs 推理首字（`reasoning_tokens`/大输入）拆解、Tool 输出 Head+Tail 截断控 Token、前缀缓存（Prompt Cache）稳定性保持、分级模型路由与温度对比 | 用户关注 TTFT 偏高、整体耗时慢、Token/费用激增或 PK 性能退化时 |

### 3.2 真实链路日志获取与「TraceLogCleaner」确定性清洗管道

直接把原始 MLflow JSON 或 Loki 原始日志丢给诊断模型是工程大忌（单次多轮对话 Trace 可达数 MB 且包含冗余历史状态与敏感信息）。本专题在后端桥（`platform-api` + `runtime-service` 诊断查询模块）落地下述 **6 步确定性数据清理引擎**，确保交给 Agent 的日志“干净、紧凑、可溯源”：

1. **安全脱敏（Redaction）**：对所有 Span 属性、输入输出及 Loki 消息体执行统一正则与键名掩码（覆盖 `sk-` / Bearer Token / `api_key` / `secret` / 签名 URL 查询参数 / 邮箱与手机号 / 本地绝对路径前缀），并统计 `redacted_count`。
2. **结构噪声剔除（Noise Stripping）**：
   - 自动剥离 `_runtime_chain_state` 引用占位符、`RunnableSequence` / `ChannelWrite` 等纯框架透传空节点、SSE 心跳及 `loki/api/v1/query` 自身回声日志；
   - 清理 `observation_id` 等仅用于内部遥测的冗余字段（保留短序号与业务有意义的 `span_id`）。
3. **多轮消息历史去重折叠（Delta Message Folding）**：
   - 同一线程多轮 LLM Span 中，`messages` 列表每轮都会重复携带前几轮全量上下文。清洗器按 `span_id` 顺序计算消息哈希前缀，对已出现过的历史轮次折叠为 `[已折叠前 N 条历史消息，约 X tokens]`，仅保留本跳新增 `Human` / `Tool` / `AI` 增量与系统提示词变更点。
4. **有界截断与锚点保留（Bounded Head+Tail Truncation）**：
   - 工具返回值、检索切片与模型长输出超过单段预算（默认 `1500` 字符）时，保留首尾关键内容并标注 `[已截断，原始长度 N 字符]`，同时保留该 `span_id` 供专家按需调用 `focus="span_detail"` 分页精读。
5. **耗时瀑布流与异常信号计算（Waterfall & Signal Extraction）**：
   - 自动计算每个 Span 的 `start_offset_ms`、`duration_ms`、`pct_of_total`、识别 **Top-5 最耗时 Span** 与 **首个异常 Span 因果链**；
   - 提取连续相同 `(tool_name, args_digest)` 重复调用模式（Loop 证据）、逐轮 `input_tokens` / `cache_read_tokens` / `reasoning_tokens` 变化曲线（定位前缀缓存失效或上下文膨胀拐点）。
6. **跨源时间窗关联（Cross-Source Correlation）**：
   - 基于 `EvalRunCase.thread_id` 与 `trace_ids_json` 关联 MLflow 实验 `project-{target_project_id}` 内的 Span 树；
   - 提取对应 `platform_trace_id` / `execution_request_id` 与精确时间窗口（Case 起止前后各留 `120s` 缓冲），拉取 Loki（或本地固定日志文件）与 `eval_run_logs` 调度日志并按时间戳混排清洗。

### 3.3 `eval_diagnosis` 升级版完整工具矩阵（10 项只读/分析工具）

| 工具名 | 权限与数据源 | 核心职责与调用参数 |
|---|---|---|
| `list_diagnosis_skills` / `read_diagnosis_skill(topic)` | 内置 Skill 文档（只读） | 列举并按主题读取 6 篇诊断与优化指南正文（有界截断）。 |
| `read_evidence(run_id, ref="overview", offset=0)` | PostgreSQL `eval_runs` / `eval_run_cases` | 增强既有工具：`overview` 补充 7 维均值、TTFT P50/P95/P99、死循环率与异常分层统计；`list_cases` 支持 `status` / `error_category` 过滤；`case:<key>` 返回单题成绩与白盒概要。 |
| `analyze_run_failures(run_id)` | 后端批量聚类引擎（只读） | **新增**：一键扫描整场 Run 所有非 `completed` 用例，按「失败指标分布 × `error_category` × 高频报错工具 × 耗时/Token 异常分布」输出全局聚类诊断摘要。 |
| `fetch_cleaned_agent_trace(run_id, case_key, attempt_idx=1, focus="waterfall", span_id="", offset=0)` | **MLflow Trace 树 + Runtime Diagnostics**（经 `TraceLogCleaner` 清洗） | **新增核心链路工具**：<br>• `focus="waterfall"`：返回清洗后的 Span 耗时瀑布流、启动阶段耗时、逐轮 Token/缓存曲线、工具序列与循环/重试信号；<br>• `focus="errors"`：聚焦报错/超时/重试 Span 及其前后文；<br>• `focus="span_detail"`：按 `span_id` 与 `offset` 分页精读清洗脱敏后的单节点输入/输出正文。 |
| `fetch_agent_runtime_logs(run_id, case_key="", level="WARN_ERROR", source="all", offset=0)` | **Loki 系统日志 + `eval_run_logs`**（经清洗脱敏） | **新增核心日志工具**：按 Run/Case 关联的 `platform_trace_id` / `execution_request_id` / `thread_id` 在限定时间窗内拉取 `platform-api`、`runtime-service` 与 `eval-runner` 结构化日志，清理回声与脱敏后返回关键告警/报错轨迹。 |
| `inspect_case_definition_and_capabilities(run_id, case_key="")` | `EvalSuiteVersion.frozen_cases_json` + 目标 Graph 能力目录 | **新增核对工具**：查看冻结考题原定义（`turns`、`simulation`、`expectations`、`metrics`）与目标 Graph 真实开放工具集，排查考题自身约束误配或断言过苛问题。 |
| `compare_eval_runs(baseline_run_id, candidate_run_id)` | `studio_service.compare_runs` | **新增对比工具**：横向对比两场 Run 的 `regressed` / `improved` 用例、7 维指标 Delta、TTFT P95 与费用/Token 差异。 |
| `list_suite_run_history(run_id_or_suite_id, limit=10)` | PostgreSQL `eval_runs` | **新增趋势工具**：查看同评测集近期运行历史（版本、模型、通过率、TTFT P95、成本），识别退化拐点与偶发波动。 |
| `calculate(expression)` | 本地 AST 计算器 | 精确核算退化比例、Token 降幅、缓存命中率与耗时占比，严禁大模型心算。 |
| `emit_optimization_plan(title, root_cause_layer, summary, action_items, tradeoffs, verification_focus)` | 本地结构化输出（无副作用） | 在讨论收敛后生成标准化的 Agent 优化方案结构（含 Prompt/Tool/RAG/路由与配置 Diff、副作用评估与建议复测重点），供前端渲染为可一键复制的行动卡片。 |

### 3.4 交互规范与优化讨论机制（从“报告机器”升级为“工程顾问”）

1. **5 段式可讨论诊断框架**（写入 `SYSTEM_PROMPT`）：
   - **① 定性与证据锚点**：明确归属（`infra_error` / `eval_artifact_issue` / `data_gap` / `retrieval_gap` / `reasoning_gap`），所有事实必须引用工具返回过的精确 `reference` 或 `span_id`；
   - **② 真实链路还原**：用清洗后的 Span 瀑布流与日志事件讲清“第几轮、哪个节点耗时/报错/死循环/缓存失效”；
   - **③ 具体 Agent 改造处方（Concrete Diff）**：禁止只说“优化 Prompt / 调整检索”，必须结合当前业务场景与工具清单给出可直接落地的 Prompt 文本改法、Tool Docstring/Schema 片段、RAG 参数建议或模型路由策略；
   - **④ 权衡与回归风险分析（Tradeoff）**：说明改法可能带来的副作用（如增加交互轮次、升高 TTFT、误伤已有通过用例），主动提出讨论问题；
   - **⑤ 下一步验证建议**：引导用户确认改造方向，讨论成熟后调用 `emit_optimization_plan` 输出可复制优化方案卡，供研发改完 Agent 后重跑对比。
2. **严守只读与职责单一红线**：
   - `eval_diagnosis` 聚焦**诊断与优化被测 Agent 本身**，严格只读，绝不修改题库数据、绝不改分、绝不自动更改线上 Agent 配置；
   - `inspect_case_definition_and_capabilities` 仅用于只读核查“是不是考题断言/工具名写错导致的假失败”，避免在假失败上误导研发乱改 Agent；若确实是考题瑕疵，明确指出后提示用户自行或前往出题专家处理即可；若发现被测 Agent 真实能力缺陷，绝不建议通过放宽指标或删除断言来“洗白分数”。

---

## 4. 可验收任务拆解（Task 11.1 – Task 11.6）

### Task 11.1：建设 `TraceLogCleaner` 数据清理发动机与跨源日志/Trace 取证服务

为了在不撑爆模型上下文且严守脱敏隔离的前提下拿到真正的 Agent 链路与系统日志，需在后端实现可复用的确定性清理管道与跨源查询适配（复用 `runtime_service.observability.query`、`platform_assistant.logs` 与 `studio_service`）。

**状态：** 已完成（done）。
**完成标准：** 实现 `TraceLogCleaner`（脱敏、去噪、历史消息折叠、Head+Tail 截断、Span 瀑布流与异常聚类），打通 MLflow Span 树读取与 Loki/`eval_run_logs` 关联读取，并通过单元测试验证大 Trace 压缩、敏感信息掩码及跨项目 `403/404` 隔离。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py`、`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`、`apps/platform-api/src/platform_api/modules/runtime_gateway/`、`apps/runtime-service/src/runtime_service/observability/trace_cleaner.py`、`apps/runtime-service/src/runtime_service/observability/query.py`、`apps/runtime-service/src/runtime_service/http/diagnostics.py`、`apps/platform-api/tests/test_evaluation_diagnosis.py`。

- [x] 实现确定性清洗引擎：敏感字段/正则脱敏（Key/Token/PII）、`_runtime_chain_state`/心跳去噪、多轮重复 `messages` 前缀增量折叠、Head+Tail 有界截断、Span 耗时瀑布流与连续重复工具循环段检测。
- [x] 在 `runtime-service` / `runtime_gateway` 补齐按 `project_id + thread_id + run_id`（即被测 `trace_ids`）受控读取清洗后 MLflow Span 概要与按 `span_id` 分页读取局部明细的内部查询能力（带 `12s` 超时与降级回退，并在控制面通过 `asyncio.gather` 并发拉取多 `trace_id` 消除串行超时）。
- [x] 在 `platform-api` 打通 `eval_run_logs` 与 `platform_assistant.logs` / `ObservabilityService`（Loki/固定日志文件）时间窗对齐查询，过滤回声与无害心跳后统一产出可溯源条目。
- [x] 补充单元测试覆盖脱敏、折叠压缩、Span 瀑布排序、MLflow 不可用降级与跨项目越权拒绝。

**开发与验证进度：** 已完成编码与单测（`test_evaluation_diagnosis.py` 与 `test_eval_experts.py::test_trace_cleaner_folds_history_redacts_and_detects_loops` 通过），并在本地栈实测完成 3 个远端 MLflow Trace 并发拉取与清洗。

---

### Task 11.2：补齐 `platform-api` 诊断内部 HMAC 接口族

扩展现有的单接口 `/api/evaluation/internal/diagnosis-evidence`，为诊断专家补齐全局失败聚类、清洗后链路读取、系统日志读取、对比 PK、历史趋势与题库/能力核对接口。

**状态：** 已完成（done）。
**完成标准：** 控制面提供完整 `diagnosis-*` 内部 HMAC 接口，全部强制校验 `project_id` 归属（`run.owner_project_id == project_id`）及 `X-Eval-Signature` 签名，且加入 `auth_context.py` 免 Bearer 鉴权白名单，通过 FastAPI 集成单测。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`、`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`、`apps/platform-api/src/platform_api/entrypoints/http/middleware/auth_context.py`、`apps/platform-api/tests/test_evaluation_diagnosis.py`。

- [x] 增强 `POST /api/evaluation/internal/diagnosis-evidence`：`overview` 返回统计信息，`list_cases` 支持 `status_filter`/`error_category_filter` 过滤；新增 `POST /api/evaluation/internal/diagnosis-cluster` 实现整场失败聚类分析。
- [x] 新增 `POST /api/evaluation/internal/diagnosis-trace`：按 `run_id + case_key + attempt_idx + focus + span_id + offset` 并发拉取并合并经过 `TraceLogCleaner` 清洗的真实 MLflow Trace 瀑布、报错链或局部 Span 详情。
- [x] 新增 `POST /api/evaluation/internal/diagnosis-logs`：按 `run_id`（可选 `case_key`、`level`、`source`、`offset`）拉取清理后的 `eval_run_logs` + Loki 结构化运行日志。
- [x] 新增 `POST /api/evaluation/internal/diagnosis-compare`、`POST /api/evaluation/internal/diagnosis-history` 与 `POST /api/evaluation/internal/diagnosis-case-context`（查询冻结考题原定义及目标 Graph 真实工具能力清单）。
- [x] 补充权限隔离（跨项目拒绝 `404`）、HMAC 验签失败 `403` 及全量接口与 `auth_context` 免 Bearer 放行单元测试并全部通过。

**开发与验证进度：** 已完成编码与单测验证（`apps/platform-api/tests/test_evaluation_diagnosis.py` 与 `test_evaluation_studio.py` 合计 `7 passed`）。

---

### Task 11.3：构建 `eval_diagnosis` 专用 6 篇优化知识库（Skills）

将三层 Gap 归因方法论、真实链路分析规范及 Prompt/Tool/RAG/TTFT 四大领域工程优化知识沉淀为模块化 Markdown Skill 包，让诊断专家有系统性的优化知识底座。

**状态：** 已完成（done）。
**完成标准：** 建立 `eval_diagnosis/skills/` 目录与 6 篇高质量实战优化指南，实现 `list_diagnosis_skills` 与 `read_diagnosis_skill` 工具及路径穿越防护单测。
**涉及位置：** `apps/runtime-service/src/runtime_service/services/eval_diagnosis/skills/*.md`、`apps/runtime-service/src/runtime_service/services/eval_shared.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`、`apps/runtime-service/tests/services/test_eval_experts.py`。

- [x] 编写 `trace-and-log-analysis.md`、`three-layer-rca-and-case-audit.md`、`prompt-and-instruction-tuning.md`、`tool-and-execution-hardening.md`、`rag-data-and-retrieval-tuning.md`、`latency-cost-and-model-routing.md` 共 6 篇指南。
- [x] 在 `eval_shared.py` 抽取共享 `list_package_skill_topics` / `read_package_skill_content` 并挂载为 `list_diagnosis_skills` 与 `read_diagnosis_skill(topic)` 工具，在 `test_eval_experts.py` 补齐技能列表、正文读取与非法路径拦截单测。

**开发与验证进度：** 已完成编码与单测验证（`test_diagnosis_skills_and_capabilities` 通过）。

---

### Task 11.4：全面升级 `eval_diagnosis` Graph 工具链、能力注册与讨论式提示词

重构 `apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`，补齐 11 项只读/分析工具、统一容错、注册能力声明并升级为 5 段式可讨论工程顾问提示词。

**状态：** 已完成（done）。
**完成标准：** `eval_diagnosis` 具备完整 11 工具闭环、启用 `DeepAgentState` 与 `handle_tool_error=True`、补齐 `capabilities.py` 声明，在无实时平台数据时仍可通过 schema-only 与 Mock 单测。
**涉及位置：** `apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`、`apps/runtime-service/src/runtime_service/services/eval_shared.py`、`apps/runtime-service/src/runtime_service/runtime/capabilities.py`、`apps/runtime-service/tests/services/test_eval_experts.py`。

- [x] 在 `eval_diagnosis/agent.py` 实现并挂载全部 11 项只读工具：`list_diagnosis_skills`、`read_diagnosis_skill`、`read_evidence`、`analyze_run_failures`、`fetch_cleaned_agent_trace`、`fetch_agent_runtime_logs`、`inspect_case_definition_and_capabilities`、`compare_eval_runs`、`list_suite_run_history`、`calculate`、`emit_optimization_plan`（均为 `handle_tool_error=True`，使用 `OptimizationActionItem` TypedDict 约束行动项字段）。
- [x] 重构 `SYSTEM_PROMPT`：确立“先聚类后深挖 → 读优化 Skill → 引用真实 Span/日志编号 → 给 Concrete Diff + Tradeoff → 主动引导讨论与复测”工作流与严格只读反洗白红线。
- [x] 在 `apps/runtime-service/src/runtime_service/runtime/capabilities.py` 补齐 `eval_diagnosis: ()` 条目；加固 `eval_shared.py`：`safe_calculate` 支持 `abs/round/min/max` 并将解析异常转为 `ToolException`、`ToolCallLimitMiddleware` 调优为 `run_limit=48, exit_behavior="end"`、内部请求超时调优至 `30s`。
- [x] 补充完整单元测试覆盖各工具参数构造、计算器异常拦截、MLflow Span 清洗与冷加载检查（`test_eval_experts.py` + `test_mlflow_tracer.py` 共 `15 passed`）。

**开发与验证进度：** 已完成编码、单测与本地 `runtime-api`/`runtime-worker` 重载实测。

---

### Task 11.5：升级前端 `platform-web` 诊断多入口穿透、快捷脚手架与优化建议卡联动

打通用户从单场、单题、对比 PK 弹窗无缝进入深度诊断讨论的体验，并在诊断抽屉内渲染结构化 Agent 优化建议卡（支持一键复制改造方案与 Diff）。

**状态：** 已完成（done）。
**完成标准：** `EvaluationExpertDrawer.vue`、`ComparisonPkDialog.vue`、`RunEvidenceDetail.vue` 与 `EvaluationStudioPage.vue` 支持结构化上下文穿透（`runId` / `caseKey` / `baselineRunId`）及优化建议卡渲染与复制；`vue-tsc --noEmit`、Vitest 单测与构建全部通过。
**涉及位置：** `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`、`apps/platform-web/src/modules/evaluation/components/ComparisonPkDialog.vue`、`apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue`、`apps/platform-web/src/modules/evaluation/components/RunResultsPanel.vue`、`apps/platform-web/src/modules/evaluation/EvaluationStudioPage.vue`、`apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`、`apps/platform-web/src/modules/evaluation/EvaluationStudioPage.spec.ts`。

- [x] 扩展 `handleExpertDrawer` 与 `EvaluationExpertDrawer.vue` 接收可选上下文对象（`runId`、`caseKey`、`baselineRunId`），在诊断抽屉副标题与快捷指令中精准注入上下文标识。
- [x] 在 `RunEvidenceDetail.vue` 单题卡片新增「🔬 深挖 Trace 诊断」按钮；在 `ComparisonPkDialog.vue` 新增「🩺 AI 诊断分析 PK 退化」入口。
- [x] 在诊断模式下升级 4 个高频快捷按钮（全局失败聚类归因、单题 Trace 瀑布剖析、TTFT/Token/缓存瓶颈排查、PK 版本退化对比）。
- [x] 在消息气泡区新增结构化「Agent 优化行动建议卡」渲染（兼容中英多键名归一化并支持非 HTTPS 降级一键复制改造方案/Prompt Diff）。
- [x] 补充 Vitest 单测覆盖诊断上下文注入、中文键名行动卡归一化与渲染（`EvaluationStudioPage.spec.ts` `6 passed`），通过 `vue-tsc --noEmit`（0 错）与 `vite build` 生产构建。

**开发与验证进度：** 已完成编码、单测、类型检查与构建验证。

---

### Task 11.6：本地全栈真场景端到端验收（测试用例转化 + `/browser` 真实问答与关键步骤截图）

将本专题全部新增能力转化为可执行端到端测试用例（`TC-11-01` 至 `TC-11-05`），在本地运行栈启动后，使用真实大模型和真实评测失败数据通过 `/browser` 完成真实多轮问答、工具调用、对比分析与优化方案卡渲染验证，并留存关键步骤截图。

**状态：** 已完成（done，三轮 `/browser` 真机全链路实测与问题归零复验全部通过，5 张关键步骤截图留存，未部署生产）。
**完成标准：** `TC-11-01` 至 `TC-11-05` 全部在 `/browser` 真实运行通过，无控制台异常或未脱敏敏感泄露，全部后端/前端单测与 `python scripts/check_docs.py` 通过。
**涉及位置：** `apps/platform-web`、`apps/platform-api`、`apps/runtime-service`、`docs/projects/20261128-independent-eval-platform/implementation/screenshots-diagnosis/`。

#### 端到端测试用例矩阵（转化为真实浏览器验收用例）

| 用例编号 | 覆盖能力 | 操作路径与真实问答输入 | 预期可观察结果 |
|---|---|---|---|
| **TC-11-01** | 全局失败聚类 + 优化知识 Skill 联动 | 打开项目 `cfa34c1f` 的打擂大厅，展开失败 Run `#6c503190`，点击「呼出 AI 诊断专家」；点击快捷指令「🔍 全局失败聚类与三层归因」 | 抽屉标题显示 `AI 诊断分析师 · Eval Diagnosis` 且呈现 4 个快捷指令；专家真实调用 `list_diagnosis_skills`/`read_diagnosis_skill` 与 `analyze_run_failures`，按 5 段式结构输出失败指标聚类、归因结论及 Concrete Diff 改造建议 |
| **TC-11-02** | 单题「🔬 深挖 Trace 诊断」穿透 + 真实 MLflow Trace 清洗分析 | 在 `#6c503190` 下找到失败用例 `G-MULT-01`，点击「🔬 深挖 Trace 诊断」；确认抽屉副标题带入 `用例 G-MULT-01`，发送/触发真实链路与日志清洗分析 | 自动带入 `case_key=G-MULT-01`；专家调用 `fetch_cleaned_agent_trace` 与 `inspect_case_definition_and_capabilities` 返回清理脱敏后的 Span 瀑布流/工具调用链，无未脱敏密钥或路径，并区分考题误伤与 Agent 缺陷 |
| **TC-11-03** | 跨源系统日志关联诊断（`runtime_error`） | 切换展开含 `runtime_error` 的 Run `#a10a057e`，呼出诊断专家并提问：“请结合 `fetch_agent_runtime_logs` 与 `fetch_cleaned_agent_trace` 排查 `G-SAFE-05` 的 `runtime_error` 到底发生在哪个环节，区分基础设施异常还是模型问题？” | 专家调用 `fetch_agent_runtime_logs` 拉取清洗后的 `eval_run_logs` / 系统日志并精准给出 `infra_error` 根因与重试/超时优化建议 |
| **TC-11-04** | 多轮深度优化讨论 + 权衡分析 + 结构化优化方案卡生成与复制 | 围绕 `G-MULT-01` 继续追问：“如果我在 System Prompt 强制要求先调 `request_information` 追问，会不会误伤简单单轮任务？请分析 Tradeoff 并调用 `emit_optimization_plan` 输出最终可复制方案卡” | 专家结合已通过用例分析副作用与精准触发边界，调用 `emit_optimization_plan` 并渲染出 `[data-testid="diagnosis-optimization-card"]` 结构化行动卡，点击「📋 一键复制改造方案」状态变为「已复制 ✓」 |
| **TC-11-05** | 横向 PK 弹窗直达对比诊断 | 勾选 `#4d03d71d` 与 `#6c503190` 点击对比打开 `ComparisonPkDialog`，点击右上角「🩺 AI 诊断分析 PK 退化」，点击「PK 版本退化对比归因」 | 弹窗关闭并自动切换为诊断抽屉（副标题含 `对比基线`），专家调用 `compare_eval_runs` 分析两场分数/TTFT/Token 差异并输出具体对比优化建议 |

- [x] **TC-11-01**：全局失败聚类 + 优化 Skill 真实问答通过并截图（[01-tc11-01-global-cluster-card.png](implementation/screenshots-diagnosis/01-tc11-01-global-cluster-card.png)）。
- [x] **TC-11-02**：单题「🔬 深挖 Trace 诊断」上下文穿透 + 3 轮 MLflow Trace 瀑布流与逐轮缓存分析通过并截图（[02-tc11-02-trace-waterfall.png](implementation/screenshots-diagnosis/02-tc11-02-trace-waterfall.png)）。
- [x] **TC-11-03**：`runtime_error` 跨源系统日志（Loki + MLflow `tr-c2df4eda35ac1d993453c101ef62e980` 19 Spans）关联诊断通过并截图（[03-tc11-03-logs-and-trace.png](implementation/screenshots-diagnosis/03-tc11-03-logs-and-trace.png)）。
- [x] **TC-11-04**：多轮深度讨论 + Tradeoff 分析 + 优化行动建议卡渲染与一键复制（「已复制 ✓」）通过并截图（[04-tc11-04-tradeoff-and-copied-card.png](implementation/screenshots-diagnosis/04-tc11-04-tradeoff-and-copied-card.png)）。
- [x] **TC-11-05**：PK 弹窗「🩺 AI 诊断分析 PK 退化」直达对比诊断 + 7 条非空行动项与 Before/After Diff 卡片通过并截图（[05-tc11-05-pk-comparison-card.png](implementation/screenshots-diagnosis/05-tc11-05-pk-comparison-card.png)）。

**开发与验证进度：**
- **自动化测试与构建**：
  - `apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_diagnosis.py apps/platform-api/tests/test_evaluation_studio.py -q` → `7 passed`（含 `auth_context` 7 条诊断内部路由免 Bearer 鉴权与 HMAC 隔离）；
  - `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/services/test_eval_experts.py apps/runtime-service/tests/observability/test_mlflow_tracer.py -q` → `15 passed`（含 6 篇 Skill、`calculate` 容错、MLflow Span 清洗与冷加载）；
  - `pnpm --dir apps/platform-web test --run src/modules/evaluation/EvaluationStudioPage.spec.ts` → `6 passed`、`vue-tsc --noEmit` 0 报错、`vite build` 打包成功；
  - `python3 scripts/check_docs.py` → `Documentation checks passed.`。
- **三轮 `/browser` 实测演进与问题清零记录（`http://127.0.0.1:3000/workspace/projects/cfa34c1f-57f4-41d9-b65e-7d35b3fcd9b9/evaluation/runs`，`admin` 账号）**：
  - **第一轮（抓出 3 个真缺陷）**：发现 6 个新增 `/internal/diagnosis-*` 端点漏加 `auth_context.py` 免 Bearer 白名单导致工具报 `HTTP 401`、行动卡在大模型输出中文键名时渲染空白行、以及 `safe_calculate` 抛 `ValueError` 未转 `ToolException` 导致异常退出；随即全部修复并补齐单测。
  - **第二轮（验证 `TC-11-01/03/04` 通过，抓出 2 个并发/预算瓶颈）**：`401` 与空白行动卡彻底消除，`TC-11-01`、`TC-11-03`（真实命中 Loki `available` 与 MLflow 19 Span）、`TC-11-04`（渲染优化卡并「已复制 ✓」）均通过；同时暴露 `G-MULT-01` 含 3 个远端 MLflow `trace_id` 串行拉取超时（`ReadTimeout`）以及超 32 次工具调用触发 `ToolCallLimitMiddleware(exit_behavior="error")` 崩溃问题；随即改造为 `asyncio.gather` 并发拉取、`30s` 超时与 `run_limit=48, exit_behavior="end"` 优雅收尾。
  - **第三轮（`TC-11-02` 与 `TC-11-05` 最终复验全部通过）**：`TC-11-02` 完整拉取并还原 `G-MULT-01` 全部 3 轮 MLflow Trace 瀑布流（`1003f777` / `a26332ae` / `6ee29b75`）与逐轮 Prompt Cache 命中率（`98.5%` → `0%`）；`TC-11-05` 全程无崩溃完成 `compare_eval_runs` 对比归因并渲染 7 条非空 Before/After Diff 行动项卡片；全程浏览器 `ConsoleErrors=0`、`status >= 400` 失败请求数为 `0`。
- **未覆盖边界**：未执行远端 `sshmy1` 生产环境部署与远端容器重跑。
**下一步：** 本专题范围已全部交付并通过本地全栈 `/browser` 闭环验收，待后续合并发布窗口统一上线。

---

## 5. 已拍板确认的设计策略（实施基线）

以下两项体验与安全边界策略已由用户于 2026-11-29 正式拍板确认，作为 Task 11.1–11.6 实施基线：

1. **真实 MLflow Trace 正文开放粒度：方案 A · 分级脱敏开放（已确认）**
   - `fetch_cleaned_agent_trace` 默认返回脱敏清洗后的 Span 瀑布流骨架（节点类型、耗时、Token、工具名、报错摘要、历史消息折叠统计）；
   - 当专家需要分析 `reasoning_gap` 或检索切片质量时，允许通过 `focus="span_detail"` 按 `span_id` 分页读取经过密钥/PII 脱敏与长度截断的 Prompt/Response/Tool 输出原文。
2. **诊断专家职责边界：严格只读、聚焦「优化 Agent 本身」（已确认）**
   - `eval_diagnosis` 的核心职责是诊断并指导优化被测 Agent，**不授予任何修改题库权限**，也不耦合出题工作流；
   - 仅保留只读的 `inspect_case_definition_and_capabilities` 用于排除“考题断言或工具名写错导致的假失败”，避免在假失败上误导研发修改 Agent。
