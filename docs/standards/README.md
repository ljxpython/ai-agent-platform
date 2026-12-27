# 跨服务规范健康表

> AI 处理跨服务改动时，先读本页确认置信度，再按任务读具体标准文件。

## 置信度说明

| 置信度 | 条件 | AI 行为 |
|---|---|---|
| 🟢 high | last_verified < 60 天 | 可直接参考 |
| 🟡 medium | 60–180 天，或状态为 draft/blocked | 参考，需核对代码是否已超前 |
| 🔴 low | > 180 天 | 视为过期，以代码为准，不作约束 |

## 规范状态总览

| 规范 | 文件 | 状态 | last_verified | 置信度 | 源专项 |
|---|---|---|---|---|---|
| Worktree 开发与资源隔离 | [worktree-development.md](worktree-development.md) | active | 2026-11-18 | high | [Worktree 本地栈专项](../projects/20261010-worktree-local-stack/README.md) · [后台执行域](../projects/20261011-background-acceptance-closeout/implementation/03-schema-and-local-stack-isolation.md) · [三模式 env](../projects/20261012-runtime-remote-docker-sandbox/verification.md) · [知识资源登记/启停](../projects/20261011-project-knowledge-mcp/verification.md) · [成员上传回调/回归](../projects/20261012-project-member-knowledge-upload/verification.md) |
| 错误响应 Envelope | [error-envelope.md](error-envelope.md) | active | 2026-12-27 | 🟢 high | [20261227-open-runtime-error-passthrough](../projects/20261227-open-runtime-error-passthrough/README.md) · [20260926-error-response-contract](../projects/20260926-error-response-contract/README.md) · [执行预算安全码](../projects/20261007-agent-execution-budget/verification.md) · [Stop 错误映射](../projects/20261007-agent-run-cancellation/verification.md) · [Workspace 执行保护](../projects/20261007-agent-workspace-resilience/README.md) · [F01精确Token码](../projects/20260913-dearflow-agent/15-token-budget-governance.md) · [F02 精确执行码](../projects/20260913-dearflow-agent/15-f02-loop-detection.md) · [后台任务错误](../projects/20261009-agent-generic-production-capabilities/verification.md) · [F05 隐私失败](../projects/20261009-agent-pii-redaction/verification.md) |
| 链路追踪传播 | [trace-propagation.md](trace-propagation.md) | active | 2026-11-17 | 🟢 high | [20260926-trace-context-propagation](../projects/20260926-trace-context-propagation/README.md) · [分布式全链路追踪与日志关联可观测性工程](../projects/20261022-trace-to-logs-distributed-observability/verification.md) · [助手目标范围与时间](../projects/20261116-platform-assistant/implementation/03-guide-and-diagnostics-optimization.md) · [助手缺Trace受控关联](../projects/20261116-platform-assistant/implementation/04-real-diagnostics-followup.md) |
| Delegation JWT Schema | [delegation-jwt.md](delegation-jwt.md) | draft | 2026-10-30 | 🟡 medium | [Delegation 专项](../projects/20260926-delegation-jwt-contract/README.md) · [diagnostics-read](../projects/20261006-agent-observability-hardening/03-run-diagnostics-query.md) · [usage-read](../projects/20261007-agent-usage-cost-governance/03-platform-cost-contract.md) · [Stop 精确委托](../projects/20261007-agent-run-cancellation/verification.md) · [Context v6](../projects/20261008-agent-plan-mode-governance/verification.md) · [title-generate](../projects/20261009-agent-thread-auto-title/verification.md) · [completion来源](../projects/20261009-agent-production-capability-extension/verification.md) · [后台三 operation](../projects/20261009-agent-generic-production-capabilities/verification.md) · [接续专项](../projects/20261011-background-acceptance-closeout/verification.md) · [生命周期精确委托](../projects/20261030-session-and-runtime-retention-governance/verification.md) |
| SSE 事件格式契约 | [sse-event.md](sse-event.md) | draft | 2026-12-27 | 🟡 medium | [20261227-open-runtime-error-passthrough](../projects/20261227-open-runtime-error-passthrough/README.md) · [SSE 专项](../projects/20260926-sse-event-contract/README.md) · [执行错误投影](../projects/20261006-agent-observability-hardening/03-run-diagnostics-query.md) · [执行预算 custom](../projects/20261007-agent-execution-budget/frontend-handoff.md) · [Workspace 错误与 tasks 脱敏](../projects/20261007-agent-workspace-resilience/README.md) · [F01 Token custom](../projects/20260913-dearflow-agent/16-token-budget-frontend-handoff.md) · [F02 通知](../projects/20260913-dearflow-agent/16-f02-frontend-handoff.md) · [agent_plan](../projects/20261008-agent-plan-mode-governance/frontend-handoff.md) · [后台完成 Run 接续](../projects/20261009-agent-generic-production-capabilities/frontend-handoff.md) · [F05 隐私失败](../projects/20261009-agent-pii-redaction/verification.md) |

## 未完成项

