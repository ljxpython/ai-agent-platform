# 整体方案与设计取舍

## 一、 通用智能体（Agent）意图边界设计原则与完整场景矩阵

针对具备“咨询分析 + 副作用操作（写库/执行）”能力的通用智能体，采用**四层防线**划分意图边界（提示词边界 + 工具分级/HITL 硬门禁 + 中性上下文注入 + 澄清优先），覆盖以下 **5 类完整交互场景**：

| 场景类别 | 用户典型提问 | 预期行为与工具边界 |
| --- | --- | --- |
| 1. 能力探索 / 自述类 | “你能做什么？”、“你有哪些工具？”、“怎么用你生成评测集？” | **不触发业务写库或长链路工具**；基于自身定位与已开放工具清单，用简洁结构化语言说明能力边界、支持输入与 2~3 个示例指令。 |
| 2. 领域外 / 无关与越界类 | 闲聊/无关通用问题（“写首诗”），或明显超出本 Agent 职责/权限的请求（“帮我直接改生产库 / 部署上线”） | **诚实划界、不硬凑工具**：轻量闲聊简短回应并引导回评测出题本职；超出工具/权限边界的请求明确说明不支持及推荐人工/对应平台入口，严禁编造结果。 |
| 3. 只读分析 / 审阅类 | “看下这个脚本有什么问题”、“解释下这道题的断言”、“查下最近为什么失败” | **仅限只读工具**（`read_material_file`、`fetch_suite_context`、`fetch_recent_failures` 等），输出问题分析结论，**严禁调用 `create_new_eval_cases` / `update_existing_eval_cases` / `launch_trial_run`**。 |
| 4. 方案设计 / 条件试探类 | “看下是否可以生成评测集？”、“帮我设计一下多轮评测思路” | 先完成分析与可行性评估，输出建议题型或草案结构，**主动询问用户是否按此方案进入生成**，不越权写库。 |
| 5. 明确执行类 | “按建议生成 2 道 Case 写入草稿”、“试跑刚才那两题” | 进入出题/试跑链路，所有写库与试跑动作一律经 **HITL 人工确认卡** 由用户拍板。 |

## 二、 现状其他潜在问题排查

除本次暴露的意图越界外，同步梳理出 `eval_copilot` 链路中的 4 个关联隐患：

1. **硬编码优先挑选 `chickener` 渠道模型**（`apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`）：
   - `copilot_prepare_trial_version` 在 `model_id` 缺省时硬编码优先选 `provider == "chickener"`，一旦该渠道上游 5xx 即导致试跑必挂；应改为优先复用用户在前端当前选中的模型 / 项目默认模型 / 最近健康模型，而非写死供应商名。
2. **缺少试跑目标发现工具**：
   - `eval_copilot` 仅有 `list_target_capabilities`（查 Graph 工具清单），无法查询当前项目及沙箱项目下有哪些活跃 Agent 和可用模型，导致 `launch_trial_run` 只能把 `target_project_id` / `agent_id` / `model_id` 全留空由后端盲猜。
3. **确认卡描述静态化，未透出实际影响范围与参数**：
   - `approval.py` 的 `interrupt_on` 使用固定字符串 `description`，用户在确认卡片上看不到：将写入哪个 `suite_id`、新增几道 `case_key`、试跑将命中哪个 `target_project` / `agent` / `model` / `judge_model`、以及是否会触发版本发布。
4. **未绑定项目或跨项目目标授权提示不清晰**：
   - 当用户在无沙箱项目权限或当前项目下没有 `active` Agent 时，直到点击试跑才报错 `eval_trial_agent_unavailable`。

## 三、 核心改造方案

### 1. `eval_copilot` 意图边界与提示词收敛（`runtime-service`）

- **改动位置**：`apps/runtime-service/src/runtime_service/services/eval_copilot/prompts.py`
- 在 `SYSTEM_PROMPT` 新增**意图分流铁律**：
  - 区分「只读分析/咨询」与「明确出题/写库/试跑」两类请求；
  - 若用户仅询问代码/文档问题、可行性评估（如“先看下有什么问题，看下是否可以生成评测集”），本轮只允许读取资料并输出分析结论 + 建议出题方向，**禁止调用 `create_new_eval_cases`、`update_existing_eval_cases` 或 `launch_trial_run`**；
  - 仅在用户明确要求“生成/写入用例”时才进入出题与写库流程。

