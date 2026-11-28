# 工具契约、参数纠偏与死循环治理指南

当 `ToolCorrectness`、`ArgumentCorrectness`、`tool_constraints` 失败或 `loop_patterns` / `loop_signals > 0` 时，光改主 System Prompt 往往不够，应从工具层与控制层协同优化：

1. **Tool Docstring 精准化（选错工具 / 漏调工具）**：
   - 每个工具描述应明确包含 3 要素：**适用场景（When to use）**、**禁止/替代边界（When NOT to use，指出与相似工具分工）**、**关键参数示例与格式要求**。
2. **Schema 收敛与防呆（`ArgumentCorrectness` 失败）**：
   - 尽量用 `Literal` 枚举、清晰默认值和正则约束替代宽泛 `str`/`dict`；路径参数写清工作区相对或绝对路径约定（如统一 `/workspace/work/...`）。
3. **自愈型错误返回（Tool Error Recovery）**：
   - 工具失败时不要只抛晦涩异常栈或 `"Error"`，而应返回结构化纠偏提示（例如：`"参数 path 必须在 /workspace/work/ 下，当前传入 /tmp/a.csv；请改写路径后重试"`），引导模型一次自愈，避免盲目重复同一错误调用。
4. **工具死循环（`loop_patterns` 连续重复 >= 3 次）断路方案**：
   - **成因常见于**：① 工具输出未做 Head+Tail 截断导致读爆上下文后“失忆重读”；② 工具报错信息缺乏下一步指引；③ 任务完成判定不清晰。
   - **治理动作**：在工具层对长输出加头尾截断与总行数提示；在中间件保留 `ToolLoopDetectionMiddleware` 告警注入；在 Prompt 明确“同一工具相同参数连续失败 2 次后必须换策略或向用户澄清，禁止第 3 次原样重试”。
5. **只推荐真实存在的工具**：给出改动建议前先经 `inspect_case_definition_and_capabilities` 核对目标 Graph 实际开放的工具列表。
