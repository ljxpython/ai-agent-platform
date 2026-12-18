# 企业级 Agent 可观测性、评估体系与延迟成本优化（理论篇）

> **系列定位**：企业级生产 Agent 架构设计系列 · 第五篇（观测、评估与性能成本）
> **上一篇**：[enterprise-agent-tools-and-security-theory.md](./enterprise-agent-tools-and-security-theory.md)
> **项目实践篇**：[enterprise-agent-observability-evals-and-cost-practice.md](./enterprise-agent-observability-evals-and-cost-practice.md)

---

## 1. 引言：没有 Trace 与 Eval，上线就是在闭眼开泥头车

传统后端报错能靠堆栈定位到第几行；Agent 翻车往往是概率性的——改了一行 Prompt 修好 A 场景，却悄悄弄崩了 B、C、D 三个场景。同时，如果不做分级路由与缓存优化，Agent 动辄数十秒的首字延迟（TTFT）与高昂 Token 账单也会让产品失去商业可用性。

企业级系统必须将**全链路 Trace（还原现场）**、**离线/在线 Eval（数据飞轮）**与**延迟/成本工程（分级路由与缓存）**打通成闭环。

---

## 2. 模块一：全链路版本化 Trace

Agent 的 Trace 不是普通的单层 HTTP 日志，而是一棵**带版本指纹的 Span 树（Span Tree）**：

1. **Root / Run Span**：必须记录**配置版本指纹**（`prompt_version` / `prompt_hash`、`model_id`、`policy_hash`、`tools_schema_hash`）、终局状态（`stop_reason`、`fallback_tier`）与汇总账单（`total_steps`、`input/output/cache_read_tokens`、`cost_usd`）。没有版本指纹，就无法归因性能波动。
2. **LLM Span**：输入 Token 数与上下文占用率、TTFT、生成耗时、`finish_reason`、是否触发重试或备选切换。
3. **Tool Span**：工具名、校验前/后参数、`status`（`success` / `error` / `timeout` / `hitl_rejected`）、执行耗时与输出体积。
4. **Guardrail / Context Span**：记录触发的护栏动作（死循环警告、超时收尾注入、历史输出折叠、Schema 修复重试）。

**生产级 Trace 三大铁律**：
- **异步非阻塞 + Fail-Soft**：遥测写入必须走后台队列与批量 Flush；上报通道故障或队列满时直接丢弃并记本地日志，**绝不阻塞或拖垮主业务流**。
- **先脱敏再落盘**：进入 Trace 前统一剥离 API Key、Authorization、Cookie 与个人敏感信息（PII）。
- **大字段外置引用**：超长工具输出仅在 Trace 中保留前 1~2KB 预览与文件指针。

---

## 3. 模块二：离线 + 在线 Eval 数据飞轮

### 3.1 黄金测试集（Golden Dataset）分层构建
不要一开始追求大而全，先攒 **50~200 条高纯度用例**，按 **50% / 30% / 20%** 切分：
- **核心主路径（50%）**：高频刚需场景（直答、多步串并行工具、多轮追问）。
- **对抗与边界（30%）**：工具返回空/500/超时、信息缺失应反问而非瞎编、Prompt Injection 与越权测试。
- **线上事故回归集（20%）**：每次线上修完真实 Bug，脱敏固化进回归集，确保同一坑绝不踩第二次。

### 3.2 混合裁判机制与 Fail-Closed 发布门禁
- **L1 确定性代码裁判（Code Grader，快、准、0 成本）**：校验输出 Schema、物理产物（JSON/CSV/文本）、工具调用轨迹（必调工具是否命中、禁止工具是否零调用）、步数与预算上限。**安全指标必须实行一票否决（Safety Veto）**。
- **L2 大模型裁判（LLM-as-a-Judge）**：评估回答对工具证据的忠实度（防幻觉）与复杂 Rubric 完成度；固定裁判模型与 `temperature=0`，采用二元 Pass/Fail 或 1~3 分制，强制输出 `reason` 与 `evidence_quote`，并对 Judge 本身做人工抽样校准。
- **CI 门禁红线**：除了安全一票否决与通过率底线，**必须卡死相对基线的延迟飙升与成本飙升红线**（防止新版本靠疯狂多轮重试换取通过率）。

### 3.3 在线 Eval 与自动归因飞轮
- **异常优先采样**：正常流量随机抽样 `5%~10%`；**凡是触发 `doom_loop`、`fallback`、工具连续报错或用户显式点踩/隐式重新生成/中途打断的会话，100% 触发在线诊断**。
- **自动 RCA 与反哺**：对异常会话做日志降噪后自动分类根因（`retrieval_gap` / `tool_failure` / `reasoning_gap`），高价值 Bad Case 脱敏后一键沉淀进离线 Golden Dataset。

---

## 4. 模块三：延迟、成本与交互体验优化

### 4.1 分级计算路由（别拿大炮打蚊子）与并行工具
- **Tier 0（纯代码）**：正则抽取、格式校验、权限裁剪（< 5ms，$0$）。
- **Tier 1（轻量快模型 + 关闭 Thinking）**：标题生成、推荐提问、摘要压缩、简单分类（显式关闭推理思考，压低 TTFT）。
- **Tier 2（旗舰推理模型）**：仅用于复杂主规划与多步纠偏。
- **独立工具并发执行**：单步输出多个互不依赖的 `tool_calls` 时，使用 `asyncio.gather` + `Semaphore` 并发执行，将耗时从 $\sum T_i$ 压到 $\max(T_i)$。

### 4.2 流式反馈与后台长任务
- SSE 流式推送不仅吐文本 Token，还需推送 `tool_start`、`tool_end`、`budget_notice` 与 **15 秒级 `: heartbeat\n\n` 保活**，防代理网关空闲断连；支持 `Last-Event-ID` 断线续传。
- 超长任务转异步后台 Worker 执行，完成后通过回调/站内信通知。

### 4.3 KV Cache 前缀保护与确定性工具缓存
- **Prompt Caching 排布铁律**：主流模型均依赖前缀匹配或显式缓存断点。**严禁把当前时间、随机 `request_id` 或每轮变化的记忆插在 `System Prompt` 开头**（一旦前缀第 10 个 Token 变化，后面数万 Token 缓存全废）。正确排布顺序：
  ```text
  [1. 绝对静态区] System Prompt + 固定顺序 Tools Schema + 静态示例
  [2. 稳定历史区] 历史对话轮次
  [3. 尾端动态区] 当前时间 + Working Memory 锚点 + 最新用户提问（放最后！）
  ```
- **只读工具结果缓存**：对无副作用的幂等只读工具（知识库检索、文档读取）做短 TTL（60~180s）缓存，**缓存 Key 必须强制包含 `tenant_id + project_id`**，严防跨租户越权命中。
