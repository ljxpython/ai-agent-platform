# 第三方大模型 Provider Usage 归一化与缓存容错治理

- **日期**：2026-11-30
- **服务**：runtime-service, platform-api

## 背景与问题

在使用第三方 OpenAI 兼容网关（如 `xiaok`、`maomaoai`、`chickener` 等）调用大模型时，出现以下问题：
1. **假 0 陷阱**：部分 Provider（如 `chickener`）在返回标准 `prompt_tokens` 的同时附带了 `"input_tokens": 0, "output_tokens": 0`，导致 `_pick` 优先提取假 0 并破坏 Token 守恒断言，降级为 `partial` 导致费用计算失败。
2. **白名单硬编码与缓存字段缺失**：原本代码仅对硬编码的 4 个 Provider 将缺失的 `cache_creation_tokens` 视为 0；对于未在白名单中的第三方网关（`maomaoai`、`xiaok` 等），`cache_creation_tokens` 或 `cache_read_tokens` 解析为 `None`，触发 `missing_cache_details` 异常，导致 `estimated_cost_usd` 为 `NULL`。
3. **预算记账坏账死锁**：在项目配置了 `REJECT` 硬预算策略时，单笔调用成本为 `NULL` 会以 `amount=NULL, pending=false` 写入 `runtime_budget_contributions`，导致后续整个项目的所有模型调用和平台助手被 `accounting_status != "complete"` 一票否决并返回 HTTP 503。

## 改动内容

1. **`apps/runtime-service/src/runtime_service/observability/usage.py`**：
   - 新增 `_pick_positive`：优先提取大于 0 的有效 Token 计数值，彻底免疫第三方网关注入假 0 的干扰。
   - 修复 Protocol 映射覆写 Provider 缺陷：原 `on_chat_model_start` 将所有 OpenAI 兼容协议强制覆写为 `"openai"`，导致白名单与代理判定彻底失效；现优先保留真实 Provider 名称与兼容协议标识。
   - 泛化缓存容错兜底：对于任何第三方兼容代理或真实运行时（`source == "usage_metadata"`），当网关未返回缓存写入/读取字段时，安全兜底为 0（视为未命中缓存，按标准 input 全额计费），彻底杜绝 `missing_cache_details`。
2. **单测覆盖**：
   - 在 `apps/runtime-service/tests/observability/test_usage.py` 中增加针对 `chickener`、`maomaoai`、`xiaok` 真实 Usage 载荷及 `LLMResult` 的回归测试 `test_third_party_provider_usages_chickener_maomaoai_xiaok`，单测全部通过。
3. **生产运维止血与端到端复测**：
   - 修复生产库中遗留的 `amount IS NULL` 坏账（`01a22a64-9a59-7d13-97ea-41173aaefffb` 与 `01a22aa3-be8a-7312-9eb1-ee9b5e6bd4d0`）。
   - 为 `platform_api` 数据库中新创建的模型（`chickener`、`maomaoai` 系列）回填基准定价 JSON。
   - 重启生产环境 `agent-runtime-api` 和 `agent-runtime-worker`。
   - 通过 `bsk` 真实浏览器现场端到端测试：成功发送消息并获得 Agent 完整回复，页面红条彻底消失，最新调用（Run ID `e0a8465a-ac8b-4bd1-b70f-a4a77fcc6758`）成功以 `0.011421000000` USD 写入账务，状态完美稳态。
