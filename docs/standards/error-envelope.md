---
status: active
last_verified: 2026-12-27
confidence: high
source_project: docs/projects/20260926-error-response-contract/verification.md
---

# 平台 HTTP 错误出口

当前平台 API 的普通 JSON、文件及 SSE 握手前失败使用以下结构；已开始的 SSE 流不追加 HTTP 错误体。实施进度与未验证项见[错误响应专项](../projects/20260926-error-response-contract/README.md)。

```json
{"error":{"code":"workspace_directory_changed","message":"Directory changed","details":[]},"request_id":"req-example"}
```

- `request_id` 位于根级且等于 `x-request-id` 响应头；响应头 `x-trace-id` 贯穿三端并在 `DiagnosticDetailModal` 中关联日志。`error.extra` 仅在有安全字段时出现。
- **开放式自描述协议（2026-12-27 生效，取代旧 `_PUBLIC_CODES` 封闭白名单）：** `runtime-service` 通过 `RuntimeHttpError` / `http_error_detail` 声明合法正则格式 `code`（`^[a-z0-9][a-z0-9_.-]{1,95}$`）、`safe_public: true`、脱敏有界 `message`（≤240 字符，禁止堆栈特征）及可选 `error_type`、`stage`、`retryable` 时，`platform-api` 直接透传，不再要求手工登记静态白名单。未声明 `safe_public` 的异常（如未捕获 500 / 第三方 SDK 异常）按选项 A 返回安全兜底文案 + 合法 `upstream_error_type` + `upstream_stage` + `upstream_trace_id`，完整脱敏摘要仅写入服务端日志并供管理员排障弹窗通过 `/api/v1/observability/traces/{trace_id}/logs` 查看。
- Runtime 来源401仍强制对外为502 `runtime_delegation_rejected`（即使标记 `safe_public: true`）；403保持403；普通4xx保持状态码；5xx统一转502并保留合法 `code`；超时504。`extra.upstream_status_code` 记录真实来源状态。
- `adapters/langgraph/`（`sdk_client.py`、`runtime_client.py`）与 `runtime-service/webapp.py` 对所有 5xx、传输异常及未声明错误写入结构化脱敏日志，消除沉默吞错；无主链路引用的旧分类器 `run_error_classifier.py` 已下线。
- 前端不得把网络失败、502/503/504 解释为权限撤销，也不得以此清除登录会话。403 只触发对应作用域的权威复核，项目 `/access` 空权限与 `project_not_found` 明确收回访问；路由不存在的 404 不作为撤权依据。
- 上游 `thread_id/reconcile_path` 不透传；仅平台创建Thread结果未知时由平台生成并附加，客户端必须先调用 reconcile，不能直接重建。
- 422详情最多20项，只有有界 `loc/type/message`；上游原文、任意extra、Cookie/Authorization等响应头均不公开。500固定 `internal_server_error` / `Internal server error`。

授权成功的 Thread JSON 中 `error` 和 state/history 中 `tasks[].error` 属于执行错误槽位，保留字符串/对象形状及有限类型。未知对象为 `code=runtime_execution_failed`、固定 `message=Runtime execution failed`；未知字符串为 `Runtime execution failed`。

执行预算异常使用以下固定映射，不公开异常正文/堆栈，不修改原生 Run 状态，不清理普通消息/工具正文。原生 Run GET 没有 error 字段，Thread.error 不能作为历史 Run 的原因。流内对应规则见 [SSE 契约](sse-event.md)。

| 原生精确类型 | 公开 code | 固定 message |
| --- | --- | --- |
| GraphRecursionError | runtime_graph_step_limit_reached | Graph step limit reached |
| ModelCallLimitExceededError | runtime_model_call_limit_reached | Model call limit reached |
| ToolCallLimitExceededError | runtime_tool_call_limit_reached | Tool call limit reached |
| RunTimedOut | runtime_run_timeout | Run time limit reached |
| TokenBudgetExceededError | runtime_token_budget_exhausted | 本次执行因 Token 额度停止，任务可能未完成。 |
| TokenBudgetUnverifiableError | runtime_token_budget_unverifiable | 用量无法确认，本次执行已停止新增工作。 |
| GatewayBudgetExceededError | runtime_gateway_budget_exhausted | 预算已用尽，后续模型调用已停止。 |
| GatewayBudgetUnverifiableError | runtime_gateway_budget_unverifiable | 预算账务无法确认，后续模型调用已停止。 |

Provider TimeoutError/APITimeoutError 保持泛化，不解释为 Run 超时；字符串中含类型名称也不分类。

2026-11-18 预算治理扩展：平台本地在创建新 Run 前已确认跨请求 USD 超额时，返回 HTTP429 `BUDGET_LIMIT_EXCEEDED`，安全 extra 只含最早相关 `resets_at`，并通过现有安全响应头白名单返回 `Retry-After`；账务不可核实返回 HTTP503 `BUDGET_ACCOUNTING_UNAVAILABLE`。二者不是上游状态透传，不增加供应商正文或聚合金额。SSE 建立后保留原 HTTP 状态，使用上表精确类型/完整 `runtime.gateway_budget.exhausted`、`runtime.gateway_budget.unverifiable` 或对应公开码投影；历史 Run Usage 增加 nullable `gateway_budget_stop_code`，completion.reason_code 允许相同点分码。原 Run 状态、读取/停止、权限与会话登录语义不变；不把同 Idempotency-Key 已受理 Run 的只读恢复当成新模型请求。后端与前端剩余范围见[预算验证](../projects/20261118-gateway-budget-and-governance/verification.md)和[交接](../projects/20261118-gateway-budget-and-governance/frontend-handoff.md)。
预算字段是成功 HTTP 响应/事件中的执行原因，不触发登出或权限变更。获批方案与验证见
[执行预算专项](../projects/20261007-agent-execution-budget/verification.md)。

