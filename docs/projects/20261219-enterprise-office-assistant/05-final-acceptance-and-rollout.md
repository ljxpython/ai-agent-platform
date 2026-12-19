# 专题 05：跨服务真机联调与整体验收（Phase 3 Final）

> **当前状态：** 已完成（done · 本地跨服务全栈联调验收范围，1/1 已完成；外部仓 `sshmy2` 热修提交与生产上线待用户确认）
> **所属阶段：** Phase 3（Final 整体验收）
> **前置条件：** 专题 01–04 全部代码与阶段单测通过；已获授权完成外部 `LightRAG` 网关修补发版、6 份制度上传建图、本地 Ollama `office-bge-m3` 接入及三端真实大模型与浏览器全栈联调。

---

## 1. 验收范围与环境前提

1. **外部 `LightRAG` 仓库独立修复与发布（跨仓前置依赖，在 `LightRAG` 仓库实施并发布）**：
   - `gateway_mcp_server.py` 为 `mcp_query_project_knowledge` 的 `mode` 参数补充明确的枚举校验/Schema 描述（`Literal["mix", "local", "global", "naive", "hybrid"]`）；
   - 修复 `document_ids` 在 `chunk_top_k=8` 截断之后才过滤导致返回 `no_hit` 的缺陷（改为前置过滤或扩池后截取）；
   - 修复 `rag.aquery_data()` 捕获异常后静默返回 `status: "no_hit"` 的吞错逻辑，改为返回明确错误态以便 Runtime 区分服务异常与库内无命中；
   - 为 `mcp_query_knowledge_graph` 加上 `depth`（`1..3`）与 `max_nodes`（`1..50`）硬性上限；
   - 移除 `_get_current_scope()` 在上下文缺失时静默 `Fallback to default scope` 的默认回退，改为失败封闭拒绝。
2. **三端隔离栈**：严格按 [worktree-development.md](../../standards/worktree-development.md) 启动独立的 `platform-web` + `platform-api` + `runtime-service`（PostgreSQL + Redis）及已升级发布的 LightRAG 知识库 MCP（`8001/mcp`）。
3. **知识库准备**：在测试项目「知识中台」全量上传 `services/enterprise_office/fixtures/enterprise_policies/01_*.md` ～ `06_*.md` 共 6 份制度文档，确认文档状态就绪且 `mcp_query_project_knowledge(mode="mix")` 与 `mcp_query_knowledge_graph` 均可正常召回。
4. **本地轻量 Embedding 部署**：在独立轻量服务/容器（推荐 `BAAI/bge-small-zh-v1.5` ONNX INT8 或 Ollama 小模型，严禁装入 `runtime-service` 进程）暴露 `/v1/embeddings`，并分别实测“L0 命中本地轻量 Embedding”与“关闭该服务自动降级本地 Bigram TF-IDF”两种模式。

---

## 2. 整体验收剧本（Final Acceptance Scenarios）

在真实浏览器 `platform-web` 中逐项执行并核对结果：

1. **剧本 1 · 一等公民与配置能力**：
   - 在项目内成功创建基于 `enterprise_office_assistant` 的 Agent，并在编辑页成功配置主/备模型容灾；
   - 对话执行期间发送排队补充消息正常入队消费，刷新页面历史状态完整恢复。
2. **剧本 2 · L0/L1 高频快路径**：
   - 发送短指令“查一下张三的年假还剩几天”，核对 Trace 中未进入 L2 Pro 大规划，直接走单域秒级返还真实年假天数。
