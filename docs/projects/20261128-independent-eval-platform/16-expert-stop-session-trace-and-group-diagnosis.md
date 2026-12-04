# 专题 16：专家对话停止生成、MLflow 整会话 Trace 跳转与打擂整组 AI 诊断

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：2026-12-04 Task 16.1–16.3 编码、单测、构建、修复 `MLflow Trace ↗` 异步弹窗拦截、部署 `sshmy1` 及 `/browser` 真实浏览器全链路验收全部通过）**

---

## 1. 业务背景与要解决的问题

独立评测中台与专家智能体（`eval_copilot`、`eval_diagnosis`）上线使用后，研发与评测人员在实际高频排障中遇到三处直接影响效率的体验断点：

1. **专家思考/工具长循环无法中途叫停**：在「AI 出题专家」和「AI 诊断分析师」抽屉发送消息后，流式输出期间按钮仅置灰显示 `执行中...`，没有「停止生成」按钮。遇到指令偏航或模型反复调用工具时只能干等超时，既浪费推理预算又阻塞后续追问。
2. **打擂大厅 `MLflow Trace ↗` 只定位单条 Run 而不是完整会话**：在 [RunEvidenceDetail.vue](../../../apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue) 中点击用例行上的 `MLflow Trace ↗`，虽然多轮/多步执行共享同一个 `thread_id`（会话），但前端强行以 `view: resolvedTraceId ? "trace" : "sessions"` 跳转，导致每次只打开单个 `traceId` 切片，无法在一个视图里纵览整场对话的完整执行轨迹。
3. **打擂大厅缺乏“整组多评测集”级 AI 诊断，且需严防上下文污染**：当前 AI 诊断分析师绑定单个 `run_id`，当一次打擂任务同时包含多套评测集（例如 5 套实战集并排开考或按组归档）时，用户无法让 AI 对“这一组”做全局横向分析并给出优先优化建议；同时用户明确要求：**聚焦单个评测 Case 诊断时，绝不能把整组或其他评测集的结果塞进上下文**，必须做到作用域严格隔离。

---

## 2. 技术方案与核心架构设计

### 2.1 专家流式对话「停止生成」全链路闭环

