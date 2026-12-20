# runtime-service 经验库

> 适用范围：apps/runtime-service 服务内部代码、工具集成、Agent Graph 与治理模块改动。
> AI 读取时机：开始处理 runtime-service 内部或跨服务改动前按需读取。

---

## [坑] 用 RAG 语义检索充当知识库目录/统计接口导致“有多少文档”必然无结果误判

- **场景：** 用户询问“知识库中有多少文档 / 有哪些文件”时，编排层路由到 LightRAG 知识域执行查询，并交由 Critic 校验是否命中知识依据。
- **错误：** 只向业务域挂载了正文检索 `mcp_query_project_knowledge` 和图谱探索 `mcp_query_knowledge_graph`，未放行 LightRAG 已有的 `mcp_list_project_knowledge_documents` / `mcp_get_project_knowledge_stats`，且 Critic 的 `_kb_has_valid_evidence` 只识别 `sources`/`nodes` 非空，导致无法列举文件并把合法列表/统计结果误拦为 `kb_blocked`。
- **正确：** 将内容检索、实体子图与目录列举/统计工具按职责同时纳入知识域白名单与目录说明，在 `Critic` 中同时认出 `documents` 与 `total_documents` 有效返回，并禁止将元信息类宽泛问句纳入 L0 语义检索快路。
- **日期：** 2026-12-19，用户批准沉淀；证据见 [项目知识 MCP 规范](../../apps/runtime-service/docs/standards/project-knowledge-mcp.md)。

---

## [坑] `graphharbor worker` 独立进程不执行 `webapp.py` lifespan，首轮 Run 遭遇观测冷加载与实验查询拖慢

- **场景：** 本地与生产拆分为 `runtime-api`（`graphharbor serve`）与 `runtime-worker`（`graphharbor worker`），开启 `TRACING_PROVIDER=both`（Langfuse + MLflow）且每次请求通过 `MLflowFailSoftCallback` 按项目切换 Experiment。
- **错误：** 仅在 HTTP 入口 `webapp.py` 的 FastAPI `lifespan` 中预热观测 SDK，忽略队列 Worker 根本不会经过 `webapp.py`；且每次构建 Callback 都无条件调 `mlflow.set_experiment(f"project-{project_id}")` 向 Tracking Server 发起同步 HTTP 查询（每次 ~375ms），导致 Worker 重启后第 1 条用户请求启动耗时达 3.4~4s。
- **正确：** 将耗时的 SDK/Tracer 导入预热放到 Worker 也会加载的图模块或专用初始化钩子，并在 `MLflowFailSoftCallback` 中按 `(tracking_uri, exp_name, _active_experiment_id)` 缓存当前激活实验避免同项目重复 HTTP 往返。
- **日期：** 2026-12-19，用户批准沉淀；证据见 [专题 06](../projects/20261219-enterprise-office-assistant/06-static-graph-and-mcp-optimization.md)。

---

## [坑] L0 语义路由在未命中磁盘缓存时对精确问候语仍做全量向量批计算引发冷超时退化

- **场景：** `enterprise_office_assistant` L0 路由器连接本地轻量 Embedding（如 Ollama `office-bge-m3`），但未显式配置 `OFFICE_L0_CACHE_DIR` 且未在向量计算前检查精确白名单。
- **错误：** 用户发送 `"你好"` 等精确配置在 `DEFAULT_DIRECT_REPLY_UTTERANCES` 中的短句时，仍先把全部 42 条锚点打包发给本地 Embedding 模型冷推理（>3s 超时），不仅干等 3 秒退回 TF-IDF，而且因失败未能写入内存缓存导致下轮继续超时；此外 `L1_direct` 无条件覆盖为静态欢迎语 `_DIRECT_REPLY_TEXT` 会吞掉正常的上下文直接问答。
- **正确：** 在 L0 `match()` 入口优先做 `direct_reply` 精确词表 0ms 短路；未配置 `OFFICE_L0_CACHE_DIR` 时自动使用系统临时目录持久化锚点向量，并为大批量锚点初始化使用放宽的独立超时；`L1_direct` 与 `L0 direct_reply` 语义分离（仅 L0 静态直答才直接输出固定迎宾语，L1 直答仍由模型按上下文正常回答）。
- **日期：** 2026-12-19，用户批准沉淀；证据见 [专题 06](../projects/20261219-enterprise-office-assistant/06-static-graph-and-mcp-optimization.md)。

---

## [坑] 静态编译 `StateGraph` 不可将可变业务依赖写入 `RuntimeContext` 或继续依赖闭包幂等字典

- **场景：** 将固定拓扑的多节点 `StateGraph` 从“每次 `get_agent` 重新 `compile()`”重构为模块级单次静态编译，以消除图重编开销并服务多租户请求。
- **错误：** 将不可序列化的模型客户端、`DomainRegistry` 直接塞进 `config["configurable"]` 或 `RuntimeContext`（触犯 `context_hash` 签名校验且在 Checkpointer 序列化时报错），或继续在工厂闭包中保存 `executed_idempotency_keys` 导致多请求串线或中断恢复丢失幂等状态。
- **正确：** 保持外层拓扑仅编译一次（`STATIC_OFFICE_GRAPH`），使用短随机 `_office_dep_key` 关联有界进程依赖表 `_RUN_DEPS` 并导出前剥离该内部 Key，同时将 `executed_idempotency_keys` 迁入 LangGraph `State` 随 Checkpointer 按轮次持久化。
- **日期：** 2026-12-19，用户批准沉淀；证据见 [专题 06](../projects/20261219-enterprise-office-assistant/06-static-graph-and-mcp-optimization.md)。

---

## [坑] 主图 `_finish_collection` 提前释放后台 `auxiliary` 租约引发连续请求 `503 unverifiable`