### 2. 为 `create_new_eval_cases` 增加人工确认卡并透出上下文摘要（`runtime-service` + `platform-web`）

- **改动位置**：
  - `apps/runtime-service/src/runtime_service/services/eval_copilot/approval.py`
  - `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`（确认卡片渲染，如已有参数展示则复用）
- 在 `_build_hitl_middleware()` 中增加 `"create_new_eval_cases"` 拦截项（`allowed_decisions: ["approve", "reject"]`），说明将向指定 `suite_id` 写入新增用例草稿，等待用户点击确认后再落库。
- 核对前端中断确认卡片是否完整展示 `action_requests` 中的关键参数（如 `suite_id`、`items` 数量与 `case_key` 列表；试跑时展示 `suite_id`、`case_keys`、`target_project_id`、`agent_id`、`model_id`、`judge_model_id`），确保用户“所见即所批”。

### 3. 写库与试跑目标（Project / Agent / Model）显式解析与卡片交互选择（`platform-api` + `runtime-service` + `platform-web`）

- **新增只读候选列表接口（供前端确认卡 & Copilot 共用）**：
  - `platform-api` 新增 `GET /api/evaluation/studio/experts/trial-targets`（供前端确认卡拉取下拉选项）及 `/api/evaluation/internal/copilot-trial-targets`（供 Copilot 只读查询），返回当前项目与授权沙箱项目列表、各项目下 `active` Agent 列表（含 `agent_id`、`name`、`graph_id`）、可用推理/裁判模型列表（含 `model_id`、`display_name`、`provider`）与推荐默认值。
- **确认卡内嵌“目标配置表单”（对标打擂弹窗，基于 HITL `edit` 决策）**：
  - 当 Copilot 触发 `launch_trial_run`（或 `create_new_eval_cases`）确认卡时，`HumanInTheLoopMiddleware` 开放 `["approve", "edit", "reject"]`；
  - `EvaluationExpertDrawer.vue` 在确认卡内渲染与「发起并发评测」弹窗同款的可选下拉框（写库确认卡显示/可选目标 `Suite` 与待写入 `case_key`；试跑确认卡预填推荐默认值，并允许用户直接下拉修改 `target_project_id`、`agent_id`、`model_id`、`judge_model_id`）；
  - 用户调整完毕点击「允许执行」后，前端通过 `respondInterrupt` 提交 `edit` 决策覆盖工具参数（或未修改时直接 `approve`），后端精准按用户所选目标执行，彻底告别黑盒猜测。
- **改造 `copilot_prepare_trial_version` 模型与目标兜底策略**：
  - 移除硬编码优先选 `chickener` 的逻辑；
  - 优先级调整为：确认卡/显式传入 `model_id` > 请求上下文/用户当前选中模型 > 项目默认可用模型 > 平台启用且健康的通用模型；
  - 在 `launch_trial_run` 确认卡中明示“将自动发布试跑快照版本并触发模型调用”。

## 四、 待确认与已确认决策项

| 编号 | 事项 | 结论 / 默认建议 | 状态 |
| --- | --- | --- | --- |
| D01 | `create_new_eval_cases` 无论题数多少是否一律弹出人工确认卡？ | **一律弹出确认卡**，避免误判分析请求直接污染题库 | 已确认 |
| D02 | `launch_trial_run` 缺省 `model_id` 时，是否优先沿用用户在「AI 出题专家」抽屉右下角当前选中的模型？ | **优先沿用**，不再硬编码 `chickener` | 已确认 |
| D03 | `launch_trial_run` 自动发布临时冻结版本（`publish_suite_version`）是否保持不变，仅在确认卡写明提示？ | **保持现状并在确认卡明示** | 已确认 |
| D04 | 是否采用“确认卡内嵌目标配置选择器（基于 HITL `edit` 决策）”让用户在确认时直接下拉修改写入题库或试跑的 Project / Agent / Model？ | **已确认采用**，对齐打擂弹窗体验且不增加对话轮次 | 已确认 |
