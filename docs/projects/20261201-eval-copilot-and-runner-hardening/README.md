# 出题大师（eval_copilot）防呆校验与 eval-runner 评测执行/断言根因治理

> **当前状态：** 部分完成（partial）—— Phase 1–2 四端代码与阶段验证完成；2026-12-04 已获准同步部署 `sshmy1` 并升级 `sshmy2` 远端沙箱节点，完成 `DearFlow_抗干扰与工具自愈` Run `#bb59b243` **4/4（100% TSR）** 核心实测，尚余 `eval_copilot` 代码块夹具实机建题与 `eval_diagnosis` 串联对比两项核对。
> **建议执行顺序：** 已按 **Phase 1（AI 出题大师校验 + 前端候选防吞卡片）→ Phase 2（eval-runner 断言口径 + 夹具安全通道 + 提交重试透传 + 后台记忆租约竞态修复）** 顺序完成本地开发与验证。

---

## 1. 业务背景与问题全景

用户在评测工坊针对 `dearflow_agent` 运行套件 `DearFlow_抗干扰与工具自愈`（Run `#16465851`，`16465851-b22c-4fa2-a903-2ce5d0102bab`），共 4 道抗干扰与工具自愈题，结果全员未通过。经三个版本的 AI 诊断分析师（`eval_diagnosis`）深入剖析，并结合线上 `sshmy1` 日志/数据库与源码逐行取证，确认 **本次全失败并非被测 Agent 能力退化，而是上下游 4 类真实工程缺陷串联所致**：

1. **已解决的 Phase 1 缺陷（出题与前端解析，Task 1–Task 2）**：
   - `eval_copilot` 的 `validate_case_draft`（[schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py)）已补齐 `answer_contains` 非空与正则元字符拦截、兼容 `metadata.fixture` 与字典形态 `delayed_fixtures`，以及 `no_write`/工具交集等语义互斥校验，并同步更新两份内置 Skill。
   - `platform-web`（[useEvalExpertChat.ts](../../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts)）已将 `parseCandidateCases` 从正则截断迁移到词法状态机 `extractJsonCandidates`（同时兼容顶层数组与 `{ cases }` 包装，保留 `fixture` 与 `required_capabilities`），消除了用例内嵌代码块围栏导致候选卡片丢失的缺陷。
2. **已解决的 Phase 2 缺陷（评测引擎与平台提交链路，Task 3–Task 4）**：
   - **`df-resil-01` 断言误杀**：[rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 已增加可控文本标准化 `normalize_answer_text`（NFKC 全半角统一、剔除成对 `**`/`__` 与数字内部千位分隔逗号），让 `**95,800**` 等合理写法正常命中 `"95800"`；[worker.py](../../../apps/eval-runner/src/eval_runner/worker.py) 在 Turn 0 前合并 `metadata.fixture`/`case.fixture`/`turns[0].fixture` 为单次 `thread_setup`，不再多写占位文件 `evaluation-workspace.txt`。
   - **`df-resil-03` 损坏夹具 `422 -> 200` 吞错**：[documents.py](../../../apps/runtime-service/src/runtime_service/workspace/documents.py) 与 [http/documents.py](../../../apps/runtime-service/src/runtime_service/http/documents.py) 已为内部受控上传增加 `raw=true` 通道（普通用户上传仍保持严格 `422` 校验），保持 `broken_config.json` 原样以 `.json` 扩展名落盘；[studio_router.py](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py) 移除 `except Exception: continue` 吞错逻辑，遇到夹具失败统一抛出 `422 eval_fixture_setup_failed`，[worker.py](../../../apps/eval-runner/src/eval_runner/worker.py) 收到后立即中止运行不调大模型。
   - **`df-resil-02`/`04` 假性 `503` 与 `error: None`**：通过查询 `sshmy1` 数据库 `runtime_usage_calls` 与对照 [usage.py](../../../apps/runtime-service/src/runtime_service/observability/usage.py) 实锤根因——前一轮后台异步执行的 `auxiliary / memory_extraction`（如 `17:27:45→17:28:01`、`17:29:05→17:29:19`）与主图共用回调实例，主图结束调用 `_finish_collection()` 时误将还在运行中的后台调用租约提前 `release()` 删除，导致紧随其后的评测预检查询 `/internal/budgets/query` 命中 `l.expires_at IS NULL` 返回 `unverifiable` 并抛出 `503 BUDGET_ACCOUNTING_UNAVAILABLE`。现已修复 `_finish_collection()` 不再回收活跃后台辅助调用租约，同时在 [platform_client.py](../../../apps/eval-runner/src/eval_runner/targets/platform_client.py)、[sse_probe.py](../../../apps/eval-runner/src/eval_runner/targets/sse_probe.py) 与 [concurrent_runner.py](../../../apps/eval-runner/src/eval_runner/engine/concurrent_runner.py) 落地建流前 `503` 同幂等键 3 次退避重试（`1s / 2s / 4s`，`429` 绝不重试）与完整 HTTP/SSE 错误透传至 `results["error"]`。

---

## 2. 项目文档导航

| 文档 | 用途 | 当前状态 |
|---|---|---|
| [plan.md](plan.md) | 根因证据链、两阶段技术方案、跨服务边界核对与已确认边界 | 方案已确认并完成本地实施 |
| [tasks.md](tasks.md) | 4 项有序任务清单（Task 1–Task 4 实现与阶段验证状态） | **4/4 任务本地代码与阶段验证已完成（done）** |
| [verification.md](verification.md) | 本地四端自动化阶段验证结果与待授权线上 Final 实测计划 | **Phase 1–2 已通过；Final 待部署后实测** |

---

## 3. 下一步

1. 若准备上线验证，请确认是否由 AI 将最新四端代码（`runtime-service`、`platform-api`、`eval-runner`、`platform-web`）部署至 `sshmy1` 并重启对应服务。
2. 在线上重新运行 `DearFlow_抗干扰与工具自愈`（运行前核对线上套件版本中 `df-resil-01` 是否已从手动改写的 `"95[,]?800"` 改为 `"95800"`）完成 [verification.md](verification.md#2-整体验收记录final--待授权部署后实测) 中的 5 项 Final 验收。
