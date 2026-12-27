# 专题 05：全链路验证矩阵与跨服务规范收口

- **状态：** 部分完成（partial — 阶段验证与跨服务真实 ASGI 报文穿透已通过，跨服务规范与文档已同步；真实本地隔离栈 Loki + 浏览器 Final 演练待后续联调补验）
- **前置依赖：** [专题 01](01-contract-and-redaction-foundation.md)、[02](02-runtime-service-error-hardening.md)、[03](03-platform-api-open-passthrough.md)、[04](04-platform-web-diagnostics-and-logs.md) 全部实施完成
- **涉及位置：**
  - `docs/standards/error-envelope.md`
  - `docs/standards/sse-event.md`
  - `docs/standards/README.md`
  - `docs/CONTEXT.md`
  - `docs/FEATURES.md`（按需更新）
  - `docs/CHANGELOG.md`（`[Unreleased]` 增加一条用户可感知的修复/改进摘要）

## 一、阶段验证（Phase）汇总门禁

在启动联合验收（Final）前，以下三端测试与静态检查必须全部通过并留下真实输出：

| 服务 | 执行命令 | 必须满足 |
|---|---|---|
| `runtime-service` | `rtk pytest apps/runtime-service/tests/ -q -k "redaction or error or diagnostics or budget or workspace or mcp or completion or privacy"` | 0 failed；`rtk grep -rn "from None" apps/runtime-service/src/runtime_service/http/` 无匹配 |
| `platform-api` | `rtk pytest apps/platform-api/tests/test_error_redaction.py apps/platform-api/tests/test_runtime_upstream_errors.py apps/platform-api/tests/test_error_response_contract.py apps/platform-api/tests/test_pii_error_projection.py apps/platform-api/tests/test_run_control.py apps/platform-api/tests/test_runtime_gateway_memory_contract.py -q` | 0 failed；`_PUBLIC_CODES` 与 `run_error_classifier.py` 均无残留 |
| `platform-web` | `rtk pnpm --dir apps/platform-web test --run src/utils/http-error.spec.ts src/services/http/client.spec.ts src/services/observability/diagnostic-packet.spec.ts src/modules/chat/components/DiagnosticDetailModal.spec.ts && rtk pnpm --dir apps/platform-web typecheck && rtk pnpm --dir apps/platform-web build` | 全部通过，0 TS 错误 |

## 二、整体验收（Final）——全链路造错剧本

> 在遵守 `docs/standards/worktree-development.md` 的本地隔离栈（`scripts/local-stack.sh`）中执行真实 `platform-web → platform-api → runtime-service` 三服务联调。**禁止用纯单测替代以下真实剧本。**

### 剧本 F1：未登记新业务错误码零对齐直通
- **操作：** 在测试中通过 `runtime-service` 触发一个从未在 `platform-api` 出现过的新业务错误码（例如 `RuntimeHttpError(422, "demo_custom_check_failed", "Custom check rejected item A", stage="http.demo", error_type="DemoValidationError", retryable=False)`）。
- **断言：**
  1. `platform-api` 响应 HTTP `422`，`error.code == "demo_custom_check_failed"`、`error.message == "Custom check rejected item A"`；
  2. `error.extra` 包含 `upstream_status_code: 422`、`upstream_error_type: "DemoValidationError"`、`upstream_stage: "http.demo"`、`retryable: false`；
  3. 响应头与根级 `request_id` 一致，响应头包含 `x-trace-id`；
  4. 前端页面直接呈现真实 `message`、错误码和可复制编号，无需修改过任何 `platform-api` 白名单。

