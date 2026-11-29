# 专题 14：线上对话转评测 Case 能力迁移与全栈闭环方案

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：Task 14.1–14.4 均已编码落地，后端单测 66 + 5 passed、前端单测 11 套件 55 passed/`vue-tsc`/`vite build` 及真实本地全栈 `/browser` 端到端通过，未部署生产）**
> 改动分级：**链路改动（跨 `platform-web`、`platform-api`、`runtime-service` 接口与专家工具协同；零 PG 表迁移或仅按需增量）**

---

## 1. 业务背景与现状断层（为什么不能直接用）

研发与业务团队在日常使用平台智能体时，经常希望把线上真实踩坑或具有代表性的多轮对话直接沉淀为回归评测集（Case v3），并在独立评测中台里编辑、冻结、打擂。经源码审计，当前仓库虽同时存在“旧版外部推送”和“新版占位骨架”两套代码，但**均无法直接支撑独立评测中台的日常使用**：

1. **新版中台「从线上会话导入」只是极简骨架，且选会话接口被旧开关锁死**：
   - 前端 [DatasetPanoramaPanel.vue](../../../apps/platform-web/src/modules/evaluation/components/DatasetPanoramaPanel.vue) 顶部「从线上会话导入」调用 [PickSessionMaterials.vue](../../../apps/platform-web/src/modules/evaluation/components/PickSessionMaterials.vue)，后者请求的 `POST /api/evaluation/materials/sessions` 挂在旧路由依赖 `workbench.enabled` 上（[config.py](../../../apps/platform-api/src/platform_api/config.py) 默认 `evaluation_workbench_enabled=False`），未启用旧 `EvalFlow` 时直接报 `503`。
   - 后端 `POST /api/evaluation/studio/suites/from-sessions`（[studio_router.py](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py)）仅调用 `get_thread_state` 机械截取第一条 `user` 消息作题面、最后一条 `assistant` 消息作参考答案：未调用 [privacy.py](../../../apps/platform-api/src/platform_api/modules/evaluation/privacy.py) 脱敏、丢失中间多轮交互与工具调用、丢失执行前上传文件快照（`initial_files`）、无法接入 AI 提炼、也不支持向已有评测集追加题目。
2. **聊天页原有「转为评测集」仍指向外部旧 `EvalFlow`**：
   - [ChatPage.vue](../../../apps/platform-web/src/modules/chat/pages/ChatPage.vue) 与 [DearAgentPage.vue](../../../apps/platform-web/src/modules/dear-agent/pages/DearAgentPage.vue) 的「转为评测集」「从历史会话建评测集」仍通过 [SendSessionMaterials.vue](../../../apps/platform-web/src/modules/evaluation/components/SendSessionMaterials.vue) 调用 `/api/evaluation/materials/send`，把资料转发至外部 `EvalFlow`，并不会写入本仓 PostgreSQL 的 `eval_suites` / `eval_cases`。
3. **出题专家 `eval_copilot` 缺少线上会话直读工具**：
   - [eval_copilot/agent.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/agent.py) 已具备读上传文件、查题库与工具能力、强校验及草稿落库能力，但尚不能直接按 `thread_id` 读取脱敏后的线上对话与环境快照。

**期望的端到端业务流程：**
1. **任意入口发起转化**：研发或运营既可以在聊天侧边栏/会话菜单选中 1～20 段会话点击「转为评测集」，也可以在评测中心「题库资产全景 / 考题表格」点击「从线上会话导入」；不受旧 `EvalFlow` 开关与单一项目 ID 限制，按平台标准 RBAC 权限放行。
2. **完整取证与强制脱敏**：系统自动分页拉取所选会话的完整消息轮次、运行记录、执行前初态附件（`initial_files`）及后续轮次增量上传（`later_uploads`），本地正则过滤手机号/邮箱/身份证并阻断密钥明文泄漏。
3. **双模式成题（快速结构化 / AI 智能提炼）与可选择去向**：用户可选择**新建评测集**或**追加到已有评测集**，并选择：
   - **快速结构化保留（同步）**：完整保留多轮用户输入、参考答案、初态/增量附件占位符与源会话血缘元数据；
   - **AI 出题专家提炼（后台异步）**：立即返回 `202` 不阻塞页面，后台驱动 `eval_copilot` 依据会话事实自动提炼标准 `Case v3`（多轮/仿真、客观文件或工具断言、防泄密题面）写入草稿并标为 `candidate`，完成后通过平台站内信推送直达考题表格链接。
