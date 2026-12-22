# 任务清单

### Task 1：收敛 `eval_copilot` 意图边界提示词并补齐前端中性上下文标记

解决用户只要求分析上传脚本或咨询可行性时，Copilot 擅自进入出题与写库流程的问题。

**状态：** 已完成（done）。
**完成标准：** 只读分析/咨询提问不再触发 `create_new_eval_cases` / `launch_trial_run`，相关单测通过。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/prompts.py`
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`

- [x] 在 `SYSTEM_PROMPT` 增加 5 类完整意图场景矩阵（能力自述、领域外/越界拒绝、只读分析、方案建议、明确执行）与反例约束
- [x] 在前端注入 `[当前题库 suite_id]` 与参考资料提示时标注为可选上下文，避免强暗示出题
- [x] 补充提示词/行为回归单测（分析提问不触发写库工具）

**开发与验证进度：** 已完成代码实施；`runtime-service` `test_eval_experts.py` 12 passed（含 `test_copilot_intent_boundary_hitl_and_trial_targets_tool`）。
**下一步：** 纳入 Task 4 远端部署与真实浏览器端到端验证。

---

### Task 2：为 `create_new_eval_cases` 接入人工确认卡并透出关键参数

确保新增题目落库与更新、试跑一样经过人工确认，且确认卡展示目标评测集、用例主键与试跑目标摘要。

**状态：** 已完成（done）。
**完成标准：** 调用 `create_new_eval_cases` 触发 HITL 中断卡；批准后落库，拒绝后不写入数据库。
**涉及位置：**
- `apps/runtime-service/src/runtime_service/services/eval_copilot/approval.py`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue`
- `apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts`
- `apps/runtime-service/tests/services/test_eval_experts.py`
- `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.spec.ts`

- [x] 在 `_build_hitl_middleware()` 的 `interrupt_on` 新增 `create_new_eval_cases`，并支持 `launch_trial_run` / `create_new_eval_cases` 使用 `edit` 决策覆写目标参数
- [x] 在 `EvaluationExpertDrawer.vue` 确认卡内嵌目标配置选择器（试跑：Target Project / Agent / 被测模型 / 裁判模型；写库：目标 Suite 与 `case_key` 预览）
- [x] 补充前后端单测验证“确认通过 / 修改参数后确认 / 拒绝拦截”闭环

**开发与验证进度：** 已完成代码实施；`EvaluationExpertDrawer.spec.ts` 16 passed，`vue-tsc --noEmit` 0 错误通过。
**下一步：** 纳入 Task 4 远端部署与真实浏览器端到端验证。

---

### Task 3：补齐试跑目标发现工具并消除硬编码模型选择

让 Copilot 与用户清楚知道试跑将运行在哪个项目、哪个 Agent、使用哪个模型，并移除硬编码 `chickener` 兜底。

**状态：** 已完成（done）。
**完成标准：** Copilot 可查询授权项目/Agent/模型列表并在试跑前明确说明或透传；默认模型不再硬编码 `chickener`。
**涉及位置：**
- `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`
- `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/tools.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/capabilities.py`
- `apps/runtime-service/src/runtime_service/services/eval_copilot/agent.py`

- [x] `platform-api` 新增 `/api/evaluation/internal/copilot-trial-targets` 与 `/studio/experts/trial-targets` 返回可用沙箱/当前项目、活跃 Agent、可用模型与 Suites 列表
- [x] `copilot_prepare_trial_version` 移除硬编码 `chickener` 优先逻辑，改为优先复用透传或当前会话选中模型
- [x] `eval_copilot` 新增只读工具 `list_trial_targets`，并在前端确认卡透传用户所选目标与模型
- [x] 补充 `platform-api` 与 `runtime-service` 单测

**开发与验证进度：** 已完成代码实施；`platform-api` `test_evaluation_studio.py -k "expert or copilot"` 8 passed。
**下一步：** 纳入 Task 4 远端部署与真实浏览器端到端验证。

---

### Task 4：恢复 `sshmy1` 评测运行环境并完成联调验收

重启 `sshmy1` 上 `agent-runtime-api` 与 `agent-runtime-worker` 消除 `503 evaluation_contract_unavailable`，并在全部代码交付后完成端到端验收。

**状态：** 待开始。
**完成标准：** `POST /api/evaluation/internal/copilot-trial-run` 不再因包指纹不一致返 `503`；完成上传脚本→只分析不写库→确认后出题落库→确认试跑全链路验证。
**涉及位置：**
- `sshmy1` 服务进程（`agent-runtime-api`、`agent-runtime-worker`）
- 本项目 [verification.md](verification.md)

- [ ] 在无活跃 Run 时重启 `sshmy1` 的 `agent-runtime-api` 与 `agent-runtime-worker`
- [ ] 完成三端单元测试与类型检查
- [ ] 在真实环境验证完整用户旅程并记录证据

**开发与验证进度：** 尚未实施、未执行验证。
**下一步：** 先确认是否立即重启 `sshmy1` 恢复 `503`。
