# 平台助手流式断连恢复与排障能力补齐

## 项目信息

| 项目 | 内容 |
| --- | --- |
| 启动日期 | 2026-12-21 |
| 改动级别 | 链路改动（涉及 `platform-web` 流式恢复交互、`platform-api` 日志聚合与脱敏校验、`runtime-service` 诊断日志格式与只读排障工具） |
| 影响服务 | `platform-web`、`platform-api`、`runtime-service` |
| 当前状态 | 部分完成（Task 1–2 已完成并通过三端单测与类型检查，Task 3 后端与提示词完成、真实场景端到端复验待补） |
| 关联基线 | 延续 [平台助手实现与运维](../20261116-platform-assistant/backend-operations.md) 与 [前端交接](../20261116-platform-assistant/frontend-handoff.md) |

## 业务过程与问题背景

2026-12-21 排查平台助手（Thread `5d1e8695-78bf-446b-a16c-b3ca5e05e2b0`，Run `a1d55658-2fba-4364-8849-66ced882404a`）实际使用中发现两类体验与能力断层：

1. **前端流式断连后长时间假死、结果不可见**：
   - 用户向平台助手提交故障数据包后，SSE 流在 22.4 秒时发生 `client_disconnect`，前端进入 `recoverAfterStreamError` 轮询。
   - 由于 `runtime-worker` 执行耗时 227 秒，在长达 3 分 29 秒的轮询期间，前端界面既没有重连流式通道，也没有同步拉取最新进度，页面死死停在断流前的半截内容；同时 `loadThread` 存在“同线程且已有历史消息就直接跳过刷新”的缓存早退逻辑，导致抽屉重开或切换后无法看到后端已完成的最终结论。
2. **平台助手后端排障工具存在“看得见 API、看不见 Worker”的盲区**：
   - 平台助手调用 `read_run_logs` 时，仅能读取到 `platform-api` 的 `info` 级请求日志，读不到 `runtime-worker` 的关键异常堆栈和诊断事件（`coverage: "bounded_structured_project_logs_only"`）。
   - 同时，平台助手无法看到目标 Run 的运行上下文（如 `plan_mode` 开关、模型 ID、执行模式）及脱敏后的异常类型/字段校验报错，导致面对 `runtime.plan.tool_denied`、`ClarificationRequest` 参数校验失败等典型故障时只能回复“无法确认根本原因”。

## 阅读导航

- [整体方案与决策取舍](plan.md)：前端流式恢复机制修复、`runtime-worker` 日志对齐与脱敏设计、平台助手排障工具补齐建议及待确认项。
- [任务清单](tasks.md)：分模块工程任务与验收标准。
- [验证计划](verification.md)：单测、模拟断流恢复验证与真实排障场景验收要求。
