<h1 align="center">企业级 AI Agent 平台</h1>

<p align="center"><strong>面向二次开发与企业落地的 AI Agent 平台底座 · 基于 LangGraph 生态体系</strong></p>

<p align="center"><a href="README.en.md">English</a> | 中文</p>

<p align="center">
  <img src="https://img.shields.io/badge/LangGraph-Runtime%20Core-111827" alt="LangGraph Runtime Core" />
  <img src="https://img.shields.io/badge/GraphHarbor-状态持久化-F59E0B" alt="GraphHarbor" />
  <img src="https://img.shields.io/badge/FastAPI-Platform%20API-009688" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Vue-3%20管理控制台-42B883" alt="Vue 3" />
  <img src="https://img.shields.io/badge/LightRAG-知识库中心-059669" alt="LightRAG" />
  <img src="https://img.shields.io/badge/MLflow-链路追踪-0284C7" alt="MLflow" />
  <img src="https://img.shields.io/badge/EvalRunner-评测中心-8B5CF6" alt="EvalRunner" />
  <img src="https://img.shields.io/badge/Docker-流式沙箱-2563EB" alt="Docker Sandbox" />
  <img src="https://img.shields.io/badge/HITL-人机协同审批-DC2626" alt="HITL" />
  <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank"><img src="https://img.shields.io/badge/Bilibili-哔哩哔哩实测-00A1D6?logo=bilibili&logoColor=white" alt="Bilibili Demo" /></a>
  <a href="https://youtu.be/oWyuC0TKWOo" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-中文实测%201080P-FF0000?logo=youtube" alt="YouTube Demo (Chinese)" /></a>
  <a href="https://youtu.be/alkXoXM7b5Y" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-English%201080P-FF0000?logo=youtube" alt="YouTube Demo (English)" /></a>
  <a href="https://github.com/ljxpython/ai-agent-platform/releases/latest"><img src="https://img.shields.io/github/v/release/ljxpython/ai-agent-platform" alt="Latest Release" /></a>
</p>

<p align="center">
  <a href="https://ljxpython.github.io/ai-agent-platform-docs/" target="_blank">🌐 架构官网与文档站</a> ·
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

很多团队做 Agent 容易停留在 Demo 阶段：鉴权、业务逻辑、模型调用、状态存储和前端全揉在一起，一到真实业务里就会遇到权限缺失、长任务上下文撑爆、工具死循环、状态丢失和账单失控。

这个项目是一套**可直接用于二次开发、搭建企业私有 AI Agent 平台**的工程底座。针对上面这些问题，我们在架构上给出了四个直接的回答（详细设计思路见 [企业级 Agent 知识库](docs/knowledge/README.md)）：

- **把概率模型关进确定性笼子**：不是所有场景都要上复杂的多智能体。简单任务用固定流程编排，复杂任务才上状态机循环；预算上限、工具调用次数、循环拦截和敏感操作审批全部由代码硬控制，不靠 Prompt 祈祷模型听话。
- **平台治理与 Agent 执行彻底解耦**：控制面（`platform-api`）只管登录鉴权、多租户隔离、模型目录、计费和审计；执行面（`runtime-service`）只管图编排、工具调用和状态保存。两层之间通过 60 秒短时委托令牌（Delegation JWT）通信，互不耦合。
- **把工程韧性做进运行时**：上下文超长自动落盘与折叠、工具连续报错自动熔断、预算耗尽温和收尾、Docker 沙箱隔离执行，保证长耗时任务跑得稳、可恢复。
- **基于主流开源生态的二开骨架**：基于 `LangGraph / LangChain` 生态，吸收了 `open-swe`、`deepagents` 与 `deer-flow` 的工程做法，预留了清晰的扩展点（自定义图、Tools、MCP、Skills），业务团队拉下来就能按需装配。

<a id="system-overview"></a>

## 系统总览

整个系统由六个核心模块构成，职责边界如下：

