# 高并发部署（K8s 水平扩展、限流熔断、监控报警与灰度回滚）演进方案

- **状态**：待立项（Proposed）
- **日期**：2026-12-18
- **可视化架构图**：
  - [arch-high-concurrency-k8s.html](../diagrams/arch-high-concurrency-k8s.html)（交互式 K8s 高并发演进拓扑图，源码：[arch-high-concurrency-k8s.architecture.json](../diagrams/arch-high-concurrency-k8s.architecture.json)）
- **深度知识库（理论与实践双篇）**：
  - 理论篇：[high-concurrency-agent-deployment-theory.md](../knowledge/high-concurrency-agent-deployment-theory.md)
  - 项目实践篇：[high-concurrency-agent-deployment-practice.md](../knowledge/high-concurrency-agent-deployment-practice.md)
- **关联决策**：
  - [20261218-agent-guardrails-and-deterministic-control-audit.md](./20261218-agent-guardrails-and-deterministic-control-audit.md)
  - [20261218-agent-context-and-checkpointing-audit.md](./20261218-agent-context-and-checkpointing-audit.md)
  - [20261218-agent-latency-cost-and-caching-audit.md](./20261218-agent-latency-cost-and-caching-audit.md)
- **关联源码与部署配置**：
  - 现有编排与网关：`deploy/docker-compose.stack.yml`、`deploy/nginx/default.conf`
  - 监控与告警配置：`deploy/observability/prometheus.yml`、`deploy/observability/dashboards/platform-overview.json`、`deploy/observability/examples/evalflow-inspection.rules.yml`
  - 现有 Prometheus 埋点：`apps/runtime-service/src/runtime_service/observability/metrics.py`
  - 长连接与断线续传：`apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py`、`apps/platform-api/src/platform_api/adapters/langgraph/runs_sdk_adapter.py`
  - 沙箱隔离与背压：`apps/runtime-service/src/runtime_service/sandbox_node/engine.py`、`apps/runtime-service/deploy/runtime-sandbox-node.service`

---

## 1. 背景与总体拓扑

Agent 服务与传统无状态 CRUD 微服务的本质差异在于：**单次请求周期长（30~120s SSE 长连接）、CPU 极低（主要阻塞在异步等待大模型与工具 I/O）、且伴随高频 Postgres Checkpoint 写入与上游大模型严格的 TPM/RPM 限流**。因此不能直接套用“按 CPU 扩缩容 + 30 秒强制下线”的常规 K8s 策略。

从当前单机/Compose 部署平滑演进至高并发 K8s 集群的目标拓扑如下：

```mermaid
flowchart LR
    Client["用户浏览器 (platform-web SSE)"] -->|"HTTPS / SSE"| Ingress["K8s Ingress / Nginx (proxy_buffering off)"]
    Ingress -->|"静态资源"| Web["platform-web (CDN 或多副本 Nginx)"]
    Ingress -->|"Last-Event-ID 续传"| GW["platform-api (HPA: active_sse)"]
    GW -->|"流式透传"| RT["runtime-service (KEDA · 240s优雅下线)"]
    RT -->|"熔断 + TPM令牌桶"| LLM["上游大模型集群 (Tier1 + Tier2)"]

    CFG["配置中心 (Prompt/路由 1s热切)"] -.->|"灰度规则"| GW
    GW <-->|"租户并发数"| Redis["Redis 集群"]
    RT <-->|"TPM桶 / 熔断 / 工具缓存"| Redis
    RT <-->|"Checkpoint / Inbox"| PG["PostgreSQL (+ PgBouncer)"]

    RT -->|"mTLS + 背压"| Sandbox["sandbox_node 专用节点池 (Taint/Affinity)"]
    GW -.->|"scrape /metrics"| Prom["Prometheus + Grafana"]
    RT -.->|"scrape /metrics"| Prom
    RT -.->|"Fail-Soft 异步"| Trace["MLflow / Langfuse"]
```

---

## 2. 分层架构、无状态边界与 K8s 水平扩展

### 2.1 哪些组件无状态可扩？哪些有状态受限？

| 组件 | 状态属性 | K8s 扩展策略 | 关键配置与注意点 |
| :--- | :--- | :--- | :--- |
| **`platform-web` 静态托管** | 无状态 | 放 CDN / OSS；或 K8s 2~3 副本 Nginx Deployment | 图示中在集群外的是用户浏览器客户端；托管静态资源的 Web 容器需多副本防单点 |
| **`platform-api`** | 进程无状态（状态外置 DB/Redis） | **HPA v2 按 `active_sse_connections` 扩容**（不用 CPU） | Ingress 开启 `proxy_buffering off` 与长超时，保障 SSE 推送与 `: heartbeat\n\n` |
| **`runtime-service`** | 进程无状态（执行期有长任务） | **KEDA 按 `in_flight_runs` / 队列积压扩缩** | **扩易缩难**：配置 `terminationGracePeriodSeconds: 240` + `preStop: sleep 10`，收到 `SIGTERM` 拒接新 Run，等当前 Superstep 写完 Checkpoint 再退出；前端凭 `Last-Event-ID` 无感重连 |
| **`sandbox_node`** | **有状态**（绑定本地 `/workspaces` 与 Docker Daemon） | **独立宿主机节点池**（`NodeAffinity` + `Taint` 隔离） | 与业务 Pod 物理隔离；多副本扩展需配合会话粘性路由或底层共享存储 |
| **`PostgreSQL` / `Redis`** | **有状态核心** | 主从高可用 + PgBouncer 连接池 / Redis 集群 | 长对话历史与 Checkpoint 存 Postgres，不放 Redis |

