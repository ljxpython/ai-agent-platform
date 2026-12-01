# AI 专家对话结构化卡片与工业级抽屉前端设计实战

> 本文基于平台「AI 诊断分析师（`eval_diagnosis`）」与「AI 出题专家（`eval_copilot`）」的真实生产落地经验编写，拆解**“大模型推理产出 → 工具约束规范化 → 前端状态机无损解析 → 交互式 Vue 行动卡片渲染”**的完整技术闭环，供后续需要做结构化 AI 交互卡片的模块直接复用与模仿。

---

## 一、为什么这套前端与交互体验表现出色？

在大多数 AI 应用中，模型一旦输出长篇排查报告和一堆原始 JSON，用户只能在一大段黑乎乎的 Markdown 里来回复制粘贴。而 `eval_diagnosis` 的抽屉交互把**“可读报告”**与**“可直接落地的工程行动卡”**合二为一，主要依靠以下 5 层工业级细节协同：

1. **思考过程与正式结论物理隔离**：通过共享 `ReasoningCollapse` 组件折叠展示内部多步链路归因推导（`<think>` 与 `reasoning_content` 统一分流），正式正文只保留直奔主题的 5 段式诊断结论。
2. **并行剖析的实时进展可视化**：主大师按规模自适应派发多个 `case_auditor` 子智能体期间，前端实时监听 LangGraph `updates` 事件并动态渲染已调用工具徽章（`task`、`read_case_diagnosis_packet` 等）与分批进度文案，避免 25～40 秒等待期间用户误以为页面卡死。
3. **跨工具流式防粘连与断流自愈**：在 `consumeExpertSseResponse` 中过滤 LangChain `content-block-finish` 重复回放帧，跨工具调用节点自动补全空行防止 Markdown 标题粘连；SSE 意外断流后通过 `_recoverAfterStreamError` 轮询后端 Checkpoint 自动捞回完整终态消息并无缝渲染卡片。
4. **正文底部的结构化交互蓝卡（`OptimizationPlanCard`）**：从最终回答里精准摘出 `optimization_plan` JSON，渲染成带根因层级标签（如 `infra_error`）、分类模块胶囊（`[harness]` / `[metric]` / `[runtime]`）、深色 `Before / After` 代码对比块、琥珀色权衡提示（`tradeoffs`）的独立靛蓝卡片。
5. **非 HTTPS 兼容的一键复制闭环**：右上角「📋 一键复制改造方案」将结构化 JSON 自动重排版为标准 Markdown 文档写入剪贴板，并在内网非 HTTPS IP 环境下自动降级为 `textarea + execCommand("copy")` 兜底，确保内网部署也能稳定复制。

---

## 二、核心实现链路：模型到底输出了什么、前端怎么匹配上？

整套机制**没有另起炉灶改造消息持久化表结构**，而是让“历史回放、Checkpoint 捞回、实时流式结束”共用同一条解析管线：

```mermaid
sequenceDiagram
    participant LLM as AI 诊断专家 (eval_diagnosis)
    participant Tool as 后端 emit_optimization_plan
    participant Stream as SSE 流 / Checkpoint 历史
    participant Parser as parseOptimizationPlans 状态机
    participant Vue as EvaluationExpertDrawer.vue

    LLM->>Tool: 传入 title / root_cause_layer / action_items 等参数
    Tool->>Tool: normalize_optimization_action_items 清洗字段 + 拦截草稿占位符
    Tool-->>LLM: 返回 optimization_plan 对象 + render_hint（要求文末附 JSON 块）
    LLM->>Stream: 输出 5 段式 Markdown 正文 + 文末 ```json {"optimization_plan": ...} ```
    Stream->>Parser: 实时流结束 / 历史切换 / 审批恢复 / 断流回捞时触发
    Parser->>Parser: extractJsonCandidates 状态机配平外层 { ... }，校验 title 与 action_items
    Parser-->>Vue: 挂载结构化对象到 msg.optimizationPlan
    Vue->>Vue: 正文交由 MarkdownContent；v-if="msg.optimizationPlan" 独立挂载蓝色行动卡
```

### 1. 后端工具兜底归一化 + `render_hint` 引导

模型靠自己硬背 JSON 字段名非常容易把 `action_items` 写成 `actions`、`steps` 或中文键名。因此后端在 [tools.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py) 提供了一个零副作用工具 **`emit_optimization_plan`**：

