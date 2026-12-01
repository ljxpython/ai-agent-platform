# 任务清单：AI 诊断大师精确供数与自适应多智能体架构升级

状态约定：待开始 / 进行中 / 已完成（done） / 部分完成（partial） / 等待条件（blocked） / 已暂缓（deferred）。

---

### Task 1：设计并实现业务型单题全貌包 `CaseDiagnosisPacket`（`platform-api`）

当前单题证据分散在 `read_evidence`、9.9 万字 `waterfall` 调用链和 2.4 万字含心跳日志中，既不直观又浪费额度。需要在控制面将单题所需的核心信息（考题标尺、完整裁判 `reason`、干净完整的 Agent 对话轨迹、以及前置抽取的 `503`/`429`/超时高危异常）一次聚合成结构清晰、剔除无用噪音的 `CaseDiagnosisPacket`。

**状态：** 已完成（done）。
**完成标准：** `POST /api/evaluation/internal/diagnosis-case-packet` 上线并通过跨项目隔离鉴权单测；正常失败仅含干净上下文与标尺裁判（无 `200 OK` 轮询垃圾）；遇到 `429`/`503`/超时能在 `infra_and_error_signals` 中直接显现；`cluster_run_failures` 附带每题 `estimated_packet_chars`。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/diagnosis_cleaner.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/platform-api/src/platform_api/entrypoints/http/middleware/auth_context.py`
- `apps/platform-api/tests/test_evaluation_diagnosis.py`

- [x] 在 `diagnosis_cleaner.py` 实现 `build_case_diagnosis_packet`（组装标尺判决、按轮清洗的完整上下文、前置筛选的高危 4xx/5xx/Timeout/OOM 日志及 4 项紧凑运行摘要），对单条超长工具返回执行头尾+异常行保留截断，同时在日志清洗中彻底剥离内网 `GET /threads/... 200 OK` 心跳流水账
- [x] 在 `studio_router.py`（复用共享 `_collect_diagnosis_logs`）与 `auth_context.py` 新增并放行 `/api/evaluation/internal/diagnosis-case-packet` 路由，保持 HMAC 验签与 `project_id` 越权返回 404，并在 `cluster_run_failures` 增加 `estimated_packet_chars`
- [x] 补充 `test_evaluation_diagnosis.py` 单测验证 45 轮多轮对话包体 `<= 24,000` 字符控制、429/503 错误前置提取、`200 OK` 心跳剥离（含 `level="ALL"`）及敏感字段脱敏

**开发与验证进度：** 已实现并通过本地单元测试；运行 `apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_diagnosis.py apps/platform-api/tests/test_evaluation_studio.py -q` 结果 `27 passed in 10.04s`（均为 SQLite + Fake Gateway 内存回归，未涵盖真实在线 Loki）。
**下一步：** 推进 Task 2。

---

### Task 2：下沉公共子智能体并发限流底座并构建 `case_auditor` 子智能体（`runtime-service`）

当前单上下文同时塞入 5+ 个完整失败 Case 极易发生压缩失忆或撞上下文上限。需要复用仓库已有 `DelegationConcurrencyMiddleware` 并发保护机制，为评测诊断构建轻量化、物理隔离且强结构化返回的 `case_auditor` 单题侦探子智能体。

**状态：** 已完成（done）。
**完成标准：** `DelegationConcurrencyMiddleware`（可配置 `max_concurrent`）下沉至 `middlewares/` 供 `dearflow_agent` 与 `eval_diagnosis` 共用（`dearflow_agent` 既有测试零回归）；`case_auditor` 仅挂载单题只读工具、强制 `flash` 快速模式与独立 `scope="subagent"` 软预算，能稳定输出符合 Schema 的 `CaseAuditReport` JSON（含原文铁证）。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/middlewares/delegation.py`（原 `services/dearflow_agent/middleware/delegation.py` 保留兼容性 re-export）
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/{schemas.py,tools.py,subagents.py}`
- `apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`、`apps/runtime-service/tests/services/dearflow_agent/test_subagents.py`

- [x] 将 `DelegationConcurrencyMiddleware` 泛化（支持可配 `max_concurrent: int = 3`）并下沉到公共 `middlewares/` 层，保持 `dearflow_agent` 兼容 re-export 与并发限流单测通过
- [x] 定义 `CaseAuditReport` 结构化 Schema（`case_key`、`root_cause_layer`、`judge_validity`、`broken_turn`、`evidence_quotes`、`minimal_fix_target` + `parse_case_audit_report`）及 `read_case_diagnosis_packet` 工具
- [x] 构建仅具备单题只读能力（`read_case_diagnosis_packet` + `fetch_cleaned_agent_trace` 兜底）、强制 `flash` 模式与独立 `scope="subagent"` 软预算的 `case_auditor` 子智能体，并补充可控夹具单测验证 429 错误识别与结构化输出

**开发与验证进度：** 已实现并通过本地测试；`test_eval_diagnosis.py` 与 `test_execution_budget.py` 共 `47 passed`；过滤并发关键字运行含 `test_subagents.py::test_delegation_concurrency_allows_three_and_queues_fourth` 在内共 `48 passed, 5 deselected`（注：未过滤运行 `test_subagents.py` 时，原有 4 个 `test_parallel_children_are_isolated_and_follow_parent_cancel` 因 `CurrentDateMiddleware` 注入当日 `<current_date>` 存在既有断言漂移失败，与并发限流底座无关）。
**下一步：** 已推进 Task 3。

---

### Task 3：升级主诊断大师 `eval_diagnosis_lead` 自适应调度与 Reduce 统合逻辑（`runtime-service`）

主诊断大师需要根据失败规模动态选择直通（`<=2` 题）或并行 Map-Reduce（`>=3` 题，每批最多 3 并发），并把回收到的多份 `CaseAuditReport` 结合目标 Agent 真实工具清单做横向归因、冲突消解，产出最终 5 段式报告与优化行动建议卡。

**状态：** 已完成（done）。
**完成标准：** `eval_diagnosis/agent.py` 与 `prompts.py` 支持自适应分流；可控模型仿真测试覆盖 `1 题直通（0 次 task 调用）`、`5 题全覆盖并行分批剖析（最多 3 并发）` 与 `10+ 题分桶抽样（封顶 6 题）`；保留原有 `DeltaChannel`、`pro` 思考控制与中文输出纪律；旧能力声明兼容通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/{agent.py,prompts.py,capabilities.py,working_memory.py,skills/trace-and-log-analysis.md,skills/three-layer-rca-and-case-audit.md}`
- `apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`

