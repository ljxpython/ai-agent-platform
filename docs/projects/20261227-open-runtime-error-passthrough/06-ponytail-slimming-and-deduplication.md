# 专题 06：Ponytail 瘦身与脱敏去重方案

- **状态：** 已完成（done — 2026-12-27 完成全部瘦身与脱敏去重，`git diff --stat` 从 `46 files, +1716/-549` 精简为 `35 files, +1311/-564`，净削减 11 个文件 / 420 行；三端回归与跨服务 ASGI 穿透全绿）
- **前置依赖：** [专题 01](01-contract-and-redaction-foundation.md)–[04](04-platform-web-diagnostics-and-logs.md) 已完成并验证
- **目标：** 在**不损失任何已落地能力、安全边界与测试覆盖**的前提下，消除重复造轮子、死常量、复制粘贴异常处理与无必要扩大的路由 diff，预计净削减 **~450–500 行** 代码变更面。

## 一、总览：要改哪些文件、砍什么、留什么

| 模块 | 文件 | 动作 | 预计净变化 |
|---|---|---|---|
| **脱敏单一事实源** | `apps/platform-api/src/platform_api/core/errors/redaction.py` | 扩展公共正则（新增 `redact_with_count` + 拆出 `SECRET_PATTERNS` / `PII_AND_PATH_PATTERNS`） | +25 行 |
| **脱敏单一事实源** | `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py` | 删除本地重复 `_REDACTION_PATTERNS`，改为复用 `core/errors/redaction.py`（保留 `redact_text(str) -> tuple[str, int]` 签名） | -30 行 |
| **清理死常量与重复导出** | `apps/platform-api/src/platform_api/adapters/langgraph/sdk_client.py` | 删除 `_SAFE_EXTRA_KEYS`、4 条冗余 `_PUBLIC_MESSAGES`、`log_upstream_transport_error` 收敛为私有 `_log_transport_error` | -35 行 |
| **消除三处复制粘贴** | `apps/platform-api/src/platform_api/adapters/langgraph/runtime_client.py` | 将 `request_json`/`upload_image`/`upload_file` 3 处重复 `except httpx.TimeoutException/HTTPError` 合并为 1 行 `raise_runtime_upstream_error(...)` | -60 行 |
| **回退 12 个无必要路由重写** | `apps/runtime-service/src/runtime_service/http/{crons,dear_governance,dear_memory,dear_skills,documents,images,run_control,suggestions,title_summary,usage,usage_analytics,workspace}.py` | 恢复简洁原貌（含用户明确要求收掉的 `crons.py`），统一交给 `webapp.py` 的 `@app.exception_handler(HTTPException)` 自动记脱敏日志 | -433 行 |
| **明确保留（不砍）** | `webapp.py`、`errors.py`、`error_redaction.py`、`graphs/mcp_probe.py`、`run_completion/projector.py`、`runtime/{contracts,modeling,resolver,model_caller}.py`、`http/{gateway_budgets,diagnostics,terminal,background_tasks}.py`、`runtime_gateway_upstream.py`、`presentation/http.py`、`platform-web` 全部改动 | 保留全部真正治病的核心逻辑（修复未捕获 500 丢 `trace_id`/`x-trace-id`、消除 `from None` 斩链、拆分笼统压码、开放直通、前端 `x-trace-id` 与弹窗直读日志） | 0 |

---

## 二、逐项细粒度改造方案（可直接照着执行）

### 6.1 统一 `platform-api` 脱敏规则为单一事实源

**涉及文件：**
- `apps/platform-api/src/platform_api/core/errors/redaction.py`
- `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py`

**现状问题：**
- `evaluation/diagnosis_cleaner.py`（L11–L73）已经存在 `_REDACTION_PATTERNS` 与 `redact_text(text: str) -> tuple[str, int]`，覆盖 `bearer`、`sk-`、key/value、`?token=` 查询参数、邮箱、手机号和本地绝对路径（`/Users/`、`/home/`、`C:\\Users\\`）；
- 新建的 `core/errors/redaction.py` 另写了一套 `_SECRET_PATTERNS`，两端规则各自漂移、重复维护。