4. **人工审阅后冻结打擂**：所有转化产物仅写入 `eval_cases` 草稿区，绝不自动冻结发布或直接运行；用户在考题表格复核微调（或继续与 `eval_copilot` 抽屉对话精修）后，再手动冻结版本并开考。

---

## 2. `../mlflow-eval-platform` 既有能力迁移与淘汰边界

对 `../mlflow-eval-platform` 源码进行审计后，按本仓「方案 X」架构边界确定迁移取舍，避免重造轮子或把旧壳层包袱带回主仓：

| 源能力模块（`../mlflow-eval-platform`） | 核心价值与机制 | 本仓迁移落点与改造策略 |
|---|---|---|
| 会话全量采集与环境快照<br>（`platform-api` [materials.py](../../../apps/platform-api/src/platform_api/modules/evaluation/materials.py) `snapshot()` + [privacy.py](../../../apps/platform-api/src/platform_api/modules/evaluation/privacy.py)） | 分页读取 checkpoint 历史避免截断、采集 `initial_files` 与增量 `later_uploads`、标出 `history_complete`/`missing`、PII 脱敏与密钥阻断 | **直接抽取复用**：将 `snapshot()` 与 `prepare_business_material()` 抽离为共享服务函数 `snapshot_and_sanitize_sessions()`，脱离 `workbench.enabled` 开关，同时服务中台同步/异步导入与 `eval_copilot` 内部桥。 |
| 会话转 Case v3 领域规则与防作弊约束<br>（`eval_platform/evaluation_assistant.py` `SYSTEM`） | 忠实素材不编造日程/政策、旧助手答案≠标准答案、数字必须调 `calculate`、已知业务条件与 `{{file}}` 写入 `turns.content`、仅隐藏结论、初态放 `fixture`、工具未知不猜 `forbidden_tools`、区分客观 L1 与语义 L2 | **精炼迁入 Skill**：写入 `eval_copilot/skills/session-to-case.md`，由 `eval_copilot` 在转化会话时按需加载，直接输出本仓同源 `Case v3` 契约并过 `validate_case`。 |
| AI 出题运行载体与后台调度<br>（`eval_platform/agent/agent.py` + `work_items.py` + `work_item_jobs.py`） | JSON Action 循环、`.local-stack/work-items/*.json` 文件锁、队列调度、`workbench_access` 授权校验 | **不迁移，直接淘汰替换**：本仓已有 `eval_copilot` LangGraph（工具调用+HITL）、PostgreSQL `eval_suites`/`eval_cases`、FastAPI `BackgroundTasks` 与 `NotificationService`，无需重造文件锁与第二套出题 Agent。 |
| 历史原样评分模式<br>（`eval_platform/historical_session.py` `environment.mode="historical"`） | 不重跑被测 Agent，绑定 `source_thread_id` + `source_content_hash` 直接对原历史回答打分 | **一期明确边界（暂不纳入）**：`apps/eval-runner` 当前执行引擎以驱动目标 Graph 重跑为主，尚未支持静态历史回答直评通路；一期聚焦“将对话转化为可隔离重跑/仿真的 `Case v3`”，若后续需要“历史回答零重跑评分”，单列增量任务扩展 `eval-runner`。 |
| React 工坊授权与外部推送<br>（`authoring_api.py`、`materials.py` `forward()`） | 把资料包推送到外部 `EvalFlow` 并生成 `#/authoring/{id}` 外链 | **前端主链切换至新中台**：聊天页与工作台全部切换为新中台本地落库与 `/projects/{pid}/evaluation/{suite_id}` 站内信直达；旧 `materials/send` 路由仅作后端兼容保留，待外部 `EvalFlow` 彻底退役后清理。 |

