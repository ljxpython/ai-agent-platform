<h1 align="center">企业级 AI Agent 平台</h1>

<p align="center"><strong>面向二次开发与企业落地的 AI Agent 平台底座 · 基于 LangGraph 生态体系</strong></p>

<p align="center"><a href="README.en.md">English</a> | 中文</p>

<p align="center">
  <img src="https://img.shields.io/badge/LangGraph-Runtime%20Core-111827" alt="LangGraph Runtime Core" />
  <img src="https://img.shields.io/badge/GraphHarbor-状态持久化-F59E0B" alt="GraphHarbor" />
  <img src="https://img.shields.io/badge/FastAPI-Platform%20API-009688" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Vue-3%20管理控制台-42B883" alt="Vue 3" />
  <img src="https://img.shields.io/badge/LightRAG-原生知识中台-059669" alt="LightRAG" />
  <img src="https://img.shields.io/badge/MLflow-原生链路追踪-0284C7" alt="MLflow" />
  <img src="https://img.shields.io/badge/EvalRunner-独立评测中台-8B5CF6" alt="EvalRunner" />
  <img src="https://img.shields.io/badge/Docker-流式沙箱-2563EB" alt="Docker Sandbox" />
  <img src="https://img.shields.io/badge/HITL-人机协同审批-DC2626" alt="HITL" />
  <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank"><img src="https://img.shields.io/badge/Bilibili-哔哩哔哩实测-00A1D6?logo=bilibili&logoColor=white" alt="Bilibili Demo" /></a>
  <a href="https://youtu.be/oWyuC0TKWOo" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-中文实测%201080P-FF0000?logo=youtube" alt="YouTube Demo (Chinese)" /></a>
  <a href="https://youtu.be/alkXoXM7b5Y" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-English%201080P-FF0000?logo=youtube" alt="YouTube Demo (English)" /></a>
  <a href="https://github.com/ljxpython/ai-agent-platform/releases/latest"><img src="https://img.shields.io/github/v/release/ljxpython/ai-agent-platform" alt="Latest Release" /></a>
</p>

<p align="center">
  <a href="#system-overview">系统总览</a> ·
  <a href="#demo-video">🎬 演示视频</a> ·
  <a href="#architecture-diagrams">架构与链路图解</a> ·
  <a href="#production-resilience">生产级工程韧性</a> ·
  <a href="#agent-ecosystem">内置智能体生态</a> ·
  <a href="#secondary-development">二次开发指南</a> ·
  <a href="#frontend-showcase">前端体验与工作台</a> ·
  <a href="#quick-start">快速开始</a> ·
  <a href="docs/guides/deployment-guide.md">部署手册</a> ·
  <a href="docs/CHANGELOG.md">更新日志</a> ·
  <a href="#acknowledgements">致谢与技术核心</a>
</p>

---

## 项目定位：解决什么问题？

很多团队做 Agent 容易停留在 Demo 阶段：平台治理、运行时执行、状态存储和前端交互全揉成一个“大泥球”，一到生产落地就面临权限缺失、状态丢失、模型切换困难、二开举步维艰、长任务上下文瞬爆与工具死循环的问题。

本项目为解决这一痛点而生，提供一个**可直接用于二次开发、快速搭建企业私有 AI Agent 平台**的工程底座：

- **解耦平台治理与 Agent 执行**：平台层专职负责认证鉴权、多租户/项目隔离、审计回溯、模型 Catalog 治理；Agent 运行时专职负责图编排、工具装配与状态机运转。两层通过 60 秒受管短时委托凭证（Delegation JWT）通信，互不污染。
- **拥抱主流开源生态，不造封闭轮子**：全面基于 `LangGraph / LangChain` 系列生态设计，深度吸收 `open-swe`、`deepagents` 与 `deer-flow` 的工程思想，原生支持复杂图编排、状态持久化、多轮工具调用循环与人机协同（HITL）审批中断。
- **全栈工程韧性与安全防御**：内置上下文防爆（Spill-to-Disk 溢出落盘与虚拟折叠）、Token 预算软停机、调研边际收敛刹车、弹性 MCP 容错加载、纯 Docker 沙箱流式直出压缩，从根源保障复杂长任务稳定运行。
- **标准化二次开发骨架**：预留清晰的扩展点（自定义 Agent 图、自定义 Tools、标准 MCP 服务、Skills 技能），其他企业可以直接拉取作为模板，快速装配自有垂直业务 Agent。

<a id="system-overview"></a>

## 系统总览

整个系统由六大核心支柱体系分层构建，各司其职：

| 服务 / 子系统 | 目录 | 职责定位 | 核心技术栈 |
|---|---|---|---|
| **Platform API** | `apps/platform-api` | **控制面核心**：认证鉴权、双层 RBAC、项目隔离、审计日志、模型 Catalog 治理、PII 脱敏网关、AI 网关 Budgets 预算控制与实时熔断、Token 聚合读模型、60s 委托反向代理 | FastAPI + SQLAlchemy + PostgreSQL |
| **Platform Web** | `apps/platform-web` | **工业级管理控制台**：工作区总览四联看板、无界流式对话、沉浸式沙箱 Workspace、Canvas 图谱工坊、就地排障诊断中心、AI 网关时序与财务大盘、原生独立评测中心 | Vue 3 + Vite + Tailwind CSS + Pinia + ECharts |
| **Runtime Service** | `apps/runtime-service` | **Agent 执行引擎**：LangGraph 图注册、工具与 MCP 装配、会话调度、六大防爆中间件、评测双专家（出题/诊断）、KV Cache 前缀缓存加固、SSE 保活推送 | Python 3.11+ + LangGraph + GraphHarbor + Redis |
| **Independent Evaluation Studio & Eval Runner** | `apps/eval-runner` + 全栈集成 | **原生独立评测中台与执行引擎**：题库全景/考题表/打擂大厅三段式工作台、多图并发打擂、Head-to-Head PK、DeepEval 裁判与防偏见（Position Swap）、多轮仿真推演、白盒取证与时区感知 Cron 巡检、线上会话一键脱敏转 Case | Python 3.11+ + DeepEval + Cron + Platform API + Platform Web + ECharts |
| **Native Knowledge Studio** | 跨服务原生集成 | **原生知识中台**：多模态文档解析、Graph Studio 2.0 Canvas 力导向图谱工坊、单向免隧道 Scoped HMAC 鉴权、只读知识检索 MCP | LightRAG + Canvas 2.0 + PostgreSQL |
| **Unified Observability** | `deploy/observability` + 全栈 | **全链路可观测中心**：W3C traceparent 跨微服务穿透、**MLflow 原生全景链路追踪（支持热切）**、Loki TSDB 毫秒日志穿透、Prometheus + Grafana Kiosk 大盘、网关时序聚合 | MLflow + Langfuse + Loki + Prometheus + Grafana + ECharts |

