# 自定义 StateGraph 协议底座与轻量 Sub-Agent 实时进度落地（2026-12-20）

## 1. 背景与解决的 5 类契约断层

此前平台只有面向 `create_agent` / `create_deep_agent` 的公共中间件，而手写自定义 `StateGraph`（Stage 2/Stage 3）缺乏统一协议适配层，导致在工具渲染、内部调用流式静默、HITL/澄清载荷校验、Probe 状态重建与子智能体步骤可见性 5 处反复踩坑。

本次在共用运行时层沉淀轻量协议底座 `runtime/custom_graph_protocol.py`，并采用「不改运行时拓扑的 `custom` 通道实时推流（方案 A）」实现子智能体在运行中与完成后的端到端展示。

## 2. 核心变更

1. **后端共享底座（`apps/runtime-service/src/runtime_service/runtime/custom_graph_protocol.py`）**：
   - `emit_tool_evidence_messages`：为确定性 DAG / HITL 节点统一生成去重且配对的 `[AIMessage(tool_calls), *ToolMessage]`；
   - `with_internal_llm_tags` & `build_reply_ai_message`：统一为内部 LLM 调用注入 `nostream` 标签，并在最终回复消息中保留 `reasoning_content` 等思考元数据；
   - `emit_subagent_progress`：通过 `get_stream_writer()` 向根 SSE `custom` 通道安全发射 `type="subagent_progress"` 结构化步骤事件；
   - `build_hitl_interrupt_payload` & `build_clarification_interrupt_payload`：对齐前端 `ApprovalPanel` / `ClarificationCard` 强契约；
   - `probe_copy`：保持无鉴权 Probe 图与主静态图全拓扑同构，确保 `/threads/{id}/state` 正确重建中断。
2. **Stage 3 样板接入（`services/enterprise_workflow_hybrid/`）**：
   - `agent.py`、`nodes.py`、`evidence.py`、`router.py`、`planner.py`、`working_memory.py` 全面切换至共享底座；
   - `subagent_runner.py` 改为 `astream(..., stream_mode=["updates", "values"])`，实时发射 `started → step (running/ok/error) → completed/error` 进度事件。
3. **前端实时进度与步骤时间线（`apps/platform-web/src/modules/chat/`）**：
   - 新增 `subagent-progress.ts` 解析与状态归并器；`useChatSession.ts` 在现有 `useChannelEffect(stream, ["custom"])` 内复用 `run_id`/活跃态防重放规则消费 `subagent_progress`；
   - `ChatSession.vue` 在运行中渲染实时只读子智能体执行进度卡；`ToolResult.vue` 在完成后展开区展示结构化 `subagent_steps` 执行步骤时间线。
4. **规范与经验固化**：
   - 更新 `apps/runtime-service/docs/standards/` 明确自定义 `StateGraph` 协议对齐红线与守门检查；
   - 在 `docs/lessons/runtime-service.md` 与 `docs/lessons/index.md` 新增 Probe 拓扑同构与 JSON Sub-Agent 软工具预算两则实战经验；
   - `apps/runtime-service/tests/test_architecture_boundaries.py` 加强校验 `enterprise_workflow_hybrid` / `enterprise_office_assistant` Probe 节点完整包含 `hitl_gate`/`clarify`。
