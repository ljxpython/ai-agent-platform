# 跨服务契约经验库

> 适用范围：Platform API、Runtime Service 与 GraphHarbor 之间的 HTTP 契约、Delegation、授权隔离和跨服务测试。
> AI 读取时机：开始处理跨服务契约或 Delegation 改动前按需读取。

---

## [坑] Delegation operation 测试依赖固定数量或索引

- **场景：** 新增或调整 Delegation `scope.operation` 枚举时
- **错误：** 用固定枚举数量、列表索引或连续切片推断测试边界；新增合法 operation 后，旧测试误报或把 operation 分类错位
- **正确：** 按 operation 名称集合和资源白名单断言；新增 operation 同时补充专属隔离测试，避免测试结构依赖枚举顺序
- **日期：** 2026-10-06

---

## [坑] 旧服务忽略条件字段会把 CAS 降为无条件写

- **场景：** 跨版本扩展 metadata 条件更新，旧服务可能接受请求但忽略未知字段。
- **错误：** 给普通 PATCH 增加条件字段就认定原子保护生效，或在新接口不可用时退回普通 PATCH。
- **正确：** 条件更新使用独立 URI，旧服务明确返回 404/405；比较、授权过滤和写入在同一数据库操作中完成，并验证并发与旧版本拒绝。
- **日期：** 2026-10-09；F07 收尾经验，用户已批准沉淀。

---

## [坑] 后台资料采集复用过期委托且历史大页重复膨胀

- **场景：** 长会话异步转换超过初始短时委托有效期，历史checkpoint各自携带累计消息和状态。
- **错误：** 只把HTTP交付改为202，却继续复用请求起点的委托；一次读取100个完整checkpoint导致慢响应或大body超时。202只是接收任务，不是资料交付成功。
- **正确：** 每次读取先核对当前会话权限并通过已有用途机制签发短时委托；缩小单页、保留总采集上限、冻结截止点和不完整标记。测试过期凭据、跨页顺序、边界截断，并用同一真实长来源复验。
- **日期：** 2026-11-20；Task14用户已批准沉淀。

## [坑] 来源容量、模型预算与历史完成状态混为一谈

- **场景：** 完整会话包含工具消息、执行清单及多次审批恢复。
- **错误：** 用手填文本上限拒绝服务端完整snapshot，或裁剪来源后误称完整；把每条Run都success作为会话完成标准，未考虑正常审批interrupted历史和倒序返回。
- **正确：** 分别约束手填、来源、签名接收及模型可见预算，保留原文hash及不完整标记。历史终态同时核对可信时间和全部状态，未决、error/cancelled或时间不明保持失败；完整来源不等于文件初态可恢复。 终态修复生效与裁判请求成功分别验证；超时／未知用量不能当低分或通过。发生OOM或隧道失联时重新核对实际内存、服务身份及健康，不以ping或旧PID替代当前状态。
- **日期：** 2026-11-20。证据见通用出题治理项目Task14；用户已批准知识沉淀。

---

## [坑] 历史接口忽略筛选参数与租户别名差异需分页复核并对齐

- **场景：** `platform-api` 平台助手读取目标 Run 的持久化 checkpoint 状态及 Runtime 诊断追踪数据。
- **错误：** 假定上游 `POST /threads/{thread_id}/history` 的 `metadata={"run_id": ...}` 过滤生效而只取 `limit=1`，一旦有后续 Run 写入即误判 `run_mismatch`；且默认租户在鉴权域传 `TenantRecord.id`（UUID）而运行时实际以 `tenant_id="__default"` 落库，导致运行诊断全部查不到。
- **正确：** 读取 checkpoint 采取先探最新 1 条、未命中再带 `before` 游标向后有界分页匹配目标 `run_id`（附游标去重防死循环）；默认租户（`slug == "__default"`）向 Runtime 统一传递 `tenant_id="__default"` 保持跨服务契约一致。
- **日期：** 2026-11-25；用户批准沉淀，证据见[平台助手接入 MLflow 追踪诊断专项](../projects/20261125-platform-assistant-mlflow-diagnostics/verification.md)。

---

## [坑] HITL 中断下 `/state` 与 `/threads` 数据分裂且 SSE 使用 `input.requested`

