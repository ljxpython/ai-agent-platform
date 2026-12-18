# 当前项目高可用高并发部署实践指南（基于 `ai-agent-platform`）

> **理论篇参考**：[high-concurrency-agent-deployment-theory.md](./high-concurrency-agent-deployment-theory.md)
> **架构拓扑图**：[arch-high-concurrency-k8s.html](../diagrams/arch-high-concurrency-k8s.html)
> **演进决策记录**：[20261218-high-concurrency-k8s-deployment-architecture.md](../decisions/20261218-high-concurrency-k8s-deployment-architecture.md)

---

## 1. 现状盘点：项目已具备哪些高可用底座？

当前项目已围绕单机/Docker Compose（`deploy/docker-compose.stack.yml`）搭好了清晰的组件边界与核心机制，迁往 K8s 高并发架构不需要推倒重来：

| 模块 | 当前已落地能力 | 核心源码 / 配置位置 |
| :--- | :--- | :--- |
| **服务拆分** | `platform-web`、`platform-api`、`runtime-service`、`sandbox_node` 已职责分离 | `deploy/docker-compose.stack.yml`、`apps/runtime-service/deploy/runtime-sandbox-node.service` |
| **健康检查与指标** | `platform-api` 暴露 `/health` 与 `/metrics`；`runtime-service` 暴露 `/metrics` | `apps/platform-api/src/platform_api/entrypoints/http/system.py`、`apps/runtime-service/src/runtime_service/webapp.py` |
| **SSE 心跳与断点续传** | 网关支持 `: heartbeat\n\n` 保活；`Last-Event-ID` 透传续传 | `apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py`、`apps/platform-api/src/platform_api/adapters/langgraph/runs_sdk_adapter.py` |
| **状态持久化与并发队列** | `langgraph_runtime_pg` 持久化 Checkpoint；`MessageQueueMiddleware` + `MessageInbox` 防止同 Thread 并发写乱 | `apps/runtime-service/src/runtime_service/middlewares/message_queue.py` |
| **沙箱隔离与背压雏形** | `sandbox_node` 强制非 root、`--network=none`、`docker inspect` 验身、`max_active` 容量拒绝（429） | `apps/runtime-service/src/runtime_service/workspace/docker_policy.py`、`apps/runtime-service/src/runtime_service/sandbox_node/engine.py` |
| **观测底座** | Prometheus + Grafana + Loki 编排及基础看板已就绪 | `deploy/observability/prometheus.yml`、`deploy/observability/dashboards/platform-overview.json` |

---

## 2. 落地第一步：K8s 工作负载拆分与优雅下线改造

### 2.1 网关与长连接参数对齐（对接 `deploy/nginx/default.conf`）
当前 `deploy/nginx/default.conf` 的 `/api/` 仅做了基础 `proxy_pass`。在 K8s Ingress 或前端 Nginx 网关中，必须为 SSE 流式路径显式增加：
- `proxy_buffering off;`（禁止缓冲，确保大模型吐字与 `: heartbeat\n\n` 毫秒级直达浏览器）
- `proxy_read_timeout 300s;`（避免长思考或慢工具期间被网关 60s 默认超时掐断）

### 2.2 `platform-web`、`platform-api` 与 `runtime-service` 部署策略
- **`platform-web`**：优先通过构建产物上传 CDN/OSS 托管；若部署在 K8s 内，配置 2~3 副本轻量 Nginx Deployment，HPA 按常规 CPU/QPS 扩展即可。
- **`platform-api`**：无状态 Deployment，配置 `readinessProbe` 指向 `/health`，使用 K8s HPA v2 监听 `/metrics` 中的 `active_sse_connections` 扩容。
- **`runtime-service`**：
  - Deployment 必须设置 **`terminationGracePeriodSeconds: 240`** 与 **`lifecycle.preStop`（`sleep 10`）**，保证收到 `SIGTERM` 后先从 Service 摘除，再等待运行中的 LangGraph Superstep 写完 Postgres Checkpoint 安全退出。
  - 使用 **KEDA** 监听活跃 Run 数与 `background_tasks` 队列积压自动扩缩容。

