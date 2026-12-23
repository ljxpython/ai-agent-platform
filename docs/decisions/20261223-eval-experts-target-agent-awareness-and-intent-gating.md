# 决策记录：评测双专家（eval_copilot / eval_diagnosis）对被测 Agent 业务详情的感知边界与意图门控演进

- **日期**：2026-12-23
- **状态**：已记录待排期（proposed）
- **范围**：`runtime-service`（`eval_copilot` / `eval_diagnosis`）、`platform-api`（`studio_service` / `evaluation` 内部接口）

## 背景与现状核查

在全流程实测与架构审视中，发现当前评测双专家在“理解被测 Agent”与“意图边界控制”两方面存在以下现状与短板：

### 1. 对被测 Agent 的信息可见范围（双专家存在共性盲区）

- **出题专家（`eval_copilot`）**：通过 `apps/runtime-service/src/runtime_service/services/eval_copilot/tools.py` 中的 `list_target_capabilities()`（调用 `/api/evaluation/internal/copilot-capabilities`），仅能获取目标 Graph 的开放工具名列表（`tool_names`）、多轮/RAG 等特性开关及合法指标名。
- **诊断专家（`eval_diagnosis`）**：通过 `apps/runtime-service/src/runtime_service/services/eval_diagnosis/tools.py` 中的 `inspect_case_definition_and_capabilities()`（调用 `/api/evaluation/internal/diagnosis-case-context`），同样仅能获取考题定义与目标 Graph 的工具清单，虽额外拥有 `fetch_cleaned_agent_trace` 与 `fetch_agent_runtime_logs`，但**依然看不到被测 Agent 的业务人设、System Prompt 摘要、关联知识库目录、Skills 列表与业务红线**。

**影响判断**：
- **通用能力评测（代码修复、通用数据分析、通用多轮澄清）**：当前依赖“工具清单 + 用户语义 + 用户上传参考文档”已基本够用。
- **企业专属业务 Agent 评测与深度诊断**：当前信息**不够**。出题专家如果不知道被测 Agent 原本的业务职责、知识库范围与禁用规则，就必须依赖用户每次手工贴出背景；诊断专家在通过 `emit_optimization_plan` 输出改造方案时，也无法直接对照被测 Agent 原 Prompt/Skills 给出精准修改建议。

### 2. 意图边界控制现状

- 当前 `eval_copilot` 主要依赖 `apps/runtime-service/src/runtime_service/services/eval_copilot/prompts.py` 中 `SYSTEM_PROMPT` 的自然语言规则区分只读分析与写库/试跑。
- 实测中出现用户仅询问“评测集规则”时，模型仍误触发 `create_new_eval_cases` 弹出写入确认卡（虽有 HITL 拦截未落库，但体验上属于越权抢跑）。

## 决策与未来优化方向

本次先记录现状边界与目标演进方案，不在当前稳定分支引入大范围内部契约改动，后续按以下两项专项推进：

### 方向一：补齐被测 Agent 脱敏画像工具（面向出题与诊断双专家）

1. 在 `platform-api` 侧扩展 `copilot-capabilities` / `diagnosis-case-context` 或新增只读内部接口，按 `agent_id`（脱敏且不泄露密钥/私有凭据）返回被测 Agent 的结构化摘要：
   - Agent 名称、定位描述（`description`）与 Graph 类型；
   - 脱敏后的 `system_prompt` 核心职责与禁区摘要（或长度受限预览）；
   - 关联的知识库名称/描述列表、已挂载 Skills 列表与 MCP 工具来源摘要。
2. 出题专家在设计专属业务题、诊断专家在生成 `emit_optimization_plan` 改造方案前，可按需读取该画像，使考题贴合真实业务边界、优化方案能直接对准原配置缺陷。

### 方向二：意图边界升级为“Prompt 写操作白名单 + HITL 兜底”（保持工具列表稳定以保护 KV Cache）

1. **放弃动态工具裁剪（Tool Masking）**：若每轮按意图动态增删 `request.tools`，会改变请求头部的 `tools` JSON Schema 前缀，导致大模型 Prompt / Prefix KV Cache 频繁失效重算；因此**保持 `tools` 定义稳定不变**。
2. **Prompt 改为写操作白名单原则**：明确规定除非用户本轮存在明确的写库/试跑动作指令（如“生成/创建/写入/修改/试跑”），否则一律默认只读（涵盖规则询问、题库解释、脚本分析等所有非明确写入场景），不再以黑名单方式穷举只读问法。
3. **保留 HITL 人工确认卡作为硬兜底**：即使极少数边界句式下模型误判，仍由 `create_new_eval_cases` / `update_existing_eval_cases` / `launch_trial_run` 的人工确认卡拦截，确保不会静默脏写。
4. **自适应思考开关改为 Turn-level（轮级一致）**：评估移除 `has_tool_in_turn` 引起的同轮 `flash -> pro` 中途跳变，结合线上 `cached_tokens` 命中率指标决定是否在整轮首步一次性定死推理档位，避免同轮内 Prefix KV Cache 失效重算。