- **场景：** 主对话或连续评测执行期间，主图结束后在后台异步运行 `auxiliary` 调用（如 `memory_extraction`，通过 `usage_only_config` 复用主图 `RuntimeUsageCallback` 与 `gateway_budget` 守卫）。
- **错误：** 主图 `on_chain_end(run_id == _root)` 调用 `_finish_collection()` 时遍历 `_gateway_leases` 一律调用 `release()` 删除数据库租约；此时仍在运行且 `amount IS NULL` 的后台模型调用失去租约保护，导致 `ledger.status()` 命中 `l.expires_at IS NULL` 并使后续请求触发 `BUDGET_ACCOUNTING_UNAVAILABLE (503)`。
- **正确：** `_finish_collection()` 必须跳过仍处于 `outcome == "started"` 且 `scope == "auxiliary"` 的活跃后台调用租约，保留其 `keep_alive` 心跳并交由该调用自身 `_finish_call()` 在写完 `estimated_cost_usd` 后再释放；仅回收主图未收尾的孤儿租约。
- **日期：** 2026-12-01，用户批准沉淀；证据见 [出题大师与 eval-runner 加固方案](../projects/20261201-eval-copilot-and-runner-hardening/README.md)。

---

## [坑] 工作记忆/动态目录写进 `system_message` 与无阈值历史裁剪连续击穿 KV Cache 前缀

- **场景：** 为多轮智能体（如 `platform_assistant`、`eval_copilot`、`eval_diagnosis`）接入工作记忆锚点、实时权限目录与 `ToolOutputPruningMiddleware` 防止上下文溢出。
- **错误：** 在 `awrap_model_call` 中将每轮/每次工具调用都会变化的 JSON（含 `latest_user_intent`、`verified_facts`、权限目录）直接拼接到头部的 `system_message`，且 `ToolOutputPruningMiddleware` 未设置 `trigger_tokens` 而在短中会话第 5 次工具调用起就从中间改写旧 `ToolMessage`，导致跨轮及同轮 Tool Loop 缓存全盘失效。
- **正确：** 使用 `inject_turn_context` 把动态上下文作为具名临时 `HumanMessage` 置于最新真实用户消息之前（`system_message` 全程保持静态），首轮无前序历史免插冗余锚点并冻结同轮 `_turn_anchor`（仅 `after_model` 写 State、中途摘要时重算），同时为 `ToolOutputPruningMiddleware` 传入 `resolve_pruning_trigger_tokens(model)`（窗口约 40% 阈值）；详见证据[KV Cache 前缀治理](../../apps/runtime-service/docs/changes/20261130-eval-assistant-kv-cache-prefix-stability.md)。
- **日期：** 2026-11-30，用户批准沉淀。

---

## [坑] LangGraph `ToolNode(handle_tool_error=True)` 不拦截原生 Python 异常

- **场景：** 为 `eval_diagnosis` / `eval_copilot` 等工具节点配置 `handle_tool_error=True`，期望工具内部输入校验失败时能把错误文本喂回模型自纠。
- **错误：** 工具函数（如 `safe_calculate`）直接抛出 `ValueError`、`SyntaxError`、`ZeroDivisionError` 或 `TypeError`；`ToolNode` 默认只捕获 `ToolException`，原生异常会直接击穿整条 Graph 并触发 `runtime.execution_failed`。
- **正确：** 在可预期用户输入或参数错误的工具实现中，显式捕获校验异常并转换为 `langchain_core.tools.ToolException` 抛出，确保 `handle_tool_error=True` 正常接管并把错误信息回传给模型重试。
- **日期：** 2026-11-29，用户批准沉淀；证据见[专题 11：AI 诊断分析师能力升级](../projects/20261128-independent-eval-platform/11-eval-diagnosis-skills-and-trace-analysis.md)。

---

## [坑] 远程 MLflow 串行查询叠加默认超时会拖垮内网工具链

- **场景：** `eval_diagnosis` 通过 `platform-api` 内网桥批量拉取多条 `trace_ids` 的 MLflow Trace 骨架进行多 Case 对比或聚类。
- **错误：** 在 `platform-api` 路由中串行逐条请求 `runtime-service` 的 MLflow 查询接口（单条远程查询约 6.7s），叠加 `eval_shared` 默认短超时，3 条 Trace 即触发 `ReadTimeout` 并阻断诊断。
- **正确：** 在控制面内网桥（如 `studio_router.py`）使用 `asyncio.gather` 并发拉取多条 Trace，并将诊断类内网调用超时放宽至 `30s`，同时在 `runtime-service` 侧控制单项目 Experiment 查找上限与单次查询超时（`12s`）。
- **日期：** 2026-11-29，用户批准沉淀；证据见[专题 11：AI 诊断分析师能力升级](../projects/20261128-independent-eval-platform/11-eval-diagnosis-skills-and-trace-analysis.md)。

---

## [坑] 缓存实验检查器超出题目要求会误报质量失败