| 模块 | 目录 / 位置 | 职责说明 | 核心技术栈 |
|---|---|---|---|
| **控制面后端 (`Platform API`)** | `apps/platform-api` | 登录鉴权、双层 RBAC、项目隔离、审计日志、模型目录、PII 脱敏、AI 网关预算控制与 60s 委托代理 | FastAPI + SQLAlchemy + PostgreSQL |
| **管理控制台 (`Platform Web`)** | `apps/platform-web` | 工作台看板、流式对话、沙箱文件/终端、知识图谱、排障中心、网关看板与评测界面 | Vue 3 + Vite + Tailwind CSS + Pinia + ECharts |
| **执行引擎 (`Runtime Service`)** | `apps/runtime-service` | LangGraph 图调度、工具与 MCP 装配、防爆/限流中间件、断点恢复与 SSE 保活推送 | Python 3.13+ + LangGraph + GraphHarbor + Redis |
| **评测中心 (`Eval Studio & Runner`)** | `apps/eval-runner` + 全栈 | 题库管理、多图并发打擂、Head-to-Head PK、规则与模型裁判（DeepEval）、定时巡检与线上会话转 Case | Python 3.13+ + DeepEval + Cron + Platform API/Web |
| **知识库中心 (`Knowledge Studio`)** | 跨服务集成 | 文档解析、Canvas 力导向知识图谱、单向免隧道 Scoped HMAC 鉴权与只读检索 MCP | LightRAG + Canvas 2.0 + PostgreSQL |
| **监控与排障 (`Observability`)** | `deploy/observability` + 全栈 | W3C `traceparent` 全链路穿透、MLflow / Langfuse 追踪、Loki 日志检索与 Prometheus + Grafana 看板 | MLflow + Langfuse + Loki + Prometheus + Grafana |

<a id="architecture-diagrams"></a>

## 架构与链路图解

### 1. 系统架构全景图

> 🔗 **交互式网页体验：** [👉 打开全屏交互式架构图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-system-overview.html)（基于 Archify 生成，支持节点语义聚焦、视口缩放、深浅主题切换与全要素搜索）

![系统架构全景图](docs/assets/arch-system-overview.png)

- **前端工作台（Client Layer）**：Vue 3 单页应用，提供工作区看板、流式对话、沙箱 Workspace、知识图谱工坊与排障抽屉。
- **平台控制面（Control Plane）**：Platform API 负责身份鉴权、双层 RBAC 权限与审计，向后签发 60 秒短时 Delegation JWT。
- **运行时执行面（Execution Plane）**：Runtime API 与 Worker 解耦，由 LangGraph 状态机驱动智能体，状态由 GraphHarbor 落库，支持长任务运行与断点恢复。
- **知识库中心（Knowledge Studio）**：基于 LightRAG，提供力导向图谱工坊与只读检索 MCP，采用单向 Scoped HMAC 验签，不需要反向穿透隧道。
- **沙箱与外部生态（Sandbox & Cloud）**：Docker 沙箱与流式打包下载，支持标准 MCP 插件和多家大模型 Provider 接入。
- **监控与排障（Observability）**：基于 W3C `traceparent` 标准，支持 MLflow 与 Langfuse 追踪切换，结合 Loki 按单一 `trace_id` 对齐微服务上下文日志。

---

### 2. Agent 执行请求链路时序

> 🔗 **交互式网页体验：** [👉 打开全屏交互式时序图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/seq-agent-run.html)（支持三阶段分段探索与完整链路追踪）

![Agent 执行请求链路时序图](docs/assets/seq-agent-run.png)

- **阶段一（鉴权与参数组装）**：Platform API 拦截用户请求，从数据库读取当前项目启用的模型参数、可用工具白名单和系统 Prompt，组装成受控配置下发给 Runtime。
- **阶段二（图编排与工具循环）**：Runtime Worker 接管任务，驱动 LangGraph 状态机向大模型发起推理；模型调用工具或 MCP 时进入执行或人工审批（HITL）流，完成后带着结果继续推理。
- **阶段三（SSE 流式透传）**：执行状态通过 SSE 实时推送，网关层自动注入保活心跳与 8MiB 帧大小保护，前端支持流式渲染与断线恢复。

---

### 3. 二次开发扩展点全景

> 🔗 **交互式网页体验：** [👉 打开全屏交互式扩展点图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-extension-points.html)（清晰划定二开边界）

![二次开发扩展点全景图](docs/assets/arch-extension-points.png)

- **二开业务定制区（右侧）**：业务开发者主要编写自定义 Agent 图、业务 Tools、Skills 技能包以及挂载标准 MCP 服务。
- **核心基础设施骨架（左下）**：鉴权、网关、状态持久化、SSE 通道等基础设施开箱即用，一般不需要侵入修改。

---

### 4. 高可用高并发 K8s 演进架构

