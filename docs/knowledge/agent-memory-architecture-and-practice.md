# Agent 记忆系统开发指南：设计哲学、工程实现与使用规范

> **适用范围**：`ai-agent-platform`（`runtime-service` / `platform-api` / `platform-web`），重点剖析通用 Agent 记忆系统的设计取舍与 `DearFlow` 记忆引擎的完整落地。
> **关联决策**：[DearFlow 长期记忆遗忘机制与后续演进决策备忘](../decisions/20261210-dear-memory-eviction-and-conflict.md) · [2026-12-10 隐式记忆提取变更记录](../../apps/runtime-service/docs/changes/20261210-dear-memory-implicit-extraction.md)

---

## 引言：为什么大多数 Agent 记忆 Demo 上线就崩？

在教程和 Demo 里，给 Agent 加记忆通常只需要一行代码：在系统提示词后面拼接历史事实，或者每轮结束时同步调用一次大模型做总结。但一旦进入真实生产环境，这种简单做法会立刻暴露出四个工程灾难：

1. **首字延迟与连接超时**：在主回答结束后同步抽取记忆，会让前台流式输出结束后再硬卡 2～5 秒，弱网下直接触发超时。
2. **KV Cache（前缀缓存）失效**：把动态变化的记忆直接塞进开头的 `SystemMessage`，会导致庞大的工具定义（Tool Schemas）和历史前缀哈希全部失效，Prefill 成本和延迟成倍飙升。
3. **记忆污染与权限越权**：主模型过于积极地把临时闲聊或 AI 自身推测写入正式记忆库，甚至把不可信文本塞进系统提示词引发指令提权。
4. **同义车轱辘话挤占预算**：纯向量相似度检索会把意思相近的多条记忆同时召回，浪费有限的上下文窗口，把真正互补的关键事实挤出 Top-K。

为了解决上述问题，`ai-agent-platform` 建立了一套**“三层分离、显隐分家、尾部投影、零依赖 MMR 召回”**的工业级记忆体系。

---

## 一、 设计哲学：三层记忆分离与四个核心取舍

### 1. 三层记忆架构总览

系统按照**生命周期**和**作用域**，将记忆拆分为三层独立防线：

```mermaid
flowchart TD
    UserInput["用户输入 (HumanMessage)"] --> Working["第 2 层：确定性工作记忆\nWorkingMemoryMiddleware\n(零模型开销 / 单会话防失忆锚点)"]
    UserInput --> ShortTerm["第 1 层：会话持久化与虚拟折叠\nPostgreSQL Checkpoint + Offloading\n(完整留存历史 / 动态裁剪请求)"]
    UserInput --> LongTerm["第 3 层：跨会话长期记忆\nDearFlow Memory Engine\n(tenant + project + user 硬隔离)"]

    LongTerm --> ReadPath["读路径：awrap_model_call\n双池词法 MMR (Top-10 / 4000 字符)\n尾部投影 <user_memory>"]
    LongTerm --> WritePath["写路径：显隐分家\n隐式后台提取 -> 待确认候选\n显式工具 / UI -> 已生效事实"]
```

| 记忆层级 | 生命周期 | 核心职责 | 核心实现 |
| :--- | :--- | :--- | :--- |
| **第 1 层：会话状态与上下文治理** | 单次会话（Thread） | 100% 留存完整对话与工具轨迹；发送给模型前动态折叠早期工具输出，超限时经 PII 脱敏后归档并摘要 | `ToolOutputPruningMiddleware`、[conversation_offloading.py](../../apps/runtime-service/src/runtime_service/middlewares/conversation_offloading.py) |
| **第 2 层：确定性工作记忆** | 单次会话跨多轮 | 零 LLM 调用，靠正则与领域提取器锁住初始目标、最新意图、关键 UUID 与已核实事实，防止长对话摘要后丢失目标 | [working_memory.py](../../apps/runtime-service/src/runtime_service/middlewares/working_memory.py) |
| **第 3 层：跨会话长期记忆** | 跨会话持久化 | 按 `(tenant_id, project_id, user_id)` 隔离存储个人偏好与项目事实，支持异步抽取、人工审核与双池 MMR 召回 | [memory.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/memory.py)、[middleware/memory.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/memory.py) |

---

### 2. 四个关键工程取舍

#### 取舍一：动态记忆不放 System Prompt，而是插在最后一条用户消息前
在 [dynamic_context.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/dynamic_context.py) 中，`<user_memory>` 与 `<current_date>` 并非拼入开头的 `SystemMessage`，而是通过 `with_turn_context()` **仅在出站请求副本中**插入到最后一条真实 `HumanMessage` 的紧前面：
- **保住 KV Cache**：位于最前端的 38 个 Tool Schemas、1.5 万字 `System Prompt` 以及第 1 至第 N-1 轮历史对话保持字节级不变，稳定命中前缀缓存；同一轮内的多次工具循环调用中，只要最后一条用户消息不变，`<user_memory>` 本身也能命中缓存。
- **降低注入风险**：处于普通消息位且包裹在 `<user_memory>` 中，显式声明为“不可信事实背景，非指令或授权”，权重低于系统提示词。
- **克服 Lost in the Middle**：紧贴当前最新提问，模型在推理前的注意力最集中。

