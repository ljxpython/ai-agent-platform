# 技术方案与设计边界：出题大师防呆及 eval-runner 执行断言治理

> **改动分级：** 链路改动（涉及 `runtime-service`、`platform-web`、`platform-api`、`eval-runner` 及跨服务内部夹具/执行错误契约）。
> **跨服务规范核对：** 已核对 [跨服务规范健康表](../../standards/README.md)：
> - [error-envelope.md](../../standards/error-envelope.md)（active / high）：扩展内部执行或夹具装配失败回传时须保持结构化 `{code, message}` 透传，不自造非标错误壳。
> - [trace-propagation.md](../../standards/trace-propagation.md)（active / high）：内部重试和透传错误需保留请求 `trace_id` / `request_id` 便于诊断大师检索关联。
> - [sse-event.md](../../standards/sse-event.md)（draft / medium）：本专项不新增 SSE 事件类型，仅在 `POST /api/evaluation/internal/execute-turn` 建流前失败时规范报错。

---

## 1. 实证根因总表

| 现象（Run `#16465851` / 上游链路） | 实际根因位置 | 观测证据 | 归属阶段 |
|---|---|---|---|
| `eval_copilot` 允许写入正则形态 `answer_contains`、对旧题 `metadata.fixture` 误报、缺语义互斥检查 | [schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) `validate_case_draft` | 未校 `answer_contains` 列表及正则元字符；`declared_fixtures` 漏 `metadata.fixture`；未查 `no_write` 与 `artifacts`、`required` 与 `forbidden`、`protected_unchanged` 无夹具等冲突 | Phase 1 (Task 1) |
| 生成用例 `fixture` 内嵌 ```` ```json ```` 时前端「采纳为用例」卡片丢失 | [useEvalExpertChat.ts](../../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) `parseCandidateCases` | 同文件 `parseOptimizationPlans` 已迁移 `extractJsonCandidates`，`parseCandidateCases` 仍使用 `/```(?:json)?\s*([\s\S]*?)```/gi` | Phase 1 (Task 2) |
| `df-resil-01` 回答 `**95,800**`（`GEval=1.0`）却被判 `answer_contains=0.0` | [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py#L277-L289) 与数据集期望 `"95[,]?800"` | `rules.py` 仅做 `p not in evidence.final_answer` 严格字面子串比较 | Phase 2 (Task 3) |
| `df-resil-03` 沙箱缺少 `broken_config.json`，仅存在 `evaluation-workspace.txt` | [documents.py](../../../apps/runtime-service/src/runtime_service/workspace/documents.py#L93-L96) + [studio_router.py](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py#L2598-L2637) + [worker.py](../../../apps/eval-runner/src/eval_runner/worker.py#L137-L169) | `sshmy1` `17:28:02.188` `PUT .../uploads/...?file_name=broken_config.json` 返回 `422 Unprocessable Content`；`studio_router.py` `except Exception: continue` 静默吞错返 `200`；`worker.py` 先调 `ensure_workspace=True` 写入占位文件 | Phase 2 (Task 4) |
| `df-resil-02`（`454ms`）与 `df-resil-04`（`418ms`）未创建 Run，结果页显示 `error: None` | [budgets.py](../../../apps/platform-api/src/platform_api/modules/runtime_policies/application/budgets.py#L393-L432) + [ledger.py](../../../apps/runtime-service/src/runtime_service/gateway_budget/ledger.py#L275-L317) + [platform_client.py](../../../apps/eval-runner/src/eval_runner/targets/platform_client.py#L242-L251) | `sshmy1` `17:28:00.369` 及 `17:29:16.129` 在 `POST /internal/budgets/query 200 OK` 后 `execute-turn` 1ms 返回 `503 Service Unavailable`（`BUDGET_ACCOUNTING_UNAVAILABLE`）；`platform_client.py` 吞掉 `httpx.HTTPError` 详情未写入 `SseProbeResult` | Phase 2 (Task 4) |

---

## 2. Phase 1 方案：先修 AI 出题大师（`eval_copilot` + `platform-web`）

### 2.1 强化 `validate_case_draft`（`runtime-service`）

在 [schemas.py](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/schemas.py) 中保留既有校验接口 `{ok, errors, warnings, metrics, tools_referenced}` 不变，增量补齐三类工程校验：

1. **`answer_contains` 契约校验**：
   - 若 `metrics` 包含 `answer_contains`，则 `expectations.answer_contains` 必须为非空字符串列表，缺项或空列表直接记 `errors`。
   - 检测每个期望短语中是否包含未转义的正则元字符（如 `[`、`]`、`?`、`*`、`+`、`(...)`、`|`、`\`）或带千位逗号数字格式，给出明确拒绝或告警信息（随 **设计边界 1** 拍板决定升格为 `error` 还是 `warning`），引导使用简洁字面关键字（例如 `"95800"` 而非 `"95[,]?800"`）。
2. **`declared_fixtures` 兼容识别 `metadata.fixture`**：
   - 收集已声明夹具键名时，统一合并 `case.fixture`、`case.metadata.fixture`、`turns[].fixture` 与 `simulation.delayed_fixtures`，消除修改仓库既有题目时误报 `undeclared_fixture_placeholders` 的问题。
   - 同步提示或建议优先把静态首轮夹具写入顶层 `fixture`（或交由 Phase 2 的 `worker.py` 统一归一化，避免双重契约混乱）。
3. **语义互斥与夹具一致性校验**：
   - **只读与产物冲突**：当 `required_capabilities` 包含 `no_write` 或 `tool_constraints.forbidden` 包含 `write_file` 时，若 `expectations.artifacts` 存在 `kind != "absent"` 的断言，记 `errors`。
   - **工具必需与禁用重叠**：`set(tool_constraints.required) & set(tool_constraints.forbidden)` 非空时记 `errors`。
   - **无夹具保护空转**：`metrics` 包含 `protected_unchanged` 但全用例无任何声明夹具时记 `warnings`（提示无受保护上传文件可验）。
   - **产物路径覆盖上传夹具**：`expectations.artifacts` 断言路径若落入 `/workspace/uploads/` 且非 `absent`，记 `warnings`（与 `protected_unchanged` 语义打架）。
4. **配套更新内置出题 Skill**：
   - 更新 [metrics-and-anti-pitfalls.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/metrics-and-anti-pitfalls.md) 与 [case-v3-schema.md](../../../apps/runtime-service/src/runtime_service/services/eval_copilot/skills/case-v3-schema.md)，明确写出 `answer_contains` 匹配边界与损坏测试文件放在顶层 `fixture` 的示例。

### 2.2 修复前端 `parseCandidateCases` 代码块截断（`platform-web`）

在 [useEvalExpertChat.ts](../../../apps/platform-web/src/modules/evaluation/composables/useEvalExpertChat.ts) 中复用已验证过的词法状态机 `extractJsonCandidates` 替换 `parseCandidateCases` 里的 `/```(?:json)?\s*([\s\S]*?)```/gi` 正则：

- 遍历 `extractJsonCandidates(content)`，识别同时兼容以下两种结构：
  1. 含 `case_key` 与 `turns` / `simulation` / `expectations` 的单题 Case v3 JSON 对象；
  2. 含 `cases: [...]` 批量草稿数组包装对象。
- 按 `case_key` 去重保留最新一版草案，补充 Vitest 回归用例验证「`fixture` 或题干字符串内含 ```` ```json ... ``` ```` 代码块围栏」时候选卡片仍可完整解析。

---

## 3. Phase 2 方案：后修 `eval-runner` 评测执行、夹具与断言链路

### 3.1 `answer_contains` 匹配与现有数据集对齐（`eval-runner`）

- 在 [rules.py](../../../apps/eval-runner/src/eval_runner/scorers/rules.py) 为 `answer_contains` 引入轻度文本标准化纯函数（不改变其他规则），并依据用户确认的 **设计边界 1** 决定是否额外开放显式正则模式。
- 同步核查并修正仓库内示例/实测题集 [03_dearflow_resilience_recovery.json](../../../apps/eval-runner/datasets/dearflow_real/03_dearflow_resilience_recovery.json) 以及其他 `datasets/` 文件是否存在不兼容模式。

### 3.2 夹具统一合并、损坏 JSON 安全落盘与 Fail-Fast（`eval-runner` + `platform-api` + `runtime-service`）

1. **统一夹具归集与单次 `thread_setup`（[worker.py](../../../apps/eval-runner/src/eval_runner/worker.py) + [contracts.py](../../../apps/eval-runner/src/eval_runner/domain/contracts.py)）**：
   - 将首轮所需的全部静态夹具（`case.fixture`、`case.metadata.fixture`、`static_turns[0].fixture`）在提交 Turn 0 前合并去重后随一次 `thread_setup` 下发；若本轮确有夹具需上传，`ensure_workspace` 不再多写占位文件 `evaluation-workspace.txt`。
2. **打破 `422 -> 200` 静默吞错黑洞（[studio_router.py](../../../apps/platform-api/src/platform_api/modules/evaluation/studio_router.py)）**：
   - 移除 `internal_thread_setup` 内吞掉所有异常的 `except Exception: continue`。每次夹具上传记录真实结果（路径、校验状态或 HTTP 错误码/错误原因）；任意声明夹具上传失败时，明确返回非 2xx 结构化错误或失败清单（遵循 [error-envelope.md](../../standards/error-envelope.md)），并由 `eval-runner` 在未发起大模型运行前**立即中止本用例并将阶段失败精准记入 `error`**（不发送残缺上下文误扣被测 Agent 分）。
3. **支持评测专用故意损坏夹具落盘（[documents.py](../../../apps/runtime-service/src/runtime_service/workspace/documents.py) / [http/documents.py](../../../apps/runtime-service/src/runtime_service/http/documents.py)）**：
   - 按 **设计边界 2** 确认的具体协议，在不放松普通用户聊天上传 `validate_document()` 安全防御的前提下，仅针对带评测受控内部凭据（或指定内部受控参数）的预置夹具绕过语法解析（保留 UTF-8 无 `\x00` 与大小上限限制及真实文件名后缀 `.json`），让 Agent 用 `glob("**/*.json")` 与 `read_file` 都能真实读到损坏原件。

### 3.3 `503` 提交重试、错误透传与账务对账状态排查（`eval-runner` + `platform-api` + `runtime-service`）

1. **客户端错误透明化与有界重试（[platform_client.py](../../../apps/eval-runner/src/eval_runner/targets/platform_client.py)）**：
   - 修复 `execute_turn` 捕获 `httpx.HTTPStatusError` / `httpx.HTTPError` 时吞掉状态码与 JSON 错误体的问题，把 `status_code`、`code`、`message` 及 `request_id` 完整写入 `SseProbeResult.error_message`（终结 `error: None` 幽灵空报错）。
   - 对于**尚未发出任何大模型请求前的建流前置失败**（如 `503 Service Unavailable` / `BUDGET_ACCOUNTING_UNAVAILABLE` 或连接瞬断），基于固定 `idempotency_key` 做有界指数退避重试（具体次数/间隔见边界确认）。
2. **定位连续评测触发 `BUDGET_ACCOUNTING_UNAVAILABLE` 的真实原因（[ledger.py](../../../apps/runtime-service/src/runtime_service/gateway_budget/ledger.py) / [budgets.py](../../../apps/platform-api/src/platform_api/modules/runtime_policies/application/budgets.py)）**：
   - 在 Task 4 实施前先在本地或只读环境检查连续两道评测题间隔几秒钟出现 `facts["n"] > 0` 或 `degraded = True` 的精确数据库原因（是否为前一题 Usage 异步落账窗口内存在 `pending` / 过期 lease），避免仅靠客户端重试掩盖服务端账务抖动。

---

## 4. 风险与回滚边界

- **通用文档上传安全性**：任何针对损坏 `.json` 夹具的宽松处理，必须严格绑定已签名内部 `eval` 权限路径或 `scope`，绝不放开公开用户上传校验。
- **预算硬门禁安全性**：对 `BUDGET_ACCOUNTING_UNAVAILABLE` 只允许做有界退避重查，**严禁绕过或降低 `REJECT` 预算拦截门槛**（`429 BUDGET_LIMIT_EXCEEDED` 必须直接失败不重试）。
- **历史评分不可比性声明**：`answer_contains` 口径微调或修好夹具后重跑，旧 Run `#16465851` 结果保留历史事实不覆写，与新 Run 独立对比。

