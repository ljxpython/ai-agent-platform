# 企业级 Agent 路由设计与意图识别工程指南

> **专题定位**：Agent 核心工程专题 · 框架无关的通用路由与意图调度设计指南
> **适用场景**：知识库问答（RAG）、多工具编排（SQL / API / 检索）、高并发智能客服与企业级研发助手

---

## 1. 引言与架构克制：真的需要前置意图识别吗？

在构建企业级 Agent 系统时，工程团队最常陷入的误区是：**一上来就习惯性地在入口处堆叠一层复杂的“前置意图识别路由器”**。

然而，前置路由是一把双刃剑——**前置路由层越重，原始上下文的信息损耗就越大，边界误判带来的连锁故障也越难排查。** 架构设计的第一步，不是讨论“怎么把路由做准”，而是先回答一个更本质的问题：**你的业务场景，到底需不需要前置意图识别？**

### 1.1 两种主流架构范式对比

当前业界在 Agent 调度架构上存在两条截然不同的技术路线：

| 对比维度 | 范式 A：Single-Loop 无前置路由（如 Claude Code / Codex CLI） | 范式 B：漏斗式级联路由（L0 → L1 → L2） |
| :--- | :--- | :--- |
| **核心理念** | **强模型单主循环 + 极简原子工具 + 动态上下文** | **分层分诊：简单流量拦截，复杂需求升级** |
| **工具形态** | 高度抽象的正交原子工具（如 `Read`、`Edit`、`Bash`、`Search`），通常 `< 15` 个 | 细粒度业务接口众多（`50+` API / 多部门独立知识库） |
| **需求特征** | 探索性、多跳、动态演化（执行过程中才能确定下一步） | 大量高频标准问法（60% 重复咨询）+ 少量复杂多意图 |
| **延迟与成本** | 容忍 `2~5s` 首字思考延迟，并发量相对可控，追求效果上限 | 百万级 QPS 压降成本，要求简单问题 `< 50ms` 响应 |
| **合规要求** | 依赖模型推理与执行后验证闭环 | 金融/医疗/退赔等强监管场景，需确定性拦截与强制路由 |

### 1.2 为什么 Claude Code / Codex 不做前置路由也能解决复杂需求？

以 Claude Code 和 Codex CLI 为代表的顶级编码 Agent，在架构上彻底抛弃了传统的“前置意图分类器”，依靠以下四项工程支柱实现了极高的任务上限：

1. **直接启用最强推理模型作为唯一大脑**：不做小模型前置分诊，消除路由阶段的信息压缩与语义失真。
2. **工具集极简且正交**：将能力收敛为少数正交的通用原子工具，避免几十个细粒度工具带来的 Schema 膨胀和选择幻觉。
3. **上下文按需懒加载（Lazy Loading）**：不在首轮 System Prompt 中塞入全量操作手册，仅提供轻量目录索引，由模型按需读取对应规范（Skills）。
4. **Sub-Agent 隔离上下文污染**：大规模检索或跨文件调研任务下发给独立上下文的 Sub-Agent 执行，仅将精炼结论回传主循环。

### 1.3 架构选型决策矩阵

| 业务特征 | 推荐路由架构 | 理由说明 |
| :--- | :--- | :--- |
| **内部提效工具 / 研发助手 / 低并发复杂问答**<br>（工具数 `< 15`，容忍 `2~5s` 延迟） | **直接砍掉前置意图识别**，采用强模型 Orchestrator + 后置硬护栏 | 最大化保留语义完整性，避免小模型误分类导致的路由死胡同 |
| **高频 B2C 客服 / SaaS 平台助手**<br>（大量重复简单咨询 + 成本/P99 延迟敏感） | **漏斗式级联路由（L0 + L1 + L2）** | 用零 LLM 成本的 L0 与低成本的 L1 消化 70% 简单流量，保护 L2 算力 |
| **多业务域大平台**<br>（`50+` 工具接口、多租户隔离） | **粗粒度域路由 + 强模型域内自主调度** | 先通过轻量路由收敛工具子集（Domain Filtering），再交由强模型自由编排 |

---

## 2. 企业级漏斗式级联路由架构

当业务明确需要路由层（如高并发降本、工具域隔离、确定性合规）时，**绝对不能采用单层的 `if/elif` 单选分类器**，而应构建“低成本快筛 → 置信度兜底升级 → 强模型 DAG 编排 → 后置硬审计”的漏斗架构：

