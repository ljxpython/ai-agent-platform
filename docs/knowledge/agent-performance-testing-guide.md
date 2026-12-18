# 企业级 Agent 性能测试指南：测试维度、Mock 分层策略与核心指标体系

> **适用范围**：企业级 Agent 平台（以 `ai-agent-platform` 的 `platform-api`、`runtime-service`、`PostgreSQL Checkpointer` 与 `sandbox_node` 架构为例）
> **关联文档**：
> - [high-concurrency-agent-deployment-theory.md](./high-concurrency-agent-deployment-theory.md)
> - [high-concurrency-agent-deployment-practice.md](./high-concurrency-agent-deployment-practice.md)

---

## 1. 核心前提：为什么必须拆成 Mock 底座压测与 Real 端到端压测？

Agent 性能测试最忌讳直接用真实大模型 API 发起高并发压测——一次请求中 **80% 的时间在等待上游大模型吐字和外部工具 I/O**，直接打高并发只会导致上游返回满屏 `429 Rate Limit` 并产生高昂账单，根本测不出自身平台（网关、编排器、数据库、沙箱）的真正拐点。

因此必须拆为两条测试线：
1. **平台底座极限压测（Mock LLM 模式 — 必做）**：
   - 使用可控延迟的 Mock OpenAI 服务（例如固定 TTFT 100ms、恒定速率流式吐字、固定返回多轮工具调用），将模型耗时变为常量，绕开上游 TPM/RPM 限制，**专测自身网关、异步协程池、SSE 推送、PostgreSQL Checkpointer 与沙箱容器池的并发极限**。
2. **端到端真实链路压测（Real LLM 模式 — 小并发验证）**：
   - 使用真实模型运行 `5~30` 并发，专门验证真实网络下的 TTFT、TPM 限流保护、Fallback 切换平滑度以及 KV Cache 命中率。

---

## 2. 五大核心测试角度

### 2.1 角度一：SSE 长连接与流式网关并发（测 Nginx + `platform-api`）
- **测试场景**：模拟同时维持 200 / 500 / 1000 条流式对话长连接持续 60 秒以上。
- **重点排查**：
  - 反向代理缓冲（如 `proxy_buffering`）是否误开导致流式吐字卡顿；
  - 网关进程内存是否随并发连接数线性暴涨；
  - `: heartbeat\n\n` 心跳保活是否稳定；
  - 客户端模拟断线并携带 `Last-Event-ID` 重连后，事件补发是否完整无丢失。

### 2.2 角度二：异步编排与 Checkpoint 高频读写（测 `runtime-service` + PostgreSQL）
- **测试场景**：压测多步工具循环（如 8~10 步）及并行子智能体委派（`DelegationConcurrencyMiddleware`）场景。
- **重点排查**：
  - 代码路径中是否混入同步阻塞 I/O（如同步读库、同步 `time.sleep` 或大 JSON 同步序列化），导致 `asyncio` 事件循环阻塞（一旦卡死，同一进程上的所有并发 SSE 会集体断流）；
  - 每个 Superstep 写入 PostgreSQL Checkpoint 时，数据库连接池使用率、锁等待以及单次写入耗时是否随对话轮次增长而劣化。

### 2.3 角度三：沙箱冷启动与背压保护（测 `sandbox_node` + Docker）
- **测试场景**：短时间内并发触发 10 / 30 / 50 个 `execute` 容器沙箱代码执行任务。
- **重点排查**：
  - 容器拉起 + `Engine.inspect_facts()` 运行前验身的冷启动耗时；
  - 当并发超过 `max_active` 容量上限时，**背压机制（`429 sandbox_capacity_reached`）**能否快速干净地拒收新请求，且不拖垮已在运行中的容器；
  - 任务结束后容器与临时工作区清理（`cleanup.py`）是否及时，是否存在宿主机磁盘或 Docker 句柄泄露。

