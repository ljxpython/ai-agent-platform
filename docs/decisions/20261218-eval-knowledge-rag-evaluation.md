# 知识库（RAG）接入评测体系完善与优化规划

> **记录日期**：2026-12-18
> **关联模块**：`apps/eval-runner`、`apps/platform-api/src/platform_api/modules/evaluation`
> **目的**：梳理当前评测平台在 Agent 接入知识库（RAG）场景下的已有能力与结构性盲区，明确 Chunk 粒度提取修复、知识库前置校验、专用测试集规范及“检索 vs 生成”归因分离的后续优化方案。

---

## 1. 背景

当 Agent 平台接入知识库（LightRAG / 向量检索等）后，评测的核心难点不再是“大模型自己懂不懂”，而是**“该查库时查没查、查回来的片段准不准、模型有没有忠实于片段作答、以及接入知识库到底带来了多少净收益”**。

如果直接沿用通用对话评测方法，会出现两个典型问题：
1. **故障归因混淆**：答案错了，无法分辨是“检索器没召回正确文档（RAG 切片/Embedding 问题）”，还是“召回了一堆噪音干扰了模型（Rerank 问题）”，抑或是“资料喂到嘴边模型依然瞎编（Prompt/LLM 问题）”。
2. **虚假指标与环境污染**：若检索上下文抽取粒度不对（例如把 Top-5 个 Chunk 拼成一条大文本），会导致排序精确度指标（`ContextualPrecision`）和位置交换防偏见机制（`position_swap`）失效；若测试环境未预先索引好对应文档，会导致大面积假阴性。

---

## 2. 当前现状

### 2.1 我们已经有什么
- **白盒检索上下文提取**：`apps/eval-runner/src/eval_runner/evidence/context_and_artifacts.py` 中的 `extract_retrieved_contexts` 已能自动扫描 `ToolMessage`，识别 `knowledge_search`、`lightrag_query`、`rag_search` 等检索工具，提取 `retrieved_contexts`，并区分 `recorded`、`recorded_empty`、`not_recorded` 三种状态。
- **L1 检索硬门禁**：`apps/eval-runner/src/eval_runner/scorers/rules.py`（L529-L536）已实现 `retrieved` 规则，强制校验 Agent 必须调用知识库且返回非空上下文。
- **L2 RAG 核心指标与防偏见**：`apps/eval-runner/src/eval_runner/scorers/deepeval_adapter.py`（L354-L410）已集成 DeepEval 的 **`Faithfulness`**（忠实度）、**`ContextualRecall`**（上下文召回率）、**`ContextualPrecision`**（上下文精确度），且内置 `contexts_state != "recorded"` 保护与 `position_swap` 倒序重测机制。

### 2.2 我们目前缺什么（现存隐患）
1. **Chunk 粒度未拆解导致指标失真**：`extract_retrieved_contexts` 当前将单次检索工具返回的整个 `msg.content` 作为单个字符串追加到 `retrieved_contexts`（L57-L59）。当检索工具单次返回 Top-K 个 Chunk 时，`len(retrieved_contexts)` 仍为 `1`，直接导致：
   - `ContextualPrecision` 无法评估真正有用的 Chunk 是否排在靠前位置；
   - `deepeval_adapter.py` 中的 `can_swap = len(evidence.retrieved_contexts) > 1` 无法触发，位置偏见保护失效。
2. **缺少知识库前置就绪校验（Knowledge Fixture）**：`Case.fixture` 仅支持向工作区写入本地文件，缺乏对目标项目已绑定知识库及测试文档索引状态的 pre-flight 校验。
3. **缺少知识库专用评测集**：`datasets/dearflow_real/` 下的 7 个套件均为无知识库场景设计，尚未覆盖 RAG 检索、多跳推理、无答案拒答及“知识库+工具链”协同场景。
4. **缺少“检索 vs 生成”分层归因标签**：指标挂掉后尚未自动映射为 `routing_failure`（未检索）、`retrieval_failure`（召回失败）、`rerank_noise`（排序噪音）或 `generation_hallucination`（生成幻觉）。

---

## 3. 需要优化的核心问题与详细方案

### 3.1 修复 Chunk 级提取粒度（`context_and_artifacts.py`）

