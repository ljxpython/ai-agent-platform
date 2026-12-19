# 专题 04：横向扩展域 `document` 与 `data`（Phase 2）

> **当前状态：** 已完成（done · 2/2 已完成）
> **所属阶段：** Phase 2（横向扩展验证）
> **验收归属：** 阶段验证已在当前仓库验证新增 2 域（`document`、`data`）及 8 域协同闭环（`77 passed`），并实证编排调度核心文件零改动；三服务真机联合验收归入 [专题 05](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与模块目标

本专题的核心工程价值不仅是补齐 8 个垂直办公域的最后两块拼图——**`document`（文档域）**与**`data`（数据域）**，更是用代码实证整套架构的**“横向扩展解耦性”**：

- 新增垂直域时，**严禁修改** `router.py`（路由内核）、`planner.py`（DAG 生成内核）、`dag_executor.py`（拓扑执行器）与 `critic.py`（校验内核）的通用调度逻辑；
- 仅通过向 `domains/` 注册新域 Spec、工具与 L0 锚点，即可让主控无缝把“项目工时/预算数据”和“多版本文档对比/落盘”纳入 8 域 DAG 并发编排。

---

## 2. 详细模块与数据设计

### 2.1 Mock SQLite 增量表结构（`mock_store/`）

在专题 03 基础上扩展两张隔离表及种子数据：
1. `office_docs(doc_id, project_id, title, version, format, content_md, author_emp_id, updated_at)`：预置 Q4 支付项目 `v1`（上周计划）与 `v2`（本周草稿），支撑真实版本 Diff。
2. `business_metrics(metric_id, project_id, department, period, budget_total, budget_spent, planned_hours, actual_hours, delayed_task_count)`：预置研发部与 Q4 项目的真实工时、预算消耗率与延期指标。

### 2.2 `document` 与 `data` 工具契约

1. **`document`（`domains/document.py`）**：
   - `read_office_doc(doc_id: str | None = None, project_id: str | None = None, version: int | None = None)` [只读]：读取已有文档内容与版本元数据（大文本受输出截断保护）。
   - `diff_office_docs(doc_id_a: str, doc_id_b: str)` [只读]：确定性计算两版本结构化行级差异摘要（`difflib.unified_diff` + 变更统计）。
   - `export_office_doc(project_id: str, title: str, content_md: str, author_emp_id: str)` [写 · HITL]：经审批后生成新版本号正式文档写入 `office_docs`（带幂等防重）。
2. **`data`（`domains/data.py`）**：
   - `query_business_metrics(project_id: str | None = None, department: str | None = None, period: str | None = None)` [只读]：聚合查询预算消耗率、工时偏差与延期数量，返回紧凑统计 JSON 与 Markdown 表格数据。

---

## 3. 任务清单

### Task 4.1：实现 `document` 与 `data` 扩展表、工具与域注册

完成 `office_docs` / `business_metrics` 种子表及两域工具实现，将只读工具同步登记至 `capabilities.py` 与 `ReadOnlyToolCacheMiddleware` 白名单。

**状态：** 已完成（done）。
**完成标准：** 两域工具输入输出校验、版本 Diff 计算与幂等写文档落库均通过单元测试；`capabilities.py` 工具目录完整对齐 8 域。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/enterprise_office/mock_store/{db.py,seed.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/domains/{document.py,data.py,__init__.py}`
- `apps/runtime-service/src/runtime_service/services/enterprise_office/capabilities.py`
- `apps/runtime-service/tests/services/enterprise_office/test_domains_phase2.py`

- [x] 扩展 `mock_store` 写入 `office_docs`（含 W49 v1 / W50 v2 种子文档）与 `business_metrics` 表（含预算与工时指标）及 `SEED_VERSION = "v2"` 种子数据
- [x] 实现 `document`（`read_office_doc` / `diff_office_docs` / `export_office_doc`）与 `data`（`query_business_metrics`）域模块并注册至 `domains/__init__.py`
- [x] 补齐两域单元测试与 `capabilities` 8 域全量对等校验（`test_domains_phase2.py`）

**开发与验证进度：** 已实施并通过验证。`export_office_doc` 支持项目内递增版本号与 SQLite `(thread_id, idempotency_key)` 幂等防重；`query_business_metrics` 自动计算预算消耗率、工时偏差与紧凑 Markdown 表格；8 域全量本地工具与 `capabilities.py` 100% 匹配。
**下一步：** 已归档收口。

---

### Task 4.2：验证 8 域全覆盖协同与“零修改调度内核”约束

编写面向 8 域的集成回归测试（例如“读取 Q4 会议纪要 + 台账 + 预算工时数据 + 制度规则，对比上周计划文档版本差异，并审批导出本周正式项目周报与发信”），并通过代码变更范围核对验证核心调度器零修改。

**状态：** 已完成（done）。
**完成标准：** 8 域全部可被 L0/L1/L2 路由识别与正确派发；确认 `router.py` / `planner.py` / `dag_executor.py` / `critic.py` 在本专题未发生逻辑耦合修改。
**涉及位置：**
- `apps/runtime-service/tests/services/enterprise_office/test_agent_phase2_8domains.py`

- [x] 编写 8 域全覆盖路由（`document` 与 `data` L0 直接命中）与跨域（波次并发读 + Critic 冲突发现 + HITL `edit` 修改周报正文并批准导出 v3 + 发信）集成测试
- [x] 运行 `enterprise_office` 全套及 `runtime-service` 架构边界回归测试，并复核调度核心代码未被修改

**开发与验证进度：** 已实施并通过验证（`test_agent_phase2_8domains.py` 全绿；`router.py` / `planner.py` / `dag_executor.py` / `critic.py` / `workflow.py` 零改动扩展成功）。
**下一步：** 专题 01–04 代码与阶段测试全部完成，准备进入 [专题 05](05-final-acceptance-and-rollout.md) 跨服务真机联调（需要 `LightRAG` 外部仓修复发版 + 隔离全栈 + 真模型与浏览器）。

---

## 4. 阶段验证记录（Phase Verification）

### Phase 2（专题 04）定向自动化回归（2026-12-19）

**执行命令：**
```bash
apps/runtime-service/.venv/bin/pytest -q apps/runtime-service/tests/services/enterprise_office apps/runtime-service/tests/test_r0_baseline.py apps/runtime-service/tests/test_architecture_boundaries.py apps/runtime-service/tests/tools/test_knowledge_result.py
```

**观测结果：** `77 passed, 6 warnings in 9.69s`（exit code 0，无跳过、无放宽断言）。

**覆盖范围与边界：**
- **已验证：**
  - `test_domains_phase2.py`（3 项）：8 域注册表与 `capabilities.py` 全集合精确一致、`read_office_doc` / `diff_office_docs` / 递增版本号 `export_office_doc` 幂等防重、`query_business_metrics` 指标聚合与 Markdown 表格输出。
  - `test_agent_phase2_8domains.py`（2 项）：新增 `document`/`data` 域零改 `router.py` 直达 L0、8 域全并发取证 + Critic 冲突检验 + HITL `edit` 修改正文与 `approve` 发信 + 二次查询读回 `v3` 周报。
  - Phase 0 / Phase 1 全部测试、R0 基线、AST 架构边界与知识 MCP 裁剪回归同步通过。
- **未覆盖（留待专题 05 Final 验收）：**
  - 本轮依然使用确定性假模型、内存工具缓存与 LightRAG MCP 返回桩；真实 `LightRAG` 外部仓修改发布、独立本地 `/v1/embeddings` 服务、6 份制度上传建图及 `platform-web` 浏览器 HITL/Trace 真机实测归入 [专题 05](05-final-acceptance-and-rollout.md)。
