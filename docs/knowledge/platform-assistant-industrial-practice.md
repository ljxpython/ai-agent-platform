# 从“英文断流自言自语”到工业级排障助手：一次全链路改造实战

> 本文是[《工业级 Agent 的六大核心能力：从能聊天的 Demo 到稳健的生产系统》](industrial-agent-core-capabilities.md)的配套实践篇。
> 理论篇给出了六层工程底座的设计方法；这篇记录我们在 `ai-agent-platform` 中如何从一次真实的线上报错出发，揪出平台内置助手的五处工程短板并完成全链路工业级改造。

---

## 一、现场还原：同一个问题，两次截然不同的表现

一次线上发布后，用户在工作台运行 `dearflow_agent` 时遭遇失败，拿到了一份「故障诊断数据包」向平台内置助手求助。结果出现了非常割裂的两幕：

1. **第一轮对话**：助手没有直接给出中文结论，反而在气泡里吐出了一大段英文自言自语（诸如 *"Need maintainer to check raw exception... Hmm: two different model namespaces... I shouldn't over-interpret. I"*），最后直接断在孤零零的一个 `"I"` 字上。
2. **第二轮追问“结论是什么？”**：助手调用了内部诊断与日志工具，终于给出了正确的中文结论——Run 最终状态为 `error`，启动与第一次模型请求正常，第二次模型调用以 `model_call_failed`（`error_type=APIError`，`provider_status=null`）失败，未重试即结束。

随后我们直接核查生产 Worker 日志，锁定了这笔故障的真实根因：模型网关在 SSE 流式读取阶段（`openai/_streaming.py`）抛出 `openai.APIError: Upstream request failed`。因为是 HTTP 200 建立流之后在流式体内部中断，所以没有非 2xx 状态码（`provider_status=null`），最终落入了兜底码 `model_call_failed`。

对照线上日志与平台助手的代码，我们一下子看清了五个隐藏在背后的工程问题。

---

## 二、抽丝剥茧：平台助手的五个真实工程短板

### 1. 提示词与思考控制缺位，首轮就被英文带偏并截断
查看平台助手的 `SYSTEM_PROMPT` 发现，全文竟没有一条规则强制要求“必须全程使用简体中文输出”。当用户贴进来的诊断数据包夹杂大量英文字段时，默认绑定的 `DeepSeek-V4-Flash` 很容易切换成英文进行内部推演，把草稿吐进正文，甚至耗尽输出上限半路断流。

### 2. 前端多轮工具调用丢 token，且缺少推理折叠
排查前端 `usePlatformAssistantSession.ts` 时发现了两处致命缺陷：
- **状态机覆盖 bug**：只要历史对话中已经出现过非空的 `assistant` 消息，`values` 帧就会直接覆盖当前 `messages.value`。在多轮工具调用刚刚结束、列表末尾还是 `tool` 消息时，紧接着到来的 `messages` 流式 token 因为检测不到末尾 `assistant` 气泡而被静默丢弃。
- **没有分离推理与正文**：主聊天区（`transcript.ts`）早就实现了 `reasoning_content` / `<think>` 拆分和折叠卡片，而平台助手只做了粗暴的纯文本提取，思考草稿会直接裸露在回答气泡里。

### 3. 上下文管理处于“裸奔”状态
对比主 Agent（`dearflow_agent`）完备的上下文防线，平台助手当时只限制了单 Run 的调用步数与工具调用次数，**完全没有挂载**工具输出折叠中间件和滚动摘要压缩中间件，也没有开启 `context_recovery`。工具读取只有 `256000` 字节的一刀切硬熔断——超限直接抛错，长会话一旦顶破窗口就会整条 Thread 永久死锁。

### 4. 可观测只到“泛化错误码”，工具链效率低
出于隐私保护，`read_run_diagnostics` 和 `read_run_logs` 严格屏蔽了原始堆栈和异常文本。这导致助手面对 `APIError` + `provider_status=null` 时完全无法判断究竟是流式上游断流、TLS 失败还是 DNS 异常；同时排查一次故障需要依次调用多个单点工具，源码检索命中后也只往下读固定行数，经常漏掉命中行上方的函数签名。

### 5. 模型重试缺位
助手将 `max_retries=0` 传给了底层的模型构造器，但中间件链里又未装配 `RuntimeModelRetryMiddleware`。如果未开启多模型备用策略，遇到一次瞬时网络抖动就会直接失败。

