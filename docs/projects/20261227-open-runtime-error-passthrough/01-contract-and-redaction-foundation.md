# 专题 01：开放式错误契约与公共脱敏器底座

- **状态：** 已完成（done — 两端对称脱敏校验模块与单测已落地，10/10 passed）
- **前置依赖：** 无（已完成全部人工决策批准）
- **下游依赖：** 专题 02、03、04、05 均依赖本篇冻结的字段名、正则规则与脱敏行为
- **涉及位置：**
  - `apps/runtime-service/src/runtime_service/errors.py`（新增脱敏器与统一错误结构工具，或拆 `runtime_service/error_redaction.py` 保持精简）
  - `apps/platform-api/src/platform_api/core/errors/payload.py` 或新增 `apps/platform-api/src/platform_api/core/errors/redaction.py`
  - `apps/runtime-service/tests/test_error_redaction.py`（新建）
  - `apps/platform-api/tests/test_error_redaction.py`（新建）

## 一、目标

把“什么是合法错误码、什么是安全可公开文本、哪些敏感模式必须抹除、哪些硬边界永远不可放松”浓缩成一套**无枚举、跨服务一致、单文件几十行即可维护**的契约与脱敏工具，供 `runtime-service` 与 `platform-api` 各自复用。

## 二、开放式错误契约 `v1`（唯一事实源）

### 2.1 `runtime-service` HTTP 错误体（兼容 FastAPI `detail`）

```json
{
  "detail": {
    "code": "image_mime_unsupported",
    "message": "Unsupported image MIME type: must be PNG, JPEG or WebP",
    "safe_public": true,
    "error_type": "UnsupportedMediaType",
    "stage": "http.images.upload",
    "retryable": false
  }
}
```

### 2.2 字段精确校验规则（两端一致）

| 字段 | 类型与约束 | 放行规则 | 落入 `platform-api` 对外响应位置 |
|---|---|---|---|
| `code` | `str`，正则 `^[a-z0-9][a-z0-9_.-]{1,95}$` | 匹配即直接放行；非法则回退调用点 `fallback_code` 或 `langgraph_upstream_request_failed` | `error.code` |
| `message` | `str`，UTF-8，去控制字符后 ≤ 240 字符 | **仅当 `safe_public is True`**（严格布尔 `type(v) is bool`）且通过脱敏器、不含多行堆栈特征时放行；否则由 `platform-api` 使用安全兜底说明 | `error.message` |
| `safe_public` | 严格布尔 `bool` | 仅决定是否信任上游 `message` 作为对外安全文案，不透传给前端 | 不对外暴露 |
| `error_type` | `str`，正则 `^[A-Za-z_][A-Za-z0-9_]{0,63}$` | 可选；匹配即放行（如 `OperationalError`、`KeyError`、`ValidationError`） | `error.extra.upstream_error_type`（HTTP）/ `error.type`（SSE/执行期） |
| `stage` | `str`，正则 `^[a-z0-9][a-z0-9_.-]{0,63}$` | 可选；匹配即放行（如 `http.diagnostics`、`tool.invoke`、`model.stream`） | `error.extra.upstream_stage`（HTTP）/ `error.stage`（SSE/执行期） |
| `retryable` | 严格布尔 `bool` | 可选；严格布尔值才放行 | `error.extra.retryable` |
| `upstream_status_code` | `int`，400–599 | 收到真实上游 HTTP 响应时写入 | `error.extra.upstream_status_code` |

### 2.3 永久不可放松的硬安全边界

