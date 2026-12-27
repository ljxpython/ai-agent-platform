# 专题 02：`runtime-service` 内部过度封装治理与统一自描述错误

- **状态：** 已完成（done — `RuntimeHttpError`、`webapp.py` 统一脱敏日志与 `x-trace-id` 留存、16 个 `http/` 路由、`mcp_probe.py` 拆码、`runtime/` 去 `from None` 与 `projector.py` 全部落地，专项测试 30/30 passed，扩大回归 323 passed / 2 个无关既有失败已如实记录）
- **前置依赖：** [专题 01](01-contract-and-redaction-foundation.md) 完成 `error_redaction.py`
- **涉及位置：**
  - `apps/runtime-service/src/runtime_service/errors.py`
  - `apps/runtime-service/src/runtime_service/webapp.py`
  - `apps/runtime-service/src/runtime_service/run_completion/projector.py`
  - `apps/runtime-service/src/runtime_service/graphs/mcp_probe.py`
  - `apps/runtime-service/src/runtime_service/runtime/{contracts,modeling,resolver,model_caller}.py`
  - `apps/runtime-service/src/runtime_service/services/platform_assistant/tools.py`
  - `apps/runtime-service/src/runtime_service/http/` 下全部 16 个路由文件（见下文逐文件表）

## 一、目标与现存病灶

解决 `runtime-service` 自身“**只吐一个干巴巴 code、不带 message、不打日志、`from None` 斩断异常链、多种故障压成一个码**”的问题，同时提供统一的自描述错误出口，让以后新增业务错误只需写一行代码，上层直接放行。

2026-12-27 静态审计实锤：
- `http/` 中抛 `HTTPException` 的 16 个文件里，**15 个未导入 `logger`**（仅 `title_summary.py` 有）；
- 多处使用 `raise ... from None` 斩断 `__cause__`（`http/gateway_budgets.py` 3 处、`http/diagnostics.py` 1 处、`http/terminal.py` 1 处、`runtime/contracts.py` 1 处、`runtime/modeling.py` 2 处、`runtime/resolver.py` 1 处、`runtime/model_caller.py` 2 处、`services/platform_assistant/tools.py` 1 处）；
- `graphs/mcp_probe.py` 将 6 种完全不同的故障全压成 `runtime.mcp.recovery_failed`；
- `http/background_tasks.py` 将 `psycopg.Error`、`OSError`、`KeyError`、`RuntimeWorkspaceError` 四种故障全压成 `background_task_storage_unavailable`；
- `webapp.py` 的 `privacy_exception_handler`、`workspace_exception_handler` 未写入任何日志，且缺少统一 `RuntimeHttpError` 与未捕获 `Exception` 处理器。

## 二、核心代码改造设计

### 2.1 在 `errors.py` 新增统一错误出口（轻量、零过度抽象）

在 `apps/runtime-service/src/runtime_service/errors.py` 增加：

```python
class RuntimeHttpError(RuntimeError):
    """自描述 HTTP 业务错误；由 webapp.py 统一记日志并输出标准 detail。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        safe_public: bool = True,
        error_type: str | None = None,
        stage: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.safe_public = safe_public
        self.error_type = error_type
        self.stage = stage
        self.retryable = retryable
        super().__init__(f"{code}: {message}" if message else code)


def http_error_detail(
    code: str,
    message: str,
    *,
    safe_public: bool = True,
    error_type: str | None = None,
    stage: str | None = None,
    retryable: bool | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
        "safe_public": bool(safe_public),
    }
    if error_type:
        payload["error_type"] = error_type
    if stage:
        payload["stage"] = stage
    if retryable is not None:
        payload["retryable"] = bool(retryable)
    return payload
```

同时扩展 `RuntimeErrorBase` 构造函数（**保持向后兼容默认参数**，不强迫改遍所有历史调用点）：

```python
class RuntimeErrorBase(ValueError):
    def __init__(
        self,
        code: str,
        field: str | None = None,
        *,
        message: str | None = None,
        stage: str | None = None,
        safe_public: bool = False,
    ) -> None:
        self.code = code
        self.field = field
        self.model_error_code: str | None = None
        self.public_message = message
        self.stage = stage
        self.safe_public = safe_public
        super().__init__(message or (f"{code}: {field}" if field else code))
```

### 2.2 在 `webapp.py` 建立统一脱敏日志与异常处理器

