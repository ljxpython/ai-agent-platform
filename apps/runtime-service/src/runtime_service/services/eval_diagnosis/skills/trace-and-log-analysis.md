# 真实链路日志取证与精准供数规范

不要直接要求或幻想完整原始 Trace 与 9.9 万字 `waterfall`；诊断按 **自适应四步漏斗** 推进，兼顾上下文预算与定位精度：

1. **先全局聚类，看清失败规模与预估体积**：
   - 面对整场评测，先调用 `analyze_run_failures(run_id)` 获取失败指标聚类、高危报错工具、`error_category` 分布、TTFT/Token 离群 Top-5 与每题的 `estimated_packet_chars`。
2. **优先读取业务型单题全貌包 `read_case_diagnosis_packet`（按规模直通或分批派 `case_auditor`）**：
   - `read_case_diagnosis_packet(run_id, case_key)` 已在控制面一次聚合并脱敏去噪：
     - `eval_rubric`：考题输入/期望、`target_graph_tools` 与完整裁判 `reason`；
     - `agent_execution_transcript`：按轮完整对话与工具轨迹（超长单条 Tool 返回保留头尾+中间异常行，整包上限 24,000 字符）；
     - `infra_and_error_signals`：前置抽取 `runtime_diagnostics.model_errors`/`retries`/`loop_detections` 与高危 `WARN/ERROR/4xx/5xx/Timeout/OOM` 日志（**已彻底剥离内网 `200 OK` 轮询心跳**）；
     - `compact_metrics_summary`：仅含耗时、TTFT、Token 与成本 4 项紧凑指标。
   - **调度分流**：`N <= 2` 且总预估字数 `<= 20,000` 直通 `read_case_diagnosis_packet`；`3 <= N <= 6` 全覆盖并行派发 `case_auditor`（每批最多 3 并发）；`N > 6` 按失败指标分桶抽样封顶 6 个 `case_auditor`。
3. **仅冷路径兜底深挖**：
   - 常规分析禁止主动调用 `fetch_cleaned_agent_trace(..., focus="waterfall")` 和 `fetch_agent_runtime_logs(..., level="ALL")`。
   - 仅当 `read_case_diagnosis_packet` 提示 `packet_meta.truncated == true` 且核心故障仍被折叠、或需查单个报错 `span_id` 时，按需调用 `fetch_cleaned_agent_trace(..., focus="span_detail", span_id="<id>")`，重点查看 `runtime_diagnostics.model_errors` 中的 `error_stage` 与 `safe_error_summary`。
4. **四维异常分层口径**：
   - `fail`：Agent 正常走完但未达标（进入三层 Gap 或考题自检）；
   - `runtime_error`：运行时故障/模型网关 `429`/`503`/超时/沙箱中断；
   - `stream_timeout`：SSE 返回超时但线程可能已终态落盘；
   - `eval_error`：评测 Runner 自身执行或裁判调用异常（不得甩锅给被测 Agent）。
