# EvalFlow 跟踪跳转链接修复

## 业务背景与问题

用户在平台前端（`platform-web`）查看对话或运行轨迹时，点击右上角「EvalFlow 链路树 ↗」、Turn 上的 `Trace: xxx ↗`、消息下的 Trace 链接或诊断弹窗中的跳转按钮，都会错误跳转到默认实验 `http://49.233.222.54:9128/#/experiments/6`（`ai-agent-platform-traces`）下，导致页面为空、找不到对应 Run 或会话。

经排查，根因有四点：
1. `runtime-service` 在携带 `project_id` 时将 Trace 写入名为 `project-{project_id}` 的专属实验，而非实验 `6`。
2. `platform-web` 原先由浏览器直接 `fetch` EvalFlow 的 `/api/2.0/mlflow/experiments/get-by-name` 与 `/ajax-api/2.0/mlflow/traces`，但线上 EvalFlow 开启了认证（返回 `401`）且存在跨端口限制，导致前端拿不到真实 `experiment_id` 与 `tr-...` Trace ID，全部静默回退到默认值 `"6"` 和 UUID `run_id`。
3. `TrajectoryView.vue` 的总 Thread 跳转未传 `view: "sessions"`，未能直达 `#/experiments/{experimentId}/chat-sessions/{threadId}`。
4. `ChatMessageList.vue` 与 `DiagnosticDetailModal.vue` 未传递真实 `experimentId`，同样回退到 `"6"`。

## 目标与方案

- 由已持有 EvalFlow 认证凭据的 `runtime-service` 提供 Thread 级 Trace 索引查询（返回真实 `experiment_id` 与 `run_id -> tr-...` 列表），并在 `/diagnostics` 响应的 `trace` 中补充 `experiment_id`。
- `platform-api` 网关新增 `GET /api/langgraph/threads/{thread_id}/traces` 透传接口，复用 `diagnostics-read` 鉴权。
- `platform-web` 改用后端代理接口获取 `experiment_id` 与 `tr-...` 映射，总 Thread 跳转使用 `view: "sessions"`，单 Run/Turn 跳转使用 `tr-...` 详情页或实验内搜索页。

## 文档导航

- [方案设计](plan.md)
- [任务清单](tasks.md)
- [验证记录](verification.md)