---

## 三、五步工业级改造落地（不重复造轮子）

按照“优先复用平台现有成熟基础设施、严守信任与脱敏边界”的原则，我们在三个服务中实施了如下改造：

### 1. 锁定简体中文、思考控制与重试补齐（Runtime Service）
- **提示词升级**：在 [prompts.py](../../apps/runtime-service/src/runtime_service/services/platform_assistant/prompts.py) 增加强约束：全程使用简体中文分析与答复，严禁正文吐出英文推理草稿，必须先用一两句直给结论。
- **复用非思考配置与重试**：在 [agent.py](../../apps/runtime-service/src/runtime_service/services/platform_assistant/agent.py) 中复用 `dearflow_agent/modes.py` 的 `apply_reasoning(..., resolve_mode("flash"))`，对明确支持的 `ChatDeepSeek`（`deepseek-v4*`）关闭思考输出；同时挂载 `RuntimeModelRetryMiddleware(..., delegated=bundle.policy.enabled)`，在不与外层 `ModelResilienceMiddleware` 重复重试的前提下补齐单模型瞬时重试能力。

### 2. 无沙箱四层上下文防线与目标锚定（Runtime Service）
平台助手没有 Workspace 磁盘沙箱，不能直接使用需要文件落盘的 `ConversationOffloadingMiddleware`。我们在不重复造轮子的前提下搭起了四层防护：
1. **虚拟折叠**：接入现有的 `ToolOutputPruningMiddleware(keep_recent=4, min_chars=4096)`，在不改变持久 Checkpoint 且零额外 Token 消耗的情况下，每次请求前动态折叠更早的大体积 `ToolMessage`。
2. **内存级安全摘要 + 溢出自愈**：继承现有的 `PiiSummarizationMiddleware` 实现轻量的 `_InMemorySummarizationMiddleware`（跳过来无沙箱时无意义的磁盘落盘与告警，保留全部自动水位计算、PII 脱敏和 `ContextOverflowError` fallback 重试能力），配合中文压缩模板 `ASSISTANT_SUMMARY_PROMPT`；同时在 `ModelResilienceMiddleware` 开启 `context_recovery=True`。
3. **零成本目标锚定（`WorkingMemoryMiddleware`）**：在 [working_memory.py](../../apps/runtime-service/src/runtime_service/services/platform_assistant/working_memory.py) 中定义了保留 `DeltaChannel` 的 `AssistantState`（受 `PrivateStateAttr` 保护，仅存 Checkpoint 不污染公开输出），每轮以纯确定性正则与结构化提取更新 `original_goal`、`latest_user_intent`、`pinned_entities`、`verified_facts` 和 `open_gaps`（总预算 ≤1500 字符），并在每次模型调用前钉在系统提示末尾。哪怕对话经过数十轮摘要压缩，模型依然不会忘记第 1 轮的用户核心问题与关键编号。

### 3. 安全异常特征透传与聚合排障工具（Runtime + Platform API）
为了既守住“绝不暴露原始异常堆栈和敏感凭据”的底线，又让助手一步定位类似 `Upstream request failed` 的问题：
- **模式白名单替代原文透传**：在 [errors.py](../../apps/runtime-service/src/runtime_service/observability/errors.py) 新增 `classify_error_stage()`（区分 `stream_body`、`connect`、`response_timeout`、`response_status` 等阶段）和 `safe_error_summary()`——**绝不放行任意未识别文本**，仅把已知安全故障模式映射为固定短摘要（≤200 字符），并在 `diagnostics.py`、`query.py` 与 `platform-api` 的 `ModelFailure` / `logs.py` 白名单中同步透出。
- **一次聚合排障**：在 `platform-api` 与 `runtime-service` 新增 `inspect_incident` / `inspect_run_incident`，单次调用按已有 ACL 和撤权规则聚合 Run 快照、诊断摘要、持久化状态及优先筛选后的错误日志；日志源缺失时软降级，不拖垮诊断事实返回。
- **源码上下文切片**：改造 [materials.py](../../apps/platform-api/src/platform_api/modules/platform_assistant/materials.py)，让 `search_source` 命中关键字时从命中行前 25 行起切片，并附带 `next_line` 方便续读；在 [tools.py](../../apps/runtime-service/src/runtime_service/services/platform_assistant/tools.py) 优化超限提示，引导模型缩窄范围或翻页。