<a id="architecture-diagrams"></a>

## 架构与链路图解

### 1. 系统架构全景图

> 🔗 **交互式网页体验：** [👉 打开全屏交互式架构图 (HTML)](docs/diagrams/arch-system-overview.html)（基于 Archify 生成，支持节点语义聚焦、视口缩放、深浅主题切换与全要素搜索）

![系统架构全景图](docs/assets/arch-system-overview.png)

- **前端工作台（Client Layer）**：Vue 3 单页应用，包含紧凑工作区看板、对话流、沙箱 Workspace、原生图谱工坊与毫秒排障抽屉。
- **平台控制面（Control Plane）**：Platform API 处理所有的用户身份鉴权、双层 RBAC 权限与审计，向后动态签发 60 秒超短 TTL 的受管 Delegation JWT。
- **运行时执行面（Execution Plane）**：Runtime API 与 Worker 解耦，由 LangGraph 状态机驱动智能体，状态由 GraphHarbor 统一落库，支持长时间运行与断点恢复。
- **原生知识中台（Knowledge Studio）**：基于 LightRAG 架构，提供 Canvas 2.0 力导向图谱工坊与只读检索 MCP，采用单向 Scoped HMAC 验签，无需反向穿透隧道。
- **沙箱与外部生态（Sandbox & Cloud）**：纯 Docker 沙箱流式直出压缩，标准 MCP 插件与外部多 Provider 大模型无缝接入。
- **全链路可观测中心（Observability Center）**：基于 W3C `traceparent` 标准，支持 **MLflow / EvalFlow 原生全景追踪** 与 Langfuse 双轨热切换，结合 Loki 实现根据单一 `trace_id` 毫秒级对齐微服务上下文日志。

---

### 2. Agent 执行请求链路时序

> 🔗 **交互式网页体验：** [👉 打开全屏交互式时序图 (HTML)](docs/diagrams/seq-agent-run.html)（支持三阶段分段探索与完整链路追踪）

![Agent 执行请求链路时序图](docs/assets/seq-agent-run.png)

- **阶段一（鉴权与契约组装）**：Platform API 拦截用户请求，从数据库读取当前项目启用的模型参数、可用工具白名单和系统 Prompt，组装成受保护的“受管契约”下发给 Runtime。
- **阶段二（图编排与工具循环）**：Runtime Worker 接管任务，驱动 LangGraph 状态机向 LLM 发起推理；当模型决定调用工具或 MCP 时，进入工具执行/人机审批流，完成后携带结果继续推理。
- **阶段三（SSE 流式保活透传）**：执行状态以 Server-Sent Events（SSE）形式实时推送，网关层自动注入保活心跳与 8MiB 截断保护，前端支持流式打字渲染与断流自愈。

---

### 3. 二次开发扩展点全景

> 🔗 **交互式网页体验：** [👉 打开全屏交互式扩展点图 (HTML)](docs/diagrams/arch-extension-points.html)（清晰划定二开边界）

![二次开发扩展点全景图](docs/assets/arch-extension-points.png)

- **二开业务定制区（右侧）**：业务开发者主要编写自定义 Agent 图、业务 Tools、企业级 Skills 复合技能包以及挂载标准 MCP 插件。
- **核心基础设施骨架（左下）**：认证、网关、状态持久化、SSE 传输通道等基础设施开箱即用，一般无需做侵入性修改。

---

### 4. 高可用高并发 K8s 演进架构

> 🔗 **交互式网页体验：** [👉 打开全屏交互式高并发架构图 (HTML)](docs/diagrams/arch-high-concurrency-k8s.html)（支持 4 层演进视图聚焦：K8s 扩缩容、限流熔断、监控告警、灰度回滚）

![高可用高并发 K8s 演进架构图](docs/assets/arch-high-concurrency-k8s.png)

- **分层扩缩与优雅下线**：接入层（Platform API）按 `active_sse_connections` 扩容、编排层（Runtime）按 `in_flight_runs` 与队列深度扩缩并配置 240s 优雅下线，沙箱池通过 `Taint / NodeAffinity` 物理隔离在独立节点。
- **分布式限流与熔断**：引入 Redis 集群统一承载租户并发计数、上游模型 TPM/RPM 令牌桶、跨 Pod 全局熔断器及只读工具短 TTL 缓存；沙箱满载时通过背压机制（429）保护宿主机。
- **灰度热切与状态兼容**：Prompt 与模型路由由控制面 1 秒热切换回滚，代码发布走金丝雀 Pod；PostgreSQL Checkpointer Schema 严格保持向后兼容，确保跨版本 HITL 审批无损恢复。
- **延伸阅读**：[高并发部署理论篇](docs/knowledge/high-concurrency-agent-deployment-theory.md) · [当前项目实践篇](docs/knowledge/high-concurrency-agent-deployment-practice.md) · [演进决策备忘](docs/decisions/20261218-high-concurrency-k8s-deployment-architecture.md)

---

<a id="production-resilience"></a>

## 生产级工程韧性与安全防御

针对复杂长程任务、代码分析与深度调研场景中极易出现的系统假死、内存泄露与大模型失控等顽疾，平台实装了完整的工业级防御机制：

> 📚 **深度架构与工程实践文档**：完整的六大支柱设计原理与本项目源码实证（含第一性原理、防失控护栏、上下文与状态持久化、工具与沙箱隔离、观测评估与性能测试），请统一查阅 **[企业级 Agent 知识库导航 (docs/knowledge/README.md)](docs/knowledge/README.md)**。

