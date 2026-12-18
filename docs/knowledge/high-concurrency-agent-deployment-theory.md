# 高可用与高并发 Agent 部署架构设计（理论篇）

> **关联架构图**：[arch-high-concurrency-k8s.html](../diagrams/arch-high-concurrency-k8s.html)
> **项目实践篇**：[high-concurrency-agent-deployment-practice.md](./high-concurrency-agent-deployment-practice.md)
> **演进决策记录**：[20261218-high-concurrency-k8s-deployment-architecture.md](../decisions/20261218-high-concurrency-k8s-deployment-architecture.md)

---

## 1. 为什么不能直接套用传统 Web 微服务的部署经验？

传统 CRUD 微服务的特点是**请求耗时短（几十毫秒）、CPU 密集或短数据库读写、完全无状态**。而生产级 Agent 服务具有三个截然不同的运行时特征：
1. **长连接与长耗时**：一次 SSE 流式请求动辄持续 30~120 秒，期间绝大部分时间在异步等待上游大模型吐字或等待工具/沙箱 I/O，**Pod 的 CPU 利用率极低**。
2. **高频有状态持久化**：每完成一个思考/工具步（Superstep），都要把完整状态快照（Checkpoint）序列化写入数据库；同时存在人工审批（HITL）挂起跨天恢复的场景。
3. **强受限于上游配额**：上游大模型供应商对 **RPM（每分钟请求数）** 与 **TPM（每分钟 Token 数）** 有严格限流，单次 Agent 请求可能触发 10+ 次模型调用与数万 Token 消耗。

---

## 2. K8s 分层架构与水平扩展

### 2.1 三层物理拆解
高并发下必须将不同资源画像的组件拆开独立扩缩容：
- **静态前端托管层**：浏览器运行的是客户端 JS（SPA），托管静态资源的 Nginx 应放到 CDN/OSS，或在 K8s 内以多副本轻量 Nginx Deployment 提供服务。
- **网关接入层（SSE Gateway）**：负责鉴权、限流、灰度规则匹配与 SSE 流式推送。
- **编排执行层（Runtime / Worker）**：负责运行 Agent 状态机、调用大模型、读写 Checkpointer 与投递后台任务。
- **隔离沙箱节点池（Sandbox Pool）**：专门运行代码执行与隔离容器，必须通过 K8s `Taint` + `NodeAffinity` 调度到独立宿主机池，避免容器磁盘 I/O 或 Docker Daemon 波动拖垮主业务 API。

### 2.2 扩缩容指标与“扩易缩难”的优雅下线
- **禁止按 CPU 触发 HPA**：Agent 协程等模型响应时 CPU 仅 5%~10%，等连接打满或内存 OOM 时 CPU HPA 根本来不及触发。应使用 **KEDA** 或 **HPA v2** 监听真实负载指标：
  - 接入层：`active_sse_connections`（单 Pod 活跃 SSE 连接数）
  - 编排层：`in_flight_runs`（正在执行的 Run 数）与后台任务队列深度（Queue Lag）
  - 兜底指标：内存水位（如 > 75%）
- **优雅下线（Graceful Shutdown）**：
  - K8s 默认 `terminationGracePeriodSeconds: 30` 会直接 `SIGKILL` 掐断运行中的长任务。
  - 必须将 `terminationGracePeriodSeconds` 调大至 `180s ~ 300s`，配合 `preStop`（如 `sleep 10`）先让 Ingress 摘除流量；应用收到 `SIGTERM` 后拒接新 Run，等待手里正在跑的 Superstep 写完 Checkpoint 再退出；前端则凭 `Last-Event-ID` 自动重连到健康 Pod 续传流式输出。

---

## 3. 多级限流、背压、TPM 令牌桶与 Redis 熔断

### 3.1 什么是背压（Backpressure）？
**背压**是指：**当下游资源处理能力见底时，明确向上游返回限流/拒收信号，迫使上游降速、排队或降级，而不是硬吞请求直到内存/磁盘被打爆而全盘崩溃**。
例如沙箱节点达到最大并发容器数时，直接返回 `429`，通知上游编排层暂停派单，保住正在执行的容器顺利完成。

### 3.2 什么是 TPM 令牌桶？
大模型厂商不仅限制每分钟请求次数（RPM），更严卡每分钟 Token 消耗总量（TPM）。Agent 携带长上下文并发执行时极易瞬间撞穿 TPM 触发 `429`。
**TPM 令牌桶**即在分布式网关/Redis 中维护一个按分钟匀速补充 Token 额度的配额桶：每次调模型前预估本次 Token 消耗并从桶中预扣，快见底时主动排队或将超出流量平滑路由到备选供应商，避免全集群并发撞墙引发雪崩重试。