1. **HTTP `401` 隔离：** 上游 `401` 强制映射为对外 `502` + `code="runtime_delegation_rejected"` + `message="Runtime authentication failed"` + `extra.upstream_status_code=401`（绝不触发前端用户登出）。
2. **HTTP 状态映射：** `403` 保持 `403`；普通 `4xx` 保持原状态码；`5xx` 统一转 `502`（但只要上游 `code` 合法，就**保留真实 `code`**，不再限制少数例外名）。
3. **永久丢弃字段：** 来自上游响应的任何 `stack`、`traceback`、`body`、`provider_response`、`headers`、`cookie`、`authorization`、`thread_id`、`reconcile_path` 字段一律丢弃。`thread_id` 与 `reconcile_path` 只能由平台本地生成。
4. **422 校验详情：** 继续由 `safe_validation_details` 裁剪（最多 20 项，仅有界 `loc/type/message`）。
5. **敏感响应头：** 继续经 `safe_error_headers` 白名单过滤（仅放行合法 `Retry-After` / `Allow` 等）。

### 2.4 执行期错误对象（SSE `error` / `lifecycle` / `tasks` / `run_completion`）

```json
{
  "code": "runtime.mcp.tool_load_failed",
  "message": "MCP 工具列表加载失败",
  "safe_public": true,
  "type": "ConnectTimeout",
  "stage": "mcp.discover"
}
```

- **已声明（`safe_public: true`）：** `code`、`type`、`stage` 按上述正则放行，`message` 经脱敏截断后直接透传。
- **未声明（如第三方库直接抛出 `KeyError`、`JSONDecodeError`、`OperationalError`）：**
  - 按已批准的 **选项 A**，`code` 若符合正则保留（否则为 `runtime_execution_failed`）；
  - `type` 若符合标识符正则保留真实类名（如 `JSONDecodeError`，不再强行抹平为 `RuntimeError`）；
  - `stage` 若符合正则保留；
  - `message` 返回安全兜底文案（`"智能体执行中断，可复制排查信息联系管理员。"`），真实脱敏摘要只写服务端日志并通过管理员排障弹窗查看。
- **既有专用码保留：** 预算、Token、Workspace、Plan、Loop、Privacy 仍保留各自精确文案与前端语义，避免破坏已有提示体验（不引入新兼容分支，只是保留原有业务异常类本身的消息）。

## 三、公共脱敏与校验函数实现设计

### 3.1 必备正则与实现骨架（两服务各自保持零第三方依赖、简单可测）

```python
import re
from typing import Any

ERROR_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,95}$")
ERROR_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ERROR_STAGE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")

MAX_PUBLIC_MESSAGE_LEN = 240
MAX_LOG_SUMMARY_LEN = 512

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer / Basic 认证头
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 [REDACTED]"),
    # URL 内嵌账密（例如 postgresql://user:pass@host 或 https://u:p@host）
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+):([^/\s@]+)@"), r"\1:[REDACTED]@"),
    # 常见 Key=Value / JSON 键名
    (
        re.compile(
            r'(?i)(["\']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|'
            r'authorization|cookie|set-cookie|secret|password|passwd|client[_-]?secret|'
            r'x-api-key|token)["\']?\s*[:=]\s*["\']?)([^\s"\',;&}]+)'
        ),
        r"\1[REDACTED]",
    ),
    # 常见厂商 Key 前缀（sk-... / ghp_... / xoxb-...）
    (re.compile(r"\b(?:sk|pk|ghp|gho|xoxb|xoxp)-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    # JWT（三段 base64url）
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "[REDACTED_JWT]"),
    # 超长连续高熵 Hex/Token 串（>= 40 位避免误伤 32 位 trace_id / 36 位 UUID）
    (re.compile(r"\b[A-Fa-f0-9]{40,}\b"), "[REDACTED_HEX]"),
)

_TRACEBACK_HINT_RE = re.compile(r"(?i)traceback\s*\(most recent call last\)|\bfile\s+\"[^\"]+\",\s*line\s+\d+")


def valid_error_code(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_CODE_RE.fullmatch(value) else None


def valid_error_type(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_TYPE_RE.fullmatch(value) else None


def valid_error_stage(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_STAGE_RE.fullmatch(value) else None


def redact_error_text(value: Any, *, max_length: int = MAX_LOG_SUMMARY_LEN) -> str:
    if value is None:
        return ""
    text = str(value)
    # 剔除换行与不可见控制字符，避免日志伪造（Log Injection）和前端换行炸版
    text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", text).strip()
    if not text:
        return ""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > max_length:
        return text[: max_length - 3].rstrip() + "..."
    return text


def sanitize_public_message(value: Any) -> str | None:
    """仅用于已显式标记 safe_public=True 的对外 message。"""
    if not isinstance(value, str):
        return None
    if _TRACEBACK_HINT_RE.search(value):
        return None
    cleaned = redact_error_text(value, max_length=MAX_PUBLIC_MESSAGE_LEN)
    return cleaned or None
```

