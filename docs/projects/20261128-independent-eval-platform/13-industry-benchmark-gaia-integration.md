# 专题 13：业界基准评测集（GAIA）接入方案与 SWE-bench 评估边界

> 所属项目：[独立评测中台迁移与平台原生化改造方案](README.md)｜状态：**已完成（done：Task 13.1–13.3 全部完成，双端单测、前端构建及真实 `/browser` 全链路端到端验收 3/3 全绿通过，未部署生产）**
> 基准来源：GAIA (`gaia-benchmark/GAIA` + `gaia-benchmark/leaderboard/scorer.py`)；SWE-bench (`swe-bench/SWE-bench`)

---

## 1. 业务背景与要解决的问题

当前评测中台已完成内部题目沉淀、动态仿真、L1/L2/L3 裁决与 AI 诊断闭环，但现有题库以内部业务构造题为主，研发与产品团队缺少**业界公认的客观外部标尺**来横向检验平台智能体（尤其是 `dearflow_agent`）在复杂工具调用、沙箱代码计算与文档/多模态解析上的真实水平。

期望的端到端业务流程如下：
1. **按能力分批筛选并导入外部基准**：管理员通过离线导入脚本从 Hugging Face 拉取 GAIA Validation 公开题集，按平台当前已具备的工具能力分批筛选（一期聚焦离线纯推理、Python 沙箱计算与本地 PDF/Excel/CSV/图片附件题，暂不接入联网检索与音频题），将其转换为平台标准 `Case` v3 格式并冻结发布为 `benchmark` 评测集。
2. **复用现成工作台开考与取证**：研发在评测工作台选择 `dearflow_agent` 与目标隔离项目开考，系统自动将题目要求的文本或二进制附件（`base64:` 解码后）注入目标线程工作区，通过 SSE 流式探针记录 TTFT、Token 费用与 MLflow Trace。
3. **零模型成本客观判分与归因**：评测引擎使用 GAIA 官方 `question_scorer` 归一化匹配算法作为 **L1 硬规则** 给出客观 Pass/Fail，对失败用例可直接呼出诊断专家（`eval_diagnosis`）分析原因。

---

## 2. 两大业界基准评测方向与接入可行性评估

### 2.1 GAIA（General AI Assistants）—— 本期优先接入