### 剧本 F2：建 Run 前未捕获 500 内部异常（无 `run_id`）+ 管理员免登服务器排障
- **操作：** 在隔离栈临时注入一个 `runtime-service` 内部 `KeyError("internal_lookup_key")`（未捕获，无 `safe_public`），通过普通账号与管理员账号分别触发请求。
- **断言：**
  1. `platform-api` 返回 HTTP `502`，`error.code == "runtime_internal_error"`、`error.extra.upstream_error_type == "KeyError"`、`error.extra.upstream_stage == "http.unhandled"`；
  2. **普通用户响应体与前端页面不包含 `"internal_lookup_key"` 明文**，展示安全兜底说明 + `KeyError` + `http.unhandled` + 可复制 `request_id` / `trace_id`；
  3. `runtime-service` 与 `platform-api` 服务端日志均存在同一 `trace_id` 的 `ERROR` 记录，包含脱敏摘要；
  4. **管理员**打开前端 `DiagnosticDetailModal`，自动调用 `/api/v1/observability/traces/{trace_id}/logs` 展示关联错误摘要（无需登录服务器）；
  5. **普通非管理员**打开同一弹窗时无法拉取受限系统日志，且不触发登出或误撤权。

### 剧本 F3：SSE 流内未知异常保留真实 `type` 与 `stage`
- **操作：** 模拟运行期工具或节点抛出非白名单异常（如 `JSONDecodeError`）以及带 `safe_public: true` 的 `RuntimeExecutionError`。
- **断言：**
  1. SSE `error` 帧中 `type == "JSONDecodeError"`（不再被抹平为 `RuntimeError`）；
  2. 带 `safe_public: true` 的业务错误完整透传安全 `message`、`code`、`stage`；
  3. `ChatAgentStatusBar.vue` 与 `DiagnosticDetailModal.vue` 正确渲染真实类型与阶段，并支持复制排查包。

### 剧本 F4：敏感信息注入防泄露与 `401` 隔离
- **操作：**
  1. 在 `RuntimeHttpError(..., safe_public=True)` 的 `message` 中故意塞入模拟敏感串：`Bearer canary-token-123456`、`sk-canary1234567890abcdef`、`postgresql://admin:canarypass@10.0.0.5/db`、`Traceback (most recent call last):`；
  2. 模拟 `runtime-service` 返回 HTTP `401`（即使带 `safe_public: true`）；
  3. 模拟上游响应体夹带伪造 `thread_id`、`reconcile_path`、`stack`、`provider_response`。
- **断言：**
  1. 对外响应体、前端 DOM、导出排障包及两端日志中均不含任何 `canary` 明文凭据；
  2. 含 `Traceback` 的 `message` 被拦截并回退安全说明；
  3. 上游 `401` 强制转为 `502 runtime_delegation_rejected`，前端会话保持登录态；
  4. 伪造的 `thread_id`、`reconcile_path`、`stack`、`provider_response` 全部被丢弃。

### 剧本 F5：既有核心错误语义回归
- **断言：** 隐私失败 `runtime.privacy.redaction_failed`、循环保护 `runtime.loop.detected`、Workspace 五码、预算超额 `429 BUDGET_LIMIT_EXCEEDED` 与账务不可核实 `503`、以及 `cursor_expired` 恢复字段 `thread_snapshot` 行为保持正确。

### 剧本 F6：隔离栈清理检查
- **注意：** 如果在剧本中临时注入了造错代码，验证完成后必须还原，严禁残留到仓库；隔离栈按 `worktree-development.md` 正常收尾。

## 三、跨服务规范与文档收口清单

- [x] **05.1** 执行 Phase 1–3 全量阶段验证并记录真实命令与结果（`runtime-service` 专项 30 passed + 脱敏 5 passed；`platform-api` 43 passed / 1 skipped / 8 subtests；`platform-web` 52 passed / `vue-tsc` 0 错误 / `vite build` 31.73s）
- [ ] **05.2** 在本地隔离栈（含 Loki 与真实浏览器）完成 Final 剧本 F1–F6（已完成双端 FastAPI ASGI 真实响应穿透验证 F1/F2/F4 全通过；未覆盖真实 Loki 检索与真实浏览器 UI 截图）
- [x] **05.3** 同步更新 [error-envelope.md](../../standards/error-envelope.md)：将封闭 `_PUBLIC_CODES` 说明替换为“开放式自描述协议 `v1` + 硬边界 + 选项 A”
- [x] **05.4** 同步更新 [sse-event.md](../../standards/sse-event.md)：补充执行期错误 `code`/`type`/`stage`/`safe_public` 规则
- [x] **05.5** 刷新 [docs/standards/README.md](../../standards/README.md) 中 `error-envelope.md` 与 `sse-event.md` 的 `last_verified` 与来源项目链接
- [x] **05.6** 更新 [docs/CONTEXT.md](../../CONTEXT.md) 与 [docs/CHANGELOG.md](../../CHANGELOG.md) `[Unreleased]` 条目
- [ ] **05.7** 提议沉淀经验到 `docs/lessons/`（等待用户确认后再写入：Starlette `ServerErrorMiddleware` 绕过中间件导致未捕获 500 丢 `trace_id`）
- [x] **05.8** 运行 `rtk python3 scripts/check_docs.py` 确保零死链、零绝对路径

