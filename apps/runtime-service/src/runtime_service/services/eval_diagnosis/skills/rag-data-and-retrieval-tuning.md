# 知识库数据治理与检索调优指南（Data Gap vs Retrieval Gap）

当 `Faithfulness`、`ContextualRecall`、`ContextualPrecision` 或 `retrieved` 异常时，结合 `RETRIEVER` Span 与 `retrieved_contexts` 按以下决策树处方：

1. **先判是否真的做了检索**：
   - 检查 `contexts_state` 与 Trace 中是否存在 `RETRIEVER` / `search_knowledge` Span；若未触发检索，先排查 `reasoning_gap`（触发词缺失或工具描述不清），不要误调向量库参数。
2. **确认为 `data_gap`（库里压根没这条知识或表达残缺）**：
   - 处方：① 补齐标准业务规则文档或 QA 语料；② 把复杂跨页合并表格转为规范 Markdown 键值对或独立条目；③ 确保业务口语别称/缩写（同义词）出现在文档标题与摘要段。
3. **确认为 `retrieval_gap`（库里有但没召回 / 排序靠后）**：
   - **召回率低（`ContextualRecall` 低）**：
     - 调小或重划分 Chunk（兼顾语义完整与粒度，如 400–800 tokens + 15% overlap），或采用父子文档索引（小块检索、大块送入 LLM）；
     - 在检索前增加 **多轮指代消解 / Query 改写**（把“那它能退吗？”改写为“超过 7 天的已拆封生鲜订单退货政策”）；
     - 启用 **BM25 关键词 + 向量混合检索（Hybrid Search）**，避免精准工单号、错误码或专有名词被纯向量检索漏掉。
   - **精确率低（`ContextualPrecision` 低 / 噪声片段挤占前排）**：
     - 适当扩大粗排 `Top-K`（如 5 → 15）后接入 **Cross-Encoder Rerank 重排**取 Top-5；
     - 核查 Metadata 过滤条件（版本、类目、有效期）是否缺失或过严。
4. **`Faithfulness` 低（检索到了却胡编）**：
   - 在生成 Prompt 增加强依据约束：“仅依据 `<context>` 中的事实作答；若上下文未提及，明确回答未查到对应依据，禁止补全常识数字”。
