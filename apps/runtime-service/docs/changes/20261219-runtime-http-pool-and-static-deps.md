# 2026-12-19 Runtime 全局安全隔离 HTTP 连接池与静态图依赖注入底座

## 背景

1. 高频短响应或连续对话场景下，`runtime/modeling.py` 中的 `fetch_model_bundle()` 与 `build_model()`（覆盖 8 个生产图模型实例化）以及 L0 Embedder 每次调用都会临时创建 `httpx.AsyncClient`，重复承担跨机 TCP/TLS 握手开销。
2. 随着 `enterprise_office_assistant` 落地静态单次编译 `StateGraph` 范式，需要将“有界 LRU+TTL + 不可序列化对象短键注入 + `probe_only` fail-closed 拦截”从单个 Service 抽离到公共层 `runtime/static_deps.py`，并将对应的架构克制红线沉淀进第一性原理理论文档与 `runtime-service` 开发规范。

## 改了什么

- 新增 `src/runtime_service/runtime/http_pool.py`：
  - 基于 `WeakKeyDictionary[AbstractEventLoop, dict[_PoolKey, httpx.AsyncClient]]` 按 `(event_loop, scheme, netloc, trust_env, verify)` 分桶隔离复用，loop 销毁自动回收，无运行中 loop 或测试 monkeypatch 时安全回退；
  - 内置 `_StatelessCookies` 物理禁用跨请求 `Set-Cookie` 提取与重放，底层连接池不预设任何 `Authorization` 凭据头，保持 `keepalive_expiry=45.0s`；
  - 导出 `get_shared_async_client`、`maybe_shared_async_client`、`close_shared_async_clients`，并在 `webapp.py` `lifespan` 关闭阶段统一释放。
- 接入 `src/runtime_service/runtime/modeling.py` 与 `services/enterprise_office/router.py`：
  - `fetch_model_bundle`（模型配置网关连接）与 `build_model`（`ChatDeepSeek` / `ChatOpenAIWithReasoning`，覆盖全平台生产图主/备/摘要/运行时切换模型）自动接入安全连接池，保留测试对 `httpx.AsyncClient` / 模型构造器的 monkeypatch 兼容；
  - `enterprise_office/router.py` 的 `build_openai_embedder_from_env()` 同步接入连接池复用。
- 新增 `src/runtime_service/runtime/static_deps.py`：
  - 提供线程安全（`threading.RLock`）+ 有界 LRU（512）+ TTL（3600s）的 `StaticRunDepsStore`，支持 `register()`、`resolve()`、`bind(static_graph, deps)`、`release()`，缺失或过期时 fail-closed 抛出 `RuntimeAuthError("runtime.graph.probe_only")`；
  - 将 `services/enterprise_office/workflow.py` 迁移复用 `StaticRunDepsStore`（保持 `DEP_CONFIG_KEY = "_office_dep_key"` 对外契约不变）。
- 同步规范与架构理论文档：
  - 更新 `docs/knowledge/enterprise-agent-architecture-first-principles-theory.md`（补充 `3.2 工程实现克制：四条生产红线`）；
  - 更新 `apps/runtime-service/docs/standards/{runtime-agent-development-guide,runtime-service-development-standard,runtime-components-and-middlewares}.md`。

## 涉及文件

- `apps/runtime-service/src/runtime_service/runtime/http_pool.py`
- `apps/runtime-service/src/runtime_service/runtime/static_deps.py`
- `apps/runtime-service/src/runtime_service/runtime/__init__.py`
- `apps/runtime-service/src/runtime_service/runtime/modeling.py`
- `apps/runtime-service/src/runtime_service/webapp.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/workflow.py`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/router.py`
- `apps/runtime-service/tests/runtime/test_http_pool.py`
- `apps/runtime-service/tests/runtime/test_static_deps.py`
- `docs/knowledge/enterprise-agent-architecture-first-principles-theory.md`
- `apps/runtime-service/docs/standards/runtime-agent-development-guide.md`
- `apps/runtime-service/docs/standards/runtime-service-development-standard.md`
- `apps/runtime-service/docs/standards/runtime-components-and-middlewares.md`
