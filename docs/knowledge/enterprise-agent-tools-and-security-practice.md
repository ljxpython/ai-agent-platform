# 工具设计、安全隔离与权限边界在本项目的落地实践（实践篇）

> **对应理论篇**：[enterprise-agent-tools-and-security-theory.md](./enterprise-agent-tools-and-security-theory.md)

---

## 1. 总体评价：工业级高配的安全防御底座

对照理论篇的三重防线，`ai-agent-platform` 在**权限边界（三级策略 + 服务端强注入 + HITL）**和**Docker 容器沙箱隔离（mTLS + 非 root + 运行前验身）**上已经达到了生产级标杆水准，无需推倒重做。

| 安全与工具维度 | 本项目已实现组件 | 核心源码与实证 |
| :--- | :--- | :--- |
| **错误白名单与瘦身** | `tools/errors.py`<br>`response_format="content_and_artifact"` | [errors.py](../../apps/runtime-service/src/runtime_service/tools/errors.py)：只允许白名单内错误码返回模型，系统策略错误与未知缺陷向外传播；部分模块（如 `_IMAGE_INPUT`）带明确路径/规格修正引导 |
| **服务端强注入权限** | `_inject_thread_access_policy`<br>`require_tool_access` | [service.py](../../apps/platform-api/src/platform_api/modules/runtime_gateway/application/service.py#L835-L855)、[tool_access.py](../../apps/runtime-service/src/runtime_service/runtime/tool_access.py)：从 Thread 元数据裁定 `access_policy` 并强行覆写，非私有所有者强制降级为 `review`；工具白/黑名单联动 HTTP 403 拦截 |
| **三级策略 + HITL** | `interrupts_for_access_policy`<br>`HumanInTheLoopMiddleware` | [access_policy.py](../../apps/runtime-service/src/runtime_service/runtime/access_policy.py)、[dearflow_agent/agent.py](../../apps/runtime-service/src/runtime_service/services/dearflow_agent/agent.py#L143-L160)：支持 `review` / `workspace_write` / `full_access`；只读 MCP 强制 `_read_only_transport` |
| **Docker 铁笼沙箱** | `docker_workspace_args`<br>`Sandbox Engine` + `node_client` | [docker_policy.py](../../apps/runtime-service/src/runtime_service/workspace/docker_policy.py)、[engine.py](../../apps/runtime-service/src/runtime_service/sandbox_node/engine.py)、[node_client.py](../../apps/runtime-service/src/runtime_service/workspace/node_client.py)：mTLS 通信、非 root 强制校验、`--network=none`、`--read-only`、`--cap-drop=ALL`、`--pids-limit=64`、`inspect_facts()` 运行前逐项验身 |
| **路径穿越与 Env 净化** | `is_relative_to(...)`<br>`Engine.environment()` | `workspace/deepagent.py`、`sandbox_node/storage.py` 等普遍使用 `resolved.is_relative_to(...)`；`Engine.environment()` 仅传 `PATH`/`HOME`/`DOCKER_CONFIG` |
| **SSRF 防护** | `public_url` + 固定端点代理 | [research.py](../../apps/runtime-service/src/runtime_service/tools/research.py#L13-L39)：禁非 `http/https`、禁 userinfo、禁 `.localhost/.local/.internal/.lan` 与非 `is_global` IP，实际抓取收敛至 Tavily 端点（`follow_redirects=False`，响应上限 1MB） |

---

## 2. 两大核心实践深度剖析

### 2.1 三级访问策略如何防止前端或模型绕过？
1. **源头强覆写**：`platform-api` 网关在派发请求前执行 `_inject_thread_access_policy`，只采信服务端存储的 Thread 策略（缺省或越权操作人一律强制回退 `"review"`），强行写入 `context["access_policy"]` 与 `configurable["platform_runtime"]["access_policy"]`。
2. **动态翻译 `interrupt_on`**：`runtime-service` 通过 `interrupts_for_access_policy(policy, APPROVALS)` 生成拦截字典：
   - **`review`（默认）**：全量写/执行/外部副作用工具（`write_file`、`edit_file`、`execute`、`generate_image`、`deploy_preview`、知识库/记忆/技能写入等）全部触发 `interrupt` 审批，支持 `approve` / `edit` / `reject`；
   - **`workspace_write`**：仅放行 `WORKSPACE_WRITE_TOOLS`（工作区文件与沙箱命令），其余外发/发布/知识库写操作依然强制 HITL；
   - **`full_access`**：全放行（仅用于无人值守定时任务 `scheduled_tasks`）。

### 2.2 Docker 容器隔离的杀手级设计：`inspect_facts()` 运行前验身
除了启动参数拉满（`--network=none`、`--read-only`、`--cap-drop=ALL`、`--security-opt=no-new-privileges`、`--pids-limit=64`、`--memory=256m`、`--cpus=1`，且 `protected=True` 时主 `/workspace` 只读挂载、仅 `/workspace/work` 可写），[sandbox_node/engine.py](../../apps/runtime-service/src/runtime_service/sandbox_node/engine.py#L171-L226) 在执行命令前还会拉取 `docker inspect` 的实时状态 JSON：
- 逐项核对标签、镜像 ID、`NetworkMode`、`ReadonlyRootfs`、`Privileged`、`CapDrop`、`SecurityOpt`、`Tmpfs`、`Ulimits`、`User`、`Memory`、`PidsLimit`、`NanoCpus`、`Mounts` 白名单及读写权限。
- **只要任意一项与策略不符，直接抛出 `409 sandbox_resource_policy_mismatch` 拒绝执行**。

---

## 3. 运维防呆与按需微调建议

这一块**不需要大规模重构**，日常运维与迭代注意以下 3 点即可：
1. **生产环境禁用 `local` 后端**：确保 `RUNTIME_BACKEND=docker`（[docker_policy.py](../../apps/runtime-service/src/runtime_service/workspace/docker_policy.py#L11-L15) 允许 `"local"` 仅用于本地无 Docker 调试），且 `sandbox_node` 必须以非 root 用户启动。
2. **按需优化 `errors.py` 短码**：当前 `_RESEARCH` / `_FILES` / `_SKILLS` 中部分错误仍为干瘪短码（如 `invalid_read_options`、`invalid_page_range`）。若线上发现模型在某工具上频繁重试失败，按需将对应错误码补充为“原因 + 合法示例”即可。
3. **未来扩展直连 URL 工具时的前提**：当前 `public_url()` 仅检查字面 IP（因实际抓取交由 Tavily 代理）。若未来新增“Runtime 本地直接请求任意用户 URL”的工具，届时必须补充 DNS 解析后的 IP 校验与禁用内网重定向。
