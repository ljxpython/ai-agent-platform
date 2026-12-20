# 知识库目录导航（Knowledge Base）

> 本目录沉淀了 `ai-agent-platform` 在企业级 Agent 架构设计、工程落地实践、故障排查手册及开源标杆对标方面的系统性技术文档。
> 当前共收录 **26 篇**技术文档（按 4 大专题分类索引）。

---

## 文档统计总览

| 专题分类 | 文档数量 | 内容定位 |
| :--- | :---: | :--- |
| **一、企业级生产 Agent 架构设计与落地系列** | 12 篇 | 涵盖总纲与架构克制、防失控护栏、上下文与状态、工具与安全、观测评估与成本、K8s 高并发部署六大支柱（每主题均为“通用理论篇 + 本项目实践篇”） |
| **二、Agent 核心工程专题与专项实践** | 10 篇 | AI Harness 环境工程、工业级六大能力与排障助手改造、路由与意图识别、多 Agent 架构权衡、记忆系统、上下文压缩、结构化卡片 UI 实战、Agent 性能测试指南 |
| **三、排障与自动化生产手册（Playbooks）** | 2 篇 | 评测中台四层漏斗排障手册、全自动化漫游演示视频生产管线 |
| **四、开源参考与能力差距分析（Gap Analysis）** | 2 篇 | 阶段性对标 `deer-flow` 与 `open-swe` 的能力差距调研 |
| **合计** | **26 篇** | — |

---

## 一、企业级生产 Agent 架构设计与落地系列（12 篇）

| 主题 | 通用理论篇（企业级最佳实践） | 本项目实践篇（源码映射与演进） | 核心内容概述 |
| :--- | :--- | :--- | :--- |
| **1. 总纲与架构克制** | [enterprise-agent-architecture-first-principles-theory.md](./enterprise-agent-architecture-first-principles-theory.md) | [enterprise-agent-architecture-first-principles-practice.md](./enterprise-agent-architecture-first-principles-practice.md) | 理论篇阐明“把概率模型关进确定性笼子”的第一性原理、“何时别用 Agent”的架构克制矩阵与五大支柱 Checklist；实践篇对照本项目控制面/运行时分离、正则工作记忆与只读子智能体覆盖等源码实证。 |
| **2. 确定性控制与防失控护栏** | [enterprise-agent-guardrails-theory.md](./enterprise-agent-guardrails-theory.md) | [enterprise-agent-guardrails-practice.md](./enterprise-agent-guardrails-practice.md) | 理论篇拆解四维预算熔断、Doom Loop 检测、三层 Schema 强校验自愈与跨请求熔断降级；实践篇盘点 `execution_budget`、`loop_detection`、`model_resilience` 等中间件及待补齐短板。 |
| **3. 上下文工程与状态持久化** | [enterprise-agent-context-and-state-theory.md](./enterprise-agent-context-and-state-theory.md) | [enterprise-agent-context-and-state-practice.md](./enterprise-agent-context-and-state-practice.md) | 理论篇给出工具输出截断落盘、虚拟剪枝（保 `tool_call_id` 配对）、工作记忆锚点与 DB Checkpointer/HITL/幂等键方案；实践篇映射 `filesystem.py`、`tool_output_pruning.py`、`working_memory.py` 与 `langgraph_runtime_pg`。 |
| **4. 工具设计、安全隔离与权限边界** | [enterprise-agent-tools-and-security-theory.md](./enterprise-agent-tools-and-security-theory.md) | [enterprise-agent-tools-and-security-practice.md](./enterprise-agent-tools-and-security-practice.md) | 理论篇涵盖工具 UI 规范、可自愈三段式报错、服务端强注入鉴权、L0/L1/L2 HITL 卡点、Docker 沙箱与 SSRF 防护；实践篇剖析本项目三级 `access_policy` 强注入、`docker_policy.py` 与 `inspect_facts()` 验身机制。 |
| **5. 可观测性、评估与延迟成本** | [enterprise-agent-observability-evals-and-cost-theory.md](./enterprise-agent-observability-evals-and-cost-theory.md) | [enterprise-agent-observability-evals-and-cost-practice.md](./enterprise-agent-observability-evals-and-cost-practice.md) | 理论篇系统设计版本指纹 Trace、混合 Eval 门禁与在线飞轮、分级路由关思考、KV Cache 静态前缀排布与只读工具缓存；实践篇映射 Langfuse/MLflow/OTel、`eval-runner`、`modes.py` 与 `CurrentDateMiddleware`。 |
| **6. 高可用与高并发 K8s 部署** | [high-concurrency-agent-deployment-theory.md](./high-concurrency-agent-deployment-theory.md) | [high-concurrency-agent-deployment-practice.md](./high-concurrency-agent-deployment-practice.md) | 理论篇详解长连接 Agent 的 K8s 分层扩缩、240s 优雅下线、背压、TPM 令牌桶、Redis 熔断、金丝雀兼容与 8 大核心 FAQ；实践篇结合 `deploy/`、`metrics.py` 现状与 [arch-high-concurrency-k8s.html](../diagrams/arch-high-concurrency-k8s.html) 给出落地路线。 |