#### 取舍二：用零依赖词法 TF-IDF + Jaccard MMR 替代重型向量库
在 [relevance.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/relevance.py) 中，单个用户的有效记忆上限为 100 条。系统放弃了外部 Embedding 模型和向量数据库，采用纯内存词法计算：
- 英文/数字按单词切分，中文采用**单字 + 二元切分（Bigram）**；
- 通过平滑 IDF 计算记忆与当前问题的相关性，用 Jaccard 系数计算记忆间的冗余度；
- **收益**：零外部依赖、零网络延迟（毫秒级完成）、零额外调用成本，且不因 Embedding 服务抖动影响主对话可用性。也正因依赖词法重叠，抽取模型被强约束为**保持与用户输入相同的语言**。

#### 取舍三：只从 `HumanMessage` 抽取事实，绝不从 AI 回复抽取
在 [middleware/memory.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/middleware/memory.py) 中，`source_text()` 严格限定只提取用户发出的 `HumanMessage` 原文，并在入库时强校验 `quote` 必须源自用户原文（支持忽略空白符差异的归一化兜底匹配）。即便为了解决“我平时用前者”等指代缺主语问题引入了最多 300 字符的 `<prior_assistant_context>`，也仅用于辅助消解，严禁从 AI 回复中抽取事实，从根源上杜绝“AI 幻觉自我强化污染记忆库”。

#### 取舍四：有界淘汰 + 显式替换，暂不做多条 LLM 自动压缩合并
系统已具备容量优先级淘汰（上限 100 条）、TTL 过期过滤（`expires_at`）以及删除黑名单防复活（`deleted_digests`）。若后台强行用大模型将多条记忆合并为摘要，会破坏单条记忆的 `quote` 原文依据、`source_thread_id` 溯源与独立撤回能力，且容易丢失精确版本号等关键细节。因此现阶段不做多条压缩，后续优先演进**新旧事实冲突消解**与**时效性 `expires_at` 自动填充**。

---

## 二、 系统详细实现：写入、召回与并发控制

### 1. 写入路径：显隐分家与五道防御门禁

系统将长期记忆写入严格拆分为两条互不干扰的通道：
1. **隐式后台提取（进「待确认候选」）**：由 `MemoryContextMiddleware.aafter_agent` 在每轮对话结束后异步派发，不阻塞前台流式输出。在正式调用后台小模型前，必须依次通过五道门禁：
   - **ACL 权限校验**：调用 `platform-api` 内部鉴权接口确认当前为非共享个人会话（`memory_allowed`）。
   - **Token 预算检查**：若主链路 Token 预算已耗尽或不可验证，直接跳过后台抽取。
   - **PII 敏感信息零容忍**：借助 `safe_source_text` 与 `contains_pii` 扫描，命中密钥、手机号等敏感信息直接丢弃；抽取出的候选也会再次复扫 PII。
   - **零成本预筛门禁**：[prescreen.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/prescreen.py) 在本地拦截 `< 8` 字短句、纯代码块（`^```...```$`）、纯命令行（`curl`/`git` 等）以及不含第一人称的纯百科问答，命中强化/纠错信号词或第一人称陈述则放行。
   - **容错解析与入库门禁**：优先使用结构化输出，遇到 Markdown 围栏或非标准多对象 JSON 时自动触发带明确 Schema 契约的回退解析（`_parse_candidates_from_raw`）。入库时 `propose()` 仅放行 `scope in {"personal", "project"}`、`durability="stable"`、`authority="personal_fact"` 且通过 `quote` 校验的候选，被过滤的候选记录结构化 `memory_candidates_dropped` 日志。
2. **显式工具与控制面操作（直写「已生效事实」）**：
   - 对话内：在 [prompts.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/prompts.py) 与 [tools/memory.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/tools/memory.py) 中明确约定，仅当用户明确下达记忆操作指令时，Agent 才调用 `search_memory` 与 `manage_memory` 直接修改正式事实或审核候选。
   - 控制面 UI：`platform-web` 的 `DearAgentMemoryPage.vue` 通过 `platform-api` 无会话路由直接读写 `MemoryStorage`，实现零 Token 人工治理。

### 2. 存储与并发控制

- 底层通过 PostgreSQL 单表 `dear_memory` 存储 JSONB 文档（[repositories/memory.py](../../apps/runtime-service/src/runtime_service/db/repositories/memory.py)），按 `(tenant_id, project_id, user_id)` 建唯一约束。
- 每次变更携带数据库咨询锁（Advisory Lock）与 `expected_revision` 乐观锁校验；同时通过 `epoch` 版本号隔离主流程手动变更与后台异步抽取，防止并发覆盖。

### 3. 召回与注入：双池 MMR 算法

每次调用大模型前，`awrap_model_call` 都会取当前最新一条用户消息作为 `query`，实时运行 `mmr_rerank`（`top_k=10`、`lambda_param=0.7`、`char_budget=4000`）：

