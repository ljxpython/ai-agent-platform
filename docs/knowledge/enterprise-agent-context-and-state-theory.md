# 企业级 Agent 上下文工程与状态持久化（理论篇）

> **系列定位**：企业级生产 Agent 架构设计系列 · 第三篇（上下文与状态）
> **上一篇**：[enterprise-agent-guardrails-theory.md](./enterprise-agent-guardrails-theory.md)
> **项目实践篇**：[enterprise-agent-context-and-state-practice.md](./enterprise-agent-context-and-state-practice.md)

---

## 1. 引言：Context 是 L1 缓存，不是硬盘

长程 Agent 在生产环境最常见的两种崩溃，都跟上下文和状态管理失控有关：
1. **Context 爆炸与 Lost in the Middle**：连续调几次爬虫、日志或数据库查询，几十 KB 的脏数据直接把上下文窗口撑爆（`ContextOverflowError`），或者把最初的系统指令与用户目标淹没在中间海量噪声里，导致模型开始胡言乱语。
2. **断点丢失与副作用重放**：复杂任务跑几分钟或中途挂起等人工审批时，若状态只存在内存里，服务一重启就前功尽弃；若重跑时没有幂等隔离，还会把发邮件、扣款等外部写操作重复执行一遍。

企业级设计的核心准则：**把 Context 当成 CPU 的 L1 缓存——只放当前推理必需的高纯度信息与指针引用；把原始大数据放外部存储，把状态快照放数据库 Checkpointer。**

---

## 2. 模块一：上下文瘦身与防污染（三道拦截网）

### 2.1 第一道：工具输出实时截断与大结果落盘（Pass-by-Reference）
在工具结果写入对话上下文前，必须经过统一的 `ToolOutputGuard`：
- **小结果（如 <= 4KB）**：原样保留进 Context。
- **中结果（4KB ~ 16KB）**：采用 **Head + Tail 保留**（如前 40% + 后 40%），中间截断并注明省略字符数。因为报错堆栈与关键结论通常集中在开头或末尾。
- **大结果（> 16KB）**：**强制落盘（Offload）**！
  1. 将完整结果写入隔离工作区或对象存储（如 `/artifacts/tool_outputs/{run_id}/{tool_call_id}.txt`）；
  2. 提取确定性元数据（总行数、总字节数、前 10~20 行预览）；
  3. 塞进 `ToolMessage` 的只是轻量索引提示，引导模型按需使用 `read_file(path, offset, limit)` 或 `grep` 分页读取。

### 2.2 第二道：历史工具输出虚拟剪枝（Virtual Pruning）
即使单次工具输出不大，连续调用 20 轮也会把窗口塞满，且 3 轮之前的工具原始输出模型早已消化完毕：
- **策略**：每次请求 LLM 前，对最近 $K$ 轮（如最近 2~4 轮）之外的历史大体积 `ToolMessage` 做虚拟折叠，替换为占位提示（若原输出已落盘，务必在占位提示中保留文件路径）。
- **血泪避坑**：**绝对不能只删除 `ToolMessage` 而保留对应的 `AIMessage(tool_calls)`**！几乎所有主流模型 API 都强制校验 `tool_call_id` 必须成对出现，拆散配对会直接触发 `400 Bad Request`。正确做法是“原地替换 `ToolMessage.content`”或“整组 `AIMessage + ToolMessages` 一起移出”。

### 2.3 第三道：长对话摘要压缩 + 工作记忆锚点（Working Memory Anchors）
当总 Token 达到上下文窗口的 **70%~75%** 时，触发历史摘要压缩，必须严格切分三段边界：
1. **锚定区（Pinned，永不压缩）**：`SystemMessage` + 结构化**工作记忆锚点**（用户最初核心目标、最新意图、已核实的关键实体 ID / 文件路径）。把工作记忆单独拎出来持续注入，专治长对话折叠后的 **Lost in the Middle**。
2. **待压缩区（Evictable）**：中间较早的历史轮次，切分点必须落在完整轮次边界（`HumanMessage` 之前，无悬空 `tool_calls`）。
3. **热保留区（Recent Window）**：原封不动保留最近 $N$ 轮完整交互，维持当前推理的连贯性。

### 2.4 参考骨架（Python）

