# Agent 工具死循环检测与执行预算治理优化决策备忘

- **状态**：待立项（Proposed）
- **日期**：2026-12-08
- **关联源码**：
  - 死循环检测中间件：`apps/runtime-service/src/runtime_service/middlewares/loop_detection.py`
  - 执行与工具预算中间件：`apps/runtime-service/src/runtime_service/middlewares/execution_budget.py`
  - 超时收尾中间件：`apps/runtime-service/src/runtime_service/middlewares/timeout_wrapup.py`
  - 主助手装配与模式配置：`apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py`、`apps/runtime-service/src/runtime_service/services/dearflow_agent/modes.py`
  - 专项专家装配：`apps/runtime-service/src/runtime_service/services/eval_copilot/agent.py`、`apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`、`apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
  - 前端预算与错误视图：`apps/platform-web/src/modules/chat/budget/view-model.ts`、`apps/platform-web/src/modules/chat/components/ChatAgentStatusBar.vue`
  - 后端错误分类：`apps/platform-api/src/platform_api/modules/runtime_gateway/application/run_error_classifier.py`

---

## 1. 背景与当前现状

当前运行时（`runtime-service`）已具备基础的超时、死循环检测与调用次数限制能力，整体框架务实且具备防误杀保护：

- **死循环检测（`LoopDetectionMiddleware`）**：基于消息尾部最近一次完整工具批次（`AIMessage` + `ToolMessage[]`）计算参数与结果文本的 SHA-256 指纹，针对只读工具（`READ_TOOLS`）连续出现 3 次相同批次注入收尾提示、连续 5 次抛出 `RuntimeExecutionError("runtime.loop.detected")` 终止；并在结果超限（>64KB）或被截断时跳过判定，避免误杀正常翻页或大文件读取。
- **调用次数上限**：
  - 专家类 Agent（`eval_copilot`、`eval_diagnosis`、`platform_assistant`）已接入 `SoftToolCallBudgetMiddleware`，在额度接近见底时提前预警，耗尽后调用 `disable_tool_calls` 物理禁用工具并强制输出简体中文总结；若模型仍强行请求工具则在 `after_model` 拦截并结束。
  - 主助手（`dearflow_agent`）按运行模式区分单 Run 额度（`flash` 50 / `standard` 100 / `pro` 200 / `ultra` 500 次工具调用），并对子智能体（`child=True`）施加单 Run 最多 48 次工具、24 次模型调用及最多 10 次 `task` 委派、3 并发的隔离限制。
- **时间软收尾（`TimeoutWrapupMiddleware`）**：根据 Worker 下发的 `__graphharbor_run_budget` 在到达软死线（默认提前 120s）时向 `system_message` 注入收尾提示。

但在架构审视中，当前“新老方案并存”的状态存在 4 个影响用户体验与防呆效果的问题，留待后续迭代优化。

---

## 2. 已识别的核心问题与优化方案

### 2.1 主助手 `dearflow_agent` 迁移至软着陆收尾（`SoftToolCallBudgetMiddleware`）

- **现状问题**：专项专家已全部使用 `SoftToolCallBudgetMiddleware` 实现到点缴械交卷，但用户最常用于长程调研与报告生成的主助手 `dearflow_agent` 仍使用 `ToolCallLimitMiddleware(..., exit_behavior="error")` 与 `ExecutionBudgetMiddleware(..., exit_behavior="error")`。一旦工具或模型调用达到上限，任务直接抛错中断，前面多轮调研成果无法收尾输出。
- **目标方案**：
  - 将 `dearflow_agent` 主 Agent（`child=False`）的工具预算限制切换为 `SoftToolCallBudgetMiddleware`，在接近上限时预警，耗尽后物理禁用工具并保留最后一轮纯文本总结机会；
  - 子智能体（`child=True`）继续保留硬上限，避免单个子任务失控拖垮主流程。

### 2.2 启用并增强死循环检测（默认开启 + 交替循环正式拦截）

- **现状问题**：
  - `AGENT_LOOP_DETECTION_ENABLED` 默认为 `"0"`（关闭），未显式开启时线上不执行拦截；
  - 正式拦截模式仅识别连续完全一致的 `A -> A -> A` 批次；`A -> B -> A -> B` 交替死循环的检测逻辑目前仅存在于 `observe_only` 观测分支，未参与实际阻断；
  - `search_web`、`fetch_page`、`execute` 等非 `READ_TOOLS` 工具及专家类 Agent 均未纳入死循环检测覆盖范围。
- **目标方案**：
  - 基于观测日志评估误杀率后，默认开启 `AGENT_LOOP_DETECTION_ENABLED=1`；
  - 将已有的 `A-B-A-B` 交替循环检测逻辑升级至正式拦截模式，并评估对高频只读/外部检索工具（如 `search_web`、`fetch_page`）的覆盖与参数归一化策略。

### 2.3 `TimeoutWrapupMiddleware` 最后阶段物理禁用工具

- **现状问题**：`TimeoutWrapupMiddleware` 在到达 `soft_deadline_monotonic` 时仅向 `system_message` 追加文本提示词，并未调用 `disable_tool_calls` 收走工具。遇到长上下文下“不听劝”的模型，仍会继续发起 `tool_call`，最终直接撞上上游 `RunTimedOut` 硬超时导致整轮失败。
- **目标方案**：
  - 为 `TimeoutWrapupMiddleware` 增加“终末强制收尾窗口”（例如距离硬死线仅剩最后 30s 时），复用 `disable_tool_calls` 物理禁用工具并配合 `after_model` 兜底拦截，保住最终总结响应的输出。

### 2.4 校准 `ultra` 模式的调用配额

- **现状问题**：`dearflow_agent` 的 `ultra` 模式默认配置 `model_limit=200`、`tool_limit=500`，远高于单 Run 默认时间预算（约 900s）与常规上下文窗口的实际承载上限，在死循环未完全拦截时容易变成高额空耗空间。
- **目标方案**：
  - 结合实际上下文治理水位与 Run 超时预算，重新评估并收敛 `ultra`（及 `pro`）模式的默认 `model_limit` / `tool_limit` 数值。

### 2.5 引入单 Run 只读工具结果缓存，减少“失忆型”重复调用

- **现状问题**：当前没有跨步的只读工具参数级缓存。上下文压缩或模型“失忆”后重复查询同一文件/目录，只能等连续撞满 3~5 次指纹才触发 `LoopDetectionMiddleware` 拦截。
- **目标方案**：
  - 在单 Run 内对只读/幂等工具维护以“工具名 + 归一化参数”为 Key 的短期缓存，命中时直接返回缓存结果并附加提示要求模型停止重复调用；
  - 发生任何写入/修改类工具调用后自动使相关读缓存失效，保证数据一致性。

### 2.6 死循环触发时的“软着陆交卷”与前端一键总结续跑

- **现状核对**：前端 `apps/platform-web/src/modules/chat/budget/view-model.ts` 与后端 `run_error_classifier.py` 已实现人话翻译与防呆交互（遇到 `runtime.loop.detected` 时提示“本次执行因重复工具调用停止”，并提供 `adjust_draft`“调整请求”而非盲目重试）。
- **尚未覆盖的差距**：
  1. `LoopDetectionMiddleware` 达到 `HARD_LIMIT = 5` 时仍直接抛 `RuntimeExecutionError("runtime.loop.detected")` 硬终止，未先尝试“物理禁用工具 + 强制总结”；
  2. 前端缺少针对死循环/预算中止后的“基于已有结果直接总结”快捷按钮（目前仅引导用户调整请求重新发送）。
- **目标方案**：
  - 将 `LoopDetectionMiddleware` 达到硬阈值后的默认动作改为先进入“缴械软收尾”（调用 `disable_tool_calls` 逼模型输出已完成进展与未完成原因），仅在模型拒绝收尾时才硬终止；
  - 前端中止状态卡片增加“基于已有结果总结”快捷续跑入口（以禁用工具模式触发新一轮总结）。

---

## 3. 范围边界

- 本文件为纯讨论达成的后续优化方向备忘，**不触发当前代码修改**；
- 后续实施前，需按 `AGENTS.md` 分级标准评估是否属于 `runtime-service` 单项目改动或跨服务链路改动，并补齐对应单测与验收记录。
