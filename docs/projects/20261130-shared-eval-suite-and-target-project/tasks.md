# 任务清单

### Task 1：数据库模型与 Alembic 迁移（EvalSuite.visibility）

用户希望从 `test` 会话创建的评测集可以设为共用，默认保持项目私有。

**状态：** 已完成（done）。
**完成标准：** `eval_suites` 表与 ORM 模型支持 `visibility`（默认 `"project"`），迁移可正反向执行。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/models.py`、`apps/platform-api/migrations/versions/20261130_0019_eval_suite_visibility.py`

- [x] `EvalSuite` 模型新增 `visibility` 字段（默认 `"project"`）
- [x] 新增 Alembic 迁移 `20261130_0019_eval_suite_visibility.py`

**开发与验证进度：** 已完成模型与迁移脚本编写，SQLite 测试库自动建表与字段读写通过验证。
**下一步：** 部署至线上时需执行 `alembic upgrade head`。

---

### Task 2：后端共用评测集读写权限、双向 Run 可见性与跨项目网关修复

用户在任意有权限的项目工作台都应能看到同租户共用评测集并选择任意目标项目评测，且 `admin`/超管跨项目执行不应再因网关或 `owner_project_id` 硬过滤被阻断，同时 `check_readiness` 提前拦截缺少评测契约的环境问题。

**状态：** 已完成（done）。
**完成标准：** 共用评测集跨项目只读可执行、`EvalRun` 在发起项目与目标项目均可见、`check_readiness` 提前校验契约并切换目标网关，新增/回归单测通过。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_schemas.py`、`studio_service.py`、`studio_router.py`、`targets.py`、`apps/platform-api/tests/test_evaluation_studio.py`、`test_evaluation_targets.py`

- [x] `SuiteCreate` / `SuiteUpdate` 与 `PATCH /studio/suites/{suite_id}` 支持 `visibility`
- [x] `list_suites` / `get_suite_detail` / `import_cases_from_suite` / `create_run_record` 支持同租户 `shared` 评测集，写操作保持归属项目限制
- [x] `list_runs` / 详情 / 对比 / 控制 / 日志支持 `owner_project_id` 与 `target_project_id` 双向可见
- [x] `targets.check_readiness` 补全 Runtime 契约可用性校验；`studio_router` 统一使用 `_resolve_project_gateway`
- [x] 补齐后端单元测试与回归测试（`23 passed`）

**开发与验证进度：** 已完成全部后端实现，并通过 `pytest -q tests/test_evaluation_studio.py tests/test_evaluation_targets.py`（23 passed）。
**下一步：** 随线上部署一起生效。

---

### Task 3：前端共用开关、只读态保护与目标项目联动修复

用户需要在前端查看并切换评测集共用状态，并在切换目标隔离执行项目时自动刷新有效 Agent/Model，不再出现旧项目 `agentId` 残留报错或遗漏契约告警。

**状态：** 已完成（done）。
**完成标准：** 前端支持切换共用状态、区分只读共用评测集操作权限、切换 Target Project 自动重置 Agent 并展示契约告警；相关 Vitest 单测与类型检查通过。
**涉及位置：** `apps/platform-web/src/services/evaluation/studio.ts`、`apps/platform-web/src/modules/evaluation/composables/useEvaluationStudio.ts`、`EvaluationStudioPage.vue`、`components/LaunchRunModal.vue`、`components/DatasetPanoramaPanel.vue`、`components/CaseEditorPanel.vue`、`components/SelectiveEvaluation.spec.ts`

- [x] 更新类型定义与 `updateSuite` API 调用
- [x] `DatasetPanoramaPanel.vue` / `CaseEditorPanel.vue` 展示共用状态徽章与切换按钮，并对非当前项目评测集保护写操作
- [x] `EvaluationStudioPage.vue` & `LaunchRunModal.vue` 修复切换 `targetProjectId` 时的 `agentOptions` 同步与契约错误展示
- [x] 补充/运行前端 Vitest 单测（10 files / 46 passed）与 `vue-tsc --noEmit`（0 错误）

**开发与验证进度：** 已完成前端实现、单测与类型检查全绿。
**下一步：** 等待线上部署与真实环境联调确认。
