# 验证计划与记录

## 验收要求

1. **前端流式恢复回归**：`apps/platform-web` 的 `usePlatformAssistantSession.spec.ts` 及相关组件单测通过，类型检查（`vue-tsc`）无报错；模拟 SSE 断流及抽屉重开场景可自动同步最终结论。
2. **日志安全与可观测性回归**：`platform-api` 与 `runtime-service` 观测/日志单测通过，确认 `runtime-worker` 日志可被安全投影且不泄露敏感入参、Token 或原始 traceback。
3. **本地栈真实场景端到端验证**：构造一个长耗时或触发 Worker 异常的 Dear Agent Run，打开平台助手进行排查，验证平台助手能直接读取到 `runtime-worker` 的脱敏异常与上下文并给出准确结论，且断流后前端能自动恢复显示结果。

## 阶段验证（Phase）

### 1. 单元测试与类型检查（2026-12-21）

- **`platform-web`**：
  - 命令：`cd "apps/platform-web" && pnpm exec vitest run "src/modules/platform-assistant/composables/usePlatformAssistantSession.spec.ts" && pnpm exec vue-tsc --noEmit` -> **11 passed**，`vue-tsc` **0 errors**（含新增的 `loadThread` 同步与 `joinStream` 续流单测）。
- **`runtime-service`**：
  - 命令：`cd "apps/runtime-service" && .venv/bin/pytest -q "tests/observability/test_langfuse.py" "tests/observability/test_diagnostics.py"` -> **63 passed**（含新增的 `ts` 时间戳与 `ValidationError` 脱敏摘要单测）。
- **`platform-api`**：
  - 命令：`cd "apps/platform-api" && .venv/bin/python -m pytest -q "tests" -k "platform_assistant"` -> **72 passed, 3 skipped**。

## 整体验收（Final）

> 尚未执行真实浏览器长耗时断流与平台助手端到端复验。