| 端 | 现状 | 改造设计 |
|---|---|---|
| `platform-api` | 仅有 `/studio/experts/threads/{thread_id}/stream`，无取消入口 | 新增 `POST /api/evaluation/studio/experts/threads/{thread_id}/cancel`（支持传入可选 `run_id`，缺省时自动查询该 thread 当前 `running` 态 Run 并转发 `gateway.cancel_run(...)`）；同时在 `/stream` SSE 透传的流事件中确保包含 `run_id`（复用 `RuntimeGatewayService` 元数据） |
| `platform-web` | `streamExpertTurn` 未传入 `AbortSignal`，抽屉仅提供试跑停止 `abortActiveTrialRun` | 1. [studio.ts](../../../apps/platform-web/src/services/evaluation/studio.ts) 的 `streamExpertTurn` 支持 `signal?: AbortSignal` 与 `cancelExpertTurn(projectId, threadId, runId?)`；<br>2. [useEvalExpertChat.ts](../../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 维护 `AbortController` 与当前流 `activeExpertRunId`，调用 `stopStreaming()` 时立刻中止前端 `fetch` 读取并异步调用 `cancelExpertTurn` 终止后台 LangGraph Run，**保留已输出的部分消息正文**（不清空、不误报错误）；<br>3. [EvaluationExpertDrawer.vue](../../../apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue) 在 `streaming === true` 时将发送按钮切换为可点击的「停止生成」按钮 |

### 2.2 打擂大厅 `MLflow Trace ↗` 整会话全景跳转

- 经核查，[langfuse-url.ts](../../../apps/platform-web/src/services/observability/langfuse-url.ts) 中的 `buildMlflowTraceUrl` **已原生支持 `view: "sessions"`**（拼接为 `#/experiments/{experimentId}/chat-sessions/{threadId}`）及 `session_id = '{threadId}'` 过滤视图。
- 改造方式：修改 [RunEvidenceDetail.vue](../../../apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue) 的 `openMlflowTrace`：
  - 当用例具备 `thread_id` 时，默认传入 `view: "sessions"`，点击 `MLflow Trace ↗` 直接打开该用例在 MLflow 中的完整会话全景（所有轮次、全部工具调用 Trace 聚合在一起）；
  - 当不存在 `thread_id`、仅存在孤立 `trace_id` 时，保持回退到 `view: "trace"`；
  - 可在白盒详情卡片内保留各轮次或首条具体 `traceId` 的只读展示/辅助跳转（按需），主按钮统一指向整会话。

### 2.3 打擂“整组多评测集”级 AI 诊断与三级上下文严格隔离

为确保**“想看整组时能横向鸟瞰，想修单题时绝不污染上下文”**，将 `eval_diagnosis` 的入口作用域明确拆分为三档互斥模式，前端、控制面与智能体工具严格按当前作用域传参：

| 诊断作用域 | 触发入口 | 前端透传上下文 | 后端可调用工具与边界 | 上下文污染防护 |
|---|---|---|---|---|
| **1. 单题精诊（`case`）** | 用例行上的 `AI 诊断此题` | 仅传 `refId = runId`、`caseKey = rc.case_key`，**不传 `groupRunIds`** | 仅允许聚焦该 `run_id + case_key` 调用 `read_evidence(run_id, "case:...")`、`fetch_cleaned_agent_trace`、`fetch_agent_runtime_logs`、`inspect_case_definition_and_capabilities` | 首条提示词明确锁定单题聚焦范围，**不注入整组指标或其余用例列表**，Prompt 约束禁止跨题/跨套件拉取 |
| **2. 单场 / 双场 PK（`run` / `pk`）** | 某场 Run 卡片的 `AI 诊断` 或 PK 弹窗 `AI 诊断分析 PK 退化` | 仅传 `refId = runId`（及可选 `baselineRunId`），**不传 `groupRunIds`** | 保持现有 `analyze_run_failures(run_id)`、`compare_eval_runs` 与代表题下钻 | 仅限当前场次（及可选对比基线），不拉取同组其他评测集 |
| **3. 整组横向诊断（`group`）** | 打擂大厅任务组/多选集合头部新增 **`AI 整组诊断`** 按钮 | 传 `refId = "group:<groupKey>"` 与 `groupRunIds: string[]`（去重后的一组 `run_id`） | 新增后端聚合接口 `/api/evaluation/internal/diagnosis-group-summary` 与诊断工具 `summarize_group_runs(run_ids)`：返回各 Run 的 `suite_name`、模型、TSR、L1 通过率、门禁结论、Top 失败指标与代表失败 `case_key` | **摘要按组聚合返回（每场仅返回精简统计与 Top 3 失败索引）**，不一次性展开全部病例正文与 Trace；AI 先做整组归因与优先级排序，再按需挑代表性的 `run_id + case_key` 下钻 |

**关于“一组任务”的数据边界取舍（KISS 原则）**：
- 现阶段前端「打擂任务大厅」同时存在两类用户直觉上的“一组”：一是**同一次批量/同时发起的一批评测任务**（或用户在打擂列表勾选/筛选出的多场跨评测集 Run），二是**同一模型/周期的一组回归测试**。
- 为避免无谓的表结构变更（零数据库迁移），第一期直接基于前端当前视图中的**该组 `run_ids: string[]`**（以及矩阵场景已有的 `matrix_group_id`、或按批次/筛选条件聚合的组卡片）发起整组诊断；后续若需要持久化“多评测集联考批次”，再另行评估扩展字段。
- 在 `createExpertThread` / `listExpertThreads` 中支持 `ref_id = "group:<稳定哈希>"`，保证整组诊断的聊天记录独立归档，不与单场 Run 或单题诊断记录混在一起。

---

## 3. 规划任务清单

### Task 16.1：实现 AI 诊断分析师与出题专家「停止生成」全链路

解决出题专家与诊断分析师发送消息后无法中断长推理或长工具链、只能干等超时的问题。

**状态：** 已完成（done：2026-12-04 `sshmy1` `/browser` 真实流式停止复验通过）。
**完成标准：**
- `platform-api` 新增 `/api/evaluation/studio/experts/threads/{thread_id}/cancel` 端点并覆盖权限校验与取消转发单测；
- `platform-web` 流式发送期间按钮切换为可点击的「停止生成」，点击后立即中断前端 SSE 读取并请求后端取消后台 Run，保留已生成的半截回复且输入框立即可用；
- `eval_copilot` 与 `eval_diagnosis` 两个抽屉均具备停止能力且不影响原有的试跑终止按钮。

**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`
- `apps/platform-api/tests/test_evaluation_studio.py`
- `apps/platform-web/src/services/evaluation/studio.ts`
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`

- [x] 后端新增专家 Run 取消接口并在流式事件中稳定暴露 `run_id`（或后端按 `thread_id` 查询活跃 Run 取消）。
- [x] 前端为 `streamExpertTurn` 接入 `AbortController`，实现 `stopStreaming()` 并改造抽屉操作按钮交互。
- [x] 补充后端接口单测与前端 `EvaluationExpertDrawer.spec.ts` / `useEvalExpertChat` 停止中断单测。

**开发与验证进度：** 已完成后端 `ExpertTurnCancelRequest`、`cancel_expert_turn`及前端 `AbortController` + `stopStreaming()` + 红色「停止生成」按钮改造；`pytest test_evaluation_studio.py`（19 passed）与 `EvaluationExpertDrawer.spec.ts`（8 passed）已通过，并在 `sshmy1` `/browser`（`#cf1217ad` `df-resil-01` 单题诊断线程 `4ccd8205-e6a4-4e43-ba86-19b0e8651c6e`）实测流式中途点击「停止生成」立即中止、保留 818 字思考与工具调用、0 错误横幅且输入框即时解锁。
**下一步：** 已完成收口。

---

### Task 16.2：将打擂大厅 `MLflow Trace ↗` 优化为默认跳转整个会话全景

解决点击用例行上的 `MLflow Trace ↗` 只看到单个 Run/Trace 切片、看不到该用例完整多轮会话调用链的问题。

**状态：** 已完成（done：2026-12-04 修复异步弹窗拦截并部署 `sshmy1` `/browser` 复验通过）。
**完成标准：**
- [RunEvidenceDetail.vue](../../../apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue) 中存在 `thread_id` 时，`openMlflowTrace` 一律构造 `view: "sessions"` 的直达 URL（`#/experiments/{experimentId}/chat-sessions/{threadId}`）；
- 无 `thread_id` 仅存在 `trace_id` 时保持向后兼容，回退 `view: "trace"`；
- 补充前端组件/URL 构造单测验证两种分支输出正确。

**涉及位置：**
- `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue`
- `apps/platform-web/src/modules/evaluation/components/TaskHallOptimization.spec.ts`

- [x] 修改 `openMlflowTrace` 跳转视图策略，优先以 `view: "sessions"` 打开整会话链接。
- [x] 更新或补充前端单测覆盖有 `thread_id` 与无 `thread_id` 两种路径。

**开发与验证进度：** 首次 `sshmy1` `/browser` 实测发现 `about:blank` 占位弹窗异步回填会被浏览器弹窗拦截器抑制，现已在 `RunEvidenceDetail.vue` 补齐后台 `fetchThreadTraces` 预热 `experimentId` 缓存并在点击时同步直达 `window.open(directUrl, "_blank", "noopener")`，前端 11 文件 `65 passed`、`vue-tsc`、`vite build`（`EvaluationStudioPage-BrJpn_gF.js`）通过并上线；已在 `sshmy1` `/browser` 点击 `#460bf130` `df-tool-01` 的 `MLflow Trace ↗` 实测直接弹出 `http://49.233.222.54:9128/#/experiments/54/chat-sessions/41cd78ee-028b-4a03-ae94-8ccb582b947d`。
**下一步：** 已完成收口。

---

### Task 16.3：新增打擂“整组多评测集”AI 诊断并严格隔离单 Case / 单 Run / 整组上下文

让用户可以在打擂大厅对同一组多评测集任务发起全局 AI 分析与优化建议，同时保证单 Case、单场 Run 诊断上下文干净零污染。

**状态：** 已完成（done：2026-12-04 `sshmy1` `/browser` 整组诊断与三档隔离实测通过）。
**完成标准：**
- `platform-api` 新增 `/api/evaluation/internal/diagnosis-group-summary` 内部接口，接收 `project_id` 与 `run_ids`，按权限校验后返回各评测集精简对比摘要（评测集名、状态、综合分、TSR、L1 通过率、高频失败指标及 Top 3 失败 `case_key`），不返回冗余明细；
- `runtime-service` 的 `eval_diagnosis` 新增 `summarize_group_runs(run_ids)` 工具，并在 [prompts.py](../../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py) 中明确三档作用域（单 Case 禁止扩散至全组；单 Run 不扩散至其他套件；整组先横向聚合再择优下钻）；
- `platform-web` 在 [RunResultsPanel.vue](../../../apps/platform-web/src/modules/evaluation/components/RunResultsPanel.vue) 的任务组区域增加「AI 整组诊断」入口，经 [EvaluationStudioPage.vue](../../../apps/platform-web/src/modules/evaluation/EvaluationStudioPage.vue) 向 [EvaluationExpertDrawer.vue](../../../apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue) 与 [useEvalExpertChat.ts](../../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 透传 `groupRunIds`；且确认点击单题「AI 诊断此题」时，请求内容与后端工具调用完全不包含整组信息。

**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`
- `apps/platform-api/tests/test_evaluation_studio.py`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py`
- `apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`
- `apps/platform-web/src/modules/evaluation/components/RunResultsPanel.vue`
- `apps/platform-web/src/modules/evaluation/EvaluationStudioPage.vue`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`

- [x] 后端实现 `/api/evaluation/internal/diagnosis-group-summary` 聚合逻辑与项目权限过滤，并补单测。
- [x] `eval_diagnosis` 注册 `summarize_group_runs` 工具并更新三档作用域 Prompt 隔离规范，补智能体工具单测。
- [x] 前端在打擂大厅补充「AI 整组诊断」入口并打通 `groupRunIds` 上下文透传，确保单 Case / 单 Run 场景不携带 `groupRunIds`。
- [x] 全栈单测、前端 `vue-tsc` + `vite build` 及 `sshmy1` `/browser` 端到端验证通过（已勾选 `#16465851` 与 `#cf1217ad` 点击 `🩺 AI 诊断已选` 发起整组线程 `f07ef404-255c-4046-81b9-1015c2935978` 并调用 `summarize_group_runs`，与单题上下文严格隔离）。

**开发与验证进度：** 已完成后端 `get_diagnosis_group_summary` + `/internal/diagnosis-group-summary`、`eval_diagnosis` 的 `summarize_group_runs` 工具与三档作用域 Prompt 隔离，以及前端打擂大厅「AI 整组诊断」/单组诊断按钮与上下文隔离透传，并全部部署 `sshmy1` 完成 `/browser` 端到端复验（0 报错）。
**下一步：** 已完成收口。

---

## 4. 验证计划（阶段验证与整体验收边界）

1. **阶段验证（Phase）**：
   - `platform-api`：`pytest apps/platform-api/tests/test_evaluation_studio.py -q` 验证专家取消接口与整组诊断摘要接口（含跨项目/跨租户边界）。
   - `runtime-service`：`pytest apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py -q` 验证 `summarize_group_runs` 工具注册与异常容错。
   - `platform-web`：`vitest` 覆盖停止生成状态机、`MLflow Trace` `view: "sessions"` URL 生成、`groupRunIds` 与单 Case 上下文隔离，以及 `vue-tsc --noEmit` + `vite build` 0 错误。
2. **整体验收（Final）**：
   - 在本地隔离全栈环境通过真实浏览器验证：① 出题/诊断专家流式中途点击「停止生成」后中止且历史保留；② 点击 `MLflow Trace ↗` 打开 `#/experiments/.../chat-sessions/...` 整会话页；③ 打擂大厅点击「AI 整组诊断」能同时分析多套评测集，同时点击单题「AI 诊断此题」请求上下文中仅含该题与单场 `run_id`，无整组信息污染。
   - **授权边界**：本地开发与验证不自动等同生产部署；完成全部本地验证并经用户确认后，再执行向 `sshmy1` 的同步部署与服务端回归。