- **场景：** 对真实多轮 Agent 任务检查当前偏好和数值答案。
- **错误：** 问题只询问框架名称，检查器却额外要求编程语言，将合理的 Vue 3 答案判为失败。
- **正确：** 调用前让断言与明确问题逐项对应，覆盖合理表达；修正误判时保留原判定、停止原因及全部费用，另开登记版本，不能改写原批次。
- **日期：** 2026-11-23，用户批准沉淀；证据见[多轮检查器误判](../projects/20261123-dearflow-prompt-cache-governance/implementation/04-multiturn-results.md#首批是检查器误判不是旧记忆失败)。

---

## [坑] 高缓存读取不保证本轮记忆被正确采用

- **场景：** 连续对话中更正、切换或移除当前记忆，并比较前缀缓存布局。
- **错误：** 只看高缓存或确认新记忆已注入，就认定答案使用了最新事实；把失败后追加的优化组诊断当作完整同质量 A/B。
- **正确：** 同时核对最终出站上下文和逐轮答案，质量失败按规则停止；后置诊断单独登记，不把其通过推断为所有旧问题已修复，也不将错误直接归因于缓存。
- **日期：** 2026-11-23，用户批准沉淀；证据见[旧记忆失败及诊断边界](../projects/20261123-dearflow-prompt-cache-governance/implementation/04-multiturn-results.md#第二批是真实的记忆时效失败)。

---

## [坑] 新格式数据库恢复应使用独立目标

- **场景：** Checkpoint Schema 升级后需要恢复迁移前备份。
- **错误：** 用旧版 pg_dump 连接新服务端，或在新增外键的原库直接执行非事务性 `pg_restore --clean`，失败后可能留下部分恢复状态。
- **正确：** 使用匹配服务端的备份工具，停写后在独立新目标以单事务恢复，核对数据与匹配包再切换；零 Run 夹具的同库修复不能当生产恢复模板，备份恢复点之后的新写入须另行对账。
- **日期：** 2026-11-21，用户批准沉淀；证据见[恢复实证](../projects/20261120-checkpoint-storage-governance/implementation/01-platform-adoption-and-recovery.md#所属数据库备份恢复)。

---

## [坑] 故障夹具须先对齐身份和完整时间预算

- **场景：** 在隔离 Worktree 验证模型等待、硬超时、审批和崩溃恢复。
- **错误：** 注册不存在的图、让 Tenant slug 与请求身份不一致，或将硬限缩到小于构图与收尾时间，导致场景在鉴权或模型调用前就结束。
- **正确：** 使用所属环境的图、租户、项目与凭据，先校验夹具身份；按构图、执行和收尾分配预算，并断言已进入目标故障阶段及实际 attempt 数，不修改生产门槛来迁就测试。
- **日期：** 2026-11-21，用户批准沉淀；证据见[故障记录](../projects/20261120-checkpoint-storage-governance/implementation/01-platform-adoption-and-recovery.md#故障记录和验证限制)。

---

## [坑] 内部CHAIN反复采集完整状态会放大观测内存

- **场景：** 多轮会话的内部CHAIN节点反复接收累计消息、附件与工具结果。
- **错误：** 每个节点都序列化完整state，或仅凭新旧两次不同执行的Trace总量断言同负载降幅、持续泄漏已消除。
- **正确：** 内部节点记录父运行及状态引用，保留根、LLM/TOOL原文和事件；用相同事件对照拓扑、必要事实hash、原state与RSS，再做真实多轮验证，分别说明源码合并和正式进程是否已加载。
- **日期：** 2026-11-21，用户批准沉淀；证据见[内存稳定性记录](../projects/20261119-universal-agent-eval-authoring-governance/implementation/10-memory-stability.md)。

---

## [坑] 流式空工具名增量会覆盖首片有效名称

- **场景：** OpenAI兼容提供方在首片给工具名，后续参数片给空字符串；Graph v3累积与普通流式结果可能不同。
- **错误：** 只看finish_reason或Trace调用意图便认定工具已执行，或根据参数猜名称；实际状态tool_calls可能为空。
- **正确：** 对照原始片段、适配消息、Graph累积和真实ToolNode执行，在模型适配层将空名称规范为本片未提供名称；覆盖交错多工具、流式／普通响应和思考内容，不猜工具或放宽权限。
- **日期：** 2026-11-20；用户批准沉淀，4行修复及真实执行见[本轮验证](../projects/20261119-universal-agent-eval-authoring-governance/implementation/08-executable-evaluation-validation.md)。

---

## [坑] 纯 Re-export 中间模块未声明 `__all__` 导致符号被静态工具误删

- **场景：** 对 Python 模块执行 `ruff check --fix` 或启用 `F401`（未使用的 import）自动清理时。
- **错误：** 在仅作为符号汇聚/桥接对外重导出的中间模块中（如 `governance_storage.py` 汇聚导出 `connect` 给子模块），没有在文件内部直接使用该符号，且未显式声明 `__all__`，导致符号被当成无用导入静默删除，引发下游所有业务模块出现 `ImportError: cannot import name ...`。
- **正确：** 凡是作为对外暴露接口或中间 re-export 的模块，必须显式定义 `__all__ = ["symbol1", "symbol2"]`（或采用 `from mod import symbol as symbol` 导出惯用法），向静态分析工具显式声明导出意图，彻底防止符号被误删。
- **日期：** 2026-09-28

---

## [坑] 工作区不可信 HTML 预览清洗与沙箱放权避坑

- **场景：** 处理用户或智能体在沙箱工作区生成单文件富页面（如 Tailwind CDN、Google Fonts、SVG 图表）的安全清洗与前端预览时。
- **错误：** 一刀切禁用 script/link 导致现代样式全毁；HTMLParser 中将自闭合标签（如 `<base>`）设为 `skip` 导致后续整个 DOM 被永久吞没；对 script/style 内容盲目调用 `html.escape` 导致 JS 逻辑运算符语法报错；或在前端错误地混合添加 `allow-same-origin` 与 `allow-scripts` 导致 XSS 逃逸。
- **正确：** 前端 iframe 仅放权 `sandbox="allow-scripts"` 且绝不加 `allow-same-origin`（强制 Origin 为 null 隔绝宿主凭据）；后端 CSP 白名单放行公认安全 CDN 并限制 `connect-src https:` 阻断内网探测；HTMLParser 中自闭合标签单点忽略不设 skip，script/style 保留原始代码不转义。
- **日期：** 2026-10-02

---

## [坑] 审批恢复必须使用当前 interrupt ID 与原执行快照

- **场景：** 验证 HITL 停止后的显式恢复，或从前端提交审批决定。
- **错误：** 使用非 ID 映射的 resume，或同时传入新 input/config/context，分别触发过期审批冲突或参数拒绝。
- **正确：** 先读取当前 state 的真实 interrupt ID，按 ID 映射提交对应 decisions；恢复复用服务端原执行快照，不附带新配置，也不自动批准。
- **日期：** 2026-10-07

---

## [坑] HTTP 200 不等于调用者已收到回执

- **场景：** Runtime 通过 Platform 回调派发后台完成 Run，网络响应在服务端已写审计后才超时。
- **错误：** 看到 Platform HTTP 200 就把 Runtime 的交付状态标为 accepted，或立刻换 key 重发。
- **正确：** 调用者超时仍按 unknown/inflight 保留原 event/key；只有本地回执、Worker guard 或引擎只读接受回查能绑定原 Run。引擎没有只读回查时禁止自动重发。
- **日期：** 2026-10-09

---

## [坑] 回退应用需保留迁移链

- **场景：** Runtime 新增 Alembic head 后执行旧源码 drain/回退验证。
- **错误：** 直接启动不认识新 head 的旧包，误把迁移链缺失当成旧应用不兼容；或把数据库 downgrade 当成应用回退的固定前置步骤。
- **正确：** 先受控 drain，再使用包含当前迁移链的回退构建，保留数据库 head、调用事实、回执及额度，验证启动和旧读取能力；只有 schema 确实不兼容且有经批准的可逆方案时才另行回退数据库，不用 stamp 绕过检查。
- **日期：** 2026-10-09；2026-10-11 修订，保留 head 启动/旧额度读取证据见[Token 看板回退记录](../projects/20261011-token-usage-dashboard/05-delivery-and-verification.md#发布与回退建议)。

## [坑] 混合单测不得整体注入运行时环境

- **场景：** Runtime 同时运行固定 scope/path 的单元测试和需要专属 Worktree 数据库的 PostgreSQL 测试。
- **错误：** 将完整 `runtime.env` 注入整个测试进程，导致固定 Workspace 绑定误连真实路径或测试库，掩盖了生产防错绑校验。
- **正确：** 仅向明确需要数据库的 fixture 注入隔离 DSN（如 `RUNTIME_MESSAGE_TEST_DSN`），移除通用 `DATABASE_URI`，保留真实 Workspace/owner 绑定守卫。
- **日期：** 2026-10-31；证据见 `docs/projects/20261030-session-and-runtime-retention-governance/verification.md`。

---

## [坑] Docker local 日志盘占用不能依赖 `inspect.LogPath`

- **场景：** 验证 Docker local logging 的轮转和实际磁盘占用。
- **错误：** 在 macOS Docker Desktop 上直接读取 `inspect.LogPath`；该字段可能为空，导致错误结论或误报失败。
- **正确：** 读取 Docker daemon 的 `DockerRootDir`，再按受验容器 ID 定位 `containers/<id>/local-logs`，用只读诊断容器统计文件大小。
- **日期：** 2026-10-09

---

## [坑] 受管后台命令工作目录是 `/workspace/work`

- **场景：** 用 Workspace 文件作为长命令测试的同步信号。
- **错误：** 已在 `/workspace/work` 下执行命令，却再拼接 `work/<filename>`，导致信号文件永远找不到。
- **正确：** 以 runner 的实际 workdir 为准，命令直接使用文件名；新增 fixture 要显式核对容器工作目录和挂载路径。
- **日期：** 2026-10-09

---

## [坑] 同版本候选 wheel 冷安装不能证明正式包包含新能力

- **场景：** 跨仓库配套开发，源码版本号与已发布版本相同，使用本地 wheel 做冷安装验收。
- **错误：** 仅凭版本号、CLI 或候选安装通过，就认定 PyPI 同名正式包也包含新接口或迁移。
- **正确：** 分别记录来源、双包版本、四产物哈希、接口与迁移 head；从正式源无缓存独立安装复验，并核对实际 API/Worker 的导入位置、版本与重启 PID；候选、源码和同名版本均不能代替正式运行来源证据。
- **日期：** 2026-10-07；2026-11-21用户批准补充正式包与运行进程验真，见[正式接入实证](../projects/20261120-checkpoint-storage-governance/implementation/01-platform-adoption-and-recovery.md#接入与边界)。

---

## [坑] 异步 callback 异常不能替代同步派发阻断

- **场景：** 在 Runtime 预算、费用或安全策略中，试图通过异步 callback 的 `raise_error` 阻止同步模型请求。
- **错误：** LangChain Core 同步桥接可能吞掉异步 callback 协程异常，模型请求已经发出而策略看似“已拒绝”。
- **正确：** 在真实 compiled graph/Worker 中验证 provider 请求计数；同步入口挂同一事实源的同步派发守卫，异步路径避免未 await 协程，并单独保留 Usage callback 做唯一采集。
- **日期：** 2026-10-09

---

## [坑] 隐藏模型工具仍须保留旧回执入口

- **场景：** 环境或能力门禁降级（如 local 非 Docker 环境关停后台任务启动能力 `tasks.start=false`），模型侧动态隐藏 `background_execute` 等工具。
- **错误：** 一刀切把后台任务相关的数据结构、查询接口或前端入口全部注销，导致历史上曾由 Docker 环境产生的后台任务无法查看状态、取消或追溯回执。
- **正确：** 严格解耦启动权限与查询权限（`tasks.start` vs `tasks.query`）；关闭启动能力仅隐藏面向 LLM 的工具声明与新建入口，必须保留只读查询能力、旧回执渲染以及针对已有任务的取消操作。
- **日期：** 2026-10-10

---

## [坑] 错误码不足以证明未启动

- **场景：** 异步后台任务分发或执行链路中发生网络抖动、瞬态异常或超时。
- **错误：** 仅凭下游返回错误响应或网络超时，就盲目推断任务“根本未启动”并直接发起重试，导致后台耗时命令重复启动、破坏幂等性甚至污染工作区。
- **正确：** 只有明确收到服务端可信的“前置拒绝”（如参数校验失败、门禁拒绝）且无任何副作用时才能判定未启动；对于网络超时、中断或未知结果（`unknown`），绝不提示自动重试，前端与系统必须保留原状态并给出精确降级提示。
- **日期：** 2026-10-10

---

## [坑] 聚合接口不等于数据库负载隔离

- **场景：** 新增跨项目 Token 聚合接口，报表读取与调用事实采集共用 Runtime PostgreSQL。
- **错误：** 将只读 API、独立线程池、连接或索引当成 CPU/I/O 隔离；把超时返回的 p95 当作报表完成性能。
- **正确：** 同时验证查询可用性、读并发和采集写入影响；原始 ledger 聚合超标时先减少重复扫描，再评估可重建派生读模型或独立查询实例。同实例的派生表/另一数据库只减少或调整负载，是否满足写入门槛仍须实测。
- **日期：** 2026-10-11；证据与测量边界见[Token 看板 B01](../projects/20261011-token-usage-dashboard/05-delivery-and-verification.md#b01-容量阻塞与追加评审方案)。

---

## [坑] 性能验收需覆盖平台完整链路

- **场景：** 跨服务分析报表或高负载查询进行容量验收与性能摸底。
- **错误：** 仅在底层单独运行 SQL 探测或仅打压 Runtime 内部接口，忽略上游 Platform API 的 JWT 鉴权校验、Thread ACL 过滤、并发控制槽分配、序列化以及网络开销，误把底层单点耗时当成系统端到端时延。
- **正确：** 性能压测必须从面向客户端的最外层公开接口发起，携带真实鉴权凭据与并发流量，覆盖网关鉴权、全流程并发预算控制、下游引擎执行与 DTO 校验全链路，以最终公开接口表现判定是否达标。
- **日期：** 2026-10-12；证据见[Token 看板实施记录](../projects/20261011-token-usage-dashboard/implementation/02-b01-optimization.md)。

---

## [坑] 远端 Docker 不能只改 DOCKER_HOST

- **场景：** Runtime 与 Docker daemon 分属不同宿主机，保留本地开发并接入远端沙箱。
- **错误：** 仅替换 DOCKER_HOST，继续用 Runtime 本机 Path 读写文件；bind mount 的源路径实际属于 daemon 宿主机，导致附件、技能、产物或恢复链路失效。
- **正确：** 将执行和文件操作统一路由到持久绑定的 Sandbox Node，Node 使用本机 socket 与本机 Workspace；unknown 只回查原操作 ID，禁止换节点或回退重放。
- **日期：** 2026-10-13；用户批准沉淀，设计与验证见[远端沙箱专项](../projects/20261012-runtime-remote-docker-sandbox/README.md)。

---

## [坑] 容器与数据必须分开回收

- **场景：** 用户结束运行、空闲容器退场，之后重开同一 Thread 恢复文件。
- **错误：** 将删除容器等同于删除 Workspace，或在恢复时自动创建空目录掩盖原数据缺失。
- **正确：** 容器按租约与任务状态回收，Workspace 独立保留；retained、unknown、未确认日志或回执保护数据，精确清理须核对归属与未决资源；恢复只挂载已存在目录，旧 PTY 进程内存不恢复。
- **日期：** 2026-10-13；用户批准沉淀，生命周期与恢复证据见[远端沙箱专项](../projects/20261012-runtime-remote-docker-sandbox/verification.md)。

---

## [坑] 序号分配顺序不等于事务提交顺序

- **场景：** 数据库使用自增序列维护脏数据标记或操作版本日志，后台异步任务批量消费并清理低水位记录。
- **错误：** 误以为低版本号必然早于高版本号提交，在清理时直接按当前处理的最大版本执行 `DELETE WHERE version <= max_processed_version`，导致高版本已提交而低版本长事务尚未提交时，晚提交的低版本被直接误清或遗漏处理，造成数据坏死。
- **正确：** 脏记录清理必须严格遵循同快照水位，只能清理“当前快照可见且不高于任务处理水位”的脏记录；晚提交的低版本提交后依然保留在表中，由后续调度轮次安全补齐。
- **日期：** 2026-10-12；证据见[Token 看板实施记录](../projects/20261011-token-usage-dashboard/implementation/02-b01-optimization.md)。

---

## [坑] 知识库异步任务严禁依赖反向公网回调隧道

- **场景：** 跨服务/跨节点知识库微服务（如 RAG-Anything）执行多模态切片、实体提取或向量写入等耗时异步任务时，校验操作权限或更新快照。
- **错误：** 在异步 Worker 内部依赖反向 SSH 隧道或公网穿透 HTTP 回调主站鉴权中心，一旦本地网络波动或反向端口断开，直接报连接拒绝导致任务大面积失败，且引入巨大安全和运维隐患。
- **正确：** 严禁跨节点异步任务反向回调。必须在最外层网关初次接收请求时完成合法性校验，下发自包含的 Operation Auth Envelope（含对称密钥验签、过期时间与操作授权范围），异步 Worker 持有相同密钥进行本地单向自治验签闭环，端口严格收敛在服务暴露端口。
- **日期：** 2026-10-14；证据见[知识库零隧道自治架构验证](../projects/20261014-knowledge-zero-tunnel-auth/verification.md)。

---

## [坑] ToolNode 默认不捕获原生 ValueError，工具参数校验必须转 ToolException

- **场景：** 使用 LangGraph `create_agent` / `ToolNode` 注册工具并开启 `handle_tool_error=True`，工具内直接调用 `UUID(...)` 等标准库解析模型传入的字符串。
- **错误：** 当模型传入短前缀（如 8 位 ID）或非法字符串时，抛出原生 `ValueError`；`ToolNode` 默认只捕获 `ToolException`，原生 `ValueError` 直接击穿节点导致整轮 Run 崩溃（`run execution failed`）。
- **正确：** 在工具层统一封装校验函数（如 `_require_uuid` / `_thread_locator`），捕获 `ValueError`/`TypeError` 并显式抛出 `ToolException`，让错误安全回传为 `ToolMessage` 供模型自我纠偏。
- **日期：** 2026-11-25；用户批准记录，见[平台助手按 Thread 检索专项](../projects/20261125-platform-assistant-thread-lookup/README.md)。

---

## [坑] 多轮实体提取空回复需做底层防御

- **场景：** 使用图谱 RAG（如 LightRAG）对文档进行多轮迭代实体提取（Glean 阶段），后续轮次文档已无新实体可提取。
- **错误：** 依赖第三方大模型 API 返回符合约定的空 JSON 或特定标记，当部分大模型返回完全空字符串或空格时，底层的 OpenAI/LightRAG 驱动会直接抛出 `InvalidResponseError`，导致整个知识库切片任务彻底中断并标记失败。
- **正确：** 在 LLM 适配封装层对大模型响应进行前置清洗与异常兜底，精确捕获空文本异常并安全降级为空字符串或空结构体，保证迭代提取能优雅提前收敛终止，绝不打崩异步流水线。
- **日期：** 2026-10-14；证据见[知识库零隧道自治架构验证](../projects/20261014-knowledge-zero-tunnel-auth/verification.md)。

---

## [坑] OTel 活跃 Span 判活不可只检对象非空，异步 Callback 须保序

- **场景：** 使用 OpenTelemetry / MLflow Tracing 的 `Span.add_event` 在 LangGraph `ainvoke` 生命周期内回挂启动诊断和图完成事件，并将诊断摘要同步写入 Trace Tag。
- **错误：** 在异步执行下 `CallbackHandler` 默认走线程执行器，`root_span` 注册/销毁与事件回挂竞态；已结束子 Span 上调用 `add_event` 会静默丢弃事件；Trace Tag 未剥离公共 UUID 字段导致超出后端 4096 字节上限被截断，且缺少结束短时刷盘与空 `TraceData(spans=[])` 回退分支导致实时读取不到。
- **正确：** 追踪与诊断 callback 启用 `run_inline = True`，注入前检查 `_span.is_recording()` 并用有界缓冲兜底；Tag 序列化剥离已存放在 trace 上的公共字段并将体积控制在 3800 字节内，Root Chain 结束时短时 join `flush_trace_async_logging`；读取侧对 `not spans` 回退单条 `get_trace`。
- **日期：** 2026-11-25；用户批准沉淀，证据见[平台助手接入 MLflow 追踪诊断专项](../projects/20261125-platform-assistant-mlflow-diagnostics/verification.md)。

---

## [坑] 无沙箱图复用 `DeepAgents SummarizationMiddleware` 需显式跳过磁盘落盘

- **场景：** 为没有 `FilesystemMiddleware` 与工作区沙箱的 Agent（如 `platform_assistant`）复用 `PiiSummarizationMiddleware` 并传入 `StateBackend()`，同时使用 `PrivateStateAttr` 维护持久化工作记忆。
- **错误：** `SummarizationMiddleware` 默认调用 `StateBackend` 读写 `state["files"]` 并往摘要注入不可读的 `/conversation_history/...md` 路径，触发 `KeyError: 'files'` 降级告警；且 `PrivateStateAttr` 字段虽持久保存在 `get_state().values` 中，但不会出现在 `invoke()` 返回值 dict 里。
- **正确：** 继承 `PiiSummarizationMiddleware` 覆写 `_offload_to_backend` / `_aoffload_to_backend` 返回 `None`（保留全部水位计算、PII 脱敏、历史消息保全与 `ContextOverflowError` 自愈），同时保持 `probe` 与执行图相同的 `state_schema` 并从 `get_state().values` 读取私有工作记忆。
- **日期：** 2026-11-29；用户批准沉淀，证据见[平台助手工业级改造](../projects/20261129-platform-assistant-industrial-upgrade/verification.md)。

---

## [坑] 深度思考分析专家必须限制抽样上限与轮数预算，避免突破 300s 网关流上限

- **场景：** 为只读诊断类专家图（如 `eval_diagnosis`）开启 `pro` 深度思考模式，面向包含大量失败用例（如 38 题 / 9 失败）的评测运行执行分析并走 HTTP SSE 流式返回。
- **错误：** 未在 Prompt 限制抽样规模，同时 `ExecutionBudgetMiddleware` 放宽到 `run_limit=32`，导致模型开启深度推理后按题逐个串行调用 Trace/日志/考题接口（单次跑出 15+ 轮 / 40 次工具调用），单轮 15~25 秒累积突破 300 秒 HTTP SSE 上限并被网关切断报 `Runtime execution failed`。
- **正确：** 在 Prompt 明确“聚类后仅抽样 1~2 个典型失败用例并同轮并发拉取 Trace/日志、禁止逐题串行遍历”，同时按单轮思考耗时收紧 `ExecutionBudgetMiddleware(run_limit=12, warning_calls=3)` 与 `ToolCallLimitMiddleware(run_limit=24)` 保证软收敛交付。
- **日期：** 2026-11-29；用户批准沉淀，证据见[双专家工业级改造验证](../projects/20261129-eval-experts-industrial-upgrade/verification.md)。

---

## [坑] `diagnostics.safe_fields` 使用 `type(v) in (int, float)` 误丢弃 `bool` 诊断开关

- **场景：** 在 `observability/startup.py` 中新增结构化诊断审计日志 `runtime.startup.guardrail_audit`，通过 `log_diagnostic()` 输出含布尔开关和整型阈值的环境配置快照。
- **错误：** `observability/diagnostics.py` 的 `safe_fields()` 虽已将开关字段加入白名单，但数值分支使用 `type(value) in (int, float)` 进行严格类型比对；Python 中 `type(True) is bool` 而非 `int`，导致所有 `bool` 字段被静默丢弃，启动日志只打出事件名和整型/字符串字段。
- **正确：** 在 `safe_fields()` 中显式增加 `elif isinstance(value, bool): result[key] = value`（置于数字类型校验之前，且同样受白名单 key 约束）；所有新增诊断事件必须在真实启动进程日志中核对全部字段确实落盘。
- **日期：** 2026-12-18；用户批准沉淀，证据见[企业级运行时组件治理专题 05](../projects/20261218-runtime-enterprise-component-hardening/05-final-acceptance-and-rollout.md)。

---

## [坑] `ToolMessage(content=dict)` 自动序列化与只读缓存命中 ID 复用

- **场景：** 实现跨工具调用的 `ReadOnlyToolCacheMiddleware`，缓存只读工具返回的 `ToolMessage` 并在后续同参命中时直接构造响应返回给 LangGraph。
- **错误：** 一方面直接复用缓存的 `ToolMessage` 会携带旧请求的 `tool_call_id` 导致 LangGraph 报消息配对错位；另一方面测试或调用方误以为 `ToolMessage(content={"k": 1})` 会保持 `dict` 类型，实际上 LangChain Pydantic 校验会将非多模态块列表的 `dict` 自动转成字符串。
- **正确：** 缓存只存序列化内容、`artifact` 与 `additional_kwargs` 并设 `tool_cache_hit=True`，命中时通过 `copy.deepcopy` 构造全新 `ToolMessage` 并强制重写为当前 `tool_call_id`；需要校验多模态块深拷贝隔离时使用 `[{"type": "text", "text": "..."}]` 结构测试。
- **日期：** 2026-12-18；用户批准沉淀，证据见[企业级运行时组件治理专题 04](../projects/20261218-runtime-enterprise-component-hardening/04-tool-cache-eval-gates-and-web-alignment.md)。

---

## [坑] LangGraph 节点参数误写成 `_config` 会触发位置参数缺失异常

- **场景：** 在自定义 `StateGraph`（如 `enterprise_workflow_hybrid/nodes.py`）中定义纯路由/审计节点函数 `async def l0_route(state, _config: RunnableConfig)`，为避开 unused 参数告警而在 `config` 前加下划线。
- **错误：** LangGraph 按形参名精确识别注入关键字 `config`（或 `store`、`writer`）；`_config` 不会被识别为保留注入参数，运行时调用触发 `TypeError: ... missing 1 required positional argument: '_config'`。
- **正确：** 节点函数若需要 `RunnableConfig`，形参名必须精确写为 `config: RunnableConfig`；无需配置时直接省略该参数（仅签名为 `(state)`）。
- **日期：** 2026-12-20；用户批准沉淀，证据见[混合工作流专题 02](../projects/20261220-enterprise-workflow-hybrid/02-hybrid-orchestrator-core-and-subagent-contract.md)。

---

## [坑] 静态图内嵌套 Sub-Agent 必须透传脱敏 `RunnableConfig` 且 `InMemoryToolCacheStore.set` 接收 `_CacheEntry`

- **场景：** 在 `StateGraph` 波次内通过 `create_agent` 拉起有界只读 Sub-Agent（`subagent_runner.py`），并在外层 `dag_executor` 复用共享 `InMemoryToolCacheStore` 缓存只读工具输出。
- **错误：** 若子图直接裸调 `.ainvoke(...)` 不传父图 `callbacks`/`metadata`/`tags`，`RuntimeUsageCallback` 计费账本与 Langfuse/MLflow 子 Span 会断链形成“黑洞消耗”，而若整包透传 `configurable` 则会泄漏 `_hybrid_dep_key` 与 `RUN_BUDGET_KEY` 触发身份或预算校验错乱；此外 `InMemoryToolCacheStore.set()` 只接收 `_CacheEntry(content=..., expires_at=...)`，传 `ttl_seconds=` 关键字会直接 `TypeError`。
- **正确：** 构造脱敏 `child_config` 复制父图 `callbacks`/`metadata`/`tags`（并设 `run_name=f"subagent:{domain}"`），剥离私有依赖键与 `RUN_BUDGET_KEY`，无条件向上重抛 `CancelledError` / `GraphBubbleUp` / `TokenBudgetExceededError` / `TokenBudgetUnverifiableError`；读写共享缓存时统一构造 `_CacheEntry(..., expires_at=store.clock() + ttl)`。
- **日期：** 2026-12-20；用户批准沉淀，证据见[混合工作流专题 02](../projects/20261220-enterprise-workflow-hybrid/02-hybrid-orchestrator-core-and-subagent-contract.md) 与 [专题 05 对照基线](../projects/20261220-enterprise-workflow-hybrid/implementation/stage2-vs-stage3-benchmark.md)。

---

## [坑] 无鉴权 Probe 图若裁减节点会致 `/threads/{id}/state` 丢弃 `hitl_gate`/`clarify` 中断

- **场景：** 为 `enterprise_workflow_hybrid` 编写零信任 `get_agent(config)`，在 `langgraph_auth_user` 缺失时单独编译了一个只有 `["__start__", "prepare"]` 两个节点的精简 `_STATIC_PROBE_GRAPH`。
- **错误：** `langhost` 响应前端 `GET /threads/{id}/state` 时传给 `get_agent` 的 `config` 不含 `langgraph_auth_user`，拿到残缺 Probe 图后 `Pregel.aget_state()` 因找不到 `hitl_gate`/`clarify` 节点返回 `next=[], tasks=[], interrupts=[]`，进而触发前端 SDK `hydrate()` 与 `syncAuthoritativeInterrupts()` 把实时及历史 HITL 审批面板全部清除。
- **正确：** 自定义 `StateGraph` 无 `langgraph_auth_user` 时统一使用 `runtime/custom_graph_protocol.py:probe_copy(STATIC_GRAPH)` 返回保留完整拓扑和 State 通道的静态图浅拷贝（执行入口仍由 `StaticRunDepsStore.resolve()` 抛出 `RuntimeAuthError("runtime.graph.probe_only")`），并在 `tests/test_architecture_boundaries.py` 断言 Probe 节点全集与 `STATIC_GRAPH` 一致。
- **日期：** 2026-12-20；用户批准沉淀，证据见[自定义图协议底座变更](../changes/20261220-custom-graph-protocol-base.md)。

---

## [坑] JSON 结构化 Sub-Agent 与 `SoftToolCallBudgetMiddleware` 阈值过低会打碎输出

- **场景：** 为输出 `SubAgentResult`（受 `StructuredOutputGuardMiddleware` 保护）的只读子代理挂载 `SoftToolCallBudgetMiddleware(run_limit=14, warning_calls=3)` 处理多版本长合同审计。
- **错误：** 第 11 次工具调用起，中间件即向模型注入“立即用简体中文输出完整结论报告”的收尾提示，第 14 次直接禁用 tool schema 并强迫输出中文报告，与 `StructuredOutputGuardMiddleware` 的 JSON Schema 约束直接冲突，导致 `run_contract_audit` 报错 `<root>: Invalid JSON`。
- **正确：** 对受 `StructuredOutputGuardMiddleware` 约束的复杂 Sub-Agent 合理放宽预算上限并减小提前介入边界（如 `max_model_calls=20, max_tool_calls=24, warning_calls=2`），并在子代理 Prompt 约束优先使用高信息密度 Diff 接口并发检索、禁止逐章通读套话。
- **日期：** 2026-12-20；用户批准沉淀，证据见[混合工作流 Benchmark 第 4 节](../projects/20261220-enterprise-workflow-hybrid/implementation/stage2-vs-stage3-benchmark.md) 与 [自定义图协议底座变更](../changes/20261220-custom-graph-protocol-base.md)。

---

## [坑] 自定义图终态 `AIMessage` 换新 ID 与流式 `lc_run--*` 分裂致下一轮开始时旧轮正文错位重现

- **场景：** 自定义 `StateGraph` 终态节点 `synthesize` 流式输出回复时，LangChain 回调以 `lc_run--<uuid>` 为消息 ID 向前端推送增量文本；随后节点构造新 `AIMessage` 写入 Checkpoint `values`。
- **错误：** 若新建 `AIMessage` 时未保留原 `outcome_message.id`，SDK 的 `reconcileMessagesFromValues` 会因 `values` 中出现全新 UUID 而把流式 `lc_run--*` 保留在 `stream.messages` 末尾；空闲时虽被 `useTranscriptMessages` 隐藏，但下一轮发送新消息使 `stream.isLoading` 变为 `true` 后，旧轮 `lc_run--*` 立刻被追加到最新提问正下方，直到新回合彻底完成才消失。
- **正确：** 后端统一通过 [custom_graph_protocol.py](../../apps/runtime-service/src/runtime_service/runtime/custom_graph_protocol.py) `build_reply_ai_message()` 透传 `outcome_message.id` 与 `usage_metadata` 实现同 ID 覆盖；前端 [useTranscriptMessages.ts](../../apps/platform-web/src/modules/chat/composables/useTranscriptMessages.ts) 同步记录并永久过滤已完成或已推进轮次的未落盘流式孤儿 ID（`staleRootStreamIds`），形成前后端双保险。
- **日期：** 2026-12-20；线上实测排查与单元回归沉淀，见[自定义 StateGraph 开发范式](../../apps/runtime-service/docs/standards/custom-stategraph-integration.md)。

---

## [坑] 并发 Sub-Agent 共享递增 `step_index` 串号，且自由 `sources` 缺 `preview` 致前端显示“未知来源”或空证据

- **场景：** 在工作流节点内使用 `astream(..., stream_mode=["updates", "values"])` 运行多工具并发调用的 Sub-Agent，并将 `SubAgentResult.sources` 直接写入工具证据投影。
- **错误：**
  1. 同一模型轮次并发发出多个 tool call 时共享 `step_index`，后序工具返回读到最新计数，造成 `#1 运行中...` 与 `#2` 重复返回串号。
  2. Sub-Agent 输出的自由格式来源（如 `type`/`ref`/`detail`）或仅填 `source_ref` + `title`、把具体对比值写在 `facts` 里的结构，在前端默认 `EvidenceSourceItem` 解析下全部退化为“未知来源”或底部无正文内容。
- **正确：** 统一调用 [custom_graph_protocol.py](../../apps/runtime-service/src/runtime_service/runtime/custom_graph_protocol.py) 提供的 `stream_subagent_with_progress()`（按 `call_id -> step_index` 精确绑定并透传 `step_args` 与返回值摘要）、`extract_subagent_steps()`（提取 `args`+`output` 供前端按步折叠展开）与 `normalize_evidence_sources()`（对齐字段并从 `facts`/步骤输出回填正文）。
- **日期：** 2026-12-20；线上联调沉淀，范式见[自定义 StateGraph 开发范式](../../apps/runtime-service/docs/standards/custom-stategraph-integration.md)。
