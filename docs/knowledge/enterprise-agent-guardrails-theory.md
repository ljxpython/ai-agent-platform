# 企业级 Agent 确定性控制与防失控护栏（理论篇）

> **系列定位**：企业级生产 Agent 架构设计系列 · 第二篇（防失控护栏）
> **上一篇**：[enterprise-agent-architecture-first-principles-theory.md](./enterprise-agent-architecture-first-principles-theory.md)
> **项目实践篇**：[enterprise-agent-guardrails-practice.md](./enterprise-agent-guardrails-practice.md)

---

## 1. 引言：把大脑和刹车片彻底剥离

大模型本质上是概率采样机器，Prompt 写得再严厉，线上依然可能出现三类致命失控：
1. **死循环烧钱**：工具报错后模型不断微调参数重复尝试，一轮跑十几步烧光预算；
2. **输出格式崩溃**：未遵循 JSON Schema 导致下游解析器抛出 `500`；
3. **上游雪崩**：模型 API 限流（429）或超时时，大量并发重试拖垮网关。

企业级设计的核心原则是：**把大脑（LLM 概率推理）与方向盘/刹车片（确定性控制）彻底剥离**。LLM 只负责单步决策，外层的循环控制、预算账本、校验器与熔断器必须由确定性代码强制接管。

```text
[用户请求]
    │
    ▼
[1. 入口护栏] ──> 鉴权 / 输入长度截断 / 敏感词与注入初筛
    │
    ▼
[2. RunContext 预算账本] <── 初始化: max_steps, total_timeout_s, max_cost_usd
    │
    ├──(循环前: check_before_step)──────┐
    │                                   │
    ▼                                   │
[3. 模型网关 (Resilience Router)]       │
    ├─ 查全局熔断器 (OPEN -> 直切 Tier 2)│
    ├─ 预算感知指数退避重试 + 流式防重入   │
    └─ 全挂? ──> [Tier 3: 确定性规则降级] ──> 返回降级结果
    │                                   ▲
    ▼                                   │
[4. 输出强校验 (L1 Schema + L2 Pydantic)]│
    ├─ 校验失败 -> 精简报错自愈重试(<=2次)│
    ├─ 是最终回答? ──> 业务后置校验 ──> [返回用户]
    └─ 是工具调用?
        ├─ check_tool_loop (死循环指纹 & 连续报错拦截)
        ├─ 参数校验 & 服务端权限检查 (高危转 HITL)
        ├─ 带 tool_timeout 执行工具
        └─ 结果截断/脱敏写回上下文 ──────┘
```

---

## 2. 模块一：步数、超时与预算熔断

### 2.1 四维硬指标 + 隐式死循环（Doom Loop）检测
必须在不可绕过的 `RunContext` 账本中维护以下约束：
1. **步数上限（`max_steps`）**：区分总迭代步数与连续报错步数（如 `max_steps=12`、`max_consecutive_errors=3`）。
2. **双层超时（Timeout）**：
   - `total_timeout_s`（全局端到端死线，并预留 `wrapup_reserve_s` 给收尾总结）：每次发起模型或工具调用前，动态计算 `min(single_op_timeout, remaining_s)`。
   - `tool_timeout_s`（单次工具执行硬超时，如查库 5s、沙箱 30s），防止慢工具拖死协程池。
3. **费用/Token 上限（`max_cost_usd` / `max_tokens`）**：按模型 Input/Output/Cache 单价实时折算费用，避免只卡总 Token 数导致昂贵 Output 比例失控。
4. **死循环指纹与连续报错检测**：
   - **完全复读拦截**：对 `(tool_name, sorted_json(args))` 计算哈希放入滑动窗口，连续出现 $N$ 次（如 2~3 次）直接判定死循环；
   - **换参报错拦截**：同一工具连续返回 `error` 达 $M$ 次（即使每次参数微调不同），立即禁止再调用该工具。

### 2.2 熔断后的优雅收尾（Graceful Wrap-up）
触发步数、时间或预算上限时，绝不直接向前端甩出冷冰冰的 `500`：
- **物理缴械**：清空 `tools` 列表或设置 `tool_choice="none"`，注入最高优先级系统指令“*额度已耗尽，严禁继续探索，请仅基于已有真实证据总结已完成结论与未完成边界*”；
- **兜底保护**：若连最后一次总结也超时或超预算，直接返回预设的静态兜底话术 + 已收集的结构化中间状态。

### 2.3 参考骨架（Python）