- 🛡️ **智能体上下文防爆体系 (Context Blowup Defense)**：
  - **Spill-to-Disk 溢出落盘**：当单次工具输出超过阈值（如全库搜索或大数据倾倒）时自动落盘并返回摘要引用，杜绝单轮暴涨数万 Token 撑爆上下文。
  - **历史工具视口虚拟折叠 (Ephemeral Pruning)**：长程任务自动折叠历史多轮工具的冗余原始输出，大长会话回放 Token 压降 58% ~ 82%，压缩触发率降至 0。
  - **Head+Tail 物理截断**：文件读取与终端输出严格执行首尾 50 行截断保护，坚决阻断超大文件瞬爆内存。
- 🛑 **Token 预算韧性与优雅停机 (Budget Hardening)**：
  - 上下文保留策略提升为复合保留 $\ge 40\%$ 输入预算或最近 16 条完整消息，彻底终结残暴截断引发的失忆死循环。
  - 引入 `exit_behavior="end"` 优雅软收尾机制，当单次运行预算耗尽时自动温和终止并输出总结，绝不崩溃抛出红条。
- 🚦 **深度调研预算约束与刹车 (Research Budget Brake)**：
  - 重构调研类技能，确立严格预算门禁（常规 3~5 次搜索、2~4 篇精读全文）与边际效用递减评估原则，彻底根治无限递归顺藤摸瓜调用 250+ 次工具导致的超时卡死。
- 🔌 **弹性 MCP 装配与容错降级 (Resilient MCP Loading)**：
  - MCP 服务装配期实装 10 秒超时隔离与全局异常捕获，运行期自动降级，彻底废除“单一工具加载失败即自杀退出”的反模式。
- 📦 **纯 Docker 对话级沙箱流式压缩 (Smart Zip Streaming)**：
  - 沙箱文件归档淘汰 Base64 JSON 全内存缓冲，采用 `ZIP_STORED` 零内存流式连接池直出传输，9.4MB 产物归档耗时从 21.5s 压降至 0.36s（提速 98.3%）。
- ⏳ **会话与运行时数据生命周期治理 (Retention Governance)**：
  - 支持 30 天闲置/查看发送自动续期与通用 TTL；会话物理回收时级联清理绑定的 Workspace 沙箱目录与临时状态，杜绝磁盘堆积。
- 💾 **长会话存储治理 (GraphHarbor post50/015 生产全量投产)**：
  - 正式切换至 GraphHarbor post50/015 状态持久化方案，引入反向 JSON Patch 增量存储、最小回滚边界与引用安全 GC；在 200 轮长会话高频迭代下，状态写入与存储逻辑字节暴降约 70%，彻底终结全量快照膨胀导致的性能雪崩，且完整保留历史分支与审批回溯能力。
- 🧠 **大模型前缀缓存稳定性加固 (KV Cache Prefix Hardening)**：
  - 针对长工具链与多轮深度对话，重构智能体提示词装配拓扑：将易变的工作记忆锚点与权限目录移出 `system_message` 改为临近最新用户消息前注入，同轮工具循环前缀绝对冻结，历史工具输出裁剪增加窗口容量门禁，彻底杜绝复杂长会话反复击穿 LLM 供应商 KV Cache 的隐蔽性能陷阱。
- 💰 **AI 网关预算控制与财务熔断治理 (Gateway Budget & Financial Circuit Breaker)**：
  - 支持 USD 自然周期（日/周/月）和作用域（平台全局/当前项目）灵活配置预算策略，毫秒级逐调用事务精准记账与事前准入；前端实装三态进度条矩阵（完备/校准/报警）与金额智能收敛，聊天模块与 SSE 流内 429 熔断白名单友好拦截与展示，防止大模型调用失控导致的账务爆表。
- ⚡ **长耗时任务异步非阻塞化与通知直达 (BackgroundTasks & Notification Center)**：
  - 业务会话转评测 Case v3 等长耗时操作彻底切除前端 30 秒超时报错（`timeout of 30000ms exceeded`）；重构为 FastAPI BackgroundTasks 异步非阻塞调度，0.3s 极速响应 202 Accepted 并平滑关闭弹窗，任务完成后通过平台全局通知中心（🔔）推送一键直达卡片。
- 🔄 **会话状态机收敛与交互防倒挂 (State Machine & Anti-Replay)**：
  - 彻底消除会话 Stop 取消后乐观消息幽灵残留导致的跨回合时序颠倒，规范为草稿安全回填；万帧 SSE 历史事件全量回放（Replay Immunity）收敛过渡态，杜绝已结束会话误触发“正在整理上下文”；侧边栏三段式工业级排版与并发度 3 纯前端批量删除队列。

---

<a id="agent-ecosystem"></a>

## 内置智能体生态与技能矩阵

仓库内置了兼顾教学上手、复杂工程任务、工业级质量评测与平台自动化运维排障的完整智能体生态矩阵：