**精确代码写法：**

1. 在 `apps/platform-api/src/platform_api/core/errors/redaction.py` 中，将规则分成两组，并提供带命中计数的辅助函数：
   ```python
   # 基础凭据脱敏规则（错误日志、对外安全文案、评估诊断共用；不误伤 32 位 trace_id / 36 位 UUID）
   _SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
       (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 [REDACTED]"),
       (
           re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+):([^/\s@]+)@"),
           r"\1:[REDACTED]@",
       ),
       (
           re.compile(
               r'(?i)(["\']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|'
               r"authorization|cookie|set-cookie|secret|password|passwd|client[_-]?secret|"
               r'x-api-key|x-eval-signature|x-assistant-signature|token)["\']?\s*[:=]\s*["\']?)([^\s"\',;&}]+)'
           ),
           r"\1[REDACTED]",
       ),
       (
           re.compile(r"([?&](?:token|sig|signature|key|expires|x-amz-[a-z-]+)=)[^&\s]+", re.I),
           r"\1[REDACTED]",
       ),
       (
           re.compile(r"\b(?:sk|pk|ghp|gho|xoxb|xoxp)[-_][A-Za-z0-9_-]{12,}\b"),
           "[REDACTED_KEY]",
       ),
       (
           re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
           "[REDACTED_JWT]",
       ),
       (re.compile(r"\b[A-Fa-f0-9]{40,}\b"), "[REDACTED_HEX]"),
   )

   # 评估诊断额外需要的个人隐私与本地路径规则（错误日志不强制掩码路径，保留排障定位线索）
   PII_AND_PATH_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
       (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
       (re.compile(r"(?<![A-Za-z0-9])1[3-9]\d{9}(?![A-Za-z0-9])"), "[REDACTED_PHONE]"),
       (re.compile(r"/Users/[A-Za-z0-9._-]+/"), "<local_home>/"),
       (re.compile(r"/home/[A-Za-z0-9._-]+/"), "<local_home>/"),
       (re.compile(r"[A-Za-z]:\\\\Users\\\\[A-Za-z0-9._-]+\\\\"), "<local_home>/"),
   )


   def redact_with_count(
       text: str, *, include_pii_and_paths: bool = False
   ) -> tuple[str, int]:
       if not text:
           return "", 0
       patterns = (
           (*_SECRET_PATTERNS, *PII_AND_PATH_PATTERNS)
           if include_pii_and_paths
           else _SECRET_PATTERNS
       )
       cleaned = text
       hits_total = 0
       for pattern, replacement in patterns:
           cleaned, hits = pattern.subn(replacement, cleaned)
           hits_total += hits
       return cleaned, hits_total
   ```
   `redact_error_text` 内部直接调用 `redact_with_count(text, include_pii_and_paths=False)`，消除重复循环。

2. 在 `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py` 中：
   - 删除 `_REDACTION_PATTERNS` 整段（L11–L33）；
   - 将 `redact_text(text: str) -> tuple[str, int]` 改为委托调用：
     ```python
     from platform_api.core.errors.redaction import redact_with_count


     def redact_text(text: str) -> tuple[str, int]:
         """Mask secrets, PII, and absolute local paths."""
         return redact_with_count(text, include_pii_and_paths=True)
     ```

