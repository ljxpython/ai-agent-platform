# `sshmy1` 生产部署与真实全链路验证报告

- **验证日期：** 2026-12-27（10:03–10:10 CST）
- **部署版本：** `fb9b27a0`（回退基线：`37f2b401`）
- **验证环境：** `sshmy1`（`49.233.222.54`，`platform-api:2142`、`runtime-service:8123`、`Loki:3100`、`platform-web` 静态目录 `/www/wwwroot/agent-platform`）
- **验证工具：** `curl` / 生产 `.venv` Python 探针 / `journalctl` / `Loki HTTP API` / `browser-skill`（真实 Chromium 会话）
- **数据边界：** 全部探针为只读或非法参数无损请求，未写入或删除业务数据，未打印任何密码、Token 或 Cookie

---

## 一、服务健康与部署加载结论

| 检查点 | 实际结果 | 结论 |
|---|---|---|
| `agent-platform-api` | PID `3671798` · `active/running` · `NRestarts=0` | ✅ 通过 |
| `agent-runtime-api` | PID `3671797` · `active/running` · `NRestarts=0` · `/ok` `200` | ✅ 通过 |
| `agent-runtime-worker` | PID `3671799` · `active/running` · `NRestarts=0` | ✅ 通过 |
| `agent-eval-runner` | PID `3757012` · `active/running` · `NRestarts=0`（未受影响） | ✅ 通过 |
| 主机内存与 Swap | `available = 1513 MiB` · Swap `487 MiB` | ✅ 通过 |
| Loki 服务与标签 | `/ready` = `ready`；`service` 标签含 `["platform-api", "runtime-service"]` | ✅ 通过 |
| 生产包代码加载 | `has_PUBLIC_CODES: False`、`run_error_classifier.py` 不存在、`has_RuntimeHttpError: True`、`has_log_helper: True`、`http/` 下 `from None` 为 0 | ✅ 通过 |
| 公网前端静态资源 | `http://49.233.222.54/` 返回 `200`；加载 `assets/index-DPUeJEqU.js`（`200`）与含 `diagnostic-trace-logs-denied` 的 `assets/WorkspaceLayout-oePOF6YO.js`（`200`） | ✅ 通过 |

---

## 二、真实 API 错误透传与安全边界测试

使用 `bootstrap admin` 在 `sshmy1` 内存登录（项目 ID：`9e3e695a-3d28-432d-960c-6d9d2e8fb91e`，样例会话 ID：`cb27d43e-b49b-45da-9ad6-74695ecf5c00`）：

| 测试项 | 状态码 | `error.code` | `error.message` | `extra` | `request_id` 一致 / `trace_id` | 结论 |
|---|---|---|---|---|---|---|
| `GET /api/projects`（正常基线） | `200` | - | - | - | 三大头（`x-request-id`/`x-trace-id`/`traceparent`）全在 | ✅ 通过 |
| `GET /api/langgraph/threads/{tid}/images/content?path=/workspace/nonexistent-live-check-12345.png` | `400` | `image_path_invalid` | `Path must be in allowed workspace image directories` | `None` | `req_match=True` · `6630bcc03fb14939b64891817fa95a28` | ✅ 通过 |
| `GET /api/langgraph/threads/{tid}/runs/not-a-uuid/usage` | `400` | `invalid_run_id` | `invalid run id` | `None` | `req_match=True` · `cc8ad5d56a1341efa1e82481092919c6` | ✅ 通过 |
| `GET /api/langgraph/threads/not-a-uuid/usage` | `400` | `invalid_thread_id` | `invalid thread id` | `None` | `req_match=True` · `1b964f4c0bd94000b3c70fe76da0d9e2` | ✅ 通过 |
| `GET /api/langgraph/threads/{tid}/workspace/content?path=/workspace/nonexistent-live-check-12345.txt`（真实穿透 `runtime-service`） | `403` | `runtime.tool.not_allowed` | `Tool access denied` | `{"upstream":"langgraph","upstream_status_code":403,"upstream_trace_id":"28f028faa24b43308780acbd7c0b4b8e"}` | `req_match=True` · `28f028faa24b43308780acbd7c0b4b8e` | ✅ 通过 |
| `GET /api/langgraph/threads/{tid}/runs/00000000-...-0009/execution-evidence` | `404` | `langgraph_run_request_failed` | `Runtime request failed` | `{"upstream":"langgraph","upstream_status_code":404}` | `req_match=True` · `a0364dc7bce7448e8e40f307f639c9a4` | ⚠️ 发现 D2（见下） |
| `GET /api/does-not-exist-live-verify` | `404` | `route_not_found` | `Route not found` | `None` | `req_match=True` · `9c4a2e23782c4794834195ec5ad1a926` | ✅ 通过 |
| 匿名访问 `GET /api/v1/observability/traces/{trace_id}/logs` | `401` | - | - | - | 未授权拒绝 | ✅ 通过 |

**线上生产 `.venv` 脱敏与硬边界断言：**
- `401`（含 `safe_public=True`）强制转为 `502 runtime_delegation_rejected`；
- 未登记 `422 live_new_code` 携带 `sk-...`、`postgres://u:canarypass@...`、`thread_id`/`reconcile_path`/`stack` 时，合法 `code`/`error_type`/`stage` 直通，敏感值被脱敏，伪造字段被剥离；
- 含 `Traceback (most recent call last):` 的 `500` 对外文案被拦截为 `"Runtime request failed"`；
- `project_execution_error` 对非白名单 `JSONDecodeError` 保留真实 `type` 与 `stage`；
- `diagnosis_cleaner.redact_text` 对含测试 `sk-` 密钥、邮箱、手机号与本地 home 路径的夹具返回 `('[REDACTED_KEY] [REDACTED_EMAIL] [REDACTED_PHONE] <local_home>/a.py', 4)`（脱敏单一事实源生效）。