### 1. 教学入门智能体：`showcase_demo`
- **定位**：初学者了解平台机制的最小样板间。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/demo/showcase_demo/`
- **覆盖能力**：
  - ✅ **基础与高级工具调用 (Tool Calling)**
  - ✅ **人机协同审批中断 (HITL - Human-in-the-Loop)**
  - ✅ **子智能体协作与调用轨迹基础回放**
  - ✅ **沙箱安全工作区 (Workspace) + 产物实时预览**
  - ✅ **MCP 工具集成与动态装配**

### 2. 生产级标杆智能体：`DeerFlow Agent`
- **定位**：真正面向生产级任务工程的复杂智能体实现，验证平台对极端复杂场景的承载力。
- **设计思想**：深度吸收 `bytedance/deer-flow`、`langchain-ai/deepagents` 与 `langchain-ai/open-swe` 的工程设计范式。
- **生产级核心特质**：
  - 🧠 **全流程多模式切换**：支持探索研究（Research）、工程代码编写（Coding）、长效规划（Planning）与任务分发子智能体多模式动态调度。
  - 💾 **三层记忆闭环引擎 (Memory Pipeline)**：异步后台提取（主请求耗时 < 5ms）、Prescreen 成本门禁、中文混合分词 + IDF + 双池 MMR 多样性检索、近重复合并与平滑淘汰。
  - 🛡️ **安全沙箱隔离工作区**：本地隔离沙箱与 Docker 容器沙箱双模式，原生支持文件树浏览、代码高亮预览与成果 Smart Zip 流式下载。
  - 💻 **交互式终端 (PTY)**：基于 xterm 的真实终端会话，支持命令审计、防越权拦截、终端划词一键入 Chat 与多终端保活。

### 3. 平台内置运维与排障智能体：`Platform Assistant` (平台助手)
- **定位**：面向平台治理、业务排障与系统知识问答的原生内置助手。
- **源码位置**：`apps/platform-web/src/modules/platform-assistant/` 与 `apps/platform-api/src/platform_api/services/assistant/`
- **设计范式与核心能力**：
  - 🔍 **跨项目与全链路排障**：基于单一 `create_agent` 原生架构，专职负责平台运行指标诊断、受管只读 SQL 查询、跨微服务 Trace、按 Thread 检索会话 Run 与脱敏活动摘要、单次聚合排障（`inspect_run_incident`）与 MLflow 原生诊断穿透。
  - 📚 **系统知识库与使用指南即时检索**：内置动态使用指南检索能力，按用户所处界面上下文精准召回操作规范并标注权威来源。
  - 🎨 **Clean Architecture 交互与思考折叠**：前端落地整洁架构，提供全局浮动唤起抽屉、`BaseDrawer` 拖拽无级拉伸（580px ⇄ 960px）、一键宽屏、实时错误胶囊（Context Pill）、免手写理由专职审批卡（仅执行/不执行）、推理过程折叠（`ReasoningCollapse`）与多渠道模型无感切换。
  - 🔒 **严格安全边界与前缀缓存加固**：无沙箱安全隔离设计，执行严格的租户/项目 ACL 反查与敏感字段脱敏审计；工作记忆注入逻辑与 LLM KV Cache 前缀高度稳定对齐。

### 4. 工业级评测双专家矩阵：`Eval Copilot` & `Eval Diagnosis`
- **定位**：驱动独立评测中台全生命周期运转的垂直领域专家智能体。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/eval/`
- **专家分工与核心特质**：
  - ✍️ **AI 出题专家 (`eval_copilot`)**：面向高质量评测集快速建设。接入业务会话脱敏快照桥，支持从真实线上对话一键提炼单轮、反事实与多轮动态仿真 Case v3 考题；内置六模块架构、动态工具权威校验与结构化交互审批卡（快速出题、指标制定、分级授权落库）。
  - 🩺 **AI 诊断分析师 (`eval_diagnosis`)**：面向评测失败归因与模型性能调优。内置确定性 Trace 清洗引擎（自动剥离敏感信息、生成 Span 耗时瀑布流、识别死循环段），支持跨微服务日志穿透检索、MLflow Trace 并发拉取、失败聚类分析、Head-to-Head PK 退化归因与可复制优化行动卡。
  - ⚡ **深度思考与缓存韧性**：双专家标配 Pro 深度思考、简体中文结论前置约束、单模型重试与四层防溢出自愈，并针对复杂长多轮全面加固 KV Cache 前缀。

