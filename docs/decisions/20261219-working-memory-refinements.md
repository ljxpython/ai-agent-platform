# WorkingMemoryMiddleware 确定性工作记忆后续优化提案

- **状态**：待立项（Proposed）
- **日期**：2026-12-19
- **关联决策**：
  - [20261218-agent-context-and-checkpointing-audit.md](./20261218-agent-context-and-checkpointing-audit.md)
  - [20261216-message-storage-and-memory-architecture.md](./20261216-message-storage-and-memory-architecture.md)
- **关联源码**：
  - 公共工作记忆底座：`apps/runtime-service/src/runtime_service/middlewares/working_memory.py`
  - 主助手工作记忆配置：`apps/runtime-service/src/runtime_service/services/dearflow_agent/working_memory.py`
  - 诊断专家工作记忆配置：`apps/runtime-service/src/runtime_service/services/eval_diagnosis/working_memory.py`

---

## 1. 背景与当前限制

当前 `WorkingMemoryMiddleware` 采用**零大模型调用、纯正则与规则回调函数**的确定性方案，在多轮对话与上下文折叠后能够低成本地锚定用户初始目标、关键 ID/路径及核心工具事实。但在长期多轮、复杂工具调用场景下，代码审计发现以下 4 项可改进的工程短板：

1. **`open_gaps` 只进不出（过期报错残留）**：`ToolMessage.status == "error"` 写入 `open_gaps` 并随 `existing["open_gaps"][-4:]` 跨轮继承；当后续同一工具（如 `execute`、`edit_file`）重试成功时，旧报错记录不会自动消解，导致多轮便利贴中仍残留已修复的历史错误。
2. **重复操作挤占额度**：`append_unique()` 仅做精确字符串去重。对同一文件多次调用 `edit_file` / `write_file`（返回文案略有差异）会连续占用 `verified_facts`（默认继承上限 6 条）与 `1500` 字符总预算，将更早步骤的关键结论（如 `deploy_preview` URL 或 `parse_document` 摘要）挤出窗口。
3. **`original_goal` 切换与实体提取规则较死板**：
   - `original_goal` 锁定首条用户消息，除非用户输入精确命中 `reset_markers`（如 `"新任务"`、`"换个任务"`），否则在同一线程内自然切换话题时仍强锚定旧目标。
   - `pinned_entities` 默认主要识别英文前缀 UUID（`project_id`、`run_id` 等）及 `/workspace/...` 路径，对中文业务名称、表名、函数名缺乏覆盖。
4. **全量消息重扫与子代理可见性边界**：
   - `extract_working_memory()` 每次触发均遍历当前 `messages` 中的全部 `ToolMessage` 进行正则匹配，长对话下存在冗余扫描。
   - `PrivateStateAttr` 保证主图工作记忆不泄露给子代理，同时子代理内部执行过程产出的路径/事实不会自动汇总进主图 `working_memory`。

---

## 2. 约束原则（不可违背）

- **保持零 LLM 调用**：不得为解决上述边缘问题而引入额外的模型摘要或实体抽取调用，避免破坏当前微秒级耗时、零 Token 开销与确定性优势。
- **保持 Checkpoint Schema 兼容**：状态字段继续使用 `PrivateStateAttr`，不改变对外的 API 输出契约与数据库结构。

---

## 3. 拟定优化方案（按优先级）

| 优先级 | 优化项 | 具体做法 | 涉及位置 |
|---|---|---|---|
| **P1** | **同工具成功自动消解 `open_gaps`** | 在 `_extract_dearflow_facts`（及可选底座 helper）中，当某工具（如 `execute`、`deploy_preview`）最新 `ToolMessage` 成功返回时，移除 `open_gaps` 中对应 `error:<tool_name>:` 的过期条目（或按工具+路径维度消解）。 | `services/dearflow_agent/working_memory.py` |
| **P1** | **同类文件操作按路径合并覆盖** | 对 `write_file` / `edit_file` 等按目标路径覆盖语义替换 `verified_facts` 中的旧条目，只保留该路径最新一条状态摘要，释放有限的 `6` 条 / `1500` 字符配额。 | `services/dearflow_agent/working_memory.py` |
| **P2** | **增量游标扫描** | 在 `working_memory` 私有状态内记录已处理到的最后一条消息 ID/索引（`_last_scanned_msg_id`），`before_agent` / `after_model` 仅增量扫描新增 `ToolMessage`（发生 `SummaryMessage` 折叠时回退全扫）。 | `middlewares/working_memory.py` |
| **P3** | **语义目标漂移与只读发现按需扩展** | 评估结合更宽泛的意图切换信号与关键只读工具（如 `kb_search`、`grep` 命中摘要）的可选提取规则；跨子代理重要产出由子代理返回主图后的 `ToolMessage` 摘要按需提取。 | `middlewares/working_memory.py`、`services/*/working_memory.py` |