- **delegation-jwt（draft）**：38 项 operation；新增 `thread-touch` / `thread-retention` 精确委托已由双端契约及隔离三服务验证。F07 `title-generate`、`diagnostics-read`、`usage-read`、会话 Stop/固定回执及后台三 operation 保留各自证据。正式 post45 固定 run-acceptance-read 已解除 B01，平台接续证据见 [专项](../projects/20261011-background-acceptance-closeout/verification.md)；`suggestions-generate` 与 cron 保持独立证据。消息内部原生 Run 回查源码已修复，现役链路尚未验证，待 [message-run-read-delegation](../projects/20260927-message-run-read-delegation/README.md) 专项部署后补验
- **sse-event（draft）**：帧安全、SDK 重试、会话池、410 降级规则已验（S1–S10）；8 条并发容量（S11）因 HTTP/1.1 入口限制阻塞，待 HTTP/2 入口就绪后补验

## 更新规则

2026-11-18预算治理补充本地429/503、流内精确预算错误投影及历史stop_code；没有新增JWT operation或SSE类型。后端Worktree技术证据见[预算验证](../projects/20261118-gateway-budget-and-governance/verification.md)，前端、性能阈值与联合Final待接续，原JWT/SSE草案不毕业。

2026-11-18评测独立部署复用原Runtime read/run-create、停止及恢复委托；新增目标快照和绑定运行接口，`evaluation_target`仅由服务端验证后注入，未新增JWT operation或SSE事件。准确契约在[网关标准](../../apps/platform-api/docs/standards/runtime-gateway-interface-standard.md#评测专用目标绑定2026-11-18)，真实跨机与资产到期结果见[09专题](../projects/20261113-agent-eval-production-flywheel/09-independent-deployment.md)。原JWT/SSE草案不因本专题完成而自动毕业。

2026-10-07 补充已批准的 Context v5、受控维护与整理 custom 契约，证据见 [上下文专项](../projects/20261006-agent-context-window-governance/verification.md)。此补充不代表上面原专项的剩余门禁通过。

2026-10-09 补充已批准且完成非前端验证的 F01 Token 精确错误码、三类 custom 和 Run Usage 可选摘要，证据见 [F01](../projects/20260913-dearflow-agent/15-token-budget-governance.md)。前端及联合 Final 待接续，SSE/JWT 原草案状态不毕业。

2026-10-09 已批准的 Plan Mode 将双端 Context 升为 v6，补充原生计划 interrupt 与安全 agent_plan 投影；未新增 JWT operation 或 SSE 类型。证据见 [计划专项](../projects/20261008-agent-plan-mode-governance/verification.md)，两标准仍保留原专项 draft 门禁。

2026-10-11 知识MCP文本链新增受管来源投影及私有binding过滤，沿现有SSE/Thread ACL；服务账号credential保留按既有JWT约束修复。证据见[知识专项](../projects/20261011-project-knowledge-mcp/verification.md)。两草案仅补本次证据，原门禁/状态不毕业；Worktree增加知识源码服务登记与所属启停。

2026-10-12 成员知识上传使用独立HMAC精确授权入口，未新增Delegation JWT operation或SSE事件。平台独立链和旧查询回归已验，真实RAG联合验收仍blocked，原草案不毕业；Worktree新增知识授权回调及旧登记环境缺项的同环境派生。

- 标准发生变化时，对应文件的 `last_verified` 和 `status` 必须同步更新
- 专项从 partial/blocked → done 后，将对应文件 `status` 改为 `active`
- 不在此目录下存放草案或未批准的设计意图

2026-11-16平台助手补日志读取鉴权、项目/Trace范围、partial语义和助手/目标关联，未新增Delegation operation或SSE类型；原草案不毕业。后端本地技术验证与前端待接续范围见[平台助手](../projects/20261116-platform-assistant/verification.md)。

2026-11-17助手补充目标项目授权统一、scope两类项目、读取时间与Run时间区分，以及按Run时间查询日志的窗口要求。分层及用户批准的当前栈跨项目取证/历史续聊/撤权链已验，证据见[实施记录](../projects/20261116-platform-assistant/implementation/03-guide-and-diagnostics-optimization.md)；没有新增JWT operation或SSE类型，原两份草案不毕业。当前追踪未配置，真实Loki与生产采集未验。

2026-11-17真实排障补强已完成本地技术验收：缺Trace按后端核实的执行请求或Run选择日志候选，逐条项目/Thread/Run/时间及当前ACL不放宽，明确本次诊断请求与平台执行请求的区别。当前查询端未配置不推断历史采集，保留期未知不推断过期；证据见[补强记录](../projects/20261116-platform-assistant/implementation/04-real-diagnostics-followup.md)。没有新增JWT operation或SSE类型，原草案保持原状态，未验证生产Loki。

2026-11-25平台助手补充按完整`thread_id`或8–35位前缀列出Run（`thread_runs`）及结构化脱敏活动摘要（`thread_activity`），沿用既有HMAC内部回调、目标Thread ACL与历史撤权保护，不返回聊天正文或工具参数/输出；未新增Delegation JWT operation或SSE类型，原两份草案状态保持。验证证据见[检索与摘要验证](../projects/20261125-platform-assistant-thread-lookup/verification.md)。