### 5. 企业智能办公生产级样板：`Enterprise Office Assistant` (`enterprise_office_assistant`)
- **定位**：高并发企业智能办公与多 Agent 协同生产级参考实现，展示如何在本平台落地“低时延、强确定性、防幻觉、可审批”的企业业务助手。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/enterprise_office/`
- **核心架构与工程特质**：
  - 🚀 **零重编排静态图与全局连接池**：基于单次静态编译的 `Typed StateGraph` + `StaticRunDepsStore` 运行期依赖注入与 `runtime/http_pool.py` 多租户安全连接池，消除逐轮构图与 TCP/TLS 握手开销。
  - 🎯 **L0 / L1 / L2 三级混合路由**：L0 词表与本地语义向量 0ms 短路直出；L1 分诊、L2 DAG 并发规划与 Critic 校验锁定 `Flash` 无思考模式 + `json_object` 约束与静态环路检查；支持前端与管理台按需切换 `Flash` / `Standard` / `Pro` / `Ultra`（控制面锁死快响，仅最终回复按需开启思考流）。
  - 🛡️ **8 大垂直域并发 + LightRAG 接地 + HITL 门禁**：覆盖会议、邮件、文档、审批、数据、项目、HR/行政、知识 8 域；制度红线任务强校验 LightRAG 图知识库（MCP 懒加载，无证据直接 `kb_blocked` 拦截）；写操作暂存 `pending_writes`，经原生 `interrupt()` 人工批准后按 `idempotency_key` 幂等落库。
  - 🧠 **KV 前缀工作记忆与根流式交付**：实体工作记忆 + 16 轮无磁盘滚动摘要通过 `inject_turn_context` 瞬态注入，保持 `SystemMessage` KV Cache 稳定；直接在根图 `namespace=[]` 调用 `ResilientModelCaller`（共享熔断/降级/PII 脱敏），实现实时流式思考与正文交付。

> 🔗 **交互式网页体验：** [👉 打开企业智能办公助手架构图 (HTML)](docs/diagrams/arch-enterprise-office.html)（基于 Archify 生成，支持三大视角引导聚焦与深浅主题切换）

![企业智能办公助手多 Agent 协同架构](docs/assets/arch-enterprise-office.png)

### 6. 企业级 20+ Skills 矩阵
已全量完成对齐与触发验证的生产级技能矩阵，开箱即用：

| 领域分类 | 核心 Skills | 能力说明 |
|---|---|---|
| **学术与科研** | `systematic-literature-review`<br>`academic-paper-review` | 针对 arXiv 与专业学术文献进行系统化文献检索、元分析、方法论对照与论文精读评审。 |
| **数据与可视化** | `data-analysis`<br>`chart-visualization` | 自动化数据清洗、统计建模、趋势分析，自动编写并渲染规范的交互式数据图表。 |
| **深度联网调研** | `deep-research`<br>`github-deep-research` | 跨源多轮搜索引擎检索、权威信源比对（带 GitHub Token 鉴权提升限流至 5000/hr，内置 5 轮边际收敛刹车）。 |
| **代码与工程设计** | `frontend-design`<br>`web-design-guidelines`<br>`skill-creator`<br>`skill-reviewer` | 符合现代化前端视觉基线规范的组件编写、代码文档化、自定义技能生成与规范合规性评审。 |

---

<a id="secondary-development"></a>

## 二次开发指南：如何接入你的业务？

平台沉淀了一套面向生产环境的 **双形态 Harness 装配与三档代码目录范式**，开发新业务前先按场景选对模式，避免过度设计或性能劣化（完整决策与装配细则见 [Agent 设计与开发指南](apps/runtime-service/docs/standards/runtime-agent-development-guide.md)）。

### 1. 第一步：按交互形态选型与定目录（禁止过度建包）

| 场景定位 | 推荐底层范式 | 目录档位 | 典型参考实现 |
|---|---|---|---|
| **轻量工具问答 / 单域助手** | `create_agent`（Loop 图） | 档位 A（单 `agent.py` + `tools.py` + `prompts.py`） | [platform_assistant](apps/runtime-service/src/runtime_service/services/platform_assistant/) |
| **高频企业客服 / 多域协同工作流** | **静态 `Typed StateGraph` + `StaticRunDepsStore`**（零重编排） | 档位 B（分模块 `workflow.py` / `router.py` / `domains/`） | [enterprise_office](apps/runtime-service/src/runtime_service/services/enterprise_office/) |
| **长程自主调研 / 沙箱编码任务** | `create_deep_agent`（规划 + 子代理委派） | 档位 C（`agent.py` + `subagents/` + `skills/`） | [dearflow_agent](apps/runtime-service/src/runtime_service/services/dearflow_agent/) |

### 2. 第二步：装配六大生产支柱与缓存边界

- **双形态容灾与防失控**：Loop 图直接挂载 `build_model_resilience_middlewares(...)`、`ExecutionBudgetMiddleware`、`LoopDetectionMiddleware`；自定义 `StateGraph` 节点统一调用 [ResilientModelCaller](apps/runtime-service/src/runtime_service/runtime/model_caller.py)（共享熔断器 + 重试/Fallback + 出站 PII 脱敏 + `RunBudget` 超时钳位）与 `SchemaAdapter`。
- **5 层分层缓存与安全隔离**：严格区分 `http_pool.py` 传输连接池（禁用 Cookie、不存鉴权头）、静态编译图缓存（`StaticRunDepsStore`）、稳定 `SystemMessage` KV 前缀（`inject_turn_context` 瞬态注入工作记忆与滚动摘要）、只读工具结果与 MCP 120s TTL 缓存，严禁把租户凭证或用户状态塞进跨请求全局缓存（详见 [公共组件与中间件使用手册](apps/runtime-service/docs/standards/runtime-components-and-middlewares.md)）。
- **思考模式（Thinking）开关准则**：内部控制面（意图分类、DAG 规划、结构化校验、摘要压缩）必须锁定 `flash`/`standard` 关闭思考并启用 JSON 约束；仅面向用户的复杂分析与开放推理交付按需启用 `pro`/`ultra`（跨协议家族控制见 [modes.py](apps/runtime-service/src/runtime_service/runtime/modes.py) 与 [思考控制设计决策](docs/decisions/20261219-thinking-control-and-effort-ui-design.md)）。

### 3. 扩展点代码速查

| 扩展需求 | 目标代码路径 | 开发说明 |
|---|---|---|
| **新增业务 Agent 服务** | `apps/runtime-service/src/runtime_service/services/` & `graphs/` | 按三档规模建包并挂载 `runtime/` 底座能力（静态图优先复用 `StaticRunDepsStore`），在 `graphs/` 与 `runtime/capabilities.py` 注册声明 |
| **复用通用中间件 / 容灾底座** | `apps/runtime-service/src/runtime_service/middlewares/` & `runtime/` | Loop 图复用 `presets.py` 切片；静态图直接复用 `ResilientModelCaller`、`http_pool.py`、`working_memory.py` 与 `modes.py` |
| **新增自定义工具 (Tools)** | `apps/runtime-service/src/runtime_service/tools/` 或各 Service `domains/` | 使用 `@tool` 装饰器编写纯 Python 函数，区分只读与高危写边界（写操作统一经 HITL 与幂等键保护） |
| **接入第三方 / LightRAG MCP** | `apps/runtime-service` 运行时配置与 `tools/mcp.py` | 支持 HTTP/SSE/Stdio MCP，建议结合懒加载装配避免探测期和图初始化期阻塞远程握手 |
| **扩展控制面 API** | `apps/platform-api/src/platform_api/` | 遵循 `apps/platform-api/docs/handbook/` 规范新增 REST 端点、权限范围与 `context_hash` 签名字段 |
| **管理台页面二次开发** | `apps/platform-web/src/modules/` | 遵循 `control-plane-page-standard.md` 页面标准，复用 `useChatRunConfig` 与 `ReasoningCollapse` 等公共组件 |

---

<a id="frontend-showcase"></a>

## 前端体验与工作台

<a id="demo-video"></a>

### 🎬 全景实操与核心能力实测视频 (1080P · 中英双语专业配音 · 双轨内嵌字幕)

为让你身临其境感受平台在生产环境下的实际质感与工程纵深，我们制作了 1080P 60FPS 高清全景端到端实操视频，并提供**中文原版**与**英文国际版**双语母带。视频完整呈现了**真实下发重度长程调研任务（深度剖析 DeepEval 仓库架构）、任务完成万字报告呈现、展开隔离沙箱 Workspace（文件树/终端交互/Zip打包）、20+ 工业级 Skills 技能矩阵、全局任务成果归档库、Graph Studio 2.0 知识图谱工坊与 Token 精准成本核算**：

<p align="center">
  <a href="https://youtu.be/oWyuC0TKWOo" target="_blank" rel="noopener noreferrer">
    <img src="docs/assets/demo-video-cover.jpg" alt="企业级 AI Agent 平台全景实测视频" width="100%" />
  </a>
</p>

> 💡 **在线观看指南**：国内网络推荐点击 **Bilibili (免翻墙 1080P 秒开)**；海外推荐 **YouTube (1080P 60FPS)**。建议使用鼠标滚轮中键单击，或按住 `⌘ Command` (Mac) / `Ctrl` (Win) 单击以便在**新标签页**打开播放 ↗。

| 版本 | 语言与解说 | 📺 哔哩哔哩 (国内免翻墙) | 🌐 YouTube 官方 1080P | 💾 离线母带归档 (MP4 文件下载) | 📝 外挂字幕 (SRT) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 🇨🇳 **中文原版** | 微软官方神经网络专业知性女声 + 华文黑体内嵌字幕 | <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank" rel="noopener noreferrer">▶️ Bilibili 在线播放 (03:26) ↗</a> | <a href="https://youtu.be/oWyuC0TKWOo" target="_blank" rel="noopener noreferrer">▶️ YouTube 播放 (03:26) ↗</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough.mp4" target="_blank" rel="noopener noreferrer">⬇️ 下载母带 (6.3MB)</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough.srt" target="_blank" rel="noopener noreferrer">📄 demo-walkthrough.srt</a> |
| 🇺🇸 **英文国际版** | 微软官方 Jenny 纯正美音 + 专业技术术语内嵌字幕 | <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank" rel="noopener noreferrer">▶️ Bilibili 双语播放 ↗</a> | <a href="https://youtu.be/alkXoXM7b5Y" target="_blank" rel="noopener noreferrer">▶️ YouTube 播放 (03:26) ↗</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough-en.mp4" target="_blank" rel="noopener noreferrer">⬇️ 下载母带 (6.2MB)</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough-en.srt" target="_blank" rel="noopener noreferrer">📄 demo-walkthrough-en.srt</a> |

> 📌 **注**：表格中的“离线母带归档”为原始 MP4 文件直连下载通道（非网页流媒体播放）。在线观看请优先点击上方 Bilibili 或 YouTube 通道。

---

平台控制台历经多次工业级重构，消灭了早期简陋的 Demo 样貌，全面演进为高质感、高信息密度的企业级控制台：

### 1. 工业级工作区总览 (Workspace Overview)
四联核心指标看板（会话量、活跃 Agent、装配工具、运行时探针状态）、紧凑 Header 与主辅双栏高能工作流，告别空洞留白与冗余文案：

![工业级工作区总览](docs/assets/ui-workspace-overview.png)

---

### 2. 通透对话流与沉浸式沙箱 (Chat & Sandbox Workspace)
支持 Think 思考过程实时折叠展开、敏感工具 HITL 人机协同审批、秒级快照水合、三段式会话侧边栏与右侧弹性沙箱 Workspace（文件树、代码高亮、Smart Zip 流式打包下载与 PTY 交互式终端）：

![对话工作台与沙箱 Workspace](docs/assets/ui-chat-with-sandbox.png)

---

### 3. 原生知识中台工坊 (Native Knowledge Studio)
基于 LightRAG 架构深度自研，支持多模态文档解析状态追踪、Canvas 2.0 力导向图谱工坊（节点聚焦与聚类探索）与只读检索 MCP，采用单向 Scoped HMAC 鉴权，免去反向穿透隧道：

![原生知识中台工坊](docs/assets/ui-knowledge-studio.png)

---

### 4. 全新 AI 网关时序大盘与 Budgets 财务熔断看板 (AI Gateway Dashboard)
对标 `mlflow-eval-platform` 工业级监控大盘，基于 Vue 3 + ECharts 原生重构，全面适配深浅双主题：
- **黄金三要素与成本核算**：实时吞吐量面积图、P50/P90/P99 延迟分位数折线、错误率与多维度精准成本核算。
- **时序智能推导与防爆**：自适应聚合时间桶（1m/5m/1h/1d），支持 Token 堆叠、Prompt Caching 命中率与 Tokens per Request 均值走势。
- **财务预算与熔断矩阵 (Budgets)**：支持 USD 周期预算（日/周/月）与平台/项目双层作用域配置，三态进度条矩阵（完备/校准/报警）与金额智能收敛，聊天模块 429 与 SSE 流内熔断白名单拦截。
- **毫秒级穿透闭环**：图表 Tooltip 悬停下钻直接直达 Logs 标签页，并一键调起底层 Trace 链路抽屉，彻底打通宏观监控到微观排障闭环。

---

### 5. 分布式链路排障中心 (Trace & Logs DevTools)
对标大厂体验，基于 W3C `traceparent` 标准，输入全局 Trace ID 即可一键穿透跨微服务毫秒级对齐的上下文日志流与耗时瀑布，支持 **MLflow 原生全景追踪树** 与 Langfuse 双轨秒级直达：

![分布式链路排障中心](docs/assets/ui-observability-trace.png)

---

### 6. 平台内置助手全局排障抽屉 (Platform Assistant)
基于 Clean Architecture 解耦架构打造，全局浮动常驻随时唤起：
- **无级拖拽与一键宽屏**：BaseDrawer 支持自由拖拽拉伸（580px ⇄ 960px）与宽度持久化，支持一键切换宽屏排障视野。
- **错误现场上下文胶囊 (Context Pill)**：当业务会话报错时自动生成错误上下文芯片，一键点击带入助手即刻分析。
- **深度排障与全景诊断**：原生接入 MLflow 结构化诊断事件，支持按 Thread 检索会话历史 Run 与脱敏活动摘要，单次聚合排障（`inspect_run_incident`）直击现场。
- **工业级交互体验**：专职极简二选一审批卡（仅执行/不执行），抽取共享 `ReasoningCollapse` 推理折叠，无缝集成多渠道模型选择器。

---

### 7. 原生独立评测中台与多图打擂工坊 (Independent Evaluation Studio)
提供从出题、打擂、裁判、取证到告警的工业级全生命周期评测中台：
- **三段式评测工作台**：题库资产全景、考题表格汇总、打擂任务大厅无缝串联；支持内联考题编辑与 Checkbox 局部打擂。
- **多图矩阵打擂与实时追踪**：支持 `dearflow_agent`、`showcase_demo`、`reference_agent` 与 `workflow_demo` 受控并发打擂（1~5）；打擂大厅配备进度条与深色终端级实时增量日志流（`eval_run_logs`）。
- **L2 裁判防偏见与 L3 标尺闭环**：单题/矩阵打擂支持一键开启 `Position Swap`（双向位置校验消除评测偏见）与维护专家标定 `Few-shot` 黄金样例；打擂取证详情支持从 L3 人工复核意见一键沉淀为指标标尺。
- **白盒真取证与 Head-to-Head PK 对撞**：提供 5 维雷达图 + 7 维量化对比表、SSE 真实 TTFT 毫秒级性能时延拆解与 Side-by-Side 逐题正文深度对照。
- **定时巡检与退化告警**：内置时区感知 Cron 周期调度、防重入检测与相对基线退化检测，联动平台站内信与告警通道。
- **业务会话一键脱敏转 Case**：日常对话一键导出至独立评测中心，支持快速结构化建集与后台非阻塞调用 `eval_copilot` 自动提炼单轮/反事实/多轮仿真 Case v3 考题。

---

### 8. 平台与项目级 Token 用量看板 (Token Dashboard)
支持多时区按日切片、输入输出 Tokens 堆叠、缓存读命中统计与原文字符串级 12 位高精度成本核算，可按模型、Agent、项目下钻分析：

![Token 用量与成本分析看板](docs/assets/ui-token-dashboard.png)

---

### 9. 全局模型连接与 Catalog 治理 (Model Management)
统一治理全平台与项目共用的模型连接、端点防重、凭据隔离与 BYOK（自带密钥）资产库，支持 OpenAI、Claude、DeepSeek、Qwen、Doubao 等多 Provider 动态接入与无感热切换：

![全局模型连接管理](docs/assets/ui-model-management.png)

---

<a id="quick-start"></a>

## 快速开始

### 运行环境准备

- **Python**：3.11+（各服务独立依赖隔离，推荐使用 uv）
- **Node.js**：18+ / pnpm 9+
- **PostgreSQL**：14+（平台控制面与运行时执行面双库物理隔离）
- **Redis**：6.0+（支持会话队列与分布式临时缓存）

### 1. 本地原生多进程启动（开发推荐）

```bash
# 1. 激活 runtime 虚拟环境（确保依赖已安装）
source "apps/runtime-service/.venv/bin/activate"

