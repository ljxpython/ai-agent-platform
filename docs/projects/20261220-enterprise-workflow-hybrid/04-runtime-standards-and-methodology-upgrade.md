# 专题 04：`apps/runtime-service/docs/standards/` 方法论升级与跨端规范治理

> **当前状态：** 已完成（4/4）。
> **所属阶段：** Phase 3（方法论除虫、规范去噪与双形态混合架构指南升级）。
> **验收归属：** 本专题在专题 01–03 方案落地并核对实际源码后收口；要求 `python scripts/check_docs.py` 全仓校验 0 报错，且指南中每条路径、函数名、接入步骤与 `test_tool_governance.py` / `test_architecture_boundaries.py` 100% 一致。

---

## 1. 待根治的 4 个方法论摩擦点

经全盘核查当前 [apps/runtime-service/docs/standards/](../../../apps/runtime-service/docs/standards/README.md)，方法论骨架扎实，但存在 4 个阻碍落地的真实摩擦点，本专题逐一解决：

1. **开发规范信息过载与信噪比偏低**：`runtime-service-development-standard.md` 182 行里混杂了大量历史专题交接细则（如 PG 迁移编号 `0004`/`0005`、GitHub `document_intro` 前 20 行规则、8s 标题生成超时、`post41`/`post42` 回退等），开发者很难一眼看清“新建 Agent 必须遵守什么”。
2. **第 6 节接入清单缺失跨服务与 Capability-Driven 规范**：原指南只写“修改 `graphs/`、`langgraph*.json` 与 `runtime/capabilities.py`”，既没讲清过去为什么会引发 `platform-api`/`platform-web` 散弹枪式硬编码漂移，也没有规定专题 01 落地后的 **Capability-Driven 零硬编码接入铁律**。
3. **缺少「档位 B+：Stage 3 混合 DAG + 只读 Sub-Agent」标准范式**：现有目录档位只有 A（单 Loop）、B（纯静态 `StateGraph`）、C（全动态 `create_deep_agent`），缺“静态 `StateGraph` 波次内拉起有界只读 `create_agent` Sub-Agent 并共享 `ModelCircuitBreaker` / `RunBudget` / `InMemoryToolCacheStore` / `PII`”的标准接法与代码组织约定。
4. **文档规范与样板代码轻微脱节**：原指南写“节点函数目标 `<= 40` 行”，但既有 `enterprise_office/workflow.py` 单文件达 1126 行；同时 `tool_catalog()` 缺图导致校验被跳过、`execution_modes` 前后端不一致。新样板 `enterprise_workflow_hybrid` 按严格拆分落地后，需同步更新案例导读并固化一致性规则。

---

## 2. 具体文档修改方案

### 2.1 重构 `runtime-service-development-standard.md`（去噪分层）

**目标文件**：`apps/runtime-service/docs/standards/runtime-service-development-standard.md`

- **重构结构（保留全部有效约束，不删失历史事实源链接）**：
  - **前半部分（通用开发强约束）**：选型原则、零信任组合根边界、5 层缓存与 KV 前缀铁律、文件职责红线、通用安全/隐私/取消约束、新增代码粒度规范（节点 `<= 40` 行、函数 `<= 60` 行、参数 `<= 4` 个，明确如何像 `enterprise_workflow_hybrid` 一样拆分节点与解析器）；
  - **后半部分（按能力触发的专项契约索引）**：将长篇特定子系统细节（如 `Workspace` 远程挂载恢复、文档读取 `DOCX/PPTX`、DSH 上下文计算公式、Plan Mode、`RunBudget`、`Token` 账本、`用量聚合 PG 桶`、`会话停止`、`标题辅助调用`）压缩为“触发条件 + 3~5 条核心红线 + 原专项文档链接”的紧凑条目，或按主题保留精确边界而不把几千字历史升级备忘录堆在开发入口里（注意：不丢失关键边界警告，仅消除冗余长段与重复表述）。

### 2.2 升级 `runtime-agent-development-guide.md`（新增档位 B+ 与 Capability-Driven 接入规范）

**目标文件**：`apps/runtime-service/docs/standards/runtime-agent-development-guide.md`

1. **第 2 节增加 Stage 2 vs Stage 3 选型硬标尺**：
   - 明确**什么时候必须留在 Stage 2（静态 DAG，`enterprise_office_assistant`）**：所有域依赖关系可在起跑前一次性静态规划、单域工具 `< 10` 且无长文噪声；
   - 明确**什么时候才允许升级 Stage 3（混合 DAG + 只读 Sub-Agent，`enterprise_workflow_hybrid`）**：仅当至少 1 个域满足“强动态多步条件分支（看上步返回值定下一步）”或“长文中间噪声需隔离消化”时，只将复杂域下沉为只读 Sub-Agent，简单域继续保持直连。