### 3.3 Redis 集群存储什么？熔断器干什么？
长对话历史与 Checkpoint 存放在 PostgreSQL，**Redis 集群仅存储高频、轻量、需要多副本共享的瞬态协调状态**：
1. **租户并发计数器**：限制单租户同时运行的 Run 数量，防单个用户占满连接池；
2. **模型 TPM / RPM 令牌桶**：多 Pod 共享上游配额计数；
3. **全局熔断器状态（Circuit Breaker）**：像配电箱的空气开关——当主模型在任意 Pod 连续失败或错误率超阈值（如 50%）时，跳闸进入 `OPEN` 状态（如 30 秒），期间全集群新请求 **0 毫秒等待直接切到备选模型**，冷却后再放行探测请求试探恢复；
4. **短 TTL 只读工具结果缓存**：对无副作用的幂等只读工具（如知识库检索）缓存 60~180 秒，Key 必须包含 `tenant_id + project_id` 做租户隔离。

---

## 4. 监控报警核心指标

除了常规 HTTP 延迟与 5xx 错误率，高并发 Agent 必须盯紧以下四类核心指标：
- **`ttft_p95`（95 分位首字延迟）**：衡量用户发问到看到第一个字吐出的等待时间；飙升通常意味着上下文未压缩、KV Cache 失效或上游拥堵。
- **`fallback_ratio`（切备选模型占比）**：5 分钟内占比过高（如 > 20%）说明主模型供应商正处于限流或故障状态。
- **`token_burn_rate`（分钟烧钱速率）**：突然比基线暴涨数倍，通常意味着遭遇恶意刷接口或线上新功能触发了无限递归死循环。
- **`event_loop_lag_seconds`（事件循环阻塞延迟）**：用于第一时间发现代码里混入了同步阻塞 I/O，防止单个慢调用卡死整个异步服务进程。

---

## 5. 灰度发布、秒级回滚与状态兼容

### 5.1 Prompt 与模型路由热切换（配置与代码解耦）
Prompt 与模型路由热切换**不是一个独立微服务**，而是控制面通过配置中心/版本表驱动的动态参数下发机制：
- 改代码需要重新构建镜像并滚动重启 Pod（分钟级）；
- 修改 Prompt 版本或模型路由权重只需更新配置，**1 秒全量生效，效果变差时 1 秒切回旧版，零重启、不断流**。

### 5.2 金丝雀 Pod（Canary Pod）
镜像代码发布时，不一次性全量替换老 Pod，而是先启动 1 个（或切 5%~10% 流量给）新版本 Pod 与老集群并行运行，观测 15 分钟错误率、TTFT 与事件循环延迟无异常后再逐步放量；一旦异常秒级摘除，保护 90% 以上用户不受影响。

### 5.3 状态兼容与性能瓶颈认知
- **Checkpoint 向后兼容铁律**：多副本灰度期间，老版本 Pod 挂起的 HITL 审批状态可能由新版本 Pod 加载恢复。因此持久化 State Schema 必须严格**只增不删、新增字段带默认值**，绝不在有活跃挂起会话时破坏旧字段反序列化。
- **高并发三大真实性能瓶颈排序**：
  1. **第一瓶颈：上游大模型 API 的 TPM/RPM 配额与吐字速度**；
  2. **第二瓶颈：PostgreSQL 的 Checkpoint 高频写入与数据库连接池**（必须配合 PgBouncer 与大工具输出落盘瘦身）；
  3. **第三瓶颈：沙箱宿主机的磁盘 I/O 与容器冷启动**。

---

## 6. 核心疑问逐条直答（FAQ）

### Q1：Prompt 与模型路由热切换都在干什么？它是一个独立服务吗？
**不是独立微服务**，而是一套“配置与代码解耦”的控制机制（在本项目中由 `platform-api` 的模型目录 `runtime_catalog` 与运行时配置下发承接）。
- 它干两件事：动态切换 System Prompt 版本与调整主/备模型路由权重。
- 与发代码的区别在于：**改代码需要重新打包镜像并滚动重启 Pod（分钟级，且影响长连接）；热切换只需修改配置表版本号，不重启任何进程，1 秒全量生效，异常时 1 秒回滚**。

### Q2：`platform-web` 不需要多副本吗？为什么架构图里画在 K8s 之外？
- 架构图画在 K8s 集群外的是**“用户浏览器客户端（platform-web SSE 运行时）”**，即真正在用户终端发起 HTTPS/SSE 长连接的浏览器页面。
- 至于**托管 `platform-web` 静态资源（HTML/JS/CSS）的 Web 服务**：生产环境要么直接丢进 **CDN / OSS 对象存储**（零计算开销），要么在 K8s 内部署 **2~3 副本的轻量 Nginx Deployment** 挂在 Ingress 的 `/` 路径后防单点。

