# 专题 04：`platform-web` 结构化错误展示与排障弹窗直读关联日志

- **状态：** 已完成（done — `x-trace-id`/上游元数据采集、`ChatAgentStatusBar` 选项 A、`DiagnosticDetailModal` 关联日志直读与 403 静默降级、排障包扩展均已落地；52 项单测、`vue-tsc` 与 `vite build` 全部通过）
- **前置依赖：** [专题 01](01-contract-and-redaction-foundation.md) 契约字段冻结；联调依赖 [专题 03](03-platform-api-open-passthrough.md)
- **涉及位置：**
  - `apps/platform-web/src/utils/http-error.ts`
  - `apps/platform-web/src/services/observability/error-buffer.ts`
  - `apps/platform-web/src/services/http/client.ts`
  - `apps/platform-web/src/services/observability/diagnostic-packet.ts`
  - `apps/platform-web/src/modules/chat/components/ChatAgentStatusBar.vue`
  - `apps/platform-web/src/modules/chat/components/DiagnosticDetailModal.vue`
  - 相关单测：`http-error.spec.ts`、`client.spec.ts`、`diagnostic-packet.spec.ts`、`DiagnosticDetailModal.spec.ts`

## 一、目标与现存缺口

2026-12-27 检查前端源码发现两个直接阻碍排障的断层：
1. **`x-trace-id` 未被采集：** `platform-api` 的 `request_context.py` 已在响应头返回 `x-trace-id` 与 `traceparent`，但 [client.ts](../../../apps/platform-web/src/services/http/client.ts) 只读取了 `x-request-id`，[error-buffer.ts](../../../apps/platform-web/src/services/observability/error-buffer.ts) 根本没有 `traceId` 字段，导致遇到无 `run_id` 的 HTTP 502 时无法反查日志。
2. **弹窗只查 `/runs/{run_id}/diagnostics`，查不到 HTTP 502：** [DiagnosticDetailModal.vue](../../../apps/platform-web/src/modules/chat/components/DiagnosticDetailModal.vue) 仅在 `props.threadId && props.runId` 时加载后端诊断；而真正需要看后端日志的恰恰是“建 Run 前 HTTP 502（无 `run_id`）”和“流内未分类异常”。与此同时，[TraceDiagnosticsPage.vue](../../../apps/platform-web/src/modules/observability/pages/TraceDiagnosticsPage.vue) 已经能直接调用 `GET /api/v1/observability/traces/{trace_id}/logs`！

## 二、核心代码改造设计

### 2.1 扩展 `http-error.ts`、`error-buffer.ts` 与 `client.ts`

1. **`error-buffer.ts`**：在 `DiagnosticErrorRecord` 增加可选字段：
   ```ts
   traceId?: string;
   upstreamStatus?: number;
   upstreamErrorType?: string;
   upstreamStage?: string;
   ```
2. **`http-error.ts`**：
   - 在 `PlatformHttpError` 与 `PlatformUnwrappedHttpError` 增加可选 `traceId?: string`（从 `response.headers?.["x-trace-id"]` 或 `extra.upstream_trace_id` 读取，校验正则 `/^[A-Fa-f0-9-]{8,64}$/`）；
   - 新增辅助提取（从 `extra` 中安全读取 `upstream_status_code`、`upstream_error_type`、`upstream_stage`、`retryable`）：
     ```ts
     export function extractUpstreamMeta(extra?: Record<string, unknown>) {
       if (!extra) return {};
       return {
         upstreamStatus:
           typeof extra.upstream_status_code === "number" ? extra.upstream_status_code : undefined,
         upstreamErrorType:
           typeof extra.upstream_error_type === "string" ? extra.upstream_error_type : undefined,
         upstreamStage:
           typeof extra.upstream_stage === "string" ? extra.upstream_stage : undefined,
         upstreamTraceId:
           typeof extra.upstream_trace_id === "string" ? extra.upstream_trace_id : undefined,
         retryable: typeof extra.retryable === "boolean" ? extra.retryable : undefined,
       };
     }
     ```
   - 保持 `resolvePlatformHttpErrorMessage` 对 `401` / `403` / `502` 的既有隔离规则：**绝不把 `502`/`503`/`504` 当成登录失效或撤权！**
3. **`client.ts`**：在响应错误拦截器（L155–L170）提取 `headerTraceId = error.response?.headers?.["x-trace-id"]`，随 `upstreamStatus`/`upstreamErrorType`/`upstreamStage` 一起写入 `errorRingBuffer.push(...)`。

### 2.2 按“选项 A”升级前端错误呈现（`ChatAgentStatusBar.vue` 与通用提示）

严格按用户批准的选项 A 呈现，不再给普通用户扔干巴巴的 `"Runtime request failed"`：

- **已声明业务错误（`safe_public: true`）：**
  直接显示后端返回的脱敏 `message`，并在次行紧凑显示：`错误码: image_mime_unsupported · HTTP 415 · 请求编号: req_xxx [复制]`。
- **未声明 HTTP 500 / 网络异常（`langgraph_upstream_request_failed` 等）：**
  主文案：`服务处理异常，请复制以下信息联系管理员。`
  次行结构化线索（有哪项显示哪项）：`错误码 · 类型 (upstream_error_type) · 阶段 (upstream_stage) · 请求编号 · Trace ID [复制]`。
- **SSE 流内未声明异常（`runtime_execution_failed`）：**
  在 `ChatAgentStatusBar.vue` 的 `formatError` 中保留既有专用码提示，支持解析 `{code, message, type, stage}` 对象或字符串：
  - 若带合法 `type`（如 `JSONDecodeError`）或 `stage`（如 `tool.invoke`），显示：
    `智能体执行中断（类型：JSONDecodeError，阶段：tool.invoke），可复制排障信息交由运维排查。`
  - 若后端直接给了 `safe_public` 产生的清晰 `message`，优先展示该 `message`。