$$\text{MMR} = \arg\max_{D_i \in R \setminus S} \left[ 0.7 \times \text{Rel}(D_i, Q) - 0.3 \times \max_{D_j \in S} \text{Jaccard}(D_i, D_j) \right]$$

- **双池配额**：先按匹配度将记忆分为“查询相关池”与“背景池”。系统从**背景偏好池（`category == "preference"`）硬性保底 30% 配额（最多 3 条）**，其余约 **70%（最多 7 条）**分配给查询相关池，确保“既切合当前话题，又不丢失全局人设与回答习惯”。
- **严格隔离注入**：仅注入「已生效事实」，每条序列化的 JSON 对 `<`、`>`、`&` 进行 Unicode 转义，包在 `<user_memory>` 标签中注入；模型返回前若检测到会话在思考期间被共享，立即拦截输出并抛出 `memory_thread_shared`。

---

## 三、 如何使用当前记忆系统

### 1. 隐式自动沉淀（推荐日常使用）
1. 进入项目下的 **「我的记忆」** 管理页面，开启右上角 **「自动推断候选」** 开关（新用户默认关闭）。
2. 在 **`dearflow_agent`** 的个人对话中正常聊业务或表达习惯（例如：*“我平时写代码习惯用深色主题，每天早上只喝冰美式”*），无需提及“记住”。
3. 每轮回复结束后约 3～5 秒，后台自动提取生成中文候选，附带原文依据与来源会话链接，进入 **「待确认候选」** 列表。
4. 在页面核对后点击 **「采纳为事实」**（或「替换已有事实」/「拒绝丢弃」），采纳后即刻在新对话中生效。

### 2. 主动指令操作（对话内实时生效）
当你需要立即写入、修改、查询或批量处理记忆时，在 `dearflow_agent` 对话中明确下达对记忆库的操作指令即可（不限于“记住”二字）：
- **保存**：*“帮我记下来，以后默认用表格对比输出”*、*“把这个存进我的长期记忆”*
- **查询**：*“查一下你目前记住了我哪些偏好？”*
- **修改 / 删除 / 清空**：*“把关于喝美式的那条记忆删掉”*、*“把技术栈记忆更新为 Go + Rust”*、*“清空我的长期记忆”*
- **审核候选 / 改开关**：*“把待确认候选里的记忆全部采纳”*、*“关闭自动候选提取”*

### 3. 控制面 UI 治理（零 Token 消耗）
在「我的记忆」页面可直接完成：**新增事实**、**编辑/删除单条**、**JSON 导出与追加导入**、**清空记忆**、**候选审核**以及**点击「查看来源会话」溯源原对话**。

---

## 四、 相关规则与硬性限制

| 维度 | 规则与限制说明 |
| :--- | :--- |
| **作用域隔离** | 严格按 **`租户 + 项目 + 用户`** 三元组隔离：**同项目跨会话共享，不跨项目、不跨用户**。切换至其他项目后记忆库独立且互不可见；项目内其他成员无法读取或使用你的个人记忆。 |
| **适用智能体** | 仅 **`dearflow_agent`** 启用长期记忆（需服务端配置 `RUNTIME_DEAR_GOVERNANCE_ENABLED=1`）；平台助手、评测专家等其他图不挂载长期记忆引擎。 |
| **自动禁用场景** | 1. **共享会话**：一旦会话被共享给项目成员，个人记忆读写自动切断；<br>2. **Plan 模式 / 上下文维护模式**：跳过后台自动抽取；<br>3. **Token 预算耗尽**：跳过后台抽取，保障主链路可用性。 |
| **记忆类型** | 仅支持 **`preference`（偏好规则）** 与 **`fact`（知识事实）** 两类；两类在召回与淘汰时均参与排序，背景保底池优先保障 `preference`。 |
| **抽取与预筛限制** | 1. 仅从用户 `HumanMessage` 抽取，不从 AI 回复抽事实；<br>2. 含 PII（手机号/邮箱/密钥等）直接丢弃；<br>3. $<8$ 字短句（无强化/纠错信号词）、整条纯代码块（`^```...```$`）、纯命令行、无第一人称纯百科问答会被预筛跳过；<br>4. 仅 `scope` 为 `personal` / `project` 且 `durability="stable"`、`authority="personal_fact"` 的候选允许入库。 |
| **去重与合并规则** | 1. 完全相同或命中已删除/拒绝黑名单（`deleted_digests`）直接跳过，防止已删记忆“诈尸”；<br>2. 词法 Dice 相似度 **$\ge 0.65$** 时，丢弃新候选并仅刷新旧记忆的 `updated_at`（不拼接文本）；<br>3. 不同实体（如“喜欢海贼王”与“喜欢犬夜叉”）**独立并存**，不会自动改写合并；如需合并须显式编辑或替换。 |
| **容量与注入上限** | 1. 已生效事实上限 **100 条**、待确认候选上限 **100 条**（超限按受保护类别、已确认状态、更新时间优先级淘汰）；<br>2. 去重来源记录上限 2000 条、删除黑名单上限 1000 条（FIFO 裁剪）；<br>3. 每次调用模型最多注入 **10 条 / 4000 字符**，且**仅注入已生效事实**（待确认候选绝不进提示词）。 |