2. **第 4 节新增「档位 B+：混合 DAG + 只读 Sub-Agent」标准目录**：
   ```text
   services/<service_name>/
   ├── __init__.py
   ├── agent.py             # get_agent：鉴权、ResilientModelCaller + base_model、MCP 懒加载，绑定 StaticRunDepsStore
   ├── workflow.py          # 模块级 STATIC_GRAPH = graph.compile(...)（仅装配图与依赖解析）
   ├── nodes.py             # 原子化图节点函数（每节点 <= 40 行）
   ├── schemas.py           # TypedDict State + ExecutionPlan + SubAgentResult/SubAgentFact/ProposedWriteAction
   ├── router.py / planner.py / critic.py
   ├── dag_executor.py      # 直连与 Sub-Agent 混合拓扑波次调度
   ├── subagent_runner.py   # 在静态图波次内拉起有界只读 create_agent（透传 callbacks/tags，共享熔断/循环/裁剪/预算/缓存/PII）
   ├── hitl_parser.py + evidence.py + working_memory.py
   ├── backends/            # DomainBackend 仓储协议（Mock 与真实实现解耦）
   ├── domain_registry.py + domains/  # 区分 direct 域与 subagent 域
   └── capabilities.py + prompts.py + README.md
   ```
3. **第 6 节重写为「Capability-Driven 零硬编码接入规范」**：
   - 严令禁止在 `platform-api` 或 `platform-web` 新增任何 `graph_id` 白名单、判断分支或能力常量；
   - 新增正式图只需完成 4 步注册 + 3 项守门测试：
     1. `services/<name>/capabilities.py` 声明本图工具集合；
     2. `runtime/capabilities.py` 在单一事实源补全该图的全部布尔/枚举能力（`plan_mode`、`message_queue`、`model_resilience`、`sync_durability`、`execution_modes`、`default_execution_mode`、`evaluable` 等）并注册 `REGISTERED_GRAPH_TOOLS`（`tool_catalog()` 自动覆盖）；
     3. `graphs/<graph_id>.py` + `langgraph.json` 注册稳定入口；
     4. 若属 `services/` 内部包，在 `tests/test_architecture_boundaries.py` 放行 `runtime/capabilities.py` 对该服务 `capabilities.py` 的聚合导入，并更新 `tests/test_r0_baseline.py` 正式图清单；
   - 全量跑通 `test_tool_governance.py`（含 `test_every_deployed_graph_declares_complete_capabilities` 与 `test_deployed_registry_matches_display_declarations`）、`platform-api` 能力测试与 `platform-web` 单测。

### 2.3 升级 `runtime-components-and-middlewares.md` 与 `runtime-service-reading-guide.md`

- **目标文件**：
  - `apps/runtime-service/docs/standards/runtime-components-and-middlewares.md`
  - `apps/runtime-service/docs/standards/runtime-service-reading-guide.md`
- **具体更新**：
  1. 在 `runtime-components-and-middlewares.md` 第 2.2 节双形态能力对照总表中补充 **「混合图内 Sub-Agent 接法」**：明确如何把 `StaticRunDepsStore` 中的 `flash_base_model`、`bundle_policy`、`RunBudget`、`InMemoryToolCacheStore` 和 `PiiRedactionConfig` 传给 `subagent_runner.py` 内的 `create_agent`（通过 `build_model_resilience_middlewares(scope="subagent")` 共享同一进程级 `ModelCircuitBreaker`、挂载 `build_loop_detection_middlewares` 与 `ToolOutputPruningMiddleware` 防死循环和上下文膨胀、通过 `ReadOnlyToolCacheMiddleware(store=deps.cache_store)` 共享同一工具缓存、通过 `StructuredOutputGuardMiddleware(SubAgentResult)` 强制结构化输出并兜底降级、**透传脱敏 `RunnableConfig` 保证 `RuntimeUsageCallback`/Langfuse/MLflow 子 Span 计费与追踪不断链，且严禁吞掉 `CancelledError` / `TokenBudgetExceededError`**）；
  2. 在 `runtime-service-reading-guide.md` 案例选择表新增 `enterprise_workflow_hybrid` 行（明确对照 `enterprise_office` Stage 2 与 `enterprise_workflow_hybrid` Stage 3 各自的适用边界、可插拔 `DomainBackend` 端口及验证入口）。

### 2.4 对齐仓库级索引与功能总览