```mermaid
flowchart TD
    Q["用户输入 (User Query + History)"] --> L0["L0 极速层: Semantic Router (向量余弦相似度 <15ms)"]
    L0 -->|"长度<=25 且 相似度>=0.90"| FastPath["直接命中高频确定性路径 (Direct / KB)"]
    L0 -->|"长句 / 复杂句 / 低于阈值"| L1["L1 轻量分类层: Flash 模型 + 结构化评估 (100~300ms)"]
    L1 -->|"单意图 且 置信度>=0.85 且 无复杂推理"| SimpleExec["执行单路工具 (KB Search / SQL Query)"]
    L1 -->|"多意图 / 需要深层推理 / 低置信度"| L2["L2 旗舰规划层: Pro Planner (多任务 DAG 编排)"]
    L2 --> DAG["拓扑分层并发执行器 (asyncio.gather)"]
    DAG -->|"命中高危写操作 (ACTION_WRITE)"| HITL["阻断执行: 返回前序证据并请求人工确认"]
    DAG -->|"只读任务全部完成"| Guard["后置硬护栏: 审计 KB 接地与空证据拦截"]
    FastPath --> Guard
    SimpleExec --> Guard
    Guard -->|"通过审计"| Gen["主模型基于铁证生成最终回复"]
    Guard -->|"require_kb=True 但证据为空"| Reject["强制拒答 / 转人工核实 (严禁凭记忆瞎编)"]
```

---

## 3. 各层核心原理与工程实现细节

### 3.1 L0 极速层：Semantic Router（零 LLM 调用）

L0 层的本质是一个**基于内存向量近邻匹配的快速过滤器**，耗时通常控制在 `5~15ms`：

1. **离线建锚点（Anchors）**：为每个高频确定性意图（如“人工客服”、“开具发票”、“常见固定政策咨询”）人工编写 `15~30` 条典型问法（Utterances），使用轻量 Embedding 模型（如本地部署的 `bge-small-zh`）预计算归一化向量矩阵并常驻内存。
2. **在线点积计算**：收到用户请求后，仅当满足极严苛前置条件（例如 `len(query) <= 25`，避免长难句和复合意图被局部关键词误杀）时，计算当前 Query 向量与锚点矩阵的点积（即余弦相似度）。
3. **高阈值宁缺毋滥**：仅当最高相似度 `>= 0.90` 时直接放行至确定性路径；**任何拿不准的请求立即向下透传给 L1，绝不在 L0 赌运气。**

> **避坑提示**：切忌在入口处用宽松正则（如 `re.search(r"你好|在吗", query)`）直接截断回复。一旦用户输入 `“你好，我需要查下上个月的报销为什么失败”`，粗暴正则会直接拦截并返回“你好”，导致主业务流程彻底丢失。

### 3.2 L1 轻量分类层：免微调的 Flash 模型与置信度判定

在没有千万级 QPS 和专职算法团队维护微调 BERT 分类器的情况下，生产环境推荐直接使用便宜高速的 Flash 级模型（如 `Gemini Flash` / `Qwen-Turbo` / `GPT-4o-mini`）配合 **Structured Outputs** 实现 L1 路由，无需微调即可快速迭代新意图。

**如何真正可靠地获取 L1 的“升级信号（Escalation）”？**

- **反模式**：让大模型在 JSON 里自己生成一个 `confidence: 0.92` 字段。大模型在自评打分时普遍存在“盲目自信”现象，经常对错误判断给出高分。
- **推荐做法 A（二元复杂度开关）**：让 Flash 模型显式判断结构化布尔特征：
  - `is_multi_intent: bool`（是否包含多个并列意图或条件分支）
  - `needs_deep_reasoning: bool`（是否涉及跨轮指代消解、对比分析或隐含条件）
  - 只要任一开关为 `True`，立即放弃在 L1 处理，无缝升级至 L2。
- **推荐做法 B（`logprobs` 数学概率）**：若模型 API 支持 `logprobs=True`，可约束模型输出单个分类 Token（如 `A`/`B`/`C`），直接计算 `exp(logprob)` 作为真实的词表概率分布置信度，低于 `0.85` 即触发升级。

### 3.3 L2 旗舰规划层：用多任务 DAG 替代单选路由