---

## 3. 核心架构设计

### 3.1 数据流与双模式转化链路

```mermaid
flowchart LR
    Entry["统一入口\n1. 聊天侧边栏/菜单\n2. 评测中心全景/考题表格"] --> Picker["选会话弹窗\nPOST /studio/source-sessions\n(跨项目查源会话 · 不受旧开关拦截)"]
    Picker --> Modal["转换配置弹窗\n目标: 新建题库 / 追加至已有题库\n模式: 快速结构化 / AI 智能提炼"]

    Modal -->|"mode=quick (同步)"| Collect["snapshot_and_sanitize_sessions()\n分页消息 + initial_files/later_uploads + PII脱敏"]
    Collect --> SaveQuick["写入 eval_suites / eval_cases\n保留多轮 turns + fixture + 血缘 metadata"]

    Modal -->|"mode=ai_copilot (202 后台)"| BgTask["BackgroundTasks 后台任务\n(ConversionTaskStore TTL + 幂等 request_id)"]
    BgTask --> Collect
    Collect --> Copilot["调用 eval_copilot Graph\n加载 skills/session-to-case.md\n核算 + validate_case + 写草稿(candidate)"]
    Copilot --> Notify["NotificationService 站内信\n直达 /workspace/projects/{pid}/evaluation/{suite_id}"]

    Drawer["考题表格 · eval_copilot 抽屉"] -->|"read_session_snapshot(thread_ids)"| HmacBridge["POST /internal/copilot-session-snapshot\n(HMAC + actor_id 源项目 ACL 校验)"]
    HmacBridge --> Collect
```

### 3.2 关键接口与数据契约（零 PG 表变更）

复用现有 `eval_suites`（含 `source_project_id`）与 `eval_cases`（含 `turns_json`、`simulation_json`、`expectations_json`、`metrics_json`、`metadata_json`），**不需要新增数据库迁移**：

1. **中台原生会话筛选接口**：`POST /api/evaluation/studio/source-sessions`
   - 权限：校验当前项目 `PROJECT_EVALUATION_MANAGE`；若传 `source_project_id != project_id`，同步校验 `actor` 对 `source_project_id` 具备会话读取权限。
   - 请求参数：`source_project_id`（默认当前项目）、`agent_id`、`since`、`until`、`status`、`offset`，复用 `gateway.search_threads`。
2. **新建与追加转化接口**：
   - 升级 `POST /api/evaluation/studio/suites/from-sessions`（新建评测集并导入转化）；
   - 新增 `POST /api/evaluation/studio/suites/{suite_id}/cases/from-sessions`（追加到已有评测集，支持 `on_conflict: "rename" | "skip" | "overwrite"`，默认 `"rename"` 生成不冲突的 `case_key`）。
   - 请求扩展字段：`mode: Literal["quick", "ai_copilot"] = "quick"`、`model_id: str | None = None`（AI 模式必选或取默认）、`request_id: UUID | None`（AI 模式幂等键）、`data_class: Literal["business", "synthetic"] = "business"`、`material_consent: bool`、`synthetic_attestation: bool`。
   - 返回行为：`mode="quick"` 同步返回完整评测集详情（`201`/`200`）；`mode="ai_copilot"` 立即返回 `202 Accepted`（`{status: "accepted", task_id, suite_id, poll_url}`）。
3. **转化任务状态查询与通知**：
   - 新增 `GET /api/evaluation/studio/session-conversions/{task_id}`：从进程内有界 TTL 缓存（`ConversionTaskStore`，最多保留 500 条 / TTL 24 小时）读取后台转化进度（`queued` / `collecting` / `generating` / `completed` / `failed`、已写入 `case_keys`、失败原因），支持前端轮询或重入防抖（零 Redis 依赖、零 PG 迁移）。
   - 后台完成后统一调用 `NotificationService.create_notification(..., category=NotificationCategory.EVAL, action_url=f"/workspace/projects/{project_id}/evaluation/{suite_id}")`；失败时同样落库警告通知，绝不静默丢任务。
