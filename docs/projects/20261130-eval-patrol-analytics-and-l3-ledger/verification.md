# 验证记录

## 阶段与线上验证结果（2026-11-30）

- **后端测试**：`cd apps/platform-api && uv run pytest -q tests/test_evaluation_studio.py tests/test_evaluation_targets.py` → **26 passed**（含 `test_list_human_reviews_and_suite_few_shots_ledger`）。
- **后端部署**：同步 `studio_schemas.py`、`studio_service.py`、`studio_router.py` 至 `sshmy1`，重启 `agent-platform-api` 后 `http://127.0.0.1:2142/_system/probes/ready` 返回 `{"status":"ready","database_ready":true}`。
- **前端测试与构建**：`vitest run src/modules/evaluation/` **10 test files / 46 passed**（含 `PatrolSchedulesPanel` 内联详情页、门禁结论、指标分析与列表返回测试），`vue-tsc --noEmit && vite build` 0 错误通过（`built in 28.89s`）。
- **前端发布**：同步至 `sshmy1:/www/wwwroot/agent-platform/`，首页 `http://127.0.0.1/` 返回 `HTTP 200`。
- **最近结果跳转与巡检内联详情改造**：修复 `openRun` 与 `RunResultsPanel` 展开/过滤/滚动定位，并将巡检门禁判定、原因解析、5 维分析指标、ECharts 多维走势图与巡检批次列表收敛至 `PatrolSchedulesPanel` 内联详情页，外层配置列表仅保留干净的调度配置与执行次数。
- **文档路径校验**：`python3 scripts/check_docs.py` → **Documentation checks passed.**。
