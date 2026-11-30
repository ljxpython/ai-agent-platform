# 共用评测集与跨项目目标执行修复（2026-11-30）

## 业务背景与目标

用户在 `test` 等项目的对话会话中创建的评测集（`EvalSuite`），此前强绑定于原项目的 `owner_project_id`。当用户切换到其他项目（如专用评测靶场或目标业务项目）时，不仅在评测工作台看不到该评测集，而且在发起并发评测弹窗中选择其他「目标隔离执行项目（Target Project）」时，还会因后端未切换目标项目网关及前端未重置旧项目 `agentId` 而触发权限或目标不匹配报错；同时，`check_readiness` 未提前校验执行环境契约，导致线上缺少 `RUNTIME_EVALUATION_EVIDENCE_ENABLED=1` 或代码指纹不一致时，用户点击提交才看到 503 报错。

本项目实现：
1. **评测集分级共享（方案 A）**：`EvalSuite` 新增 `visibility`（`project` 默认项目私有 / `shared` 同租户内共用），仅归属项目管理者可切换共享状态或编辑/删除，其他项目成员对 `shared` 评测集只读并可跨项目发起评测。
2. **评测记录双向可见**：`EvalRun` 列表及详情查询同时匹配发起项目（`owner_project_id`）与目标执行项目（`target_project_id`），在两侧项目工作台均可查看与对比。
3. **跨项目目标执行与 Readiness 契约校验修复**：后端 Readiness/Snapshot 统一通过 `_resolve_project_gateway` 切换目标项目网关并提前校验 Runtime 契约可用性；前端切换目标项目时等待新项目 Agent/Model 列表加载完成后再自动匹配有效 `agentId` 并触发 Readiness 检查。

## 当前状态

- **总体状态**：已完成（done — 本地开发、阶段验证及 `sshmy1` 线上迁移部署与健康读回均已通过）。
- **文档导航**：
  - [设计方案（plan.md）](plan.md)
  - [任务清单（tasks.md）](tasks.md)
  - [验证记录（verification.md）](verification.md)
