# 决策记录：出题专家（eval_copilot）暂缓支持 .docx / .pptx / .xlsx 参考资料解析

- **日期**：2026-12-22
- **状态**：已暂缓（deferred）
- **范围**：`runtime-service`（`eval_copilot` / `documents`）、`platform-web`（`EvaluationExpertDrawer.vue`）

## 背景与问题

在梳理出题专家参考资料上传与解析能力时，核对三端实现发现以下现状：

1. **`.docx` 与 `.pptx`**：底层上传白名单 `apps/runtime-service/src/runtime_service/workspace/file_refs.py` 已允许这两个格式，且 `apps/runtime-service/src/runtime_service/tools/documents.py` 的 `aparse_document` 支持解析，但强制要求传入 `execution_image` 并在隔离沙箱中读取；而 `apps/runtime-service/src/runtime_service/services/eval_copilot/tools.py` 调用 `build_document_tools(workspace_root)` 时未传入 `execution_image`，实际调用会返回 `office_reader_unavailable`。
2. **`.xlsx` 与 `.xls`**：上传白名单允许，但 `apps/runtime-service/src/runtime_service/tools/documents.py` 当前不直接解析正文，仅返回 `use_data_analysis_skill_in_sandbox` 警告提示。
3. **文本/代码/配置/日志类格式**：已同步补齐 `.py`、`.yaml`、`.yml`、`.ts`、`.tsx`、`.jsx`、`.vue`、`.sql`、`.sh`、`.xml`、`.toml`、`.ini`、`.log`、`.jsonl`，并对齐前端已有支持的 `.js`、`.html`、`.css`、`.zip`。

## 决策

本次先完成文本、代码、配置、日志及 `.pdf` / `.zip` 资料的上传与只读解析闭环；**暂缓**在 `eval_copilot` 中直接支持 `.docx` / `.pptx` / `.xlsx`（含 `.xls`）正文解析，不在本次改动中引入沙箱执行镜像耦合或新的 Office 解析依赖。

## 风险与当前提示

- 前端 `apps/platform-web/src/modules/evaluation/components/EvaluationExpertDrawer.vue` 的 `accept` 目前保留了既有 `.docx` 选项，用户上传 `.docx` 后，`eval_copilot` 调 `read_material_file` 仍会收到 `office_reader_unavailable` 错误。
- 若需临时使用 Office 文件内容作为出题素材，当前可导出为 `.pdf` / `.md` / `.csv` / `.txt` 后上传。

## 后续推进方案（待需要时启动）

1. **`.docx` / `.pptx`**：评估两条路径——
   - 方案 A：给 `eval_copilot` 的 `build_document_tools(workspace_root, execution_image=...)` 接入受控只读沙箱镜像，复用现有 `document_reader`。
   - 方案 B：对轻量纯文本提取使用受限大小的只读库（需评估内存与安全边界，禁止宏与外部引用）。
2. **`.xlsx` / `.xls`**：设计确定性只读摘要提取（Sheet 列表、表头、前 N 行预览），避免在控制面进程内直接加载大型工作簿。
3. 完成方案后同步清理前端 `accept` 与提示文案，并补齐端到端上传及解析回归测试。
