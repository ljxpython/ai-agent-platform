# 设计方案：共用评测集与跨项目目标执行

## 1. 数据模型与迁移

- `eval_suites` 表新增列 `visibility: VARCHAR(16) NOT NULL DEFAULT 'project'`（允许值 `project` | `shared`）。
- 迁移脚本：`apps/platform-api/migrations/versions/20261130_0019_eval_suite_visibility.py`（`down_revision = "20261128_0018"`），支持 `upgrade` / `downgrade` 及幂等检查。

## 2. 后端契约与权限模型

1. **评测集可见性与只读保护**：
   - `SuiteCreate` / `SuiteUpdate` 增加 `visibility: Literal["project", "shared"]`（创建默认 `project`）。
   - 新增 `PATCH /api/projects/{project_id}/evaluation/studio/suites/{suite_id}`（需要 `PROJECT_EVALUATION_MANAGE` 且评测集归属当前项目），允许切换 `visibility` 等基础属性。
   - `list_suites` 与 `get_suite_detail`：返回 `owner_project_id == pid` 的评测集，以及同租户（按 `ProjectRecord.tenant_id` 匹配）下 `visibility == "shared"` 的评测集；响应中返回 `visibility` 及 `can_manage`（`owner_project_id == pid`）。
   - 写操作（`upsert_case`、`delete_case`、`publish_version`、`archive_suite`、`import_cases`、`import_cases_from_suite` target）仍严格校验 `suite.owner_project_id == project_id`，保证共享评测集只能由原属项目维护。
   - `import_cases_from_suite` 的 `source_suite_id` 允许读取同租户 `shared` 评测集。
2. **评测运行记录（`EvalRun`）双向可见**：
   - `list_runs` 查询条件改为 `(EvalRun.owner_project_id == pid) | (EvalRun.target_project_id == pid)`。
   - `get_run_detail`、`list_run_cases`、`get_run_summary`、`compare_runs`、`control_run`、`get_run_logs` 均允许 `owner_project_id == pid` 或 `target_project_id == pid` 访问（删除 `delete_run` 仍限制为 `owner_project_id == pid`）。
   - 发起评测（`_prepare_and_create_eval_run` / `create_matrix_runs`）允许对同租户 `shared` 评测集发起运行，运行记录写入 `owner_project_id = 当前发起项目` 与 `target_project_id = 目标执行项目`。
3. **跨项目网关与 Readiness 契约校验**：
   - `targets.check_readiness` 补全 `runtime.get("schema") != "evaluation-runtime/v1"`、`runtime.get("available") is not True`、`STARTUP_MANIFEST["package_sha256"] == "unavailable"` 检查，返回 `ready=False`、明确 `contract_error` 及 `contract_warning` 文案，避免延迟到点击提交时才报 503。
   - `studio_router.py` 的 `check_readiness`、`create_matrix_runs`、`_prepare_and_create_eval_run` 统一通过 `_resolve_project_gateway(request, actor, target_project_id, gateway)` 获取目标项目网关（校验当前用户有目标项目角色或 `platform_super_admin`）。

## 3. 前端交互（`apps/platform-web`）

1. `DatasetPanoramaPanel.vue` / `CaseEditorPanel.vue`：
   - 展示评测集 `visibility` 徽章（`项目私有` / `租户共用`）与来源项目标签（非当前项目时显示 `来自 {owner_project_name}`）。
   - 对当前项目拥有的评测集提供「设为共用 / 设为私有」切换按钮；对跨项目共用评测集隐藏/禁用编辑、删题、冻结发布和归档按钮，保留「发起评测」与「查看详情」。
2. `EvaluationStudioPage.vue` & `LaunchRunModal.vue`：
   - 切换 `targetProjectId` 时，`loadTargetOptions` 先完成新项目的 Agent / Model 加载，再由 `LaunchRunModal` 自动匹配新项目有效 `agentId`（与 `modelId` / `judgeModelId`）并触发 `checkReadiness`，消除旧项目 `agentId` 残留导致的误报。
   - 当 `readiness.ready === false` 且存在 `contract_warning` 时展示明确的危险提示 Banner 并禁用提交按钮。