Token 类型和完整 `runtime.token_budget.{exhausted,unverifiable}` / 公开机器码都精确匹配；包含型字符串不分类。实时通知不代表停止确认；旧事件过期后通过 Run Usage 的可选 `token_budget.stop_code` 查询原因。自然回答达到上限可 success 且 stop_code=null。后端证据与前端剩余项见 [F01](../projects/20260913-dearflow-agent/15-token-budget-governance.md)。已批准的旧四码字符串匹配差异仍在专项 R5 记录，不由本轮扩大修改。

已知 Workspace 错误按完整五码精确投影为稳定码和固定说明，原生 `RuntimeWorkspaceError` 的 `message` 可作为精确机器码来源；不从嵌入文本抽码。详见 [Workspace 交接契约](../projects/20261007-agent-workspace-resilience/frontend-handoff.md)。不修改原生 Run 状态，普通消息/工具正文、artifact/result 不是执行错误槽位；私有字段仍递归清理。

重复工具调用保护使用精确执行码 `runtime.loop.detected`。可信 `RuntimeExecutionError` 的完整 `code`（或未提供 code 时的 message）必须等于该码；公开对象的固定 message 为“检测到工具重复调用，本次运行已停止，请调整任务后继续。”。字符串错误槽位只保留完整机器码，带前后缀的文本继续泛化；已投影对象可再次安全清洗，不丢失精确码。不从普通模型/工具正文猜测停止原因。它是 Run 原生 error 的原因，不是 HTTP 鉴权错误、取消或超时，不触发自动重试或登出。

diagnostics v1 增加可选 `loop_detections=[]`（最多20条）；只公开 observation_id、scope、namespace、两个通知码及固定 3/3 或 5/5 的 repetitions/threshold。graph_executions 可返回上述精确执行码，model_errors 保持模型专用。`runtime_loop_state` 在写入口递归拒绝、读出口递归清理，签名和工具原文不进入诊断。实现、默认关闭策略及前端交接见 [F02 专题](../projects/20260913-dearflow-agent/15-f02-loop-detection.md) 和 [实现版契约](../projects/20260913-dearflow-agent/16-f02-frontend-handoff.md)。前端与生产启用尚未验收。

隐私保护失败仅识别完整 `runtime.privacy.redaction_failed` 字符串，或 `RuntimePrivacyError` 的精确机器码对象；固定说明为“隐私保护处理失败，本次模型请求未发送。”。Runtime HTTP 来源 500 对外转 502，保留该码及 `error.extra.upstream_status_code=500`；已建流的失败沿原执行错误槽位投影，不追加 HTTP Envelope。说明只指失败的这一次模型调用，不代表整个 Run 从未调用模型或工具副作用已回滚。当前 Run GET/列表与 Thread GET 不提供 error 字段，历史原因应读取对应持久事件或 state/history 的 task 错误，不能用最新 Thread 原因补历史归因。该错误不触发登录、权限清理或自动重发原文。契约测试与实施边界见 [F05 验证](../projects/20261009-agent-pii-redaction/verification.md)。

`GET /api/langgraph/threads/{thread_id}/runs/{run_id}/diagnostics` 的 provider 分类是 HTTP 200 安全 DTO 数据，不是 HTTP 错误码；`provider_auth_failed/provider_access_denied` 不触发平台登出或撤权。未启用/未录入/观测后端不可用以 availability 返回；授权拒绝、非法上游 DTO 等仍走本 Envelope。见 [诊断契约](../projects/20261006-agent-observability-hardening/03-run-diagnostics-query.md)。同一 v1 DTO 新增可选 `workspace_executions=[]`（最多20条），以及 graph/startup 的 Workspace 白名单错误码；不新增 HTTP 错误码、路由或权限，`model_errors` 保持模型专用。Workspace 执行错误仍是原生失败终态数据，HTTP200 诊断或 SSE 握手成功不代表 Run 成功。

会话 Stop 的 `confirmation_unavailable` 是合法回执 phase，不是 HTTP 错误；POST 202 只证明请求受理，不能据此显示执行已停止。POST 502/504 或网络断开时提交结果可能未知，客户端保留原 scope/body/Idempotency-Key 对账，不用新 key 重发。公开存储错误沿既有 503→502 转换，不增加特殊 503 透传。见 [Stop 实现版交接](../projects/20261007-agent-run-cancellation/frontend-handoff.md)。

后台任务四接口使用相同 Envelope：已登记 `background_task_not_found`（404）、`background_task_denied`（403）、`invalid_background_task_cursor/invalid_background_task_query`（422）；`background_task_storage_unavailable/background_task_control_unavailable` 来源503公开502并保留安全码。Task 的 failed/timed_out/unknown、日志 available=false、delivery unknown 是 HTTP200 DTO 事实，cancel 的202仅证明取消意图已受理。不得把它们当作登录失效、模型 Run 已停止或资源已回收。实际字段与原因码见 [后台交接](../projects/20261009-agent-generic-production-capabilities/frontend-handoff.md)。