**防踩坑注意点：**
1. **必须保留 `diagnosis_cleaner.redact_text` 的返回类型 `(str, int)`**（已有 `test_evaluation_diagnosis.py` L346 和 `diagnosis_cleaner.py` 内部 6 处调用解包 `red, cnt = redact_text(...)`）。
2. **注意 `diagnosis_cleaner` 对 `token=` 的正则长度阈值差异：** 原 `diagnosis_cleaner` 有 `{6,}` 最小长度，而 `core/errors/redaction.py` 使用 `[^\s"\',;&}]+` 更严格；需跑通 `tests/test_evaluation_diagnosis.py` 确认不会误伤正常字段（如 `token=abc` 等短测试夹具）。
3. **不要把 `PII_AND_PATH_PATTERNS` 放进 `redact_error_text` 的默认路径：** 服务端错误日志中若需要排障路径定位（`filename:lineno`），`location` 字段本来就不该被吞；而面向 AI 诊断包的 `diagnosis_cleaner` 传 `include_pii_and_paths=True`。
4. **注意 `sk-` 规则长度：** `core/errors/redaction.py` 当前用 `{12,}`，原 `diagnosis_cleaner.py` 用 `{10,}`。合并时将 `sk-|pk-|ghp_|gho_|xoxb-|xoxp-` 统一放宽到 `{10,}`，兼容旧单测夹具。
5. **不碰 `runtime-service/src/runtime_service/runtime/pii.py`：** 它受 `RUNTIME_PII_REDACTION_ENABLED` 开关控制且面向 LLM 上下文，职责不同，不应强行与错误脱敏器耦合。

---

### 6.2 清理 `sdk_client.py` 死常量、冗余文案与无必要导出

**涉及文件：**
- `apps/platform-api/src/platform_api/adapters/langgraph/sdk_client.py`

**具体删改点（已 grep 确认零外部引用）：**
1. 删除未被引用的死常量 `_SAFE_EXTRA_KEYS`（L43–L50）。
2. 从 `_PUBLIC_MESSAGES` 中删除 4 条已被 `runtime-service` 自描述文案覆盖、且测试中零断言的条目：
   - `"memory_storage_unavailable"`
   - `"stop_storage_unavailable"`
   - `"background_task_storage_unavailable"`
   - `"background_task_control_unavailable"`
   *(保留 `runtime.privacy.redaction_failed`、`workspace_directory_changed`、`cursor_expired`、`thread_active_run_conflict`、`run_start_in_progress`、`idempotency_key_conflict`、`runtime.tool.not_allowed` 与两个 usage 提示，这些仍被前端或契约依赖。)*
3. 将 `log_upstream_transport_error`（L100）重命名为私有 `_log_transport_error`（因为 6.3 之后 `runtime_client.py` 不再直接导入它，只有 `raise_runtime_upstream_error` 内部使用）。

**防踩坑注意点：**
- 删 `_PUBLIC_MESSAGES` 中 4 条前已在 `apps/platform-api/tests/` 核对无精确英文文案断言；但注意如果 `runtime-service` 回退了 `run_control.py` / `dear_memory.py`（见 6.4），它们抛出的 `{"code": "stop_storage_unavailable"}` 没有 `safe_public: true` 时，`platform-api` 会走 `valid_code` 放行并落到 `"Runtime request failed"` 兜底。
  - **关键权衡提醒：** `memory_storage_unavailable` / `stop_storage_unavailable` / `background_task_*` 都是 503，回退 `dear_memory.py` 和 `run_control.py` 后建议**二选一**：
    - 选项 1（推荐，最省事）：保留 `sdk_client.py` 中那 3 行 `_PUBLIC_MESSAGES`（仅 4 行，不占体积），这样回退 `dear_memory.py`/`run_control.py` 后仍能显示 `"Memory storage unavailable"` / `"Stop storage unavailable"`；
    - 选项 2：一起删掉，接受这 3 个 503 在未改造路由时显示 `"Runtime request failed"`（仍保留真实 `code` 与 `upstream_status_code=503`）。
  - 执行时默认采用**选项 1**（更稳妥，仅保留 4 行且不让用户侧提示变粗糙），只删明确无用的 `_SAFE_EXTRA_KEYS` 与私有化 `log_upstream_transport_error`。

---

### 6.3 消除 `runtime_client.py` 三处重复异常处理

**涉及文件：**
- `apps/platform-api/src/platform_api/adapters/langgraph/runtime_client.py`

