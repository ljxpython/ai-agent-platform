# 任务清单：平台助手工业级改造与架构沉淀

状态约定：待开始 / 进行中 / 已完成（done） / 部分完成（partial） / 等待条件（blocked） / 已暂缓（deferred）。

---

### Task 1：输出工业级 Agent 核心能力架构文章（可发表成稿）

用户希望在开展改造前先系统沉淀“一个工业级 Agent 需要具备什么能力，以及为何能快速准确定位问题”的理论与架构体系，作为团队技术资产与后续改造的指导标尺。

**状态：** 已完成（done）。
**完成标准：** 在 `docs/knowledge/industrial-agent-core-capabilities.md` 输出结构完整、逻辑自洽、结合本仓真实架构机理但脱离敏感环境细节的可发表文章，并通过 `python scripts/check_docs.py` 校验。
**涉及位置：**
- `docs/knowledge/industrial-agent-core-capabilities.md`

- [x] 梳理工业级 Agent 六大核心能力支柱（执行韧性、上下文治理、信任边界、可验证取证、全链路可观测、自动化评测）
- [x] 讲透上下文无限对话与目标锚定（Goal Anchoring）方案及“快准排障”的工程根因（可观测深度 + 确定性 SOP + 精准工具粒度）
- [x] 完成可读性润色并确认无本地绝对路径或敏感生产凭据泄露

**开发与验证进度：** 已完成成稿并交付 `docs/knowledge/industrial-agent-core-capabilities.md`，已通过 `python3 scripts/check_docs.py` 校验（详见 [verification.md](verification.md)）。
**下一步：** 进入 Task 2（Runtime 平台助手 Prompt、思考控制与重试韧性加固）。

---

### Task 2：Runtime 平台助手 Prompt、思考控制与重试韧性加固

当前平台助手面对含英文字段的诊断包容易切回英文自言自语并截断，且在未启用备用模型策略时缺少单节点重试保护。需要锁定中文输出、控制 `DeepSeek-V4` 思考模式并补齐重试韧性。

**状态：** 已完成（done）。
**完成标准：** `platform_assistant` 的 `prompts.py` 明确强制简体中文回复及禁止输出思维草稿；`agent.py` 对支持思考控制的模型配置非思考直出并接入 `RuntimeModelRetryMiddleware`；对应单元测试通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/platform_assistant/prompts.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
- `apps/runtime-service/tests/test_platform_assistant.py`

- [x] 更新 `prompts.py`：锁定简体中文输出、先结论后事实、严禁正文泄漏推理草稿，并固化常见错误码排障指引
- [x] 更新 `agent.py`：显式关闭/隔离 `DeepSeek-V4` 思考输出并挂接 `RuntimeModelRetryMiddleware`
- [x] 补充单元测试覆盖模型构造参数、重试中间件装配及中文结论约束

**开发与验证进度：** 已实施完成。升级 `prompt_version` 至 `platform-assistant-v2`，在 `agent.py` 复用 `dearflow_agent/modes.py` 的 `apply_reasoning(..., resolve_mode("flash"))` 并接入 `RuntimeModelRetryMiddleware`；`pytest apps/runtime-service/tests/test_platform_assistant.py -q` 18 passed（含 `test_prompts_enforce_simplified_chinese_and_summary_anchors` 与 `test_build_agent_mounts_resilience_pruning_summarization_and_flash_reasoning`，详见 [verification.md](verification.md)）。
**下一步：** 已完成本地验证。

---

### Task 3：Platform Assistant 上下文全生命周期治理与目标锚定

当前平台助手无任何上下文防溢出机制，长对话或多次读日志后极易因 `context_too_long` 彻底中断，且长对话易忘记用户原始诉求。需要为无沙箱助手接入多层上下文防线与结构化工作记忆。

