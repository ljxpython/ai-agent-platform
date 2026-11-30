# 任务清单

### Task 1：runtime-service 提供 Thread Trace 索引并在诊断中返回 experiment_id

**状态：** 已完成（done）。
**完成标准：** `GET /internal/threads/{thread_id}/traces` 可按项目专属实验查询并返回 `experiment_id` 与有序 `traces` 列表；`query_run_diagnostics` 返回的 `trace` 包含 `experiment_id`；单元测试通过。
**涉及位置：** `apps/runtime-service/src/runtime_service/observability/query.py`、`apps/runtime-service/src/runtime_service/http/diagnostics.py`、`apps/runtime-service/src/runtime_service/webapp.py`、`apps/runtime-service/tests/observability/test_mlflow_diagnostics_e2e.py`

- [x] 实现 `query_thread_traces` 与 `GET /internal/threads/{thread_id}/traces`
- [x] 在 `query_run_diagnostics` 的 `trace` 字段补充 `experiment_id`
- [x] 补充并运行 `runtime-service` 单元测试

**开发与验证进度：** 已实施并完成单元测试，`test_mlflow_diagnostics_e2e.py` 8 项全部通过（含新增 `test_query_thread_traces_returns_project_experiment_and_traces`），此前 `tests/observability/` 189 项通过。尚未部署至 `sshmy1` 线上联调验证。
**下一步：** 部署至 `sshmy1` 后在真实环境中验证整条链路。

---

### Task 2：platform-api 网关透传 Thread Trace 索引并兼容 experiment_id

**状态：** 已完成（done）。
**完成标准：** `GET /api/langgraph/threads/{thread_id}/traces` 走 `diagnostics-read` 鉴权并透传上游响应；`TraceReference` 校验允许可选 `experiment_id`；单元测试通过。
**涉及位置：** `apps/platform-api/src/platform_api/adapters/langgraph/runtime_gateway_upstream.py`、`apps/platform-api/src/platform_api/modules/runtime_gateway/`、`apps/platform-api/tests/test_run_diagnostics.py`

- [x] 新增 `get_thread_traces` 上游客户端、服务方法与 HTTP 路由
- [x] 更新 `TraceReference` 允许 `experiment_id`
- [x] 补充并运行 `platform-api` 单元测试

**开发与验证进度：** 已实施并完成单元测试，`test_run_diagnostics.py` 30 项全部通过（含新增 `test_thread_traces_service_and_http_route`）。尚未部署至 `sshmy1` 线上联调验证。
**下一步：** 部署至 `sshmy1` 后在真实环境中验证整条链路。

---

### Task 3：platform-web 改用后端代理接口并修正总 Thread 与单 Run 跳转 URL

**状态：** 已完成（done）。
**完成标准：** 前端通过 `/api/langgraph/threads/{thread_id}/traces` 获取真实 `experiment_id` 与 `tr-...` 映射；总 Thread 跳转使用 `view: "sessions"` 直达 `/#/experiments/{expId}/chat-sessions/{threadId}`；各 Run/Turn/消息/诊断跳转均携带真实 `experimentId`；前端单测与类型检查通过。
**涉及位置：** `apps/platform-web/src/services/observability/langfuse-url.ts`、`apps/platform-web/src/modules/chat/components/trajectory/TrajectoryView.vue`、`apps/platform-web/src/modules/chat/components/ChatMessageList.vue`、`apps/platform-web/src/modules/chat/components/DiagnosticDetailModal.vue`、`apps/platform-web/src/modules/chat/diagnostics/types.ts`、`apps/platform-web/src/services/observability/langfuse-url.spec.ts`

- [x] 在 `langfuse-url.ts` 新增 `fetchThreadTraces`（调用 `/api/langgraph/threads/{thread_id}/traces` 并缓存 `experimentId` 与 `run_id -> tr-...` 映射）
- [x] 更新 `TrajectoryView.vue` 总 Thread 跳转传入 `view: "sessions"` 并使用 `fetchThreadTraces`
- [x] 更新 `ChatMessageList.vue` 与 `DiagnosticDetailModal.vue` 传入 `projectId` / `experimentId`（及诊断 `trace.experiment_id`）
- [x] 补充并运行 `platform-web` 单元测试与 `vue-tsc`

**开发与验证进度：** 已实施并完成验证：`langfuse-url.spec.ts`（19 passed）与 `DiagnosticDetailModal.spec.ts`（9 passed）共 28 项通过，`vue-tsc --noEmit` 0 错误通过。尚未构建并部署至 `sshmy1` 线上验证。
**下一步：** 构建前端并部署至 `sshmy1` 后进行线上整体验收。