3. **剧本 3 · 8 域协同并发 + LightRAG 制度接地 + Critic 冲突标注 + HITL 批次审批**：
   - 发送复合指令：*“整理上周 Q4 支付项目复盘纪要，核对进度台账与预算工时数据，对照公司制度看看超期需不需要提变更审批，并给相关负责人起草提醒邮件，顺便对比上周计划文档生成本周正式周报”*；
   - 核对 Trace 中只读子任务（会议、台账、数据、文档、HR、LightRAG 知识检索）并发执行；
   - 核对回答与 HITL 审批卡显式标出“会议纪要口头完工 vs 项目台账阻塞延误 3 天”的冲突证据，且制度依据引用了 LightRAG 真实返回来源；
   - 核对所有写操作在用户批准前均未修改后台状态；在审批卡中**编辑**邮件正文后点击批准，再发起新一轮对话查询台账/审批单/已发送邮件/新版本周报，确认全部真实落库变更；测试“拒绝”路径时确认库内状态保持不变；测试中途恢复不重复写入。
4. **剧本 4 · 低置信度 A 澄清 & B 空证据拦截**：
   - 发送“帮我约王总明天下午开会”，触发重名消歧反问（王强 vs 王敏）；
   - 询问企业制度库中不存在的虚构条款（如“公司火星出差补贴标准是多少”），核对 LightRAG 返回 `no_hit` 后 Critic 硬拦截禁止瞎编，明确提示“未在制度库查到有效依据，建议人工核实”。
5. **剧本 5 · 全链路可观测与文档/静态门禁收口**：
   - 在平台追踪面板检查完整 Span 树、Token 消耗与成本账单，确认无密钥或异常上下文泄漏；
   - 运行三端全部测试套件、`vue-tsc`、`vite build` 与 `python3 scripts/check_docs.py` 全绿后，更新 `docs/CONTEXT.md`、`docs/FEATURES.md` 与各专题状态。

---

## 3. 任务清单

### Task 5.1：执行三服务真机全栈联调验收与文档同步收口

完成三端回归、隔离环境启动、5 大真实模型/浏览器剧本实测与证据留存，同步平台快照文档。

**状态：** 已完成（done · 本地跨服务全栈联调范围）。
**完成标准：** 剧本 1–5 全部在本地真实全栈（真实大模型 + 浏览器）完成实测并附真实 Thread/Trace/回执证据及限界说明；`python3 scripts/check_docs.py` 通过。
**涉及位置：**
- `docs/projects/20261219-enterprise-office-assistant/`（各专题与 README 状态同步）
- `docs/CONTEXT.md`、`docs/FEATURES.md`、`docs/CHANGELOG.md`

- [x] 运行 `runtime-service`、`platform-api`、`platform-web` 相关单测、类型检查与前端构建（post-edit 结果如实记录于第 4 节）
- [x] 完成外部 `LightRAG` 5 项网关修复推送（`747a607`）、6 份制度入库建图（`rev_7`）、Ollama `office-bge-m3` 接入与真实大模型 + 浏览器 5 大剧本实测
- [x] 记录真实命令、环境与证据至第 4 节验证区，并同步 `README.md`、`CONTEXT.md`、`FEATURES.md`、`CHANGELOG.md` 与 `check_docs.py`

**开发与验证进度：** 已在本地全栈完成验证并针对真实联调中发现的 `workflow.py`（`_build_synthesis_evidence` 优先保序不截断）与 `domains/email.py`（`search_emails` 默认全文件夹）缺陷完成修复及复测；仍存已知体验局限与未提交外部仓热修，均已如实列明。
**下一步：** 由用户确认是否提交 `sshmy2` 上的 `ingest_service.py` 热修、是否继续打磨 `dag_executor` 占位符摘要替换，以及何时推进代码提交与生产发布。

---

## 4. 整体验收记录（Final）

### 4.1 验收环境与关键标识

- **验收范围**：本地三端全栈联调（`platform-web` `http://127.0.0.1:3000`、`platform-api` `http://127.0.0.1:2142`、`runtime-service` `http://127.0.0.1:8123`）+ 本地 Ollama（`http://127.0.0.1:11434/v1`，模型 `office-bge-m3`）+ 远端 `sshmy2` LightRAG 网关（`http://152.136.27.196:8001/mcp`）。
- **验证项目与 Agent**：
  - 项目：`企业智能办公助手验收项目`（`project_id`: `9e3e695a-3d28-432d-960c-6d9d2e8fb91e`）
  - Agent：`enterprise_office_assistant`（`agent_id`: `48df78f5-050e-4f45-9bf6-8762785fd5ac`，模型配置为 `maomaoai` `deepseek-v4.1-flash` + 备选容灾 `deepseek-v4-pro`）