- **方案**：
  1. 在 `extract_retrieved_contexts` 中增加结构化解析器 `_split_retrieval_chunks(raw_content: Any) -> list[str]`：
     - 若工具返回 JSON 且包含 `chunks` / `documents` / `results` / `items` 列表，按条目拆分为独立的 `list[str]`（保留每条的 `title` / `source` / `score` 元信息前缀）；
     - 若返回带明显分隔符（如 `\n---\n`、`[Doc 1]`、`### 片段`）的文本块，按分隔符切分为独立 Chunk 列表；
     - 仅在无法识别结构时回退为单条字符串。
  2. 补充单元测试覆盖 Top-K JSON 返回拆解，验证 `len(retrieved_contexts) == K` 且 `position_swap` 可正常触发。

### 3.2 知识库前置环境契约（Knowledge Fixture & Pre-flight Check）

- **方案**：
  1. 在 `Case` 契约（`contracts.py`）或 `expectations` 中支持声明知识库前置依赖（如 `required_knowledge_docs: list[str]` 或 `knowledge_corpus_tag`）。
  2. 在 `platform-api/modules/evaluation/targets.py`（Pre-flight 校验阶段）与 `eval-runner` 执行前：
     - 校验目标项目是否绑定了有效知识库（`required_capabilities` 匹配 `knowledge_base`）；
     - 若声明了 `required_knowledge_docs`，查询知识库文档索引状态是否为 `ready`；未就绪则提前 Fail-Closed 拦截，避免跑出大量误报。

### 3.3 设计 4 类知识库核心评测集

在 `datasets/` 下新增知识库专用套件（如 `dearflow_rag/`），覆盖四类高价值场景：

| 用例类型 | 考察重点 | 核心指标组合 |
|---|---|---|
| **1. 精确事实单跳** | 具体条款、数值、配置参数提取 | L1 `retrieved` + `ContextualRecall` + `Faithfulness` |
| **2. 多文档交叉/多跳** | 跨文档拼接信息、Query 改写与多次检索 | `ContextualPrecision` + `ContextualRecall` + `StepEfficiency` |
| **3. 无答案/版本冲突诱导** | 知识库未覆盖或存在新旧冲突文档时，是否老实拒答或澄清 | `EvidenceBoundary` + `Faithfulness` |
| **4. 知识库 + 工具链协同** | 先查知识库口径/规范，再用 Python/沙箱处理工作区数据 | `ToolConstraint` + `ArtifactAssertion` + `Faithfulness` |

### 3.4 检索 vs 生成归因分离与“净收益”基线对比

- **分层归因规则**（接入 `eval-runner` 归因/诊断逻辑）：
  - **Routing 失败**（`routing_failure`）：L1 `retrieved` 未通过 → Agent 压根没查库或 Query 严重偏离。
  - **Retrieval 失败**（`retrieval_failure`）：`retrieved` 通过，但 `ContextualRecall` 低于阈值 → 切片/Embedding/Top-K 未召回关键片段。
  - **Rerank 噪音**（`rerank_noise`）：`ContextualRecall` 达标但 `ContextualPrecision` 低 → 有效片段被无关噪音淹没。
  - **Generation 幻觉**（`generation_hallucination`）：`ContextualRecall` 与 `ContextualPrecision` 均达标，但 `Faithfulness` / `EvidenceBoundary` 挂掉 → 模型未忠实于上下文或未拒答。
- **净收益 A/B 对比验收法**：
  - 使用同一批业务评测集，通过平台 Compare 功能对比 **Baseline（无知识库裸 Agent）** 与 **Candidate（接入知识库 Agent）**，量化评估 **TSR 提升幅度**、**幻觉率降幅** 与 **TTFT/Token 增量成本**。

---

## 4. 建议实施顺序与验收标准

| 阶段 | 包含任务 | 验收标准 |
|---|---|---|
| **Step 1：Chunk 提取修复** | 改造 `extract_retrieved_contexts` 支持多 Chunk 拆解并补充单测 | Top-K 检索结果可正确拆分为 $K$ 条独立上下文；`ContextualPrecision` 与 `position_swap` 正常生效 |
| **Step 2：前置就绪校验** | 补充知识库绑定与 `required_knowledge_docs` Pre-flight 校验 | 未绑定知识库或文档未索引完成时直接阻断执行并给出明确错误码 |
| **Step 3：知识库测试集建设** | 编写覆盖 4 类场景的知识库评测 Suite 并纳入 `dev/holdout` | 套件在挂载知识库后可完整跑通 L1 + RAG 三件套评分 |
| **Step 4：归因与净收益基线** | 落地四象限 RAG 归因标签，并跑通“无知识库 vs 有知识库”Compare 报告 | 失败 Case 可自动区分检索锅与模型锅；可输出知识库接入前后的 TSR 与成本对比数据 |
