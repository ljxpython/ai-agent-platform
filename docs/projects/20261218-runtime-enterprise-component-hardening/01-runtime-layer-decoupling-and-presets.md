# 专题 01：公共底座解耦、透明切片与静态依赖守门

> **当前状态：** 已完成（done — Task 1.1–1.3 实现、AST 架构守门与阶段回归验证已全部通过；兼容过渡 Shim 按计划保留；另如实记录 `test_tool_governance`、`showcase_demo` 与 `dearflow_agent` 既有子集在主干已存在的基线失败）。
> **验收归属：** 阶段验证可在本专题内独立完成；跨专题全栈联调归入 [05-final-acceptance-and-rollout.md](05-final-acceptance-and-rollout.md)。

---

## 1. 业务背景与要解决的问题

当前 `runtime-service` 虽已具备可插拔的中间件与公共模块，但存在三处架构债务，导致新 Agent 开发者容易接错、抄漏或引入耦合：

1. **反向寄生依赖**：`platform_assistant`、`eval_copilot`、`eval_diagnosis` 三个平级服务都在直接导入 `services/dearflow_agent/modes.py`；公共 `runtime/capabilities.py` 反向导入 `dearflow_agent/capabilities.py` 的 `graph_capabilities()`；`workspace/remote_backend.py` 与 `workspace/terminal.py` 硬编码判断 `graph == "dearflow_agent"` 来读取技能包路径与镜像配置。
2. **重复 Turn 注入逻辑**：公共 `middlewares/turn_context.py` 与 `dearflow_agent/middleware/dynamic_context.py` 各自实现了一套向最后一条真实用户消息前插帧的逻辑，分别使用 `runtime_turn_context` 与 `dearflow_context` 两种标记；通用的 `CurrentDateMiddleware` 仍留在 `dearflow_agent` 内。
3. **重复样板且缺静态防线**：5 个组合根都要手抄 10–18 个中间件配置，既易漏挂，又缺少防止日后再次写出跨 Service 互导或公共层倒挂 `services.*` 的自动化校验。

本专题**不改变任何 Agent 的运行时行为和中间件执行顺序**，也不引入违反 [runtime-service-development-standard.md](../../../apps/runtime-service/docs/standards/runtime-service-development-standard.md) 的黑盒 `AgentBuilder`，只做“归位 + 切片 + 守门”。

---

## 2. 技术方案与零破坏边界

### 2.1 公共模块归位与兼容 Shim 过渡

1. **运行模式与推理档位上提**：
   - 新增 `runtime/modes.py`，承接 `ModeName`、`AgentMode`、`MODES`、`resolve_mode`、`apply_reasoning`。
   - `services/dearflow_agent/modes.py` 保留一行 re-export shim，避免存量测试或外部脚本导入失效；`platform_assistant`、`eval_copilot`、`eval_diagnosis`、`dearflow_agent` 的 `agent.py` 全部改为从 `runtime_service.runtime.modes` 导入。
2. **能力注册与 Workspace 声明查表化**：
   - 将 `graph_capabilities()` 主定义迁入 `runtime/capabilities.py`，`services/dearflow_agent/capabilities.py` 仅保留 `dearflow_agent` 私有工具常量及过渡重导出。
   - 在 `runtime/` 建立声明式 `SandboxGraphProfile` 注册表（[sandbox_profiles.py](../../../apps/runtime-service/src/runtime_service/runtime/sandbox_profiles.py) 记录可选 `skills_package`、`examples_package`、`protected`、`image_env` 与 `mount_skills_in_terminal`），消除 `workspace/remote_backend.py` 与 `workspace/terminal.py` 对 `"dearflow_agent"` / `"showcase_demo"` 的硬编码分支。
3. **Turn 上下文与 `CurrentDateMiddleware` 合并**：
   - 将 `CurrentDateMiddleware` 迁入公共 `middlewares/turn_context.py` 并从 `middlewares/__init__.py` 导出，底层统一复用 `inject_turn_context`。
   - **老会话回放兼容**：扩展 `is_turn_context_message()`，除识别 `runtime_turn_context` 外，兼容识别历史线程 Checkpoint 中可能残留的 `additional_kwargs["dearflow_context"]` 帧，避免续聊时重复插入日期帧。`services/dearflow_agent/middleware/dynamic_context.py` 改为委托 shim。
4. **严格遵守 YAGNI**：
   - 仅由 `dearflow_agent` 单一服务消费的 `tools/arxiv_search.py`、`tools/github.py`、`tools/deployment.py` 及 `memory/`、`skill_governance/` 保持留在 `dearflow_agent` 内，不提前搬家。