> 🔗 **交互式网页体验：** [👉 打开全屏交互式高并发架构图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-high-concurrency-k8s.html)（支持 4 层演进视图聚焦：K8s 扩缩容、限流熔断、监控告警、灰度回滚）

![高可用高并发 K8s 演进架构图](docs/assets/arch-high-concurrency-k8s.png)

- **分层扩缩与优雅下线**：接入层（Platform API）按 `active_sse_connections` 扩容，编排层（Runtime）按 `in_flight_runs` 与队列深度扩缩并配置 240s 优雅下线，沙箱池通过 `Taint / NodeAffinity` 隔离在独立节点。
- **分布式限流与熔断**：Redis 集群统一承载租户并发计数、上游模型 TPM/RPM 令牌桶、跨 Pod 熔断器及只读工具短 TTL 缓存；沙箱满载时返回 429 背压保护宿主机。
- **灰度切换与状态兼容**：Prompt 与模型路由由控制面快速切换回滚，代码发布走金丝雀 Pod；PostgreSQL Checkpointer Schema 保持向后兼容，保证跨版本 HITL 审批可恢复。
- **延伸阅读**：[高并发部署理论篇](docs/knowledge/high-concurrency-agent-deployment-theory.md) · [当前项目实践篇](docs/knowledge/high-concurrency-agent-deployment-practice.md) · [演进决策备忘](docs/decisions/20261218-high-concurrency-k8s-deployment-architecture.md)

---

<a id="production-resilience"></a>

## 生产级工程韧性与安全防御

跑长耗时任务、代码分析或深度调研时，Agent 最容易出现上下文撑爆、死循环卡死、账单超标和超时断开。平台把常见防护直接做进了运行时和网关层（完整六大支柱理论与源码对照见 [企业级 Agent 知识库](docs/knowledge/README.md)）：

### 1. 上下文与记忆防爆
- **大输出落盘与首尾截断**：工具单次输出过大（如全库搜索）时自动写入磁盘，只把摘要和文件路径放回上下文；文件读取与命令输出默认只保留首尾各 50 行，防止超大输出一次性挤爆窗口。
- **历史工具输出折叠**：长对话自动折叠早期工具的原始返回结果，保留关键 `tool_call_id` 配对结构，减少长会话的 Token 消耗和压缩频率。
- **保住大模型前缀缓存（KV Cache）**：固定提示词留在 `SystemMessage` 保持稳定，易变的工作记忆和当前上下文按轮次临时拼在最新用户消息前，同一轮工具循环内前缀冻结，避免反复击穿供应商的缓存。

### 2. 预算、死循环与财务刹车
- **执行预算与死循环拦截**：对单次运行的工具调用次数、Token 消耗和联网搜索轮次设上限（如常规调研限制在 3~5 次搜索、2~4 篇精读）；同一工具连续报错会触发 `LoopDetection` 拦截；Token 预算耗尽时触发软收尾，让模型总结已有进展，而不是直接报错中断。
- **AI 网关财务熔断**：支持按日/周/月以及“平台全局 / 单个项目”设置美元预算上限，按调用记账并在准入前校验。超限后在聊天入口和 SSE 流内返回 `429` 拦截提示。
- **思考模式按需分级**：意图分类、规划、结构化校验等内部控制节点默认关闭思考（`flash` / `standard`）并锁定 JSON 输出，只在面向用户的复杂推理时按需打开 `pro` / `ultra`，降低延迟和费用。

### 3. 工具容错、权限与沙箱隔离
- **MCP 超时隔离与降级**：加载外部 MCP 服务时带有 10 秒超时和异常捕获，单个服务挂掉时自动降级，不会导致整个 Agent 无法启动。
- **写操作审批与幂等**：敏感工具和写操作先暂存待办，经人工审批（HITL）确认后再按幂等键落库，防止模型幻觉或重试引起重复写入。
- **沙箱隔离与流式打包**：代码与文件操作隔离在本地沙箱或 Docker 容器中；下载工作区产物时采用 `ZIP_STORED` 流式直出，不把文件全量读进内存，避免大文件打包时拖慢或撑爆内存。

### 4. 长会话持久化与异步防超时
- **增量状态存储**：采用 GraphHarbor（post50/015）增量存储方案，用反向 JSON Patch 记录状态变更，支撑长会话断点恢复与历史审批回溯（内部长会话回放验证中明显降低了状态存储体积）。
- **长任务异步化与状态收敛**：如“会话转评测 Case”等耗时操作通过 FastAPI `BackgroundTasks` 异步执行（202 Accepted），完成后通过站内通知中心推送结果；前端在回放历史会话和取消任务（Stop）时做状态收敛与草稿回填，避免界面错乱。