# 2. 运行健康自检，检查数据库、Redis 连接与配置文件
bash "scripts/local-stack.sh" doctor

# 3. 自动执行数据库迁移并拉起全栈进程 (Runtime API、Worker、Platform API、Platform Web)
bash "scripts/local-stack.sh" start

# 4. 查看当前栈运行状态与端口占用
bash "scripts/local-stack.sh" status

# 5. 停止本地全栈服务
bash "scripts/local-stack.sh" stop
```

首次运行的配置初始化、数据库建表及密码配置，请查阅 [非容器化本地部署手册](docs/guides/deployment-guide.md)。

使用 Codex/Git Worktree 并行开发时，先阅读 [Worktree 开发与资源隔离规范](docs/standards/worktree-development.md)，在各 Worktree 执行 `init`、`deps`、`start`。各环境独立分配端口、数据库、Redis 和 Workspace，实际访问地址由 `status` 输出。

新 Worktree 继承主目录各 app 的 `.env` 并重写隔离字段，默认本地账号 `admin / admin123`；首次启动复用主库项目、Agent、模型与策略等基础配置，不复制对话历史，后续启动保留本环境改动。

---

### 2. Docker / Docker Compose 启动

```bash
# 选项 A：仅启动 runtime-service 执行层
docker compose -f apps/runtime-service/deploy/docker-compose.runtime-service.yml \
  --env-file apps/runtime-service/deploy/.env.runtime-service up -d