### 3.2 关键防踩坑提示

1. **避免误伤 `trace_id`（32 位 hex）与 UUID（36 位含 `-`）：** 正则高熵 hex 阈值设为 `{40,}`，否则排查日志时连 `trace_id` 都被脱敏掉了。
2. **先控字符/换行再做正则替换：** 防范报错体里塞 `\r\n` 伪造多行日志（Log Injection），同时也防止 ReDoS 或超长响应体卡死 CPU（对超长输入先做硬切片，例如 `str(value)[:4096]` 再跑正则）。
3. **严格区分 `bool` 与 `int`：** Python 中 `isinstance(True, int)` 为 `True`，校验 `safe_public` 与 `retryable` 必须用 `type(v) is bool`，校验 `upstream_status_code` 必须用 `type(v) is int and 400 <= v <= 599`。
4. **不要往 `redact_error_text` 里放回溯爆炸正则：** `_SECRET_PATTERNS` 全部使用线性字符类，单测需包含一个 10KB 脏字符串压力用例，确保毫秒级返回。
5. **两服务各自保留精简实现，不强行建跨服务共享 PyPI 包：** 遵循 KISS 原则，两份 ~60 行模块由对称的单测用例矩阵约束行为一致即可。

## 四、任务清单

- [x] **01.1** 新增 `apps/runtime-service/src/runtime_service/error_redaction.py`（实现 `valid_error_code`、`valid_error_type`、`valid_error_stage`、`valid_trace_id`、`redact_error_text`、`sanitize_public_message` 及 `4096` 字节预处理上限）
- [x] **01.2** 新增 `apps/platform-api/src/platform_api/core/errors/redaction.py`（与 `runtime-service` 对称实现，供 `sdk_client.py` 与日志共用）
- [x] **01.3** 新增 `apps/runtime-service/tests/test_error_redaction.py` 与 `apps/platform-api/tests/test_error_redaction.py`

## 五、本专题验证

**测试命令：**
```bash
rtk pytest apps/runtime-service/tests/test_error_redaction.py -q
rtk pytest apps/platform-api/tests/test_error_redaction.py -q
```

**执行结果（2026-12-27）：** `runtime-service` 5 passed（1.28s），`platform-api` 5 passed（0.05s）。敏感凭据脱敏、32 位 `trace_id`/UUID 保留、堆栈拒绝、日志注入折叠、超长截断与 10KB 耗时断言均通过。
- `Bearer xxx`、`Basic xxx`、`postgresql://user:secret@10.0.0.1/db`、`api_key=abc`、`{"password":"123"}`、`sk-1234567890abcdef`、`eyJ...`、40 位以上 hex 均被脱敏，**明文绝不残留**；
- 32 位 `trace_id` 与 36 位 UUID 原样保留，不被误伤；
- `Traceback (most recent call last):` 多行堆栈在 `sanitize_public_message` 中返回 `None`；
- `\r\n` 日志注入被折叠为空格；
- `10KB` 随机文本脱敏耗时 < 50ms；
- 非法 `code`（含大写、空格、斜杠、长度 1 或 > 96）返回 `None`。
