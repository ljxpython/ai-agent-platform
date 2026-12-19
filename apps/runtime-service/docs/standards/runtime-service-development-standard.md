# Runtime Service 开发范式与规则

本文维护现有开发约束与专题细节。新增 Agent 的完整设计/实现步骤见
[Agent 设计与开发指南](runtime-agent-development-guide.md)，案例选择和官方查询入口见
[案例与资料导航](runtime-service-reading-guide.md)。

## 按需求选择案例与构图范式

普通工具 Agent 从 `reference_agent` 学习当前接入，**高频固定拓扑/企业协同/客服场景优先采用「薄壳鉴权 + 内核静态单次编译 + 执行期按需懒加载」范式，参考 `enterprise_office_assistant`**（`workflow_demo` 保留作确定流机制演示）；需要动态 MCP 发现、Sandbox、按需 Skills 与多角色子图时再参考 `showcase_demo` / `dearflow_agent` 的动态 Rebuild 装配。单项 Demo 解释机制，DearFlow 展示复杂业务接线，不要求新 Agent 复制其全部能力。

- 构图选型硬规则（详细矩阵见 [Agent 设计与开发指南第 2 节](runtime-agent-development-guide.md#2-选择哪一种-agent-与构图模式静态图-vs-rebuild) 与 [第一性原理工程克制](../../../../docs/knowledge/enterprise-agent-architecture-first-principles-theory.md#32-工程实现克制四条生产红线)）：
  - **高频确定性场景**：`StateGraph` 只在模块导入时编译一次；保持 `get_agent` 零信任入口鉴权，请求级活体依赖通过公共 `runtime/static_deps.py:StaticRunDepsStore`（有界 LRU+TTL+`RLock`）映射短字符串 Key 注入 `graph.copy(...)`（严禁把不可序列化对象写入 `RuntimeContext` 或闭包状态）；状态类信息（工作记忆、滚动摘要、幂等执行记录）放入 LangGraph `State`。
  - **StateGraph 模型调用必须受管**：自定义 `StateGraph` 节点统一通过 `runtime/model_caller.py:ResilientModelCaller` 调用模型（内置共有熔断器、有界重试、Fallback、PII 脱敏与 `RunBudget` 超时钳位）；**禁止节点裸调未经 PII/容灾保护的 `ainvoke`，也禁止在图尾硬套无工具 `create_agent` 空壳代跑中间件**。
  - **5 层缓存与 KV 前缀铁律**：`fetch_model_bundle`、`build_model` 与新建内部 HTTP 调用统一复用 `runtime/http_pool.py`（按 `(event_loop, origin, trust_env, verify)` 分桶，物理禁用跨请求 Cookie 且不保存全局 `Authorization` 头）；严禁将动态实体/摘要拼进 `SystemMessage`（必须用 `inject_turn_context()` 保住 KV 前缀）；详细 5 层边界见[公共组件与中间件手册](runtime-components-and-middlewares.md#43-五层分层缓存体系与隔离红线)。
  - **自主动态场景**：在 `facts.scope.operation == "run-create"` 下按需 Rebuild；非执行读取与未授权 `probe_only` 不得触碰外网模型、Embedding 或远程 MCP。

- `agent.py` 是唯一组合根：校验身份和 Context，获取模型，显式装配 Middleware、工具和子 Agent。
- `prompts.py` 只放提示词和纯渲染函数；不读环境变量、不发网络请求。
- `tools.py` 只放本服务真实业务动作；不返回模拟成功。
- `backend.py` 只处理工作区、资源边界和执行隔离；优先复用官方 Backend。
- `subagents.py` 用声明式角色和最小权限；禁止无边界通用子 Agent。
- `skills/` 是按需读取的资源，不授予权限。
- Graph 入口通过 `langgraph*.json -> src/runtime_service/graphs/<graph_id>.py -> services/<service>/agent.py` 注册；稳定导出层按需复用现有调度/后台完成包装，业务装配仍在 Service。

## 必须遵守

1. 先读开发指南与本次任务适用的规则、当前案例源码/测试和现有调用者；涉及框架 API 再查官方 MCP，knowledge 按需用于设计背景，不作为必读全集。
2. 优先使用 LangChain/LangGraph/Deep Agents 官方能力，不自建 Agent 循环、Tool Registry、Builder 或审批 State。
3. 信任边界必须校验：身份、Context 哈希、tenant/project/thread scope、工具 allowlist 和审批动作。
4. 正式环境文件和命令执行必须限制在当前线程工作区；禁止回退到宿主机 shell，禁止把凭据或绝对路径放进 Prompt/Context。Showcase 经评审允许受信任本地开发显式选择 LocalShellBackend（本地栈默认 local），该模式不提供 shell 隔离，不用于生产或多租户环境；独立 Runtime 默认仍为 Docker。
5. 新增能力必须有单元或组合测试；跨边界改动补集成测试和至少一条 E2E 链路。
6. 变更保持最小：不为未来需求预留抽象，不复制旧 Runtime，不新增兼容 Adapter。
7. 影响功能现状时同步 `docs/FEATURES.md`；治理或跨服务改动更新 `docs/projects/` 记录。

## 新功能最短流程

明确需求与副作用 → 选择 Agent 类型及最小参考案例 → 划分模块 → 在所属 Service 显式装配 → 核对图注册/工具目录/能力声明 → 编写对应测试并本地验证 → 更新说明与所需变更记录。具体接入清单见开发指南；提交和发布仍按用户授权执行。

## Workspace 执行目标与恢复

`RUNTIME_BACKEND=local` 保留宿主执行；`docker` 结合 `RUNTIME_SANDBOX_TARGET=local|remote` 选择 Docker 位置，target 缺省为 local。本地栈仍默认 local。API/Worker 必须使用同一所属 env、执行域和位置事实源，remote 缺配置时前置失败，不回退宿主命令。

本地 Docker 的 Runtime、daemon 与挂载源使用同一宿主绝对路径；remote 的 Node、daemon 与挂载源同机，Runtime 经公网 HTTPS+mTLS/caller 执行域认证访问 Node，Docker TCP API 不开放。工作区位置由 Runtime 应用库绑定到 execution host/tenant/project/thread/graph，不接受 Thread metadata 改绑；remote 不维护本地可写副本。

文件、execute、PTY、Office、后台和 fork 使用同一绑定。容器结束或超时删除计算资源，保留 Thread 的文件目录；同 Thread 新容器挂原目录。既有绑定丢目录、deleting/purged、节点变更明确失败，不能创建空目录假恢复；unknown 不重放。后台历史仍按原节点对账，回执/日志由 Runtime 持久确认后才删除。

精确工作区清理默认 report，只有核实删除/孤儿、经过宽限且无未决资源的目录才可 mark/apply。实现和门禁见[专项](../../../../docs/projects/20261012-runtime-remote-docker-sandbox/README.md)，配置、运维与备份边界见[运行手册](../../../../docs/runbooks/runtime-sandbox-node.md)。公网未验收前不将 remote 标为生产可用。

## 通用文档读取

复用 `DocumentWorkspace`、六字段 `FileRef v1` 与公共 `tools/documents.py:build_document_tools()`；DOCX/PPTX 上传只存原字节，不自动转换或持久派生 Markdown。`DocumentToolsMiddleware.tools` 沿官方 Agent 装配同一工具，消息已有附件引用，不逐轮枚举 uploads 注入 SystemMessage。

Office 异步读取固定 Docker reader，要求组合根绑定现有 workspace image；即使受信开发 shell 选择 local，Office 也没有宿主 parser 回退。单次 20 section/slide、12,000 字符，DOCX section 为正文段落/表格而非打印页码，续读使用返回的 `next_read` / `char_offset`。结构/哈希/输出边界由共享模块校验；取消和 execution unknown 保留控制流。

仅 Showcase/DearFlow 普通主图授权读取，Plan/子图不因格式扩展获得权限；Excel 保持 data-analysis，OCR/旧 DOC/PPT/复杂版面后置。锁、镜像、资源与前端契约见 [F10 专项](../../../../docs/projects/20261010-agent-document-reading/README.md)。

## 上下文窗口管理

GitHub 调研工具的 `operation` 必须显式提供；缺失、空值或非法操作在 HTTP 前由 SDK 参数校验返回可纠正错误，不默认查询仓库概况。显式 `info`/`summary` 仍用于元数据；`file`/`readme`/`tree` 继续要求显式 `ref`，元数据不能替代指定版本的源码证据。

受管上下文默认按DSH窗口策略：W为受信总窗口，O为单次输出预留，触发 `floor(min(0.8*W, W-O-B))`，保留最近原文 `floor(0.16*(W-O))`。B由 `AGENT_CONTEXT_HEADROOM_TOKENS` 配置，默认65,536；小窗口须显式减小，压力预算非正或保留量不小于触发点时拒绝。既有显式trigger/keep覆盖仍以安全输入预算解释比例。DearFlow主子图剪枝与自动整理使用同一压力水位，先对折叠视图重测，仍超水位才摘要；最终完整请求guard、手动和溢出恢复继续保留。此策略不限制跨多次调用的累计Token，详见[预算对齐](../../../../docs/projects/20261028-subagent-fanout-and-prefix-caching/plan.md)。

DearFlow/Showcase 根图与声明式子图在 agent.py 显式替换官方摘要，公共能力位于 `middlewares/conversation_offloading.py`。使用受信模型容量/输出预算；摘要副本 nostream，最终模型请求 guard 计入动态 system/tools。大批历史裁剪保留初始目标或上一轮摘要，归档继续由 checkpoint/StateBackend 保存。

schema-only 与执行图必须声明相同 OffloadingState，保留 DeepAgentState 的 DeltaChannel；整理状态使用 PrivateStateAttr 防父子复制/合并，API 再按白名单公开，不以此注解替代网关脱敏。手动维护只运行根摘要，通过 before hook/end 结束；不得准备执行 MCP/Workspace、claim 队列或执行 Memory/Skills 后处理。

开启受管上下文治理时，历史 write/edit 大参数复用官方 request-only 压缩（共享解析后的触发水位、保留安全输入预算最近10% token、字符串上限2000）；不按后续成功覆盖判定删除历史。现有 Filesystem 使用 `resolve_tool_output_limit`，取主/备最小输入预算B并设 `max(1,min(20000,B//16))`，实际外置门槛为4T字符，仍由完整请求guard兜底。`ResultFilesystemMiddleware` 以官方同名替换，为新外置路径增加正文SHA256，避免父子/并行同call ID覆盖原文；grep/glob/ls等结果也可保存，read_file不再次外置。展示提示计入字符上限，默认最多24000字符，保留非文本块与Command状态；旧大结果仅压力时剪枝，默认8192字符起保留最多5120字符实质首尾和回读引用，无归档须明确原文缺失。DearFlow 使用 DeepAgents 官方 `task` 与一个只读 `general-purpose` 子 Agent；子任务用普通文本返回发现，父级按原问题整理。工具权限、预算、PII、Usage、取消和并发由现有 Runtime 装配与中间件负责，不增加自研报告 Schema、来源摘录校验或父级合成状态。GitHub 正文读取仍须使用固定 ref、分页与有界结果；原始工具输出可在既有来源工作区按 namespace 保存。正文仍在 checkpoint files，不承诺 PG/HTTP 体积减少；超长单行的行分页仍可能无法取到中部。请求组成私有诊断只记长度/估算/哈希，不能替代供应商 Token 账单，来源不可辨识时保持未知。见[F04](../../../../docs/projects/20260913-dearflow-agent/15-tool-output-budget-review.md)。


只读 `general-purpose` 子任务装配 `ls/read_file/glob/grep/search_web/fetch_page/github_query`，工具实例、RuntimeConfig 和子级 PlanMode 白名单一致，项目授权继续生效；不提供写入、执行、发布或嵌套 task。父级依据子任务结论与来源整合，仅对缺口、冲突或关键条件不清的部分定向复核，保留限定和未知项，证据充分即停止读取。

仅对已配置只读 task 角色的官方 `ModelCallLimitExceededError` / `ToolCallLimitExceededError`、`RuntimeResolutionError("runtime.model.stream_interrupted")` 及精确类型/码 `RuntimeExecutionError("runtime.loop.detected")`，现有 ToolErrorMiddleware 回传任务未完成且不可重发的失败回执，保留兄弟结果供父级披露缺口；子级额度和循环保护照常停止该子任务，主级仍以原生 error 停止。精确类型检查排除隐私异常等子类；不重试、不冒充成功，不扩大到其他角色、鉴权/权限、隐私、取消、全局预算或未知异常。

GitHub文件内字面定位命中Markdown的深处时，在同一次读取中附带`document_intro`，最多前20完整行/2000字符，与命中正文共用原12000字符预算；首行放不下则不附。开头与命中按独立行范围校验，未读中段不能当作已读，嵌套字段不能改变根来源的仓库/提交/路径。无query、非Markdown与近头命中保持原分页。此能力不扩大跨上下文原文交接范围；真实研究覆盖率仍需原题与泛化验收。


`AGENT_CONTEXT_MANAGEMENT_ENABLED` 默认 0，目录容量、输出预算、迁移和双端 Context（当前 v6）就绪后才能开启。关闭时沿用官方摘要并保留历史/私有事件，不清数据。reference/其他教学图未接入，不宣称支持。依赖升级需复跑隐藏流、预算、归档、父子隔离、真实 PG/Worker 恢复测试，证据见 [上下文专项](../../../../docs/projects/20261006-agent-context-window-governance/verification.md)。

## 通用 Plan Mode 接入

`runtime/planning.py`、`middlewares/plan_mode.py`、`tools/plan_mode.py` 是公共实现。组合根在 `RuntimeConfigMiddleware` 后装配 `PlanModeMiddleware`，传入经过审查的真实只读工具实例；middleware 提供 enter/save/submit 三工具，图 defaults/catalog 同步声明。工具列表裁剪和 ToolCall 执行门禁同时生效，三个控制工具必须独占批次；MCP、task、shell、普通写文件默认不放行。

execution_mode/access_policy/plan_mode 正交；批准只解除规划限制，原工具授权和 HITL 继续。人工审批复用 submit 的原生 interrupt 与 API input.respond，不提供模型 approve 工具。Markdown 只写 checkpoint，正文64 KiB、反馈2000字符；计划状态和执行 ID 服务端持有，不允许客户端注入。

DearFlow/Showcase 子图用 `child=True` 且绑定自己的只读工具实例，不拥有计划控制工具；自定义 Workflow 显式传递 runtime_plan 并保留嵌套 checkpointer。新增图还须同步 Runtime `runtime/planning.py:PLAN_GRAPHS`、API `application/planning.py:PLAN_GRAPHS`、capability、graph_tools 与测试；仅加 middleware 不能宣称完成平台接入。审查自动记忆、技能、受控证据缓存等隐式副作用，规划时不能写业务目录。

双端 Context 使用 v6，服务端执行 ID 跨审批恢复保持、新 Run/fork/含计划历史建立新周期。发布与回退须成对处理，旧 Runtime 无法保护计划 Thread 时拒绝降版，保留当前约束。可执行契约与前端边界见 [专项](../../../../docs/projects/20261008-agent-plan-mode-governance/README.md)。

## Run 时间预算与收尾

正式执行按 LangGraph Server Worker attempt 计时：每次 claim 生成 `GRAPHHARBOR_RUN_TIMEOUT_SECONDS`（官方别名 `BG_JOB_TIMEOUT_SECS`）预算。Runtime 组合根通过 `read_run_budget` 消费快照，主/子 Agent 和 workflow 内部重建共享本 attempt 不可变值；不得按构图、模型重试或子 Agent 重新计时。DB故障/Worker接管从checkpoint继续并获得新attempt H；跨attempt累计总限不在本期。私有预算不绑定公开 invocation/state/checkpoint，schema/probe可无预算，正式执行缺预算明确失败。

`TimeoutWrapupMiddleware` 在硬限前 `AGENT_RUN_WRAPUP_RESERVE_SECONDS` 秒（默认120，0关闭，正值须小于H）向后续模型请求追加通用收尾指令；软提醒不代表总结已生成、文件全量保存或审批豁免。Worker硬限落timeout；`ModelCallTimeoutError`只标识模型scope，provider超时和外部取消保留原异常。模型/provider错误由图内policy恢复，未恢复则error，不自动触发Worker整图重试。

该能力需要GraphHarbor post42；当前正式双包已发布并锁定/安装，API-Worker隔离HTTP及匹配源码回退通过。新Runtime不可只降依赖为post41，回退须同时恢复已验证旧Runtime源码并先暂停提交/drain。现役服务没有被本轮升级；发布、取消清理及回退证据见[运行超时专项](../../../../docs/projects/20261006-agent-run-timeout-governance/README.md)。

## 执行预算接入

复用 `middlewares.ExecutionBudgetMiddleware`，替换组合根里的官方模型限制器实例，保留已批准的
run/thread/exit_behavior；主子图分别声明 scope，禁止合并为未实现的全局额度。默认余量为 3 次调用、
8 个 supersteps。不要通过扫描模型消息或 after_agent 判断异常退出。

`TimeoutWrapupMiddleware` 只在主模型 Agent 装配，正式执行消费受信 `RunBudget`；Workflow 内层
重建共享外层 Worker attempt 预算，不重新计时。预算不能由客户端覆盖；无预算的本地直调兼容
路径才使用 invocation 私有时钟与可选阈值。通知沿现有 custom writer；公开数据由平台白名单投影。
接入/自定义 StateGraph 样例见 [Showcase](../../src/runtime_service/services/demo/showcase_demo/README.md)。

## Run Token 额度保护

`RUNTIME_TOKEN_BUDGET_ENABLED` 默认 false，是可选累计费用保护，不是上下文窗口水位；普通DSH式调研保持关闭，Usage可独立开启。切换开关前须排空运行；本次隔离切换只创建新Run，不接续旧Run或修改历史冻结策略。启用要求 `RUNTIME_USAGE_ENABLED=true`、Runtime 应用迁移 `0003_token_budget` 和完整受信 native Run 身份。`RUNTIME_TOKEN_BUDGET_MAX_TOKENS` 默认 100000，范围为正 JS safe integer；固定 80% 向后续模型追加已有 system 收尾指令。API/Worker 使用一致部署配置，客户端 Context 不能指定或提升此额度，schema/probe 不访问账本。

跨请求 USD 预算使用独立 `RUNTIME_GATEWAY_BUDGET_ENABLED`（默认 false），依赖 Usage、应用迁移0012/0013和 Platform API 0015。启用后逐次模型请求通过受信控制面解析并持久化调用开始，结束逐调用结算；SDK 隐式重试关闭，辅助调用需保留 `usage_only_config` 中的 guard。首次预算同步激活数据库执行域门禁前须排空 running Runs；之后旧 Worker 或关闭开关的连接不能领取新 Run，回退须保留检查或暂停整个执行域，不删除粘性门禁。金额使用 Decimal / PostgreSQL 事务账本，不能使用 Trace / completion / Redis 浮点替代。启用、历史缺口、重建及回退详见[预算运维](../../../../docs/projects/20261118-gateway-budget-and-governance/backend-runbook.md)，前端和人工性能/治理验收尚未完成。

复用唯一 `RuntimeUsageCallback` 与 `runtime_usage_calls`，按 model_call_id 增量去重；`RunTokenBudget` 是 Run 绑定、可恢复投影，不扫描 Thread 消息、不新增全局缓存。策略在 `runtime_usage_runs` 首写冻结，Worker 接管同 Run 时恢复消耗与停止原因，旧 attempt 未确认 started 或持久化故障按不可验证处理。四图主子、Workflow 内层及可信摘要/vision/memory 共享额度。同步派发守卫只检查，不另采集或计价；启用时 SDK max_retries=0，防止单次 callback 内发生隐藏物理重试。

额度耗尽或不可验证时，拒绝新增模型/工具工作，分别传播 `TokenBudgetExceededError` / `TokenBudgetUnverifiableError`；既有取消、HITL、retry/fallback 与 Worker 基础设施恢复语义保留。自然最终回答达到/超过 cap 仍可成功，只有实际拒绝新增工作才持久记录 stop_code；可选 memory 后处理在不足时跳过并保留主回答。已在途请求可完成并超额，这是已观测 Token 保护，不是供应商账单严格封顶。

通知复用 custom `runtime_budget_notice`；历史原因由现有 Run Usage 的可选 `token_budget` 读取。扩展列与历史用量保留，回退先暂停/drain、统一关闭开关，再恢复已验证旧源码，不做删除式 downgrade。实现和验证见 [F01](../../../../docs/projects/20260913-dearflow-agent/15-token-budget-governance.md)，前端接入见 [交接](../../../../docs/projects/20260913-dearflow-agent/16-token-budget-frontend-handoff.md)。

## 已采集用量的受控聚合查询

Runtime保留唯一调用采集/去重/价格快照/额度恢复，新增 `POST /internal/usage/aggregate` 和 `/internal/usage/runs/query`；Platform负责当前主体、scope、目录名、数字契约、Run明细ACL与审计，不直连Runtime库。

两个入口使用用途 `usage-query/v1`、时间/精确POST/path/raw bytes HMAC，共享委托secret≥32字节，30秒窗口、body64KiB；不新增/放宽旧JWT operation。SDK ingress仅分发精确入口，真实验签仍由router完成，分发身份不持native scope或permissions。普通JWT及签名访问其他资源互拒。

只读REPEATABLE READ按调用 `started_at` 聚合；最多200项目/90天/200桶/50排行/200候选。专属查询executor/SQL槽/连接池各1、最多16在途，提交起4.5秒deadline、异步≤4.8秒，statement≤1秒、lock250ms/connect1秒；取消由有界SQL退出后归还配额。Platform看板整条授权/上游/复核/DTO流程共享2个admission槽，排队计入5秒总预算，耗尽503。预算按进程计算，多副本生产部署需联合验证。采集独立连接及原额度恢复继续复用。

迁移0004合并两旧head和时间索引，0005增加项目内Run槽/调用存在标记及可重建维度桶。小时、UTC日、上海日和内部8小时桶保存Token/known count/Decimal费用/价格版本及精确Run位集合；原调用事实和预算仍是唯一事实源。事实INSERT/UPDATE/DELETE在同事务追加脏版本；后台独占advisory lock，每批最多8任务/2秒调度预算，单SQL2.5秒/锁250ms，失败回滚并5秒后重试。每0.5秒调度，无数据库配置时不启动。

查询在同快照检查active generation及dirty，完整桶优先、最多8个脏项目日/5000条边界或脏事实补查，超限明确不可用，不能返回旧/半份假完整。后台RR重算完整替换，只清理本快照可见且≤任务水位的脏版本；序号先分配不代表先提交，晚提交低版本仍保留。新代逐项目可恢复重建、事实双代标脏、追平后原子切换，旧代保留；额度恢复不读取投影。

前向/重复升级、并发/晚提交、故障、重建、真实PG/应用重启及旧应用保留0005迁移链回退已验，不做破坏性downgrade。2026-10-12公开百万/50项目/30天容量两轮通过原门槛，**B01已解除**。同库CPU/I/O仍共享，不能将投影或连接池称为物理隔离；生产负载和多副本预算需再验，Web/全栈Final另追踪。契约和证据见[看板专题](../../../../docs/projects/20261011-token-usage-dashboard/02-runtime-aggregation.md)与[验证](../../../../docs/projects/20261011-token-usage-dashboard/05-delivery-and-verification.md)。

## 准备与重试装配

`middlewares/run_prepare.py` 的 `RunPrepareMiddleware` 供可幂等的资源准备继承：实现 `_validate()`、`_is_prepared()`、`_prepare()`，传入固定 component/revision 与 resolved config_hash。授权/路径检查每次执行，成功后提交私有 `runtime_prepare`；标记不保护 checkpoint 提交前的副作用，操作仍需幂等。不缓存模型、凭据或 MCP 连接。

`middlewares/retry.py` 复用官方模型/工具 retry，总尝试最多 2 次；主/写子图的 SDK max_retries=0，由模型 middleware 负责。只读子图由父 `DelegatedTaskRetryMiddleware` 负责，其模型 middleware 使用 delegated=True。只读角色集合由本图组合根固定声明并核对工具闭包，不能根据另一个图的同名角色授权。任何 content/reasoning/tool delta 后禁止重放，取消/中断/权限/未知缺陷继续传播。

provider 最终失败用安全 RuntimeExecutionError，真实 PG/checkpoint/lease 故障保留 Worker 恢复。Reference 沿用现有接线；其他 graph 显式选择接入。诊断只记录安全 preparations/retries，不增加 SSE 运行控制。接线与故障证据见 [专项](../../../../docs/projects/20261007-agent-production-capabilities/README.md)。

## 通用会话停止与资源适配

`run_control/`持有平台控制动作、恢复租约、inbox屏障、资源回执和确定性报告；GraphHarbor持有Run/lease/checkpoint执行事实。Runtime使用正式引擎cancel-active与固定回执接口，不直接改引擎runs/lease表、不新增Agent循环或停止工具。取消专项已记录隔离 HTTP 与真实 Docker 取消/清理通过；旧文档的 Docker blocked 不再适用。当前依赖来源以 pyproject.toml/uv.lock 为准（本次核对为 post48）；历史候选包发布交接不等于现役环境已部署，目标环境仍须核验配套版本与运行证据。

- 新Agent沿当前组合根/图注册即可接入会话停止；`webapp.py`统一挂internal Stop路由和受管lifespan reconciler，无需每图加middleware。业务工具要传播 `CancelledError`，不要改成普通ToolMessage成功/失败。
- 长命令资源复用 `workspace/execution.py::execute_in_workspace()` 与 `run_control/resources.py::{register_resource,finish_resource,wait_cleanup}`。资源登记只保存thread/run/kind/status，不保存命令、宿主路径或凭据；重复取消也要等待已拥有的清理任务并持久记录confirmed/unconfirmed。
- LocalShellBackend仅用于受信本地开发；Python同步线程不能强杀，取消等待有界命令结束，超出确认等待保留unconfirmed。不得回退宿主shell提供生产隔离；真实Docker证据不能用local或mock替代。
- inbox enqueue/claim与Stop准备共用Thread advisory lock，屏障绑定固定旧run_id；执行退出后复用 `reconcile_run()` 按committed checkpoint对账。保留consumed，旧未消费项标user_stopped；新Run和已有run_ended/run_cancelled原因不被覆盖。
- 报告从固定目标取已保存计划/真实工具回执/合法成果，最多20 checkpoints、30 progress、20 artifacts，脱敏label/JWT/宿主路径；无证据明确unknown。业务工具可以沿现有Todo/ToolMessage/artifact引用提供证据，不为此自建业务摘要schema或自动summary Run。
- Stop不抹掉HITL，不自动resume；显式恢复绑定当前interrupt ID，不携新input/config/context。媒体/部署已接受但丢响应的unknown回执必须保留，同key重试不能再次购买或发布；独立Terminal/detached任务不冒充已取消。

职责、函数、迁移/回退与真实四图证据见[取消专项](../../../../docs/projects/20261007-agent-run-cancellation/README.md)；前端只消费安全DTO，未接入前不改变Run/SSE原契约。

## 会话标题辅助调用

`http/title_summary.py` 只接受绑定 Thread/Graph 的精确 `title-generate`，强制认证、当前 comment+edit ACL 与 context hash。`services/thread_titles.py` 复用受管 connection/resolver/build_model；`utils/title_summarizer.py` 只做材料清洗和一次无工具 `ainvoke`，不读独立供应商配置、不创建 Agent。

总 deadline 默认8s（包含连接解析），max_retries=0、disable_streaming、空 callbacks 与 nostream；取消/权限/契约拒绝继续传播。模型失败/超时/空正文返回固定 degraded，持久标题由平台决定；不读 reasoning 充当正文。附件-only 从当前 scoped workspace 校验引用/hash/mime/size后本地命名，当前存储不证明原 filename 防伪。

Runtime 不写引擎 Thread 表，不把标题放进 graph state/SSE/native Run，不计入现有 Agent Usage 合计。API负责首轮/Run资格、生成后授权和 title/seed CAS。自动默认关闭，正式CAS双包发布与前端门禁见[F07](../../../../docs/projects/20261009-agent-thread-auto-title/README.md)。

## 新增代码粒度规范

后台 Workspace 长命令通过公共 `build_background_tools()` 显式接入根 Agent，使用持久任务/受管容器/无模型对账与开始前完成 guard；不新增 Agent 循环、每 Thread cron 或宿主 shell 回退。普通 execute/Terminal 语义保持。接入步骤、审批/权限/重放验证与正式启用限制见 [后台任务接入](background-task-integration.md)。

> **适用范围：仅约束新增代码。存量代码不在此规范的覆盖范围内，不得借此规范触发对旧代码的"顺手重构"。**

### 函数原子化

- 一个函数只做一件事：要么协调（调其他函数），要么执行（做真实业务动作），不混用
- 新增普通函数目标 ≤ 60 行；LangGraph 节点函数目标 ≤ 40 行（节点只做状态路由 + 调用，不内嵌业务逻辑）
- 工具函数（`@tool`）：一个工具只封装一个真实业务动作，不捆绑多个副作用

### 参数与嵌套

- 新增函数参数目标 ≤ 4 个；超过时用 `dataclass` 或 `TypedDict` 包裹
- 嵌套层数目标 ≤ 3 层；优先用 early return / Guard Clause 扁平化条件分支

### 信号而非硬阻

上述数字是设计时的参考目标，不是 CI 门禁。写新代码时主动对照；若某个函数确实需要更多行，在函数上方注释说明原因（例如：协议解析、状态机分支穷举）。