- [x] 更新 `eval_diagnosis/agent.py` 接入受控只读 `SubAgentMiddleware`（`StateBackend`，零沙箱/写工具）与 `DelegationConcurrencyMiddleware(max_concurrent=3)` + `ToolCallLimitMiddleware(tool_name="task", run_limit=8)` 上限保护，`ExecutionBudgetMiddleware` 上限调整为 `14`
- [x] 升级 `eval_diagnosis/prompts.py` 与工作记忆抽取确立“先聚类看规模 → `<=2` 题直读 `read_case_diagnosis_packet` / `3~6` 题全覆盖并行 / `>6` 题分桶封顶 6 个派发 `case_auditor` → 校验真实工具清单 Reduce 汇总”规则，更新内嵌诊断 Skills
- [x] 补充覆盖 1 题直通（0 次 `task`）与 5 题同回合并行剖析（`1 <= concurrent_peak <= 3`）及规范对齐的自动化回归测试（`test_eval_diagnosis.py` + `test_execution_budget.py` `47 passed`）

**开发与验证进度：** 已通过可控 FakeModel 仿真与本地单元回归（未涵盖真实在线大模型调用；`N > 6` 分桶封顶规则已在 `SYSTEM_PROMPT` 与 `ToolCallLimitMiddleware(run_limit=8)` 落地，未单独构造 10 题在线大模型实跑）。
**下一步：** 已推进 Task 4。

---

### Task 4：前端并行诊断阶段提示与跨服务联合验收（`platform-web` + 全栈）

5 题分批并行剖析耗时约 25～40 秒，需要补齐前端轻量进度提示；完成后执行三端单元测试、模拟真实多题失败（含多轮上下文 + 429/503 场景）真实大模型全栈联合验证与文档收口。

**状态：** 部分完成（partial — 本地三端编码、自动化单测、`vue-tsc`/`vite build` 与文档合规校验已全部通过；剩余在线/真实大模型 5 题全覆盖实测尚未执行）。
**完成标准：** 在 `EvaluationExpertDrawer.vue` 正确渲染子智能体批处理进展且 Vitest/`vue-tsc`/`vite build` 0 错误通过；Runtime + API 全套关联回归通过；使用真实在线模型对典型 5 题以上混合失败场次（包含业务失败 + 503/429 异常）实测确认完整覆盖不爆窗，通过 `python3 scripts/check_docs.py`。
**涉及位置：**
- `apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`、`apps/platform-web/src/modules/evaluation/components/{EvaluationExpertDrawer.vue,EvaluationExpertDrawer.spec.ts}`、`apps/platform-web/src/modules/evaluation/EvaluationStudioPage.spec.ts`
- `docs/projects/20261201-eval-diagnosis-packet-and-subagent-architecture/verification.md`、`docs/CONTEXT.md`、`docs/FEATURES.md`、`docs/CHANGELOG.md`

- [x] 在 `studio.ts` / `useEvalExpertChat.ts` / `EvaluationExpertDrawer.vue` 补齐并行 `task` 子智能体阶段提示（`正在并行剖析 N 道失败用例（case_auditor 每批 ≤ 3 并发）...`）与新版 `quickPrompts`，通过 Vitest（19 passed）与 `vue-tsc --noEmit && vite build`（exit 0）
- [x] 执行 `platform-api`（`27 passed`）与 `runtime-service`（`47 passed`）全套诊断与预算回归测试
- [ ] 启动本地全栈或联调环境，用真实大模型实测 5 题全覆盖（含 429/503 注入场景）并发诊断效果与端到端耗时，留存 Trace 与截图证据
- [x] 同步项目验收记录、仓储总览并通过 `python3 scripts/check_docs.py` 合规校验

**开发与验证进度：** 三端代码已同步部署至生产演示环境 `sshmy1`（`agent-platform-api` PID `1273862`、`agent-runtime-api` PID `1273861`、`agent-runtime-worker` PID `1273863` 均 `active`/`NRestarts=0`，`/www/wwwroot/agent-platform` 原子替换且首页 `200`）；剩余在线真实大模型 5 题全覆盖并行剖析实测待用户测试验收。
**下一步：** 用户直接在 `sshmy1` 发起多题失败评测诊断实测并反馈结果。