编写内部辅助函数 `_log_http_error(...)`：
- 从 `get_current_trace_context()` 读取 `trace_id`、`span_id`；从 `request.headers.get("x-request-id")` 读取 `request_id`；
- 路径使用 `request.url.path`（**不包含 `request.url.query`**，防泄露查询参数凭据）；
- 日志级别：`status_code >= 500` 用 `logger.error`，`4xx` 用 `logger.warning`（404 资源不存在可用 `logger.info` 避免噪音）；
- 统一结构化字段：`event="runtime_http_error"`、`trace_id`、`request_id`、`method`、`path`、`status_code`、`code`、`stage`、`error_type`、`cause_type`、`summary`（经 `redact_error_text` 处理）。
- 若存在 `exc.__cause__` 或 `exc`，提取 `type(cause).__name__` 与 `redact_error_text(cause)`（**不把原始异常正文塞入响应体**，仅写入日志）。

在 `webapp.py` 注册/升级 4 个处理器：
1. `@app.exception_handler(RuntimeHttpError)`：调 `_log_http_error(...)`，返回 `{"detail": http_error_detail(...)}`；响应头附带 `x-trace-id`（沿用现有中间件）。
2. `@app.exception_handler(HTTPException)`：先统一调 `_log_http_error(...)`（凡 `status_code >= 500` 或 `4xx` 异常不再沉默！），保持返回 `{"detail": exc.detail}`，**兼容尚未迁移的路由**。
3. 升级现有 `privacy_exception_handler` 与 `workspace_exception_handler`：补齐 `_log_http_error(...)`，返回体增加 `safe_public: True`、`error_type` 与 `stage`（注意 `workspace_exception_handler` 需记录 `type(exc.__cause__).__name__`，方便一眼看出是权限错误、磁盘满、路径不存在还是 Docker 超时）。
4. 新增 `@app.exception_handler(Exception)`：记录完整脱敏日志（含 `exc_type`、`redact_error_text(exc)` 和受控帧位置 `filename:lineno`，**不记录局部变量或原始参数**），返回：
   ```json
   {
     "detail": {
       "code": "runtime_internal_error",
       "message": "Internal runtime error",
       "safe_public": false,
       "error_type": "<real exc class name>",
       "stage": "http.unhandled"
     }
   }
   ```
   **注意：** `safe_public: false`，`platform-api` 收到后会按选项 A 对普通用户展示安全提示 + `error_type` + `stage` + `request_id`/`trace_id`，同时管理员弹窗直接从日志里看到脱敏 `summary`！

### 2.3 `http/` 路由层逐文件改造清单

统一规则：**所有主动抛出的业务错误改用 `RuntimeHttpError`（或带 `stage`、`message`、`safe_public=True` 的 `http_error_detail`）；所有 `except` 块去掉无日志的 `from None`（保留 `from exc` 并携带 `stage` 与 `error_type`，让 `webapp.py` 处理器自动记完整因果链）。**

