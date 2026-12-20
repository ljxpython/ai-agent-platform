<h1 align="center">Enterprise AI Agent Platform</h1>

<p align="center"><strong>An Enterprise-Grade AI Agent Platform Foundation for Secondary Development · Built on the LangGraph Ecosystem</strong></p>

<p align="center">English | <a href="README.md">中文</a></p>

<p align="center">
  <img src="https://img.shields.io/badge/LangGraph-Runtime%20Core-111827" alt="LangGraph Runtime Core" />
  <img src="https://img.shields.io/badge/GraphHarbor-State%20Persistence-F59E0B" alt="GraphHarbor" />
  <img src="https://img.shields.io/badge/FastAPI-Platform%20API-009688" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Vue-3%20Console-42B883" alt="Vue 3 Console" />
  <img src="https://img.shields.io/badge/EvalRunner-Eval%20Studio-8B5CF6" alt="EvalRunner" />
  <img src="https://img.shields.io/badge/MCP-Tool%20Extension-7C3AED" alt="MCP Tool Extension" />
  <img src="https://img.shields.io/badge/Skills-Agent%20Skills-0F766E" alt="Skills" />
  <img src="https://img.shields.io/badge/Memory-Memory%20Loop-2563EB" alt="Memory" />
  <img src="https://img.shields.io/badge/HITL-Human--in--the--Loop-DC2626" alt="HITL" />
  <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank"><img src="https://img.shields.io/badge/Bilibili-Demo%201080P-00A1D6?logo=bilibili&logoColor=white" alt="Bilibili Demo" /></a>
  <a href="https://youtu.be/alkXoXM7b5Y" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-English%201080P-FF0000?logo=youtube" alt="YouTube Demo (English)" /></a>
  <a href="https://youtu.be/oWyuC0TKWOo" target="_blank"><img src="https://img.shields.io/badge/YouTube%20Demo-Chinese%201080P-FF0000?logo=youtube" alt="YouTube Demo (Chinese)" /></a>
  <a href="https://github.com/ljxpython/ai-agent-platform/releases/latest"><img src="https://img.shields.io/github/v/release/ljxpython/ai-agent-platform" alt="Latest Release" /></a>
</p>

<p align="center">
  <a href="https://ljxpython.github.io/ai-agent-platform-docs/" target="_blank">🌐 Docs & Architecture Portal</a> ·
  <a href="#system-overview">System Overview</a> ·
  <a href="#demo-video">🎬 Demo Video</a> ·
  <a href="#architecture-diagrams">Architecture Diagrams</a> ·
  <a href="#production-resilience">Engineering Resilience</a> ·
  <a href="#agent-ecosystem">Built-in Agents</a> ·
  <a href="#secondary-development">Secondary Development</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="docs/guides/deployment-guide.md">Deployment Guide</a> ·
  <a href="docs/CHANGELOG.md">Changelog</a> ·
  <a href="#acknowledgements">Acknowledgements</a>
</p>

---

## What Problem Does This Project Solve?

Many agent projects stall at the demo stage: auth, business logic, model calls, state storage, and frontend code are all mixed together. Once in real production, teams hit missing permissions, context window blowups on long tasks, infinite tool loops, lost state, and runaway API bills.

This project provides a **foundation you can fork and adapt to build a private enterprise AI Agent platform**. Rather than adding abstractions for their own sake, the architecture answers those production issues directly (see [Knowledge Base](docs/knowledge/README.md) for the full design notes):

- **Keep probabilistic models inside deterministic guardrails**: Not every workflow needs a multi-agent loop. Simple flows use fixed graphs; complex tasks use state-machine loops. Hard limits—budgets, tool call caps, loop detection, and human approval for write actions—are enforced in code, not left to prompts.
- **Separate platform governance from agent execution**: `platform-api` handles auth, multi-tenant isolation, model catalogs, billing, and audits. `runtime-service` handles graph orchestration, tool execution, and state persistence. They communicate over short-lived (60s) Delegation JWTs without sharing credentials.
- **Build resilience into the runtime**: Oversized tool outputs spill to disk, repeated tool errors trip circuit breakers, exhausted budgets trigger a soft wrap-up instead of a crash, and code execution stays inside isolated sandboxes.
- **Use mainstream open-source building blocks**: Built on `LangGraph / LangChain` with patterns adapted from `open-swe`, `deepagents`, and `deer-flow`. Clear extension points (graphs, tools, MCP servers, skills) let teams plug in domain logic quickly.