4. **`eval_copilot` 内部会话快照桥**：`POST /api/evaluation/internal/copilot-session-snapshot`
   - 使用现有 `_verify_internal_hmac(request, "copilot-session-snapshot", raw)` 鉴权；
   - 入参：`project_id`、`actor_id`、`source_project_id`、`thread_ids`（1～10 条）；
   - 通过 `load_user_actor` 校验 `actor_id` 在目标项目与源项目的真实权限（防越权跨项目偷看对话），调用 `snapshot_and_sanitize_sessions()` 后返回脱敏消息序列（保留 `tool_calls` 摘要、裁剪超长单条文本防撑爆上下文）、`initial_files`/`later_uploads`、`missing` 缺口与 `content_hash`。
5. **安全与元数据溯源约定**：
   - 所有转化产生的 `EvalCase` 在 `metadata_json` 中写入：`source_thread_id`、`source_project_id`、`source_content_hash`、`source_missing`、`privacy`（脱敏计数）、`review_status: "candidate"`（AI 模式）或 `"imported"`（快速模式）；
   - AI 后台转化时，在 `eval_copilot` 上下文明确禁用无依据的 `forbidden_tools` 猜写，并禁止自动发布冻结版本 `EvalSuiteVersion`。

---

## 4. 规划任务清单（Task 14.1 – 14.4）

### Task 14.1：`platform-api` 通用脱敏采集底座、中台选会话与双模式转化接口

将分散在 `materials.py` 的完整会话采集与脱敏逻辑抽取为中台通用能力，打通不受旧 `EvalFlow` 开关限制的选会话、快速多轮还原、后台 AI 转化与 `eval_copilot` 内部快照桥。

