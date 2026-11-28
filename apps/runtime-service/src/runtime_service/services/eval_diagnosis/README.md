# Eval Diagnosis Service (`eval_diagnosis`)

## 用途与边界

- **业务目标**：为独立评测平台提供 **严格只读** 的 AI 诊断分析师，基于真实评测静态证据、脱敏清洗后的 MLflow Trace 瀑布流、跨服务运行日志（`eval_run_logs` + Loki）与历史版本 PK 对比，定位被测 Agent 根因并给出可落地的优化方案与多轮权衡讨论。
- **不支持范围**：
  - 不修改评测题库（`eval_cases`）、不调整评分或重写断言（发现考题定义错误仅标注 `eval_artifact_issue`）；
  - 不直接修改线上 Agent 配置或触发重跑；
  - 不开放 Shell、宿主机文件读写或通用子 Agent 委派。

## 目录职责

| 文件 / 目录 | 职责 |
|---|---|
| `agent.py` | 唯一组合根：校验信任身份与 Context、解析受管模型、显式装配 Middleware 与 Langfuse 追踪 |
| `prompts.py` | 纯文本系统提示词（5 段式工程顾问输出结构），不读环境变量、不发网络请求 |
| `tools.py` | 11 个只读诊断工具、HMAC 内网回调客户端、安全数学计算器与包内 Skills 读取器 |
| `schemas.py` | 结构化优化方案卡 Schema（`OptimizationActionItem`）与字段归一化 |
| `capabilities.py` | 声明 `TOOL_NAMES`，与 `runtime/capabilities.py` 保持一致 |
| `skills/` | 6 份内置诊断与 Agent 优化方法论知识（通过 `pyproject.toml` `package-data` 打包） |

## 入口与配置

- Graph 注册：`src/runtime_service/graphs/eval_diagnosis.py` -> `services/eval_diagnosis/agent.py:get_agent`
- 环境变量依赖：`PLATFORM_RUNTIME_MODEL_CONFIG_URL`、`PLATFORM_RUNTIME_DELEGATION_SECRET`（用于调用 `platform-api` `/api/evaluation/internal/diagnosis-*` HMAC 接口）。

## 本地验证

```bash
apps/runtime-service/.venv/bin/pytest apps/runtime-service/tests/services/eval_diagnosis/ -q
```
