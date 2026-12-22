# AI 出题专家意图边界与试跑目标治理

## 项目信息

| 项目 | 内容 |
| --- | --- |
| 启动日期 | 2026-12-22 |
| 改动级别 | 链路改动（涉及 `runtime-service` 提示词/工具/HITL 确认、`platform-api` 试跑目标解析与候选查询、`platform-web` 确认卡与交互提示） |
| 影响服务 | `runtime-service`、`platform-api`、`platform-web` |
| 当前状态 | 部分完成（Task 1–3 代码实现与本地三端单测已通过；Task 4 远端部署与 `sshmy1` 重启待确认执行） |

## 业务过程与当前问题

用户打开评测工作台的「AI 出题专家（`eval_copilot`）」上传业务脚本（如 `order_discount.py`）并提问“先看下这个脚本有什么问题”，期望助手先读取脚本并给出代码问题分析，在用户确认后再决定是否生成评测用例（Case）并试跑。

当前系统存在三类设计断层：

1. **意图边界缺失，分析请求直接触发出题写库**：
   - `eval_copilot` 提示词将自身定位为“把需求或参考资料转化为 Case v3 并直接调用工具”，缺少“信息查询/代码分析”与“写库/试跑”的分流约束；
   - 前端每次发送自动注入当前 `suite_id` 与参考资料挂载提示，进一步诱导模型默认走“出题落库”路径；
   - `create_new_eval_cases` 未接入 `HumanInTheLoopMiddleware` 人工确认门禁，模型一旦误判意图就会静默写入题库草稿。
2. **写库与试跑目标（Project / Agent / Model）全黑盒解析，不可见也不可控**：
   - **写库目标**：仅隐式绑定当前 `project_id` 与上下文 `suite_id`，模型或用户缺少明确的“即将写入哪个项目、哪个评测集”的确认视图；
   - **试跑目标**：`copilot_prepare_trial_version` 在参数缺省时采用固定启发式猜测——优先任意沙箱项目 `EvalSandboxProject`、匹配第一个活跃 Agent、并在全局模型目录硬编码优先挑 `chickener` 渠道的 `deepseek`（未校验当前可用性，也未向用户展示）；
   - **工具能力缺口**：`eval_copilot` 只有 `list_target_capabilities`（查 Graph 工具和指标），没有查询可用沙箱项目、活跃 Agent 实例与可用模型列表的工具，无法在出题/试跑前主动向用户确认或提供选项。
3. **试跑确认卡信息不透明**：
   - `launch_trial_run` 内部会自动发布一个新的评测集冻结版本（`publish_suite_version`）并触发模型调用，但 HITL 确认卡只显示通用固定文案，用户看不到目标评测集、目标项目、被测 Agent、被测模型与裁判模型。

## 文档导航

- [整体方案与设计取舍](plan.md)：通用 Agent 意图边界分层原则、`create_new_eval_cases` 确认卡设计、写库与试跑目标解析改造方案及待确认问题。
- [任务清单](tasks.md)：分端工程任务、涉及位置与完成标准。
- [验证计划](verification.md)：阶段单测、契约测试与真实浏览器端到端验收标准。