### 2.2 `middlewares/presets.py` 透明切片（拒绝黑盒 Builder）

在 `middlewares/presets.py` 提供**仅返回扁平 `list[AgentMiddleware]` 的切片函数**，由各 `agent.py` 通过 `*slice(...)` 显式展开组合：
- `build_model_resilience_middlewares(...)`：按固定顺序组装 `ModelResilienceMiddleware`（按策略启用）、`RuntimeModelRetryMiddleware`、`ModelErrorMiddleware` 与 `ModelCallTimeoutMiddleware`；
- `build_summarization_middlewares(...)`：为 `dearflow_agent` / `showcase_demo` 选择 `ModelResilienceSummarizationMiddleware` 或 `PiiSummarizationMiddleware`；
- `build_in_memory_context_head_middlewares(...)` 与 `build_in_memory_context_tail_middlewares(...)`：为无沙箱图（`platform_assistant`、`eval_copilot`、`eval_diagnosis`）组装状态内摘要、`RuntimeConfigMiddleware`、队列消费、PII 脱敏与 `ToolOutputPruningMiddleware`。
- **顺序红线**：迁移后，5 个现役图及 `showcase_demo` 编译前产出的中间件顺序保持与改动前 **100% 完全一致**。

### 2.3 AST 静态依赖守门测试

新增 `apps/runtime-service/tests/test_architecture_boundaries.py`：
- 使用 `ast` 遍历 `runtime/`、`middlewares/`、`tools/`、`workspace/`、`sandbox_node/`、`observability/` 全部 `.py` 文件，断言**零导入 `runtime_service.services.*`**（显式过渡白名单除外，且必须在后续清理）；
- 遍历 `services/<A>/`，断言**零导入 `services/<B>/`**（不同业务服务严格隔离）。

---

## 3. 任务清单

### Task 1.1：解除 `modes`、`capabilities` 与 `workspace` 的反向依赖（含 Shim）
**状态：** 已完成（done）。
**完成标准：** `modes`、`graph_capabilities` 与 `SandboxGraphProfile` 注册表全部定居 `runtime/`；`workspace/` 无 `"dearflow_agent"` 硬编码；旧路径保留 shim；现有基线与服务测试全绿。
**涉及位置：** `runtime/modes.py`（新增）、`runtime/sandbox_profiles.py`（新增）、`runtime/capabilities.py`、`runtime/__init__.py`、`services/dearflow_agent/{modes,capabilities}.py`、`workspace/{remote_backend,terminal}.py`、`services/{dearflow_agent,platform_assistant,eval_copilot,eval_diagnosis}/agent.py`。
- [x] 上提 `modes.py` 至 `runtime/modes.py` 并更新 4 个组合根导入，旧位置留 re-export shim
- [x] 将 `graph_capabilities()` 迁至 `runtime/capabilities.py`，`dearflow_agent/capabilities.py` 留过渡重导出
- [x] 抽离 `SandboxGraphProfile` 注册映射（`runtime/sandbox_profiles.py`）并替换 `workspace/remote_backend.py`、`workspace/terminal.py` 硬编码分支
- [x] 运行 `tests/test_r0_baseline.py`、`tests/runtime/`、`tests/workspace/`、`test_modes.py` 确认零回归

**开发与验证进度：** 已完成实施并验证：`test_r0_baseline.py`、`tests/runtime/`、`tests/workspace/`、`test_modes.py` 共 `508 passed`（另有 4 项与本次重构无关的既有失败：3 项本机未运行 Docker 的 `test_execution.py` 超时与 1 项 `test_tool_governance.py` 对 `eval_copilot`/`eval_diagnosis` 缺口基线差异）。

### Task 1.2：合并 Turn 上下文注入并将 `CurrentDateMiddleware` 公共化
**状态：** 已完成（done）。
**完成标准：** `CurrentDateMiddleware` 归入 `middlewares/turn_context.py`；兼容识别历史 `dearflow_context` 标记；`dynamic_context.py` 转为 shim。
**涉及位置：** `middlewares/turn_context.py`、`middlewares/__init__.py`、`services/dearflow_agent/middleware/dynamic_context.py`、`services/dearflow_agent/{agent,middleware/memory}.py`、`tests/middlewares/test_turn_context.py`（新增）。
- [x] 迁移 `CurrentDateMiddleware` 至 `middlewares/turn_context.py` 并导出（支持 `wrap_model_call` 与 `awrap_model_call`）
- [x] 扩展 `is_turn_context_message()` 兼容旧 `dearflow_context` 帧，保留 `dynamic_context.py` shim（兼容既有 `datetime` monkeypatch 测试）
- [x] 补充历史标记回放兼容与前缀位置不变性单测（`test_turn_context.py` 与 `test_dynamic_context.py` 共 `7 passed`）

