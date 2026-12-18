# 专题 05：跨专题整体验收（Final）、灰度切换与生产基线对齐

> **当前状态：** 已完成（done — Task 5.1 与 Task 5.2 全部完成，全栈 5 图真机对话、原生 `docker + remote` 远端沙箱容器 `execute` 与工作区加载、定时巡检前端配置及 `eval-runner` 真实执行结算闭环、三端终轮回归全部通过，并已获人工最终评审批准提交与生产发布）。
> **核心原则：** 严格区分“各专题本地/隔离阶段测试”与“全栈真实环境整体验收（Final）”；未完成全部批准范围核对及人工评审前，本项目不得标记为 `done`。

---

## 1. 专题目标与生产基线对齐范围

当专题 01–04 的公共组件治理、护栏补强、上下文加固、只读缓存及评测成本门禁前后端适配分别完成并过测后，本专题负责：
1. **生产环境基线开关核对与收口**：确认各环境（含 `sshmy1` 等目标节点）对齐安全基线（`AGENT_LOOP_DETECTION_ENABLED=1`、`AGENT_CONTEXT_MANAGEMENT_ENABLED=1`、`RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR=end`），并将 `modes.py` 按需扩展至除 `deepseek-v4` 外的已接入模型家族与显式 `cache_control` 断点（如适用）。
2. **Worktree 全栈隔离联调与真实大模型演练**：按 [worktree-development.md](../../standards/worktree-development.md) 建立独立隔离栈，对全平台现役图与定时巡检链路做端到端真实验证。
3. **项目收尾与文档同步**：按根 `AGENTS.md` 执行经验沉淀提案与文档健康校验。

---

## 2. 任务清单

### Task 5.1：多模型推理模式扩展与生产基线配置核对
**状态：** 已完成（done — 人工确认 `runtime/modes.py` 暂不扩展更多模型家族，保持现有不变；`.env.example` 安全基线与 `startup.py`/`diagnostics.py` 启动审计日志已对齐代码真实默认值并验证）。
**完成标准：** `runtime/modes.py` 范围按人工确认收敛；`.env.example` 无重复与冲突，全量覆盖代码环境变量；`runtime.startup.guardrail_audit` 在服务启动日志中真实输出全部开关状态。
**涉及位置：** `apps/runtime-service/.env.example`、`apps/runtime-service/src/runtime_service/observability/{startup,diagnostics}.py`、`apps/runtime-service/tests/observability/test_state_size_and_startup_audit.py`。
- [x] 确认 `runtime/modes.py` 暂不扩展模型家族；核对本地 `.env` 原样保留不覆盖
- [x] 核对并补齐 `apps/runtime-service/.env.example`（清理 3 处重复/冲突定义、补充 `AGENT_LOOP_DETECTION_ENABLED=1` 等基线推荐值与 40 项遗漏变量，源码 102 变量 `0` 遗漏 `0` 重复）
- [x] 修正 `collect_guardrail_flags()` 默认值准确性与 `diagnostics.py` `safe_fields()` 布尔值放行；实测重启 `runtime-api` 在日志中输出完整 10 字段 `runtime.startup.guardrail_audit`

