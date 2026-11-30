# 验证记录

## 阶段验证（Phase）

### 1. runtime-service 阶段验证（通过）

- 命令：`apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/observability/test_mlflow_diagnostics_e2e.py -q`
- 结果：`8 passed`（含新增 `test_query_thread_traces_returns_project_experiment_and_traces` 与 `trace.experiment_id` 断言，使用本地 SQLite MLflow 后端）。

### 2. platform-api 阶段验证（通过）

- 命令：`apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_run_diagnostics.py -q`
- 结果：`30 passed`（含新增 `test_thread_traces_service_and_http_route`，Mock 上游与认证上下文）。

### 3. platform-web 阶段验证（通过）

- 命令：`pnpm --dir apps/platform-web exec vitest run src/services/observability/langfuse-url.spec.ts src/modules/chat/components/DiagnosticDetailModal.spec.ts`
- 结果：`28 passed`（`langfuse-url.spec.ts` 19 项 + `DiagnosticDetailModal.spec.ts` 9 项）。
- 命令：`pnpm --dir apps/platform-web exec vue-tsc --noEmit`
- 结果：退出码 `0`，类型检查无错误。

## 整体验收（Final）

### 生产部署与基础探针验证（2026-11-30，已部署至 `sshmy1`）

- 增量同步后端 8 个改动文件至 `/opt/ai-agent-platform/`（属主 `aiplatform:aiplatform`），同步 `platform-web` 生产构建产物至 `/www/wwwroot/agent-platform/`（属主 `www:www`）。
- 重启服务并确认均为 `active (running)`、`NRestarts=0`：
  - `agent-runtime-api`：PID `4088597`
  - `agent-platform-api`：PID `4088598`
  - `agent-runtime-worker`：PID `4088599`
- 健康探针与路由验证：
  - `http://127.0.0.1:8123/ok` → `200`
  - `http://127.0.0.1:2142/_system/probes/ready` → `200`
  - `http://127.0.0.1/`（前端首页）→ `200`
  - `http://127.0.0.1:2142/api/langgraph/threads/00000000-0000-0000-0000-000000000000/traces`（未认证）→ `401`（路由已生效并受鉴权保护）

待用户在浏览器登录线上页面复核：
1. 右上角「EvalFlow 链路树 ↗」跳转至 `/#/experiments/{projectExpId}/chat-sessions/{threadId}`；
2. 各 Turn / Run / 消息 / 诊断弹窗跳转至 `/#/experiments/{projectExpId}/traces/{tr-xxxx}` 且页面正确加载对应 Trace。