**状态：** 已完成（done）。
**完成标准：** 助手具备 `ToolOutputPruningMiddleware` 虚拟折叠、无沙箱滚动摘要（受 PII 脱敏约束）、`ModelResilienceMiddleware(context_recovery=True)` 溢出自愈及 `assistant_working_memory` 目标锚定能力；通过长上下文裁剪、溢出重试及 20 轮以上多轮记忆保持测试。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/approval.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/working_memory.py`
- `apps/runtime-service/tests/test_platform_assistant.py`

- [x] 在 `platform_assistant` 接入 `ToolOutputPruningMiddleware` 与受 PII 保护的无沙箱滚动摘要中间件
- [x] 在 `ModelResilienceMiddleware` 开启 `context_recovery=True` 并验证 `ContextOverflowError` 自动降级压缩重试
- [x] 设计并实现 `assistant_working_memory`（记录 `original_goal`、`pinned_entities`、`verified_facts`、`open_gaps`），保证多轮压缩后不丢失用户原始问题
- [x] 补充单元测试验证多轮工具输出折叠、摘要触发与目标锚定保持

**开发与验证进度：** 已实施完成。新增 `working_memory.py` 定义 `AssistantState`（保留 `DeepAgentState` 的 `DeltaChannel`）与 `WorkingMemoryMiddleware`，`approval.py` 在 `probe` 与执行图共享同一状态结构；`agent.py` 挂载 `_InMemorySummarizationMiddleware`（继承 `PiiSummarizationMiddleware` 跳过磁盘写入警告）、`ToolOutputPruningMiddleware` 与 `ModelResilienceMiddleware(..., context_recovery=True)`；`pytest apps/runtime-service/tests/test_platform_assistant.py -q` 18 passed（含跨轮目标锚定与 `ContextOverflowError` 自动降级压缩重试用例，详见 [verification.md](verification.md)）。
**下一步：** 已完成本地验证。

---

### Task 4：安全异常摘要透传、组合排障工具与工具返回分页化

当前平台助手在 `provider_status=null` 时看不到具体失败子阶段与原因，单次工具返回超过 256 KB 直接硬报错，且需要多轮顺序调用才能集齐排障现场。需要打通 `platform-api` 与 `runtime-service` 的安全排障增强契约。

**状态：** 已完成（done）。
**完成标准：** `errors.py` 生成严格脱敏的 `error_stage` 与 `safe_error_summary`；`platform-api` 诊断/日志投影白名单透出上述字段；新增 `inspect_run_incident` 组合排障操作与带分页游标的日志/源码切片返回；跨服务测试通过且通过敏感字段零泄露断言。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/observability/errors.py`
- `apps/runtime-service/src/runtime_service/observability/diagnostics.py`
- `apps/runtime-service/src/runtime_service/observability/query.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/tools.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/capabilities.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/prompts.py`
- `apps/platform-api/src/platform_api/modules/runtime_gateway/application/diagnostics.py`
- `apps/platform-api/src/platform_api/modules/platform_assistant/contracts.py`
- `apps/platform-api/src/platform_api/modules/platform_assistant/diagnostics.py`
- `apps/platform-api/src/platform_api/modules/platform_assistant/logs.py`
- `apps/platform-api/src/platform_api/modules/platform_assistant/materials.py`
- `apps/platform-api/src/platform_api/modules/platform_assistant/service.py`
- `apps/platform-api/tests/test_platform_assistant.py`

- [x] 在 `errors.py` 实现 `error_stage` 与脱敏 `safe_error_summary` 提取（剥离 URL/IP/凭据/绝对路径，限长 200 字符）
- [x] 在 `platform-api` 诊断与日志模块接入新安全字段投影，并将超限工具返回改为有界截断+翻页游标
- [x] 新增 `inspect_run_incident` 聚合只读接口/工具及 `search_source` 行上下文切片模式（沿用原 ACL 与白名单校验）
- [x] 补齐双端单元测试与跨模块隐私脱敏/ACL 越权回归测试

**开发与验证进度：** 已实施完成。Runtime 可观测链路与 `platform-api` 诊断/日志白名单已打通 `error_stage` 与严格模式白名单校验的 `safe_error_summary`（未知或含 URL/凭据文本绝对不导出）；新增 `inspect_incident` / `inspect_run_incident` 单次聚合排障及 `search_source` 命中前后上下文切片与 `next_line`。`apps/runtime-service` 助手及可观测回归 `55 passed`，`apps/platform-api` 助手与诊断回归 `101 passed`（详见 [verification.md](verification.md)）。
**下一步：** 已完成本地验证。

---

### Task 5：前端平台助手流式修复与推理内容折叠

前端目前在多轮工具调用间隙存在 `values` 覆盖占位消息导致后续流式 token 丢弃的缺陷，且未解析 `reasoning` / `<think>` 块。需要修复流式状态机并对齐主聊天区的推理折叠交互。

**状态：** 已完成（done）。
**完成标准：** `usePlatformAssistantSession.ts` 在多轮工具调用场景下不丢 token，审批恢复流同样支持流式渲染；`AssistantChatView.vue` 支持思考内容独立折叠展示；新增前端单测覆盖、`vue-tsc` 与构建通过。
**涉及位置：**
- `apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts`
- `apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.spec.ts`
- `apps/platform-web/src/modules/platform-assistant/components/AssistantChatView.vue`
- `apps/platform-web/src/modules/platform-assistant/components/AssistantChatView.spec.ts`
- `apps/platform-web/src/modules/platform-assistant/types.ts`

- [x] 修复 `usePlatformAssistantSession.ts` 中 `values` 事件与占位消息同步逻辑及 `submitReview` 流式 `messages` 监听
- [x] 复用或提取 `reasoning_content` / `<think>` 解析器，在 `AssistantChatView.vue` 提供可折叠的推理过程展示区
- [x] 补充 Vitest 单测覆盖多轮工具流式拼接与推理块拆分，运行 `vue-tsc` 与构建检查