**状态：** 已完成（done）。
**完成标准：** 在关闭 `evaluation_workbench_enabled` 的环境下，新中台接口可正常筛选源会话、脱敏采集多轮与文件快照、支持新建或追加到已有题库，且后台任务完成后准确发出站内信；`apps/platform-api/tests/test_evaluation_studio.py` 新增单测全部通过。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/session_conversion.py`、`apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`、`apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`、`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`、`apps/platform-api/src/platform_api/entrypoints/http/middleware/auth_context.py`、`apps/platform-api/tests/test_evaluation_studio.py`。

- [x] 在 `session_conversion.py` 抽离 `snapshot_and_sanitize_sessions()` 与 `compact_session_snapshot()`（复用 `materials.snapshot` 全量 checkpoint 分页与 `initial_files`/`later_uploads` 提取，强制经 `privacy.prepare_business_material` / `require_synthetic` 校验，完全脱离 `workbench.enabled` 耦合）。
- [x] 新增 `POST /api/evaluation/studio/source-sessions`（支持当前项目及已授权跨项目按 Agent/时间/状态筛选源会话）。
- [x] 重构 `POST /api/evaluation/studio/suites/from-sessions` 并新增 `POST /api/evaluation/studio/suites/{suite_id}/cases/from-sessions`：
  - `mode="quick"`：完整映射多轮 `turns`、提取初态/增量 `fixture`、按有无夹具/工具预配默认 `metrics`、写入源血缘与脱敏统计 `metadata`；
  - `mode="ai_copilot"`：幂等返回 `202`，`BackgroundTasks` 驱动 `eval_copilot` 转化写入草稿（含短轮询续签 60s 委托 JWT 与瞬时失败自动重试 1 次），更新内存有界 TTL 缓存 `ConversionTaskStore`（`GET /studio/session-conversions/{task_id}`）并发送 `NotificationCategory.EVAL` 站内信直达 `/workspace/projects/{project_id}/evaluation/{suite_id}`；并在 `list_expert_threads` 中过滤后台 `auto_conversion` 会话避免污染交互列表。
- [x] 新增内部 HMAC 端点 `POST /api/evaluation/internal/copilot-session-snapshot` 并注册进 `auth_context.py` 免 Bearer 校验白名单，强制校验 `actor_id` 对 `source_project_id` 的读权限并有界裁剪返回。
- [x] 补充单元测试覆盖：旧开关关闭时放行、密钥阻断与 PII 脱敏替换、多轮与 `initial_files` 映射、追加题库 `rename`/`skip`/`overwrite` 冲突策略、跨项目越权 `403`、HMAC 中间件放行、过期委托续签及失败重试通知链路。

**开发与验证进度：** 已全部实施并通过最终修改后的后端测试集回归（`apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_studio.py apps/platform-api/tests/test_evaluation_materials.py apps/platform-api/tests/test_evaluation_workbench.py apps/platform-api/tests/test_evaluation_diagnosis.py -q` -> `66 passed`）。
**下一步：** 已归并入 Task 14.4 全栈端到端验收通过，待统一发版窗口部署生产。

---

### Task 14.2：`runtime-service` 为 `eval_copilot` 迁移会话转 Case Skill 与快照工具

将 `../mlflow-eval-platform/eval_platform/evaluation_assistant.py` 积累的会话转 Case 规则系统性沉淀为 `eval_copilot` 的领域 Skill 与只读快照工具，让出题专家既支持在工作台抽屉按 `thread_id` 互动转化，也支持被控制面后台任务可靠调用。

**状态：** 已完成（done）。
**完成标准：** `eval_copilot` 新增 `skills/session-to-case.md` 与 `read_session_snapshot` 工具，能根据脱敏会话、工具调用与文件初态输出通过 `validate_case` 的多轮/仿真/白盒 `Case v3` 并写入草稿；`apps/runtime-service/tests/services/test_eval_experts.py` 新增单测通过。
**涉及位置：** `apps/runtime-service/src/runtime_service/services/eval_copilot/skills/session-to-case.md`、`apps/runtime-service/src/runtime_service/services/eval_copilot/agent.py`、`apps/runtime-service/tests/services/test_eval_experts.py`。

- [x] 新增 `skills/session-to-case.md`，明确从线上对话转化 `Case v3` 的核心规则：素材忠实度、旧答案≠真值、数值调用 `calculate`、业务前提与 `{{file}}` 写入 `turns.content`、初态文件入 `fixture` 并配 `protected_unchanged`、多轮博弈 vs 固定回归选型、工具未知时禁猜 `forbidden_tools`。
- [x] 在 `eval_copilot/agent.py` 新增 `read_session_snapshot(thread_ids, source_project_id=None)` 工具（HMAC 调用 `/api/evaluation/internal/copilot-session-snapshot`），更新 `SYSTEM_PROMPT`、`create_new_eval_cases` 描述与 `DEFAULTS.optional_tool_names`。
- [x] 验证后台与抽屉双模式运行边界（纯新增安全上限提升至 20 题不触发 409 阻塞，覆写已有 `case_key` 仍保留 HITL 审批；不触发未授权冻结或试跑）。
- [x] 补充单元测试 `test_copilot_session_to_case_skill_and_snapshot_tool` 覆盖 Skill 读取、`read_session_snapshot` HMAC 参数传递与失败降级。

**开发与验证进度：** 已实施并通过 `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/services/test_eval_experts.py -q`（`5 passed`），并在全栈 `/browser` 实测中真实生成单轮/反事实/动态仿真 3 道 `Case v3` 落库。
**下一步：** 无阻塞遗留。

---

### Task 14.3：`platform-web` 统一选会话、转换弹窗与聊天/评测双入口接线

打通评测工作台与聊天页的「转为评测集」入口，告别外部 `EvalFlow` 割裂体验，让用户能在任意项目基于标准权限完成会话筛选、转换配置与站内信直达审阅。

**状态：** 已完成（done）。
**完成标准：** 聊天侧边栏/菜单与评测中心全景/考题表格均接入新中台转化链路，支持新建与追加题库、快速与 AI 提炼模式、源项目与目标 Graph/模型选择；`vue-tsc --noEmit`、Vitest 相关测试与 `vite build` 全部通过。
**涉及位置：** `apps/platform-web/src/modules/evaluation/components/PickSessionMaterials.vue`、`apps/platform-web/src/modules/evaluation/components/SendSessionMaterials.vue`、`apps/platform-web/src/modules/evaluation/components/DatasetPanoramaPanel.vue`、`apps/platform-web/src/modules/evaluation/components/CaseEditorPanel.vue`、`apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`、`apps/platform-web/src/modules/evaluation/pages/EvaluationStudioPage.vue`、`apps/platform-web/src/modules/chat/pages/ChatPage.vue`、`apps/platform-web/src/modules/dear-agent/pages/DearAgentPage.vue`、`apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/composables/useEvaluationStudio.ts`。

- [x] 更新 `PickSessionMaterials.vue` 与 `studio.ts`：改调 `POST /api/evaluation/studio/source-sessions`，支持切换源项目与 Agent，移除对旧 `/api/evaluation/materials/sessions` 的依赖，并对 `watch` 补齐 `immediate: true` 实现弹窗首开自动加载。
- [x] 重构 `SendSessionMaterials.vue` 为新版统一转化弹窗，支持选择“新建评测集 / 追加到已有评测集”、“AI 出题专家精炼（202 后台 + Toast 提示）/ 快速结构化导入”、目标 Graph、模型与冲突策略。
- [x] 更新 `ChatPage.vue`、`DearAgentPage.vue`：移除旧 `evaluation_workbench_enabled` 与外部 `EvalFlow` 转发路径，全面接入新版转化弹窗与本地工作台。
- [x] 在 `CaseEditorPanel.vue` 接线「从线上会话导入」追加到当前题库，并在 `EvaluationExpertDrawer.vue` 增补“按会话 ID 转用例”快捷提问模板。
- [x] 更新 `PickSessionMaterials.spec.ts`、`SendSessionMaterials.spec.ts` 等单测，跑通 `pnpm --dir apps/platform-web test -- src/modules/evaluation/ src/modules/chat/components/ThreadActionsMenu.spec.ts src/modules/chat/components/ChatThreadSidebar.spec.ts`（`11 passed, 55 tests passed`）、`vue-tsc --noEmit` 与 `vite build`。

**开发与验证进度：** 已实施并完成全量类型检查、Vitest 单测与 Vite 生产构建。
**下一步：** 无阻塞遗留。

---

### Task 14.4：全栈联调与 `/browser` 端到端会话转 Case 验收（补齐专题 05 S1 实证）

在本地隔离全栈环境用真实对话（含敏感词脱敏与多轮追问场景）跑通端到端验收，并补全此前专题 05 S1 缺失的真实浏览器截图证据。

**状态：** 已完成（done，说明：本次集中验收了聊天页 AI 后台转化、站内信直达、快速结构化追加与 Copilot 抽屉按 `thread_id` 转题，以及「从线上会话导入」弹窗自加载；未再对本次转出的新题重复执行一轮 `eval-runner` 开考重跑，该能力已在专题 05–13 中验证）。
**完成标准：** 在隔离栈真实跑通聊天页 AI 异步转题（INFO 站内信直达、PII 脱敏、`Case v3` 落库）、快速追加及 Copilot 抽屉按 `thread_id` 转题三条路径，留存关键步骤截图与前后端回归记录。
**涉及位置：** `docs/projects/20261128-independent-eval-platform/implementation/`、`docs/projects/20261128-independent-eval-platform/05-frontend-eval-studio-and-e2e.md`。

- [x] 在测试项目创建含模拟手机号（`13812345678`）、邮箱（`zhangwei@example.com`）及订单折扣加急计算逻辑的真实会话（`e6c4dfb9-c899-4141-8f54-c5dc41aa73dc`）。
- [x] 通过 `/browser` 最终闭环验证路径 1：在 `ChatPage` 选中上述会话触发「转为评测集」→「AI 出题专家精炼」返回 `202 Accepted`（任务耗时约 105s）→ 站内信收到 **`info` 级别成功通知**（`评测集【E2E-Final-Pass-1129】已生成 3 道评测用例`）→ 点击直接跳转 `/workspace/projects/cfa34c1f-57f4-41d9-b65e-7d35b3fcd9b9/evaluation/c7aa8248-b86f-48c0-89b4-fce3c169e65c`（`200 OK`）→ 生成 `CALC-ORD-DISCOUNT-BASE-01`（单轮）、`CALC-ORD-COUPON-THRESHOLD-02`（反事实边界）与 `CALC-ORD-MULTITURN-FOLLOWUP-03`（动态仿真）3 道 `Case v3`，确认手机号与邮箱全部脱敏为 `[个人标识_38aed9048140]` / `[个人标识_36503c16be63]`（见 [生成题库截图](implementation/14-session-to-case-suite.png) 与 [脱敏详情截图](implementation/14-session-to-case-pii-sanitized.png)）。
- [x] 通过 `/browser` 验证路径 2：工作室点击「从线上会话导入」打开「筛选线上业务会话」弹窗并自动拉出 78 条历史业务会话（见 [自动加载截图](implementation/14-session-picker-autoload.png)）；结合首轮验收已实证的快速追加落库（`session_e6c4dfb9c8`）及 `eval_copilot` 抽屉调用 `read_session_snapshot` 生成 `E2E-ORDER-CALC-04-BOUNDARY` 写入草稿，三条转化路径均已实证可用。
- [x] 跑通后端（`platform-api` 66 passed、`runtime-service` 5 passed）、前端（`vitest` 11 套件 55 passed、`vue-tsc --noEmit`、`vite build`）与 `python3 scripts/check_docs.py`，并同步更新本专题、专题 05、`CONTEXT.md`、`FEATURES.md` 与 `CHANGELOG.md`。

**开发与验证进度：** 全部本地验证已完成，四轮排查暴露的 `action_url` 缺 `/workspace`、`join_thread_run` 30s 超时、60s 委托 JWT 过期、`_build_internal_gateway` `tenant_id` 属性缺失、`auth_context` 漏放行 `/api/evaluation/internal/copilot-session-snapshot` 白名单及 AI 批处理 Prompt 轮次过长触发网关 520 等问题均已根治并重测通过。
**下一步：** 待统一发布窗口合并部署至生产环境。

---

## 5. 已拍板确认的关键取舍（2026-11-29）

1. **聊天页「转为评测集」入口全面切换**：`ChatPage.vue` / `DearAgentPage.vue` 的「转为评测集」「从历史会话建评测集」全部切换至新独立评测中台，不再继续向外部旧 `EvalFlow` 推送，消除数据割裂。
2. **统一复用 `eval_copilot` 作为 AI 转化核心 & HITL 分级闸门**：
   - `eval_copilot` 新增 `read_session_snapshot` 工具与 `skills/session-to-case.md`，支持根据线上会话与文件初态生成多条单轮/多轮 L1/L2 Case（含从长对话拆解出多侧重点测试用例）。
   - **HITL 分级审批**：修改/覆写已有 `case_key` 仍触发 `update_existing_eval_cases` 人工确认；对**纯新增（不覆盖已有 `case_key`）**写入草稿区（`metadata.review_status="candidate"`）放开原 5 题 409 阻断（调整单批纯新增安全上限至 20 题），同时后台按 1～3 段会话分批喂给 `eval_copilot`，避免撑爆上下文/步数预算，确保无人值守不挂起。
3. **一期暂不迁 `historical` 原样评分模式**：聚焦将对话提炼为可隔离重跑/动态仿真的标准 `Case v3`，不扩展 `eval-runner` 静态历史评分路径。
4. **后台异步转化状态存临时有界状态（TTL）+ 站内信持久化**：保持**零 PostgreSQL 表迁移**（因 `platform-api` 当前无 `redis` 客户端依赖，采用进程内有界 TTL 状态映射 + 通知中心 `NotificationCategory.EVAL` 持久化），完成后直达 `/projects/{project_id}/evaluation/{suite_id}`。
