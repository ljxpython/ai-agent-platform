# 子智能体内部工具调用在前端缺失展示与 Namespace 映射治理

- **状态**：待立项（Proposed）
- **日期**：2026-12-21
- **影响范围**：`platform-web`、`platform-api`、`runtime-service`（跨服务方案涉及契约变更，正式实施需按链路改动立项）
- **关联源码**：
  - 子智能体卡片 fallback：`apps/platform-web/src/modules/chat/components/SubagentCard.vue`
  - 子任务明细面板：`apps/platform-web/src/modules/chat/components/SubtaskDetail.vue`
  - 会话流连接配置：`apps/platform-web/src/modules/chat/composables/useSessionConnection.ts`
  - 历史接口网关入口：`apps/platform-api/src/platform_api/modules/runtime_gateway/presentation/http.py`
  - 上游历史读取适配器：`apps/platform-api/src/platform_api/adapters/langgraph/runtime_gateway_upstream.py`
  - SDK 历史命名空间映射（第三方依赖）：`apps/platform-web/node_modules/@langchain/langgraph-sdk/dist/stream/discovery/namespace-from-history.cjs`
  - SDK 流控制器（第三方依赖）：`apps/platform-web/node_modules/@langchain/langgraph-sdk/dist/stream/controller.cjs`

---

## 1. 问题背景、触发过程与现象

### 1.1 对话触发过程

在本地环境 `showcase_demo` 智能体会话（`thread_id = b8865d9c-9dcc-438c-9ae4-ac4e0768fca0`）中，连续执行了 4 轮对话：

| 轮次 | 时间 | Run ID | 用户输入 | 实际执行摘要 | 主图 Checkpoint 范围 |
| --- | --- | --- | --- | --- | --- |
| 1 | `14:25:53 ~ 14:26:27` | `6ebf2f71-8813-4bb7-93d8-5a4da1e269b2` | “你好，可以干什么” | 主图调用 4 次工具了解工作区（`read_file SKILL.md`、`ls /workspace`、`read_file README.md`、`read_file report.py`） | `step -1 ~ 45`（47 条） |
| 2 | `15:01:01 ~ 15:01:19` | `981ba662-dc76-4e9a-85fc-8f458452984d` | “你可以调用子智能体吗？你有哪些子智能体” | 纯文本回答，无工具调用 | `step 46 ~ 66`（21 条） |
| 3 | `15:01:48 ~ 15:03:39` | `e6f97917-562a-4922-9a1b-b438b2795940` | “你调用research来帮我分析一下问题” | 主图在 `step 87` 通过 `task` 委派 `research` 子智能体；子智能体真实执行 9 次只读工具并返回报告。因结果较大触发落盘，主图随后又调用 2 次 `read_file` 读取 `/large_tool_results/...` 及 1 次 `read_file /workspace/sales.csv` 复核 | `step 67 ~ 139`（73 条） |
| 4 | `15:04:08 ~ 15:04:26` | `a6fc9066-b917-4567-8837-cfd67df3bf18` | “工具调用都是子智能体调用的吗？还是你调用的” | 纯文本回答，解释分工（无工具调用） | `step 140 ~ 160`（21 条） |

### 1.2 用户观察到的现象

1. 前端对话页面中可以看到主智能体的工具调用（如 `task`、读取 `/large_tool_results/...`、读取 `/workspace/sales.csv` 等），但**看不到 `research` 子智能体内部执行的工具调用展示**。
2. 子智能体卡片默认折叠；展开后因 `namespace` 映射未命中，子任务执行明细无法加载（回落为空/“暂无此子任务的内部执行步骤记录”）。
3. 即使只走到第 3 轮结束，主图收尾（`step 88 ~ 139`）也已经推进了 **52 个 checkpoint**，叠加第 4 轮纯问答（21 个）后，父 checkpoint（`step 87`）距最新（`step 160`）共计 **73 个 checkpoint**。

### 1.3 实测证据（只读核查数据库与运行时记录）

- **会话 ID（`thread_id`）**：`b8865d9c-9dcc-438c-9ae4-ac4e0768fca0`（`graph_id = showcase_demo`）
- **委派 `research` 的 Run ID**：`e6f97917-562a-4922-9a1b-b438b2795940`（`15:01:48 ~ 15:03:39`）
- **结论**：子智能体**真实调用了 9 次只读工具**且全部成功，后端数据未丢失。
  - `checkpoints` 表中子图 `checkpoint_ns = 'tools:bb65d7cd-154d-a413-a254-f6236779618d'` 存有 **51 条** checkpoint。
  - `runtime_events` 表中 `namespace = ['tools:bb65d7cd-154d-a413-a254-f6236779618d']` 存有 **18 条 `tools` 事件**（9 次 `tool-started` + 9 次 `tool-finished`）、811 条 `messages` 事件与 54 条 `updates` 事件。
  - 9 次工具调用包括：3 次 `read_file`（`README.md`、`sales.csv`、`report.py`）、1 次 `grep`、3 次 `ls`（`/workspace`、`/workspace/sources`、`/workspace/work`）、2 次 `glob`（`**/*.py`、`**/*`）。
  - 同一轮主智能体（`namespace = []`）另行调用了 4 次工具（`task`、2 次 `read_file /large_tool_results/...`、1 次 `read_file /workspace/sales.csv`）。
  - 子图事件中提及父 `tool_call_id`（`call_00_sj6alrj6kknlmxtx4eh0dyqa`）的记录数为 **0**。