- **场景：** 使用 LangGraph `HumanInTheLoopMiddleware`（如 `eval_copilot` / 专家抽屉）触发人工审批中断并通过 `/respond` 恢复。
- **错误：** 仅在 SSE 消费 `values.__interrupt__` / `updates.__interrupt__`（`updates` 中为字符串化 `Interrupt(...)`），且在控制面 `_interrupt_ids` / `interrupt_entries` 中因 `state["interrupts"] == []` 提前返回空集合而未合并 `threads.interrupts`，导致前端不弹审批卡或提交审批时误报 `409 Interrupt is no longer active`。
- **正确：** 前端同时监听 `input.requested` / `input` / `lifecycle.interrupts` 帧并在流结束后通过 `/state`（合并 `threads.interrupts`）兜底同步；控制面 `input.respond` 与状态校验对 `interrupts` 空容器不提前截断，统一合并 `tasks[].interrupts` 与 `GET /threads/{id}` 返回的 `thread["interrupts"]`。
- **日期：** 2026-11-28；用户批准沉淀，证据见[专题 07](../projects/20261128-independent-eval-platform/07-eval-copilot-skills-and-authoring-agent.md)。

---

## [坑] 内部 HMAC 桥路由误用浏览器向 `get_runtime_gateway_service` 依赖

- **场景：** 控制面 `/api/evaluation/internal/*` 路由供 `runtime-service` 通过 HMAC 签名内部回调。
- **错误：** 在内部路由函数签名注入 `Depends(get_runtime_gateway_service)`，其内部强制调用 `_require_project_id(request)` 读取浏览器请求头 `x-project-id`，导致内部回调稳定报 `HTTP 400`。
- **正确：** 内部 HMAC 路由不得使用要求前端请求头的 FastAPI 依赖，应从校验后的 JSON payload 解析 `project_id` 与 `actor_id`，显式调用 `load_user_actor(...)` 与 `build_runtime_gateway_service(request, actor, target_project_id)` 构造网关。
- **日期：** 2026-11-28；用户批准沉淀，证据见[专题 07](../projects/20261128-independent-eval-platform/07-eval-copilot-skills-and-authoring-agent.md)。

---

## [坑] `eval_*` 字符串 UUID 与 `Uuid` 主键混查及 `eval-runner` 精简测试表兼容

- **场景：** `eval_patrol_schedules`（`String(64)` 外键）关联查询 `AgentRecord`（`Uuid(as_uuid=True)`），以及 `eval-runner/worker.py` 读取 `eval_runs` 新增列（如 `patrol_schedule_id`）。
- **错误：** 直接用字符串 `id` 过滤 `Uuid` 列触发 `'str' object has no attribute 'hex'`；`worker.py` 硬编码查询新增列导致只建了精简 SQLite 表的旧单测 `no such column` 报错。
- **正确：** 查询 `Uuid` 模型列前显式转换为 `UUID(...)`；`worker.py` 对扩展列先用 `inspect(engine).get_columns(...)` 探查后再拼接查询，兼顾生产迁移与轻量化夹具测试。
- **日期：** 2026-11-28；用户批准沉淀，证据见[专题 10](../projects/20261128-independent-eval-platform/10-scheduled-patrol-and-alerting.md)。

---

## [坑] 日志白名单字段正则不得与通用标识正则 `or` 并列

- **场景：** 扩展平台助手结构化日志 `SAFE_FIELDS`（如允许带空格短描述 `safe_error_summary`）时，在同一列表推导式里做字段级安全过滤。
- **错误：** 将特定字段规则 `(key == "safe_error_summary" and ...)` 与通用标识规则 `or re.fullmatch(...)` 并列，导致含敏感前缀且不含空格的恶意串（如 `https://...`）在左侧校验失败后短路命中右侧通用正则被误放行。
- **正确：** 按字段名编写互斥分支守卫函数（`if key == ...: return ...` 后再走默认标识校验），绝不用 `or` 拼接不同安全域的字段规则。
- **日期：** 2026-11-29；用户批准沉淀，证据见[平台助手工业级改造](../projects/20261129-platform-assistant-industrial-upgrade/verification.md)。

---

## [坑] 清除跨端图名硬编码后网关单测需同步 Mock `_assert_runtime_options_allowed`

- **场景：** 执行 2B 根治移除 `platform-api` 中 `RESILIENT_GRAPH_IDS` / `PLAN_GRAPHS` / 队列集合 / `sync` 集合并改为动态读取 `get_graph_capabilities` 后，为 `RuntimeGatewayService.launch_runtime_run` 编写纯内存单元回归测试。
- **错误：** 未往内存数据库种表配置项目启用的模型时，仅 Mock `_assert_runtime_target_allowed` 会继续进入 `_assert_runtime_options_allowed` 与 `_sign_runtime_model_reference` 检查，触发 `ForbiddenError: Model is not enabled for this project`。
- **正确：** 非 DB 集成的能力网关单测中需同步 Mock `service._assert_runtime_options_allowed = Mock()`，并在不测试模型重签路径的用例中将 `_project_default_model_id` 设为 `None`（留空 `context.model_id`）或显式注入已完成项目授权的测试模型记录。
- **日期：** 2026-12-20；用户批准沉淀，证据见[混合工作流专题 01](../projects/20261220-enterprise-workflow-hybrid/01-capability-driven-registry-and-drift-fix.md)。
