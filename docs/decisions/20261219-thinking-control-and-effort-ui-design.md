# 思考模式开关解耦与前端强度调节交互评估及设计方案

- **状态**：待立项评估（Proposed）
- **日期**：2026-12-19
- **关联决策**：
  - [20261218-agent-latency-cost-and-caching-audit.md](./20261218-agent-latency-cost-and-caching-audit.md)
  - [20261208-runtime-model-routing.md](./20261208-runtime-model-routing.md)
- **关联源码与规范**：
  - 推理控制与模式定义：`apps/runtime-service/src/runtime_service/runtime/modes.py`
  - 跨服务契约签名与校验：`apps/platform-api/src/platform_api/core/runtime_contract.py`、`apps/runtime-service/src/runtime_service/runtime/resolver.py`
  - 前端运行参数配置与弹窗：`apps/platform-web/src/modules/chat/composables/useChatRunConfig.ts`、`apps/platform-web/src/modules/chat/components/ChatRunOptionsDialog.vue`
  - 开发规范与思考准则：`apps/runtime-service/docs/standards/runtime-agent-development-guide.md`

---

## 1. 背景与当前基线

当前平台通过 `execution_mode`（`flash` / `standard` / `pro` / `ultra`）统一管理智能体运行档位。已完成的基础收口如下：

1. **执行档位语义收口**：`flash`（24 步、无规划/委派）与 `standard`（50 步、无规划/委派）均显式关闭模型推理思考；仅 `pro`（100 步、中度思考）与 `ultra`（200 步、深度思考）显式开启推理思考，并附带 `write_todos` 规划与 `task` 子 Agent 委派能力。
2. **多模型协议与中转站适配**：`apply_reasoning()` 已覆盖 `ChatDeepSeek` 与 OpenAI 兼容协议（`ChatOpenAI` / `ChatOpenAIWithReasoning`），按已验证的模型家族下发参数。
3. **控制面与交付面隔离（以 `enterprise_office_assistant` 为例）**：内部结构化控制面（`l1_classify`、`l2_plan`、`critic_audit`、滚动摘要）始终锁定 `flash` 无思考模式；面向用户的最终交付节点（`_synthesize`）才按用户选择的 `execution_mode` 决定是否开启思考输出。

---

## 2. 实测依据：中转站与多厂商模型行为差异

2026-12-19 对当前平台模型目录接入的中转站（`openai-compatible`）各代表模型家族进行了真机探测，实测结果表明**各厂商的思考控制协议、关闭有效性及强度梯度存在显著差异，无法靠统一透传一套参数解决**：

| 模型家族（实测模型） | 不传参默认行为 | 有效关闭参数 | 已知坑点与风险 | 强度梯度实测表现 |
|---|---|---|---|---|
| `deepseek-v4*`（`v4.1-flash` / `v4-pro`） | 默认开启思考 | `thinking: {"type": "disabled"}` 或 `reasoning_effort="none"`（`rtok=0`） | `enable_thinking: false` 无效；`standard` 若不显式关闭会默认慢思考（`12.7s -> 3.9s`） | `reasoning_effort="low"`（`84 rtok`）与 `"high"`（`76 rtok`）在中转站上未拉开明显梯度 |
| `qwen3*`（`qwen3.8-flash` / `qwen3.8-max`） | 默认开启思考 | `enable_thinking: false`（最省最快 `~2.5s`）、`thinking: {"type": "disabled"}`、`reasoning_effort="none"` | 不同参数均有效，但阿里百炼原生 `compatible-mode/v1` 以 `enable_thinking` 为准 | `enable_thinking: true` + `thinking_budget: 64` 可将推理精确截断在 `64 rtok` |
| `glm-5*`（`glm-5.3` / `glm-5.3-flash`） | 判断类请求默认思考（`6.46s, rtok=99`） | `thinking: {"type": "disabled"}`（`3.40s, rtok=0`） | 传 `enable_thinking: false` 直接返回 **HTTP 400（code `1210`）** | `reasoning_effort="low"`/`"high"` 未触发思考（`0 rtok`），仅 `"max"` 触发深度推理（`268 rtok`） |
| `kimi-k3` | 默认自带思考（`rtok=13~26`） | **均无效**（始终输出思考 `rtok=4~37`） | 属于始终开启轻量思考的家族，前端若展示“关闭”会产生假开关体验 | 不适用关闭开关 |
| `minimax-m3` | 默认不思考（`rc_len=0`） | 默认即无思考 | **传 `reasoning_effort="none"` 反而反向激活思考**（`rtok=16`） | 不应透传 `reasoning_effort` |

---

## 3. 核心问题：前端是否应当增加类似单模型 IDE 的“思考强度二级菜单”？

类似桌面 AI IDE 中“选择模型 → 二级展开 `Thinking effort: Off / Low / Medium / High / Extra High`”的交互体验直观，但直接将其照搬到本平台面临以下工程约束与产品差异：