### 2.4 角度四：长会话与大输出压力测试（测上下文瘦身与内存峰值）
- **测试场景**：单会话连续执行 30 轮以上，且工具返回 100KB~500KB 的大文本/日志。
- **重点排查**：对比开启与关闭 `AGENT_CONTEXT_MANAGEMENT_ENABLED=1` 下的进程 RSS 内存峰值、PostgreSQL Checkpoint 单行序列化体积、以及 `ToolOutputPruningMiddleware` 虚拟剪枝耗时，确保长程任务不会引发 OOM 或数据库膨胀。

### 2.5 角度五：长稳浸泡与混沌故障测试（Soak & Chaos Test）
- **测试场景**：中等并发持续运行 2~4 小时，并在过程中人为注入故障（上游模型返回 429/504、kill 掉单个 `runtime-service` 进程验证优雅下线、制造网络抖动）。
- **重点排查**：是否存在缓慢的内存/连接/文件句柄泄漏；进程重启或上游异常时，断点恢复与 Fallback 切换成功率是否达标。

---

## 3. 核心性能测试指标体系

### 3.1 流式用户体验指标
| 指标名称 | 定义与说明 | 参考目标（Mock / 真实小模型） |
| :--- | :--- | :--- |
| **`TTFT`（P50 / P95 / P99）** | 从发出请求到收到首个有效 Token/Thinking Chunk 的延迟 | 平台自身开销 < 300ms；真实端到端 P95 < 3s~5s |
| **`TPOT` / 吐字吞吐** | 相邻 Token 平均间隔（ms）或每秒输出 Token/字符数 | 无 > 2s 的明显卡顿毛刺 |
| **端到端总耗时（E2E）** | 完整多步工具任务从发起到终态的耗时 | 关注 P95 与波动方差 |
| **流式意外中断率** | 非业务主动取消导致的 SSE 连接异常断开比例 | `< 0.1%` |

### 3.2 平台自身计算与 I/O 开销指标（剥离模型耗时）
| 指标名称 | 定义与说明 | 警戒红线 |
| :--- | :--- | :--- |
| **网关与契约组装耗时** | `platform-api` 鉴权、注入策略、`delegation` 验签转发耗时 | P95 `> 100ms` 需排查 |
| **`Event Loop Lag`** | `runtime-service` 异步事件循环调度延迟 | `> 50ms~100ms` 说明存在同步阻塞 |
| **Checkpoint 读写耗时与体积** | 单步 `get_checkpoint` / `put_checkpoint` 耗时及序列化大小 | P95 `> 100ms` 或单条 `> 512KB` 告警 |
| **沙箱冷启动耗时** | 调起 `execute` 到容器就绪开始执行命令的耗时 | 关注并发增加时的 P95 劣化斜率 |

### 3.3 系统容量与资源水位指标
- **最大稳定并发 SSE 连接数**：`platform-api` 单副本可稳定承载不丢心跳的连接上限；
- **最大稳定 `in_flight_runs`**：`runtime-service` 单副本出现性能拐点前的并发 Run 上限（直接作为 K8s HPA / KEDA 扩容阈值依据）；
- **PostgreSQL 连接池使用率 & 锁等待**：评估是否需要引入 PgBouncer；
- **RSS 内存回收斜率**：压测结束后进程内存能否回落至基线附近。

### 3.4 韧性与成本指标
- **非业务失败率（5xx / `runtime_error`）**：常规压测 `< 0.5%`；
- **背压与限流拦截准确率**：超载时是否按预期精准返回 `429` 而不拖死正常流量；
- **KV Cache 命中率（`cache_read_ratio`）与单 Run 平均 `cost_usd`**（真实模型压测必看）。

---

## 4. 实施工具建议

- 压测脚本可直接复用支持 SSE 流式解析的 **Locust** 或 **k6**，并参考项目内 `apps/eval-runner/src/eval_runner/targets/sse_probe.py` 的流式时间戳拆解口径（`first_token_ms`、`first_thinking_ms`、`first_tool_call_ms`、`ttft_ms`）。
- 压测期间配合 `deploy/observability/` 下的 Prometheus + Grafana 看板，重点观测 `runtime_agent_run_duration_seconds`、`runtime_sandbox_containers_active` 及补充的 `Event Loop Lag` 与 `Checkpoint` 耗时曲线，即可精准定位当前部署的并发拐点。