- 更新 `docs/FEATURES.md`：新增 `enterprise_workflow_hybrid` 能力行，并同步更新能力驱动注册特性；
- 更新 `docs/CONTEXT.md`：收口进度摘要；
- 审查 `docs/standards/`（如在 `docs/standards/README.md` 核对跨服务能力契约是否需补充一条独立小节或保持在接口标准文档），确保无过期或互相矛盾表述；
- 运行 `python scripts/check_docs.py` 确保零绝对路径、零废弃主机名。

---

## 3. 任务清单

### Task 4.1：瘦身并重组 `runtime-service-development-standard.md`

压缩历史项目流水账细节，突出新开发必守铁律与模块粒度规则，保持高信噪比。

**状态：** 已完成（done）。
**完成标准：** 原有全部有效契约链接完整保留，不丢失任何安全/权限/回退约束；文档篇幅与可读性显著改善，且与 `enterprise_workflow_hybrid` 拆分实践一致。
**涉及位置：**
- `apps/runtime-service/docs/standards/runtime-service-development-standard.md`

- [x] 梳理现有各节，区分“通用开发铁律”与“按需专项索引”
- [x] 重组后确保不删除任何现有安全边界、迁移/回退警告或原专项文档链接

**开发与验证进度：** 已完成重构并通过 `python3 scripts/check_docs.py` 全仓校验。
**下一步：** 已并入 Phase 3 整体验证收口。

---

### Task 4.2：升级 `runtime-agent-development-guide.md`（档位 B+ 与 Capability-Driven 接入规范）

新增 Stage 2 vs Stage 3 选型规则、档位 B+ 目录范式，并将第 6 节重写为“Capability-Driven 零硬编码三端接入规范”。

**状态：** 已完成（done）。
**完成标准：** 开发者按第 6 节新流程新增正式图时，能明确识别所有必改点且不需要修改 `platform-api`/`platform-web` 硬编码白名单。
**涉及位置：**
- `apps/runtime-service/docs/standards/runtime-agent-development-guide.md`

- [x] 补充第 2 节 Stage 2 vs Stage 3 升级标尺与第 4 节「档位 B+」目录模板
- [x] 重写第 6 节接入步骤与守门单测清单，固化“禁止跨端硬编码 `graph_id` 白名单”规则，并移除过期 `PLAN_GRAPHS` 旧引用

**开发与验证进度：** 已完成更新并通过 `python3 scripts/check_docs.py` 校验。
**下一步：** 已并入 Phase 3 收口。

---

### Task 4.3：更新 `runtime-components-and-middlewares.md` 与 `runtime-service-reading-guide.md`

补充 `StateGraph` 内嵌套有界只读 Sub-Agent 的底座共享接法，并登记 `enterprise_workflow_hybrid` 案例指南。

**状态：** 已完成（done）。
**完成标准：** 文档中涉及的文件路径、类/函数名（`StaticRunDepsStore`、`ResilientModelCaller`、`StructuredOutputGuardMiddleware`、`subagent_runner.py` 等）与专题 01–03 实际代码完全一致。
**涉及位置：**
- `apps/runtime-service/docs/standards/runtime-components-and-middlewares.md`
- `apps/runtime-service/docs/standards/runtime-service-reading-guide.md`

- [x] 在 `runtime-components-and-middlewares.md` 补充混合模式 Sub-Agent 共享护栏接法与脱敏 `child_config` 规范
- [x] 在 `runtime-service-reading-guide.md` 添加 `enterprise_workflow_hybrid` 导读条目并对照 Stage 2 vs Stage 3 适用边界

**开发与验证进度：** 已完成更新，全部符号路径核对与源码一致。
**下一步：** 已并入 Phase 3 收口。

---

### Task 4.4：对齐 `docs/FEATURES.md`、`docs/CONTEXT.md` 并通过 `check_docs.py`

完成仓库级功能清单与上下文快照同步，运行文档静态校验脚本。

**状态：** 已完成（done）。
**完成标准：** `python scripts/check_docs.py` 退出码 `0`；新文档中所有相对路径均可正常解析，无任何本地绝对路径。
**涉及位置：**
- `docs/FEATURES.md`
- `docs/CONTEXT.md`

- [x] 同步更新 `docs/FEATURES.md` 与 `docs/CONTEXT.md`
- [x] 运行 `python3 scripts/check_docs.py` 通过（输出 `Documentation checks passed.`，退出码 `0`）

**开发与验证进度：** 已完成并验证通过。
**下一步：** 进入专题 05 完成三端全量验证与 Stage 2 vs Stage 3 实测对比。
