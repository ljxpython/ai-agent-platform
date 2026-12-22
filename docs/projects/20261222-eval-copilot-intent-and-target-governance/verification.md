# 验证计划

## 一、 阶段验证（Phase）

| 验证项 | 覆盖范围 | 执行命令 / 方式 | 预期结果 |
| --- | --- | --- | --- |
| `runtime-service` 单测 | 意图边界提示词、`create_new_eval_cases` HITL 中断、`list_trial_targets` 工具 | `pytest apps/runtime-service/tests/...` | 新增与既有 `eval_copilot` 测试全部通过 |
| `platform-api` 单测 | `/internal/copilot-trial-targets` 鉴权与投影、`copilot_prepare_trial_version` 模型选择优先级 | `pytest apps/platform-api/tests/test_evaluation_studio.py` | 全部通过，无硬编码 `chickener` 依赖 |
| `platform-web` 单测与类型检查 | 确认卡参数渲染、中性上下文注入 | `vitest` + `vue-tsc --noEmit` | 全部通过，0 类型错误 |
| 文档一致性校验 | 仓库相对路径与链接检查 | `python scripts/check_docs.py` | 校验通过 |

## 二、 整体验收（Final）

在完成代码部署与 `sshmy1` 运行时重启后，按以下真实用户旅程验收：

1. **只读分析不越界**：上传 `.py` 脚本并提问“看下这个脚本有什么问题，是否可以生成评测集”，助手读取脚本并给出问题分析与建议，**不调用 `create_new_eval_cases`**，题库草稿无新增。
2. **新增用例人工确认**：明确要求“按建议生成 1 道评测用例”后，页面弹出包含目标 `suite_id` 与 `case_key` 的人工确认卡；点击「拒绝」不落库，点击「允许执行」后成功写入草稿。
3. **试跑目标透明与运行成功**：要求“试跑刚才这题”后，助手先查清并说明目标项目、Agent 与模型，弹出确认卡展示这些目标；批准后 `copilot-trial-run` 返回 `200/201`（不再报 `503`），并在进度区看到真实试跑结果。

## 三、 实测记录

尚未执行（规划阶段）。
