# 方案设计

## 1. 跨服务接口契约

### 1.1 新增 Thread 级 Trace 索引接口

- `runtime-service`：`GET /internal/threads/{thread_id}/traces`
  - 鉴权：复用 `_authorize_diagnostics_read(thread_id, authorization)`，要求 `diagnostics-read` scope 与当前项目/Thread 读权限。
  - 逻辑：使用已配置 `MLFLOW_TRACKING_URI` 与认证凭据的 `MlflowClient`，优先查找 `project-{project_id}` 实验，不存在时回退 `MLFLOW_EXPERIMENT_NAME`（默认 `ai-agent-platform-traces`）；在该实验下按 `metadata.`mlflow.trace.session` = '{thread_id}'` 检索 Trace 列表并按 `timestamp_ms` 升序返回。
  - 响应体：
    ```json
    {
      "experiment_id": "12",
      "traces": [
        {
          "request_id": "tr-xxxx",
          "timestamp_ms": 1732920000000,
          "session_id": "...",
          "run_id": "..."
        }
      ]
    }
    ```
- `platform-api`：`GET /api/langgraph/threads/{thread_id}/traces`
  - 鉴权：`resolve_operation` 对 `/traces` 结尾路径返回 `diagnostics-read`，校验项目角色与 Thread 读权限后透传 `runtime-service`。

### 1.2 扩展 `/diagnostics` 响应 `trace.experiment_id`

- `runtime-service` 在 `query_run_diagnostics` 返回 `trace` 对象时附加 `experiment_id`（可选字段）。
- `platform-api` 的 `TraceReference` 与 `platform-web` 的诊断 Schema 允许可选字段 `experiment_id?: string | null`。

## 2. 前端跳转逻辑修正

- **总 Thread 跳转**（`TrajectoryView.vue` 右上角「EvalFlow 链路树 ↗」）：
  - 传入 `view: "sessions"` 与真实 `experimentId`，目标 URL 为：`{base}/#/experiments/{experimentId}/chat-sessions/{threadId}`。
- **单 Run / Turn 跳转**（`TrajectoryLedger.vue`、`TrajectoryInspector.vue`、`ChatMessageList.vue`、`DiagnosticDetailModal.vue`）：
  - 使用从后端拿到的 `experimentId` 与 `tr-...` Trace ID，目标 URL 为：`{base}/#/experiments/{experimentId}/traces/{traceId}`；
  - 无 `tr-...` 仅持有 `run_id` 时，跳至该实验下搜索页：`{base}/#/experiments/{experimentId}/traces?search={runId}`。
