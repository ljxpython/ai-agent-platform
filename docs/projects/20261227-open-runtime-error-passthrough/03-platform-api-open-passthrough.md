# 专题 03：`platform-api` 开放式守门、零沉默日志与死代码清理

- **状态：** 已完成（done — `_PUBLIC_CODES` 与 `_EXECUTION_ERROR_TYPES` 已下线，死代码已删除，开放式直通与脱敏日志已落地，43 passed / 1 skipped / 8 subtests passed）
- **前置依赖：** [专题 01](01-contract-and-redaction-foundation.md) 完成 `core/errors/redaction.py`
- **涉及位置：**
  - `apps/platform-api/src/platform_api/adapters/langgraph/sdk_client.py`
  - `apps/platform-api/src/platform_api/adapters/langgraph/runtime_client.py`
  - `apps/platform-api/src/platform_api/adapters/langgraph/runtime_gateway_upstream.py`
  - `apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py`
  - `apps/platform-api/src/platform_api/core/errors/base.py`
  - `apps/platform-api/src/platform_api/modules/runtime_gateway/application/run_error_classifier.py`（已删除）
  - `apps/platform-api/tests/test_run_error_classifier.py`（已删除）

## 一、目标

1. 彻底删除 `_PUBLIC_CODES` 封闭白名单，不再要求 `runtime-service` 新增业务错误时修改 `platform-api`；
2. 消除 `adapters/langgraph/` 零日志黑洞，在丢弃/转换任何上游错误前写入关联 `request_id` / `trace_id` 的结构化脱敏日志；
3. 改造 SSE / Thread / Task 执行错误投影，保留合法 `code`、真实 `error_type`、`stage` 以及 `safe_public: true` 的安全 `message`；
4. 守住不可放松的硬边界（`401→502`、`thread_id`/`reconcile_path` 仅平台本地生成、敏感字段与响应头白名单）。

## 二、核心代码改造设计

### 2.1 下线 `_PUBLIC_CODES`，改造 `create_runtime_upstream_error`（`sdk_client.py`）

删除 `sdk_client.py` L17–L80 的 `_PUBLIC_CODES` 整段静态枚举表！仅保留少数已有中文固定语义文案覆盖字典 `_FIXED_PUBLIC_MESSAGES`（如 `runtime.privacy.redaction_failed`、`runtime_delegation_rejected`、`cursor_expired`、`workspace_directory_changed`、`thread_active_run_conflict`、`run_start_in_progress`、`idempotency_key_conflict`、`runtime.tool.not_allowed`）。

新逻辑（步骤按顺序执行，简洁直观）：

```python
def _select_detail(detail: Any) -> Mapping[str, Any] | None:
    if not isinstance(detail, Mapping):
        return None
    for candidate in (detail.get("error"), detail.get("detail"), detail):
        if isinstance(candidate, Mapping) and (
            candidate.get("code") is not None or candidate.get("message") is not None
        ):
            return candidate
    return None

def _log_upstream_error(
    *,
    status_code: int | None,
    upstream_path: str | None,
    upstream_code: Any,
    public_code: str,
    upstream_error_type: str | None,
    upstream_stage: str | None,
    upstream_trace_id: str | None,
    raw_summary: str,
) -> None:
    req_id, trace_id = _current_correlation_ids()
    # 剥离 query，防止路径参数泄露 token
    clean_path = upstream_path.split("?", 1)[0] if isinstance(upstream_path, str) else None
    log_fn = logger.error if (status_code is None or status_code >= 500) else logger.warning
    log_fn(
        "runtime_upstream_error request_id=%s trace_id=%s upstream_trace_id=%s "
        "path=%s upstream_status=%s upstream_code=%s public_code=%s "
        "error_type=%s stage=%s summary=%s",
        req_id or "-",
        trace_id or "-",
        upstream_trace_id or "-",
        clean_path or "-",
        status_code if status_code is not None else "-",
        redact_error_text(upstream_code, max_length=96) or "-",
        public_code,
        upstream_error_type or "-",
        upstream_stage or "-",
        raw_summary or "-",
    )
```

核心映射决策树：

1. **提取字段：**
   - `selected = _select_detail(detail)`
   - `raw_code = selected.get("code") if selected else (detail if isinstance(detail, str) else None)`
   - `code_ok = valid_error_code(raw_code)`（任意符合正则的 `code` 直接放行，不再查静态表！）
   - `safe_public = bool(selected and type(selected.get("safe_public")) is bool and selected["safe_public"])`
   - `error_type = valid_error_type(selected.get("error_type") or selected.get("type")) if selected else None`
   - `stage = valid_error_stage(selected.get("stage")) if selected else None`
   - `retryable = selected.get("retryable") if (selected and type(selected.get("retryable")) is bool) else None`
   - `upstream_trace_id = (headers or {}).get("x-trace-id")`（做简单正则 `[A-Fa-f0-9-]{8,64}` 校验）