1. **后端能力支撑不足导致“假开关”风险**：如第 2 节实测所示，当前主力中转站上的国产模型对 `low` / `medium` / `high` 几乎没有稳定的多档位梯度（甚至部分模型关不掉或会反向触发）。若前端统一给所有模型暴露四五档强度选项，用户切换后体感无差异或失效，反而损伤平台工程可信度。
2. **耦合维度不同**：平台是**多角色 Agent 编排系统**而非单纯聊天壳。用户真正遇到的结构性痛点不是“需要 4 档微调思考字数”，而是 **`dearflow_agent` 等自主图的“思考开关”与“能力档位（`write_todos`、`task` 子代理委派、步数上限）”绑定过死**——例如用户想使用 `Pro` 的规划和子代理并发调研能力，但希望强制关闭思考以降低每轮工具调用延迟。
3. **跨三端契约改造范围**：新增运行期字段须同时修改 `platform-web` 表单/状态、`platform-api` 的 `runtime_contract.py` 白名单校验与 `context_hash` 签名、以及 `runtime-service` 的解析与模型构建链路，属于标准跨服务**链路改动**。

---

## 4. 分阶段可选演进方案（供后续立项评估）

### 方案 A：保持当前 4 档 `execution_mode` 收口（当前已落地基线）

- **定位**：零额外开发与契约维护成本，直接满足“有入口开关思考、默认不慢思考”的诉求。
- **机制**：`flash` / `standard` 显式关闭思考；`pro` / `ultra` 开启思考；前端对 `dear_agent`、`dearflow_agent`、`enterprise_office_assistant` 开放运行参数切换，并在 Agent 编辑页提供默认模式设置。
- **适用期**：当前以国内中转站混合推理模型为主、主要需求是“默认快响 + 按需深度思考”的阶段。

### 方案 B：增加正交的三态思考开关 `thinking_mode`（推荐下一阶段轻量升级）

- **解决痛点**：将 **延迟/成本维度（是否思考）** 与 **Agent 编排能力维度（规划/子代理/预算步数）** 彻底解耦。
- **契约与前端交互**：
  - 在 `RuntimeContext` 新增可选字段 `thinking_mode: Literal["auto", "off", "on"] = "auto"`（不新增细粒度 `low/medium/high` 伪强度）。
  - 前端 `ChatRunOptionsDialog.vue` 仅增加简洁的三态分段控件：**`跟随模式（默认）/ 强制关闭思考 / 强制开启思考`**。
  - **执行优先级规则**：
    - `auto`：按 `execution_mode` 原逻辑决定（`flash`/`standard` 关，`pro`/`ultra` 开）；
    - `off`：即使选用 `pro` / `ultra` 的 100~200 步与子代理并发调研能力，主模型也显式关闭思考；
    - `on`：即使使用 `standard` 50 步轻量执行，主对话/交付模型也开启思考。
- **强制安全红线**：无论用户选择 `on` 还是 `auto`，多节点协同图（如 `enterprise_office`）的内部控制面（路由分诊、DAG 规划、结构化 Critic 校验、摘要压缩）**必须忽略用户级开启指令，永远锁定无思考模式**。

### 方案 C：基于模型目录能力声明的动态强度菜单（远期直连多厂商官方 API 时启用）

- **触发前提**：当平台正式接入大批明确支持精确思考强度或 Token 预算的直连模型（如 OpenAI `o`/`GPT-5` 系列、Anthropic `Claude 4`、Google `Gemini 2.5/3`）且需要按模型差异化精细控本时。
- **架构前提（禁止前端硬编码假选项）**：
  1. 在 `platform-api` 模型目录表（`runtime_catalog_models`）扩展能力元数据字段 `thinking_capabilities`（可在模型连通性检测时自动探测或由管理员标定）：
     - `control_type`: `"none"`（无控制/强制思考）| `"toggle"`（仅开关）| `"effort"`（档位）| `"budget"`（Token 预算）
     - `supported_levels`: 如 `["off", "on"]` 或 `["off", "low", "medium", "high"]`
     - `default_level`: 默认档位
  2. 能力接口随模型列表透传至 `platform-web`；前端选择器**严格依据选中模型的 `thinking_capabilities` 动态渲染二级菜单**：
     - `kimi-k3`（`control_type="none"`）不渲染开关；
     - `deepseek-v4*` / `qwen3*` / `glm-5*`（`control_type="toggle"`）仅展示 `关闭 / 开启`；
     - 支持细分梯度的模型才展开 `Low / Medium / High`。
  3. 后端 `apply_reasoning()` 改为数据驱动映射（结合 `model_catalog` 声明与厂商 adapter 映射表），避免将不适用的参数（如给 `minimax-m3` 传 `reasoning_effort="none"`）透传给上游。

---

## 5. 后续重评触发条件

满足以下任一条件时，可从本决策文档立项进入正式跨服务链路改动（按 `AGENTS.md` 执行 `plan-project`）：

1. 业务明确反馈需要在 `dearflow_agent` 的 `pro` / `ultra` 模式下关闭模型思考以加速工具编排 → 启动 **方案 B**；
2. 平台引入直连 Anthropic / Gemini / OpenAI 推理模型并需要精细化区分 `low` / `medium` / `high` 推理成本 → 启动 **方案 C**（优先补齐 `runtime_catalog_models` 能力元数据再动前端交互）。