# 选项 B：启动全栈 stack（前后端独立暴露端口）
docker compose -f deploy/docker-compose.stack.yml --env-file deploy/.env.stack up -d

# 选项 C：启动全栈 stack（带 Nginx 反向代理，单端口统一入口）
docker compose -f deploy/docker-compose.stack.nginx.yml --env-file deploy/.env.stack up -d
```

完整容器指南见 [deploy/README.md](deploy/README.md) 与 [容器化零到一运行指南](docs/guides/zero-to-one-container-deploy.md)。

---

### 3. 默认访问入口与健康检查

| 模块 | 默认本地地址 | 最小健康检查指令 |
|---|---|---|
| **Platform Web** | `http://127.0.0.1:3000` | 浏览器直接访问前端管理界面 |
| **Platform API** | `http://127.0.0.1:2142` | `curl -fsS "http://127.0.0.1:2142/_system/health"` |
| **Runtime Service** | `http://127.0.0.1:8123` | `curl -fsS "http://127.0.0.1:8123/ready"` |
| **Eval Runner** | `http://127.0.0.1:8124` | `curl -fsS "http://127.0.0.1:8124/health"` |

---

## 仓库结构速览

```text
ai-agent-platform/
├── apps/
│   ├── eval-runner/        # 独立评测执行引擎 (DeepEval 网关裁判/多轮仿真/白盒真取证/时区感知 Cron)
│   ├── platform-api/       # 平台控制面后端 (FastAPI, 权限/项目/审计/Catalog/Token读模型/网关预算)
│   ├── platform-web/       # 平台控制面前端 (Vue 3, 统一管理台/流式工作区/评测中心/网关看板)
│   └── runtime-service/    # LangGraph 执行运行时 (图编排/工具装配/状态机/防爆中间件/评测双专家)
├── deploy/                 # Docker Compose 编排与可观测性集群配置 (Loki/Prometheus/Grafana)
├── docs/                   # 架构设计、场景指南与跨服务标准体系
│   ├── architecture/       # 系统架构沉淀与概念透析专篇 (六维标准)
│   ├── diagrams/           # 交互式架构与时序图表 (Archify HTML)
│   ├── guides/             # 开发者指南、部署手册与数据库运维规范
│   └── standards/          # 跨服务通信、错误信封与追踪标准
├── scripts/                # 本地栈启停管理 (local-stack.sh) 与一致性检查脚本
└── AGENTS.md               # 团队工程规范与 AI 协同开发指南
```

---

## 按目标阅读文档

- 🚀 **我想把环境跑起来：**
  - [本地开发快速上手](docs/guides/local-dev.md)
  - [本地/服务器部署手册](docs/guides/deployment-guide.md)
  - [环境变量矩阵总览](docs/guides/env-matrix.md)
- 📐 **我想深入理解架构：**
  - [系统架构文档总索引](docs/architecture/README.md)
  - [系统拓扑图与进程全景](docs/architecture/01-overview/01-system-topology.md)
  - [跨服务通信与契约规范](docs/standards/README.md)
- 🛠️ **我想进行代码二开：**
  - [AI 与开发者协作规范 (AGENTS.md)](AGENTS.md)
  - [Platform API 开发手册](apps/platform-api/docs/handbook/development-playbook.md)
  - [Platform Web 开发手册](apps/platform-web/docs/frontend-development-playbook.md)
  - [Runtime Service 标准体系](apps/runtime-service/docs/standards/README.md)