| 维度 | 说明 |
|---|---|
| **评测方向** | 通用 AI 助手使用真实工具解决复杂现实问题的能力：多跳联网检索、沙箱代码计算（Python）、文件与多模态解析（PDF/Excel/图片/音频）、长链路多步规划。 |
| **难度分级** | Level 1（1~5 步、单工具）、Level 2（5~10 步、多工具协同）、Level 3（10+ 步、复杂自主规划与试错）。 |
| **判分机制** | 每题仅有唯一客观确定性答案（数字、简短字符串或逗号/分号列表），通过 `FINAL ANSWER: <答案>` 约定格式抽取后做归一化精确匹配（[leaderboard `scorer.py`](https://huggingface.co/spaces/gaia-benchmark/leaderboard/blob/main/scorer.py)），**0 裁判模型成本**。 |
| **与本平台契合度** | **高**：`dearflow_agent` 已具备 `execute`（沙箱执行）、`parse_document` 及多模态识图能力；L1 确定性规则、SSE TTFT、Token 计费、MLflow Trace 与诊断专家可完全复用。 |

### 2.2 SWE-bench（Software Engineering Benchmark）—— 本期暂缓重度集成

| 维度 | 说明 |
|---|---|
| **评测方向** | 软件工程智能体在真实大型开源代码库（12 个 Python 仓库）中定位跨文件缺陷、修改多处代码生成 `git diff` Patch 并通过原有单测与回归测试的能力。 |
| **运行依赖** | 每题依赖独立的 Docker 镜像（预装特定 commit 仓库与历史依赖），官方要求 **`x86_64` 架构、120 GB+ 可用磁盘、16 GB RAM、8 核 CPU**；M 系列 Mac 为实验性支持。 |
| **与本平台冲突点** | `runtime-service` 沙箱节点（`sandbox_node/config.py` 与 `workspace/docker_policy.py`）当前通过 `SANDBOX_ALLOWED_IMAGES` 白名单限定镜像（默认 `runtime-agent-workspace:p5,python:3.13-slim`），且强制 `--pull=never`、`--network=none`、`--read-only`、`--memory=256m`、`--cpus=1`、`--pids-limit=64`、`max_active <= 2`，无法直接拉起多 GB 级 SWE-bench 评测容器。 |
| **后续可行姿势（如确需评测）** | 采用“平台推理产 Patch + 外部 Docker/Modal 沙箱验 Patch”解耦模式，不在 `eval-runner` 或 `sshmy1` 内直接调度评测容器。 |

---

## 3. GAIA 分批接入策略与 Case v3 规则适配

### 3.1 分批筛选原则（按平台当前真实能力边界）

GAIA 每道题在元数据中均标注了所需工具（`Annotator Metadata.Tools`）与附件文件名（`file_name`），据此分三批接入：

| 批次 | 纳入范围 | 排除范围 | 对应平台能力 |
|---|---|---|---|
| **第一批（本期落地）** | 1. 离线逻辑/数学/编码计算题；<br>2. 带本地文档/表格/代码/图片附件（`.txt`/`.csv`/`.json`/`.py`/`.pdf`/`.docx`/`.xlsx`/`.png`/`.jpg`）的解析与计算题 | 1. 明确依赖公网搜索/浏览器访问网页的题目；<br>2. 音频（`.mp3`/`.wav`）等无工具模态 | `workspace`（沙箱执行与文件读写）、`parse_document`、`images` |
| **第二批（后续按需）** | 依赖公网搜索、网页抓取、GitHub/arXiv 检索的题目 | 音频等缺失模态 | 需目标环境启用 `TAVILY_API_KEY`（`research` 能力） |
| **第三批（远期）** | 音频、视频等其余模态题目 | — | 需平台先补齐语音转录/多模态工具 |

### 3.2 GAIA → 平台 `Case` v3 Schema 映射（零表结构变更）

GAIA 单题可直接映射为平台现有 `Case` v3 契约，无需修改 PG 数据库表结构：

| 平台 `Case` 字段 | GAIA 映射规则 | 说明 |
|---|---|---|
| `case_key` | `gaia-val-{task_id}` | 唯一标识，保留 Level 信息在描述或前缀中 |
| `split` | `"dev"` | 使用公开 Validation 集（Test 集无公开真值） |
| `schema_version` | `"3"` | 对齐现行 v3 契约 |
| `required_capabilities` | 无附件纯推理可为空；带文件/代码计算标 `["workspace"]`；带图片标 `["workspace", "images"]` | 由 Readiness Guard 自动拦截无对应能力的 Graph |
| `fixture` | `{file_name: "base64:<内容>"}`（无附件时为 `{}`） | 二进制附件经 `base64:` 前缀无损注入线程工作区 |
| `turns` | 单轮 `[{"role": "user", "content": "<Question>\n\n<GAIA格式约束>"}]` | **格式提示词建议直接拼在题干尾部**（见 3.3） |
| `metrics` | `[{"name": "gaia_exact_match", "threshold": 1.0, "hard_gate": true, "params": {"ground_truth": "<Final answer>"}}]` | 若题目含 `fixture`，按平台既有规则追加 `protected_unchanged` |

### 3.3 已确认卡点与设计决策

1. **二进制 Fixture 注入（已确认改造）**：扩展 `platform-api` `internal_thread_setup`，识别 `base64:` 前缀后解码为原始 `bytes` 调用 `gateway.upload_thread_file`，并避免将二进制内容当作 UTF-8 文本写入 `initial_artifacts`。
2. **格式提示词位置（已确认）**：GAIA 官方要求回答末尾包含 `FINAL ANSWER: <答案>`。由导入脚本将该约束**直接拼接在每道题 `turns[0].content` 尾部**，理由如下：
   - 无需改动 `eval-runner` 执行协议或数据库字段（符合 KISS）；
   - 题面透明可查，不同模型/Graph 打擂时收到完全一致的格式约束；
   - 不污染 `dearflow_agent` 的全局 System Prompt，不影响内部业务评测。
3. **数据集获取方式与前置准备**：`gaia-benchmark/GAIA` 托管在 Hugging Face 上，属于 `gated: auto` 数据集（需在 HF 页面登录并点击同意协议）。本地运行一次性转换脚本拉取 parquet 与附件时，通过环境变量 `HF_TOKEN` 传入只读 Access Token；仅用于离线下载题目，严禁写入仓库源码或生产配置。

---

## 4. 规划任务清单（待确认后启动）

### Task 13.1：在 `eval-runner` 实现 GAIA L1 官方归一化匹配算子

让评测引擎能够以零模型成本、与官方榜单一致的规则对 GAIA 答案进行精确判分。

**状态：** 已完成（done，`test_gaia_exact_match_l1_rule` 及 `eval-runner` 全套 21 passed）。
**完成标准：** 在 `apps/eval-runner/src/eval_runner/scorers/rules.py` 新增 `gaia_exact_match` L1 算子，从 `MetricSpec.params["ground_truth"]` 读取标准答案，完整覆盖 `FINAL ANSWER:` 抽取、数字归一化（去 `$`/`%`/`,`）、列表逐项匹配、字符串去空格/标点/小写匹配，单元测试与官方 `scorer.py` 行为一致。
**涉及位置：** `apps/eval-runner/src/eval_runner/scorers/rules.py`、`apps/eval-runner/tests/test_eval_runner.py`。

- [x] 实现 `gaia_exact_match` L1 算子及 `FINAL ANSWER:` 抽取逻辑（支持自定义前缀配置与容错）。
- [x] 补充数字、逗号/分号列表、大小写标点、缺失前缀等边界单测。

### Task 13.2：支持 `base64:` 二进制 Fixture 注入、多类型路由与前端批量导入对齐

解决 `internal_thread_setup` 仅支持 UTF-8 文本、`.py` MIME 被拒绝、图片附件未走图片上传接口，以及前端批量导入弹窗字段缺失的问题。

**状态：** 已完成（done，`test_fixture_binary_decode_and_content_type` 及 `test_evaluation_studio.py` 5 passed；`platform-web` `vue-tsc` + `vite build` + 6 passed；`/browser` 实测 `.xlsx` 二进制与 `.py` 源码无损注入工作区并完成计算）。
**完成标准：** `platform-api` `/api/evaluation/internal/thread-setup` 支持 `base64:` 前缀附件解码为原始字节上传至线程工作区（文档走 `upload_thread_file`、图片走 `upload_thread_image`、源码文本映射为 `text/plain`），不将二进制写入 `initial_artifacts` 文本字典；前端支持本地 `.json`/`.jsonl` 文件选择并对齐 `CaseUpsert` 契约。
**涉及位置：** `apps/platform-api/src/platform_api/modules/evaluation/studio_router.py`、`apps/platform-api/tests/test_evaluation_studio.py`、`apps/platform-web/src/modules/evaluation/components/DatasetPanoramaPanel.vue`、`apps/platform-web/src/services/evaluation/studio.ts`。

- [x] 扩展 `internal_thread_setup` 支持 `base64:` 二进制解码并跳过非文本 `initial_artifacts` 文本化；补齐 `.py` 映射 `text/plain` 与 `.png`/`.jpg`/`.webp` 路由至 `upload_thread_image`。
- [x] 补齐前端 `DatasetPanoramaPanel.vue` 本地文件选择、`items` JSON 解析与 `required_capabilities`/`metadata.fixture` 透传。
- [x] 补充后端解码与 MIME 单测，完成前端类型检查与构建验证。

### Task 13.3：编写 GAIA Validation 分批筛选与转换导入脚本并完成端到端验收

让管理员能一键将 Hugging Face GAIA Validation 数据集按“第一批离线+本地文件”白名单过滤并导入平台评测集，并在工作台完成闭环验收。

**状态：** 已完成（done，`gaia_import.py` 与 `eval-runner import-gaia` CLI 单测通过，真实筛选导出 Batch 1 共 38 题，且通过 `/browser` 完成 3 题代表集导入、冻结、开考、重跑全绿验收）。
**完成标准：** 提供离线转换脚本（第一批排除联网检索与音频等无工具题型，保留纯文本计算与本地附件题），生成对齐 `CaseUpsert`（能力枚举 `workspace_files`）的 JSON；在隔离项目抽样试跑代表题并核对 L1 判分、附件解析与白盒取证。
**涉及位置：** `apps/eval-runner/src/eval_runner/domain/gaia_import.py`、`apps/eval-runner/src/eval_runner/cli.py`、`apps/eval-runner/tests/test_eval_runner.py`。

- [x] 实现 GAIA Validation 数据集解析、工具/模态分批过滤与 `CaseUpsert` 转换导入脚本（实测 165 题分类：`batch1_offline_local=38`、`batch2_web_research=119`、`batch3_unsupported_media=8`）。
- [x] 使用 `/browser` 在本地全栈环境完成 3 题代表集（纯文本、`.xlsx` 二进制、`.py` 源码）全链路端到端验收并留存关键截图。

---

## 5. 阶段验证与端到端验收记录

### 2026-11-29 · 单元测试与前端构建
- `eval-runner`：`apps/eval-runner/.venv/bin/pytest apps/eval-runner/tests/test_eval_runner.py -q` → `21 passed`
- `platform-api`：`apps/platform-api/.venv/bin/pytest apps/platform-api/tests/test_evaluation_studio.py -q` → `5 passed`
- `platform-web`：`pnpm --dir apps/platform-web run build`（`vue-tsc --noEmit && vite build`）及 `vitest run src/modules/evaluation/EvaluationStudioPage.spec.ts` → `6 passed`
- 文档校验：`python3 scripts/check_docs.py` → `Documentation checks passed.`

### 2026-11-29 · `/browser` 真实全栈端到端验收与问题闭环（会话 `c8886d0a-eb6b-436d-9b73-c6d1609ef672`）
- **环境**：本地全栈（`127.0.0.1:3000`、`127.0.0.1:2142`、`127.0.0.1:8123`、`eval-runner`）；被测 Graph `dearflow_agent`，推理/裁判模型 `[chickener] Chickener DeepSeek (deepseek-v4.1-flash)`。
- **发现与修复闭环**：
  1. **Readiness 能力名对齐修复**：初版导入 3 题库（`v1`）在开考弹窗因 `required_capabilities: ["workspace"]` 与 `targets.py` 合法能力名 `workspace_files` 不一致被拦截；修正 `gaia_import.py` 为 `workspace_files` 后新建 `GAIA_Batch1_3题验收集_v2`（`v1`，`a3863ae0`），Readiness 绿灯通过。
  2. **`.py` 源码附件 MIME 拦截修复**：首轮开考 `#9e7a2162` 中纯文本题（`gaia-val-2d83110e...`，`FINAL ANSWER: right`）与二进制 `.xlsx` 题（`gaia-val-7bd855d8...`，`/workspace/uploads/196b64ea...xlsx`，`FINAL ANSWER: 89706.00`）均一次通过，但 `.py` 题因 macOS 猜测 MIME 为 `text/x-python` 被 `upload_thread_file` 415 拒绝导致占位符未替换。修复 `_fixture_content_type` 将非白名单文本源码统一映射为 `text/plain`（同时将 `.png`/`.jpg`/`.webp` 分流至 `gateway.upload_thread_image`），重启 `platform-api` 后直接在打擂大厅点击「仅重跑失败题」复验。
- **最终复验结果（`#9e7a2162`）**：
  - 批次终态 `completed`，**综合得分 `100%`**，**TSR / Pass@1 `100%`（`3/3` 通过）**，L1 规则通过率 `100%`，`0 错 / 0 故障`，死循环率 `0%`。
  - `.py` 用例重跑后成功注入 `/workspace/uploads/2f0d982c...txt`，Agent 调用 `read_file` 解析并输出 `FINAL ANSWER: 0`，`gaia_exact_match` 与 `protected_unchanged` 均 `PASS (1)`。
  - 全程浏览器 `Console errors = 0`，最终轮次 `status >= 400` 失败请求数为 `0`，留存 5 张关键步骤截图。
- **未覆盖边界**：本次 `/browser` 验收采用 Batch 1 中 3 道典型代表题（纯文本、`.xlsx`、`.py`），其余 35 道 Batch 1 题目（含 `.pdf`/`.docx`/`.png` 实景运行）尚未经 `/browser` 逐一开考验收，亦未部署生产。

### 2026-11-29 · 38 题全量试跑归因与白盒可视化/审批上限增强
- **38 题试跑复盘（批次 `#040c171a`）**：38 题中 28 题通过（TSR `73.68%`，综合分 `82.89%`，20 题附件保护 `100%` 通过），10 道未通过题归因为三类：1）4 题复杂看图/PDF 脚本题因连续触发 7 次以上 `execute` 工具审批中断，撞上 `worker.py` 原 `interrupt_loops < 6` 限制被记为 `runtime_error`；2）3 题 `.png` 识图题存在像素/手写细节漏读（`fail`）；3）3 题存在推理失误或格式模板冲突（`fail`）。
- **已落地修复与增强**：
  1. 将 `apps/eval-runner/src/eval_runner/worker.py` 的单轮工具审批恢复上限从 `6` 放宽至 `20`。
  2. 在 `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py` 的 `get_run_detail` 为每个 `run_case` 附加 `case_snapshot`（含单轮/多轮/仿真模式、题干摘要、完整 `turns`、`expected_answer`、指标 `metrics` 与附件预览/下载数据）。
  3. 前端新增共用组件 `FixturePreviewList.vue` 并集成至 `CaseEditorPanel.vue`、`CaseAdvancedDrawer.vue` 与 `RunEvidenceDetail.vue`：支持 `.png`/`.jpg` 缩略图与大图预览、文本源码展开/下载、文档一键下载，同时在打擂大厅直接展示题目摘要、标准答案、判定指标及 `fail`（业务未达标）与 `runtime_error`（执行中断）的明确区分提示。
- **验证结果**：`eval-runner` `21 passed`、`platform-api` `6 passed`、`platform-web` `vue-tsc` + `vite build` + `14 passed`（3 套件），`platform-api` 与 `eval-runner` 已重启就绪。

### 2026-11-29 · TTFT 首帧延迟分层统计（Thinking / Tool Call / 正文对比）
- **改动说明**：在 `apps/eval-runner/src/eval_runner/targets/sse_probe.py`（`SseProbeResult`）、`contracts.py`、`worker.py`、`concurrent_runner.py` 与 `metrics_summary.py` 新增 `first_token_ms`（模型最早有效首帧：思考/工具/正文取最小）、`first_thinking_ms`（首次思考/Reasoning 帧）及 `first_tool_call_ms`（首次工具调用帧）采集与 P50/P95 汇总，保留原 `ttft_ms`（首个正文到达时间）向后兼容；并在前端 `RunEvidenceDetail.vue` 批次卡片 hint、单题行与白盒详情中并排展示延迟分层对比。
- **验证结果**：`eval-runner` `22 passed`、`platform-web` `vue-tsc` + `vite build` + `14 passed`（3 套件），`eval-runner` 已重启就绪（本地未另行触发新跑批）。

### 2026-11-29 · 局部重跑汇总清零与僵尸 `running` 恢复修复
- **根因定位**：`worker.py` 在断点续跑/局部重跑收口时直接将局部 `out["summary"]` 覆盖写入 `eval_runs.summary_metrics_json`，且未恢复异常中断残留的 `status='running'` 用例，导致 `#040c171a` 二次触发 0 题时覆盖清零了已有 28 题成绩（显示 `TSR=0%`、`TTFT=-`）。
- **修复内容**：
  1. `apps/eval-runner/src/eval_runner/worker.py`：领取 `queued` 批次时自动将残留 `running` 用例复位为 `pending`；收口时从数据库查询该批次全部 `eval_run_cases` 重新调用 `summarize_run_cases` 与 `evaluate_gate` 聚合全批指标。
  2. `apps/platform-api/src/platform_api/modules/evaluation/studio_service.py`：`resume` 控制动作同步恢复残留 `running` 用例。
  3. `apps/platform-web/src/modules/evaluation/components/RunEvidenceDetail.vue`：将单题卡片上的 `🔬 深挖 Trace 诊断` 文案优化为更直观的 `🔬 AI 诊断此题`。
- **验证结果**：`eval-runner` `23 passed`（含新增 `test_worker_retry_or_resume_aggregates_full_run_cases_and_recovers_running`）、`platform-api` `6 passed`、`platform-web` `vue-tsc` + `vite build` + `14 passed`（3 套件）；`platform-api` 与 `eval-runner` 已重启，并已通过 `/browser`（会话 `3251c7ca-61ee-49c3-ac07-50b5ce96f20f`）完成 `#040c171a` 真实收口复验：
  - `#040c171a` 已 `38/38` 全量收口（`29` 通过 / `9` 未通过或异常，`TSR 76%`、综合分 `84%`、`TTFT P50 15407 ms` / `P95 98304 ms`、`模型首Token P50 17464 ms`、`7 错 / 2 故障`、`死循环率 0%`）；原卡在审批上限的 PDF 用例 `gaia-val-e9a2c537...` 重跑后直接通过（`100%`，`模型首Token=18115 ms | 首次思考=28489 ms | 首次工具=18115 ms | 首个正文=18115 ms`）。
  - `.png` 识图题白盒详情与考题表格 `📎 1 附件` 弹窗缩略图、放大预览、下载及 `🔬 AI 诊断此题` 抽屉交互正常，`Console errors = 0`、失败 HTTP 请求数为 `0`；随后已同步修复单题诊断手动提问未自动携带 `case_key` 与 `baseline_run_id` 上下文的问题（`EvaluationExpertDrawer.vue` + `useEvalExpertChat.ts`，切换单题同步隔离会话，并补充单测通过）。