**现状问题：**
`request_json`（L111）、`upload_image`（L289）、`upload_file`（L448）三处各复制粘贴了 24 行 `except httpx.TimeoutException` + `except httpx.HTTPError` + `log_upstream_transport_error` + `raise UpstreamServiceError`。

**精确代码写法：**
1. 移除顶部导入 `log_upstream_transport_error`（保留 `create_runtime_upstream_error`、`raise_runtime_upstream_error`）。
2. 将上述三处各 24 行全部替换为 **2 行**：
   ```python
   except httpx.HTTPError as exc:
       raise_runtime_upstream_error(
           exc,
           fallback_detail="langgraph_upstream_request_failed",
           upstream_path=path,
       )
   ```

**等价性证明（无行为变更）：**
- `httpx.TimeoutException` 是 `httpx.HTTPError` 的子类；
- `raise_runtime_upstream_error`（`sdk_client.py`）先判断 `isinstance(exc, httpx.TimeoutException)` → 调 `_log_transport_error` 并抛 `504 langgraph_upstream_timeout`（带 `upstream_error_type`），再对其余 `httpx.HTTPError` → 调 `_log_transport_error` 并抛 `502 langgraph_upstream_unavailable`（带 `upstream_error_type`）。
- 净削减约 **60 行重复代码**！

**防踩坑注意点：**
- 保留 `stream()` 与 `read_image()` / `read_file()` 中已有的 `CancelScope(shield=True)` 资源清理逻辑，不要误删它们；这三处只改 `request_json`、`upload_image`、`upload_file`！

---

### 6.4 回退 `runtime-service/http/` 中 12 个无必要重写的文件（含 `crons.py`）

**涉及文件（直接 `git checkout --` 恢复工作区原貌，干净利落）：**
1. `apps/runtime-service/src/runtime_service/http/crons.py`（**用户明确要求收掉**）
2. `apps/runtime-service/src/runtime_service/http/dear_governance.py`
3. `apps/runtime-service/src/runtime_service/http/dear_memory.py`
4. `apps/runtime-service/src/runtime_service/http/dear_skills.py`
5. `apps/runtime-service/src/runtime_service/http/documents.py`
6. `apps/runtime-service/src/runtime_service/http/images.py`
7. `apps/runtime-service/src/runtime_service/http/run_control.py`
8. `apps/runtime-service/src/runtime_service/http/suggestions.py`
9. `apps/runtime-service/src/runtime_service/http/title_summary.py`
10. `apps/runtime-service/src/runtime_service/http/usage.py`
11. `apps/runtime-service/src/runtime_service/http/usage_analytics.py`
12. `apps/runtime-service/src/runtime_service/http/workspace.py`

**执行命令：**
```bash
rtk git checkout -- \
  "apps/runtime-service/src/runtime_service/http/crons.py" \
  "apps/runtime-service/src/runtime_service/http/dear_governance.py" \
  "apps/runtime-service/src/runtime_service/http/dear_memory.py" \
  "apps/runtime-service/src/runtime_service/http/dear_skills.py" \
  "apps/runtime-service/src/runtime_service/http/documents.py" \
  "apps/runtime-service/src/runtime_service/http/images.py" \
  "apps/runtime-service/src/runtime_service/http/run_control.py" \
  "apps/runtime-service/src/runtime_service/http/suggestions.py" \
  "apps/runtime-service/src/runtime_service/http/title_summary.py" \
  "apps/runtime-service/src/runtime_service/http/usage.py" \
  "apps/runtime-service/src/runtime_service/http/usage_analytics.py" \
  "apps/runtime-service/src/runtime_service/http/workspace.py"
```

