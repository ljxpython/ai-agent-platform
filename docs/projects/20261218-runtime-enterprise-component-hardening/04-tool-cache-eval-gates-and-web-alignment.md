# 专题 04：只读工具缓存、Eval 成本门禁与前端巡检适配

> **当前状态：** 已完成（done — 专题 04 跨端实现与各端单测、`vue-tsc --noEmit`、`vite build` 全部通过；真机全栈定时巡检实跑及五图联调归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)）。
> **关联决策：** [20261218-agent-latency-cost-and-caching-audit.md](../../decisions/20261218-agent-latency-cost-and-caching-audit.md)
> **跨服务规范核对：** 新增 `PatrolGateConfig` 字段须保持向后兼容（新字段均设默认值 `None` / `0.50`），不破坏历史巡检调度记录反序列化。

---

## 1. 业务背景与要解决的问题

1. **多轮调研与并发子智能体的重复只读 I/O**：主助手与并发子智能体（`DelegationConcurrencyMiddleware`）常对同一文档、知识库 Query 或外部链接重复调用只读工具，缺少带严格租户隔离的短 TTL 缓存层。
2. **评测门禁缺少成本维度防护**：`eval-runner` 已在 `concurrent_runner.py` 与 `metrics_summary.py` 算出 `total_cost_usd` 与单题 `agent_cost_usd` / `judge_cost_usd`，且 `patrol.py` 已有 `ttft_spike_ratio` 相对延迟飙升告警；但 `GateLimits` 与巡检逻辑尚未接入成本上限和 `max_cost_spike_ratio`，无法拦截“靠疯狂多轮重试换取通过率”的隐性成本退化。
3. **控制面与前端定时巡检需同步适配**：`platform-api`（`PatrolGateConfig`）与 `platform-web`（`PatrolScheduleModal.vue`、`studio.ts` 及巡检结果展示）已承载 `min_tsr`、`min_l1_pass_rate`、`max_loop_rate`、`max_p95_ttft_ms`、`ttft_spike_ratio`；若后端新增成本门禁，控制面 Schema 与前端配置弹窗/异常原因展示应一并完整对齐，避免前后端字段脱节。

---

## 2. 技术方案设计

### 2.1 `ReadOnlyToolCacheMiddleware`（`runtime-service`）

在 `middlewares/tool_cache.py` 实现独立可插拔中间件（在 `awrap_tool_call` 执行）：
1. **严格白名单**：仅对显式声明的只读幂等工具启用（如知识库检索、`fetch_page`、`github_query`、`arxiv_search`）；任何写工具、状态变更工具或实时监控工具禁止入表。
2. **租户/项目强制隔离 Cache Key**：
   - 从受信运行时委托上下文读取 `tenant_id` 与 `project_id`（绝不信任模型入参），计算 `sha256(f"{tenant_id}:{project_id}:{tool_name}:{canonical_json(args)}")`（可选拼接 `run_id` 实现单 Run 作用域）。
3. **短 TTL 与“成功才写”**：
   - 命中未过期条目返回拷贝后的 `ToolMessage`，并记录诊断字段 `tool_cache_hit=True`；
   - 仅 `status == "success"` 时写入缓存，报错/超时绝不写入。
4. **与 `LoopDetectionMiddleware` 的配合**：缓存命中不影响 `LoopDetectionMiddleware` 对消息历史重复调用次数的统计——若模型连续 5 轮原地问同一只读问题，依然会被刹车拦停。

### 2.2 `eval-runner` `GateLimits` 与 `patrol.py` 成本门禁

1. **汇总指标拆分（`metrics_summary.py`）**：
   - 在现有 `total_cost_usd` 基础上，补充输出 `agent_total_cost_usd` 与 `avg_agent_cost_usd`（按非 `infra_error` 的有效执行题数计算均摊），避免更换裁判模型或增减题数干扰被测 Agent 成本判断。