---

## 3. 限流、背压（Backpressure）、TPM 令牌桶与 Redis 职责

### 3.1 四层流量与配额控制
1. **网关并发数限流**：在 `platform-api` 入口按 `tenant_id` 限制最大并发 Run 数，超限返回 `429`。
2. **上游模型 TPM / RPM 令牌桶**：
   - 大模型厂商同时限制 **RPM（每分钟请求数）** 与 **TPM（每分钟总 Token 数）**。Agent 单次携带数万 Token 上下文极易撞穿 TPM 引发雪崩。
   - 在调用模型前通过 Redis 令牌桶按 `(provider, model_id)` 预扣估算 Token；配额将尽时主动排队或平滑分流至 Tier 2 备选厂商。
3. **跨 Pod 全局熔断器（Circuit Breaker）**：
   - 像空气开关一样防止主模型故障期间每个新请求都傻等 30s 超时。任一 Pod 检测到主模型连续失败/错误率超阈值，通过 Redis 同步状态跳闸（`OPEN` 30s），期间所有新流量 0 延迟直切备用模型。
4. **沙箱背压（Backpressure）**：
   - 当下游 `sandbox_node` 达到 `max_active` 容器上限时，明确返回 `429 sandbox_capacity_reached` 拒绝新任务，迫使上游降速或排队，保护正在执行的容器不被宿主机 OOM/磁盘打满拖垮。

### 3.2 Redis 集群承载的四类轻量状态
1. 租户并发 Run 计数器；
2. 模型 TPM / RPM 令牌桶；
3. 跨 Pod 共享的 `ModelCircuitBreaker` 状态；
4. 短 TTL（60s~180s）确定性只读工具结果缓存（Key 必须包含 `tenant_id + project_id`）。

---

## 4. 监控报警与 Prometheus 埋点对账

### 4.1 现有埋点核实（`runtime_service/observability/metrics.py`）
当前 `/metrics` 仅暴露了以下 5 个基础指标：
- `runtime_agent_runs_total`（`graph_id`, `outcome`）
- `runtime_agent_run_duration_seconds`（`graph_id`）
- `runtime_model_calls_total`（`provider`, `model`, `outcome`）
- `runtime_loop_detection_tripped_total`（`code`）
- `runtime_sandbox_containers_active`

### 4.2 待补齐的高并发生产关键指标与告警阈值
`deploy/observability/prometheus.yml` 需从静态 `127.0.0.1` 迁移为 K8s `ServiceMonitor` 自动发现，并在 `RuntimeMetricsRegistry` 中补齐以下指标：

| 指标名称 | 监控含义 | 建议 P1 告警红线 |
| :--- | :--- | :--- |
| **`ttft_p95`（首字延迟）** | 95% 用户发出提问到看到首字的耗时（目前仅 `eval-runner` 探针统计，未进 `/metrics`） | 持续 > 8,000 ms（`flash` 模式 > 3,000 ms） |
| **`fallback_ratio`（备选模型占比）** | 流量被迫切到 Tier 2 备选模型的比例，反映主模型健康度 | 5 分钟 > 20% |
| **`token_burn_rate`（分钟烧钱速率）** | 实时 Token/费用消耗速率（目前仅异步落库 PG，未进 `/metrics`） | 突增超基线 3 倍（防刷接口或无限递归） |
| **`event_loop_lag_seconds`** | 异步事件循环阻塞时长，用于排查同步 I/O 卡死协程池 | > 100 ms |

---

## 5. 灰度发布、秒级回滚与 Checkpoint 兼容

1. **配置与代码解耦（1 秒热回滚）**：
   - **Prompt 与模型路由热切换**不是独立微服务，而是由 `platform-api` 控制面通过配置/版本表驱动的动态参数下发（依托现有的 `runtime_catalog` 与 `platform_runtime` 上下文注入）。
   - 在网关层按 `tenant_id` 白名单或比例切分灰度流量（透传 `experiment_variant` 至 Trace），若 Online Eval 或反馈指标异常，直接切回旧版本配置，**无需重启 Pod，1 秒生效**。
2. **代码金丝雀 Pod（Canary Pod）**：
   - 镜像发布先起 1 个（或 5%~10% 流量）新版本 Pod 与老集群并行，观察 15 分钟 `run_error_rate` 与 `event_loop_lag` 无异常后再全量滚动；异常则秒级摘除新 Pod。
3. **Checkpoint Schema 向后兼容铁律**：
   - 因使用 `langgraph_runtime_pg` 持久化 `HITL` 挂起与图状态，新版本代码对 `AgentState` / `WorkingMemoryState` / `ExecutionBudgetState` 必须严格遵守**只增不删、新增字段必为 `NotRequired` 且带默认值**，确保老版本 Pod 挂起的审批任务在用户恢复打到新 Pod 时能无损反序列化。

---

## 6. 高并发下的核心性能瓶颈排序

在算力水平扩展后，系统真正的瓶颈依次在于：
1. **第一瓶颈：上游大模型 API 的 TPM/RPM 配额与生成速度**（需靠多供应商 Fallback + TPM 令牌桶 + 分级路由 + Prompt Caching 缓解）；
2. **第二瓶颈：PostgreSQL 的 Checkpoint 高频写入与连接池**（多步长任务高频写大 JSONB 快照极易打满连接池与磁盘 I/O，需上 PgBouncer、严格落盘大工具输出并定期归档旧 Checkpoint）；
3. **第三瓶颈：沙箱宿主机资源**（`sandbox_node` 并发拉起容器的磁盘 I/O 与冷启动开销）。