<a id="system-overview"></a>

## System Overview

The system is split into six core modules:

| Module | Directory | Responsibilities | Core Stack |
|---|---|---|---|
| **Control Plane (`Platform API`)** | `apps/platform-api` | Auth, dual-tier RBAC, project isolation, audit logs, model catalog, PII redaction, AI Gateway budgets, and 60s delegation proxy | FastAPI + SQLAlchemy + PostgreSQL |
| **Console UI (`Platform Web`)** | `apps/platform-web` | Workspace overview, streaming chat, sandbox file/terminal UI, knowledge graph, diagnostics drawer, gateway dashboard, and eval UI | Vue 3 + Vite + Tailwind CSS + Pinia + ECharts |
| **Execution Engine (`Runtime Service`)** | `apps/runtime-service` | LangGraph graph registry, tool & MCP binding, resilience middlewares, checkpoint recovery, and SSE keep-alive streaming | Python 3.13+ + LangGraph + GraphHarbor + Redis |
| **Eval Center (`Eval Studio & Runner`)** | `apps/eval-runner` + Fullstack | Test suite management, multi-graph concurrent runs, Head-to-Head PK, rule & LLM judges (DeepEval), scheduled patrols, and session-to-case export | Python 3.13+ + DeepEval + Cron + Platform API/Web |
| **Knowledge Base (`Knowledge Studio`)** | Cross-service | Document parsing, Canvas force-directed knowledge graph, zero-tunnel Scoped HMAC auth, and read-only search MCP | LightRAG + Canvas 2.0 + PostgreSQL |
| **Observability (`Observability`)** | `deploy/observability` + Fullstack | W3C `traceparent` propagation, MLflow / Langfuse tracing, Loki log drill-down, and Prometheus + Grafana dashboards | MLflow + Langfuse + Loki + Prometheus + Grafana |

---

<a id="demo-video"></a>

## 🎬 Walkthrough & Demo Video (1080P · Bilingual)

This 03:26 walkthrough shows long-horizon task execution (DeepEval architecture survey), Markdown report rendering, the isolated sandbox workspace (file tree, interactive terminal, zip download), built-in Skills, Knowledge Studio, and Token cost tracking:

<p align="center">
  <a href="https://youtu.be/alkXoXM7b5Y" target="_blank" rel="noopener noreferrer">
    <img src="docs/assets/demo-video-cover-en.jpg" alt="Enterprise AI Agent Platform Walkthrough Video" width="100%" />
  </a>
</p>

> 💡 **Playback Guide**: Watch on **Bilibili (Direct stream for China Mainland)** or **YouTube (1080P 60FPS International)**. We recommend middle-clicking or holding `⌘ Command` (Mac) / `Ctrl` (Win) while clicking to open in a new tab ↗.

| Version | Audio & Subtitles | 📺 Bilibili (China Stream) | 🌐 YouTube Stream | 💾 Master Archive (MP4 Download) | External Subtitles (SRT) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 🇺🇸 **English Edition** | Microsoft Azure Neural Voice (Jenny) + Embedded Subtitles | <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank" rel="noopener noreferrer">▶️ Watch on Bilibili (03:26) ↗</a> | <a href="https://youtu.be/alkXoXM7b5Y" target="_blank" rel="noopener noreferrer">▶️ Watch on YouTube (03:26) ↗</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough-en.mp4" target="_blank" rel="noopener noreferrer">⬇️ Download (6.2MB)</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough-en.srt" target="_blank" rel="noopener noreferrer">📄 demo-walkthrough-en.srt</a> |
| 🇨🇳 **Chinese Edition** | Microsoft Azure Neural Voice (Xiaoxiao) + Embedded Subtitles | <a href="https://www.bilibili.com/video/BV1hFW36LEDv/" target="_blank" rel="noopener noreferrer">▶️ Watch on Bilibili (03:26) ↗</a> | <a href="https://youtu.be/oWyuC0TKWOo" target="_blank" rel="noopener noreferrer">▶️ Watch on YouTube (03:26) ↗</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough.mp4" target="_blank" rel="noopener noreferrer">⬇️ Download (6.3MB)</a> | <a href="https://github.com/ljxpython/ai-agent-platform/raw/main/docs/assets/demo-walkthrough.srt" target="_blank" rel="noopener noreferrer">📄 demo-walkthrough.srt</a> |