```python
import hashlib
import json
import time
from dataclasses import dataclass, field


class GuardrailTripped(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass
class ExecutionBudget:
    max_steps: int = 12
    max_cost_usd: float = 0.05
    total_timeout_s: float = 45.0
    max_repeat_calls: int = 2
    max_consecutive_tool_errors: int = 3

    start_time: float = field(default_factory=time.monotonic)
    steps: int = 0
    spent_usd: float = 0.0
    call_history: list[str] = field(default_factory=list)
    consecutive_errors: int = 0

    @property
    def remaining_s(self) -> float:
        return self.total_timeout_s - (time.monotonic() - self.start_time)

    def check_before_step(self) -> None:
        if self.steps >= self.max_steps:
            raise GuardrailTripped("max_steps_exceeded")
        if self.spent_usd >= self.max_cost_usd:
            raise GuardrailTripped("cost_budget_exceeded")
        if self.remaining_s <= 1.0:
            raise GuardrailTripped("total_timeout_exceeded")
        self.steps += 1

    def check_tool_loop(self, tool_name: str, args: dict) -> None:
        payload = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False)
        sig = hashlib.sha256(payload.encode()).hexdigest()[:16]
        self.call_history.append(sig)
        if len(self.call_history) >= self.max_repeat_calls:
            if len(set(self.call_history[-self.max_repeat_calls :])) == 1:
                raise GuardrailTripped(f"doom_loop_detected:{tool_name}")

    def record_tool_outcome(self, is_error: bool) -> None:
        self.consecutive_errors = self.consecutive_errors + 1 if is_error else 0
        if self.consecutive_errors >= self.max_consecutive_tool_errors:
            raise GuardrailTripped("consecutive_tool_errors_exceeded")
```

---

## 3. 模块二：输入输出三层强校验

指望在 System Prompt 里写“*请只输出合法 JSON*”在生产环境毫无保障，必须建立三层类型防御塔：

1. **L1 协议层（Constrained Decoding）**：优先启用供应商原生的 Structured Outputs（`strict: true` JSON Schema），在词表采样阶段屏蔽非法 Token，将语法错误压到接近 0。对于不支持 `strict` 模式的备选/开源模型，通过统一的 `SchemaAdapter` 自动降级为普通 JSON 模式 + 正则剥离 Markdown 代码块。
2. **L2 语义与业务边界层（Pydantic v2）**：语法合法不代表业务合法。使用 Pydantic 校验字段格式（`pattern`、`gt=0`、`Literal`）、跨字段逻辑（`@model_validator`）以及**服务端资源归属权**（绝不信任模型传入的任意 `user_id` / `order_id`）。
3. **L3 局部自愈闭环（Repair Retry）**：
   - 工具参数或最终输出校验失败时，**不要把冗长 Python Traceback 喂给模型**（浪费 Token 且易带偏）。
   - 提取精简 `{field_path: error_msg}` 反馈给模型做局部修复重试（**最多 1~2 次，且计入总预算**）；仍失败则走确定性兜底结构，绝不吐出未校验的脏数据。

---

## 4. 模块三：降级策略与韧性链路

### 4.1 精准分级重试 + 流式防重入
- **可重试错误**：`429`（尊重 `Retry-After` 头）、`500/502/503/504`、网络超时/连接重置。采用**指数退避 + Full Jitter（全抖动）**防并发惊群，且每次等待前检查 `budget.remaining_s`。
- **不可重试错误（快速失败）**：`400`（参数/Schema 错）、`401/403`（鉴权失效）、`ContextOverflowError`、配额硬上限（`insufficient_quota`）。
- **流式防重入铁律**：在 SSE 流式场景下，一旦回调观测到模型已经吐出了第一个有效 Token 或推理块，**严禁再触发重试或切换 Fallback 模型**，避免前端收到拼接错乱的半截回答。

### 4.2 全局熔断器（Circuit Breaker）+ 多级模型路由
- **Tier 1（主模型）** → **Tier 2（跨供应商备选模型）** → **Tier 3（确定性规则降级）**。
- 在模型网关层按 `(provider, model_id)` 维护跨请求的滑动窗口熔断器：
  - 当最近窗口错误率 > 50% 或连续超时达标时，状态切为 `OPEN`（冷却 30s~60s），期间所有新请求**零延迟直切 Tier 2**，避免每个请求都傻等主模型超时；
  - 冷却期满进入 `HALF-OPEN`，放行 1~2 个探测请求，成功则合闸恢复。

### 4.3 关键路径退化回确定性规则链路（Tier 3）
当主备大模型全不可用时，核心入口应保留不依赖 LLM 的逃生通道：
- **知识问答/调研**：退化为直接返回知识库检索 Top-K 原始片段与出处链接，附明确降级提示；
- **意图路由/表单提交**：退化为关键词/正则匹配或静态结构化表单/转人工工单。
- **工程保障**：必须通过定期混沌演练验证 Tier 3 链路可用，防止平时不走导致代码腐烂失效。

---

## 5. 可观测性对齐

每次 Run 无论成功或熔断，必须在结构化追踪日志与监控指标中记录以下字段：
- `stop_reason`：`completed` / `max_steps` / `cost_budget_exceeded` / `timeout_wrapup` / `doom_loop` / `consecutive_tool_errors` / `fallback_deterministic`
- `fallback_tier`：`tier1_primary` / `tier2_fallback_model` / `tier3_deterministic`
- `circuit_breaker_state`：是否因熔断器打开而跳过主模型
- `validation_retry_count`：Schema 修复重试次数（异常升高通常代表 Prompt 或字段描述存在歧义）
