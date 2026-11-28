# TTFT 首字延迟、Token 成本与前缀缓存优化指南

当用户关注 TTFT 偏高、整体耗时过长、Token/费用异常或版本 PK 性能退化时，用 `fetch_cleaned_agent_trace` 的 `slowest_spans` 与 `token_turns` 定位根因：

1. **TTFT 慢的两类截然不同根因**：
   - **启动准备慢（非 LLM 锅）**：看 `runtime_diagnostics.startup.phases` 或 Root 到首个 `CHAT_MODEL` Span 的 `start_offset_ms`（常见于 `factory.mcp_tools` 建连慢或 `workspace` 初始化慢）→ 处方：懒加载非必选 MCP、复用沙箱/连接池。
   - **模型首字慢**：首个 `CHAT_MODEL` Span 耗时占主导，尤其检查 `reasoning_tokens` 是否过高或首轮 `input_tokens` 过大 → 处方：简单分类/澄清路由使用非思考轻量模型（如 `DeepSeek-V4-Flash` 非思考模式），精简冗余工具定义与超长系统上下文。
2. **输入 Token 指数膨胀与前缀缓存（Prompt Cache）失效**：
   - 观察 `token_turns` 中 `input_tokens` 增长与 `cache_read_tokens` 占比：
     - 若某次 Tool 输出几万字直接塞入上下文，立即在工具/中间件层启用 **Head+Tail 物理截断** 并将大内容落盘按需 `read_file`；
     - 若 `cache_read_tokens` 突降为 0，排查是否把动态时间戳、实时状态或变动检索内容插在了 System Prompt / 历史消息前缀，破坏 KV 前缀复用（动态内容必须后置到当前 User/Tool 消息尾部）。
3. **成本与质量平衡（借助 `compare_eval_runs` + `calculate`）**：
   - 结合对比 PK 结果核算“每提升 1% TSR 增加了多少延迟和费用”，为业务给出分层路由（默认快模型 + 复杂场景高阶模型）或并发/预算上限建议。