- 🐳 **我想做生产容器化发布：**
  - [容器化部署配置指南](deploy/README.md)
  - [容器升级与日常运维 Runbook](docs/runbooks/container-update-runbook.md)

---

## 当前状态与工程基线

- **生产环境运行状态**：核心全栈（Platform Web、Platform API、Runtime API、Runtime Worker）已稳定部署在生产主机（`sshmy1`），基于 Native Systemd 守护集群热重启运行，Nginx 反代流式超时调优至 600s，PostgreSQL 每日定时轮转冷备份；生产环境已全量切换至 GraphHarbor post50/015 有界状态存储。
- **全栈特性已交付闭环**：
  - **原生独立评测中台与多图打擂**：题库全景/考题汇总/打擂任务大厅三段式高密度工作台全栈落地，支持多图（`dearflow_agent` / `showcase_demo` / `reference_agent` / `workflow_demo`）并发打擂、白盒取证与 Head-to-Head PK 对撞，集成 L2 裁判防偏见（Position Swap）、L3 专家标尺闭环与 Cron 定时巡检退化告警。
  - **工业级评测双专家**：AI 出题专家（`eval_copilot`）与 AI 诊断专家（`eval_diagnosis`）全栈重构，原生支持线上会话一键脱敏提炼 Case v3、确定性 Trace 清洗、Span 耗时瀑布流与 PK 退化深度归因。
  - **平台内置助手工业级进化**：基于单 `create_agent` 原生架构，全局常驻抽屉、580px ⇄ 960px 无级拉伸、错误现场胶囊注入、MLflow 诊断事件穿透、按 Thread 检索历史 Run 与脱敏活动摘要、单次聚合排障（`inspect_run_incident`）、推理折叠（`ReasoningCollapse`）与多渠道模型切换。
  - **AI 网关预算控制与时序大盘**：ECharts 原生重构网关时序大盘与 Budgets 财务熔断看板，黄金三要素、Token 堆叠、Prompt Cache 命中率分析与图表毫秒级穿透下钻 Logs/Trace 闭环；支持 USD 周期策略与聊天/SSE 429 优雅熔断。
  - **长会话存储治理 (post50/015)**：GraphHarbor post50/015 生产全量投产，反向 JSON Patch 增量消息持久化，状态逻辑字节削减约 70%，消除快照膨胀。
  - **全链路可观测体系**：MLflow 原生全景链路追踪与会话评测适配全栈上线，支持环境变量热切换，多租户项目物理隔离；Prometheus + Grafana Kiosk 大盘内嵌；Loki TSDB 毫秒日志与 W3C `traceparent` 全链路对齐。
  - **原生知识中台**：LightRAG 体系原生集成，Canvas 2.0 力导向图谱工坊、智能问答 Studio、多模态文档解析状态透出与 Scoped HMAC 免隧道单向自治已全量通过实测。
  - **控制面与治理**：双层 RBAC、项目隔离、PII 脱敏、Token 看板可重建聚合读模型、会话与运行时数据 30 天生命周期（TTL）自动清理全量实装。
  - **智能体运行时韧性**：防爆中间件（溢出落盘、虚拟折叠、50行截断、预算软停机、调研刹车、弹性 MCP）与大模型前缀缓存加固（KV Cache Prefix Hardening）全部实战投产。
- **代码质量与门禁总检**：
  - **Python 后端全仓**：Ruff 100% 格式化清零（0 errors），保持端到端可执行契约回归全绿。
  - **前端 Platform Web**：全仓 190+ 套测试套件、1150+ 项 Vitest 单元测试全部通过，`vue-tsc` 0 错误，ESLint 0 错误，生产构建一次性成功。

---

## 支持与交流

如果你在企业内部落地 Agent 平台、使用 LangGraph 进行二次开发或使用 MCP 扩展能力时遇到问题，欢迎交流探讨：

个人微信号：

<img src="docs/assets/image-20250531212549739.png" alt="个人微信号" width="280"/>

---

<a id="acknowledgements"></a>

## 致谢与技术核心

本项目在持续演进过程中，深度受益于以下开源项目与核心工程思想：

### 核心灵感与架构支柱（Technical Core）
- [open-swe](https://github.com/langchain-ai/open-swe)：提供了现代化沙箱工作区（Artifacts Workspace）、多终端 PTY 会话流及工业级工程交互模型的核心灵感。
- [deepagents](https://github.com/langchain-ai/deepagents)：提供了复杂长程任务分解、子智能体协同编排及调用历史轨迹持久化的关键设计参考。
- [deer-flow](https://github.com/bytedance/deer-flow)：提供了生产级端到端智能体流式执行、记忆闭环治理与全链路工程落地的核心思想。

### 生态基石与重要参考
- [LangGraph / LangChain](https://docs.langchain.com/langgraph)：提供了卓越的状态图编排核心与智能体运行时抽象。
- [FastAPI](https://fastapi.tiangolo.com/)：高并发控制面与异步网关接口的可靠基石。
- [FastMCP](https://gofastmcp.com/)：模型上下文协议（MCP）工程化落地的重要参考。
- [Langfuse](https://langfuse.com/)：提供全链路 LLM 可观测性追踪、版本指纹采集与 Fail-Soft 遥测上报支持。
- [MLflow](https://mlflow.org/)：提供 GenAI 全景 Tracing 链路追踪、反馈挂载与评测诊断证据底座。
- [DeepEval](https://github.com/confident-ai/deepeval)：为离线与在线评估体系提供 L2 大模型裁判（LLM-as-a-Judge）核心评分能力支持。
- [Wei-Shaw/sub2api](https://github.com/Wei-Shaw/sub2api/tree/main)：提供了极具质感的前端后台工作台排布与交互美学启发。
- [HKUDS/LightRAG](https://github.com/HKUDS/LightRAG)：知识检索与图结构 RAG 探索的重要参考。

---

## 开源协议与引用规范

本项目以开源方式持续演进，欢迎学习、参考与基于本项目搭建商业化产品。若你在公开技术分享、衍生开源项目或商业发行版中使用了本项目的代码或架构设计，请注明原项目出处：

```text
Based on Enterprise AI Agent Platform:
https://github.com/ljxpython/ai-agent-platform
```