### 2.3 `sandbox_node` 专用节点池隔离
- 为专门承载代码沙箱的宿主机节点打上标签与污点（如 `workload=sandbox:NoSchedule`），将 `sandbox_node` 通过 `NodeAffinity` + `Toleration` 固定调度至该节点池，保留非 root 启动与 `/var/run/docker.sock` 挂载。
- `runtime-service` 通过 `workspace/node_client.py`（mTLS）访问沙箱池；若多节点扩展，需配合基于 `thread_id` 的一致性哈希路由或底层共享分布式存储挂载 `/workspaces`。

---

## 3. 落地第二步：接入 Redis 分布式限流、熔断与工具缓存

目前 `ModelResilienceMiddleware` 的 `cooldowns` 仅限单次请求内有效，且工具结果无缓存层。多副本扩展后需引入 Redis 集群补齐四项共享能力：
1. **租户并发限流**：在 `platform-api` 的 `runtime_gateway` 入口按 `tenant_id` 限制最大并发 Run 数，超限直接返回 `429`。
2. **模型 TPM / RPM 令牌桶**：在模型调度层通过 Redis 令牌桶按 `(provider, model_id)` 预扣配额，快见底时提前排队或路由至 `fallback_model`。
3. **跨 Pod 全局熔断器（`ModelCircuitBreaker`）**：挂载在 `ModelResilienceMiddleware` 外层，将错误率滑动窗口与 `OPEN` 冷却时间戳写入 Redis，主模型故障时全集群零延迟切到 Tier 2 备选模型。
4. **确定性只读工具缓存（`ReadOnlyToolCacheMiddleware`）**：对知识库检索、文档解析、Research 只读工具缓存 60~180 秒，Key 严格包含 `tenant_id:project_id:tool_name:args_hash`。

---

## 4. 落地第三步：补齐 Prometheus 关键埋点与数据库防护

### 4.1 升级 `metrics.py` 与 Prometheus 发现机制
当前 `runtime_service/observability/metrics.py` 仅埋了 5 个基础指标，且 `deploy/observability/prometheus.yml` 仍静态指向 `127.0.0.1:2142` 与 `127.0.0.1:8123`：
1. 将 `prometheus.yml` 改为 K8s `ServiceMonitor` / Pod 自动发现；
2. 在 `RuntimeMetricsRegistry` 中补齐以下生产告警必需指标：
   - `runtime_ttft_seconds`（Histogram，用于计算 `ttft_p95`）
   - `runtime_model_fallback_total`（Counter，用于计算 `fallback_ratio`）
   - `runtime_token_cost_usd_total`（Counter，用于计算 `token_burn_rate`）
   - `runtime_event_loop_lag_seconds`（Gauge/Histogram，监控异步事件循环是否被同步代码阻塞）
   - `runtime_stop_reason_total`（Counter，按 `doom_loop`、`timeout`、`budget` 等终态分类）

### 4.2 解除 PostgreSQL 瓶颈
高并发下 `langgraph_runtime_pg` 的高频 Checkpoint 写入极易打满数据库连接池：
- 在应用与 Postgres 主库之间部署 **PgBouncer** 连接池；
- 确保生产环境显式开启 **`AGENT_CONTEXT_MANAGEMENT_ENABLED=1`**（已在 `sshmy1` 确认开启），让 `ResultFilesystemMiddleware` 拦截超大工具输出落盘，避免几百 KB 原文直接写进 Checkpoint JSONB 拖垮数据库 I/O。

---

## 5. 落地第四步：灰度发布、热切换与回滚操作规范

1. **Prompt 与模型路由热切换（1 秒回滚）**：
   - 利用现有的 `platform-api` 模型目录（`runtime_catalog`）与 `platform_runtime` 下发通道，在网关层按 `tenant_id` 白名单或流量比例切分灰度组，透传 `experiment_variant` 到 MLflow/Langfuse。异常时直接在配置中心切回旧版 `model_id` / `prompt_version`，无需重启 Pod。
2. **代码金丝雀与 Checkpoint 兼容检查**：
   - 发版先起 1 个金丝雀 Pod 接 5%~10% 流量观察 15 分钟再全量。
   - **发版前必查**：所有持久化 State（`WorkingMemoryState`、`ExecutionBudgetState`、`OffloadingState` 等）严禁删除或重命名已有字段，新增字段必须使用 `NotRequired` 或提供默认值，确保老 Pod 挂起的 `HITL` 审批任务可在新 Pod 上无损恢复。