- **参数收口**：接收 `title`、`root_cause_layer`、`summary`、`action_items`、`tradeoffs`、`verification_focus`。
- **防草稿拦截**：一旦检测到 `title` 或 `summary` 出现 `"占位"`、`placeholder`、`todo` 等敷衍词，直接打回要求重新构思。
- **服务端字段归一化**：调用 [schemas.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/schemas.py) 的 `normalize_optimization_action_items`，将五花八门的键名统一映射为标准 `{area, change, diff?}`。
- **附带输出暗号（`render_hint`）**：工具返回值末尾携带提示文本：
  ```text
  请在回复末尾附上 ```json {"optimization_plan": ...} ``` 代码块，以便前端渲染为结构化优化行动建议卡。
  ```
- **System Prompt 双保险**：[prompts.py](../../apps/runtime-service/src/runtime_service/services/eval_diagnosis/prompts.py) 第 5 段规范再次强调回复末尾附上该 JSON 代码块。

### 2. 前端消息流消费与四入口统一提取

无论消息是怎么到前端的，[useEvalExpertChat.ts](../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 都在四条路径统一调用 `_applyStructuredArtifacts(msg)`：
1. 正常 SSE 流式完成时（`send`）
2. 人工授权（HITL）审批恢复流式完成时（`respondInterrupt`）
3. 点开历史会话重新渲染时（`selectThread` / `loadThreads` 初始化同步）
4. 网络闪断触发 Checkpoint 恢复回捞时（`_recoverAfterStreamError`）

进入 `_applyStructuredArtifacts` 后，当 `kind === "eval_diagnosis"` 时执行 **`parseOptimizationPlans(msg.content)`**：

- **唯一硬匹配契约**（需同时满足以下三项才会挂出卡片）：
  1. 提取出的代码块是合法 JSON 对象（兼容 `{"optimization_plan": {...}}` 与顶层平铺 `{...}` 两种包法）；
  2. `typeof plan.title === "string"`；
  3. 存在数组字段 `action_items`（前端额外兼容 `actions ?? items ?? steps`）。
- **宽容字段映射**：`normalizeOptimizationItem` 自动接住 `area/category/module/owner/priority/归属` → `area`，`change/action/description/summary/title/改法` → `change`，`diff/example/before_after` → `diff`。

### 3. Vue 抽屉组件双区渲染与一键复制

在 [EvaluationExpertDrawer.vue](../../apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue) 的消息气泡内部：
- **上半区**：`<MarkdownContent :content="msg.content" />` 按常规 Markdown 渲染报告正文与文末代码块；
- **下半区**：紧接其后通过 `v-if="msg.optimizationPlan"`（`data-testid="diagnosis-optimization-card"`）独立挂载结构化卡片：
  - 顶栏左：根因层级徽章（`root_cause_layer`）+ 标题（`title`）；
  - 顶栏右：「📋 一键复制改造方案」按钮，点击触发 `copyOptimizationPlan` 拼接为干净 Markdown；
  - 正文简介：`summary`；
  - 行动子卡列表：`v-for` 逐条展示 `[area] change`，若存在 `diff` 则渲染深色 `<pre class="bg-slate-900 ...">` 代码对比块；
  - 底部警示：`tradeoffs.length > 0` 时渲染琥珀色「权衡提示」。

> 同理，AI 出题专家（`eval_copilot`）气泡底下的绿色「识别到 N 道候选考题 → 一键写入当前题库草稿」按钮卡片也是完全同构的实现：模型调工具后在正文末尾附带包含 `case_key` 数组的 JSON 代码块，前端 `_applyStructuredArtifacts` 在 `kind === "eval_copilot"` 时调用 `parseCandidateCases(msg.content)` 挂到 `msg.candidates`。

---

## 三、血泪踩坑复盘：为什么绝不能用正则写 JSON 代码块提取？

第一版实现时，`parseOptimizationPlans` 曾使用了一行看似简洁的懒惰正则：

```ts
const blocks = [...markdown.matchAll(/```(?:json)?\s*([\s\S]*?)```/gi)];
```

**真实生产事故现象**：在真实线上评测诊断中，大模型按方案建议把修改示例写进了 JSON 的 `diff` 字符串内部：

```json
{"optimization_plan": {
  "action_items": [{
    "area": "eval_fixture",
    "diff": "After: 以 ```json 代码块内联到用户消息..."
  }]
}}
```

懒惰匹配 `*?` 从外层 ```` ```json ```` 开始往后扫描，一碰到 `diff` 字符串内部的字面量 ```` ```json ```` 就误以为整个代码块已经闭合，直接从半腰截断！随后 `JSON.parse(...)` 抛出异常并被 `catch` 静默吞掉，最终导致页面上只留了一团单行 JSON 黑框，**底部的蓝色结构化卡片神秘消失**。

### 正确解法：基于 JSON 字符串词法的状态机扫描（`extractJsonCandidates`）

在 [useEvalExpertChat.ts](../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 中，改用括号深度 + 字符串转义状态机提取：
1. 搜索每个 ```` ```json { ````（或 ```` ``` { ````）与 `{"optimization_plan":` 的起始 `{` 索引；
2. 逐字符向前推进：维护 `inString` 与 `escaped`（跳过 `\"`、`\\`），处于字符串内部时**彻底无视一切反引号与 `{` / `}` 符号**；
3. 直到最外层 `{ ... }` 的 `depth` 归零，才视为完整 JSON 片段切出。

哪怕 `diff` 中套了十段 Markdown 代码围栏或成百个花括号，该扫描器都能 100% 完整摘出 JSON。对应反例已固化进 [EvaluationExpertDrawer.spec.ts](../../apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts)。

---

## 四、其他业务模块如何 3 步快速模仿落地？

如果你要为一个新的专家 Agent（如代码审查专家、压测分析专家、SQL 优化专家）做类似的「**报告 + 一键采纳/复制结构化行动卡**」，按以下 3 步照抄即可，无需改动数据库消息表：

### Step 1：后端定义只读产出工具 + 返回 `render_hint`
让工具负责参数约束、草稿占位词校验与字段标准化，不要让模型纯靠系统提示词盲写 JSON：

```python
@tool
def emit_my_structured_card(
    title: str,
    severity: str,
    items: list[dict[str, str]],
) -> dict[str, Any]:
    """生成结构化建议卡片（只读无副作用）。"""
    # 1. 拦截占位草稿词（"占位" / "todo" / 空串）
    # 2. 归一化中英文字段别名
    payload = {"title": title, "severity": severity, "items": items}
    return {
        "my_card_payload": payload,
        "render_hint": '请在最终回复末尾附上 ```json {"my_card_payload": ...} ``` 代码块，以便前端渲染交互卡片。',
    }
```

### Step 2：前端用词法状态机提取 + 结构契约校验
复制 [useEvalExpertChat.ts](../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 中的 `extractJsonCandidates(markdown)`，封装对应的解析器并挂载到四条消息同步入口（流式完成 / Checkpoint 回捞 / 历史回放 / HITL 恢复）：

```ts
export function parseMyCard(markdown: string): MyCardModel | null {
  const candidates = extractJsonCandidates(markdown);
  for (let i = candidates.length - 1; i >= 0; i -= 1) {
    try {
      const raw = JSON.parse(candidates[i]);
      const data = raw?.my_card_payload ?? raw;
      if (data && typeof data.title === "string" && Array.isArray(data.items)) {
        return { ...data, items: data.items.map(normalizeMyItem) };
      }
    } catch {
      // 忽略无关或非法的 JSON 片段
    }
  }
  return null;
}
```

### Step 3：Vue 组件补充流式阶段提示 + 条件渲染卡片
1. **流式进度胶囊**：参考 [studio.ts](../../apps/platform-web/src/services/evaluation/studio.ts) 的 `scanToolOutcomesFromValues`（仅对 `method === "updates"` 扫描增量 AI `tool_calls` 触发 `onToolActivity`），在消息气泡等待态显示当前工具/子智能体运行进展，并在流式结束后于 `finally` 及时清空瞬态进度。
2. **结构化交互卡片**：在 `<MarkdownContent :content="msg.content" />` 下方挂载 `v-if="msg.myCard"`，将标题、分组标签、代码 `diff`（`<pre>`）与主操作按钮（如「一键复制」或「一键应用」）渲染到独立卡片内，同时为纯 HTTP 内网环境保留剪贴板写入降级分支。