面对复杂或复合需求（例如：*“帮我查下昨天那笔 500 块的订单为啥退款失败，顺便告诉我 VIP 退款扣多少手续费，如果能退直接帮我重起退款”*），传统的 `Enum` 单选路由会彻底瘫痪。

L2 层的核心设计是让旗舰模型输出一个**有向无环图任务清单（`ExecutionPlan` / `List[TaskNode]`）**：
- **无依赖任务并行化**：`sql_query`（查失败原因）与 `kb_search`（查 VIP 退款手续费规则）互不依赖，调度引擎通过 `asyncio.gather` 同批次并发执行，将多跳耗时压缩至单次最长 IO 时间。
- **依赖关系拓扑校验**：`action_write`（重起退款）声明 `depends_on: ["t1", "t2"]`，必须等待前置查询完成。
- **高危操作 HITL 阻断**：调度器检测到 `ToolType.ACTION_WRITE` 时自动挂起执行，将已查明的前置事实与待执行参数返回给用户进行二次确认。

---

## 4. RAG 检索与 Query 改写的协同契约

路由层经常同时承担 RAG 的 **Query Transformation（查询改写与拆解）** 职责。工程实践中必须纠正一个常见误区：**“RAG 检索并不是把整句话拆成一个个关键词去查”。**

真正的企业级混合检索（Hybrid Search）必须采用**双路异构输入契约**：

1. **Dense Vector（稠密向量检索）← 吃完整语义句（`semantic_query`）**
   - Embedding 模型依赖语序、主谓宾和否定词捕捉上下文语义。例如 `“A 服务调用 B 服务超时”` 与 `“B 服务调用 A 服务超时”` 关键词完全相同但语义相反，拆成散装关键词会彻底破坏向量表达能力。
   - L1/L2 在改写时需完成**多轮指代消解与主语补全**，输出主谓宾完整的自然语言问句。
2. **Sparse / BM25（词法倒排检索）← 吃核心实体关键词（`keywords`）**
   - 向量模型对专有名词、错误码（如 `ERR_5021`）、产品型号和内部缩写极不敏感。
   - 将长句中的停用词和口语废话剔除，提取核心实体词列表喂给 BM25，与向量路并发召回后通过 RRF 与 Rerank 融合。
3. **Sub-Query 拆解上限控制**：对于对比类或复合问题，由模型自主拆解为多条独立子查询，但**必须在 Schema 中硬性限制数量上限**（如 `max_length=3`），防止模型发散拆出过多子查询导致向量库与 Rerank 延迟爆炸。

---

## 5. 防翻车底线：后置硬护栏（Post-Execution Guardrails）

无论前置路由或强模型自主调度做得多精细，**绝不能仅靠 System Prompt 里的“请务必先检索知识库再回答”来约束模型行为**。Prompt 只是软建议，代码拦截才是硬法律。

在进入最终回复生成前，编排引擎必须执行一道**后置硬审计（`_safe_generate`）**：
- 若路由/规划阶段判定本次请求涉及事实依据（`require_kb_grounding = True`），但执行轨迹中**未检索知识库**或**经过 Rerank 阈值截断后有效证据为空列表**：
  - **直接拦截生成流程**，禁止主模型带着空上下文强行回答（防止模型调用预训练记忆产生幻觉）；
  - 返回标准兜底拒答话术或触发人工客服转接，并记录 L1/L2 评测异常日志以便后续坏例回溯。

---

## 6. 完整工程参考实现

以下是一套框架无关的异步级联路由参考骨架，完整涵盖了 **L0 向量秒判 → L1 Flash 评估升级 → L2 DAG 并发编排 → HITL 写操作阻断 → 后置硬护栏**：

