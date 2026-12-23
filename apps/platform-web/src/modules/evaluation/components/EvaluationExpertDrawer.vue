<script setup lang="ts">
import { computed, nextTick, ref, toRef, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDrawer from "@/components/base/BaseDrawer.vue";
import BaseIcon from "@/components/base/BaseIcon.vue";
import ReasoningCollapse from "@/components/chat/ReasoningCollapse.vue";
import MarkdownContent from "@/components/platform/MarkdownContent.vue";
import StateBanner from "@/components/platform/StateBanner.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import ChatModelSelector from "@/modules/chat/components/ChatModelSelector.vue";
import {
  useEvalExpertChat,
  type OptimizationPlanCard,
} from "@/modules/evaluation/composables/useEvalExpertChat";
import {
  buildMlflowTraceUrl,
  fetchThreadTraces,
  getProjectExperimentId,
  isTracingEnabled,
} from "@/services/observability/langfuse-url";
import {
  getExpertTrialTargets,
  type CaseUpsertPayload,
  type ExpertTrialTargetsPayload,
} from "@/services/evaluation/studio";
import { getActivePinia } from "pinia";
import { useAuthStore } from "@/stores/auth";
import type { RuntimeModelItem } from "@/types/management";

const props = defineProps<{
  show: boolean;
  projectId: string;
  kind: "eval_copilot" | "eval_diagnosis";
  refId: string;
  caseKey?: string;
  baselineRunId?: string;
  groupRunIds?: string[];
  groupLabel?: string;
  defaultModelId: string;
  modelOptions?: Array<{ label: string; value: string; isBroken?: boolean }>;
  models?: RuntimeModelItem[];
}>();

const emit = defineEmits<{
  close: [];
  adoptCases: [items: CaseUpsertPayload[]];
  casesUpdated: [];
  trialRunUpdated: [];
  openTrialRun: [runId: string];
}>();

const DEFAULT_DRAWER_WIDTH = 600;
const EXPANDED_DRAWER_WIDTH = 960;
const DRAWER_WIDTH_STORAGE_KEY = "pw_eval_expert_drawer_width";

const savedWidth =
  typeof window !== "undefined"
    ? Number(localStorage.getItem(DRAWER_WIDTH_STORAGE_KEY))
    : null;
const drawerWidth = ref<number>(
  savedWidth && savedWidth >= 460 ? savedWidth : DEFAULT_DRAWER_WIDTH,
);

watch(drawerWidth, (newW) => {
  if (typeof window !== "undefined") {
    localStorage.setItem(DRAWER_WIDTH_STORAGE_KEY, String(newW));
  }
});

function toggleExpandedWidth() {
  drawerWidth.value =
    drawerWidth.value >= 800 ? DEFAULT_DRAWER_WIDTH : EXPANDED_DRAWER_WIDTH;
}

const tracingEnabled = computed(() => isTracingEnabled());

async function openExpertTrace() {
  const tid = (chat.threadId.value || "").trim();
  if (!tid) return;
  const popup = window.open("about:blank", "_blank");
  if (popup) {
    popup.opener = null;
  }
  try {
    let experimentId = getProjectExperimentId(props.projectId);
    const { experimentId: fetchedExpId, traces } = await fetchThreadTraces(
      tid,
      props.projectId,
    );
    if (fetchedExpId) {
      experimentId = fetchedExpId;
    }
    const latestTraceId = traces.length === 1 ? traces[0]?.requestId || "" : "";
    const url = buildMlflowTraceUrl(latestTraceId, {
      experimentId: experimentId || undefined,
      threadId: tid,
      projectId: props.projectId,
      view: latestTraceId ? "trace" : traces.length > 1 ? "sessions" : "traces",
    });
    if (!url) {
      popup?.close();
      return;
    }
    if (popup) {
      popup.location.href = url;
    } else {
      window.open(url, "_blank", "noopener");
    }
  } catch {
    popup?.close();
  }
}

const activeView = ref<"chat" | "history">("chat");
const messagesContainer = ref<HTMLElement | null>(null);
const userAvatarUrl = computed(() =>
  getActivePinia() ? useAuthStore().userAvatar : "",
);

const projectIdRef = toRef(props, "projectId");
const kindRef = toRef(props, "kind");
const thinkingMode = ref<"standard" | "pro" | "flash">("standard");

function modelStorageKey(threadId?: string): string {
  const scope = `${props.kind}:${props.projectId}`;
  return threadId
    ? `eval_expert_model:${scope}:thread:${threadId}`
    : `eval_expert_model:${scope}:default`;
}

function readStoredModel(threadId?: string): string {
  try {
    return window.localStorage.getItem(modelStorageKey(threadId)) || "";
  } catch {
    return "";
  }
}

function writeStoredModel(modelId: string, threadId?: string): void {
  try {
    const val = (modelId || "").trim();
    const key = modelStorageKey(threadId);
    if (val) window.localStorage.setItem(key, val);
    else window.localStorage.removeItem(key);
  } catch {
    // ignore storage errors
  }
}

const selectedModelId = ref(readStoredModel() || props.defaultModelId);
let restoringModel = false;

watch(
  () => props.defaultModelId,
  (val) => {
    if (!selectedModelId.value && val) selectedModelId.value = val;
  },
  { immediate: true },
);

const chat = useEvalExpertChat(projectIdRef, kindRef, selectedModelId, {
  onCasesMutated: () => emit("casesUpdated"),
  onTrialRunUpdated: () => emit("trialRunUpdated"),
  executionMode: thinkingMode,
});

watch(selectedModelId, (val) => {
  if (chat.error.value) {
    chat.error.value = "";
  }
  if (restoringModel) return;
  if (val) {
    writeStoredModel(val);
    if (chat.threadId.value) {
      writeStoredModel(val, chat.threadId.value);
    }
  }
});

watch(
  () => chat.threadId.value,
  (newId, oldId) => {
    if (!newId) return;
    const saved = readStoredModel(newId);
    if (saved) {
      if (saved !== selectedModelId.value) {
        restoringModel = true;
        selectedModelId.value = saved;
        restoringModel = false;
      }
      return;
    }
    if (!oldId && selectedModelId.value) {
      writeStoredModel(selectedModelId.value, newId);
    } else {
      const fallback = readStoredModel() || props.defaultModelId;
      if (fallback && fallback !== selectedModelId.value) {
        restoringModel = true;
        selectedModelId.value = fallback;
        restoringModel = false;
      }
    }
  },
);

// 优先复用完整的 RuntimeModelItem[] 给 ChatModelSelector；单元测试等只传 modelOptions 时做轻量兼容
const selectorModels = computed<RuntimeModelItem[]>(() => {
  if (props.models && props.models.length > 0) {
    return props.models;
  }
  return (props.modelOptions ?? [])
    .filter((m) => !m.isBroken)
    .map((opt) => ({
      id: opt.value,
      model: opt.label,
      display_name: opt.label,
      provider: "default",
      api_style: "openai-compatible",
      base_url: "",
      protocol: "openai-compatible",
      credential_configured: true,
      enabled: true,
      scope_type: "project",
    }));
});

const inputDraft = ref("");
const fileInputRef = ref<HTMLInputElement | null>(null);

const isCopilot = computed(() => props.kind === "eval_copilot");
const avatarSrc = computed(() =>
  isCopilot.value ? "/eval-copilot-avatar.png" : "/assistant-mascot.gif",
);
const title = computed(() =>
  isCopilot.value
    ? "AI 出题专家 · Eval Copilot"
    : "AI 诊断分析师 · Eval Diagnosis",
);
const isGroupDiagnosis = computed(
  () =>
    !isCopilot.value &&
    !props.caseKey &&
    Array.isArray(props.groupRunIds) &&
    props.groupRunIds.length > 0,
);
const subtitle = computed(() => {
  if (isGroupDiagnosis.value) {
    const label = props.groupLabel ? `${props.groupLabel} · ` : "";
    return `${label}整组诊断（${props.groupRunIds?.length ?? 0} 场） · 横向归因 · 改造建议`;
  }
  const scope = props.refId ? `关联 #${props.refId.slice(0, 8)} · ` : "";
  if (isCopilot.value) {
    return `${scope}多轮出题 · 资料提取 · 试跑与闭环修复`;
  }
  const caseScope = props.caseKey ? `用例 ${props.caseKey} · ` : "";
  const cmpScope = props.baselineRunId
    ? `对比基线 #${props.baselineRunId.slice(0, 8)} · `
    : "";
  return `${scope}${caseScope}${cmpScope}链路清洗 · 优化知识 · 讨论改造`;
});

const quickPrompts = computed(() => {
  if (isCopilot.value) {
    return [
      {
        icon: "📝",
        title: "设计多轮博弈 Case",
        desc: "读取题库与工具清单并生成草稿",
        text: `请先查看 suite_id=${props.refId} 现有考题与目标图工具清单，为我设计 1 道带动态追问的多轮博弈 Case 并写入草稿`,
      },
      {
        icon: "🧪",
        title: "巡检试跑与补建回归",
        desc: "排查最近一次试跑失败原因",
        text: `帮我检查 suite_id=${props.refId} 最近一次试跑或失败记录，指出可改进的考题或补建 1 道回归用例`,
      },
      {
        icon: "🧵",
        title: "从线上会话转用例",
        desc: "读取脱敏对话与初态文件直接出题",
        text: `请把以下线上会话（请替换为 thread_id=...）通过 read_session_snapshot 拉取脱敏快照，并按 session-to-case 规范拆解转化为 1 至多条 Case v3 写入 suite_id=${props.refId} 草稿`,
      },
    ];
  }
  if (isGroupDiagnosis.value) {
    const idsText = (props.groupRunIds ?? []).join(",");
    return [
      {
        icon: "📊",
        title: "整组多评测集横向诊断",
        desc: "聚合全部评测集得分与共性短板",
        text: `请先调用 summarize_group_runs(run_ids=[${(props.groupRunIds ?? []).map((id) => `"${id}"`).join(", ")}]) 汇总本组全部评测任务的得分、TSR、L1 通过率与高频失败指标，挑出最拖后腿的 1~2 个 run_id + case_key 下钻分析共性根因并给出优先改造建议`,
      },
      {
        icon: "⚡",
        title: "整组延迟与死循环瓶颈定位",
        desc: "对比各评测集 TTFT P95 与失败分布",
        text: `请调用 summarize_group_runs 对本组任务（${idsText}）做横向耗时与死循环对比，定位最慢或死循环高发的评测集及典型用例 Trace，给出 Agent 性能优化方案`,
      },
    ];
  }
  const focusCaseText = props.caseKey
    ? `请直接调用 read_case_diagnosis_packet(run_id=${props.refId}, case_key=${props.caseKey}) 获取该题的完整考题标尺、裁判 reason、清洗后的多轮对话及 429/503 高危日志信号，按三层归因给出可落地的 Agent 改造方案`
    : `请先调用 analyze_run_failures(run_id=${props.refId}) 查看失败规模与预估字符数，并按自适应规则（<=2 题直读 read_case_diagnosis_packet；>=3 题并行派发 case_auditor 逐题取证再 Reduce 汇总）定位根因并给出具体优化方案`;
  const compareText = props.baselineRunId
    ? `请调用 compare_eval_runs 对比 baseline_run_id=${props.baselineRunId} 与 candidate_run_id=${props.refId}，定位退化原因与性能/Token变化，并给出针对性的 Agent 优化建议与权衡分析`
    : `请调用 list_suite_run_history 查看 run_id=${props.refId} 所属评测集的近期走势，如有多场记录请对比最近一次变化并分析质量与成本趋势`;
  return [
    {
      icon: "🔍",
      title: "自适应全局聚类与三层归因",
      desc: "聚类评估 + 单题诊断包 / 并行侦探",
      text: `请先调用 analyze_run_failures(run_id=${props.refId}) 做全局失败聚类，按失败规模直读或并行派发 case_auditor 获取单题 CaseDiagnosisPacket，区分 infra_error、考题配置误伤与三层能力 Gap 后给出具体优化方案`,
    },
    {
      icon: "🧵",
      title: props.caseKey
        ? `精诊 ${props.caseKey} 全貌包`
        : "多题自适应全貌剖析",
      desc: "考题标尺 + 清洗轨迹 + 429/503 信号",
      text: focusCaseText,
    },
    {
      icon: "⚡",
      title: "TTFT / Token / 前缀缓存优化",
      desc: "定位慢节点与上下文膨胀拐点",
      text: `请分析 run_id=${props.refId} 的 TTFT、端到端耗时与 Token 消耗（先看聚类与代表题 read_case_diagnosis_packet 的 compact_metrics_summary；确有慢节点瓶颈时再按需查看代表题 fetch_cleaned_agent_trace 耗时热点），并按 latency-cost-and-model-routing 指南给优化方案`,
    },
    {
      icon: "🆚",
      title: props.baselineRunId
        ? "PK 版本退化对比归因"
        : "历史走势与版本退化排查",
      desc: "横向对比质量涨跌、延迟与费用",
      text: compareText,
    },
  ];
});

const copiedPlanMsgId = ref<string | null>(null);

async function copyOptimizationPlan(msgId: string, plan: OptimizationPlanCard) {
  const lines = [
    `# ${plan.title} [${plan.root_cause_layer}]`,
    "",
    plan.summary,
    "",
    "## 具体改造方案",
    ...plan.action_items.map(
      (a, idx) =>
        `${idx + 1}. [${a.area || "Agent"}] ${a.change || ""}${a.diff ? `\n\`\`\`\n${a.diff}\n\`\`\`` : ""}`,
    ),
  ];
  if (plan.tradeoffs.length) {
    lines.push("", "## 权衡与副作用", ...plan.tradeoffs.map((t) => `- ${t}`));
  }
  if (plan.verification_focus) {
    lines.push("", "## 建议复测重点", plan.verification_focus);
  }
  const text = lines.join("\n");
  let copied = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch {
    copied = false;
  }
  if (!copied) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      copied = document.execCommand("copy");
      document.body.removeChild(ta);
    } catch {
      copied = false;
    }
  }
  if (copied) {
    copiedPlanMsgId.value = msgId;
    setTimeout(() => {
      if (copiedPlanMsgId.value === msgId) copiedPlanMsgId.value = null;
    }, 2000);
  }
}

function scrollToBottom() {
  void nextTick(() => {
    if (messagesContainer.value) {
      messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
    }
  });
}

watch(
  () => {
    const list = chat.messages.value;
    const last = list[list.length - 1];
    return [
      list.length,
      last?.content?.length || 0,
      last?.reasoning?.length || 0,
    ];
  },
  () => scrollToBottom(),
);

watch(
  () => [props.kind, props.refId, props.caseKey || ""],
  ([newKind, newRef, newCase], [oldKind, oldRef, oldCase]) => {
    const sameCaseContext =
      newKind === oldKind && newRef === oldRef && newCase === oldCase;
    chat.reset(props.refId, { preserveLastThread: sameCaseContext });
    activeView.value = "chat";
    if (props.show) {
      void chat.initForContext(props.refId);
    }
  },
);

watch(
  () => props.show,
  (visible) => {
    if (visible) {
      activeView.value = "chat";
      void chat.initForContext(props.refId);
    }
  },
  { immediate: true },
);

const trialTargets = ref<ExpertTrialTargetsPayload | null>(null);
const interruptDraftArgs = ref<Record<string, Record<string, unknown>>>({});

function _resolvePreferredModelId(targets: ExpertTrialTargetsPayload): string {
  const cur = (selectedModelId.value || "").trim();
  if (cur && targets.models.some((m) => m.id === cur)) {
    return cur;
  }
  return targets.defaults.model_id || targets.models[0]?.id || "";
}

function _agentsForTargetProject(projectId: string) {
  const proj = trialTargets.value?.projects.find(
    (p) => p.project_id === projectId,
  );
  return proj?.agents ?? [];
}

function _onTargetProjectChange(interruptId: string, nextPid: string) {
  const draft = interruptDraftArgs.value[interruptId];
  if (!draft) return;
  draft.target_project_id = nextPid;
  const agents = _agentsForTargetProject(nextPid);
  if (!agents.some((a) => a.id === draft.agent_id)) {
    draft.agent_id = agents[0]?.id || "";
  }
}

watch(
  () => chat.pendingInterrupts.value,
  async (ints) => {
    if (!ints.length) {
      interruptDraftArgs.value = {};
      return;
    }
    const nextDrafts: Record<string, Record<string, unknown>> = {};
    for (const item of ints) {
      nextDrafts[item.id] = { ...(item.actionArgs ?? {}) };
    }
    interruptDraftArgs.value = nextDrafts;

    const needsTargets = ints.some((i) =>
      [
        "launch_trial_run",
        "create_new_eval_cases",
        "update_existing_eval_cases",
      ].includes(i.actionName),
    );
    if (!needsTargets || !props.projectId) return;

    try {
      const data = await getExpertTrialTargets(
        props.projectId,
        props.kind === "eval_copilot" ? props.refId : undefined,
      );
      trialTargets.value = data;
      for (const item of ints) {
        const draft = interruptDraftArgs.value[item.id];
        if (!draft) continue;
        if (item.actionName === "launch_trial_run") {
          const pid = String(
            draft.target_project_id || data.defaults.target_project_id || "",
          );
          draft.target_project_id = pid;
          const agents = _agentsForTargetProject(pid);
          if (!draft.agent_id || !agents.some((a) => a.id === draft.agent_id)) {
            draft.agent_id =
              (data.defaults.agent_id &&
                agents.some((a) => a.id === data.defaults.agent_id) &&
                data.defaults.agent_id) ||
              agents[0]?.id ||
              "";
          }
          const prefModel = _resolvePreferredModelId(data);
          if (!draft.model_id) draft.model_id = prefModel;
          if (!draft.judge_model_id) {
            draft.judge_model_id =
              prefModel || data.defaults.judge_model_id || "";
          }
        } else if (
          (item.actionName === "create_new_eval_cases" ||
            item.actionName === "update_existing_eval_cases") &&
          !draft.suite_id &&
          props.refId
        ) {
          draft.suite_id = props.refId;
        }
      }
    } catch {
      // 目标列表拉取失败时不阻塞原有 HITL 审批卡片
    }
  },
  { immediate: true },
);

function formatDraftCaseKeys(items: unknown): string {
  if (!Array.isArray(items)) return "";
  return items
    .map((c) =>
      c && typeof c === "object"
        ? String((c as Record<string, unknown>).case_key || "未命名")
        : "未命名",
    )
    .join(", ");
}

function _handleApproveInterrupt() {
  const edited: Record<string, Record<string, unknown>> = {};
  for (const item of chat.pendingInterrupts.value) {
    if (
      [
        "launch_trial_run",
        "create_new_eval_cases",
        "update_existing_eval_cases",
      ].includes(item.actionName) &&
      interruptDraftArgs.value[item.id]
    ) {
      edited[item.id] = { ...interruptDraftArgs.value[item.id] };
    }
  }
  void chat.respondInterrupt(
    "approve",
    Object.keys(edited).length > 0 ? edited : undefined,
  );
}

function handleNewSession() {
  chat.reset(props.refId);
  activeView.value = "chat";
}

function toggleHistoryView() {
  if (activeView.value === "chat") {
    activeView.value = "history";
    void chat.loadThreads(props.refId);
  } else {
    activeView.value = "chat";
  }
}

const confirmDeleteThreadId = ref<string | null>(null);
const deletingThreadId = ref<string | null>(null);

async function handleSelectHistoryThread(threadId: string) {
  confirmDeleteThreadId.value = null;
  await chat.selectThread(threadId, props.refId);
  activeView.value = "chat";
}

async function handleDeleteHistoryThread(threadId: string) {
  if (deletingThreadId.value) return;
  deletingThreadId.value = threadId;
  try {
    await chat.deleteThread(threadId, props.refId);
    confirmDeleteThreadId.value = null;
  } catch (err: unknown) {
    chat.error.value = err instanceof Error ? err.message : "删除历史对话失败";
  } finally {
    deletingThreadId.value = null;
  }
}

function triggerFilePicker() {
  fileInputRef.value?.click();
}

function handleFileChange(event: Event) {
  const target = event.target as HTMLInputElement | null;
  if (target?.files?.length) {
    chat.addPendingFiles(target.files);
    target.value = "";
  }
}

async function submitPrompt(text?: string) {
  const payload = (text ?? inputDraft.value).trim();
  if (!payload) return;
  if (!text) inputDraft.value = "";
  await chat.send(payload, props.refId, {
    caseKey: props.caseKey,
    baselineRunId: props.baselineRunId,
    groupRunIds: isGroupDiagnosis.value ? props.groupRunIds : undefined,
  });
}

const trialIsRunning = computed(() =>
  ["queued", "running"].includes(chat.trialRunStatus.value),
);

const trialFinished = computed(() =>
  ["completed", "failed", "error", "cancelled"].includes(
    chat.trialRunStatus.value,
  ),
);
</script>

<template>
  <BaseDrawer
    :show="show"
    :title="title"
    :resizable="true"
    :custom-width="drawerWidth"
    :min-width="460"
    flush
    @close="emit('close')"
    @update:custom-width="drawerWidth = $event"
  >
    <template #title>
      <div class="flex items-center gap-2.5 min-w-0">
        <div
          class="relative w-8 h-8 rounded-full shrink-0 overflow-hidden bg-emerald-50 dark:bg-emerald-950/50 ring-1 ring-emerald-200 dark:ring-emerald-800/60 p-0.5"
        >
          <img
            :src="avatarSrc"
            :alt="title"
            class="w-full h-full object-contain drop-shadow-2xs"
          />
        </div>
        <div class="min-w-0">
          <h2 class="text-xs font-bold text-gray-900 dark:text-white truncate">
            {{ title }}
          </h2>
          <p class="text-[10px] text-gray-400 truncate">
            {{ subtitle }}
          </p>
        </div>
      </div>
    </template>

    <template #header-actions>
      <div class="flex items-center gap-1.5">
        <button
          type="button"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border border-gray-200 dark:border-dark-700 hover:bg-gray-100 dark:hover:bg-dark-800 text-gray-700 dark:text-dark-200 transition cursor-pointer"
          :title="
            drawerWidth >= 800
              ? '收起为标准宽度 (600px)'
              : '展开为宽屏模式 (960px)'
          "
          data-testid="expert-toggle-width-btn"
          @click="toggleExpandedWidth"
        >
          <BaseIcon
            :name="drawerWidth >= 800 ? 'minimize' : 'maximize'"
            class="w-3.5 h-3.5 text-emerald-500"
          />
          <span class="hidden sm:inline">{{
            drawerWidth >= 800 ? "标准" : "宽屏"
          }}</span>
        </button>

        <button
          type="button"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium bg-emerald-50 hover:bg-emerald-100 dark:bg-emerald-950/80 dark:hover:bg-emerald-900 border border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300 transition cursor-pointer"
          title="开启全新会话"
          data-testid="expert-new-thread-btn"
          @click="handleNewSession"
        >
          <BaseIcon
            name="plus"
            class="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400"
          />
          <span>新会话</span>
        </button>

        <button
          v-if="chat.threadId.value && tracingEnabled"
          type="button"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border border-gray-200 dark:border-dark-700 hover:bg-gray-100 dark:hover:bg-dark-800 text-gray-700 dark:text-dark-200 transition cursor-pointer"
          title="在 EvalFlow 中查看当前专家对话链路 (Trace)"
          data-testid="expert-trace-link-btn"
          @click="openExpertTrace"
        >
          <span>Trace ↗</span>
        </button>

        <button
          type="button"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border border-gray-200 dark:border-dark-700 hover:bg-gray-100 dark:hover:bg-dark-800 text-gray-700 dark:text-dark-200 transition cursor-pointer"
          :title="activeView === 'chat' ? '查看历史会话列表' : '返回当前对话'"
          data-testid="expert-history-btn"
          @click="toggleHistoryView"
        >
          <BaseIcon
            :name="activeView === 'chat' ? 'threads' : 'chat'"
            class="w-3.5 h-3.5 text-emerald-500"
          />
          <span>{{ activeView === "chat" ? "历史会话" : "返回对话" }}</span>
          <span
            v-if="activeView === 'chat' && chat.threads.value.length > 0"
            class="ml-0.5 px-1.5 py-0.2 rounded-full text-[10px] bg-gray-100 dark:bg-dark-800 text-gray-500 dark:text-dark-300"
          >
            {{ chat.threads.value.length }}
          </span>
        </button>
      </div>
    </template>

    <!-- 历史会话列表视图（对齐平台助手 AssistantHistoryView） -->
    <div
      v-if="activeView === 'history'"
      class="flex flex-col h-full bg-white dark:bg-dark-900"
    >
      <div
        class="flex items-center justify-between px-4 py-3 border-b border-gray-200 dark:border-dark-800"
      >
        <div class="flex items-center gap-2">
          <button
            type="button"
            class="inline-flex items-center gap-1 text-xs text-gray-500 hover:text-emerald-600 dark:text-dark-400 dark:hover:text-emerald-400 font-medium transition cursor-pointer"
            @click="activeView = 'chat'"
          >
            <BaseIcon name="chevron-left" class="w-4 h-4" />
            返回对话
          </button>
          <span class="text-gray-300 dark:text-dark-700">|</span>
          <span
            class="text-xs font-bold text-gray-900 dark:text-white flex items-center gap-1.5"
          >
            <BaseIcon name="threads" class="w-3.5 h-3.5 text-emerald-500" />
            历史会话
          </span>
        </div>

        <BaseButton
          variant="primary"
          size="sm"
          class="text-xs py-1 px-2.5 h-auto"
          @click="handleNewSession"
        >
          <BaseIcon name="plus" class="w-3.5 h-3.5 mr-1" />
          开启新会话
        </BaseButton>
      </div>

      <div class="flex-1 overflow-y-auto p-3 space-y-2">
        <div v-if="chat.loadingThreads.value" class="space-y-2 py-4">
          <div
            v-for="i in 4"
            :key="i"
            class="h-14 bg-gray-100 dark:bg-dark-800 rounded-xl animate-pulse"
          />
        </div>

        <div
          v-else-if="chat.threads.value.length === 0"
          class="flex flex-col items-center justify-center py-16 text-center text-gray-400 space-y-2"
        >
          <BaseIcon
            name="chat"
            class="w-10 h-10 text-gray-300 dark:text-dark-700"
          />
          <p class="text-xs font-medium text-gray-600 dark:text-dark-400">
            暂无历史对话记录
          </p>
          <p class="text-[11px] text-gray-400">
            发送首条消息后，系统会自动保存本专家会话记录。
          </p>
        </div>

        <div
          v-for="t in chat.threads.value"
          :key="t.thread_id"
          data-testid="expert-history-item"
          class="group flex flex-col p-3 rounded-xl border border-gray-200/80 dark:border-dark-800 bg-white dark:bg-dark-900 hover:border-emerald-300 dark:hover:border-emerald-800 hover:bg-emerald-50/40 dark:hover:bg-emerald-950/20 cursor-pointer transition"
          :class="{
            'border-emerald-500! bg-emerald-50/60 dark:bg-emerald-950/40':
              chat.threadId.value === t.thread_id,
          }"
          @click="handleSelectHistoryThread(t.thread_id)"
        >
          <div class="flex items-center justify-between gap-2 text-xs">
            <span
              class="font-bold text-gray-900 dark:text-white truncate max-w-[340px]"
            >
              {{ t.title }}
            </span>
            <span class="text-[10px] text-gray-400 shrink-0">
              {{
                t.updated_at ? new Date(t.updated_at).toLocaleDateString() : ""
              }}
            </span>
          </div>
          <div
            class="mt-1 flex items-center justify-between gap-2 text-[11px] text-gray-400 font-mono"
          >
            <span class="truncate">ID: {{ t.thread_id.slice(0, 12) }}...</span>
            <div class="flex items-center gap-2 shrink-0">
              <template v-if="confirmDeleteThreadId === t.thread_id">
                <button
                  type="button"
                  data-testid="expert-history-delete-confirm"
                  :disabled="deletingThreadId === t.thread_id"
                  class="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px] font-sans hover:bg-rose-700 disabled:opacity-50 cursor-pointer"
                  @click.stop="handleDeleteHistoryThread(t.thread_id)"
                >
                  {{
                    deletingThreadId === t.thread_id ? "删除中..." : "确认删除"
                  }}
                </button>
                <button
                  type="button"
                  data-testid="expert-history-delete-cancel"
                  :disabled="deletingThreadId === t.thread_id"
                  class="px-1.5 py-0.5 rounded border border-gray-200 dark:border-dark-700 text-gray-500 text-[10px] font-sans hover:bg-gray-100 dark:hover:bg-dark-800 cursor-pointer"
                  @click.stop="confirmDeleteThreadId = null"
                >
                  取消
                </button>
              </template>
              <button
                v-else
                type="button"
                data-testid="expert-history-delete-btn"
                class="text-[10px] font-sans text-rose-500 hover:text-rose-600 opacity-75 group-hover:opacity-100 cursor-pointer"
                @click.stop="confirmDeleteThreadId = t.thread_id"
              >
                删除
              </button>
              <span
                class="text-[10px] font-sans text-emerald-600 dark:text-emerald-400 group-hover:underline"
              >
                进入对话 →
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 主对话视图 -->
    <div v-else class="flex flex-col h-full bg-white dark:bg-dark-900">
      <!-- 试跑状态横幅 -->
      <div
        v-if="chat.activeTrialRunId.value"
        class="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl border border-emerald-200 dark:border-emerald-800/60 bg-emerald-50/60 dark:bg-emerald-950/20 text-xs"
      >
        <div class="flex items-center gap-2">
          <span class="font-mono font-semibold"
            >试跑 #{{ chat.activeTrialRunId.value.slice(0, 8) }}</span
          >
          <StatusPill :tone="trialIsRunning ? 'info' : 'neutral'">
            {{ chat.trialRunStatus.value || "queued" }}
          </StatusPill>
          <span v-if="chat.trialRunSummary.value" class="text-gray-500">
            {{ chat.trialRunSummary.value }}
          </span>
        </div>
        <div class="flex items-center gap-2">
          <BaseButton
            size="sm"
            variant="secondary"
            data-testid="expert-trial-open-detail-btn"
            @click="emit('openTrialRun', chat.activeTrialRunId.value!)"
          >
            查看详情
          </BaseButton>
          <BaseButton
            v-if="trialIsRunning"
            size="sm"
            variant="danger"
            @click="chat.abortActiveTrialRun()"
          >
            终止当前评测
          </BaseButton>
          <BaseButton
            v-if="trialFinished"
            size="sm"
            variant="primary"
            :disabled="chat.streaming.value"
            @click="
              submitPrompt(
                `试跑 run_id=${chat.activeTrialRunId.value} 已结束（状态：${chat.trialRunStatus.value}），请调用 get_run_progress_and_evidence 分析结果；若因 Case 写法瑕疵失败请提出修复。`,
              )
            "
          >
            让专家查看结果
          </BaseButton>
        </div>
      </div>

      <!-- 消息流区域 -->
      <div ref="messagesContainer" class="flex-1 overflow-y-auto p-4 space-y-4">
        <!-- 空态欢迎页 -->
        <div
          v-if="chat.messages.value.length === 0"
          class="flex flex-col items-center justify-center h-full py-6 text-center text-gray-400 dark:text-dark-500 space-y-3"
        >
          <div class="relative w-24 h-24 mx-auto -mb-1 select-none">
            <img
              :src="avatarSrc"
              :alt="title"
              class="w-full h-full object-contain drop-shadow-md"
            />
          </div>

          <div class="space-y-1">
            <h3 class="text-sm font-bold text-gray-800 dark:text-dark-100">
              你好！我是{{ isCopilot ? " AI 出题专家" : " AI 白盒诊断专家" }} 👋
            </h3>
            <p
              class="text-xs max-w-sm text-gray-500 dark:text-dark-400 leading-relaxed mx-auto"
            >
              {{
                isCopilot
                  ? "支持上传参考资料、设计多轮博弈考题、入库草稿并一键试跑闭环修复。"
                  : "按三层归因排查失败证据、分析性能瓶颈并给出可落地改造建议。"
              }}
            </p>
          </div>

          <div
            class="w-full max-w-lg pt-2 grid grid-cols-1 sm:grid-cols-2 gap-2 text-left"
          >
            <button
              v-for="(prompt, idx) in quickPrompts"
              :key="idx"
              type="button"
              class="p-2.5 rounded-xl bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-800 hover:border-emerald-300 dark:hover:border-emerald-700 shadow-2xs hover:shadow-xs transition-all text-xs text-gray-700 dark:text-dark-200 flex items-start gap-2.5 group cursor-pointer"
              @click="submitPrompt(prompt.text)"
            >
              <span class="text-sm shrink-0 pt-0.5">{{ prompt.icon }}</span>
              <div class="flex-1 min-w-0">
                <div
                  class="font-medium text-[11px] group-hover:text-emerald-600 dark:group-hover:text-emerald-400 transition-colors truncate"
                >
                  {{ prompt.title }}
                </div>
                <div class="text-[10px] text-gray-400 truncate mt-0.5">
                  {{ prompt.desc }}
                </div>
              </div>
            </button>
          </div>
        </div>

        <!-- 消息气泡列表 -->
        <div v-for="msg in chat.messages.value" :key="msg.id" class="w-full">
          <!-- 用户消息 -->
          <div
            v-if="msg.role === 'user'"
            class="flex items-start justify-end gap-2.5 max-w-[88%] ml-auto"
          >
            <div class="flex flex-col items-end space-y-1">
              <span class="text-[10px] text-gray-400 font-medium px-1">我</span>
              <div
                v-if="msg.attachments && msg.attachments.length"
                class="flex flex-wrap justify-end gap-1.5"
              >
                <span
                  v-for="fname in msg.attachments"
                  :key="fname"
                  class="px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/50 border border-emerald-200 dark:border-emerald-800 text-[11px] font-mono text-emerald-700 dark:text-emerald-300"
                >
                  📎 {{ fname }}
                </span>
              </div>
              <div
                class="rounded-2xl rounded-tr-xs px-3.5 py-2.5 text-xs leading-relaxed bg-emerald-600 text-white shadow-xs whitespace-pre-wrap break-words"
              >
                {{ msg.content }}
              </div>
            </div>
            <div
              class="w-8 h-8 rounded-full shrink-0 overflow-hidden ring-1 ring-white/80 dark:ring-dark-800 shadow-xs select-none bg-emerald-100 dark:bg-emerald-950 flex items-center justify-center text-[11px] font-bold text-emerald-700 dark:text-emerald-300"
              title="我"
            >
              <img
                v-if="userAvatarUrl"
                :src="userAvatarUrl"
                alt="我"
                class="w-full h-full object-cover"
              />
              <span v-else>我</span>
            </div>
          </div>

          <!-- 专家消息 -->
          <div v-else class="flex items-start gap-2.5 max-w-[94%]">
            <div
              class="w-8 h-8 rounded-full shrink-0 p-0.5 bg-gradient-to-tr from-emerald-100 via-teal-100 to-sky-100 dark:from-emerald-950 dark:to-teal-950 flex items-center justify-center shadow-xs ring-1 ring-emerald-300/40 dark:ring-emerald-500/20 select-none overflow-hidden"
              :title="title"
            >
              <img
                :src="avatarSrc"
                :alt="title"
                class="w-full h-full object-contain scale-105"
              />
            </div>

            <div class="flex flex-col space-y-1 flex-1 min-w-0">
              <div class="flex items-center gap-1.5 px-1">
                <span
                  class="text-[10px] text-gray-500 dark:text-dark-400 font-semibold"
                  >{{ title }}</span
                >
                <span
                  class="inline-flex items-center px-1 rounded text-[9px] font-mono bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
                  >AI</span
                >
              </div>

              <ReasoningCollapse :reasoning="msg.reasoning" />

              <div
                v-if="msg.toolCalls && msg.toolCalls.length > 0"
                data-testid="expert-tool-calls-bar"
                class="flex flex-wrap items-center gap-1 px-2 py-1 rounded-lg bg-slate-50 dark:bg-dark-800/70 border border-slate-200/80 dark:border-dark-700/70 text-[11px] text-slate-600 dark:text-dark-300"
              >
                <span class="font-medium text-slate-500 dark:text-dark-400">
                  已调用工具:
                </span>
                <span
                  v-for="toolName in msg.toolCalls"
                  :key="toolName"
                  class="px-1.5 py-0.5 rounded bg-white dark:bg-dark-900 border border-slate-200/80 dark:border-dark-700 font-mono text-[10px] text-emerald-700 dark:text-emerald-300"
                >
                  {{ toolName }}
                </span>
              </div>

              <div
                v-if="msg.content"
                class="expert-compact-markdown rounded-2xl rounded-tl-xs px-3.5 py-2.5 text-xs leading-relaxed bg-white dark:bg-dark-900 border border-gray-200/90 dark:border-dark-800 text-gray-800 dark:text-dark-100 shadow-2xs break-words overflow-x-auto"
              >
                <MarkdownContent :content="msg.content" />
              </div>

              <div
                v-else
                class="rounded-2xl rounded-tl-xs px-3.5 py-2.5 text-xs bg-white dark:bg-dark-900 border border-gray-200/90 dark:border-dark-800 shadow-2xs inline-flex items-center gap-2 self-start"
              >
                <div class="flex items-center gap-1 py-0.5">
                  <span
                    class="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-bounce"
                    style="animation-delay: 0ms"
                  />
                  <span
                    class="w-1.5 h-1.5 rounded-full bg-teal-500 animate-bounce"
                    style="animation-delay: 150ms"
                  />
                  <span
                    class="w-1.5 h-1.5 rounded-full bg-sky-500 animate-bounce"
                    style="animation-delay: 300ms"
                  />
                </div>
                <span
                  data-testid="expert-streaming-progress"
                  class="text-[11px] text-gray-400 dark:text-dark-400 font-medium"
                  >{{
                    msg.toolProgress || "正在读取规范/资料并调用工具处理..."
                  }}</span
                >
              </div>

              <div
                v-if="msg.candidates && msg.candidates.length > 0"
                class="mt-1.5 px-3 py-2 rounded-xl border border-emerald-200 dark:border-emerald-800/60 bg-emerald-50/50 dark:bg-emerald-950/20 flex items-center justify-between gap-2 text-xs"
              >
                <span
                  class="font-semibold text-emerald-700 dark:text-emerald-400"
                >
                  识别到 {{ msg.candidates.length }} 道候选考题
                </span>
                <BaseButton
                  size="sm"
                  variant="primary"
                  @click="emit('adoptCases', msg.candidates!)"
                >
                  一键写入当前题库草稿
                </BaseButton>
              </div>

              <div
                v-if="msg.optimizationPlan"
                data-testid="diagnosis-optimization-card"
                class="mt-1.5 p-3 rounded-xl border border-indigo-200 dark:border-indigo-800/60 bg-indigo-50/50 dark:bg-indigo-950/20 space-y-2 text-xs"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <span
                      class="px-1.5 py-0.5 rounded bg-indigo-100 dark:bg-indigo-900/60 text-indigo-700 dark:text-indigo-300 font-mono text-[10px]"
                    >
                      {{ msg.optimizationPlan.root_cause_layer }}
                    </span>
                    <span
                      class="font-semibold text-indigo-900 dark:text-indigo-200"
                    >
                      {{ msg.optimizationPlan.title }}
                    </span>
                  </div>
                  <BaseButton
                    size="sm"
                    variant="secondary"
                    @click="copyOptimizationPlan(msg.id, msg.optimizationPlan!)"
                  >
                    {{
                      copiedPlanMsgId === msg.id
                        ? "已复制 ✓"
                        : "📋 一键复制改造方案"
                    }}
                  </BaseButton>
                </div>
                <p
                  v-if="msg.optimizationPlan.summary"
                  class="text-[11px] text-gray-700 dark:text-dark-200"
                >
                  {{ msg.optimizationPlan.summary }}
                </p>
                <div class="space-y-1.5">
                  <div
                    v-for="(act, aIdx) in msg.optimizationPlan.action_items"
                    :key="aIdx"
                    class="p-2 rounded bg-white/80 dark:bg-dark-900/80 border border-indigo-100 dark:border-dark-700 text-[11px] space-y-1"
                  >
                    <div class="font-medium text-gray-800 dark:text-dark-100">
                      <span
                        v-if="act.area"
                        class="font-mono text-indigo-600 dark:text-indigo-400 mr-1"
                        >[{{ act.area }}]</span
                      >
                      {{ act.change }}
                    </div>
                    <pre
                      v-if="act.diff"
                      class="p-1.5 rounded bg-slate-900 text-slate-100 font-mono text-[10px] overflow-x-auto whitespace-pre-wrap"
                      >{{ act.diff }}</pre
                    >
                  </div>
                </div>
                <div
                  v-if="msg.optimizationPlan.tradeoffs.length"
                  class="text-[11px] text-amber-800 dark:text-amber-300"
                >
                  <span class="font-semibold">权衡提示：</span>
                  {{ msg.optimizationPlan.tradeoffs.join("；") }}
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- HITL 审批卡片 -->
        <div
          v-if="chat.pendingInterrupts.value.length > 0"
          class="p-3 rounded-xl border-2 border-amber-400/80 dark:border-amber-600 bg-amber-50/70 dark:bg-amber-950/25 space-y-2 text-xs"
        >
          <div class="font-semibold text-amber-800 dark:text-amber-300">
            需要你的授权确认（HITL）
          </div>
          <div
            v-for="item in chat.pendingInterrupts.value"
            :key="item.id"
            class="space-y-2 text-[11px] text-gray-700 dark:text-dark-200"
          >
            <div>
              操作工具：<span class="font-mono font-semibold">{{
                item.actionName
              }}</span>
            </div>
            <div>{{ item.description }}</div>

            <!-- 写库确认目标配置 -->
            <div
              v-if="
                (item.actionName === 'create_new_eval_cases' ||
                  item.actionName === 'update_existing_eval_cases') &&
                interruptDraftArgs[item.id]
              "
              class="p-2.5 rounded-lg bg-white/90 dark:bg-dark-900 border border-amber-200 dark:border-dark-700 space-y-2"
            >
              <div v-if="trialTargets?.suites?.length" class="space-y-1">
                <label
                  class="block text-[11px] font-medium text-gray-600 dark:text-dark-300"
                >
                  写入目标评测集（Suite）
                </label>
                <select
                  v-model="interruptDraftArgs[item.id].suite_id"
                  data-testid="hitl-save-suite-select"
                  class="w-full px-2 py-1.5 rounded border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 text-xs"
                >
                  <option
                    v-for="s in trialTargets.suites"
                    :key="s.id"
                    :value="s.id"
                  >
                    {{ s.name }} ({{ s.id.slice(0, 8) }})
                  </option>
                </select>
              </div>
              <div
                v-if="Array.isArray(interruptDraftArgs[item.id].items)"
                class="text-[11px] text-gray-600 dark:text-dark-300"
              >
                拟写入
                {{ (interruptDraftArgs[item.id].items as unknown[]).length }}
                道用例：
                <span class="font-mono">
                  {{ formatDraftCaseKeys(interruptDraftArgs[item.id].items) }}
                </span>
              </div>
            </div>

            <!-- 试跑目标配置选择器（对标打擂弹窗） -->
            <div
              v-else-if="
                item.actionName === 'launch_trial_run' &&
                trialTargets &&
                interruptDraftArgs[item.id]
              "
              class="p-2.5 rounded-lg bg-white/90 dark:bg-dark-900 border border-amber-200 dark:border-dark-700 grid grid-cols-1 sm:grid-cols-2 gap-2"
            >
              <div>
                <label
                  class="block text-[11px] font-medium text-gray-600 dark:text-dark-300 mb-0.5"
                >
                  目标执行项目（Target Project）
                </label>
                <select
                  :value="interruptDraftArgs[item.id].target_project_id"
                  data-testid="hitl-trial-project-select"
                  class="w-full px-2 py-1.5 rounded border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 text-xs"
                  @change="
                    _onTargetProjectChange(
                      item.id,
                      ($event.target as HTMLSelectElement).value,
                    )
                  "
                >
                  <option
                    v-for="p in trialTargets.projects"
                    :key="p.project_id"
                    :value="p.project_id"
                  >
                    {{ p.name }}{{ p.is_sandbox ? " [沙箱]" : "" }}
                  </option>
                </select>
              </div>
              <div>
                <label
                  class="block text-[11px] font-medium text-gray-600 dark:text-dark-300 mb-0.5"
                >
                  被测 Agent
                </label>
                <select
                  v-model="interruptDraftArgs[item.id].agent_id"
                  data-testid="hitl-trial-agent-select"
                  class="w-full px-2 py-1.5 rounded border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 text-xs"
                >
                  <option
                    v-for="a in _agentsForTargetProject(
                      String(
                        interruptDraftArgs[item.id].target_project_id || '',
                      ),
                    )"
                    :key="a.id"
                    :value="a.id"
                  >
                    {{ a.name }} ({{ a.graph_id }})
                  </option>
                </select>
              </div>
              <div>
                <label
                  class="block text-[11px] font-medium text-gray-600 dark:text-dark-300 mb-0.5"
                >
                  被测推理模型
                </label>
                <select
                  v-model="interruptDraftArgs[item.id].model_id"
                  data-testid="hitl-trial-model-select"
                  class="w-full px-2 py-1.5 rounded border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 text-xs"
                >
                  <option
                    v-for="m in trialTargets.models"
                    :key="m.id"
                    :value="m.id"
                  >
                    [{{ m.provider }}] {{ m.display_name }}
                  </option>
                </select>
              </div>
              <div>
                <label
                  class="block text-[11px] font-medium text-gray-600 dark:text-dark-300 mb-0.5"
                >
                  DeepEval 裁判模型
                </label>
                <select
                  v-model="interruptDraftArgs[item.id].judge_model_id"
                  data-testid="hitl-trial-judge-select"
                  class="w-full px-2 py-1.5 rounded border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 text-xs"
                >
                  <option
                    v-for="m in trialTargets.models"
                    :key="m.id"
                    :value="m.id"
                  >
                    [{{ m.provider }}] {{ m.display_name }}
                  </option>
                </select>
              </div>
            </div>

            <pre
              v-else
              class="p-2 rounded bg-white/80 dark:bg-dark-900 border border-amber-200 dark:border-dark-700 overflow-x-auto text-[11px]"
              >{{ item.argsSummary }}</pre
            >
          </div>
          <div class="flex items-center justify-end gap-2 pt-1">
            <BaseButton
              size="sm"
              variant="secondary"
              :disabled="chat.streaming.value"
              @click="chat.respondInterrupt('reject')"
            >
              拒绝
            </BaseButton>
            <BaseButton
              size="sm"
              variant="primary"
              :disabled="chat.streaming.value"
              @click="_handleApproveInterrupt"
            >
              允许执行
            </BaseButton>
          </div>
        </div>
      </div>

      <!-- 底部输入与模型选择区 -->
      <div
        class="px-4 py-3 border-t border-gray-100 dark:border-dark-800 bg-gray-50/60 dark:bg-dark-900/90 space-y-2"
      >
        <StateBanner
          v-if="chat.error.value"
          variant="danger"
          title="专家对话执行异常"
          :description="chat.error.value"
        />
        <div
          v-if="
            chat.pendingFiles.value.length > 0 ||
            chat.uploadedMaterials.value.length > 0
          "
          class="flex flex-wrap gap-1.5 text-[11px]"
        >
          <span
            v-for="f in chat.pendingFiles.value"
            :key="`pending-${f.name}`"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800"
          >
            待发: {{ f.name }}
            <button
              type="button"
              class="hover:text-red-500 ml-0.5 cursor-pointer"
              @click="chat.removePendingFile(f.name)"
            >
              ×
            </button>
          </span>
          <span
            v-for="u in chat.uploadedMaterials.value"
            :key="`uploaded-${u.path}`"
            class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gray-100 dark:bg-dark-800 text-gray-600 dark:text-dark-300"
          >
            已传: {{ u.fileName }}
          </span>
        </div>

        <input
          ref="fileInputRef"
          type="file"
          multiple
          accept=".txt,.md,.csv,.json,.jsonl,.pdf,.docx,.yaml,.yml,.py,.js,.jsx,.ts,.tsx,.vue,.html,.css,.sql,.sh,.xml,.toml,.ini,.log,.zip"
          class="hidden"
          @change="handleFileChange"
        />

        <!-- 圆角输入卡片：输入框在上，工具栏在下（模型选择位于发送左侧） -->
        <div
          class="rounded-2xl border border-gray-200/90 dark:border-dark-700 bg-white dark:bg-dark-900 px-3 pt-2.5 pb-2 shadow-xs focus-within:border-emerald-400 dark:focus-within:border-emerald-600 transition-colors"
        >
          <textarea
            v-model="inputDraft"
            data-testid="expert-prompt-input"
            rows="2"
            :disabled="chat.pendingInterrupts.value.length > 0"
            :placeholder="
              chat.pendingInterrupts.value.length > 0
                ? '请先在上方点击「允许执行」或「拒绝」完成授权...'
                : '输入需求、上传参考资料或排障追问，Enter 发送，Shift + Enter 换行...'
            "
            class="w-full resize-none border-0 bg-transparent text-xs leading-5 text-gray-900 dark:text-white placeholder:text-gray-400 dark:placeholder:text-dark-500 focus:outline-none focus:ring-0 disabled:opacity-50"
            @keydown.enter.exact.prevent="submitPrompt()"
          />

          <div class="mt-2 flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <BaseButton
                v-if="isCopilot"
                size="sm"
                variant="secondary"
                :disabled="
                  chat.streaming.value ||
                  chat.pendingInterrupts.value.length > 0
                "
                @click="triggerFilePicker"
              >
                + 资料
              </BaseButton>
              <span class="text-[10px] text-gray-400 hidden sm:inline truncate">
                支持左边缘拖拽拉伸或点击右上角「宽屏」
              </span>
            </div>

            <div class="ml-auto flex shrink-0 items-center gap-2">
              <ChatModelSelector
                v-if="selectorModels.length > 0"
                v-model:selected-model-id="selectedModelId"
                :models="selectorModels"
                :default-model-id="defaultModelId"
                :project-id="projectId"
                :disabled="chat.streaming.value"
              />
              <span v-else class="text-[11px] text-gray-400">
                未检测到可用模型
              </span>
              <div
                v-if="isCopilot"
                class="inline-flex items-center rounded-lg border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800 p-0.5 text-[11px]"
                title="思考模式：自适应（分析快直出，复杂出题深思考）/ 深度思考 / 快速"
              >
                <button
                  type="button"
                  data-testid="expert-thinking-standard"
                  :disabled="chat.streaming.value"
                  :class="[
                    'px-2 py-0.5 rounded-md transition-colors',
                    thinkingMode === 'standard'
                      ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 font-medium'
                      : 'text-gray-500 hover:text-gray-700 dark:text-dark-400',
                  ]"
                  @click="thinkingMode = 'standard'"
                >
                  自适应
                </button>
                <button
                  type="button"
                  data-testid="expert-thinking-pro"
                  :disabled="chat.streaming.value"
                  :class="[
                    'px-2 py-0.5 rounded-md transition-colors',
                    thinkingMode === 'pro'
                      ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 font-medium'
                      : 'text-gray-500 hover:text-gray-700 dark:text-dark-400',
                  ]"
                  @click="thinkingMode = 'pro'"
                >
                  深度
                </button>
                <button
                  type="button"
                  data-testid="expert-thinking-flash"
                  :disabled="chat.streaming.value"
                  :class="[
                    'px-2 py-0.5 rounded-md transition-colors',
                    thinkingMode === 'flash'
                      ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 font-medium'
                      : 'text-gray-500 hover:text-gray-700 dark:text-dark-400',
                  ]"
                  @click="thinkingMode = 'flash'"
                >
                  快速
                </button>
              </div>
              <BaseButton
                v-if="chat.streaming.value"
                variant="danger"
                size="sm"
                data-testid="expert-stop-btn"
                @click="chat.stopStreaming()"
              >
                停止生成
              </BaseButton>
              <BaseButton
                v-else
                variant="primary"
                size="sm"
                :disabled="
                  chat.pendingInterrupts.value.length > 0 || !inputDraft.trim()
                "
                @click="submitPrompt()"
              >
                发送
              </BaseButton>
            </div>
          </div>
        </div>
      </div>
    </div>
  </BaseDrawer>
</template>

<style scoped>
.expert-compact-markdown :deep(.pw-markdown) {
  font-size: 0.75rem;
  line-height: 1.625;
}
.expert-compact-markdown :deep(.pw-markdown h1) {
  font-size: 0.9375rem;
  line-height: 1.4;
  margin-top: 0.75rem;
  margin-bottom: 0.5rem;
}
.expert-compact-markdown :deep(.pw-markdown h2) {
  font-size: 0.875rem;
  line-height: 1.4;
  margin-top: 0.75rem;
  margin-bottom: 0.375rem;
}
.expert-compact-markdown :deep(.pw-markdown h3) {
  font-size: 0.8125rem;
  line-height: 1.4;
  margin-top: 0.625rem;
  margin-bottom: 0.375rem;
}
.expert-compact-markdown :deep(.pw-markdown h4) {
  font-size: 0.75rem;
  line-height: 1.4;
  margin-top: 0.5rem;
  margin-bottom: 0.25rem;
}
.expert-compact-markdown :deep(.pw-markdown p) {
  margin-top: 0.4rem;
  margin-bottom: 0.4rem;
  line-height: 1.625;
}
.expert-compact-markdown :deep(.pw-markdown ul),
.expert-compact-markdown :deep(.pw-markdown ol) {
  margin-top: 0.375rem;
  margin-bottom: 0.375rem;
  padding-left: 1.15rem;
}
.expert-compact-markdown :deep(.pw-markdown li) {
  margin-top: 0.15rem;
  margin-bottom: 0.15rem;
}
.expert-compact-markdown :deep(.pw-markdown blockquote) {
  margin-top: 0.5rem;
  margin-bottom: 0.5rem;
  padding: 0.375rem 0.75rem;
  font-size: 0.75rem;
}
.expert-compact-markdown :deep(.pw-markdown table) {
  font-size: 0.75rem;
}
.expert-compact-markdown :deep(.pw-markdown th),
.expert-compact-markdown :deep(.pw-markdown td) {
  padding: 0.375rem 0.5rem;
}
</style>