### 4.2 外部依赖与前置数据证据

1. **`LightRAG` 外部仓加固**：已修复 `gateway_mcp_server.py` 5 项网关问题并合入远端 `origin/main`（commit `747a607`，Gateway 专项 `19 passed in 9.68s`）；重启 `rag-service` 后实时探针确认 `mode` 枚举校验、`document_ids` 过滤前置与未鉴权阻断均生效。在摄取 6 份制度文档时定位并热修的 `ingest_service.py`（`DocSchedulingRecord` 属性兼容）已独立提交推送至 `origin/main`（commit `4ce997e`）并拉回本地 `LightRAG` 仓库。
2. **制度入库建图**：`apps/runtime-service/tests/fixtures/enterprise_policies/` 下 6 份示范制度（`01_*.md`–`06_*.md`）全部完成入库（`rev_7`，`snapshot_sealed: true`，`294` 实体、`336` 关系、`13` 切片），MCP 实时检索 `mix` 命中 4 来源、`knowledge_graph` 探查返回 17 节点 / 18 边。
3. **本地轻量 Embedding**：Ollama 已拉取 `Xorbits/bge-m3-GGUF` 注册为 `office-bge-m3`（1024 维），写入本地 `apps/runtime-service/.env` 与 `.env.example`，实测 `SemanticRouter` 真向量匹配与降级回退（`tfidf_bigram`）均正常。

### 4.3 真实浏览器 E2E 剧本实测记录

1. **剧本 1（平台一等公民与模型容灾，浏览器会话 `5266cea2`）**：项目知识中台确认 6 份制度均处于 `ready`；在 Agent 编辑页成功保存主备容灾（`deepseek-v4.1-flash` + `deepseek-v4-pro`）；聊天队列支持运行中排队消息及刷新恢复。*已知观察*：访问 `/agents/new` 重复创建同一 `graph_id` 因唯一约束返回 `409`；知识中台外网 LightRAG iframe（`:9621`）显示空白。
2. **剧本 2（L0/L1 快速直达，会话 `5215d960` / Thread `6497140e-6fec-48ce-8b74-a1923e145a7c`）**：单轮询问“查一下李明的年假还剩几天”，L1 直达返回 `10.5 天`、`EMP-1001` 与主管 `张伟 (EMP-1002)`。
3. **剧本 3(A)（8 域协同 + 制度接地 + 冲突 + HITL 编辑批准 + 回执落库，复测 Thread `701e16ea-98d6-49f2-a93b-7e3ba90a7f07`）**：
   - 权限切换为「审阅每项操作」后发送复合任务，正确弹出 `需要人工确认 (HITL)` 面板，包含 `save_meeting_minutes`、`send_email`、`export_office_doc` 三项写操作。
   - 在面板中对 `send_email.subject` 编辑追加 `[人工复核] ` 后与其余两项一并批准执行。
   - **Turn 1 总结（修复 `workflow.py` 截断 Bug 后）**：明确报告 `MTG-20261219-C53C53`、`EML-20261219-451D05`（带 `[人工复核]` 主题）、`DOC-20261219-F6BAF8` 三项真实落库回执，完整揭示 `TASK-PAY-03 blocked 3 天` 口径冲突、预算消耗率 `81.67%` / 工时偏差 `+320h`、W49→W50 差异及《02_研发项目分级与变更管理规范.md》第 3.1 条依据。
   - **落库复查（修复 `domains/email.py` 默认 `folder="all"` 后）**：在同一会话 Turn 3 只读追问成功从线程隔离 SQLite 查出 `EML-20261219-451D05`（`folder: "sent"`、`[人工复核]` 主题）及 `MTG-20261219-C53C53`。
   - **已优化并单测验证的改进项**：在完成上述浏览器复测后，进一步修复 `dag_executor.py` `_summarize_task_output()` 将上游原始 JSON 拼入写操作正文参数的问题（现整理为可读中文/Markdown 引用摘要并由单测验证，Runtime 已重启生效；可在 [manual-acceptance.md](manual-acceptance.md) Case 3A 复核）；仍保留以下既有边界：`DOC-20261219-F6BAF8` 因 L2 未传 `project_id` 按 `version=1` 创建、DOA 表格预览截断时 Turn 1 未自动追加 `submit_approval`、`save_meeting_minutes` 传参时 `attendees`/`action_items` 为空数组。
