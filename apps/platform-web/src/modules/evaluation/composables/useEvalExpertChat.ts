import { getCurrentScope, onScopeDispose, ref, type Ref } from "vue";
import {
  cancelExpertTurn,
  controlRun,
  createExpertThread,
  deleteExpertThread,
  getExpertThreadState,
  getRunDetail,
  joinExpertRunStream,
  listExpertThreads,
  respondExpertInterrupt,
  streamExpertTurn,
  uploadExpertMaterial,
  type CaseUpsertPayload,
  type ExpertInterruptRequest,
  type ExpertThreadItem,
} from "@/services/evaluation/studio";
import { resolvePlatformHttpErrorMessage } from "@/utils/http-error";

export interface OptimizationActionItem {
  area?: string;
  change?: string;
  diff?: string;
}

export interface OptimizationPlanCard {
  title: string;
  root_cause_layer: string;
  summary: string;
  action_items: OptimizationActionItem[];
  tradeoffs: string[];
  verification_focus?: string;
}

export interface ExpertMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning?: string;
  toolCalls?: string[];
  toolProgress?: string;
  attachments?: string[];
  candidates?: CaseUpsertPayload[];
  optimizationPlan?: OptimizationPlanCard | null;
}

function normalizeOptimizationItem(raw: unknown): OptimizationActionItem {
  if (!raw || typeof raw !== "object") {
    return { area: "agent", change: String(raw ?? "") };
  }
  const obj = raw as Record<string, unknown>;
  const area = String(
    obj.area ??
      obj.category ??
      obj.module ??
      obj.owner ??
      obj.priority ??
      obj["归属"] ??
      obj["模块"] ??
      obj["优先级"] ??
      "agent",
  ).trim();
  const change = String(
    obj.change ??
      obj.action ??
      obj.description ??
      obj.summary ??
      obj.title ??
      obj.proposal ??
      obj["动作"] ??
      obj["改法"] ??
      obj["修改建议"] ??
      obj["方案"] ??
      obj["描述"] ??
      "",
  ).trim();
  const diff = String(
    obj.diff ??
      obj.example ??
      obj.code ??
      obj.before_after ??
      obj["示例"] ??
      "",
  ).trim();
  if (change) {
    return { area, change, ...(diff ? { diff } : {}) };
  }
  const fallback = Object.entries(obj)
    .filter(
      ([k, v]) =>
        !["area", "diff"].includes(k) && v != null && String(v).trim() !== "",
    )
    .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)
    .join(" · ");
  return {
    area,
    change: fallback || JSON.stringify(obj),
    ...(diff ? { diff } : {}),
  };
}