---

## 2. 根因分析

1. **SDK 历史映射窗口硬编码为最多 40 个 checkpoint**：
   - `@langchain/langgraph-sdk` 的 `controller.cjs` 在水合阶段（`#seedDiscoveryFromHistory`）仅拉取最近 `limit: 20` 条 `/history` 记录。
   - 懒解析函数 `resolveSubagentNamespaces` 在 `namespace-from-history.cjs` 中最多再通过 `before` 游标多翻 1 页（总计 `20 + 20 = 40` 个 checkpoint），之后直接返回，无循环翻页。
   - 本例中子智能体的父 checkpoint（`1f1fd0c6-a54b-6692-8057-9d80fcba82af`）位于主图 **`step = 87`**，距最新 checkpoint（`step = 160`）间隔 **73 个 checkpoint**，超出 40 条窗口，SDK 无法完成 `tool_call_id → tools:<task_uuid>` 的自动晋升。

2. **前端 `SubagentCard.vue` 的错误 Fallback**：
   - 在 `SubagentCard.vue` 中，当 `stream.subagents.value` 未匹配到真实执行命名空间时，fallback 直接将 LLM 生成的 `tool_call_id` 拼接为 `` `tools:${props.tool.id}` ``：
     - 前端查询的命名空间：`tools:call_00_sj6alrj6kknlmxtx4eh0dyqa`
     - 后端真实的命名空间：`tools:bb65d7cd-154d-a413-a254-f6236779618d`
   - 两者不是同一标识，导致 `SubtaskDetail.vue` 传入错误的 `namespace` 给 `useTranscriptMessages` 和 `useToolCalls`，最终回落为“暂无此子任务的内部执行步骤记录”。

3. **UI 默认折叠**：
   - `SubagentCard.vue` 中子任务执行明细位于 `v-if="expanded"` 折叠区域内，默认不展开，叠加上述错误 `namespace` 后即使展开也为空。

---

## 3. 备选方案对比

| 方案 | 改动范围 | 优点 | 缺点 / 边界 |
| --- | --- | --- | --- |
| **A. 纯前端最小修复** | `apps/platform-web` | 改动最小，移除 `tool_call_id` 假拼 `tools:<id>` 的错误 fallback，改为等待/触发 `resolveSubagentNamespace(toolCallId)`。 | 仍受 SDK `2 × 20 = 40` checkpoint 上限约束，超过 40 步的历史会话依然无法命中。 |
| **B. 写时持久化映射（新对话 O(1)）** | `apps/runtime-service`（或底层引擎 GraphHarbor） | 在主图 `task` 返回的 `ToolMessage.additional_kwargs` 或状态字段（如 `subagent_namespaces`）中持久化 `tool_call_id → tools:<task_uuid>`；前端零额外请求即可 O(1) 读取。 | 仅对新产生的对话生效；若改动事件发射器需跨仓变更 GraphHarbor；历史旧对话需另行兼容或回填。 |
| **C. 服务端读时只读映射接口（推荐用于兼容新老对话）** | `apps/platform-api` + `apps/runtime-service`（可选）+ `apps/platform-web` | 不改 GraphHarbor 底层事件格式；一次性返回 `thread_id` 下 `{ tool_call_id: "tools:<task_uuid>" }`，避免前端翻拉大批完整 checkpoint；历史旧对话（含本例）立即可用。 | 属于平台扩展契约（非 LangGraph 标准协议），打开历史会话需多发一次轻量只读请求。 |

---

## 4. 后续立项建议

- 正式实施前确认是否需要同时兼容历史旧对话：
  - 若需要兼容历史会话：优先推进 **方案 C**（轻量只读映射接口）+ 前端移除错误 fallback。
  - 若追求零额外请求与长期最优结构：在方案 C 基础上叠加 **方案 B**（在 `ToolMessage.additional_kwargs` 写时落盘）。
- 由于跨服务新增接口涉及契约变更，正式动手前需按仓库规范在 `docs/projects/` 下建档并补齐单元测试、集成测试与端到端验证。