2. **`GateLimits` 绝对上限（默认 `None`，不强迫拍脑袋）**：
   - 在 `eval_runner/domain/contracts.py` 的 `GateLimits` 增加：
     - `max_total_cost_usd: float | None = Field(default=None, gt=0)`
     - `max_avg_agent_cost_usd: float | None = Field(default=None, gt=0)`
   - 在 `eval_runner/engine/gates.py` 的 `evaluate_gate()` 按非空字段校验超限并输出 `total_cost_usd:...` / `avg_agent_cost_usd:...`。
3. **相对基线飙升门禁 `max_cost_spike_ratio`（对齐 `ttft_spike_ratio`）**：
   - 在 `eval_runner/engine/patrol.py` 的 `evaluate_patrol_outcome()` 对照 `ttft_spike_ratio` 模式新增 `max_cost_spike_ratio`（建议默认 `0.50`，即较基线有效单题 Agent 均摊成本上涨 ≥ 50% 判为 `degraded`，记录 `cost_spike:{base}->{cur}`）；同步补齐 `patrol.py` 与 `cli.py` 对 `GateLimits` 的透传。

### 2.3 控制面与前端巡检 UI 适配（`platform-api` + `platform-web`）

1. **`platform-api` Schema 与透传兼容**：
   - 在 `modules/evaluation/studio_schemas.py` 的 `PatrolGateConfig` 新增可选字段：`max_avg_agent_cost_usd: float | None = Field(default=None, gt=0, le=1000)`、`max_cost_spike_ratio: float = Field(default=0.50, ge=0.0, le=10.0)`（兼容历史无此字段的已保存配置）。
   - 核对 `patrol_service.py` / 巡检执行派发链路将该配置完整送达 `eval-runner`。
2. **`platform-web` 定时巡检弹窗与结果呈现**：
   - 更新 `src/services/evaluation/studio.ts` 的 `PatrolGateConfigPayload` 类型定义；
   - 在 `PatrolScheduleModal.vue` 的门禁配置网格中新增「单题均摊 Agent 成本上限 ($，留空不限)」与「相对上次成本飙升触发退化 (%)」输入项（编辑已有巡检任务时自动回显历史值或默认值 `50%`）；
   - 核对巡检列表/告警详情中对 `cost_spike:` / `avg_agent_cost_usd:` 原因文案的可读展示与单测覆盖。

---

## 3. 任务清单

### Task 4.1：实现 `ReadOnlyToolCacheMiddleware`（租户隔离只读工具缓存）
**状态：** 已完成（done — 默认 `60s` TTL + 进程内 256 条 LRU + 单 Run 作用域，严禁写工具入表，报错/异常不缓存）。
**完成标准：** 严格隔离 `tenant_id + project_id`；报错不缓存、写工具拒缓存；并发子智能体重复检索可命中并输出 `tool_cache_hit`。
**涉及位置：** `apps/runtime-service/src/runtime_service/middlewares/tool_cache.py`（新增）、`apps/runtime-service/src/runtime_service/middlewares/__init__.py`、`apps/runtime-service/src/runtime_service/services/{dearflow_agent,eval_copilot,eval_diagnosis}/agent.py`、`apps/runtime-service/tests/middlewares/test_tool_cache.py`（新增）。
- [x] 实现 `InMemoryToolCacheStore` 与 `ReadOnlyToolCacheMiddleware`（含 SHA-256 隔离 Key、深拷贝结果重写当前 `tool_call_id`、TTL 过期清理与写工具黑名单）
- [x] 在 `dearflow_agent`（主图与并发 `researcher` 共享单 Run Store）、`eval_copilot` 与 `eval_diagnosis` 挂载并补充跨租户隔离、错误不缓存、写工具拒缓存及与 `LoopDetectionMiddleware` 共存熔断单测