---

<a id="agent-ecosystem"></a>

## 内置智能体生态与技能矩阵

仓库内置了从教学样板、通用研究编码到垂直办公和平台运维的几类典型智能体，二开时可以直接拿来当参考：

### 1. 教学入门智能体：`showcase_demo`
- **定位**：新人熟悉平台机制的最小示例。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/demo/showcase_demo/`
- **包含能力**：工具调用、人工审批中断（HITL）、子智能体协作与轨迹回放、沙箱工作区与产物预览、MCP 工具动态挂载。

### 2. 复杂任务标杆：`DeerFlow Agent`
- **定位**：处理长程调研、代码编写和复杂多步骤任务的智能体。
- **设计参考**：吸收了 `bytedance/deer-flow`、`langchain-ai/deepagents` 与 `langchain-ai/open-swe` 的工程做法。
- **核心能力**：
  - **多模式调度**：支持探索研究（Research）、写代码（Coding）、规划（Planning）与子智能体任务分发。
  - **三层记忆流水线**：后台异步提取记忆（不阻塞主请求），配合中文混合分词 + IDF + MMR 多样性检索与近重复合并。
  - **沙箱与交互式终端（PTY）**：支持本地隔离沙箱与 Docker 容器沙箱，前端可直接浏览文件树、在线预览代码、流式打包下载，并在 xterm 终端里执行受审计的命令。

### 3. 平台内置助手：`Platform Assistant`
- **定位**：常驻平台全局的运维排障与使用指南助手。
- **源码位置**：`apps/platform-web/src/modules/platform-assistant/` 与 `apps/platform-api/src/platform_api/services/assistant/`
- **核心能力**：
  - **跨服务排障**：基于单 `create_agent` 架构，支持平台指标诊断、受管只读 SQL 查询、跨微服务 Trace 查询、按 Thread 检索历史 Run 与脱敏活动摘要（`inspect_run_incident`）以及 MLflow 诊断事件拉取。
  - **使用指南检索**：按用户当前所在页面上下文检索平台操作文档。
  - **前端交互**：全局浮动抽屉支持 `580px ⇄ 960px` 拖拽调节和一键宽屏，业务报错时自动带入错误上下文胶囊，支持二选一极简审批卡和推理过程折叠。
  - **安全边界**：不挂沙箱，执行严格的租户/项目 ACL 反查与敏感字段脱敏。

> 🔗 **交互式网页体验：** [👉 平台助手系统架构图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-platform-assistant.html) · [👉 平台助手排障工作流 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/workflow-platform-assistant.html)

![Platform Assistant 系统架构](docs/assets/arch-platform-assistant.png)

![Platform Assistant 排障业务工作流](docs/assets/workflow-platform-assistant.png)

### 4. 评测双专家：`Eval Copilot` & `Eval Diagnosis`
- **定位**：支撑评测中心运行的两个专用智能体。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/eval/`
- **分工说明**：
  - **AI 出题专家 (`eval_copilot`)**：接入线上会话脱敏快照，提炼单轮、反事实与多轮仿真 Case v3 考题，并在入库前做结构化校验与人工确认。
  - **AI 诊断分析师 (`eval_diagnosis`)**：负责评测失败归因。内置 Trace 清洗器（剥离敏感信息、生成耗时瀑布流、识别死循环段），支持拉取跨服务日志与 MLflow Trace、分析 Head-to-Head PK 退化原因并输出优化建议。

> 🔗 **交互式网页体验：** [👉 评测双专家与执行引擎架构图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-eval-system.html) · [👉 需求转评测集与运行闭环图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/workflow-eval-authoring-and-run.html)

![评测双专家与并发执行引擎系统架构](docs/assets/arch-eval-system.png)

![Agent 需求转化可执行评测集与运行闭环](docs/assets/workflow-eval-authoring-and-run.png)