### 2.3 在 `DiagnosticDetailModal.vue` 接入关联日志直读（含无 `run_id` 的 HTTP 502）

复用既有接口 `GET /api/v1/observability/traces/{trace_id}/logs`（参考 `TraceDiagnosticsPage.vue` L227–L235 的调用方式，**抽一个极简 helper 或直接用 `platformHttpClient.get`**，避免过度抽象）：

1. **解析有效 `traceId`：** 优先顺序为：
   - `props.traceId`（新建可选 prop）
   - `backendDiagnostics.value?.trace?.trace_id`
   - `errorRingBuffer.getLatestByRequestId(effectiveRequestId)?.traceId`
   - `errorRingBuffer.getLatest()?.traceId`
2. **异步按需加载关联日志（`loadTraceLogs`）：**
   - 当弹窗打开且存在有效 `traceId` 时，调用 `GET /api/v1/observability/traces/{encodeURIComponent(traceId)}/logs?hours=1`（带上 `x-project-id` header）；
   - **权限与降级语义（关键）：**
     - 接口返回 `200` → 渲染“关联服务日志”折叠区（默认展示最后 10 条 `error`/`warning` 或关键日志，显示 `service`、`level`、`timestamp`、`summary`）；
     - 接口返回 `403` → **静默不显示敏感日志区**（只显示“当前账号无系统日志查看权限，请将 Request ID / Trace ID 交由管理员排查”），绝不报错弹出第二个错误条；
     - 接口返回 `503`/超时/空 → 显示友好降级提示（“暂未查询到关联日志，可稍后重试或复制 Trace ID”），不影响弹窗其余诊断内容和【复制排障信息】按钮。
3. **防竞态：** 同 `loadDiagnostics` 一样维护递增序号 `traceLogLoad`，弹窗关闭或切换 `traceId` 时丢弃过期响应。

### 2.4 统一 `diagnostic-packet.ts` 复制出的 Markdown 排障包

在 `generateDiagnosticMarkdown` 中补齐：
- `Trace ID`、`Upstream Status`、`Upstream Error Type`、`Upstream Stage`、`Retryable`；
- 若弹窗已拉到关联 `traceLogs`，截取最后 5 条脱敏 `error`/`warning` 摘要附上（再次过一遍 `SENSITIVE_PATTERNS` 脱敏，双保险）。

## 三、任务清单

- [x] **04.1** 扩展 `error-buffer.ts`、`http-error.ts`、`client.ts`：采集响应头 `x-trace-id` 与 `extra` 中的 `upstream_status_code`/`upstream_error_type`/`upstream_stage`/`retryable`（并豁免 `/api/v1/observability/traces/` 403 对 `notifyAccessDenied` 的误触发）
- [x] **04.2** 改造 `ChatAgentStatusBar.vue`：按选项 A 呈现结构化错误线索（类型、阶段、错误码、可复制编号）与后端安全 `message`
- [x] **04.3** 改造 `DiagnosticDetailModal.vue`：接入 `GET /api/v1/observability/traces/{trace_id}/logs`（支持无 `run_id` 的 HTTP 502、仅在有 `requestId` 时回查缓冲区防错认、403 无权限静默提示、竞态防护）
- [x] **04.4** 更新 `diagnostic-packet.ts`：导出包包含 `trace_id`、`upstream_error_type`、`upstream_stage` 与可选脱敏日志片段，确保不与后端文案冲突
- [x] **04.5** 补齐并跑通 Vitest 单测（52/52 passed）、`vue-tsc` 类型检查与 `vite build`（31.73s）

## 四、注意事项与防踩坑

1. **绝不因 `403` 或 `503` 查询日志接口触发全局退出登录或错误通知风暴：** 调用 `/api/v1/observability/traces/{trace_id}/logs` 必须本地 `try/catch` 消化，且注意 `client.ts` 响应拦截器遇到 403 会调用 `notifyAccessDenied`——**必须确认该路径不会误伤当前项目的访问权限状态**（如需要可在 `axios` 请求配置中跳过或核对 `notifyAccessDenied` 的判定逻辑！）。
2. **注意非 HTTPS 环境剪贴板兼容：** 继续复用 `diagnostic-packet.ts` 现有的 `copyToClipboard` 双模兜底，不要手写 `navigator.clipboard.writeText`。
3. **遵循移动端与深浅双主题基线：** `DiagnosticDetailModal.vue` 新增的日志区域需保持深浅色变量自适应及小屏横向防溢出（`overflow-x-auto` + `break-all`）。
4. **不要往 `DiagnosticDetailModal.vue` 堆砌长日志正文：** 日志列表仅展示结构化摘要，避免单条巨型 JSON 卡死浏览器渲染。

## 五、本专题验证

```bash
rtk pnpm --dir apps/platform-web test --run src/utils/http-error.spec.ts src/services/http/client.spec.ts src/services/observability/diagnostic-packet.spec.ts src/modules/chat/components/DiagnosticDetailModal.spec.ts
rtk pnpm --dir apps/platform-web typecheck
rtk pnpm --dir apps/platform-web build
```

**执行结果（2026-12-27）：**
- `http-error.spec.ts` / `client.spec.ts` / `diagnostic-packet.spec.ts` / `DiagnosticDetailModal.spec.ts`：`33 passed`；
- `ChatAgentStatusBar.spec.ts`：`19 passed`；
- `vue-tsc --noEmit && vite build`：0 错误，`✓ built in 31.73s`。