### 4. 前端流式修复与推理折叠（Platform Web）
- 在 [usePlatformAssistantSession.ts](../../apps/platform-web/src/modules/platform-assistant/composables/usePlatformAssistantSession.ts) 中复用主聊天区 `transcript.ts` 的 `contentItems` 与 `extractReasoningFromMessage`，抽取共享 `consumeAssistantStream()` 供普通对话与审批恢复共用，并修复多轮工具调用间隙 `values` 帧覆盖占位气泡导致丢 token 的问题。
- 在 [AssistantChatView.vue](../../apps/platform-web/src/modules/platform-assistant/components/AssistantChatView.vue) 新增独立折叠的「思考过程」卡片，并为新工具增加「一键排障」卡片摘要映射。

---

## 四、改造过程中顺手踩出的三个真实细节坑

写单元测试和联调时，有三个细节如果不是代码直接跑出来很容易疏漏：

1. **复合条件正则过滤的短路漏洞**：在 `logs.py` 扩展 `safe_error_summary` 字段白名单时，最初把特定字段规则和通用标识正则写成 `or` 并列，结果含敏感前缀且无空格的测试串（`https://...`）漏过了前一个条件却命中了后面的通用规则。测试第一时间抓出后，我们立刻改成了按字段名互斥的 `_is_safe_log_field()` 守卫。
2. **工作记忆提取截断了证据 UUID**：拼接工具事实字符串时若对整串做末尾截断，会把末尾的 `[证据:UUID]` 截成残缺片段，导致引用校验无法匹配。调整为“先保留完整 `[证据:UUID]` 标签，再截断描述正文”后问题彻底解决。
3. **`PrivateStateAttr` 与无文件 `StateBackend` 的兼容性**：`AssistantState` 使用 `PrivateStateAttr` 后字段会持久化在 `get_state().values` 中，但不会混入 `invoke()` 对外返回值；而 `DeepAgents` 的 `SummarizationMiddleware` 默认用 `StateBackend` 往 `state["files"]` 写入归档会触发 `KeyError: 'files'` 警告。通过轻量子类跳过无意义的磁盘落盘，既保留了完整的溢出自愈和历史保全能力，又保持了助手“无文件沙箱”的清晰边界。

---

## 五、本地与跨进程验证结果与当前边界

本轮改造完成后，在本地仓库执行了全套单元、模块契约及跨进程真实 HTTP 回调验证（所有数据均为实际命令输出）：

| 验证范围 | 验证命令 / 覆盖场景 | 实测结果 |
|---|---|---|
| Runtime 助手与跨进程联调 | `test_platform_assistant.py` + `test_platform_assistant_diagnostics_chain.py`（中文约束、思考禁用、工作记忆跨轮保持、`ContextOverflowError` 降级压缩重试、真实 TCP HMAC 签名聚合排障） | 20 passed（19 + 1） |
| Runtime 可观测回归 | `tests/observability/` 全套（含 `error_stage` 与白名单防 `CANARY` 泄露校验） | 189 passed |
| Platform API 助手与诊断 | `test_platform_assistant.py` + `test_platform_assistant_diagnostics.py` + `test_run_diagnostics.py`（含 `inspect_incident` 聚合、敏感摘要拦截与源码上下文切片） | 101 passed |
| Platform Web 前端 | `vitest run src/modules/platform-assistant/`（含多轮工具流式不断帧与推理折叠单测）、`vue-tsc --noEmit`、目标 ESLint、`vite build` | 9 文件 40 passed；typecheck 0 错误；lint 0 错误；生产构建成功 |
| 仓库文档一致性 | `python3 scripts/check_docs.py` | 通过 |

**客观边界说明**：上述通过项均为本地可控模型夹具、本地合成日志与跨进程本地 HTTP 联调结果；真实 PostgreSQL 审批持久化夹具、真实在线模型（`DeepSeek-V4-Flash`）、真实浏览器 E2E 点击与生产环境部署将在独立发布窗口中另行完成验收。

---

## 六、小结

这次改造再次印证了我们在理论篇里的判断：**让一个业务 Agent 从“偶尔好用”走向“工业级可靠”，靠的不是多写几百字玄学 Prompt，而是把异常分类脱敏、预算与重试韧性、无死锁上下文治理、目标锚定和前后端状态机同步这几件事老老实实做成基础设施。**
