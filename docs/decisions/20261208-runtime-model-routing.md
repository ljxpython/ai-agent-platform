# Runtime Service 大小模型混用（Model Routing）架构决策备忘

- **状态**：待立项（Proposed）
- **日期**：2026-12-08
- **关联源码与文档**：
  - 运行时契约：`apps/runtime-service/src/runtime_service/runtime/contracts.py`
  - 运行时配置解析：`apps/runtime-service/src/runtime_service/runtime/resolver.py`
  - 模型连接与构建：`apps/runtime-service/src/runtime_service/runtime/modeling.py`
  - 主智能体装配：`apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py`
  - 子智能体定义：`apps/runtime-service/src/runtime_service/services/dearflow_agent/subagents/researcher.py`、`apps/runtime-service/src/runtime_service/services/demo/showcase_demo/subagents.py`
  - 标题摘要入口：`apps/runtime-service/src/runtime_service/services/thread_titles.py`
  - 视觉工具独立配置：`apps/runtime-service/src/runtime_service/tools/images.py`
  - 用量作用域账本：`apps/runtime-service/src/runtime_service/observability/usage_analytics.py`、`apps/runtime-service/src/runtime_service/db/migrations/versions/0002_usage.py`

---

## 1. 背景与当前现状

经过对 `runtime-service` 现状的排查，当前**尚未实现**按任务复杂度、调用目的或节点角色自动切换大小模型的 Model Routing 机制，所有主要执行与辅助文本任务均在使用主会话绑定的同一个 `model_id`：

1. **契约与解析只认单一 `model_id`**：
   - `contracts.py` 中的 `AgentDefaults` 与 `ResolvedRuntimeConfig` 仅包含单个 `model_id` 字段；`resolver.py` 的 `_CONTEXT_FIELDS` 也仅接收单一 `model_id`。
   - `modeling.py` 的 `fetch_model_bundle()` 虽然会拉取 `primary` 与 `fallback` 两个连接，但 `fallback` 仅服务于 `ModelResilienceMiddleware` 的故障/超时兜底容灾，不用于按任务轻重路由。
2. **`auxiliary_model` 实际仍复用主模型**：
   - `dearflow_agent/agent.py` 虽然单独构造了 `auxiliary_model` 传给对话摘要（`ConversationOffloadingMiddleware`）、自动记忆（`MemoryContextMiddleware`）及 `build_skill_tools`，但其底层仍使用同一个 `resolved` 与 `connection`，并同样套用 `apply_reasoning()`。
   - `thread_titles.py` 生成会话标题时同样直接使用 `context.model_id` 拉取连接并构建模型。
3. **Subagent 默认继承主模型**：
   - `dearflow_agent/subagents/researcher.py` 未单独指定 `model`，在 `create_deep_agent` 下默认继承主 `model`。
   - `showcase_demo/subagents.py` 虽显式传入 `"model": model`，但传入的仍是同一个主模型实例。
4. **仅有的独立模型配置例外**：
   - `tools/images.py` 通过 `resolve_vision_config()` 读取环境变量（`VISION_*` / `DEEPSEEK_*` / `DOUBAO_*`）单独调用视觉模型，属于多模态工具隔离，并非通用大小模型路由。
5. **可观测性与计费底座已预留拆分维度**：
   - `usage_analytics.py` 与数据库迁移 `0002_usage.py` 已将用量 `scope` 明确区分为 `'primary' | 'subagent' | 'auxiliary'`，且 `purpose` 区分了 `agent`、`summarization`、`memory_extraction` 等用途，具备后续直接按模型层级统计成本与用量的基础。

---

## 2. 分阶段演进方案（后续落地参考）

为避免在通用智能体中引入不可控的黑盒路由逻辑，建议按“先低成本辅助调用、再子角色、后显式编排节点”的顺序分阶段落地：

### 2.1 Phase 1：`auxiliary` 辅助调用切入轻量快模型（优先级最高）
- **目标场景**：对话摘要、会话标题生成（`thread_titles.py`）、自动记忆提取（`MemoryContextMiddleware`）及技能辅助工具等无需深度推理的场景。
- **方案思路**：
  - 在 `platform-api` 下发的模型配置契约（`ModelConnectionBundle` / `runtime_model_ref`）中扩展可选的 `auxiliary`（轻量快模型）连接，并受 `allowed_model_ids` 策略校验约束；缺省时回退至 `primary`。
  - `dearflow_agent` 与 `thread_titles.py` 优先使用 `auxiliary` 连接构建无思考模式（或低延迟参数）的轻量模型实例。

### 2.2 Phase 2：Subagent 按角色绑定轻量模型
- **目标场景**：只读检索、信息收集或批量结构化提取类子智能体（如 `researcher`）。
- **方案思路**：
  - 主智能体与负责复杂规划/代码实现的子智能体继续使用旗舰模型；只读或纯提取类子智能体在装配时显式绑定轻量模型连接。

### 2.3 Phase 3：确定性工作流按节点显式路由
- **目标场景**：存在明确“意图分类 / 简单格式转换 → 轻量节点或旗舰节点”分流诉求的业务图。
- **方案思路**：
  - 在 Typed `StateGraph`（参考 `workflow_demo` 范式）中通过轻量模型分类节点 + 条件边实现显式路由，不在通用 `create_deep_agent` 内隐式注入动态模型路由器。

---

## 3. 范围边界与后续立项条件

- 本文档仅用于沉淀现状核查结论与演进方向，**当前不进入开发**。
- 后续启动实施时，由于 Phase 1 涉及 `platform-api` 与 `runtime-service` 之间的模型连接下发契约（`ModelConnectionBundle` / `runtime_model_ref`）以及潜在的前端配置透出，需按仓库 **链路改动** 流程在 `docs/projects/` 下创建正式项目文档并执行全链路验证。