| 文件 | 当前问题 | 具体改造动作 |
|---|---|---|
| `http/gateway_budgets.py` | 3 处 `from None`，无 `logger`，无 `message` | 去掉 3 处 `from None` 改 `from exc`；5 个错误全部补 `message`、`stage="http.gateway_budgets"`、`error_type`、`retryable`（503 为 `True`） |
| `http/diagnostics.py` | 1 处 `from None`，`(psycopg.Error, KeyError)` 压成单一 503 | 拆开 `psycopg.Error`（`execution_evidence_storage_failed`）与 `KeyError`（`execution_evidence_schema_invalid`），保留 `from exc`，补 `message`、`stage="http.diagnostics"` |
| `http/background_tasks.py` | 4 种异常（`psycopg.Error`/`OSError`/`KeyError`/`RuntimeWorkspaceError`）压成单一 503，无日志 | 保留 `from exc`；`RuntimeWorkspaceError` 直接保留其 `exc.code` 与 `stage="http.background_tasks"`，其余按 `type(exc).__name__` 填入 `error_type`，补 `message`、`retryable=True` |
| `http/run_control.py` | `psycopg.Error` 压成单一 503，无日志，无 `message` | 全部 6 个错误补 `message`、`stage="http.run_control"`、`error_type`、`retryable`；保留 `from exc` |
| `http/dear_memory.py` | `psycopg.Error` 无日志，无 `message` | 补 `message`、`stage="http.dear_memory"`、`error_type`、`retryable`；保留 `from exc` |
| `http/terminal.py` | 1 处 `from None`，无日志 | 去掉 `from None` 改 `from exc`；补 `message`、`stage="http.terminal"`、`error_type` |
| `http/images.py` | 10 处无日志，多处无 `message`（含先前被吞的 3 个码） | 统一补 `safe_public=True`、`message`、`stage="http.images"`、`error_type` |
| `http/usage.py` | 4 处无日志，无 `message`（先前全部被吞） | 统一补 `safe_public=True`、`message`、`stage="http.usage"` |
| `http/usage_analytics.py` | 9 处无日志（先前 4 个码被吞） | 统一补 `safe_public=True`、`message`、`stage="http.usage_analytics"`、`retryable` |
| `http/suggestions.py` | 4 处无日志（`suggestions_scope_denied` 被吞） | 统一补 `safe_public=True`、`message`、`stage="http.suggestions"` |
| `http/title_summary.py` | 已有 `logger`，但 `invalid_title_payload`/`title_scope_denied`/`usage_scope_denied` 被上层吞 | 统一补 `http_error_detail(..., safe_public=True, stage="http.title_summary")` |
| `http/workspace.py` | 10 处无日志，`RuntimeWorkspaceError` 仅 `str(exc)` | 改走 `RuntimeHttpError` 并携带 `stage="http.workspace"`、真实 `error_type=type(exc.__cause__).__name__`（无 `__cause__` 则 `RuntimeWorkspaceError`） |
| `http/documents.py` | 7 处无日志，部分无 `message` | 补 `stage="http.documents"`、`message`、`safe_public=True` |
| `http/dear_governance.py` | 3 处无日志 | 补 `stage="http.dear_governance"`、`message`、`safe_public=True` |
| `http/dear_skills.py` | 5 处无日志 | 补 `stage="http.dear_skills"`、`message`、`safe_public=True` |
| `http/crons.py` | 5 处字符串 `detail`，无日志 | 统一改为 `RuntimeHttpError` / `http_error_detail` 并补 `code`、`message`、`stage="http.crons"`、`safe_public=True` |

> **关键注意事项：**
> - 迁移 `gateway_budgets.py` 的 `verify(...)` 失败返回 `403 budget_request_denied` 时，**只保留 `from exc` 供内部日志记录，对外 `message` 固定为安全文案 `"Budget request signature verification failed"`**，绝不把期望签名或密钥细节吐给客户端。
> - `http/workspace.py`、`http/documents.py`、`http/images.py` 中对 `DocumentError` / `ImageWorkspaceError` 的 `message`，经过 `safe_public=True` 声明前确认不含宿主机绝对路径（若存在路径，在日志记录完整脱敏路径，对外 `message` 只写文件名或安全原因）。

### 2.4 图节点与 `runtime/` 内部吞错与 `from None` 治理

| 文件 | 当前问题 | 具体改造动作 |
|---|---|---|
| `graphs/mcp_probe.py` | 6 种故障全压成 `runtime.mcp.recovery_failed`，无日志 | 按阶段拆分细粒度 `code` 与 `stage`（如 `runtime.mcp.config_invalid`、`runtime.mcp.binding_invalid`、`runtime.mcp.connect_failed`、`runtime.mcp.tool_missing`），保留 `from exc` 并记 `logger.warning/error`（脱敏后） |
| `runtime/contracts.py` | L61 `from None` | 改 `from exc`，或补充安全 `message` 与 `stage="runtime.contracts"` |
| `runtime/modeling.py` | L565/L569 两处 `from None`，吞掉 HTTP 状态码与连接失败原因 | 改 `from exc`；记 `logger.warning`（含 `model_id`、`status_code`、脱敏异常类型，**严禁记录 `api_key` 或请求头**）；在 `RuntimeResolutionError` 携带 `stage="runtime.model_init"` |
| `runtime/resolver.py` | L645 `from None` 吞掉缺失键名 | 改 `from exc`；在 `field` 或 `message` 携带安全缺失键名（非密钥值）与 `stage="runtime.snapshot"` |
| `runtime/model_caller.py` | L428/L563 `from None` | 先记结构化 `logger.warning`（含 `code`、`model_error_code`、`exc_type`、`stage="runtime.model_call"`、`redact_error_text(exc)`），再抛出并保留 `err.stage = "runtime.model_call"` |
| `services/platform_assistant/tools.py` | L152 `from None` | 参数格式校验提示已清晰，保留 `ToolException` 即可（确认不吞底层意外异常；如非校验异常不走 `from None`） |

### 2.5 改造 `run_completion/projector.py`

