# AI 诊断大师精确供数与自适应多智能体架构升级专项

## 一、业务背景与核心痛点

研发或评测负责人排查一场多题失败评测（例如 5 道甚至 20+ 道失败 Case）时，最核心的需求是让「AI 诊断大师（`eval_diagnosis`）」**真正看全**每一道失败题的三类事实：

1. **考题标尺与裁判依据**：这道题测什么、硬性要求是什么、裁判给了几分、扣分理由（`reason`）是什么；
2. **被测 Agent 完整行为上下文**：被测 Agent 从首轮输入到终态回答之间完整的上下文与工具交互轨迹；
3. **关键运行异常现场**：是否发生了模型网关 `503`/`429`/超时/worker 中断等基建异常。

对照当前已上线结构，现役架构在“**单题信息信噪比**”和“**多题上下文容量**”上仍存在两处结构性短板：

1. **单题证据分散且噪音极大**：诊断信息分散在考题摘要、清洗后的 `waterfall` 调用链（多轮题目合并后曾达 `99,253` 字）与跨服务日志（模型传 `level="ALL"` 时混入几十条内网 `200 OK` 轮询流水账，达 `24,642` 字）。大模型花大量步数翻阅与己无关的底层耗时流水表，却还要二次拼接因果，且因 `14,000` 字分页限制经常只看到前 14% 就被截断。
2. **多题完整上下文必爆单窗口**：即使把单题提纯干净，一道多轮复杂对话 Case 仍可能有 `5,000 ~ 25,000` 字；若评测集挂了 5 题以上甚至 20 题，全部塞进同一个上下文窗口，要么瞬间撞破模型有效注意力（中间失忆），要么触发摘要压缩丢失前面几题的原话铁证——导致目前专家只能“抽样 1~2 题”勉强交差，无法满足用户“5 题都看全再横向归因”的诉求。

## 二、现状架构 vs 演进后架构一览

### 现状（As-Is：单智能体 + 散装全量接口）

```mermaid
flowchart TD
    U["用户提问: 这场评测为什么失败"] --> API["Platform API 网关"]
    API --> Lead["单实例 eval_diagnosis (1 个上下文窗口扛全部)"]
    Lead --> T1["analyze_run_failures (宏观聚类)"]
    Lead --> T2["read_evidence case:xx (考题与原始结果)"]
    Lead --> T3["fetch_cleaned_agent_trace waterfall (最高 9.9 万字节点流水表)"]
    Lead --> T4["fetch_agent_runtime_logs (易拉出 2.4 万字 200 OK 轮询流水账)"]
    T2 -.->|"5 题上下文叠加 -> 挤爆窗口 / 迫使抽样漏题"| Lead
    T3 -.->|"14000 字截断 + 大量中间件节点噪音"| Lead
    T4 -.->|"消耗轮次与额度"| Lead
```

### 演进目标（To-Be：业务合成全貌包 + 阈值分流 Map-Reduce 多智能体）

```mermaid
flowchart TD
    U["用户提问: 分析本次多题失败原因"] --> Lead["主诊断大师 eval_diagnosis_lead (深度思考 + 全局统合)"]
    Lead --> Cluster["1. 先调 analyze_run_failures (含每题预估体积)"]
    Cluster --> Decision{"失败题数与预估总体积?"}
    Decision -->|"小规模: <=2 题 且 总量 <2万字"| Direct["直通模式: 主大师自取 CaseDiagnosisPacket"]
    Decision -->|"中大型: >=3 题 (3~6题全覆盖 / >6题分桶抽样<=6)"| Fanout["并行 Map 扇出: case_auditor 子智能体 (每批 <=3 并发)"]
    Fanout --> Packet["Platform API 新合成接口: CaseDiagnosisPacket"]
    Direct --> Packet
    Packet --> P1["1. 标尺与裁判完整 reason"]
    Packet --> P2["2. 干净完整 Agent 对话上下文"]
    Packet --> P3["3. 前置抽取高危异常 (429/503/超时, 剔除 200 OK)"]
    Packet --> P4["4. 极简 4 指标运行摘要 (默认不含长 waterfall)"]
    Fanout --> JSON["每题返回结构化 JSON 档案 (含原文铁证 <=300字)"]
    JSON --> Reduce["2. 主大师 Reduce: 跨题归因 + 真实工具校验 + 消解冲突"]
    Direct --> Reduce
    Reduce --> Report["输出 5 段式诊断报告 + 优化行动建议卡"]
```

**当前状态：** 部分完成（partial — 本地三端代码、`platform-api` `27 passed`、`runtime-service` `47 passed`、`platform-web` Vitest `19 passed` 及 `vue-tsc`/`vite build` 全通过；待联调环境启动真实在线大模型完成 5 题全覆盖实测。方案细节见 [plan.md](plan.md)，唯一任务进度来源见 [tasks.md](tasks.md)，验证与边界见 [verification.md](verification.md)）。

## 文档导航

| 文档 | 用途 |
|---|---|
| [plan.md](plan.md) | 现状与演进详细架构对比、单题全貌包协议、多智能体并发与防失真设计、已确认边界 |
| [tasks.md](tasks.md) | 跨服务拆分任务清单、完成标准、涉及模块及状态 |
| [verification.md](verification.md) | 阶段验证与整体验收标准 |
| [evolution-report.md](evolution-report.md) | 基于线上真实三代对照会话（`f0347d06` / `c14222bb` / `5dda5dbd`）的量化演进成果报告 |
