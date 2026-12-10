# DearFlow 长期记忆遗忘机制与后续演进决策备忘

- **状态**：已达成共识，后续按需排期（Proposed）
- **日期**：2026-12-10
- **关联变更**：[20261210-dear-memory-implicit-extraction.md](../../apps/runtime-service/docs/changes/20261210-dear-memory-implicit-extraction.md)
- **关联源码**：
  - 长期记忆存储与生命周期：`apps/runtime-service/src/runtime_service/services/dearflow_agent/memory.py`
  - 淘汰与去重策略：`apps/runtime-service/src/runtime_service/services/dearflow_agent/eviction.py`
  - 隐式提取与召回中间件：`apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/memory.py`
  - 双池 MMR 召回排序：`apps/runtime-service/src/runtime_service/services/dearflow_agent/relevance.py`

---

## 1. 当前结论：暂不引入“长期记忆多条 LLM 压缩合并”

当前记忆系统已具备三层基础遗忘与防膨胀能力：
1. **容量优先级淘汰**：`facts` 与 `candidates` 各自以 100 条为上限，超限由 `evict_lowest_priority_items` 按受保护类别、用户确认状态、最近更新时间自动淘汰边缘记忆。
2. **TTL 过期过滤**：`FactInput` 支持 `expires_at` 字段，读取与写入时通过 `visible()` 自动屏蔽过期条目。
3. **主动遗忘防复活**：用户删除或拒绝的事实指纹记录于 `deleted_digests`（上限 1000 条），防止后续从旧会话中重复提取。

同时，单次注入已通过双池 MMR 严格限制在 **10 条 / 4000 字符** 以内，不会因库内记忆增长而撑爆上下文。若强行引入后台 LLM 将多条记忆压缩合并为摘要，反而会破坏单条记忆的 `quote` 原文依据、`source_thread_id` 溯源与独立撤回能力，且容易在摘要中丢失精确版本号等关键细节。因此现阶段**明确不做多条长期记忆的自动 LLM 压缩合并**。

---

## 2. 后续优先补齐的两项轻量级改进

1. **新旧事实冲突覆盖（Contradiction Resolution）**：
   - **痛点**：当用户在不同时期表达了相互覆盖的事实（如先称使用 MySQL，后称已全量迁移至 PostgreSQL 15），当前系统会将两者作为独立事实并存，可能导致后续推理混淆。
   - **方向**：在候选入库或人工确认环节增加冲突提示/自动替代能力，支持将旧事实标记为过期或直接替换，优先于“多条压缩”。

2. **用活 `expires_at` 实现时效性自动遗忘**：
   - **痛点**：当前代码与存储层已支持 `expires_at`，但后台抽取 Prompt 尚未引导模型为短期/时效性信息填充该字段，导致短期信息仍长期占用 100 条有效事实配额。
   - **方向**：在抽取 Prompt 中增加规则，对明确带有时间窗口的事实（如短期出差、阶段性排期）自动推算并写入 `expires_at`，到期自动淡出。