### 5. 企业智能办公样板：`Enterprise Office Assistant` (`enterprise_office_assistant`)
- **定位**：展示如何在平台落地“低延迟、强确定性、防幻觉、可审批”的企业内部办公助手。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/enterprise_office/`
- **核心设计**：
  - **静态编译图与连接池**：基于单次静态编译的 `Typed StateGraph`、`StaticRunDepsStore` 依赖注入和 `runtime/http_pool.py` 连接池，避免每轮对话重新构图。
  - **L0 / L1 / L2 三级路由**：L0 词表与本地向量匹配短路直出；L1 分诊与 L2 DAG 并发规划锁定 `Flash` 无思考模式 + `json_object` 输出；只在最终答复时按配置开启思考流。
  - **8 域并发 + 知识库校验 + HITL 审批**：覆盖会议、邮件、文档、审批、数据、项目、HR/行政、知识 8 个域；涉及制度红线必须查 LightRAG 知识库，无证据直接拦截（`kb_blocked`）；写操作暂存 `pending_writes`，经人工 `interrupt()` 批准后按幂等键落库。
  - **工作记忆注入**：实体记忆与 16 轮滚动摘要通过 `inject_turn_context` 临时注入，保持系统提示词不变以命中 KV Cache。

> 🔗 **交互式网页体验：** [👉 打开企业智能办公助手架构图 (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-enterprise-office.html)

![企业智能办公助手多 Agent 协同架构](docs/assets/arch-enterprise-office.png)

### 6. Stage 3 混合编排生产标杆：`Enterprise Workflow Hybrid` (`enterprise_workflow_hybrid`)
- **定位**：在 `enterprise_office_assistant` 基础上，面向多域并发、长文本隔离检索与强审计场景的 Stage 3 混合架构标杆（**混合 DAG + 有界只读 Sub-Agent + 外层硬门控**）。
- **源码位置**：`apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/`
- **核心设计**：
  - **静态 9 节点图与零信任组合根**：基于单次静态编译的 `STATIC_HYBRID_GRAPH` 与 `StaticRunDepsStore`（`HYBRID_DEPS_STORE`）隔离运行期依赖（`HybridRunDeps`），内置 `ResilientModelCaller` 双模型容灾（`flash_caller` / `pro_caller`）、`PiiRedactionConfig` 脱敏与 `RunBudget` 预算守卫。
  - **L0 / L1 / L2 分级路由与 Kahn 混合波次执行**：`L0` 规则/向量短路与 `L1` 分诊快速收口；进入 `L2` 后先做 Kahn 判环 DAG 规划，顶层 Planner 仅见 5 个直调业务域与 2 个 Sub-Agent 入口（`HybridDomainRegistry`），按拓扑波次并发推进（每波不超过 4 并发）。
  - **有界只读 Sub-Agent 隔离域**：将合规特批 DOA（`compliance_approval`）与长合同跨版本法务审计（`contract_audit`）下沉为受限内部只读循环（`max_model_calls=20`、`max_tool_calls=24`），禁止 Sub-Agent 直接落库，写动作仅能以提案上交外层白名单校验；依托 `runtime/custom_graph_protocol.py` 将内部步骤与证据实时投影至前端双层可折叠追踪面板。
  - **外层 Critic 4 路裁判与幂等 HITL**：串联 `LightRAG` 制度红线懒加载核查（无依据直接触发 `kb_blocked` 阻断）、参数歧义触发 `clarify -> l2_plan` 澄清重规划、跨系统事实冲突与利益回避自审，并通过 `interrupt()` 审批门按幂等键确认落库。

> 🔗 **交互式网页体验：** [👉 打开 Stage 3 系统架构图 (HTML)](docs/diagrams/arch-enterprise-workflow-hybrid.html) · [👉 打开 Stage 3 全链路业务工作流图 (HTML)](docs/diagrams/workflow-enterprise-workflow-hybrid.html)

![enterprise_workflow_hybrid 系统架构图](docs/assets/arch-enterprise-workflow-hybrid.png)

![enterprise_workflow_hybrid 全链路业务工作流图](docs/assets/workflow-enterprise-workflow-hybrid.png)

### 7. 内置 Skills 矩阵
仓库自带 20+ 常用技能包，按需挂载即可使用：

| 领域分类 | 核心 Skills | 能力说明 |
|---|---|---|
| **学术与科研** | `systematic-literature-review`<br>`academic-paper-review` | arXiv 与学术文献检索、方法论对比与论文评审 |
| **数据与可视化** | `data-analysis`<br>`chart-visualization` | 数据清洗、统计分析与交互式图表生成 |
| **深度联网调研** | `deep-research`<br>`github-deep-research` | 多轮搜索与信源比对（带 GitHub Token 鉴权与搜索轮次上限控制） |
| **代码与工程设计** | `frontend-design`<br>`web-design-guidelines`<br>`skill-creator`<br>`skill-reviewer` | 前端组件生成、视觉规范检查与自定义技能编写/评审 |

---

<a id="secondary-development"></a>

## 二次开发指南：如何接入你的业务？

新接入一个业务 Agent，不用从零搭架子，按下面四步走就行（完整细则见 [Agent 设计与开发指南](apps/runtime-service/docs/standards/runtime-agent-development-guide.md)）：

### 1. 第一步：先选对图结构，别一上来就写复杂多智能体
- **单域问答 / 工具助手**：用单循环图（`create_agent`），一个目录放 `agent.py` + `tools.py` + `prompts.py` 即可（参考 [platform_assistant](apps/runtime-service/src/runtime_service/services/platform_assistant/)）。
- **固定流程 / 高频多域业务**：用静态编译的 `Typed StateGraph` + `StaticRunDepsStore`，拆成 `workflow.py` / `router.py` / `domains/`，消除每轮重新构图的开销（参考 [enterprise_office](apps/runtime-service/src/runtime_service/services/enterprise_office/)）。
- **复杂跨域审计 / 混合工作流（Stage 3）**：在静态 `StateGraph` 波次 DAG 之上将复杂域封装为有界只读 Sub-Agent，外层做提案白名单校验、Critic 审计与 HITL 审批，并通过 `runtime/custom_graph_protocol.py` 对齐前端双层步骤追踪与同 ID 流式交付（参考 [enterprise_workflow_hybrid](apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/) 与 [自定义 StateGraph 接入规范](apps/runtime-service/docs/standards/custom-stategraph-integration.md)）。
- **长程调研 / 沙箱写代码**：用带规划和子智能体委派的 `create_deep_agent`（参考 [dearflow_agent](apps/runtime-service/src/runtime_service/services/dearflow_agent/)）。

### 2. 第二步：怎么装上下文和记忆？
- **保住缓存，别乱改系统提示词**：固定规则放进 `SystemMessage` 就别再每轮拼接变量了。用户当前状态、实体记忆、近期对话滚动摘要这类每轮会变的内容，统一通过上下文注入钩子（`inject_turn_context`）临时插在最新用户消息前面。
- **记忆与知识库按需挂接**：长期记忆由后台异步提取并写入检索池，不拖慢当前对话响应；企业私有文档接入知识库中心，通过只读检索 MCP 按当前项目权限召回。
- **严禁串号**：所有跨请求的连接池和静态图缓存（`http_pool.py`、`StaticRunDepsStore`）禁止存放用户 Token 或租户状态，认证信息只在单次运行上下文里传递。

### 3. 第三步：怎么加工具容错和安全护栏？
- **区分只读工具和写操作**：用 `@tool` 写工具函数。查询类直接执行；涉及发邮件、改数据库、提交审批等写操作，先暂存待办并触发平台人工审批（HITL `interrupt()`），批准后按幂等键（`idempotency_key`）落库。
- **直接复用现成护栏，不用自己造**：
  - 如果是 Loop 图，直接挂 `middlewares/presets.py` 提供的模型容错、预算上限（`ExecutionBudgetMiddleware`）、防死循环（`LoopDetectionMiddleware`）和工具超时中间件。
  - 如果是自定义 `StateGraph` 节点，统一调用 [ResilientModelCaller](apps/runtime-service/src/runtime_service/runtime/model_caller.py) 调模型，它已经内置了熔断器、失败重试/备用模型切换、出站 PII 脱敏和超时限制。
- **控制思考开关成本**：分类、路由、JSON 规划这类内部节点，通过 [modes.py](apps/runtime-service/src/runtime_service/runtime/modes.py) 锁定 `flash` / `standard`（关闭思考），把慢且贵的深度思考留给最终回答（详见 [公共组件与中间件使用手册](apps/runtime-service/docs/standards/runtime-components-and-middlewares.md)）。

### 4. 第四步：可观测和评测怎么接？
- 只要按规范把新图注册到 `graphs/` 和 `runtime/capabilities.py`，请求经过控制面网关后就会自动带上 `trace_id`：Loki 日志关联、MLflow / Langfuse 链路追踪、Token 成本记账以及在评测中心里选图打擂都会直接生效，不用在业务代码里单独埋点。

### 扩展点代码速查

| 扩展需求 | 目标代码路径 | 开发说明 |
|---|---|---|
| **新增业务 Agent** | `apps/runtime-service/src/runtime_service/services/` & `graphs/` | 按对应规模建包，静态图优先复用 `StaticRunDepsStore`，并在 `graphs/` 与 `runtime/capabilities.py` 注册 |
| **复用护栏与公共组件** | `apps/runtime-service/src/runtime_service/middlewares/` & `runtime/` | Loop 图复用 `presets.py`；静态图复用 `ResilientModelCaller`、`http_pool.py`、`working_memory.py` 与 `modes.py` |
| **新增自定义工具** | `apps/runtime-service/src/runtime_service/tools/` 或各 Service `domains/` | 使用 `@tool` 编写，区分只读与高危写操作，写操作接入 HITL 与幂等键 |
| **接入外部 / 知识库 MCP** | `apps/runtime-service` 配置与 `tools/mcp.py` | 支持 HTTP/SSE/Stdio MCP，建议懒加载，避免探测或初始化时阻塞远程握手 |
| **扩展控制面接口** | `apps/platform-api/src/platform_api/` | 按 `apps/platform-api/docs/handbook/` 规范新增 REST 接口与权限范围 |
| **扩展管理台页面** | `apps/platform-web/src/modules/` | 按 `control-plane-page-standard.md` 规范开发，复用 `useChatRunConfig` 与 `ReasoningCollapse` 等组件 |

---

<a id="frontend-showcase"></a>

## 前端体验与工作台

<a id="demo-video"></a>

### 🎬 实操演示视频 (1080P · 中英文双语配音)

下面这段 03:26 的实操录像展示了长程调研任务下发、报告生成、隔离沙箱 Workspace（文件树 / 终端交互 / Zip 打包）、Skills 技能、知识图谱工坊与 Token 成本核算等核心界面：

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

控制台主要功能界面如下：

### 1. 工作区总览 (Workspace Overview)
展示会话量、活跃 Agent、装配工具数、运行时健康状态，以及最近对话和快速入口：

![工业级工作区总览](docs/assets/ui-workspace-overview.png)

---

### 2. 对话流与沙箱工作区 (Chat & Sandbox Workspace)
支持思考过程折叠展开、敏感工具 HITL 审批、三段式会话侧边栏，以及右侧沙箱工作区（文件树、代码高亮、流式打包下载和 PTY 交互式终端）：

![对话工作台与沙箱 Workspace](docs/assets/ui-chat-with-sandbox.png)

---

### 3. 知识库中心 (Knowledge Studio)
基于 LightRAG，支持文档解析状态追踪、Canvas 2.0 力导向图谱工坊与只读检索 MCP，采用单向 Scoped HMAC 鉴权，不需要反向穿透隧道：

![原生知识中台工坊](docs/assets/ui-knowledge-studio.png)

---

### 4. AI 网关看板与预算管理 (AI Gateway Dashboard)
基于 Vue 3 + ECharts 构建，适配深浅双主题：
- **时序指标与成本**：展示请求吞吐、P50/P90/P99 延迟分位、错误率、Token 堆叠、Prompt Caching 命中率与成本统计，支持自适应时间桶（1m/5m/1h/1d）。
- **预算与熔断 (Budgets)**：支持按日/周/月和平台/项目作用域配置美元预算，超限时在对话与 SSE 流内返回 `429` 拦截提示。
- **日志与链路下钻**：图表 Tooltip 点击可直接跳到 Logs 页并打开对应的 Trace 详情抽屉。

---

### 5. 分布式链路排障中心 (Trace & Logs DevTools)
基于 W3C `traceparent` 标准，输入全局 Trace ID 即可查看跨微服务的日志流与耗时瀑布，并支持跳转 MLflow 或 Langfuse 查看完整调用树：

![分布式链路排障中心](docs/assets/ui-observability-trace.png)

---

### 6. 平台内置助手抽屉 (Platform Assistant)
全局常驻的浮动排障与问答抽屉：
- **可调宽与宽屏**：支持 `580px ⇄ 960px` 拖拽调整与一键宽屏。
- **错误上下文带入**：业务会话报错时自动生成错误胶囊，点击直接带入助手分析。
- **链路排障**：接入 MLflow 诊断事件，支持按 Thread 检索历史 Run 与脱敏摘要（`inspect_run_incident`）。
- **审批与推理折叠**：提供“执行/不执行”二选一审批卡、推理过程折叠和模型切换。

---

### 7. 评测中心与打擂工坊 (Eval Studio)
提供从建题、并发打擂、裁判打分到对比复盘的评测工作台：
- **工作台与局部重跑**：串联题库概览、考题表格和打擂大厅，支持行内编辑考题与勾选部分用例局部运行。
- **多图并发打擂**：支持多个 Agent 图受控并发运行（1~5），打擂大厅实时展示进度条与增量日志流（`eval_run_logs`）。
- **裁判防偏见与标尺沉淀**：支持开启 `Position Swap`（交换位置消除裁判偏见）与维护 `Few-shot` 标尺样例；人工复核意见可直接沉淀为标尺。
- **对比分析与定时巡检**：提供雷达图、量化对比表、SSE 首字延迟（TTFT）拆解与逐题正文对照；支持时区感知 Cron 定时巡检与基线退化告警；日常对话可一键脱敏转成评测集或交由 `eval_copilot` 提炼 Case v3。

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

- **Python**：3.13+（各服务独立依赖隔离，推荐使用 `uv`）
- **Node.js**：`>=20.17.0 <23` / `pnpm 10.5.1`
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
  - [Worktree 并行开发与资源隔离规范](docs/standards/worktree-development.md)
- 🧠 **我想搞懂 Agent 架构设计与工程原理：**
  - [企业级 Agent 知识库导航 (25 篇理论与实践)](docs/knowledge/README.md)
  - [系统架构文档总索引](docs/architecture/README.md)
  - [跨服务通信与契约规范](docs/standards/README.md)
- 🛠️ **我想做业务二次开发：**
  - [AI 与开发者协作规范 (AGENTS.md)](AGENTS.md)
  - [Agent 设计与开发指南](apps/runtime-service/docs/standards/runtime-agent-development-guide.md)
  - [公共组件与中间件使用手册](apps/runtime-service/docs/standards/runtime-components-and-middlewares.md)
  - [Platform API 开发手册](apps/platform-api/docs/handbook/development-playbook.md)
  - [Platform Web 开发手册](apps/platform-web/docs/frontend-development-playbook.md)
- 📋 **我想了解当前功能进度与最近改动：**
  - [全仓库功能现状总览 (FEATURES.md)](docs/FEATURES.md)
  - [项目当前状态快照 (CONTEXT.md)](docs/CONTEXT.md)
  - [版本更新日志 (CHANGELOG.md)](docs/CHANGELOG.md)
- 🐳 **我想做容器化发布与运维：**
  - [容器化部署配置指南](deploy/README.md)
  - [容器升级与日常运维 Runbook](docs/runbooks/container-update-runbook.md)

---

## 当前状态与工程基线

截至 `2026-12-19`（详见 [CONTEXT.md](docs/CONTEXT.md) 与 [FEATURES.md](docs/FEATURES.md)）：

- **生产环境运行范围**：
  - 核心全栈（`platform-web`、`platform-api`、`runtime-api`、`runtime-worker`、EvalFlow/MLflow 以及 Loki/Prometheus/Grafana）已在内部环境部署运行。
  - 已上线能力包括：GraphHarbor `post50/015` 增量状态存储、AI 网关看板、知识库中心、评测打擂大厅、AI 诊断分析师与平台内置助手核心链路。
- **主干近期落地（已完成本地及关联回归验证，暂未部署生产）**：
  - **企业智能办公助手样板 (`enterprise_office_assistant`)**：完成 8 个垂直域、单次静态编译图（`STATIC_OFFICE_GRAPH`）、MCP 懒加载与 120s 元数据自愈缓存，关联回归测试通过。
  - **全模型家族思考开关治理 (`runtime/modes.py`)**：统一 `flash` / `standard` 显式关闭思考、`pro` / `ultra` 按需开启思考，并完成前后端开关对齐。
  - **部分持续推进项**：评测中台防呆与执行治理、AI 网关预算控制（含部分生产环境待补验证项）仍在按项目 `tasks.md` 逐步收口。
- **工程质量门禁**：
  - **Python 后端**：使用 `ruff` 做代码格式与静态检查，使用 `pytest` 覆盖各服务单测与契约测试。
  - **前端 (`platform-web`)**：使用 `vue-tsc`、`eslint` 和 `vitest` 作为类型、规范与单测门禁。
  - **文档规范**：使用 `python scripts/check_docs.py` 校验仓库内 Markdown 的相对路径与链接有效性。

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