### Q3：“背压（Backpressure）”到底是什么意思？
大白话就是：**“下游处理不过来了，明确向上游喊停/限速，而不是硬吞请求直到撑爆崩溃。”**
例如 `sandbox_node` 达到 `max_active` 容器上限时，直接返回 `429 sandbox_capacity_reached` 拒收新任务；上游 `runtime-service` 收到信号后停止继续派单或提示排队，从而保住正在运行的容器不被宿主机 OOM 或磁盘打满拖垮。

### Q4：Prometheus 盯防 `ttft_p95`、`fallback_ratio`、`token_burn_rate` 检测什么？当前项目有埋点了吗？
- **`ttft_p95`**：95% 的请求从发问到吐出第一个字的时间，飙高说明上下文过长、KV Cache 失效或上游拥堵。
- **`fallback_ratio`**：流量被迫切到 Tier 2 备选模型的比例，5 分钟 > 20% 说明主模型供应商正在大规模限流或宕机。
- **`token_burn_rate`**：每分钟 Token/费用消耗速率，突增超基线 3 倍通常意味着遭遇刷接口或线上出现无限递归死循环。
- **当前项目核实**：`apps/runtime-service/src/runtime_service/observability/metrics.py` 目前仅埋了 5 个基础指标（`runtime_agent_runs_total`、`runtime_agent_run_duration_seconds`、`runtime_model_calls_total`、`runtime_loop_detection_tripped_total`、`runtime_sandbox_containers_active`），**上述 3 个指标及 `event_loop_lag_seconds` 尚未接入 Prometheus `/metrics`**（`ttft_ms` 目前仅在 `eval-runner` 探针统计，费用在 Postgres 异步落库），需按实践篇补齐。

### Q5：什么叫做“金丝雀 Pod（Canary Pod）”？
典故来自矿工带金丝雀下井测毒气——金丝雀最敏感，它先倒下人就能立刻撤退。
在 K8s 发布中指：**先启动 1 个（或切 5%~10% 流量给）新版本代码的 Pod 与老集群并行跑**，盯 15 分钟错误率、TTFT 与事件循环延迟无异常后再全量放开；一旦异常秒级摘除，保护绝大多数用户不受影响。

### Q6：TPM 令牌桶是干嘛的？
大模型厂商除限制 **RPM（每分钟请求数）** 外，更严卡 **TPM（每分钟总 Token 数）**。Agent 携带数万 Token 上下文并发极易撞穿 TPM 引发上游 `429` 雪崩。
TPM 令牌桶是在 Redis 里按固定速率匀速补充 Token 额度的配额桶：每次调模型前预扣估算 Token，桶快见底时主动排队或将超出流量分流至备选厂商，避免全集群同时撞墙。

### Q7：Redis 集群的缓存是存什么的？熔断是干嘛的？
- **Redis 存 4 类高频轻量瞬态状态**（长对话与 Checkpoint 仍存 PostgreSQL，不放 Redis）：
  1. 租户并发 Run 计数器；
  2. 模型 TPM / RPM 令牌桶配额；
  3. 跨 Pod 共享的全局熔断器状态；
  4. 短 TTL（60~180s）确定性只读工具结果缓存（Key 必须带 `tenant_id + project_id`）。
- **熔断（Circuit Breaker）**：类似空气开关。主模型故障时若无熔断，每个新请求都要傻等 30s 超时再切备用模型；有了熔断器，连续失败达标直接跳闸（`OPEN` 30s），期间所有请求 **0 毫秒延迟直切 Tier 2 备选模型**，冷却后再放探测请求试探恢复。

### Q8：这些副本都是无状态的吗？可以随意扩展吗？性能瓶颈在哪里？
- **状态与扩缩边界**：
  - `platform-api` 与 `runtime-service` **进程本身无状态**（状态外置在 Postgres/Redis），**扩容可随时加 Pod，但缩容不能直接杀**（需配合 240s 优雅下线等手里长连接 Run 完成）。
  - `PostgreSQL`、`Redis` 及 **`sandbox_node`**（绑定宿主机 `/workspaces` 本地磁盘与 Docker Daemon）属于**有状态组件**，不能无脑水平扩展（`sandbox_node` 扩展需配合会话粘性路由或共享存储）。
- **真实性能瓶颈排序**：
  1. **上游大模型 API 的 TPM/RPM 配额与吐字速度**（最卡脖子）；
  2. **PostgreSQL Checkpoint 高频大 JSONB 写入与连接池**（需上 PgBouncer + 大结果落盘瘦身）；
  3. **沙箱宿主机磁盘 I/O 与容器冷启动**。
