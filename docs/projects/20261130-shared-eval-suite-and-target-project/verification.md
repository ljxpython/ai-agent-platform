# 验证记录

## 验收范围

1. **阶段验证（Phase）**：
   - `platform-api` 单元测试（覆盖共用评测集权限、双向 Run 可见性、跨项目网关解析、`check_readiness` 契约校验）。
   - `platform-web` 单元测试与 `vue-tsc` 类型检查（覆盖 `LaunchRunModal` 跨项目 Agent 联动与契约错误拦截、共用评测集交互）。
   - 文档路径校验 `python3 scripts/check_docs.py`。
2. **整体验收（Final）**：
   - 线上部署（执行 `alembic upgrade head`、检查线上 `RUNTIME_EVALUATION_EVIDENCE_ENABLED=1` 并重启服务、构建发布前端）与真实环境联调不在本次本地开发交付范围内，留待用户确认部署后验证。

## 阶段验证结果（2026-11-30）

- **后端评测与目标测试**：`cd apps/platform-api && uv run pytest -q tests/test_evaluation_studio.py tests/test_evaluation_targets.py` → **23 passed**（含新增 `test_shared_suite_visibility_and_bidirectional_runs`、`test_check_readiness_flags_unavailable_runtime_contract`）。
- **前端评测单测与类型检查**：`cd apps/platform-web && pnpm exec vitest run src/modules/evaluation/ && pnpm exec vue-tsc --noEmit` → **10 test files / 46 tests passed**，`vue-tsc` 退出码 **0**。
- **文档路径校验**：`python3 scripts/check_docs.py` → **Documentation checks passed.**。

## 线上部署与复核结果（2026-11-30，`sshmy1`）

- **诊断与修复**：确认 `agent-runtime-api` 原进程（`MAIN_PID=37216`）未加载 `RUNTIME_EVALUATION_EVIDENCE_ENABLED='1'`。
- **后端与迁移**：同步 6 个后端文件至 `sshmy1:/opt/ai-agent-platform/`，执行 `alembic upgrade head`（`20261128_0018 -> 20261130_0019`），重启 `agent-platform-api`、`agent-runtime-api`、`agent-runtime-worker`。
- **服务与契约读回**：三服务均为 `active`；`http://127.0.0.1:8123/ok` 返回 `{"ok":true}`，`http://127.0.0.1:2142/_system/probes/ready` 返回 `{"status":"ready","database_ready":true}`；`capabilities("__default", "17bc3aa1")` 返回 `available=True, schema=evaluation-runtime/v1`。
- **前端发布**：Mac 执行 `pnpm build`（`built in 26.39s`）后同步至 `sshmy1:/www/wwwroot/agent-platform/`，首页 `http://127.0.0.1/` 返回 `HTTP 200`。
- **跨项目 Readiness 403 修复**：修复 [`studio_router.py`](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py) 中 `_resolve_project_actor` 按需从数据库加载目标项目成员角色（并为 `platform_super_admin` 兜底目标项目 `project_admin` 角色），解决 `build_runtime_gateway_service` 因 `project_roles` 缺少 `target_project_id` 导致的 403；后端回归 `24 passed`，同步 `sshmy1` 重启 `agent-platform-api` 后，经 `bsk` 浏览器现场打开 `http://49.233.222.54/` 复测 `数星星` 评测集选择 `eval-isolation (884015da)` 点击「重新执行 Readiness Guard」，403 彻底消失，正常展示目标风险确认提示。
- **MLflow Trace 跳转空白页修复**：修复 [`RunEvidenceDetail.vue`](../../../apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue) 与 [`EvaluationExpertDrawer.vue`](../../../apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue) 中 `window.open("about:blank", "_blank", "noopener")` 因传 `"noopener"` 返回 `null` 导致无法回填 MLflow URL 的缺陷；前端全量评测单测 `10 files / 46 passed`、`pnpm build` 成功（`built in 25.52s`），已发布至 `sshmy1:/www/wwwroot/agent-platform/`（首页 `HTTP 200`）。
- **多轮动态仿真评分修复与 L3 标定/标尺闭环**：修复 [`deepeval_adapter.py`](../../../apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py) 多轮 `actual_output` 口径（`eval-runner` 单测 `24 passed`，已同步重启 `agent-eval-runner`）；补全 L3 人工标定增删改查（`PATCH/DELETE /studio/reviews/{review_id}`、`get_run_detail` 返回 `latest_review` / `reviews` / `few_shot_counts`，`platform-api` 回归 `25 passed`）与前端卡片徽章、回填修改、撤销标定及 L2 标尺计数可视化（`platform-web` 10 files / 46 passed，`pnpm build` 33.33s 发布至 `sshmy1`，首页 `HTTP 200`）。