> 📌 **Note**: "Master Archive" links provide direct downloads for offline viewing. For in-browser streaming, please use Bilibili or YouTube links above.

---

<a id="architecture-diagrams"></a>

## Architecture & Flow Diagrams

### 1. System Architecture Overview

> 🔗 **Interactive View:** [👉 Open Fullscreen Architecture Diagram (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-system-overview.html)

![System Architecture Overview](docs/assets/arch-system-overview.png)

---

### 2. Agent Execution Sequence

> 🔗 **Interactive View:** [👉 Open Fullscreen Sequence Diagram (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/seq-agent-run.html)

![Agent Execution Sequence Diagram](docs/assets/seq-agent-run.png)

---

### 3. Secondary Development Extension Points

> 🔗 **Interactive View:** [👉 Open Fullscreen Extension Points Diagram (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-extension-points.html)

![Secondary Development Extension Points](docs/assets/arch-extension-points.png)

---

### 4. High-Availability K8s Architecture

> 🔗 **Interactive View:** [👉 Open Fullscreen K8s Architecture Diagram (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-high-concurrency-k8s.html)

![High-Availability K8s Architecture](docs/assets/arch-high-concurrency-k8s.png)

- **Layered Scaling & Graceful Drain**: `Platform API` scales on `active_sse_connections`; `Runtime` scales on `in_flight_runs` and queue depth with a 240s graceful shutdown; sandboxes run on dedicated nodes via `Taint / NodeAffinity`.
- **Distributed Rate Limiting**: Redis tracks per-tenant concurrency, upstream TPM/RPM token buckets, cross-pod circuit breakers, and short-TTL read-only tool caches; full sandboxes shed load with HTTP 429.
- **Further Reading**: [High-Concurrency Theory](docs/knowledge/high-concurrency-agent-deployment-theory.md) · [Project Practice](docs/knowledge/high-concurrency-agent-deployment-practice.md) · [Architecture Decision](docs/decisions/20261218-high-concurrency-k8s-deployment-architecture.md)

---

<a id="production-resilience"></a>

## Engineering Resilience & Guardrails

Long-running tasks, code analysis, and deep research often fail from context overflow, infinite loops, runaway costs, or dropped streams. The platform handles these at the runtime and gateway layers (full details in [Knowledge Base](docs/knowledge/README.md)):

### 1. Context & Memory Protection
- **Spill-to-Disk & Head/Tail Truncation**: Large tool outputs (such as repo-wide searches) are written to disk with only a summary and file path kept in context. File reads and shell outputs keep the first and last 50 lines by default.
- **Ephemeral Tool Output Pruning**: Older raw tool outputs are folded in long conversations while keeping `tool_call_id` pairings intact, reducing token growth.
- **KV Cache Prefix Stability**: Static instructions stay in `SystemMessage`. Mutable working memory and turn context are injected right before the latest user message so the prompt prefix stays frozen during tool loops.

### 2. Budgets, Loop Brakes & Cost Control
- **Execution & Loop Limits**: Caps apply to tool calls per run, token budgets, and web search depth (routine research is capped at 3–5 searches and 2–4 full reads). Repeated failures on the same tool trigger `LoopDetection`. When token budget runs out, `exit_behavior="end"` asks the model to summarize progress instead of failing mid-run.
- **AI Gateway Financial Budgets**: Supports daily/weekly/monthly USD budgets at global or project scope, checked before model calls. Exceeded budgets return `429` in both chat endpoints and SSE streams.
- **Thinking Mode Control**: Internal control nodes (routing, planning, structured validation) lock `flash` / `standard` with thinking disabled and JSON output enforced; `pro` / `ultra` thinking is reserved for user-facing reasoning.

### 3. Tool Fault Tolerance & Sandbox Isolation
- **MCP Timeout & Degradation**: External MCP servers load with a 10s timeout and exception isolation—one unreachable server degrades without blocking agent startup.
- **HITL Approval & Idempotency**: Write operations stage into `pending_writes` and pause at `interrupt()` for human approval, then commit using an `idempotency_key` to prevent duplicate writes on retry.
- **Sandbox & Streaming Zip**: Code and file operations stay inside local or Docker sandboxes. Artifact downloads stream directly via `ZIP_STORED` without buffering full archives in memory, avoiding memory spikes on large workspace exports.

### 4. Long-Session Persistence & Async Jobs
- **Incremental Checkpoints**: Uses GraphHarbor (`post50/015`) reverse JSON Patch storage with bounded rollback windows, reducing state storage growth in long multi-turn sessions.
- **Non-Blocking Long Tasks**: Heavy operations such as session-to-eval conversion run via FastAPI `BackgroundTasks` (`202 Accepted`) and push completion cards to the notification center. Frontend replay and Stop handling reconcile intermediate states and restore cancelled drafts cleanly.

<a id="agent-ecosystem"></a>

## Built-in Agent Ecosystem

### 1. Educational Starter: `showcase_demo`
- **Location**: `apps/runtime-service/src/runtime_service/services/demo/showcase_demo/`
- **Capabilities**: Tool calling, HITL approval interrupts, subagents, sandbox workspace, and dynamic MCP.

### 2. Reference Agent: `DeerFlow Agent`
- **Design Reference**: Adapts patterns from `bytedance/deer-flow`, `langchain-ai/deepagents`, and `langchain-ai/open-swe`.
- **Key Capabilities**:
  - **Multi-Mode Execution**: Supports Research, Coding, Planning, and subagent delegation.
  - **Memory Pipeline**: Extracts long-term memories asynchronously in the background, paired with hybrid tokenization, IDF, and MMR retrieval.
  - **Sandbox & PTY Terminal**: Local or Docker sandbox with a live file tree, code preview, streaming zip download, and an audited xterm terminal.

### 3. Built-in Operations Assistant: `Platform Assistant`
- **Location**: `apps/platform-web/src/modules/platform-assistant/` & `apps/platform-api/src/platform_api/services/assistant/`
- **Key Capabilities**:
  - **Cross-Service Troubleshooting**: Built on a single `create_agent` loop for read-only SQL diagnostics, log queries, W3C trace lookups, thread run summaries (`inspect_run_incident`), and MLflow diagnostics.
  - **Contextual Guides**: Retrieves platform usage docs matched to the user's current page.
  - **Drawer UI & Security**: Floating drawer (`580px ⇄ 960px` resizable), auto-attached error context pills, binary approval cards, and `ReasoningCollapse`. Runs without a sandbox under project ACL checks and PII redaction.

> 🔗 **Interactive View:** [👉 Platform Assistant Architecture (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-platform-assistant.html) · [👉 Platform Assistant Workflow (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/workflow-platform-assistant.html)

![Platform Assistant Architecture](docs/assets/arch-platform-assistant.png)

![Platform Assistant Workflow](docs/assets/workflow-platform-assistant.png)

### 4. Evaluation Dual Agents: `Eval Copilot` & `Eval Diagnosis`
- **Location**: `apps/runtime-service/src/runtime_service/services/eval/`
- **Roles**:
  - **Authoring (`eval_copilot`)**: Extracts single-turn, counterfactual, and multi-turn Case v3 testcases from sanitized production chat snapshots, with schema validation and human review before saving.
  - **Diagnosis (`eval_diagnosis`)**: Cleans traces (PII stripping, span waterfalls, loop detection), pulls cross-service logs and MLflow traces, and explains Head-to-Head PK regressions.

> 🔗 **Interactive View:** [👉 Evaluation System Architecture (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-eval-system.html) · [👉 Eval Authoring & Run Workflow (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/workflow-eval-authoring-and-run.html)

![Evaluation System Architecture](docs/assets/arch-eval-system.png)

![Eval Authoring and Run Workflow](docs/assets/workflow-eval-authoring-and-run.png)

### 5. Enterprise Office Reference: `Enterprise Office Assistant` (`enterprise_office_assistant`)
- **Location**: `apps/runtime-service/src/runtime_service/services/enterprise_office/`
- **Key Design**:
  - **Static Graph & Connection Pool**: Compiles a `Typed StateGraph` once via `StaticRunDepsStore` and shares `runtime/http_pool.py` across runs to avoid per-turn graph rebuilding.
  - **L0 / L1 / L2 Hybrid Routing**: L0 rules and local vectors short-circuit simple queries; L1 triage and L2 DAG planning stay on `Flash` (no thinking + `json_object`); thinking mode only turns on for final user responses when configured.
  - **8 Domains + Knowledge Check + HITL**: Covers meetings, email, docs, approvals, data, projects, HR/admin, and knowledge. Policy tasks require LightRAG evidence (`kb_blocked` if missing); writes pause at `interrupt()` and commit with an `idempotency_key`.

> 🔗 **Interactive View:** [👉 Open Enterprise Office Architecture Diagram (HTML)](https://ljxpython.github.io/ai-agent-platform-docs/diagrams/arch-enterprise-office.html)

![Enterprise Office Multi-Agent Architecture](docs/assets/arch-enterprise-office.png)

### 6. Stage 3 Hybrid Orchestration Benchmark: `Enterprise Workflow Hybrid` (`enterprise_workflow_hybrid`)
- **Location**: `apps/runtime-service/src/runtime_service/services/enterprise_workflow_hybrid/`
- **Key Design**:
  - **Static 9-Node Graph & Zero-Trust Root**: Uses statically compiled `STATIC_HYBRID_GRAPH` with `StaticRunDepsStore` (`HYBRID_DEPS_STORE`) to inject per-run dependencies (`HybridRunDeps`), dual-model resilience (`flash_caller` / `pro_caller`), `PiiRedactionConfig`, and `RunBudget`.
  - **Tiered Routing & Kahn Wave DAG**: L0/L1 short-circuits simple paths; L2 validates cycle-free DAGs via Kahn topological waves while exposing only direct tools and 2 high-level Sub-Agent entrypoints (`HybridDomainRegistry`).
  - **Bounded Read-Only Sub-Agents & Protocol Adapter**: Isolates DOA compliance (`compliance_approval`) and multi-version contract audit (`contract_audit`) inside bounded read-only loops (`max_model_calls=20`, `max_tool_calls=24`), submitting structured write proposals for outer allowlist checks and projecting nested step traces via `runtime/custom_graph_protocol.py`.
  - **Outer Critic & Idempotent HITL**: Enforces LightRAG policy grounding (`kb_blocked`), limited clarification replanning (`clarify -> l2_plan`), cross-domain conflict checks, and `interrupt()` approval with `idempotency_key`.

> 🔗 **Interactive Views:** [👉 System Architecture (HTML)](docs/diagrams/arch-enterprise-workflow-hybrid.html) · [👉 End-to-End Business Workflow (HTML)](docs/diagrams/workflow-enterprise-workflow-hybrid.html)

![enterprise_workflow_hybrid System Architecture](docs/assets/arch-enterprise-workflow-hybrid.png)

![enterprise_workflow_hybrid Business Workflow](docs/assets/workflow-enterprise-workflow-hybrid.png)

---

<a id="secondary-development"></a>

## Secondary Development Guide

Follow these four steps to plug in a new business agent (full details in [Agent Development Guide](apps/runtime-service/docs/standards/runtime-agent-development-guide.md)):

### 1. Pick the Right Graph Pattern
- **Single-domain Q&A / tool assistant**: Use `create_agent` (single loop) with `agent.py`, `tools.py`, and `prompts.py` (see `platform_assistant`).
- **Fixed workflow / multi-domain business assistant**: Use a statically compiled `Typed StateGraph` + `StaticRunDepsStore` with `workflow.py`, `router.py`, and `domains/` (see `enterprise_office`).
- **Complex cross-domain audit / Stage 3 hybrid workflow**: Combine outer wave DAG planning with bounded read-only Sub-Agents, write-proposal allowlist validation, outer Critic/HITL gates, and `runtime/custom_graph_protocol.py` for real-time nested step streaming (see `enterprise_workflow_hybrid` and [Custom StateGraph Integration Standard](apps/runtime-service/docs/standards/custom-stategraph-integration.md)).
- **Long-horizon research / sandbox coding**: Use `create_deep_agent` with planning and subagents (see `dearflow_agent`).

### 2. Wire Up Context & Memory
- Keep `SystemMessage` static to preserve LLM KV Cache hits. Inject per-turn working memory, entity context, and rolling summaries right before the latest user message via `inject_turn_context`.
- Long-term memory runs asynchronously in the background; private docs connect via Knowledge Studio's read-only MCP with project-level access checks.
- Never store user tokens or tenant state in cross-request caches (`http_pool.py` or `StaticRunDepsStore`).

### 3. Add Tool Fault Tolerance & Guardrails
- Separate read-only `@tool` functions from write operations. Gate writes with HITL `interrupt()` and commit with an `idempotency_key`.
- Reuse built-in guardrails instead of writing your own: attach budget, loop-detection, and tool-timeout middlewares from `middlewares/presets.py` for loop agents, or call [ResilientModelCaller](apps/runtime-service/src/runtime_service/runtime/model_caller.py) in custom `StateGraph` nodes (includes circuit breaker, retries/fallbacks, PII redaction, and timeouts).
- Control thinking costs via [modes.py](apps/runtime-service/src/runtime_service/runtime/modes.py) (see [Components & Middlewares Guide](apps/runtime-service/docs/standards/runtime-components-and-middlewares.md)).

### 4. Connect Observability & Evaluation
- Once registered under `graphs/` and `runtime/capabilities.py`, requests automatically carry W3C `trace_id` across Loki logs, MLflow/Langfuse traces, Token billing, and Eval Studio multi-graph runs.

### Extension Quick Reference

| Extension Need | Target Path | Notes |
|---|---|---|
| **New Business Agent** | `apps/runtime-service/src/runtime_service/services/` & `graphs/` | Register in `graphs/` and `runtime/capabilities.py`; prefer `StaticRunDepsStore` for static graphs |
| **Guardrails & Shared Runtime** | `apps/runtime-service/src/runtime_service/middlewares/` & `runtime/` | Reuse `presets.py`, `ResilientModelCaller`, `http_pool.py`, `working_memory.py`, `modes.py` |
| **Custom Tools** | `apps/runtime-service/src/runtime_service/tools/` or `domains/` | Mark read vs. write boundaries; protect writes with HITL + idempotency keys |
| **External / Knowledge MCP** | Runtime config & `tools/mcp.py` | Supports HTTP/SSE/Stdio MCP; prefer lazy loading |
| **Control Plane APIs** | `apps/platform-api/src/platform_api/` | Follow `apps/platform-api/docs/handbook/` |
| **Console UI** | `apps/platform-web/src/modules/` | Follow `control-plane-page-standard.md` |

---

<a id="quick-start"></a>

## Quick Start

### Prerequisites

- **Python**: `>=3.13` (per-service isolation, `uv` recommended)
- **Node.js**: `>=20.17.0 <23` / `pnpm 10.5.1`
- **PostgreSQL**: `14+`
- **Redis**: `6.0+`

```bash
# 1. Activate runtime virtual environment
source "apps/runtime-service/.venv/bin/activate"

# 2. Run system doctor
bash "scripts/local-stack.sh" doctor

# 3. Start full stack
bash "scripts/local-stack.sh" start

# 4. Status check
bash "scripts/local-stack.sh" status

# 5. Stop
bash "scripts/local-stack.sh" stop
```

---

## Documentation by Goal

- 🚀 **Run the stack locally**: [Local Dev](docs/guides/local-dev.md) · [Deployment Guide](docs/guides/deployment-guide.md) · [Env Matrix](docs/guides/env-matrix.md) · [Worktree Isolation](docs/standards/worktree-development.md)
- 🧠 **Agent architecture & engineering design**: [Knowledge Base (25 articles)](docs/knowledge/README.md) · [Architecture Index](docs/architecture/README.md) · [Cross-Service Standards](docs/standards/README.md)
- 🛠️ **Secondary development**: [AGENTS.md](AGENTS.md) · [Runtime Agent Dev Guide](apps/runtime-service/docs/standards/runtime-agent-development-guide.md) · [Components & Middlewares](apps/runtime-service/docs/standards/runtime-components-and-middlewares.md) · [Platform API Handbook](apps/platform-api/docs/handbook/development-playbook.md) · [Platform Web Playbook](apps/platform-web/docs/frontend-development-playbook.md)
- 📋 **Project status & changes**: [FEATURES.md](docs/FEATURES.md) · [CONTEXT.md](docs/CONTEXT.md) · [CHANGELOG.md](docs/CHANGELOG.md)
- 🐳 **Containers & operations**: [deploy/README.md](deploy/README.md) · [Container Update Runbook](docs/runbooks/container-update-runbook.md)

---

## Current Status & Engineering Baseline

As of `2026-12-19` (see [CONTEXT.md](docs/CONTEXT.md) and [FEATURES.md](docs/FEATURES.md)):

- **Production Environment**: Core fullstack (`platform-web`, `platform-api`, `runtime-api`, `runtime-worker`, EvalFlow/MLflow, Loki/Prometheus/Grafana) is running in our internal deployment environment. Deployed capabilities include GraphHarbor `post50/015` incremental state storage, AI Gateway dashboard, Knowledge Studio, Eval Arena, Eval Diagnosis, and Platform Assistant core flows.
- **Recently landed on `main` (verified locally, not yet deployed to production)**:
  - `enterprise_office_assistant`: 8 business domains, statically compiled `STATIC_OFFICE_GRAPH`, lazy MCP loading, and 120s metadata cache.
  - `runtime/modes.py`: Unified thinking-mode toggle across model families (`flash` / `standard` disable thinking; `pro` / `ultra` enable on demand).
  - Ongoing items (`eval_copilot` guardrails, `eval-runner` edge fixes, and remaining gateway budget checks) are tracked in their respective `tasks.md`.
- **Quality Gates**:
  - Python services: `ruff` formatting/linting and `pytest` unit/contract suites.
  - Frontend (`platform-web`): `vue-tsc`, `eslint`, and `vitest`.
  - Docs: `python3 scripts/check_docs.py` for relative path and link checks.

<a id="acknowledgements"></a>

## Acknowledgements & Technical Core

### Core Inspirations & Architectural Pillars
- [open-swe](https://github.com/langchain-ai/open-swe): Core inspiration for sandbox workspaces, PTY terminal sessions, and production developer agent UX.
- [deepagents](https://github.com/langchain-ai/deepagents): Key reference for complex task decomposition, subagent orchestration, and execution trace persistence.
- [deer-flow](https://github.com/bytedance/deer-flow): Fundamental architecture reference for end-to-end streaming agent execution, memory loop governance, and engineering delivery.

### Ecosystem Foundation & References
- [LangGraph / LangChain](https://docs.langchain.com/langgraph)
- [FastAPI](https://fastapi.tiangolo.com/)
- [FastMCP](https://gofastmcp.com/)
- [Wei-Shaw/sub2api](https://github.com/Wei-Shaw/sub2api/tree/main)
- [HKUDS/LightRAG](https://github.com/HKUDS/LightRAG)

---

## License & Attribution

```text
Based on Enterprise AI Agent Platform:
https://github.com/ljxpython/ai-agent-platform
```
