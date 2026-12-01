# AI 出题专家与 AI 诊断专家工业级改造项目

## 业务过程与当前痛点

在独立评测中台（`EvaluationStudioPage`）中，用户分别通过「AI 出题专家（`eval_copilot`）」将业务需求、上传材料或真实线上会话转化为带白盒断言的评测用例并一键发起试跑；通过「AI 诊断专家（`eval_diagnosis`）」聚合整场打擂失败聚类、穿透清洗后的 MLflow Trace 与跨服务日志，输出可复制的结构化改造方案并与研发多轮权衡讨论。

对照平台助手已完成沉淀的工业级 Agent 底座及各服务开发规范，目前这两个专家在多轮长会话、异常韧性和前端流式交互上存在七个明显短板：

1. **无上下文防溢出保护**：`eval_copilot` 与 `eval_diagnosis` 均未挂载 `ToolOutputPruningMiddleware`、无沙箱滚动摘要中间件，且 `ModelResilienceMiddleware` 未开启 `context_recovery=True`。两类专家高频读取长资料、考题全集、12,000 字符 Skill 或 Trace 瀑布流，极易在多轮后触发 `context_too_long` 并导致整条会话永久死锁。
2. **多轮对话目标漂移风险**：两专家天然面向多轮迭代（出题→试跑→修题；聚类→深挖 Span→比对基线→权衡优化），缺少独立于消息流的持久化工作记忆，长对话压缩后容易丢失 `suite_id`、`case_key`、`baseline_run_id`、`trial_run_id` 或用户最初的出题/优化约束。
3. **思考控制与单模型重试缺位**：两专家仍直接调用 `build_model(..., max_retries=0)`，既未对 `DeepSeek-V4` 做思考行为控制，也未挂载 `RuntimeModelRetryMiddleware`（未启用备用策略时单次抖动即失败）；Prompt 中未显式禁止正文泄漏英文内部推演草稿。
4. **前端流式覆盖、推理未折叠与中断漏解析**：`apps/platform-web/src/services/evaluation/studio.ts` 自行实现了一套 `extractTextBlocks` 与 SSE 解析，未复用主聊天区 `transcript.ts` 的 `reasoning` / `<think>` 拆分能力；`values` 帧直接覆盖 `fullText` 在多轮工具间隙易造成前跳覆盖或缺失推理折叠；`respondExpertInterrupt` 仅解析 `eval_copilot` 候选卡而漏掉 `eval_diagnosis` 优化方案卡。
5. **`probe` 与执行图 State Schema 不一致**：`eval_diagnosis/agent.py` 的 `probe` 分支未声明 `state_schema=DeepAgentState`（而执行分支声明了），`eval_copilot/agent.py` 同理需对齐共享状态结构（保留 `DeltaChannel`）。
6. **代码重复与单文件膨胀**：`eval_copilot/agent.py` 单文件达 906 行，与 `eval_diagnosis/tools.py` 重复实现了完全一致的 `eval_internal_post` 和安全计算器逻辑；且静态硬编码了 `_GRAPH_KNOWN_TOOLS`，未复用平台 `runtime/capabilities.py` 权威注册表与新沉淀的 `error_stage`/`safe_error_summary` 诊断能力。
7. **专家自身回归门禁缺失**：缺少针对长上下文裁剪/溢出恢复、多轮实体目标锚定、中文与结构化 JSON 卡输出合规率及前端推理折叠的自动化回归用例。

## 总体目标与复用原则

本项目坚持**不重复造轮子**、**严格遵守各子项目开发规范**的原则，将 `platform_assistant` 与 `dearflow_agent` 验证成熟的工业级基础设施下沉复用至 `eval_copilot` 与 `eval_diagnosis`：

- **抽取共享组件**：沉淀公共无磁盘摘要中间件（`InMemorySummarizationMiddleware`）、可配置实体/目标锚定 `WorkingMemoryMiddleware`、评测专家共享内部 HTTP/计算器/Skill 读取基础模块，以及前端共享推理折叠组件。
- **双专家全面升级**：补齐语言/思考控制、重试与上下文四层防线、`probe` 与执行图 State 对齐、以及 `error_stage` / `safe_error_summary` 联动排障。
- **前端流式与渲染统一**：复用 `transcript.ts` 消除 `studio.ts` 重复解析逻辑，支持多轮不丢帧、`reasoning` 折叠及 `respondExpertInterrupt` 双专家结构化卡片渲染。

**当前状态：** 部分完成（partial；一期 `Task 1–4` 已完成验收并随主线部署上线；二期「诊断专家预算软收口与取证提效」`Task 5–7` 本地实现及 Runtime `272` 项 / API `24` 项自动化回归已通过，`Task 8` 真实模型全栈/`sshmy1` 复测待授权发布或联调后完成）。唯一任务进度来源见 [tasks.md](tasks.md)。

> **关联排查实战文档**：[AI 评测专家排障实战手册：从前端报错到 Trace、日志与源码契约的四层定位法](../../knowledge/eval-diagnosis-troubleshooting-playbook.md)

## 文档导航

| 文档 | 用途 |
|---|---|
| [plan.md](plan.md) | 架构复用设计、双专家差异化取舍、二期优化方案与待确认边界 |
| [tasks.md](tasks.md) | 唯一任务清单、验收条件、涉及位置与实施进展（一期 Task 1–4 + 二期 Task 5–8） |
| [verification.md](verification.md) | 阶段验证计划、跨服务契约与端到端整体验收标准 |