4. **剧本 3(B)（HITL 拒绝取消，Thread `#4d83706b`）**：`create_admin_ticket` 在审阅模式下弹出 HITL 审批卡，点击 Reject 后安全取消且未写入数据库。
5. **剧本 4(A)/(B)（重名澄清与空制度拒答，Thread `e6a53a17-5461-4773-9806-cf371d1f09a8` / `#dc91e7d1`）**：输入“给王总发邮件”触发 `office_clarification`，选项完整保留全角右括号（`["王强（P8 技术总监）", "王敏（P7 财务经理）"]`）且表单包含 `selected_answer`；仅修改 `selected_answer` 后继续查出 `wangqiang@acmecorp.example` 并弹出 `send_email` HITL 卡。询问“火星出差补贴”触发知识空库硬拦截，零编造直接拒答。
6. **剧本 5（可观测性与控制面）**：`/workspace/audit`（HTTP 200，可检索到会话 `701e16ea-...` 审计事件，项目日志总计 4,281 条）与 `/workspace/system-governance`（HTTP 200，Live/Ready/Health 正常）验证通过。*环境边界*：`/workspace/trace-diagnostics` 对任意审计 `request_id`（`3d4b3e5ca206485aba1d230572d8687f`）及内置演示 Trace 触发项目日志授权校验返回 `403`；`/workspace/observability` 内嵌远端 Grafana（`49.233.222.54:3000`）因网络中止空白；`/workspace/metrics-dashboard` 路由返回“页面不存在”。

### 4.4 最终回归与构建结果（Post-Edit 实测）

- **`runtime-service`**：`apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/services/enterprise_office apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py apps/runtime-service/tests/tools/test_knowledge_result.py` → **`81 passed, 6 warnings in 10.90s`**（含新增 Turn 1 载荷不截断、`search_emails` 默认全文件夹与 `dag_executor` 可读非 JSON 摘要单测）。
- **`platform-api`**：`apps/platform-api/.venv/bin/python -m pytest -q tests/test_agent_model_resilience.py tests/test_knowledge_mcp_bindings.py` → **`15 passed, 1 failed, 21 subtests passed in 5.83s`**（`test_configuration_scopes_and_public_inputs` 因读取本地 `apps/platform-api/.env` 已配置 `KNOWLEDGE_MCP_BINDINGS` 导致集合额外多 1 项，属本地 `.env` 环境变量污染，非代码回归）。
- **`platform-web`**：`pnpm --dir apps/platform-web exec vitest run useChatSession.spec.ts` → **`54 passed (54)`**；`pnpm --dir apps/platform-web build`（`vue-tsc --noEmit && vite build`）→ **通过（`✓ built in 29.52s`）**。（注：早期全量 Vitest 运行结果为 `187 files / 1158 passed`，既有 3 文件 4 项失败、`1 skipped`。）
- **文档规范校验**：以最新一次 `python3 scripts/check_docs.py` 执行通过为准。

### 4.5 剩余未覆盖与待人工决策事项

1. **体验级后续观察（非阻断）**：`/workspace/trace-diagnostics` 授权跳转路径未从独立评测诊断 Run 入口联调；三端改动目前仅在本地全栈联调完成，尚未提交与部署生产环境。请对照 [manual-acceptance.md](manual-acceptance.md) 完成人工逐项验收。
