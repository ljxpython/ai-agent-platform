# 2026-12-10 DearFlow 隐式长期记忆提取与范围收敛

## 背景

`dearflow_agent` 在开启自动候选提取后，主模型容易在普通对话中主动调用 `manage_memory` 直接写入已生效事实（递增 `epoch` 导致后台提取跳过），且后台 `store.propose` 将 `scope="project"` 候选静默丢弃、缺乏丢弃原因日志与上轮指代上下文，导致隐式候选提取命中率过低。

## 改动内容

1. **收敛显式记忆工具边界**：在 `prompts.py` 与 `tools/memory.py` 中约束主模型仅在用户明确要求记住、修改、删除或审核记忆时调用 `manage_memory`，日常表达交由后台中间件进入待审核候选区。
2. **放开项目级候选与容错**：在 `memory.py` 的 `propose` 中放行 `scope in {"personal", "project"}`，为 `quote` 增加空白字符归一化兜底匹配，并在候选被过滤时输出结构化 `memory_candidates_dropped` 日志。
3. **补充上轮 AI 摘要指代消解**：在 `middleware/memory.py` 中安全截取上一条 `AIMessage` 前 300 字符作为 `<prior_assistant_context>` 只读指代参考（仍强制事实 `quote` 源自 `HumanMessage`）。

## 涉及文件

- `apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py`
- `apps/runtime-service/src/runtime_service/services/dearflow_agent/tools/memory.py`
- `apps/runtime-service/src/runtime_service/services/dearflow_agent/memory.py`
- `apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/memory.py`
- `apps/runtime-service/tests/services/dearflow_agent/test_memory_contract.py`

## 后续演进建议（暂不实施）

详细架构决策见 [DearFlow 长期记忆遗忘与冲突消解演进决策](../../../../docs/decisions/20261210-dear-memory-eviction-and-conflict.md)，后续优先补齐两项轻量级改进（暂不引入后台多条 LLM 压缩合并）：

1. **新旧事实冲突消解（Contradiction Resolution）**：当新提取或新确认的事实否定/替代已有事实（如技术栈迁移）时，支持识别冲突并提示替换或使旧条目标记失效，避免新旧事实并存误导推理。
2. **激活 `expires_at` 时效性遗忘**：`FactInput` 已预留 `expires_at` 字段，后续在后台抽取提示词中引导模型为明确具备时间窗口的临时事实（如短期出差、阶段性任务）自动填充过期时间，到期自动淡出而不占用 100 条长期配额。