---

## 5. 待确认设计边界（需用户拍板）

在进入编码实施前，请对以下 3 项设计边界确认取舍：

1. **边界 1：`answer_contains` 标准化口径 vs 显式正则支持**
   - **选项 A（推荐，最安全）**：在 `rules.py` 中仅做可控轻标准化（去除 Markdown 成对加粗 `**`/`__`、全角标点/数字转半角、去除**数字内部**千分位逗号如 `95,800 -> 95800`），依然保持字面子串包含；`validate_case_draft` 将包含正则元字符（如 `95[,]?800`）直接判为 **`error` 阻断保存**；仓库/线上题集写为 `"95800"`。
   - **选项 B**：在保持默认轻标准化字面子串的前提下，仅允许显式以 `regex:` 开头的短语走 `re.search`，其余裸字符串中的正则元字符由 `validate_case_draft` 拦阻。
   - **请确认**：选用选项 A 还是选项 B？（选 A 则无需引入正则误匹配风险，改动最收敛）。

2. **边界 2：故意损坏的测试夹具（如 `broken_config.json`）在 `runtime-service` 的放行方式**
   - **选项 A（推荐，物理与逻辑扩展名均保持 `.json`）**：在 `runtime-service` `PUT /internal/threads/{thread_id}/files/uploads/{sha256}` 增加仅受 `workspace-file-upload` + 内部 HMAC 授权范围约束的 `raw=true`（或 `skip_content_parse=true`）参数，仅检查非空、大小 `<= 20 MiB`、合法 UTF-8 且无 `\x00`，跳过 `json.loads` / `validate_office` 等结构解析，使沙箱文件依然以 `.json` 落盘、Agent `glob("**/*.json")` 可直接命中。
   - **选项 B**：不改 `runtime-service`，由 `platform-api` 遇到 422 时降级以 `text/plain` 上传 —— 但会改变落盘扩展名为 `.txt`，与题目/诊断预期 `.json` 不符，不推荐。
   - **请确认**：是否同意按选项 A 增加内部 `raw=true` 夹具通道？

3. **边界 3：`503 BUDGET_ACCOUNTING_UNAVAILABLE` 重试参数与不可恢复基础设施故障的评分归类**
   - **重试参数（待确认）**：当 `execute_turn` 收到 `503`（且非 `429 BUDGET_LIMIT_EXCEEDED`）时，是否采用 `最多 3 次重试（间隔 1s / 2s / 4s，复用同一 idempotency_key）`？
   - **不可恢复时的评测状态归类（待确认）**：当夹具预置失败或重试耗尽仍遇 `503` 时，是仅通过清晰的 `error` 字段（如 `[setup_failed] ...` / `[http_503] BUDGET_ACCOUNTING_UNAVAILABLE: ...`）写入现行 `terminal_status="error"`（现有模型得分/聚合器已与业务 `failed` 区分还是混算，需在 Task 3 顺带核对统计逻辑），还是需要新增独立 `invalid_fixture` / `infra_error` 枚举字段？