### Task 4.2：落地 `eval-runner` 成本汇总、绝对上限与 `max_cost_spike_ratio` 门禁
**状态：** 已完成（done — `max_total_cost_usd` / `max_avg_agent_cost_usd` 默认 `None`，`max_cost_spike_ratio` 默认 `0.50`）。
**完成标准：** `metrics_summary.py` 准确拆分 `avg_agent_cost_usd`；`GateLimits` 与 `evaluate_gate`、`evaluate_patrol_outcome` 支持绝对上限与相对基线飙升判定。
**涉及位置：** `apps/eval-runner/src/eval_runner/domain/{contracts,metrics_summary}.py`、`apps/eval-runner/src/eval_runner/engine/{gates,patrol}.py`、`apps/eval-runner/src/eval_runner/cli.py`、`apps/eval-runner/tests/test_eval_runner.py`。
- [x] 扩展 `metrics_summary.py`（输出 `agent_total_cost_usd`、`judge_total_cost_usd`、`avg_agent_cost_usd`）与 `GateLimits`、`gates.py`、`patrol.py`、`cli.py`
- [x] 补充“零基础设施空跑不拉低均摊”、“成本暴涨 ≥ 50% 触发 `degraded`”、“更换裁判模型不误杀 Agent 成本”与绝对成本上限门禁失败单测

### Task 4.3：`platform-api` 与 `platform-web` 巡检成本门禁配置与展示适配
**状态：** 已完成（done）。
**完成标准：** `PatrolGateConfig` 前后端契约对齐并向后兼容旧记录；`PatrolScheduleModal.vue` 支持新建/编辑/回显成本门禁字段，`vue-tsc`、`vite build` 与 Vitest 通过。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`、`apps/platform-api/tests/test_evaluation_studio.py`、`apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/components/{PatrolScheduleModal.vue,PatrolSchedulesPanel.vue,PatrolSchedules.spec.ts}`。
- [x] 扩展 `platform-api` `PatrolGateConfig`（`max_total_cost_usd`、`max_avg_agent_cost_usd`、`max_cost_spike_ratio`）并验证兼容旧巡检创建及 `PATCH` 更新回显
- [x] 在 `platform-web` 更新 `studio.ts`、`PatrolScheduleModal.vue`、`PatrolSchedulesPanel.vue`（格式化 `cost_spike:` / `avg_agent_cost_usd:` / `total_cost_usd:` 提示与门禁摘要栏）
- [x] 跑通 `platform-api` 巡检单测及 `platform-web` `PatrolSchedules.spec.ts`、`vue-tsc --noEmit`、`vite build`

---

## 4. 阶段验证要求（Phase 4 Verification）

- `apps/runtime-service/.venv/bin/pytest -q "apps/runtime-service/tests/middlewares/test_tool_cache.py" "apps/runtime-service/tests/test_architecture_boundaries.py"`：`7 passed`
- `apps/runtime-service/.venv/bin/pytest -q "apps/runtime-service/tests/middlewares" "apps/runtime-service/tests/test_architecture_boundaries.py" "apps/runtime-service/tests/services/dearflow_agent/test_agent.py" "apps/runtime-service/tests/services/eval_diagnosis" "apps/runtime-service/tests/services/test_eval_experts.py"`：`449 passed`
- `apps/eval-runner/.venv/bin/pytest -q "apps/eval-runner/tests"`：`34 passed`
- `uv --directory "apps/platform-api" run python -m pytest -q "tests/test_evaluation_studio.py" -k "patrol"`：`2 passed, 23 deselected`
- `pnpm --dir "apps/platform-web" exec vitest run "src/modules/evaluation/components/PatrolSchedules.spec.ts"`：`4 passed`（注：全量跑 `src/modules/evaluation/` 时其余 10 个文件 `64 passed`，`EvaluationStudioPage.spec.ts` 存在主分支既有 `vue-router` mock 缺少 `createRouter` 导出的收集错误）
- `pnpm --dir "apps/platform-web" exec vue-tsc --noEmit && pnpm --dir "apps/platform-web" exec vite build`：退出码 `0`（`built in 31.42s`）
- **未覆盖边界**：真实多服务拉起定时巡检并向真实通知渠道推送成本飙升告警归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)。