**回退后的真实行为（确认不退化）：**
- 这 12 个文件抛出的 `HTTPException` 仍会命中 `webapp.py` 的 `@app.exception_handler(HTTPException)`，**自动写入带 `trace_id`/`request_id`/`path`/`status`/`code`/`error_type`/`summary` 的脱敏日志**；
- 它们返回的 4xx/5xx 合法 `code`（包括之前被旧白名单吞掉的 `image_mime_unsupported`、`invalid_thread_id`、`usage_scope_denied`、`title_scope_denied`、`suggestions_scope_denied`、`usage_backend_unavailable` 等）仍会被 `platform-api` 开放式正则**直接透传**，不再被压平为 `langgraph_upstream_request_failed`；
- `crons.py` 原先是纯字符串 `detail`（如 `"Dates require a UTC offset"`），按用户要求恢复原貌；`platform-api` 会记脱敏日志并回退为 `validation_failed`（422）/ `forbidden`（403），不会泄露任意字符串。

**明确保留的 4 个 `http/` 文件（绝不回退！）：**
1. `http/gateway_budgets.py`（消除了 3 处无日志 `from None` 斩链）
2. `http/diagnostics.py`（消除了 1 处 `from None` 并拆开了 `psycopg.Error` / `KeyError`）
3. `http/terminal.py`（消除了 1 处 `from None`）
4. `http/background_tasks.py`（拆分了 `RuntimeWorkspaceError` 与存储异常）

**防踩坑注意点：**
- 执行 `git checkout --` 前先确认这 12 个文件**没有用户在本次任务之前未提交的独立改动**（本次会话中它们都是纯本次改造产生；建议执行前用 `rtk git diff <file>` 快扫一眼再恢复）。
- 回退完成后必须核对 `rg "from None" apps/runtime-service/src/runtime_service/http/` 仍为 **0 匹配**。

---

### 6.5 （可选微调）顺手检查 `DiagnosticDetailModal.vue` 与 `error-buffer.ts`

- 不为减行数硬拆组件或改坏可读性；`DiagnosticDetailModal.vue` 中的关联日志区块与竞态防护均直接服务用户“免登服务器排障”需求，保留现状即可。

---

## 三、任务清单

- [x] **06.1** 将 `platform-api/core/errors/redaction.py` 升级为单一事实源（`SECRET_PATTERNS` + `PII_AND_PATH_PATTERNS` + `redact_with_count`），`sk-` 等前缀阈值调至 `{10,}`
- [x] **06.2** 将 `modules/evaluation/diagnosis_cleaner.py` 的 `redact_text` 改为复用 `redact_with_count(..., include_pii_and_paths=True)` 并删除本地 `_REDACTION_PATTERNS`
- [x] **06.3** 在 `sdk_client.py` 删除死常量 `_SAFE_EXTRA_KEYS`，将 `log_upstream_transport_error` 收敛为私有 `_log_transport_error`
- [x] **06.4** 将 `runtime_client.py` 中 3 处（L111/L289/L448）重复的 `except httpx.TimeoutException/HTTPError` 合并为一行 `raise_runtime_upstream_error(...)`
- [x] **06.5** 回退 `runtime-service/http/` 中 12 个纯格式翻新文件（含 `crons.py`），确认 `http/` 下 `from None` 仍为 0 匹配
- [x] **06.6** 执行全量验证并记录瘦身前后 `git diff --stat` 对比

**执行结果（2026-12-27）：**
- **代码体量对比：** `46 files changed, 1716 insertions(+), 549 deletions(-)` → **`35 files changed, 1311 insertions(+), 564 deletions(-)`**（减少 11 个文件，净少 405 行新增、多删 15 行旧代码，净精简 **420 行**）。
- **静态与残留检查：** `_SAFE_EXTRA_KEYS`、`log_upstream_transport_error`、`diagnosis_cleaner.py` 本地 `_REDACTION_PATTERNS` 均清零；`runtime-service/http/` 与 `runtime/` 下 `from None` 归零。
- **回归测试：** `platform-api` **51 passed, 1 skipped, 8 subtests passed (4.41s)**（含 `test_evaluation_diagnosis.py`）；`runtime-service` **35 passed (8.23s)**；`platform-web` **14 passed (4.76s)**。
- **跨服务 ASGI 穿透（含回退路由抽检）：** `SLIM_CROSS_SERVICE_ASGI_E2E: ALL ASSERTIONS PASSED (F1/F2/F4/rev_img/rev_cron)`（`rt_logs: 6, pa_logs: 4`）；原貌 `images.py` 415 仍记日志并透传 `image_mime_unsupported`，原貌 `crons.py` 纯字符串 422 仍记日志并安全回退 `validation_failed`。

