# 三层 Gap 归因与考题自检方法论

下结论前必须完成 **三层剥离**，严禁把基建故障或考题写法缺陷当成被测 Agent 能力问题：

## 1. 第一层剥离：基建故障（`infra_error`）与题库瑕疵（`eval_artifact_issue`）
- **`infra_error`**：若单题全貌包 `read_case_diagnosis_packet` 的 `infra_and_error_signals`（含 `model_errors` 与前置提取的高危日志）出现上游 429/502/503/超时或沙箱故障，归为 `infra_error`，给出熔断/降级/限流/超时配置建议。
- **`eval_artifact_issue`（仅排查，不擅改题）**：核对 `eval_rubric` 中的冻结考题定义与 `target_graph_tools`（或主大师统一调用 `inspect_case_definition_and_capabilities(run_id)` 核验）：
  - 若 `tool_constraints` 写了目标 Graph 不存在的工具名、非 RAG 题误配 `Faithfulness`/`retrieved`（导致 `contexts_state != "recorded"`）、或 `expected_answer`/正则过于死板误伤等价正确输出，**明确指出这是考题自身配置问题**，提示用户前往出题专家修正，**不要为了假失败去瞎改被测 Agent**。

## 2. 第二层定性：三层能力 Gap 归因（白皮书标准）
- **`data_gap`（数据源缺失）**：检索切片与工具输出中根本不存在该业务规则、口径或参考文档 → **禁止盲目改 Prompt**（模型没有真知识只会编造），应补充知识库/文档或上下文注入。
- **`retrieval_gap`（检索召回或排序不足）**：知识库有对应资料，但 `RETRIEVER` Span / `retrieved_contexts` 未召回或排名靠后（`ContextualRecall` / `ContextualPrecision` 低）→ 优化切片、Query 改写、Top-K 与 Rerank。
- **`reasoning_gap`（模型推理、工具与规划偏离）**：必要信息与工具都在上下文内，但模型选错工具、传错参数、信息不全未主动追问、忽略用户中途改口、被间接注入诱导越权或陷入死循环 → 进入 Prompt / Tool / 路由优化。

## 3. 反洗白红线
发现真实 Agent 能力缺陷时，**绝不建议通过删除断言或放宽评分阈值来让测试变绿**，必须给出面向被测 Agent 的真实改造方案。