```python
import asyncio
from enum import Enum
from typing import Any
import numpy as np
from pydantic import BaseModel, Field

# ==========================================
# 0. 基础数据契约 (Schema)
# ==========================================

class ToolType(str, Enum):
    KB_SEARCH = "kb_search"         # 知识库检索（整句+关键词）
    SQL_QUERY = "sql_query"         # 查业务数据库
    ACTION_WRITE = "action_write"   # 高危写操作（如发起退款、改状态）
    DIRECT_REPLY = "direct_reply"   # 纯闲聊/固定话术

class L1Decision(BaseModel):
    """L1 轻量模型判定：不强行硬判，核心职责是识别'自己搞不定就往上扔'"""
    is_multi_intent: bool = Field(description="是否包含多个子意图或条件分支")
    needs_deep_reasoning: bool = Field(description="是否需要复杂推理、对比或跨多轮上下文消解")
    confidence: float = Field(ge=0.0, le=1.0, description="单意图把握度")
    intent: ToolType | None = None
    semantic_query: str = Field(default="", description="消解指代后的完整语义句，供向量检索")
    keywords: list[str] = Field(default_factory=list, description="核心实体词，供BM25检索")

class TaskNode(BaseModel):
    """L2 强模型编排的单个任务节点"""
    task_id: str
    tool: ToolType
    semantic_query: str = ""
    keywords: list[str] = Field(default_factory=list)
    sql_intent: str = ""
    action_params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list, description="前置依赖的task_id")

class ExecutionPlan(BaseModel):
    """L2 强模型输出的多任务执行计划 (DAG)"""
    tasks: list[TaskNode]
    require_kb_grounding: bool = Field(description="回答是否必须依赖知识库事实依据")


# ==========================================
# 1. 外部依赖占位接口（替换为真实模型与检索客户端）
# ==========================================

async def embed_text(texts: list[str]) -> np.ndarray:
    """替换为轻量 Embedding 模型（如本地 bge-small-zh），返回归一化向量"""
    vecs = np.random.randn(len(texts), 512).astype(np.float32)
    return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)

async def call_flash_llm_structured(query: str, history: list[dict]) -> L1Decision:
    """替换为 Flash 级高速模型的 Structured Output 调用"""
    raise NotImplementedError

async def call_pro_planner_structured(query: str, history: list[dict]) -> ExecutionPlan:
    """替换为旗舰大模型做多任务 DAG 拆解"""
    raise NotImplementedError

async def run_kb_hybrid_search(semantic_query: str, keywords: list[str]) -> list[dict]:
    """整句走向量 + 关键词走BM25 -> RRF/Parent-Child -> Rerank 阈值截断"""
    raise NotImplementedError

async def run_sql_query(sql_intent: str) -> dict:
    raise NotImplementedError

async def call_final_generator(query: str, evidence: dict[str, Any]) -> str:
    """基于并发检索回来的有效证据生成最终回复"""
    raise NotImplementedError


# ==========================================
# 2. L0 极速层：Semantic Router（零 LLM，10ms 内）
# ==========================================

class SemanticRouter:
    def __init__(self, routes: dict[ToolType, list[str]], threshold: float = 0.90):
        self.threshold = threshold
        self.labels: list[ToolType] = []
        self.utterances: list[str] = []
        for intent, examples in routes.items():
            for ex in examples:
                self.labels.append(intent)
                self.utterances.append(ex)
        self.matrix: np.ndarray | None = None

    async def build_index(self) -> None:
        """服务启动时离线计算所有锚点向量并常驻内存"""
        self.matrix = await embed_text(self.utterances)

    async def match(self, user_query: str) -> tuple[ToolType | None, float]:
        if self.matrix is None:
            await self.build_index()
        # 长句通常包含复合条件或上下文，直接跳过 L0 避免误判
        if len(user_query) > 25:
            return None, 0.0

        q_vec = await embed_text([user_query])
        scores = np.dot(self.matrix, q_vec.T).flatten()
        best_idx = int(np.argmax(scores))
        best_score = float(scores[best_idx])

        if best_score >= self.threshold:
            return self.labels[best_idx], best_score
        return None, best_score


# ==========================================
# 3. 核心级联路由与 DAG 编排引擎
# ==========================================

class EnterpriseAgentRouter:
    def __init__(self, semantic_router: SemanticRouter):
        self.l0_router = semantic_router

    async def handle(self, user_query: str, history: list[dict]) -> str:
        # ---------- Stage 1: L0 语义向量秒判 ----------
        l0_intent, _ = await self.l0_router.match(user_query)
        if l0_intent == ToolType.DIRECT_REPLY:
            return "你好！请问有什么业务问题可以帮您？"
        if l0_intent == ToolType.KB_SEARCH:
            docs = await run_kb_hybrid_search(user_query, [])
            return await self._safe_generate(user_query, {"kb": docs}, require_kb=True)

        # ---------- Stage 2: L1 轻量 Flash 分类与升级判定 ----------
        l1 = await call_flash_llm_structured(user_query, history)
        need_escalate = (
            l1.is_multi_intent
            or l1.needs_deep_reasoning
            or l1.confidence < 0.85
            or l1.intent is None
        )

        if not need_escalate:
            if l1.intent == ToolType.KB_SEARCH:
                docs = await run_kb_hybrid_search(l1.semantic_query or user_query, l1.keywords)
                return await self._safe_generate(user_query, {"kb": docs}, require_kb=True)
            if l1.intent == ToolType.SQL_QUERY:
                sql_res = await run_sql_query(l1.semantic_query or user_query)
                return await self._safe_generate(user_query, {"sql": sql_res}, require_kb=False)

        # ---------- Stage 3: L2 旗舰模型 DAG 多任务编排 ----------
        plan = await call_pro_planner_structured(user_query, history)
        results, blocked_actions = await self._execute_dag(plan.tasks)

        if blocked_actions:
            return (
                f"已为您查明前置信息：{results}\n"
                f"接下来需要执行敏感操作 {blocked_actions}，请确认后继续。"
            )

        # ---------- Stage 4: 后置硬护栏审计 ----------
        return await self._safe_generate(user_query, results, require_kb=plan.require_kb_grounding)

    async def _execute_dag(self, tasks: list[TaskNode]) -> tuple[dict[str, Any], list[dict]]:
        """按依赖关系拓扑分层并发执行多意图任务"""
        pending = {t.task_id: t for t in tasks}
        results: dict[str, Any] = {}
        blocked_actions: list[dict] = []

        while pending:
            ready = [
                t for t in pending.values()
                if all(dep in results for dep in t.depends_on)
            ]
            if not ready:
                raise RuntimeError("ExecutionPlan 存在循环依赖，无法完成拓扑调度")

            async def _run_one(task: TaskNode):
                if task.tool == ToolType.KB_SEARCH:
                    return task.task_id, await run_kb_hybrid_search(task.semantic_query, task.keywords)
                if task.tool == ToolType.SQL_QUERY:
                    return task.task_id, await run_sql_query(task.sql_intent)
                if task.tool == ToolType.ACTION_WRITE:
                    blocked_actions.append({"task_id": task.task_id, "params": task.action_params})
                    return task.task_id, {"status": "waiting_user_confirmation"}
                return task.task_id, None

            batch_out = await asyncio.gather(*(_run_one(t) for t in ready))
            for tid, res in batch_out:
                results[tid] = res
                pending.pop(tid)

        return results, blocked_actions

    async def _safe_generate(self, query: str, evidence: dict[str, Any], require_kb: bool) -> str:
        """L1 硬约束兜底：要求查库但完全未召回有效证据时，严禁凭记忆瞎编"""
        if require_kb:
            has_kb_evidence = any(
                isinstance(v, list) and len(v) > 0
                for v in evidence.values()
            )
            if not has_kb_evidence:
                return "知识库中未检索到与您问题相关的有效依据，为避免误导，建议联系人工客服确认。"
        return await call_final_generator(query, evidence)
```