---

## 三、双端日志与 Loki 穿透证据

对真实穿透请求 `trace_id = 28f028faa24b43308780acbd7c0b4b8e` 核对：

1. **`runtime-service` `journalctl` 真实输出：**
   ```text
   Dec 27 10:08:20 VM-0-13-debian run_production_service.sh[3671797]: runtime_http_error trace_id=28f028faa24b43308780acbd7c0b4b8e request_id=28f028faa24b43308780acbd7c0b4b8e method=GET path=/internal/threads/cb27d43e-b49b-45da-9ad6-74695ecf5c00/workspace/content status=403 code=runtime.tool.not_allowed stage=- error_type=ValueError location=- summary=tool denied
   ```
2. **`platform-api` `journalctl` 真实输出：**
   ```text
   Dec 27 10:08:20 VM-0-13-debian run_production_service.sh[3671798]: 2026-12-27 10:08:20,931 [WARNING] [platform_api.adapters.langgraph.sdk_client] runtime_upstream_error request_id=28f028faa24b43308780acbd7c0b4b8e trace_id=28f028faa24b43308780acbd7c0b4b8e ...
   ```
3. **直连 Loki 查询 `{service="runtime-service"} |= "28f028faa24b43308780acbd7c0b4b8e"`：**
   - 实时命中 **1 条**（`stream: {"job":"systemd-journal","service":"runtime-service"}`，耗时 `7.4ms`）。
4. **经 `platform-api` 查询 `GET /api/v1/observability/traces/28f028faa24b43308780acbd7c0b4b8e/logs?hours=1`：**
   - 返回 `200`，但仅返回 `total=1, services=["platform-api"], summary="http.request.completed"`，**未返回 `runtime_http_error` 与 `runtime_upstream_error`！（见发现 D1）**

---

## 四、`browser-skill` 真实浏览器检查与截图

1. **工作区总览页（`http://49.233.222.54/workspace/overview`）：**
   - `admin` 登录态正常加载，6 个项目 / 9 个 Agent / 61 个工具渲染正常，**0 个失败网络请求、0 条 Console Error**。
   - 截图：[01-overview-desktop.png](screenshots/01-overview-desktop.png)
2. **链路诊断中心（`http://49.233.222.54/workspace/trace-diagnostics?traceId=28f028faa24b43308780acbd7c0b4b8e`）：**
   - 页面正确渲染 `bounded_structured_project_logs_only` 提示条、`1h / 6h / 24h` 窗口切换、极速时间轴/Grafana Explore/EvalFlow 链路树按钮；
   - 因当前页面选中项目为 `test` 且触发发现 D1（非 JSON 结构化日志无 `project_id`），页面显示“未检索到关联微服务日志记录”。
   - 截图：[02-trace-diagnostics-live.png](screenshots/02-trace-diagnostics-live.png)

![工作区总览页](screenshots/01-overview-desktop.png)

![链路诊断中心实测](screenshots/02-trace-diagnostics-live.png)

---

## 五、真机实测抓到的 2 个待修复发现

### 发现 D1（重要 · 阻断弹窗直读真实错误日志的最后 1 公里）
- **现象：** `runtime_http_error` 与 `runtime_upstream_error` 已经真实写入 `journalctl` 并被 Promtail 实时推入 Loki（直连 Loki 秒出），但通过 `platform-api` 的 `GET /api/v1/observability/traces/{trace_id}/logs` 查询时被过滤掉了，前端「链路诊断中心」和 `DiagnosticDetailModal.vue` 看不到这两条最关键的错误日志。
- **根因：** `apps/platform-api/src/platform_api/modules/platform_assistant/logs.py`（`SAFE_FIELDS` 与 `bounded_structured_project_logs_only`）只放行**带 `project_id` 的单行 JSON 结构化日志**；而本次新增的 `runtime_http_error` 和 `runtime_upstream_error` 采用了纯文本 `key=value` 格式且缺 `project_id`。
- **修复建议（极小改动）：** 将 `runtime-service/webapp.py:_log_http_error` 和 `platform-api/sdk_client.py:_log_upstream_error` 改为输出单行 JSON（包含 `event`、`project_id`、`trace_id`、`request_id`、`code`、`error_type`、`error_stage`、`safe_error_summary`），立刻兼容 `logs.py` 原生安全白名单，让弹窗和链路诊断中心直接显示双端真实错误摘要！

### 发现 D2（轻微）
- **现象：** `GET /api/langgraph/threads/{tid}/runs/00000000-...-0009/execution-evidence` 返回 `404` + `code="langgraph_run_request_failed"`（而非 `execution_evidence_missing`）。
- **原因待核：** 可能是前置原生 Run 查找返回 404 字符串体后回退至调用点 `fallback_code`。

## 六、总结与未覆盖项

- **已验证通过：** 服务健康与零重启、开放式直通与脱敏单一事实源、硬边界（`401→502` / `Traceback` 拦截 / 伪造剥离 / 匿名 `401`）、真实 `platform-api → runtime-service` 错误穿透与 `x-trace-id` 贯穿、直连 Loki 采集、公网前端加载正常且零报错。
- **未覆盖项：** 普通非管理员账号真实浏览器 `403` 弹窗降级截图、纯 HTTP 真机剪贴板复制、以及生产人为制造未捕获 `5xx`（避免污染生产）。
- **下一步：** 修复 **发现 D1**（将 `runtime_http_error` / `runtime_upstream_error` 改为带 `project_id` 的单行 JSON）后重部署 `sshmy1` 复验 `GET /api/v1/observability/traces/{trace_id}/logs` 和 `02-trace-diagnostics-live.png`！