---

## 四、瘦身完成后如何全链路验证

> 按下列顺序逐项执行，任何一项红灯均需当场修复复验：

### 1. 静态与残留检查
```bash
# 确认死常量、旧导出、多余 from None 全部清零
rtk grep -rn "_SAFE_EXTRA_KEYS\|log_upstream_transport_error\|_REDACTION_PATTERNS" apps/platform-api/src/
rtk grep -rn "from None" apps/runtime-service/src/runtime_service/http/ apps/runtime-service/src/runtime_service/runtime/
rtk git diff --stat
```
**通过标准：**
- `_SAFE_EXTRA_KEYS`、`log_upstream_transport_error`（外部导入）、`diagnosis_cleaner.py` 内的 `_REDACTION_PATTERNS` 均 0 匹配；
- `runtime-service` 的 `http/` 和 `runtime/` 下 `from None` 0 匹配；
- `git diff --stat` 插入行数相比瘦身前（`+1716`）净减少 **400 行以上**。

### 2. 三端单元测试与类型构建验证
```bash
# platform-api：含脱敏、上游开放直通、诊断清洗回归
(cd "apps/platform-api" && ".venv/bin/pytest" tests/test_error_redaction.py tests/test_evaluation_diagnosis.py tests/test_runtime_upstream_errors.py tests/test_error_response_contract.py tests/test_pii_error_projection.py tests/test_run_control.py tests/test_runtime_gateway_memory_contract.py -q)

# runtime-service：验证回退 12 个文件后统一处理器仍覆盖日志、脱敏与未捕获 500
(cd "apps/runtime-service" && ".venv/bin/pytest" tests/test_error_redaction.py tests/test_runtime_http_errors.py tests/http/test_pii_error.py tests/runtime/test_run_completion.py -q)

# platform-web：确认前端零回退（未改代码时可抽检或跳过）
rtk pnpm --dir apps/platform-web test --run src/utils/http-error.spec.ts src/modules/chat/components/DiagnosticDetailModal.spec.ts
```

### 3. 跨服务 ASGI 契约穿透验证（重点验证瘦身后行为完全不退化）
重跑跨服务 FastAPI 穿透验证（真实 `runtime-service` 响应体与 `x-trace-id` 喂入 `platform-api` `create_runtime_upstream_error`），**额外新增一条回退路由抽检**：
- 模拟 `dear_memory.py` / `images.py` / `usage.py` 原貌抛出的 `HTTPException(415, {"code": "image_mime_unsupported"})`：
  1. `runtime-service` 的 `webapp.py` 统一处理器**依然打出带 `trace_id`、`request_id`、`code="image_mime_unsupported"` 的日志**；
  2. `platform-api` **依然放行 `status=415`、`code="image_mime_unsupported"`**（不再被吞成 `langgraph_upstream_request_failed`）；
- 模拟 `crons.py` 原貌字符串 `HTTPException(422, "Dates require a UTC offset")`：
  1. `runtime-service` 依然记日志；
  2. `platform-api` 依然安全回退 `422 validation_failed`；
- 原有 F1（新码直通+Bearer 脱敏）、F2（未捕获 `KeyError` 502 + 双端日志同 `trace_id`）、F4（`401→502` 强制隔离 + `Traceback` 拦截）全部保持通过。

### 4. 文档校验与同步
- 更新本篇状态为 `done`，更新 [README.md](README.md) 表格与 [docs/CONTEXT.md](../../CONTEXT.md) 摘要，同步 `02-runtime-service-error-hardening.md` 中“回退 12 个纯格式翻新文件，保留 4 个关键文件”的现状说明；
- 运行 `rtk python3 scripts/check_docs.py` 通过。