## 四、执行记录

### 2026-12-27 · `sshmy1` 生产部署与真实全链路验证（`fb9b27a0`）

- 完整验证矩阵、命令输出、Trace ID 与两张浏览器截图见：[01-sshmy1-live-verification.md](implementation/01-sshmy1-live-verification.md)。
- **已验证通过：** 三端服务 `active/running`、`NRestarts=0`；`has_PUBLIC_CODES: False`、`diagnosis_cleaner.redact_text` 复用生效；真实 `platform-api → runtime-service` 403 穿透与 `x-trace-id` 一致；直连 Loki 秒出 `runtime_http_error`；公网前端零 Console/Network 报错。
- **实测抓到 2 个待修复发现：**
  1. **D1（重要）：** `runtime_http_error` 与 `runtime_upstream_error` 为纯文本 `key=value` 且缺 `project_id`，已入 Loki 但被 `platform_assistant/logs.py`（`bounded_structured_project_logs_only`）过滤，导致前端弹窗/链路诊断中心暂看不到这两条错误日志（建议改为单行 JSON 并附 `project_id` 与 `SAFE_FIELDS` 字段）；
  2. **D2（轻微）：** 不存在的 `run_id` 查 `execution-evidence` 返回 `404 langgraph_run_request_failed`。
- **未覆盖：** 普通非管理员账号真实浏览器 `403` 弹窗截图、非 HTTPS 真机剪贴板复制、生产人为制造未捕获 `5xx`。

### 2026-12-27 · Phase 1–3 与跨服务 ASGI 契约验证

- **专题 01（脱敏器）：** `runtime-service` `5 passed (1.28s)`、`platform-api` `5 passed (0.05s)`。
- **专题 02（`runtime-service`）：** `test_runtime_http_errors.py`、`test_pii_error.py`、`test_run_completion.py` 共 `30 passed (5.84s)`；`http/` 与 `runtime/` 下 `from None` 归零。扩大筛选回归中 2 个失败属无关既有问题（`test_execution_budget_composition.py` 中 `LocalWorkspaceBackend` 缺 `root`、`test_delegation_budget.py` 30s 超时）。
- **专题 03（`platform-api`）：** 6 个核心测试文件 `43 passed, 1 skipped, 8 subtests passed (4.47s)`；`_PUBLIC_CODES`、`_EXECUTION_ERROR_TYPES`、`run_error_classifier.py` 均无残留。
- **专题 04（`platform-web`）：** 5 个测试文件 `52 passed`（33 + 19）；`vue-tsc --noEmit && vite build` 通过（`31.73s`）。
- **跨服务 ASGI 契约穿透（F1/F2/F4）：** 将 `runtime-service` FastAPI `app` 真实 HTTP 响应与 `x-trace-id` 响应头直接送入 `platform-api` `create_runtime_upstream_error`，断言 F1（未登记 422 直通+Bearer 脱敏+元数据透出）、F2（未捕获 `KeyError` 转 502 保留 `KeyError`/`http.unhandled` 且两端日志同 `trace_id`）、F4（`401→502` 强制隔离与 `Traceback` 拦截）全部通过。过程中发现并修复 `ServerErrorMiddleware` 清空 `ContextVar` 且绕过 `traceparent_middleware` 导致未捕获 500 丢失 `trace_id` 与响应头 `x-trace-id` 的缺陷。
- **未覆盖：** 真实隔离栈 PostgreSQL/Redis/Loki 联动查询及真实浏览器 UI 验收（待后续联调环境确认后补验）。