**开发与验证进度：** 已完成实施并验证，`test_turn_context.py` 与 `test_dynamic_context.py` 全部通过（`7 passed`）。

### Task 1.3：抽取 `middlewares/presets.py` 透明切片与 AST 架构守护测试
**状态：** 已完成（done）。
**完成标准：** 各业务组合根均已切换切片装配且中间件类名顺序 100% 不变；`test_architecture_boundaries.py` 可拦截任何违规反向依赖。
**涉及位置：** `middlewares/presets.py`（新增）、`middlewares/__init__.py`、5 个业务 `agent.py`（`dearflow_agent`、`showcase_demo`、`platform_assistant`、`eval_copilot`、`eval_diagnosis`）、`tests/test_architecture_boundaries.py`（新增）、`tests/services/reference_agent/test_middleware_order.py`。
- [x] 实现 `middlewares/presets.py` 透明切片函数（保留完整参数可覆写能力）
- [x] 在保持中间件顺序一致的前提下替换组合根重复装配段（`reference_agent` 保持其独立顺序测试范式）
- [x] 新增 `tests/test_architecture_boundaries.py` AST 守门测试并纳入回归（含 5 个生产图 Probe 编译测试）
- [x] 跑通 `test_architecture_boundaries.py`、`test_r0_baseline.py`、`test_middleware_order.py`（`28 passed`）及核心 `middlewares/` + 各服务回归套件（`456 passed`）

**开发与验证进度：** 已完成实施并验证，未引入任何新的回归失败（注：环境未安装 `ruff`，未跑 lint；`showcase_demo/agent.py:200` `LocalWorkspaceBackend.root` 缺失与 `dearflow_agent` 历史测试在 `HumanMessage` 中未过滤 `<current_date>` 帧均为主干既有问题）。

---

## 4. 阶段验证记录（Phase 1 Verification）

### 2026-12-18 · 专题 01 公共底座解耦与切片验证

- **范围**：`apps/runtime-service` 本地工作区源码改动（未改变任何外部 HTTP/SSE/JWT 契约，未部署线上）。
- **已执行命令与真实结果**：
  1. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/test_r0_baseline.py" "apps/runtime-service/tests/runtime/" "apps/runtime-service/tests/workspace/" "apps/runtime-service/tests/services/dearflow_agent/test_modes.py" -q`
     - 结果：**508 passed, 45 skipped, 4 failed**（失败项为无关既有基线问题：`test_tool_governance.py::test_deployed_registry_matches_display_declarations` 缺 `eval_copilot`/`eval_diagnosis`，以及 `test_execution.py` 3 项本机 Docker 执行超时）。
  2. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/test_architecture_boundaries.py" "apps/runtime-service/tests/test_r0_baseline.py" "apps/runtime-service/tests/services/reference_agent/test_middleware_order.py" -q`
     - 结果：**28 passed in 9.98s**（验证公共层零反向依赖 `services.*`、平级 `services/*` 零交叉导入、预设切片顺序及 5 个生产图 Probe 编译通过）。
  3. `apps/runtime-service/.venv/bin/pytest "apps/runtime-service/tests/middlewares/" "apps/runtime-service/tests/services/eval_diagnosis/" "apps/runtime-service/tests/services/test_eval_experts.py" "apps/runtime-service/tests/test_platform_assistant.py" "apps/runtime-service/tests/services/dearflow_agent/test_agent.py" "apps/runtime-service/tests/services/dearflow_agent/test_dynamic_context.py" "apps/runtime-service/tests/services/dearflow_agent/test_modes.py" "apps/runtime-service/tests/services/dearflow_agent/test_limits_config.py" -q`
     - 结果：**456 passed in 33.49s**（验证 `middlewares/` 全量、三大专家/助手图与 `dearflow_agent` 核心组合单测全通过）。
- **未覆盖 / 既有基线说明**：
  - `apps/runtime-service/.venv` 未安装 `ruff`，本次未执行 `ruff check`；
  - `showcase_demo/agent.py:200` 在执行路径调用 `workspace.root` 报错及 `dearflow_agent` 部分子代理测试因 `41c8d500` 引入 `<current_date>` 前置帧导致的 `next(HumanMessage)` 匹配失败，经核对均属本次重构前主干既有问题，未越界顺手改动无关测试。