2. **状态与错误码（硬边界优先）：**
   - `status_code == 401` → `public_status=502`, `code="runtime_delegation_rejected"`, `message="Runtime authentication failed"`（硬边界，绝不放行上游 401）。
   - `status_code >= 500` → `public_status=502`, `code = code_ok or "langgraph_upstream_request_failed"`；`message`：若在 `_FIXED_PUBLIC_MESSAGES` 用固定中文；否则若 `safe_public` 且 `sanitize_public_message(selected.get("message"))` 通过，直接放行；否则用 `"Runtime request failed"`。
   - `400 <= status_code < 500` → `public_status = status_code`, `code = code_ok or default_4xx_code(status_code, fallback_code)`；`message`：优先 `_FIXED_PUBLIC_MESSAGES.get(code)`，其次 `safe_public` + `sanitize_public_message(selected.get("message"))`，最后用状态兜底文案（`"Permission denied"` / `"Validation failed"` / `"Runtime request rate limited"` / `"Runtime request failed"`）。

3. **拼装安全 `extra`（绝不接受上游 `thread_id`/`reconcile_path`）：**
   - 保留既有 `upstream="langgraph"`、`upstream_status_code=status_code`；
   - 按条件写入 `upstream_error_type`、`upstream_stage`、`retryable`；
   - 保留 `cursor_expired` 的 `upstream_detail.recovery == "thread_snapshot"` 逻辑；
   - 若 `upstream_trace_id` 合法，可写入 `extra["upstream_trace_id"]`（方便跨服务日志对账）。

4. **返回前必记日志：**
   - 无论 `code` 是否自声明，**所有 `5xx`、未声明 `safe_public` 的 `4xx`、非 JSON 响应、以及 `code` 格式不合法被回退的请求，必须调用 `_log_upstream_error(...)`！**
   - `raw_summary` 统一使用 `redact_error_text(selected.get("message") if selected else detail, max_length=512)`，绝不吐原始 `Authorization`/`Cookie`/Token。

### 2.2 改造 `raise_runtime_upstream_error`（`sdk_client.py`）与 `runtime_client.py`

- `raise_runtime_upstream_error` 接收可选参数 `upstream_path: str | None = None`（从 `getattr(getattr(exc, "request", None), "url", None)` 自动推导 `path`，无需改遍所有调用方！）；
- 对于 `httpx.TimeoutException`、`httpx.HTTPError` 及未知非 HTTP 异常，同样调用 `_log_upstream_error(...)` 记录 `exc_type=type(exc).__name__`、`summary=redact_error_text(exc)` 和 `upstream_path`，避免超时/DNS/SSL/连接拒绝被静默吞成 `langgraph_upstream_unavailable`！
- `runtime_client.py` 中直接抛 `UpstreamServiceError` 的 `TimeoutException` / `HTTPError` 捕获点（L110–L124、L283–L297、L429–L443）复用统一 helper 记录日志，消除重复代码（DRY）。

### 2.3 检查 `runtime_gateway_upstream.py` 中的 `dear_memory` 与 `usage_analytics`

当前 [runtime_gateway_upstream.py](../../../apps/platform-api/src/platform_api/adapters/langgraph/runtime_gateway_upstream.py) 里有两处二次包装：
- `dear_memory`（L266–L306）：写死了一个 `allowed = {...}` 集合把其他错误改成 `memory_upstream_error` 且丢弃 `message`！**直接移除二次 `allowed` 拦截**，只保留对 `exc.status_code == 422` 的规范化并透传 `exc.code`/`exc.message`/`exc.extra`（注意不透传任意原始 extra，仅保留已由 `create_runtime_upstream_error` 清洗过的安全 `extra`）。
- `usage_analytics`（L64–L77）：把非 2 个特例码的 4xx 压成 `usage_backend_rejected`，改造为：记录 `_log_upstream_error` 或保留 `exc.code` + `exc.extra`（仅对 `401` 保持 `usage_backend_rejected` 防混淆用户登录态）。

### 2.4 改造 `project_execution_error` 与 `redact_runtime_private_fields`（`sdk_client.py`）

- 保留原有预算/Token/Workspace/Plan/Loop/Privacy/5 个模型码的精确对象与文案；
- 对**任意字典型执行错误对象**：
  - `code = valid_error_code(value.get("code")) or "runtime_execution_failed"`（**不再强行压回 `runtime_execution_failed`！**）
  - `err_type = valid_error_type(value.get("type") or value.get("error")) or "RuntimeError"`（**不再受限 `_EXECUTION_ERROR_TYPES` 封闭列表，保留 `JSONDecodeError`、`OperationalError`、`KeyError` 等真实类名！**）
  - `stage = valid_error_stage(value.get("stage"))`
  - `safe_public = type(value.get("safe_public")) is bool and value["safe_public"]`
  - `message`：若 `safe_public` 且 `sanitize_public_message(value.get("message"))` 通过，直接透传；否则用安全兜底文案 `"Runtime execution failed"`；
  - 若发生坍缩（非 `safe_public` 且非已知专用码），调用 `_log_upstream_error(...)` 记录 `error_type`、`stage`、`code`、`redact_error_text(value.get("message"))`！