function extractJsonCandidates(markdown: string): string[] {
  const candidates: string[] = [];
  const starts: number[] = [];
  const fenceOpenRe = /```(?:json)?\s*([[{])/gi;
  let match: RegExpExecArray | null;
  while ((match = fenceOpenRe.exec(markdown)) !== null) {
    starts.push(match.index + match[0].length - 1);
  }
  const rawObjectRe = /\{\s*"(?:optimization_plan|case_key|cases|case)"\s*:/g;
  while ((match = rawObjectRe.exec(markdown)) !== null) {
    if (!starts.includes(match.index)) {
      starts.push(match.index);
    }
  }
  starts.sort((a, b) => a - b);

  for (const start of starts) {
    const openChar = markdown[start];
    const closeChar = openChar === "[" ? "]" : "}";
    let depth = 0;
    let inString = false;
    let escaped = false;
    for (let i = start; i < markdown.length; i += 1) {
      const ch = markdown[i];
      if (inString) {
        if (escaped) {
          escaped = false;
        } else if (ch === "\\") {
          escaped = true;
        } else if (ch === '"') {
          inString = false;
        }
        continue;
      }
      if (ch === '"') {
        inString = true;
      } else if (ch === openChar) {
        depth += 1;
      } else if (ch === closeChar) {
        depth -= 1;
        if (depth === 0) {
          candidates.push(markdown.slice(start, i + 1));
          break;
        }
      }
    }
  }
  return candidates;
}

export function parseOptimizationPlans(
  markdown: string,
): OptimizationPlanCard | null {
  const blocks = extractJsonCandidates(markdown);
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    try {
      const raw = JSON.parse(blocks[i].trim());
      const plan =
        raw && typeof raw === "object" && raw.optimization_plan
          ? raw.optimization_plan
          : raw;
      const rawItems =
        plan && typeof plan === "object"
          ? (plan.action_items ??
            plan.actions ??
            plan.items ??
            plan.steps ??
            [])
          : null;
      if (
        plan &&
        typeof plan === "object" &&
        typeof plan.title === "string" &&
        Array.isArray(rawItems)
      ) {
        return {
          title: String(plan.title),
          root_cause_layer: String(plan.root_cause_layer || "reasoning_gap"),
          summary: String(plan.summary || ""),
          action_items: rawItems.map(normalizeOptimizationItem),
          tradeoffs: Array.isArray(plan.tradeoffs)
            ? plan.tradeoffs.map(String)
            : [],
          verification_focus: plan.verification_focus
            ? String(plan.verification_focus)
            : "",
        };
      }
    } catch {
      // Ignore malformed JSON blocks.
    }
  }
  return null;
}

export interface ExpertChatHooks {
  onCasesMutated?: () => void;
  onTrialRunUpdated?: () => void;
  executionMode?: Ref<"flash" | "standard" | "pro">;
}

export function parseCandidateCases(markdown: string): CaseUpsertPayload[] {
  const blocks = extractJsonCandidates(markdown);
  const byKey = new Map<string, CaseUpsertPayload>();
  for (const block of blocks) {
    try {
      const raw = JSON.parse(block.trim());
      let items: unknown[];
      if (Array.isArray(raw)) {
        items = raw;
      } else if (raw && typeof raw === "object" && Array.isArray(raw.cases)) {
        items = raw.cases;
      } else if (
        raw &&
        typeof raw === "object" &&
        raw.case &&
        typeof raw.case === "object"
      ) {
        items = [raw.case];
      } else {
        items = [raw];
      }
      for (const entry of items) {
        if (!entry || typeof entry !== "object") continue;
        const item = entry as Record<string, unknown>;
        if (!item.case_key) continue;
        const caseKey = String(item.case_key).trim();
        if (!caseKey) continue;
        const turns: Array<Record<string, unknown>> = Array.isArray(item.turns)
          ? item.turns
              .filter(
                (t): t is Record<string, unknown> =>
                  !!t && typeof t === "object",
              )
              .map((t) => ({ ...t }))
          : item.question
            ? [{ role: "user", content: String(item.question) }]
            : [];
        if (
          item.fixture &&
          typeof item.fixture === "object" &&
          !Array.isArray(item.fixture) &&
          turns.length > 0 &&
          !turns[0].fixture
        ) {
          turns[0] = { ...turns[0], fixture: item.fixture };
        }
        const payload: CaseUpsertPayload = {
          case_key: caseKey,
          split: item.split === "holdout" ? "holdout" : "dev",
          ...(item.schema_version
            ? { schema_version: String(item.schema_version) }
            : {}),
          ...(Array.isArray(item.required_capabilities)
            ? { required_capabilities: item.required_capabilities.map(String) }
            : {}),
          turns,
          simulation:
            item.simulation && typeof item.simulation === "object"
              ? (item.simulation as Record<string, unknown>)
              : null,
          expectations:
            item.expectations && typeof item.expectations === "object"
              ? (item.expectations as Record<string, unknown>)
              : item.ground_truth
                ? { expected_answer: String(item.ground_truth) }
                : {},
          metrics: Array.isArray(item.metrics)
            ? (item.metrics as Array<Record<string, unknown> | string>)
            : ["completion"],
          ...(item.metadata && typeof item.metadata === "object"
            ? { metadata: item.metadata as Record<string, unknown> }
            : {}),
        };
        byKey.set(caseKey, payload);
      }
    } catch {
      // Ignore malformed JSON candidates.
    }
  }
  return Array.from(byKey.values());
}

export function useEvalExpertChat(
  projectId: Ref<string>,
  kind: Ref<"eval_copilot" | "eval_diagnosis">,
  defaultModelId: Ref<string>,
  hooks: ExpertChatHooks = {},
) {
  const threadId = ref<string | null>(null);
  const threads = ref<ExpertThreadItem[]>([]);
  const loadingThreads = ref(false);
  const messages = ref<ExpertMessage[]>([]);
  const pendingFiles = ref<File[]>([]);
  const uploadedMaterials = ref<Array<{ fileName: string; path: string }>>([]);
  const pendingInterrupts = ref<ExpertInterruptRequest[]>([]);
  const activeTrialRunId = ref<string | null>(null);
  const trialRunStatus = ref("");
  const trialRunSummary = ref("");
  const streaming = ref(false);
  const error = ref("");
  let trialTimer: ReturnType<typeof setInterval> | null = null;
  let recoveryGeneration = 0;
  let disposed = false;
  let activeAbortController: AbortController | null = null;
  let activeExpertRunId: string | null = null;
  let manuallyAborted = false;

  if (getCurrentScope()) {
    onScopeDispose(() => {
      disposed = true;
      recoveryGeneration++;
      activeAbortController?.abort();
      activeAbortController = null;
    });
  }

  function stopTrialPolling() {
    if (trialTimer) {
      clearInterval(trialTimer);
      trialTimer = null;
    }
  }

  if (getCurrentScope()) {
    onScopeDispose(() => stopTrialPolling());
  }

  async function refreshTrialRun() {
    if (!projectId.value || !activeTrialRunId.value) return;
    try {
      const detail = await getRunDetail(
        projectId.value,
        activeTrialRunId.value,
      );
      trialRunStatus.value = detail.run.status;
      const doneCount = detail.cases.filter((c) =>
        ["completed", "failed", "error", "cancelled"].includes(c.status),
      ).length;
      trialRunSummary.value = `${doneCount}/${detail.cases.length} 题`;
      if (
        ["completed", "failed", "error", "cancelled"].includes(
          detail.run.status,
        )
      ) {
        stopTrialPolling();
        hooks.onTrialRunUpdated?.();
      }
    } catch {
      // Ignore transient polling failures.
    }
  }

  function startTrialPolling(runId: string) {
    activeTrialRunId.value = runId;
    trialRunStatus.value = "queued";
    trialRunSummary.value = "排队中";
    stopTrialPolling();
    void refreshTrialRun();
    trialTimer = setInterval(() => {
      void refreshTrialRun();
    }, 2500);
    hooks.onTrialRunUpdated?.();
  }

  async function abortActiveTrialRun() {
    if (!projectId.value || !activeTrialRunId.value) return;
    try {
      const updated = await controlRun(
        projectId.value,
        activeTrialRunId.value,
        "cancel",
      );
      trialRunStatus.value = updated.status;
      stopTrialPolling();
      hooks.onTrialRunUpdated?.();
    } catch (cause) {
      error.value = resolvePlatformHttpErrorMessage(
        cause,
        "终止试跑失败。",
        "评测控制",
      );
    }
  }

  function _storageKey(refId?: string) {
    return `eval_expert_last_thread:${projectId.value}:${kind.value}:${refId || "all"}`;
  }

  function _saveLastThread(id: string | null, refId?: string) {
    try {
      const key = _storageKey(refId);
      if (id) window.localStorage.setItem(key, id);
      else window.localStorage.removeItem(key);
    } catch {
      // Ignore storage errors in restricted environments.
    }
  }

  function _readLastThread(refId?: string): string | null {
    try {
      return window.localStorage.getItem(_storageKey(refId));
    } catch {
      return null;
    }
  }

  async function loadThreads(refId?: string) {
    if (!projectId.value) return;
    loadingThreads.value = true;
    try {
      threads.value = await listExpertThreads(
        projectId.value,
        kind.value,
        refId,
      );
    } catch {
      threads.value = [];
    } finally {
      loadingThreads.value = false;
    }
  }

  async function selectThread(targetId: string, refId?: string) {
    if (!projectId.value || !targetId || streaming.value) return;
    recoveryGeneration++;
    stopTrialPolling();
    error.value = "";
    pendingFiles.value = [];
    uploadedMaterials.value = [];
    pendingInterrupts.value = [];
    activeTrialRunId.value = null;
    trialRunStatus.value = "";
    trialRunSummary.value = "";
    threadId.value = targetId;
    _saveLastThread(targetId, refId);
    try {
      const state = await getExpertThreadState(projectId.value, targetId);
      if (threadId.value !== targetId || disposed) return;
      messages.value = state.messages.map((m) => {
        const item: ExpertMessage = { ...m };
        _applyStructuredArtifacts(item);
        return item;
      });
      pendingInterrupts.value = state.interrupts;
      if (state.active_trial_run_id) {
        startTrialPolling(state.active_trial_run_id);
      }
      if (state.status === "error") {
        error.value = state.last_error || "最近一次对话执行失败，请重试。";
        return;
      }
      if (state.status === "busy") {
        const baselineCount = _countEffectiveAssistantMessages(messages.value);
        const baselineLast =
          [...messages.value].reverse().find((m) => m.role === "assistant")
            ?.content || "";
        streaming.value = true;
        activeAbortController = new AbortController();
        activeExpertRunId = state.active_run_id ?? null;
        manuallyAborted = false;
        try {
          await _resumeOrPollActiveRun(
            projectId.value,
            targetId,
            activeExpertRunId,
            baselineCount,
            baselineLast,
            "对话执行失败，请重试。",
            state,
          );
        } finally {
          activeAbortController = null;
          activeExpertRunId = null;
          streaming.value = false;
        }
      }
    } catch (cause) {
      error.value = resolvePlatformHttpErrorMessage(
        cause,
        "加载历史会话记录失败。",
        kind.value === "eval_copilot" ? "AI 出题专家" : "AI 诊断专家",
      );
    }
  }

  async function initForContext(refId?: string) {
    await loadThreads(refId);
    if (!threadId.value) {
      const lastId = _readLastThread(refId);
      if (lastId && threads.value.some((t) => t.thread_id === lastId)) {
        await selectThread(lastId, refId);
      }
    }
  }

  function reset(refId?: string, opts?: { preserveLastThread?: boolean }) {
    recoveryGeneration++;
    manuallyAborted = true;
    activeAbortController?.abort();
    activeAbortController = null;
    activeExpertRunId = null;
    stopTrialPolling();
    threadId.value = null;
    if (!opts?.preserveLastThread) {
      _saveLastThread(null, refId);
    }
    messages.value = [];
    pendingFiles.value = [];
    uploadedMaterials.value = [];
    pendingInterrupts.value = [];
    activeTrialRunId.value = null;
    trialRunStatus.value = "";
    trialRunSummary.value = "";
    error.value = "";
    streaming.value = false;
  }

  function addPendingFiles(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    const existingNames = new Set(pendingFiles.value.map((f) => f.name));
    const merged = [...pendingFiles.value];
    for (const f of list) {
      if (!existingNames.has(f.name)) {
        merged.push(f);
        existingNames.add(f.name);
      }
    }
    pendingFiles.value = merged;
  }

  function removePendingFile(fileName: string) {
    pendingFiles.value = pendingFiles.value.filter((f) => f.name !== fileName);
  }

  function _applyStructuredArtifacts(msg: ExpertMessage) {
    if (msg.role !== "assistant" || !msg.content) return;
    if (kind.value === "eval_copilot") {
      msg.candidates = parseCandidateCases(msg.content);
    } else if (kind.value === "eval_diagnosis") {
      msg.optimizationPlan = parseOptimizationPlans(msg.content);
    }
  }

  function _streamCallbacks(assistantMsg: ExpertMessage) {
    return {
      onChunk: (fullText: string, reasoning?: string) => {
        assistantMsg.content = fullText;
        if (fullText.trim()) {
          assistantMsg.toolProgress = undefined;
        }
        if (reasoning !== undefined) {
          assistantMsg.reasoning = reasoning;
        }
        messages.value = [...messages.value];
      },
      onToolActivity: (tools: string[], meta?: { taskDispatches?: number }) => {
        const nextCalls = new Set(assistantMsg.toolCalls ?? []);
        for (const name of tools) {
          if (name) nextCalls.add(name);
        }
        assistantMsg.toolCalls = [...nextCalls];
        if (meta?.taskDispatches && meta.taskDispatches > 0) {
          assistantMsg.toolProgress = `正在并行剖析 ${meta.taskDispatches} 道失败用例（case_auditor 每批 ≤ 3 并发）...`;
        } else if (tools.includes("read_case_diagnosis_packet")) {
          assistantMsg.toolProgress =
            "正在读取单题业务诊断包 CaseDiagnosisPacket...";
        } else if (tools.includes("analyze_run_failures")) {
          assistantMsg.toolProgress = "正在聚合并评估本场失败用例规模...";
        } else if (tools.length > 0) {
          assistantMsg.toolProgress = `正在调用工具: ${tools.join(" / ")}...`;
        }
        messages.value = [...messages.value];
      },
      onReasoning: (reasoning: string) => {
        assistantMsg.reasoning = reasoning;
        messages.value = [...messages.value];
      },
      onRunId: (rid: string) => {
        activeExpertRunId = rid;
      },
      onError: (msg: string) => {
        error.value = msg;
      },
      onInterrupt: (ints: ExpertInterruptRequest[]) => {
        pendingInterrupts.value = ints;
      },
      onCasesMutated: () => {
        hooks.onCasesMutated?.();
      },
      onTrialRun: (runId: string) => {
        startTrialPolling(runId);
      },
      onTrialRunUpdated: () => {
        void refreshTrialRun();
        hooks.onTrialRunUpdated?.();
      },
    };
  }

  async function _syncPendingInterrupts() {
    if (!projectId.value || !threadId.value) return;
    try {
      const state = await getExpertThreadState(projectId.value, threadId.value);
      if (state.interrupts.length > 0) {
        pendingInterrupts.value = state.interrupts;
      }
    } catch {
      // Ignore fallback sync error if thread state endpoint is temporarily unavailable.
    }
  }

  function _countEffectiveAssistantMessages(list: ExpertMessage[]): number {
    return list.filter(
      (m) =>
        m.role === "assistant" && (m.content.trim() || m.reasoning?.trim()),
    ).length;
  }

  function _syncStateSnapshot(
    snapshot: Awaited<ReturnType<typeof getExpertThreadState>>,
  ): ExpertMessage[] {
    if (snapshot.interrupts.length > 0) {
      pendingInterrupts.value = snapshot.interrupts;
    }
    const synced = snapshot.messages.map((m) => {
      const item: ExpertMessage = { ...m };
      _applyStructuredArtifacts(item);
      return item;
    });
    if (synced.length > 0) {
      messages.value = synced;
    }
    return synced;
  }

  async function _resumeOrPollActiveRun(
    targetProjectId: string,
    targetThreadId: string,
    runId: string | null,
    baselineAssistantCount: number,
    baselineLastContent: string,
    formattedError: string,
    initialState?: Awaited<ReturnType<typeof getExpertThreadState>>,
  ) {
    const gen = recoveryGeneration;
    const isStale = () =>
      disposed ||
      gen !== recoveryGeneration ||
      threadId.value !== targetThreadId;

    let state =
      initialState ??
      (await getExpertThreadState(targetProjectId, targetThreadId));
    if (isStale()) return;

    let syncedMessages = _syncStateSnapshot(state);
    const resolvedRunId = runId || state.active_run_id || null;

    if (state.status === "busy" && resolvedRunId) {
      const lastMsg = messages.value[messages.value.length - 1];
      const targetMsg: ExpertMessage =
        lastMsg && lastMsg.role === "assistant"
          ? lastMsg
          : {
              id: `a-resume-${Date.now()}`,
              role: "assistant",
              content: "",
            };
      if (targetMsg !== lastMsg) {
        messages.value = [...messages.value, targetMsg];
      }
      activeExpertRunId = resolvedRunId;
      error.value = "";
      try {
        const finalText = await joinExpertRunStream(
          targetProjectId,
          targetThreadId,
          resolvedRunId,
          _streamCallbacks(targetMsg),
          activeAbortController?.signal,
        );
        if (isStale() || manuallyAborted) return;
        targetMsg.content = finalText || targetMsg.content;
        _applyStructuredArtifacts(targetMsg);
        targetMsg.toolProgress = undefined;
        messages.value = [...messages.value];
        await _syncPendingInterrupts();
        if (isStale()) return;
        if (
          pendingInterrupts.value.length > 0 ||
          targetMsg.content.trim() ||
          targetMsg.reasoning?.trim()
        ) {
          error.value = "";
          return;
        }
      } catch (joinErr) {
        targetMsg.toolProgress = undefined;
        if (
          isStale() ||
          manuallyAborted ||
          (joinErr instanceof DOMException && joinErr.name === "AbortError")
        ) {
          return;
        }
      }
      state = await getExpertThreadState(targetProjectId, targetThreadId);
      if (isStale()) return;
      syncedMessages = _syncStateSnapshot(state);
    }

    if (state.status === "busy") {
      error.value = "流式连接已断开，正在后台同步最新执行进度...";
    }
    let attempts = 0;
    while (state.status === "busy" && attempts < 210 && !isStale()) {
      attempts += 1;
      const delayMs = attempts <= 20 ? 1500 : 3000;
      await new Promise((resolve) => setTimeout(resolve, delayMs));
      if (isStale()) return;
      state = await getExpertThreadState(targetProjectId, targetThreadId);
      if (isStale()) return;
      syncedMessages = _syncStateSnapshot(state);
    }

    if (isStale()) return;

    const nextAssistantCount = _countEffectiveAssistantMessages(syncedMessages);
    const lastAssistant = [...syncedMessages]
      .reverse()
      .find((m) => m.role === "assistant");
    const hasNewReply =
      nextAssistantCount > baselineAssistantCount ||
      Boolean(
        lastAssistant &&
        lastAssistant.content.trim() &&
        lastAssistant.content !== baselineLastContent,
      );

    if (
      state.status !== "error" &&
      (state.interrupts.length > 0 || hasNewReply)
    ) {
      error.value = "";
      return;
    }

    error.value =
      state.status === "error" && state.last_error
        ? state.last_error
        : formattedError;
  }

  async function _recoverAfterStreamError(
    cause: unknown,
    fallbackMessage: string,
    label: string,
    baselineAssistantCount: number,
    baselineLastContent: string,
  ) {
    const targetProjectId = projectId.value;
    const targetThreadId = threadId.value;
    const gen = recoveryGeneration;
    const formattedError = resolvePlatformHttpErrorMessage(
      cause,
      fallbackMessage,
      label,
    );

    if (!targetProjectId || !targetThreadId) {
      error.value = formattedError;
      return;
    }

    try {
      await _resumeOrPollActiveRun(
        targetProjectId,
        targetThreadId,
        activeExpertRunId,
        baselineAssistantCount,
        baselineLastContent,
        formattedError,
      );
      return;
    } catch {
      // 回捞失败则保留原始错误提示
    }

    if (!disposed && gen === recoveryGeneration) {
      error.value = formattedError;
    }
  }

  async function send(
    content: string,
    refId?: string,
    opts?: { caseKey?: string; baselineRunId?: string; groupRunIds?: string[] },
  ) {
    const trimmed = content.trim();
    if (!trimmed || !projectId.value || streaming.value) return;
    if (pendingInterrupts.value.length > 0) {
      error.value =
        "当前有待处理的人工授权确认，请先点击「允许执行」或「拒绝」。";
      return;
    }

    error.value = "";
    pendingInterrupts.value = [];
    streaming.value = true;
    const baselineAssistantCount = _countEffectiveAssistantMessages(
      messages.value,
    );
    const baselineLastContent =
      [...messages.value].reverse().find((m) => m.role === "assistant")
        ?.content || "";
    const filesToSend = [...pendingFiles.value];
    pendingFiles.value = [];

    const userMsg: ExpertMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: trimmed,
      attachments: filesToSend.map((f) => f.name),
    };
    const assistantMsg: ExpertMessage = {
      id: `a-${Date.now() + 1}`,
      role: "assistant",
      content: "",
    };
    messages.value = [...messages.value, userMsg, assistantMsg];

    try {
      if (!threadId.value) {
        const prefix = opts?.caseKey ? `[${opts.caseKey}] ` : "";
        const autoTitle =
          `${prefix}${trimmed.replace(/\s+/g, " ").slice(0, 32)}`.trim() ||
          `${kind.value} ${refId || ""}`.trim();
        const created = await createExpertThread(
          projectId.value,
          kind.value,
          autoTitle,
          refId,
        );
        threadId.value = created.thread_id;
        _saveLastThread(created.thread_id, refId);
        void loadThreads(refId);
      }

      const newlyUploaded: Array<{ fileName: string; path: string }> = [];
      for (const file of filesToSend) {
        const res = await uploadExpertMaterial(
          projectId.value,
          threadId.value,
          file,
        );
        const path = String(
          res.path || res.file_path || `/workspace/uploads/${file.name}`,
        );
        newlyUploaded.push({ fileName: file.name, path });
      }
      if (newlyUploaded.length > 0) {
        uploadedMaterials.value = [
          ...uploadedMaterials.value,
          ...newlyUploaded,
        ];
      }

      const sections: string[] = [];
      const cleanGroupIds = !opts?.caseKey
        ? (opts?.groupRunIds ?? []).map((id) => id.trim()).filter(Boolean)
        : [];
      if (cleanGroupIds.length > 0) {
        sections.push(
          `[上下文关联ID: ${refId || "group"}] [诊断作用域: group] [关联评测 Run 列表 group_run_ids: ${cleanGroupIds.join(",")}]`,
        );
      } else if (refId) {
        const ctxParts = [`[上下文关联ID: ${refId}]`];
        if (kind.value === "eval_diagnosis") {
          ctxParts.push(
            opts?.caseKey ? `[诊断作用域: case]` : `[诊断作用域: run]`,
            `[当前评测 run_id: ${refId}]`,
          );
        } else {
          ctxParts.push(
            `[可选上下文 · 当前题库 suite_id: ${refId}（仅在需要查看或写入该题库时使用）]`,
          );
        }
        if (opts?.caseKey) {
          ctxParts.push(`[当前聚焦用例 case_key: ${opts.caseKey}]`);
        }
        if (opts?.baselineRunId) {
          ctxParts.push(`[对比基线 baseline_run_id: ${opts.baselineRunId}]`);
        }
        sections.push(ctxParts.join(" "));
      }
      if (newlyUploaded.length > 0) {
        const lines = newlyUploaded.map(
          (item) => `- ${item.fileName} -> ${item.path}`,
        );
        sections.push(
          `[已挂载本轮参考资料，若需阅读原文请调用 read_material_file]\n${lines.join("\n")}`,
        );
      }
      sections.push(trimmed);

      activeAbortController = new AbortController();
      activeExpertRunId = null;
      manuallyAborted = false;

      const finalText = await streamExpertTurn(
        projectId.value,
        threadId.value,
        {
          graph_id: kind.value,
          content: sections.join("\n"),
          model_id: defaultModelId.value || null,
          ref_id: refId || null,
          execution_mode: hooks.executionMode?.value ?? "standard",
        },
        _streamCallbacks(assistantMsg),
        activeAbortController.signal,
      );
      assistantMsg.content = finalText || assistantMsg.content;
      _applyStructuredArtifacts(assistantMsg);
      if (!manuallyAborted && pendingInterrupts.value.length === 0) {
        await _syncPendingInterrupts();
      }
      messages.value = [...messages.value];
    } catch (cause) {
      if (
        !assistantMsg.content &&
        !assistantMsg.reasoning &&
        !assistantMsg.toolProgress &&
        !assistantMsg.candidates?.length &&
        !assistantMsg.optimizationPlan
      ) {
        messages.value = messages.value.filter((m) => m.id !== assistantMsg.id);
      }
      if (
        manuallyAborted ||
        (cause instanceof DOMException && cause.name === "AbortError")
      ) {
        return;
      }
      await _recoverAfterStreamError(
        cause,
        "评测专家对话执行失败。",
        kind.value === "eval_copilot" ? "AI 出题专家" : "AI 诊断专家",
        baselineAssistantCount,
        baselineLastContent,
      );
    } finally {
      assistantMsg.toolProgress = undefined;
      activeAbortController = null;
      activeExpertRunId = null;
      streaming.value = false;
    }
  }

  async function respondInterrupt(
    decision: "approve" | "reject",
    editedArgsByInterruptId?: Record<string, Record<string, unknown>>,
  ) {
    if (
      !projectId.value ||
      !threadId.value ||
      !pendingInterrupts.value.length ||
      streaming.value
    ) {
      return;
    }
    const currentInts = [...pendingInterrupts.value];
    pendingInterrupts.value = [];
    error.value = "";
    streaming.value = true;
    const baselineAssistantCount = _countEffectiveAssistantMessages(
      messages.value,
    );
    const baselineLastContent =
      [...messages.value].reverse().find((m) => m.role === "assistant")
        ?.content || "";

    const resumePayload: Record<string, unknown> = {};
    for (const item of currentInts) {
      const actions = Array.isArray(item.raw.action_requests)
        ? (item.raw.action_requests as Array<Record<string, unknown>>)
        : [{}];
      const editedArgs =
        decision === "approve" ? editedArgsByInterruptId?.[item.id] : undefined;
      resumePayload[item.id] = {
        decisions: actions.map((act, idx) =>
          idx === 0 && editedArgs
            ? {
                type: "edit",
                edited_action: {
                  name: String(act?.name || item.actionName),
                  args: editedArgs,
                },
              }
            : { type: decision },
        ),
      };
    }

    const lastMsg = messages.value[messages.value.length - 1];
    const targetMsg: ExpertMessage =
      lastMsg && lastMsg.role === "assistant"
        ? lastMsg
        : {
            id: `a-${Date.now()}`,
            role: "assistant",
            content: "",
          };
    if (targetMsg !== lastMsg) {
      messages.value = [...messages.value, targetMsg];
    }

    try {
      activeAbortController = new AbortController();
      activeExpertRunId = null;
      manuallyAborted = false;

      const finalText = await respondExpertInterrupt(
        projectId.value,
        threadId.value,
        {
          graph_id: kind.value,
          command: { resume: resumePayload },
        },
        _streamCallbacks(targetMsg),
        activeAbortController.signal,
      );
      targetMsg.content = finalText || targetMsg.content;
      _applyStructuredArtifacts(targetMsg);
      if (!manuallyAborted && pendingInterrupts.value.length === 0) {
        await _syncPendingInterrupts();
      }
      messages.value = [...messages.value];
    } catch (cause) {
      if (
        manuallyAborted ||
        (cause instanceof DOMException && cause.name === "AbortError")
      ) {
        return;
      }
      await _recoverAfterStreamError(
        cause,
        "提交人工授权决策失败。",
        kind.value === "eval_copilot" ? "AI 出题专家" : "AI 诊断专家",
        baselineAssistantCount,
        baselineLastContent,
      );
    } finally {
      targetMsg.toolProgress = undefined;
      activeAbortController = null;
      activeExpertRunId = null;
      streaming.value = false;
    }
  }

  async function stopStreaming() {
    if (!streaming.value) return;
    manuallyAborted = true;
    const targetProjectId = projectId.value;
    const targetThreadId = threadId.value;
    const targetRunId = activeExpertRunId;
    activeAbortController?.abort();
    activeAbortController = null;
    activeExpertRunId = null;
    streaming.value = false;
    const lastMsg = messages.value[messages.value.length - 1];
    if (lastMsg && lastMsg.role === "assistant" && !lastMsg.content.trim()) {
      lastMsg.content = "（已停止生成）";
      messages.value = [...messages.value];
    }
    if (targetProjectId && targetThreadId) {
      try {
        await cancelExpertTurn(targetProjectId, targetThreadId, {
          graph_id: kind.value,
          run_id: targetRunId,
        });
      } catch {
        // 前端已中断流式接收，后台取消失败不影响本地恢复可输入态
      }
    }
  }

  async function deleteThread(targetId: string, refId?: string) {
    if (!projectId.value || !targetId) return;
    if (streaming.value && threadId.value === targetId) {
      await stopStreaming();
    }
    await deleteExpertThread(projectId.value, targetId, kind.value);
    threads.value = threads.value.filter((t) => t.thread_id !== targetId);
    if (threadId.value === targetId) {
      reset(refId);
    } else if (_readLastThread(refId) === targetId) {
      _saveLastThread(null, refId);
    }
  }

  return {
    threadId,
    threads,
    loadingThreads,
    messages,
    pendingFiles,
    uploadedMaterials,
    pendingInterrupts,
    activeTrialRunId,
    trialRunStatus,
    trialRunSummary,
    streaming,
    error,
    loadThreads,
    selectThread,
    deleteThread,
    initForContext,
    reset,
    addPendingFiles,
    removePendingFile,
    send,
    respondInterrupt,
    stopStreaming,
    abortActiveTrialRun,
  };
}