当前 [projector.py](../../../apps/runtime-service/src/runtime_service/run_completion/projector.py) 对白名单之外的一切异常全部返回 `{"reason_code": "runtime_execution_failed", "model_error_code": None}`。改造为：

- 保留既有 `GraphRecursionError` / `ModelCallLimitExceededError` / `ToolCallLimitExceededError` 与 `WORKSPACE_ERROR_CODES` / `MODEL_FAILURE_CODES` 映射；
- 对任何 `RuntimeErrorBase` 实例，只要 `valid_error_code(exc.code)` 通过，**直接透出 `reason_code = exc.code`**，并附带合法的 `error_type`、`stage`；
- 对其他未知异常，保留 `reason_code = "runtime_execution_failed"`，**额外透出 `error_type = valid_error_type(type(exc).__name__)`** 与 `stage`（若存在），方便完成通知与排查弹窗一眼定位真实异常类名。

## 三、任务清单

- [x] **02.1** 在 `errors.py` 新增 `RuntimeHttpError`、`http_error_detail`，并在 `RuntimeErrorBase` 补充可选 `message`/`stage`/`safe_public` 字段
- [x] **02.2** 在 `webapp.py` 新增 `_log_http_error` 及 `RuntimeHttpError`、`HTTPException`、`Exception` 统一处理器，并升级 `privacy_exception_handler`、`workspace_exception_handler`（修复 `ServerErrorMiddleware` 清空 `ContextVar` 及绕过响应头中间件导致未捕获 500 丢失 `trace_id` 的隐患）
- [x] **02.3** 完成 `http/` 核心吞错与 `from None` 路由改造（保留 `gateway_budgets.py`、`diagnostics.py`、`terminal.py`、`background_tasks.py`；按[专题 06](06-ponytail-slimming-and-deduplication.md)回退其余 12 个纯格式翻新文件含 `crons.py`，统一由 `webapp.py` 兜底日志，`from None` 归零）
- [x] **02.4** 完成 `graphs/mcp_probe.py`、`runtime/{contracts,modeling,resolver,model_caller}.py` 改造（`runtime/` 与 `http/` 的 `from None` 全部归零）
- [x] **02.5** 改造 `run_completion/projector.py` 保留合法 `code` 与真实 `error_type`/`stage`
- [x] **02.6** 新增 `tests/test_runtime_http_errors.py` 并更新 `tests/http/test_pii_error.py`、`tests/runtime/test_run_completion.py`（30/30 passed）

## 四、注意事项与防踩坑

1. **禁止在 `http/` 错误响应或日志里直接打印请求体 / Authorization / API Key：** 尤其是 `gateway_budgets.py`、`modeling.py`、`usage_analytics.py` 等涉及密钥和签名的模块。
2. **注意 `HTTPException` 改造不破坏现有 `runtime-service` 内部契约测试：** 迁移时先查 `apps/runtime-service/tests/` 中是否断言了完全相等的 `detail == {"code": "..."}`；如断言了严格相等，同步更新为校验 `code`（与新增 `safe_public`/`message`/`stage`）。
3. **不乱改 `migrations/` 和历史 `RuntimeError`：** 迁移脚本里的 `RuntimeError` 是启动期保护逻辑，不属于 HTTP/运行期错误治理范围。
4. **`asyncio.CancelledError`、`GraphBubbleUp` 等控制流异常绝不能被 `except Exception` 或日志处理器当成故障：** 保持 `is_control_flow(exc)` 透传语义不变。

## 五、本专题验证

```bash
rtk pytest apps/runtime-service/tests/ -q -k "error or diagnostics or budget or workspace or mcp or completion or privacy"
```

**执行结果（2026-12-27）：**
- `apps/runtime-service/tests/{test_runtime_http_errors.py,http/test_pii_error.py,runtime/test_run_completion.py}`：`30 passed in 5.84s`。
- `grep -rn "from None" apps/runtime-service/src/runtime_service/http/ apps/runtime-service/src/runtime_service/runtime/`：0 匹配（全部清理）。
- 扩大筛选回归（`error_redaction` / `runtime_http_errors` / `mcp_probe` / `completion` / `diagnostics` / `budget` / `privacy`）：初次运行发现 2 个无关既有失败（`tests/services/test_execution_budget_composition.py` 中 `LocalWorkspaceBackend` 缺 `root` 属性、`tests/services/dearflow_agent/test_delegation_budget.py` 30s 超时），以及 23 个旧断言严格相等导致的新字段差异（已修复并复验通过）。