**开发与验证进度：** 已实施完成。抽取共享 `consumeAssistantStream()` 供 `sendMessage` 与 `submitReview` 共用，复用 `transcript.ts` 的 `contentItems` / `extractReasoningFromMessage` 拆分 `reasoning` 并在 `AssistantChatView.vue` 折叠展示。Vitest `src/modules/platform-assistant/` 9 文件 `40 passed`、`vue-tsc --noEmit` 0 错误、ESLint 0 错误、`vite build` 构建成功（详见 [verification.md](verification.md)）。
**下一步：** 已完成本地验证。

---

### Task 6：全链路联调与平台助手自动化评测验证

完成前后端跨服务联调验证，并建立平台助手专项回归评测用例，用真实证据对比改造前后在中文合规、故障定位准确率、长上下文稳定性与流式体验上的表现。

**状态：** 部分完成（partial；本地跨服务 HTTP 回调、三端自动化单测、构建及本地全栈 `/browser` 真实模型两轮 E2E 已通过，待 `sshmy1` 生产部署窗口复验）。
**完成标准：** `platform-api`、`runtime-service`、`platform-web` 各自回归及跨服务端到端主线全部通过；覆盖 `APIError: Upstream request failed` 类故障复现定位与长对话抗溢出验证，完整证据写入 `verification.md`。
**涉及位置：**
- `apps/runtime-service/tests/test_platform_assistant.py`
- `apps/runtime-service/tests/test_platform_assistant_diagnostics_chain.py`
- `apps/platform-api/tests/assistant_validation_server.py`
- `docs/projects/20261129-platform-assistant-industrial-upgrade/verification.md`

- [x] 运行 `platform-api`、`runtime-service`、`platform-web` 全套助手相关单测与契约联调测试
- [x] 构造“流式上游 `APIError` + 长对话工具爆量”回归场景，验证端到端定位准确性与不断流、不丢目标
- [x] 本地全栈（`http://127.0.0.1:3000`）`/browser` 真实模型两轮连续排障实测（验证简体中文输出、独立 `思考过程` 折叠、证据徽章及上下文延续，截图留存至 `../20261129-eval-experts-industrial-upgrade/screenshots/`）
- [ ] `sshmy1` 生产部署窗口实测与 `ASSISTANT_LOCAL_POSTGRES_TEST=1` 独立 PG 持久化夹具复跑
- [x] 填写 `verification.md` 的阶段验证与当前验收边界记录

**开发与验证进度：** 本地验证与真机浏览器验收已完成：Runtime 平台助手与跨进程 HTTP HMAC 联调 `20 passed`（最新中间件抽离后 `test_platform_assistant.py` 复跑 `19 passed`）、Runtime `tests/observability/` `189 passed`、Platform API 助手与诊断 `101 passed`、Platform Web Vitest（联合评测共 19 文件 `82 passed`）+ `vue-tsc` + `vite build` + `/browser` 真实模型两轮 E2E 通过，并与 [双专家工业级改造](../20261129-eval-experts-industrial-upgrade/README.md) 对齐共享 `InMemorySummarizationMiddleware`、`WorkingMemoryMiddleware` 与 `ReasoningCollapse.vue`（详见 [verification.md](verification.md)）。
**下一步：** 待用户安排 `sshmy1` 生产发布窗口后执行线上读回复验。

---

### Task 7：输出改造实战复盘文章与仓库状态收口

基于真实的排查过程、前后改造代码与实测证据，撰写可公开发表的实践复盘文章，并同步仓库功能总览、上下文快照与文档链接检查。

**状态：** 已完成（done）。
**完成标准：** 输出 `docs/knowledge/platform-assistant-industrial-practice.md`，同步更新 `docs/CONTEXT.md`、`docs/FEATURES.md`、`docs/CHANGELOG.md`（若含用户可感知变更），并通过 `python scripts/check_docs.py`。
**涉及位置：**
- `docs/knowledge/platform-assistant-industrial-practice.md`
- `docs/CONTEXT.md`
- `docs/FEATURES.md`
- `docs/CHANGELOG.md`

- [x] 结合改造前后的真实数据、代码路径与测试证据，完成 `platform-assistant-industrial-practice.md` 撰写
- [x] 更新 `docs/CONTEXT.md`、`docs/FEATURES.md` 与 `docs/CHANGELOG.md`
- [x] 执行 `python3 scripts/check_docs.py` 确保零路径违规与零断链

**开发与验证进度：** 已完成实践复盘文章 `docs/knowledge/platform-assistant-industrial-practice.md` 撰写，已同步仓库文档及项目状态快照（详见 [verification.md](verification.md)）。
**下一步：** 无。
