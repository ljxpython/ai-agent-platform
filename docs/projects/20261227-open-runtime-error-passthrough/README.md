# 开放式 Runtime 错误自描述与直通排障治理

## 项目概述

- **启动日期：** 2026-12-27
- **级别：** 治理改动（调整跨服务 HTTP 与 SSE 错误契约、安全脱敏边界及排障呈现）
- **模板类型：** 多专题模板（原标准模板 `plan.md` / `tasks.md` / `verification.md` 已于 2026-12-27 按用户要求升级废弃，不再维护两套活跃状态）
- **总体状态：** 已部署 `sshmy1`（`fb9b27a0`）并完成首轮真机 API + Loki + `/browser-skill` 验证（见[线上验证报告](implementation/01-sshmy1-live-verification.md)）；实测抓出 **D1**（`runtime_http_error`/`runtime_upstream_error` 需改为带 `project_id` 的单行 JSON 才能穿过 `logs.py` 在弹窗直接显示），待修复复验。
- **影响服务：** `runtime-service`、`platform-api`、`platform-web`
- **关联规范：** [error-envelope.md](../../standards/error-envelope.md)、[sse-event.md](../../standards/sse-event.md)、[trace-propagation.md](../../standards/trace-propagation.md)

## 业务问题与最终目标

当 `runtime-service` 处理 HTTP 请求或执行智能体发生故障时，当前两端同时存在“过度封装 + 零日志吞错”：

1. **`platform-api` 侧封闭白名单已严重漂移：** 2026-12-27 静态扫描 `apps/runtime-service/src/runtime_service/http/` 中 54 个字面量 `HTTPException` 错误码，有 **21 个（38.9%）未登记在 `apps/platform-api/src/platform_api/adapters/langgraph/sdk_client.py` 的 `_PUBLIC_CODES` 中**；并且 `apps/platform-api/src/platform_api/adapters/langgraph/` 下没有任何 `logger.` 调用，丢弃上游详情前零留痕。
2. **`runtime-service` 侧内部吞错同样严重：** `apps/runtime-service/src/runtime_service/http/` 抛 `HTTPException` 的 16 个文件中有 **15 个未导入 `logger`**；`gateway_budgets.py`（3 处）、`diagnostics.py`（1 处）、`terminal.py`（1 处）及 `runtime/` 多个模块使用 `raise ... from None` 斩断原始异常链；`background_tasks.py`、`graphs/mcp_probe.py` 等将多种不同故障压成同一个错误码。
3. **前端排查链路断层：** `apps/platform-web/src/services/http/client.ts` 未提取响应头中的 `x-trace-id`，导致 `DiagnosticDetailModal.vue` 在遇到建 Run 前就失败的 HTTP 502（无 `run_id`）时无法通过 `trace_id` 拉取关联日志。

**目标架构：** 从“上层封闭白名单猜安全”升级为 **“生产者自声明（`safe_public: true`）+ 网关按正则/脱敏规则开放式直通 + 未声明异常零沉默日志 + 管理员弹窗直读关联日志”**。今后 `runtime-service` 新增业务错误只需在源头调用统一辅助函数，无需再改 `platform-api` 的 `_PUBLIC_CODES` 或全链路手工对齐。

## 已冻结决策（2026-12-27 用户批准）

1. **开放式直通协议：** 彻底下线 `_PUBLIC_CODES` 封闭白名单；开发阶段不保留旧逻辑兼容层或双轨回退开关，不需要的旧代码直接下线。
2. **未声明异常展示策略（选项 A）：** 普通用户看到安全兜底提示 + 真实 `error_type` + `stage` + 可复制的 `request_id`/`trace_id`；脱敏后的 `redacted_summary` 仅写服务端日志，并通过受权接口在管理员/研发的排障弹窗中展示。
3. **不新增非生产 `debug` 开关：** 不加 `PLATFORM_API_INCLUDE_SAFE_UPSTREAM_DEBUG`，统一使用管理员排障弹窗直读关联日志。
4. **已清理死代码：** 无生产引用的 `apps/platform-api/src/platform_api/modules/runtime_gateway/application/run_error_classifier.py` 与 `apps/platform-api/tests/test_run_error_classifier.py` 已于 2026-12-27 删除。

## 专题导航与执行顺序

按 `01 → 02 → 03 → 04 → 05` 顺序推进（`02` 与 `03` 在 `01` 完成后可并行开发，但需在 `05` 联合验收）：

| 专题 | 内容与产出 | 状态 | 可否独立验证 |
|---|---|---|---|
| [01-contract-and-redaction-foundation.md](01-contract-and-redaction-foundation.md) | 开放式错误契约 `v1` 精确 Schema、硬安全边界、两端公共脱敏器实现规范与测试 | 已完成（done） | 可（10/10 passed） |
| [02-runtime-service-error-hardening.md](02-runtime-service-error-hardening.md) | `runtime-service` 统一自描述错误出口、`webapp.py` 异常日志、15 个无日志 HTTP 路由逐文件改造、`from None` 斩链修复、`mcp_probe.py` 与 `projector.py` 改造 | 已完成（done） | 可（30/30 passed） |
| [03-platform-api-open-passthrough.md](03-platform-api-open-passthrough.md) | `platform-api` 下线 `_PUBLIC_CODES`、开放式守门与适配器脱敏日志、SSE/Thread/Task 错误投影保留合法 `code`/`type`/`stage`、死代码清理核对 | 已完成（done） | 可（43 passed / 1 skipped） |
| [04-platform-web-diagnostics-and-logs.md](04-platform-web-diagnostics-and-logs.md) | 前端提取 `x-trace-id` 与结构化错误字段、状态条按选项 A 呈现、`DiagnosticDetailModal.vue` 按权限直读 `/api/v1/observability/traces/{trace_id}/logs` | 已完成（done） | 可（52 passed + build） |
| [05-e2e-verification-and-standards-sync.md](05-e2e-verification-and-standards-sync.md) | Phase/Final 独立验证矩阵、跨服务 ASGI 穿透验证及跨服务标准文档同步 | 部分完成（partial） | 真实 Loki/浏览器 Final 待补验 |
| [06-ponytail-slimming-and-deduplication.md](06-ponytail-slimming-and-deduplication.md) | Ponytail 瘦身与脱敏去重方案（合并 `diagnosis_cleaner.py` 脱敏源、删死常量与三处重复异常、回退 12 个纯翻新路由含 `crons.py`） | 已完成（done） | 可（已验，净减 420 行） |

## 历史废弃说明

原标准模板文件 [plan.md](plan.md)、[tasks.md](tasks.md)、[verification.md](verification.md) 已标注废弃，仅保留跳转指引；实施进度以各专题文档内任务区为唯一事实源。
