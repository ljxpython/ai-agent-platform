# 生产级 Agent 延迟、成本优化与缓存体系（Latency & Cost）现状盘点与优化方案

- **状态**：待立项（Proposed）
- **日期**：2026-12-18
- **关联决策**：
  - [20261218-agent-guardrails-and-deterministic-control-audit.md](./20261218-agent-guardrails-and-deterministic-control-audit.md)
  - [20261218-agent-context-and-checkpointing-audit.md](./20261218-agent-context-and-checkpointing-audit.md)
- **关联源码**：
  - 运行模式与思考控制：`apps/runtime-service/src/runtime_service/services/dearflow_agent/modes.py`
  - 动态上下文与 KV Cache 保护：`apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/dynamic_context.py`
  - 轻量辅助端点：`apps/runtime-service/src/runtime_service/http/title_summary.py`、`apps/runtime-service/src/runtime_service/http/suggestions.py`
  - 并发委派限流：`apps/runtime-service/src/runtime_service/middlewares/delegation.py`
  - 异步后台任务：`apps/runtime-service/src/runtime_service/background_tasks/`
  - SSE 心跳与断点续传：`apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py`、`apps/platform-api/src/platform_api/adapters/langgraph/runs_sdk_adapter.py`
  - 缓存命中率观测：`apps/runtime-service/src/runtime_service/observability/usage.py`、`apps/runtime-service/src/runtime_service/db/repositories/usage_analytics.py`

---

## 1. 背景与总体评估

生产级 Agent 的延迟与成本瓶颈通常集中在三处：**旗舰推理模型被用于简单任务**、**长耗时请求阻塞与重复查询外部工具**、以及**动态变量破坏 Prompt 前缀导致 KV Cache 失效**。

基于对当前代码库的审计，平台在**分级运行模式、异步流式体验、KV Cache 前缀保护**上已有扎实实现，主要缺口在于**缺少确定性只读工具结果缓存层**，以及多厂商推理控制与显式缓存断点的按需扩展。

| 维度 | 当前完成度 | 已具备能力 | 核心短板 / 待补齐项 |
| :--- | :---: | :--- | :--- |
| **分级路由与关思考** | ~85% | `dearflow_agent/modes.py` 定义 `flash/standard/pro/ultra` 四档；`flash` 显式关闭 `thinking`；`title_summary.py` 与 `suggestions.py` 独立轻量路由（8s 超时） | 1. `apply_reasoning()` 目前仅显式适配 `ChatDeepSeek`（`deepseek-v4`），其他推理模型默认跳过控制 |
| **异步流式与并发** | ~95% | `runtime_gateway` 实现 `: heartbeat\n\n` 保活；`runs_sdk_adapter.py` 透传 `Last-Event-ID` 续传；`DelegationConcurrencyMiddleware` 信号量限流；`background_tasks` 异步回调 | 已基本完备 |
| **Prompt Caching** | ~90% | `CurrentDateMiddleware` 通过 `with_turn_context` 将动态日期插在最后一条用户消息前，保护静态系统前缀；`usage.py` 与 `usage_analytics.py` 统计 `cache_read_tokens` 与 `cache_read_ratio` | 1. 若接入需要显式 `cache_control: {"type": "ephemeral"}` 的 Anthropic 模型，消息层尚未自动注入缓存断点 |
| **只读工具结果缓存** | 0% | 已有 `LoopDetectionMiddleware` 在连续重复 3~5 次后拦截 | 1. `runtime_service/tools/` 尚无基于租户隔离与短 TTL 的工具结果缓存层，同会话/多子智能体重复检索仍会重复打外部网络或数据库 |

---

## 2. 问题剖析与详细优化方案

### 2.1 新增确定性只读工具结果缓存中间件（`ReadOnlyToolCacheMiddleware`）

#### 现状与问题
- 在多轮调研或并行委派子智能体（`DelegationConcurrencyMiddleware`）场景下，不同轮次或不同子智能体经常对同一知识库 Query、同一网页 URL 或同一 GitHub 文件路径发起完全相同的只读查询。
- 当前没有工具结果缓存层，每次都会真实触发外部 I/O 与计费（且 `LoopDetectionMiddleware` 仅在连续重复 3~5 次后报错拦截，并不复用第一次的合法结果）。

#### 优化方案
在 `runtime_service/middlewares/` 新增 `tool_cache.py`（`ReadOnlyToolCacheMiddleware`）：
1. **严格限定只读幂等白名单**：
   - 仅对无副作用的只读工具开启缓存（如 `search_docs`、`knowledge_search`、`fetch_page`、`github_query`、`arxiv_search`），**严禁缓存写操作、状态变更或实时性要求极高的查询工具**。
2. **租户与权限隔离的 Cache Key（安全红线）**：
   - 缓存键必须包含完整的身份与作用域边界，杜绝跨租户/跨项目串数据：
     ```text
     cache_key = sha256(f"{tenant_id}:{project_id}:{tool_name}:{canonical_json(args)}")
     ```
3. **短 TTL 与单 Run 作用域**：
   - 建议采用两级策略：默认进程内/Redis 短 TTL（如 `60s ~ 180s`），或绑定在 `run_id` 作用域内复用（单次并发委派共享，Run 结束自动失效）。
   - 仅缓存 `status="success"` 的结果；错误/超时响应绝不写入缓存。
4. **可观测性对齐**：
   - 命中缓存时在 Span/诊断日志中记录 `tool_cache_hit=true`，便于统计节省的外部调用次数与延迟收益。

---

### 2.2 扩展推理开关适配与显式缓存断点

#### 现状与问题
1. `modes.py` 中的 `apply_reasoning()` 目前仅针对 `ChatDeepSeek`（`deepseek-v4`）设置 `thinking` 与 `reasoning_effort`，其他模型家族无法利用 `flash` 模式的“关思考加速”。
2. 若后续引入需要显式 `cache_control` 断点的模型家族（如 Anthropic Claude），目前仅靠前缀不变性无法自动享受显式断点缓存。

#### 优化方案
1. **统一推理参数适配器**：在 `modes.py` 或模型构造层建立 Provider 映射表，按模型家族能力（`supports_reasoning_toggle`）统一映射 `flash`（关闭思考）与 `pro/ultra`（中等/高推理强度）。
2. **按 Provider 注入 `cache_control`**：在保持 `CurrentDateMiddleware` 尾端注入策略不变的前提下，在模型请求适配层为支持显式断点的 Provider 自动在静态 `SystemMessage` 末尾与 `tools` 定义末尾附加 `cache_control: {"type": "ephemeral"}`，并通过现有 `usage_analytics.py` 的 `cache_read_ratio` 指标验证命中率提升。

---

## 3. 建议实施优先级

1. **P0（高性价比降本增效）**：落地 `ReadOnlyToolCacheMiddleware`，优先覆盖知识库检索与外部文档/Research 只读工具，消除重复外部 I/O。
2. **P1（多模型扩展）**：按实际线上接入的模型家族，逐步补齐 `apply_reasoning()` 的多 Provider 适配与显式 `cache_control` 断点注入。