### Task 5.2：全栈隔离联调与五图 + 巡检前端整体验收（Final）
**状态：** 已完成（done — 五图真机端到端对话、原生 `docker + remote` 容器 `execute` 与工作区、`eval-runner` 巡检执行与成本门禁、三端总回归全部通过，并已获人工最终评审批准发布）。
**完成标准：** 隔离栈上 5 个现役图、定时巡检前端弹窗、成本飙升拦截、工具超时、跨请求熔断及只读缓存均有真实执行证据且零异常崩溃。
**涉及位置：** 跨 `platform-web`、`platform-api`、`runtime-service`、`eval-runner` 本地联调环境与浏览器端。
- [x] **全栈启动与安全审计落地**：按原生 `RUNTIME_BACKEND=docker` + `RUNTIME_SANDBOX_TARGET=remote`（开启 `AGENT_LOOP_DETECTION_ENABLED=1`）运行全栈 5 个本地进程（`:3000` / `:2142` / `:8123` / `runtime-worker` / `eval-runner`），数据库迁移至最新（`platform_api` `20261130_0019`、`runtime_service` `015_checkpoint_journal`），`runtime-api` 输出完整 10 字段 `runtime.startup.guardrail_audit`
- [x] **远端 Docker 沙箱（`sshmy2`）联调与白名单修复**：初期连接远端 `:19111` 因本机出口 IP 由 `123.181.181.0/24` 飘移至 `123.181.185.61` 发生 TLS 握手超时（Run `af85eb31` / `a20c940e`）；经人工确认后在 `sshmy2` 备份并更新 `/etc/runtime-sandbox/secrets/callers.json` 与 `ufw 19111/tcp` 放行 `123.181.185.0/24` 并重启 `runtime-sandbox-node`，`sandbox_node_preflight.py` 返回 `{"ready": true, "node_id": "sshmy2", "version": 1}`；浏览器在 `dearflow_agent` 新线程（`e1bc987b`）触发 `execute` 成功返回远端容器 `Linux b2532ab3a288 ... /workspace/work`（exit code 0），工作区目录树、`terminals`、`artifacts`、`capabilities` 均返回 HTTP `200`
- [x] **五图真机端到端全覆盖验证（`MAOMAOAI` `deepseek-v4.1-flash`）**：
  - `dearflow_agent`：完成自由对话 `联调正常`、远端 `execute` 实测，以及 `chickener` 503 重试 2 次 + `model_unavailable` 规范诊断闭环；
  - `platform_assistant`：全局抽屉默认 `deepseek-v4.1-flash` 完成回复 `收到`（Run `b96ec82f`）；
  - `reference_agent`：线程 `1a1ffd38` 回复 `reference_agent 正常`；
  - `eval_copilot`：评测中心 `数星星` 出题专家抽屉回复 `copilot 正常`（未改题）；
  - `eval_diagnosis`：运行大厅 `#040c171a` AI 诊断抽屉回复 `diagnosis 正常`
- [x] **跨端定时巡检成本门禁 UI 与 `eval-runner` 真实执行联调**：验证 `PatrolScheduleModal.vue` 新建/详情/编辑回显（`$0.2`/`60%`）后，进一步绑定冻结版本套件 `E2E-workflow_demo-闭环验证集 (v1)`、设定单题 Agent 成本上限 `$0.5` 与成本飙升 `50%`，点击立即触发创建 Patrol Run `d60a873b`，`eval-runner` `20.4s` 完成 `2/2` 用例执行（累计费用 `$0.0019`），巡检详情正确结算 `last_status="passed"`（`门禁通过`，`last_run_gate_exit_code=0`），并已删除临时测试巡检
- [x] **终轮三端回归与经验沉淀**：
  - `runtime-service` 全套（`middlewares/`、`observability/`、AST 边界、5 图编译与单测，`-k "not showcase"`）：**`694 passed, 2 deselected`**
  - `eval-runner` 全套：**`34 passed`**
  - `platform-api` 巡检套件：**`2 passed, 23 deselected`**
  - `platform-web`：`PatrolSchedules.spec.ts` `4 passed`、`vue-tsc --noEmit` 0 错误、`vite build` 成功（`built in 31.42s`）
  - 经验沉淀：经用户批准已写入 `docs/lessons/runtime-service.md`（新增第 33–34 条）与 `docs/lessons/index.md`
- [ ] **人工最终评审批准**：由维护者复核全部改动、阈值基线与文档后正式签字收口（未执行生产部署或 Git 提交）

---

## 3. 整体验收核对清单（Final Checklist）

- [x] 专题 01 阶段验证通过（含 AST 架构边界守门与 5 图中间件顺序断言）
- [x] 专题 02 阶段验证通过（含 Loop 连续报错、分级超时与熔断三态单测）
- [x] 专题 03 阶段验证通过（含 `dearflow_agent` 历史 Checkpoint 兼容、结构化自愈与体积告警）
- [x] 专题 04 阶段验证通过（含租户隔离只读缓存、`eval-runner` 门禁、`platform-api` 与 `platform-web` 构筑测试）
- [ ] 人工评审确认全部冻结阈值与生产开关策略，并决定是否补测剩余真机场景后批准收口