---

## 二、Agent 核心工程专题与专项实践（10 篇）

| 文档 | 内容概述 |
| :--- | :--- |
| [agent-performance-testing-guide.md](./agent-performance-testing-guide.md) | **企业级 Agent 性能测试指南**：系统拆解 Mock 底座压测与 Real 端到端压测双线策略、五大测试角度（SSE 并发、异步/Checkpoint、沙箱冷启动与背压、长会话内存、Soak/Chaos）及四大核心指标体系。 |
| :--- | :--- |
| [ai-harness-theory.md](./ai-harness-theory.md) | **AI Harness 理论篇**：探讨如何为 AI 编程与协作代理构建完整的六层工作环境（规则约束、验证闭环、上下文管理等），让 AI 在工程项目中稳定交付。 |
| [ai-harness-practice.md](./ai-harness-practice.md) | **AI Harness 实战篇**：介绍六层 Harness 在 `ai-agent-platform`（`platform-web` / `platform-api` / `runtime-service`）中的真实落地细节、踩坑复盘与前后效果对比。 |
| [industrial-agent-core-capabilities.md](./industrial-agent-core-capabilities.md) | **工业级 Agent 六大核心能力**：从线上真实翻车切面出发，剖析从“能聊天的 Demo”走向稳健生产系统背后 80% 看不见的六层工程底座。 |
| [platform-assistant-industrial-practice.md](./platform-assistant-industrial-practice.md) | **平台内置助手工业级改造实战**：记录从一次真实线上报错排查出发，揪出并修复内置助手五处工程短板（中断收尾、英文断流、工具预算等）的全链路改造过程。 |
| [agent-memory-architecture-and-practice.md](./agent-memory-architecture-and-practice.md) | **Agent 记忆系统开发指南**：剖析记忆系统设计取舍与 `DearFlow` 长期记忆引擎在本项目中的完整实现（含隐式提取、遗忘驱逐与冲突治理）。 |
| [context-compaction-engineering-design.md](./context-compaction-engineering-design.md) | **上下文压缩工程设计指南**：框架无关的通用指南，深入讲解长对话与长链路任务中的上下文压缩触发策略、防漂移与稳定性保障。 |
| [agent-structured-card-ui-pattern.md](./agent-structured-card-ui-pattern.md) | **结构化卡片与抽屉前端设计实战**：基于 `eval_diagnosis` 与 `eval_copilot` 经验，拆解“模型推理 → 工具约束 → 状态机解析 → Vue 交互行动卡片”的完整前端闭环。 |
| [agent-routing-and-intent-engineering-design.md](./agent-routing-and-intent-engineering-design.md) | **企业级 Agent 路由设计与意图识别工程指南**：系统剖析何时砍掉前置路由（Single-Loop vs 漏斗级联）、L0 Semantic Router 原理、L1 Flash 升级机制、L2 DAG 并发编排、RAG 双路 Query 改写契约与后置硬护栏实现。 |
| [multi-agent-orchestrator-vs-subagent-architecture.md](./multi-agent-orchestrator-vs-subagent-architecture.md) | **Agent 架构演进指南（从单循环到多 Agent 协同）**：站在通用架构演进视角，拆解 Stage 0→4 五阶段升级信号、具体做法与反模式禁区，厘清“工具动态调用”四层边界与 `no_hit` 四态契约，给出渐进式混合 Sub-Agent 架构、两条死规矩、统一提案契约与量化决策矩阵。 |

---

## 三、排障与自动化生产手册（2 篇）

| 文档 | 内容概述 |
| :--- | :--- |
| [eval-diagnosis-troubleshooting-playbook.md](./eval-diagnosis-troubleshooting-playbook.md) | **AI 评测专家排障实战手册**：针对 `EvaluationStudioPage` 及 `platform-web → platform-api → runtime-service → MLflow` 链路，总结不靠盲猜、可复现的四层排查漏斗。 |
| [automated-demo-video-production-playbook.md](./automated-demo-video-production-playbook.md) | **全自动化漫游演示视频制作指南**：复盘并固化 1080P 无人驾驶采集、神经网络配音混流、字模内嵌与音画同步的自动化演示视频生产管线。 |

---

## 四、开源参考与能力差距分析（2 篇）

| 文档 | 内容概述 |
| :--- | :--- |
| [deerflow-capability-gap-analysis.md](./deerflow-capability-gap-analysis.md) | **DeerFlow 能力差距分析**（历史调研文档）：对比参考项目 `deer-flow` 与本平台的能力覆盖与实现指南（含后续 F07/F17 复核说明）。 |
| [open-swe-vs-runtime-gap.md](./open-swe-vs-runtime-gap.md) | **open-swe vs 当前 Runtime 差距分析**：从模型调用稳定性、工具容错等非业务基础能力角度，按优先级对比 `open-swe` 与 `runtime-service` 的实现差异与补齐建议。 |
