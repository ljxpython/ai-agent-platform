# 平台助手与评测双专家 KV Cache 前缀缓存稳定性治理

**日期**：2026-11-30
**服务**：`runtime-service`
**类型**：`perf`

## 背景与问题分析

对照项目既有 KV Cache 前缀缓存治理结论（详见 `docs/projects/20261123-dearflow-prompt-cache-governance/article.md`），大模型 KV Cache 按 `[tools, system_message, messages[0], messages[1]...]` 严格逐字节前缀匹配复用。只要前置块发生单字节变化，后续全部对话历史与当轮已执行工具链路的缓存都会同步失效。

经代码审查，近期完成工业级改造的三个智能体（`platform_assistant`、`eval_copilot`、`eval_diagnosis`）虽然保持了静态 `SYSTEM_PROMPT` 与固定顺序工具清单，但在中间件注入与上下文裁剪配置上存在以下三处前缀稳定性缺陷：

1. **`WorkingMemoryMiddleware` 每轮直接改写头部 `system_message`（三者全中）**：
   - `apps/runtime-service/src/runtime_service/middlewares/working_memory.py` 中 `_inject()` 将序列化的工作记忆 JSON 直接追加到 `request.system_message` 末尾。
   - 由于锚点内包含每轮必变的 `latest_user_intent` 以及同轮工具调用后会立即刷新的 `verified_facts` / `open_gaps` / `pinned_entities`，不仅导致跨轮对话前缀失效，更会在单次 Run 的工具循环（Tool Loop）中连续击穿刚刚建立好的前缀缓存（对启用 `pro` 深度思考的双专家尤为明显）。
2. **`CurrentAuthorization` 每轮向 `system_message` 追加授权目录（`platform_assistant` 独有）**：
   - `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py` 中 `CurrentAuthorization.with_catalog()` 将文档目录与能力状态直接写入 `request.system_message`，且 `json.dumps` 未启用 `sort_keys=True`；一旦文档目录更新或权限变化即破坏整段历史缓存。
3. **`ToolOutputPruningMiddleware` 未配置 `trigger_tokens` 导致过早篡改历史中间消息（三者全中）**：
   - 三个智能体均挂载了 `ToolOutputPruningMiddleware(keep_recent=4, min_chars=4096)`，但未传入 `trigger_tokens`（对比 `dearflow_agent` 按窗口比例传入触发阈值）。
   - 导致在上下文远未逼近模型窗口上限的常规排障/诊断会话中，只要超过 4 次工具调用且存在 `>4096` 字符的返回结果，中间件就会按滑动窗口修改消息队列中间的旧 `ToolMessage`，连续打断 KV Cache 前缀命中。

## 优化方案

1. **提取共享临时轮前上下文投影能力（`apps/runtime-service/src/runtime_service/middlewares/turn_context.py`）**：
   - 提供 `inject_turn_context()` 与 `is_turn_context_message()`，在出站拷贝中把动态上下文作为具名临时 `HumanMessage` 插入到最新真实 `HumanMessage` 之前，绝不修改 `system_message`，也不写入 LangGraph Checkpoint；
   - 扫描真实用户输入时自动过滤临时上下文消息及 LangChain 摘要消息（`lc_source == "summarization"`）。
2. **改造 `WorkingMemoryMiddleware` 注入位置与同轮稳态冻结（`apps/runtime-service/src/runtime_service/middlewares/working_memory.py`）**：
   - 将工作记忆锚点注入移出 `system_message`，统一改为通过 `inject_turn_context` 置于最新真实 `HumanMessage` 之前；
   - 首轮无前序上下文的冷启动会话不再重复前置冗余工作记忆，保证首轮工具循环前缀零额外开销且第 2 轮可完整复用第 1 轮历史缓存；
   - `before_agent` 冻结本轮开局锚点 `_turn_anchor`，同轮工具循环期间 `after_model` 持续向 Checkpoint State 增量沉淀最新事实，但出站前保持本轮前缀锚点稳定不变，仅在跨轮或运行中途触发历史摘要折叠后自动按最新状态重算注入。
3. **改造 `CurrentAuthorization` 注入方式（`apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`）**：
   - `with_catalog()` 使用 `json.dumps(..., sort_keys=True)` 固定键序，并通过 `inject_turn_context(..., "platform_authorization", ...)` 注入到最新真实 `HumanMessage` 之前，彻底保持静态 `SYSTEM_PROMPT` 纯净不变，同时延续每轮实时鉴权新鲜度。
   - `validate_public_query()` 同步忽略临时上下文消息。
4. **为 `ToolOutputPruningMiddleware` 补充基于模型窗口的 `trigger_tokens` 阈值（`apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py`）**：
   - 新增共享辅助函数 `resolve_pruning_trigger_tokens(model)`（按模型 `max_input_tokens` 可用空间的 40% 计算阈值，缺省回退 `48,000` Token）；
   - `platform_assistant`、`eval_copilot`、`eval_diagnosis` 统一接入该阈值，在短中长度正常对话期间保持历史 `ToolMessage` 完整以最大化 KV Cache 复用，仅在上下文逼近长窗口阈值时自动开启滑动裁剪护航。

## 涉及文件

- `apps/runtime-service/src/runtime_service/middlewares/turn_context.py`（新增）
- `apps/runtime-service/src/runtime_service/middlewares/__init__.py`
- `apps/runtime-service/src/runtime_service/middlewares/working_memory.py`
- `apps/runtime-service/src/runtime_service/middlewares/tool_output_pruning.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py`
- `apps/runtime-service/src/runtime_service/services/platform_assistant/tools.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/agent.py`
- `apps/runtime-service/src/runtime_service/services/eval_diagnosis/agent.py`
- 相关测试：`apps/runtime-service/tests/test_platform_assistant.py`、`apps/runtime-service/tests/services/test_eval_experts.py`、`apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py`

## 验证结果

- **定向单测与前缀稳定性专项（45 passed）**：运行 `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/test_platform_assistant.py apps/runtime-service/tests/services/test_eval_experts.py apps/runtime-service/tests/services/eval_diagnosis/test_eval_diagnosis.py apps/runtime-service/tests/middlewares/test_tool_output_pruning.py -q`，全部 **45 passed**（含新增首轮免前缀、同轮工具循环 `_turn_anchor` 冻结、摘要压缩即时重建及三智能体 `ToolOutputPruningMiddleware.trigger_tokens` 验证）；
- **全量中间件与动态上下文回归（381 passed）**：运行 `apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/middlewares apps/runtime-service/tests/services/dearflow_agent/test_dynamic_context.py -q`，全部 **381 passed**；
- **文档规范校验**：运行 `apps/runtime-service/.venv/bin/python scripts/check_docs.py` 通过，无本地绝对路径违规。
