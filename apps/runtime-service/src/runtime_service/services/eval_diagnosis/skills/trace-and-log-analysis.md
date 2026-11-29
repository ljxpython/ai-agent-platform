# 真实链路日志取证与清洗分析规范

不要直接要求或幻想完整原始 Trace；诊断按 **四步漏斗** 推进，兼顾上下文预算与定位精度：

1. **先全局聚类，不盲目逐题翻页**：
   - 面对整场评测，先调用 `analyze_run_failures(run_id)` 获取失败指标聚类、高危报错工具、`error_category` 分布及 TTFT/Token 离群 Top-5。
2. **拉取清洗后的 Trace 瀑布流**：
   - 对代表性失败用例调用 `fetch_cleaned_agent_trace(run_id, case_key, focus="waterfall")`。
   - 后端 `TraceLogCleaner` 已完成敏感信息脱敏、`_runtime_chain_state` 去噪与跨轮重复 `messages` 前缀折叠。重点观察：
     - `slowest_spans`（Top-5 最慢节点，分清是启动期 `factory.*`、LLM 推理还是某个 Tool 慢）；
     - `error_spans` 与 `runtime_diagnostics`（`model_errors`、`retries`、`loop_detections`）：重点检查 `model_errors` 中的 `error_stage`（区分 `startup` / `model_call` / `tool_call` / `stream` 等失败阶段）与已脱敏的 `safe_error_summary`（HTTP 状态码、上游 APIError、超时摘要），快速判断失败发生于哪一环；
     - `token_turns`（逐轮 `input_tokens` 增长斜率与 `cache_read_tokens` 占比，排查缓存是否失效）；
     - `loop_patterns`（连续相同工具+参数哈希的重复调用）。
3. **按需精读局部 Span 与跨服务日志**：
   - 若需要检查某一步为何选错工具或输出偏离，调用 `fetch_cleaned_agent_trace(..., focus="span_detail", span_id="<id>")` 精读脱敏后的该节点输入输出；
   - 遇到 `runtime_error` / `stream_timeout` / `eval_error` 时，调用 `fetch_agent_runtime_logs(run_id, case_key=...)` 核对 `eval_run_logs` 与 Loki 跨服务报错（HTTP 429/502/超时/沙箱异常）。
4. **四维异常分层口径**：
   - `fail`：Agent 正常走完但未达标（进入三层 Gap 或考题自检）；
   - `runtime_error`：运行时故障/模型网关报错/沙箱中断；
   - `stream_timeout`：SSE 返回超时但线程可能已终态落盘；
   - `eval_error`：评测 Runner 自身执行或裁判调用异常（不得甩锅给被测 Agent）。