---

## 7. 常见反模式与落地 Checklist

在评审或重构路由层时，逐条核对以下反模式清单：

- [ ] **禁止入口宽松正则拦截**：任何“你好/在吗 + 真实诉求”的组合句都不能被寒暄规则截断，L0 拦截必须同时卡死长度上限与高相似度阈值。
- [ ] **禁止单选路由硬扛复合需求**：路由器输出必须是支持并发与依赖关系的任务列表（`List[TaskNode]`），而不是单一枚举值。
- [ ] **禁止迷信小模型自评分数**：L1 升级决策必须结合 `is_multi_intent` / `needs_deep_reasoning` 布尔开关或真实 `logprobs`，不能只看模型自报的 `confidence`。
- [ ] **禁止无上限拆解 Sub-Query**：必须在 Schema 层面限定每次拆解的子查询数量上限（建议 `<= 3`），防止检索延迟与 Rerank 算力雪崩。
- [ ] **禁止将完整句拆成关键词喂给 Embedding**：保持 `semantic_query` 完整句走稠密向量、`keywords` 实体词走 BM25 的双路协同契约。
- [ ] **禁止仅靠 Prompt 约束查库**：必须在代码编排层落实后置硬审计，一旦 `require_kb_grounding=True` 且无有效检索证据，强制拦截生成并拒答。