```python
from pathlib import Path
from langchain_core.messages import BaseMessage, ToolMessage


class ContextSlimmer:
    def __init__(
        self,
        offload_dir: str,
        inline_limit: int = 4000,
        offload_limit: int = 16000,
        keep_recent_tools: int = 4,
    ):
        self.offload_dir = Path(offload_dir)
        self.inline_limit = inline_limit
        self.offload_limit = offload_limit
        self.keep_recent_tools = keep_recent_tools

    def process_tool_output(self, run_id: str, tool_call_id: str, tool_name: str, raw: str) -> str:
        n = len(raw)
        if n <= self.inline_limit:
            return raw
        if n <= self.offload_limit:
            half = self.inline_limit // 2
            return f"{raw[:half]}\n\n...[已截断中间 {n - half * 2} 字符]...\n\n{raw[-half:]}"

        target = self.offload_dir / run_id / f"{tool_call_id}.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(raw, encoding="utf-8")
        lines = raw.splitlines()
        preview = "\n".join(lines[:10])
        return (
            f"[输出过大已落盘] `{tool_name}` 返回 {n} 字符（{len(lines)} 行），完整路径: {target}\n"
            f"前 10 行预览:\n{preview}\n请按需分页读取，勿一次性全量读入。"
        )

    def prune_stale_tool_messages(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        tool_indices = [i for i, m in enumerate(messages) if isinstance(m, ToolMessage)]
        if len(tool_indices) <= self.keep_recent_tools:
            return messages
        cutoff = tool_indices[-self.keep_recent_tools]
        return [
            msg.model_copy(update={"content": f"[历史工具输出已归档: {msg.name}, 原长 {len(str(msg.content))} 字符]"})
            if idx < cutoff and isinstance(msg, ToolMessage) and len(str(msg.content)) > 500
            else msg
            for idx, msg in enumerate(messages)
        ]
```

---

## 3. 模块二：状态机与断点恢复（Checkpointing）

### 3.1 显式状态定义与轻量化铁律
Agent 状态必须由显式 Schema 定义，并通过确定性 Reducer 控制更新：
```python
from typing import Annotated, Literal, TypedDict

class AgentExecutionState(TypedDict):
    messages: Annotated[list, ...]   # 按 message_id 去重合并
    status: Literal["running", "waiting_human", "completed", "failed"]
    working_memory: dict             # 精简后的实体与目标锚点
    pending_approval: dict | None    # HITL 审批载荷
    artifact_refs: list[str]         # 只存路径/URI，严禁存大文本或 Base64！
```
> **避坑铁律**：绝不能把几 MB 的文件正文、图片 Base64 直接塞进 Checkpoint State，否则每次 Superstep 序列化写数据库 JSONB 会迅速拖垮 DB I/O 与连接池。

### 3.2 数据库双表持久化与 HITL 断点挂起
以 PostgreSQL 为例，推荐采用两张核心结构：
1. **`checkpoints` 表**：按 `(thread_id, checkpoint_ns, checkpoint_id)` 存储每个 Superstep 结束时的原子状态快照，通过 `parent_checkpoint_id` 构成可回溯链。即使进程在第 8 步 OOM 重启，恢复时只需从第 8 步继续，前 7 步的推理与工具结果秒级还原。
2. **`checkpoint_writes` 表**：记录并行分支中已完成子任务的中间写入，局部失败重试时跳过已成功分支。

**HITL（Human-in-the-Loop）挂起与恢复流程**：
1. 拦截到高危操作时，生成带 `action_id` 的审批载荷，将完整状态原子写入 Checkpoint 并把任务挂起，**彻底释放 Worker 内存与连接资源**（用户审批等几天也不占计算资源）；
2. 用户审批提交后，服务端校验操作人权限与 `action_id` 匹配，从数据库加载快照并注入审批决策，**直接从挂起的工具节点继续执行**。

### 3.3 并发互斥与副作用幂等（生产必踩的两个坑）
1. **同 Thread 并发写花状态**：用户连点两次发送或同时触发审批恢复时，两个 Worker 并发读写同一个 `thread_id` 会导致状态分叉。必须在入口对 `thread_id` 加**分布式锁、数据库行级互斥约束或串行消息收件箱（Message Inbox）**。
2. **恢复时的副作用重放**：若外部写工具刚调用成功、尚未写 Checkpoint 进程就崩溃，恢复后会重跑该节点。所有外部写工具必须携带确定性幂等键：
   `idempotency_key = sha256(f"{thread_id}:{checkpoint_id}:{tool_call_id}")`
   由下游接口据此去重，保证外部副作用“至多生效一次”。