- 在 `redact_runtime_private_fields`（L540–L585）中同样修复把未知 `dict` 强压成 `{"message": "runtime.execution_failed"}` 的分支：保留已通过 `project_execution_error` 清洗的 `code`、`type`、`stage` 与安全 `message`！
- `apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py` 的 `_redact_sse_frame`（L250–L270）：
  - `method == "error"` 时调用新版 `project_execution_error` 后原样保留合法 `code`、`type`、`stage` 与安全 `message`；
  - `method == "tools"` 时除了 4 个预算码，若工具报错带有合法 `code` / `type` / `stage`，同样保留净化后的结构（仍然剔除 `stack`/`traceback`/`body`/`provider_response`）。

## 三、任务清单

- [x] **03.0** 删除死代码 `apps/platform-api/src/platform_api/modules/runtime_gateway/application/run_error_classifier.py` 与 `apps/platform-api/tests/test_run_error_classifier.py`（已于 2026-12-27 完成）
- [x] **03.1** 在 `sdk_client.py` 删除 `_PUBLIC_CODES` 封闭枚举，重构 `create_runtime_upstream_error` 与 `_log_upstream_error`（带 `request_id`/`trace_id`/`upstream_trace_id`/`path`/`status`/`code`/`error_type`/`stage`/`summary`）
- [x] **03.2** 改造 `raise_runtime_upstream_error` 与 `runtime_client.py` 中 3 处网络/超时异常捕获，统一走带日志的构造器（自动从 `exc.request.url.path` 取路径）
- [x] **03.3** 精简 `runtime_gateway_upstream.py` 中 `dear_memory` 与 `usage_analytics` 的过度二次吞错
- [x] **03.4** 改造 `project_execution_error`、`redact_runtime_private_fields` 与 `presentation/http.py` 的 `_redact_sse_frame`，保留合法 `code`/`type`/`stage` 与安全 `message`（同时移除 `_EXECUTION_ERROR_TYPES` 封闭限制）
- [x] **03.5** 更新既有契约测试并补充新用例：
  - `apps/platform-api/tests/test_runtime_upstream_errors.py`（新增未登记自描述 4xx/5xx 直通、非法 `code` 拦截、敏感文本脱敏、日志字段断言）
  - `apps/platform-api/tests/test_error_response_contract.py`（保持 401→502、敏感值零泄露、500 固定格式等硬断言）
  - `apps/platform-api/tests/test_pii_error_projection.py`
  - `apps/platform-api/tests/test_run_control.py`
  - `apps/platform-api/tests/test_runtime_gateway_memory_contract.py`

## 四、注意事项与防踩坑

1. **老单测里若测试了“未登记的某字符串必须变成 `langgraph_upstream_request_failed`”：** 要看清它测的是“**无 `safe_public` 标记的原始敏感文本不泄露**”（必须保持通过！）还是“**合法机器码被旧白名单误杀**”（按新契约更新测试并写明原因）。
2. **`request_context` 可能在非请求上下文（后台任务/单测）抛 `RuntimeError`：** `_current_correlation_ids()` 必须像 `runtime_client.py` L43–L47 一样捕获 `RuntimeError` 并安全返回 `(None, None)`，不能因打日志失败导致原报错变成 `RuntimeError`。
3. **不要在 `dear_memory` 放行原始 `extra`：** 只透传 `create_runtime_upstream_error` 已清洗的字段（`upstream`、`upstream_status_code`、`upstream_error_type`、`upstream_stage`、`retryable`、`upstream_trace_id`）。
4. **不要把 `http_status == 401` 放行给前端：** 哪怕 `runtime-service` 在 401 响应里写了 `safe_public: true`，网关也必须强制转为 `502 runtime_delegation_rejected`！

## 五、本专题验证

```bash
rtk pytest apps/platform-api/tests/test_error_redaction.py apps/platform-api/tests/test_runtime_upstream_errors.py apps/platform-api/tests/test_error_response_contract.py apps/platform-api/tests/test_pii_error_projection.py apps/platform-api/tests/test_run_control.py apps/platform-api/tests/test_runtime_gateway_memory_contract.py -q
```

验收点：
- 任意未登记的 `4xx`/`5xx`（含 `safe_public: true`）均保留合法 `code`、`message`（经脱敏）、`upstream_error_type`、`upstream_stage`、`retryable`；
- `401` 仍为 `502 runtime_delegation_rejected`；
- 上游注入的 `thread_id`/`reconcile_path`/`stack`/`traceback`/`provider_response` 全部被剥离；
- `adapters/langgraph/` 遇到失败时用 `self.assertLogs(..., level="WARNING"/"ERROR")` 能稳定断言到完整关联字段。
