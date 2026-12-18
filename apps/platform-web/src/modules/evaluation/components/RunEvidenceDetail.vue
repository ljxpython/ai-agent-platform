<script setup lang="ts">
import { computed, ref, watch } from "vue";
import router from "@/router";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import { resolveRunStatusDisplay } from "@/modules/evaluation/utils/runStatus";
import { getMetricZhName } from "@/modules/evaluation/utils/metricLabels";
import FixturePreviewList from "@/modules/evaluation/components/FixturePreviewList.vue";
import {
  buildMlflowTraceUrl,
  fetchThreadTraces,
  getProjectExperimentId,
} from "@/services/observability/langfuse-url";
import type {
  EvalRunCaseItem,
  EvalRunItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  activeRun: EvalRunItem;
  runCases: EvalRunCaseItem[];
}>();

const emit = defineEmits<{
  collapse: [];
  control: [
    runId: string,
    action: "pause" | "resume" | "retry_failed" | "rescore" | "cancel",
  ];
  review: [runCaseId: string, verdict: "pass" | "fail", reason: string];
  updateReview: [reviewId: string, verdict: "pass" | "fail", reason: string];
  deleteReview: [reviewId: string];
  promoteFewShot: [
    runCaseId: string,
    metricName: string,
    tier: string,
    rationale: string,
  ];
  openDiagnosis: [runId: string, caseKey?: string];
  openLogs: [run: EvalRunItem];
}>();

type CaseStatusFilter = "all" | "running" | "pending" | "completed" | "issue";

const expandedCaseId = ref<string | null>(null);
const showFullAnswerByCase = ref<Record<string, boolean>>({});
const reviewNotes = ref<Record<string, string>>({});
const promoteMetricByCase = ref<Record<string, string>>({});
const promoteTierByCase = ref<Record<string, string>>({});
const caseFilter = ref<CaseStatusFilter>("all");
const caseSearch = ref("");
const warmedProjectIds = ref<Record<string, boolean>>({});

watch(
  () =>
    [
      props.activeRun?.id,
      props.activeRun?.target_project_id,
      props.runCases,
    ] as const,
  async ([, targetProjectId, cases]) => {
    const pid = (targetProjectId || "").trim();
    if (!pid || warmedProjectIds.value[pid] || getProjectExperimentId(pid)) {
      return;
    }
    const firstWithThread = (cases || []).find((c) =>
      Boolean((c.thread_id || "").trim()),
    );
    const tid = (firstWithThread?.thread_id || "").trim();
    if (!tid) return;
    warmedProjectIds.value = { ...warmedProjectIds.value, [pid]: true };
    try {
      await fetchThreadTraces(tid, pid);
    } catch {
      // 忽略预热异常，点击时仍有兜底查询
    }
  },
  { immediate: true },
);

const promoteTierOptions = [
  { label: "严重错误 (0.2)", value: "严重错误 (0.2)" },
  { label: "不及格 (0.4)", value: "不及格 (0.4)" },
  { label: "基本达标 (0.7)", value: "基本达标 (0.7)" },
  { label: "优秀 (0.9)", value: "优秀 (0.9)" },
];

const localFeedbacks = ref<Record<string, string>>({});

function handleSubmitReview(rc: EvalRunCaseItem, verdict: "pass" | "fail") {
  const note = reviewNotes.value[rc.id] ?? "";
  if (rc.latest_review?.id) {
    emit("updateReview", rc.latest_review.id, verdict, note);
    localFeedbacks.value[rc.id] =
      verdict === "pass"
        ? "✓ 已更新人工抽检标定：通过（Pass）"
        : "✓ 已更新人工抽检标定：失败（Fail）";
    return;
  }
  emit("review", rc.id, verdict, note);
  localFeedbacks.value[rc.id] =
    verdict === "pass"
      ? "✓ 已提交人工抽检标定：通过（Pass）"
      : "✓ 已提交人工抽检标定：失败（Fail）";
}

function handleDeleteReview(rc: EvalRunCaseItem) {
  if (!rc.latest_review?.id) return;
  emit("deleteReview", rc.latest_review.id);
  localFeedbacks.value[rc.id] = "✓ 已撤销当前人工抽检标定";
}

function totalFewShotCount(rc: EvalRunCaseItem): number {
  const counts = rc.few_shot_counts ?? {};
  return Object.values(counts).reduce((sum, n) => sum + Number(n || 0), 0);
}

function handlePromoteFewShot(rc: EvalRunCaseItem) {
  const metricName = selectedPromoteMetric(rc);
  const tier = selectedPromoteTier(rc);
  const rationale = (reviewNotes.value[rc.id] ?? "").trim();
  if (!rationale) return;
  emit("promoteFewShot", rc.id, metricName, tier, rationale);
  localFeedbacks.value[rc.id] =
    `✓ 已沉淀至「${metricName}」L2 标尺（${tier}），冻结发布新版本后生效`;
}

function caseL2MetricOptions(rc: EvalRunCaseItem) {
  const l2 = caseMetrics(rc)
    .filter((m) => m.layer === "L2" && m.name)
    .map((m) => String(m.name));
  const unique = l2.length ? Array.from(new Set(l2)) : ["BusinessFacts"];
  const counts = rc.few_shot_counts ?? {};
  return unique.map((name) => {
    const cnt = counts[name] || 0;
    return {
      label: cnt > 0 ? `L2 · ${name} (已沉淀 ${cnt}/3 条)` : `L2 · ${name}`,
      value: name,
    };
  });
}

function selectedPromoteMetric(rc: EvalRunCaseItem): string {
  return promoteMetricByCase.value[rc.id] || caseL2MetricOptions(rc)[0].value;
}

function selectedPromoteTier(rc: EvalRunCaseItem): string {
  return promoteTierByCase.value[rc.id] || "不及格 (0.4)";
}

watch(
  () => props.runCases,
  (cases) => {
    if (cases && cases.length === 1) {
      expandedCaseId.value = cases[0].id;
    }
    for (const rc of cases || []) {
      if (rc.latest_review?.reason && !(rc.id in reviewNotes.value)) {
        reviewNotes.value[rc.id] = rc.latest_review.reason;
      }
    }
  },
  { immediate: true },
);

const summary = computed(
  () => (props.activeRun.summary_metrics ?? {}) as Record<string, any>,
);

const breakdownItems = computed(() => {
  const bd = summary.value?.metrics_breakdown;
  if (!bd || typeof bd !== "object") return [];
  return Object.entries(bd as Record<string, any>)
    .map(([name, info]) => {
      const avg =
        typeof info?.avg_score === "number"
          ? info.avg_score
          : typeof info?.pass_rate === "number"
            ? info.pass_rate
            : null;
      const passRate =
        typeof info?.pass_rate === "number" ? info.pass_rate : null;
      return {
        name,
        layer: String(info?.layer || "L1"),
        scorePct: avg !== null ? Math.round(avg * 1000) / 10 : null,
        passRatePct: passRate !== null ? Math.round(passRate * 100) : null,
        sampleCount: Number(info?.sample_count ?? 0),
      };
    })
    .sort(
      (a, b) => a.layer.localeCompare(b.layer) || a.name.localeCompare(b.name),
    );
});

function caseFinalAnswer(rc: EvalRunCaseItem): string {
  return String(
    (rc.results as Record<string, unknown> | undefined)?.final_answer ?? "",
  ).trim();
}

function caseExtractedAnswer(rc: EvalRunCaseItem): string | null {
  const ans = caseFinalAnswer(rc);
  if (!ans) return null;
  const matches = [...ans.matchAll(/FINAL\s+ANSWER\s*[:：]\s*(.+)/gi)];
  if (!matches.length) return null;
  return String(matches[matches.length - 1][1] ?? "").trim() || null;
}

function caseSystemError(rc: EvalRunCaseItem): string {
  const err = (rc.results as Record<string, unknown> | undefined)?.error;
  return typeof err === "string" ? err.trim() : err ? JSON.stringify(err) : "";
}

function caseFailedTools(
  rc: EvalRunCaseItem,
): Array<{ name: string; status: string }> {
  const events = (rc.results as Record<string, unknown> | undefined)
    ?.tool_events;
  if (!Array.isArray(events)) return [];
  return events
    .filter(
      (ev): ev is Record<string, unknown> =>
        Boolean(ev) &&
        typeof ev === "object" &&
        ev.status !== undefined &&
        ev.status !== "executed",
    )
    .map((ev) => ({
      name: String(ev.name || "unknown"),
      status: String(ev.status || "error"),
    }));
}

function caseFailedMetrics(rc: EvalRunCaseItem) {
  return caseMetrics(rc).filter((m) => m.passed === false);
}

function casePassedMetrics(rc: EvalRunCaseItem) {
  return caseMetrics(rc).filter((m) => m.passed !== false);
}

function isCaseFailure(rc: EvalRunCaseItem): boolean {
  return (
    ["failed", "error", "cancelled"].includes(rc.status) ||
    Boolean(caseSystemError(rc)) ||
    caseFailedMetrics(rc).length > 0
  );
}

const hasResumableCases = computed(() => {
  if (props.runCases.length > 0) {
    return props.runCases.some((rc) =>
      ["pending", "paused", "cancelled", "running"].includes(rc.status),
    );
  }
  const progress = (summary.value.progress ?? {}) as Record<string, any>;
  return (
    Number(progress.pending ?? 0) +
      Number(progress.paused ?? 0) +
      Number(progress.cancelled ?? 0) +
      Number(progress.running ?? 0) >
    0
  );
});

const hasFailedCases = computed(() => {
  if (props.runCases.length > 0) {
    return props.runCases.some((rc) => ["failed", "error"].includes(rc.status));
  }
  const progress = (summary.value.progress ?? {}) as Record<string, any>;
  return Number(progress.failed ?? 0) + Number(progress.error ?? 0) > 0;
});

const caseCounts = computed(() => {
  const counts = {
    total: props.runCases.length,
    running: 0,
    pending: 0,
    completed: 0,
    issue: 0,
  };
  for (const rc of props.runCases) {
    if (rc.status === "running") counts.running += 1;
    else if (rc.status === "pending" || rc.status === "paused")
      counts.pending += 1;
    else if (rc.status === "completed") counts.completed += 1;
    else counts.issue += 1;
  }
  return counts;
});

const filteredRunCases = computed(() => {
  const kw = caseSearch.value.trim().toLowerCase();
  return props.runCases.filter((rc) => {
    if (caseFilter.value === "running" && rc.status !== "running") return false;
    if (
      caseFilter.value === "pending" &&
      rc.status !== "pending" &&
      rc.status !== "paused"
    )
      return false;
    if (caseFilter.value === "completed" && rc.status !== "completed")
      return false;
    if (
      caseFilter.value === "issue" &&
      ["running", "pending", "paused", "completed"].includes(rc.status)
    )
      return false;
    if (kw) {
      const snapSummary = (
        rc.case_snapshot?.prompt_summary || ""
      ).toLowerCase();
      if (
        !rc.case_key.toLowerCase().includes(kw) &&
        !snapSummary.includes(kw)
      ) {
        return false;
      }
    }
    return true;
  });
});

function statusTone(status: string) {
  if (status === "completed" || status === "success") return "success";
  if (status === "failed" || status === "error" || status === "cancelled")
    return "danger";
  if (status === "running" || status === "queued" || status === "rescoring")
    return "info";
  return "warning";
}

function caseStatusLabel(status: string) {
  if (status === "running") return "执行中...";
  if (status === "pending") return "待执行";
  if (status === "completed") return "已完成";
  if (status === "failed") return "未达标";
  if (status === "error") return "异常";
  if (status === "paused") return "已暂停";
  if (status === "cancelled") return "已中止";
  if (status === "skipped_incompatible") return "不兼容跳过";
  return status;
}

async function openMlflowTrace(rc: EvalRunCaseItem, projectId: string) {
  const rawTraceId = (rc.trace_ids?.[0] || "").trim();
  const threadId = (rc.thread_id || "").trim();
  if (!rawTraceId && !threadId) return;

  // 若已缓存项目 Experiment ID，则在点击同步调用栈内直接 window.open，避免被弹窗拦截器拦截 about:blank
  const cachedExpId = getProjectExperimentId(projectId);
  if (threadId && cachedExpId) {
    const directUrl = buildMlflowTraceUrl(rawTraceId, {
      experimentId: cachedExpId,
      threadId,
      projectId,
      view: "sessions",
    });
    if (directUrl) {
      window.open(directUrl, "_blank", "noopener");
      return;
    }
  }

  // 兜底：尚未预热时先开占位页再异步回填
  const popup = threadId ? window.open("about:blank", "_blank") : null;
  if (popup) {
    popup.opener = null;
  }

  try {
    let experimentId = cachedExpId;
    let resolvedTraceId = rawTraceId;

    if (threadId) {
      const res = await fetchThreadTraces(threadId, projectId);
      const fetchedExpId = res?.experimentId;
      const traces = res?.traces || [];
      if (fetchedExpId) {
        experimentId = fetchedExpId;
      }
      if (!resolvedTraceId.startsWith("tr-") && traces.length > 0) {
        const matched = resolvedTraceId
          ? traces.find((t) => t.runId === resolvedTraceId)
          : undefined;
        resolvedTraceId =
          matched?.requestId || traces[0]?.requestId || resolvedTraceId;
      }
    }

    const url = buildMlflowTraceUrl(resolvedTraceId, {
      experimentId: experimentId || undefined,
      threadId: threadId || undefined,
      projectId,
      view: threadId ? "sessions" : "trace",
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

function openProjectChat(rc: EvalRunCaseItem, projectId: string) {
  const threadId = (rc.thread_id || "").trim();
  const pid = (projectId || "").trim();
  if (!threadId || !pid) return;
  const resolved = router.resolve({
    name: "workspace-chat",
    params: { projectId: pid, threadId },
  });
  if (resolved?.href) {
    window.open(resolved.href, "_blank", "noopener");
  }
}

function caseMetrics(rc: EvalRunCaseItem) {
  const res = rc.results as Record<string, unknown> | undefined;
  return Array.isArray(res?.metrics)
    ? (res.metrics as Array<Record<string, unknown>>)
    : [];
}

function caseTranscript(rc: EvalRunCaseItem) {
  const res = rc.results as Record<string, unknown> | undefined;
  return Array.isArray(res?.transcript)
    ? (res.transcript as Array<Record<string, unknown>>)
    : [];
}

function shouldShowFinalAnswer(rc: EvalRunCaseItem): boolean {
  const transcript = caseTranscript(rc);
  if (!transcript.length) return true;
  const finalAnswer = String(
    (rc.results as Record<string, unknown> | undefined)?.final_answer ?? "",
  ).trim();
  if (!finalAnswer) return false;
  const lastAssistantTurn = [...transcript]
    .reverse()
    .find((turn) => String(turn.role || "").toLowerCase() === "assistant");
  const lastAssistantContent = String(lastAssistantTurn?.content ?? "").trim();
  return lastAssistantContent !== finalAnswer;
}

function caseModeLabel(rc: EvalRunCaseItem): string {
  const mode = rc.case_snapshot?.mode;
  if (mode === "simulation") return "动态仿真";
  if (mode === "multi_turn") {
    return `多轮 (${rc.case_snapshot?.turns?.length || 2}轮)`;
  }
  return "单轮";
}

function errorCategoryLabel(cat: string | null | undefined): {
  text: string;
  hint: string;
} {
  if (cat === "fail") {
    return {
      text: "异常: fail (业务未达标)",
      hint: "Agent 已正常收口答复，但未通过 L1 规则或 L2 裁判评分",
    };
  }
  if (cat === "runtime_error") {
    return {
      text: "异常: runtime_error (执行中断)",
      hint: "执行未正常收口（如服务端报错、工具阻塞中断或超出审批轮次上限）",
    };
  }
  if (cat === "stream_timeout") {
    return {
      text: "异常: stream_timeout (流式超时)",
      hint: "SSE 流式响应超时",
    };
  }
  if (cat === "eval_error") {
    return {
      text: "异常: eval_error (取证/裁判故障)",
      hint: "Trace 取证或大模型裁判打分环节出错",
    };
  }
  return { text: `异常: ${cat}`, hint: "" };
}

function snapshotMetricSpecText(m: Record<string, unknown> | string): string {
  if (typeof m === "string") return m;
  const name = String(m.name || "");
  const params =
    m.params && typeof m.params === "object"
      ? (m.params as Record<string, unknown>)
      : {};
  const parts: string[] = [name];
  if (params.ground_truth !== undefined) {
    parts.push(`期望=${String(params.ground_truth)}`);
  }
  if (m.threshold !== undefined && name !== "gaia_exact_match") {
    parts.push(`阈值=${String(m.threshold)}`);
  }
  if (m.criteria) {
    parts.push(String(m.criteria).slice(0, 80));
  }
  return parts.join(" · ");
}

function caseTimingBreakdown(
  rc: EvalRunCaseItem,
): Record<string, number | null> {
  const tb = (rc.results as Record<string, unknown> | undefined)
    ?.timing_breakdown;
  return tb && typeof tb === "object"
    ? (tb as Record<string, number | null>)
    : {};
}

function caseTimingHint(rc: EvalRunCaseItem): string {
  const tb = caseTimingBreakdown(rc);
  const parts: string[] = [];
  if (tb.first_token_ms != null)
    parts.push(`模型首Token: ${tb.first_token_ms} ms`);
  if (tb.first_thinking_ms != null)
    parts.push(`首次思考: ${tb.first_thinking_ms} ms`);
  if (tb.first_tool_call_ms != null)
    parts.push(`首次工具: ${tb.first_tool_call_ms} ms`);
  if (rc.ttft_ms != null) parts.push(`首个正文(TTFT): ${rc.ttft_ms} ms`);
  return parts.join(" | ");
}

function barPct(count: number) {
  if (!caseCounts.value.total) return "0%";
  return `${Math.round((count / caseCounts.value.total) * 1000) / 10}%`;
}
</script>

<template>
  <div
    class="p-4 bg-gray-50/80 dark:bg-dark-900/80 border-t border-b border-primary-200/50 dark:border-primary-900/40 space-y-4"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <h3 class="text-sm font-semibold">
          批次白盒取证 · #{{ activeRun.id.slice(0, 8) }}
        </h3>
        <StatusPill :tone="resolveRunStatusDisplay(activeRun).tone">{{
          resolveRunStatusDisplay(activeRun).label
        }}</StatusPill>
        <span
          v-if="activeRun.version_num"
          class="px-1.5 py-0.5 rounded bg-gray-200/80 dark:bg-dark-700 font-mono text-[11px]"
        >
          v{{ activeRun.version_num }}
        </span>
        <span
          v-if="activeRun.target_model_name"
          class="text-xs text-gray-500 font-mono"
        >
          {{ activeRun.target_model_name }}
        </span>
        <StatusPill v-if="activeRun.judge_position_swap" tone="info">
          PositionSwap 已开启
        </StatusPill>
        <StatusPill
          v-if="activeRun.split_filter && activeRun.split_filter !== 'all'"
          :tone="activeRun.split_filter === 'holdout' ? 'warning' : 'info'"
        >
          {{
            activeRun.split_filter === "holdout"
              ? "盲测集 (holdout)"
              : "开发集 (dev)"
          }}
        </StatusPill>
        <StatusPill v-if="activeRun.judge_reason_language" tone="neutral">
          {{
            activeRun.judge_reason_language === "en"
              ? "EN Reason"
              : "简体中文理由"
          }}
        </StatusPill>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <BaseButton
          size="sm"
          variant="ghost"
          class="text-gray-500 hover:text-gray-700 dark:hover:text-dark-200"
          @click="emit('collapse')"
        >
          收起取证 ▲
        </BaseButton>
        <BaseButton
          size="sm"
          variant="secondary"
          @click="emit('openLogs', activeRun)"
        >
          📋 实时日志
        </BaseButton>
        <BaseButton
          size="sm"
          variant="secondary"
          :disabled="
            activeRun.status !== 'running' && activeRun.status !== 'queued'
          "
          @click="emit('control', activeRun.id, 'pause')"
        >
          暂停
        </BaseButton>
        <BaseButton
          size="sm"
          variant="secondary"
          :disabled="
            activeRun.status === 'running' ||
            activeRun.status === 'queued' ||
            activeRun.status === 'completed' ||
            !hasResumableCases
          "
          :title="
            !hasResumableCases
              ? '所有用例均已收口，无未完成任务'
              : '继续执行未完成的用例'
          "
          @click="emit('control', activeRun.id, 'resume')"
        >
          继续未完成
        </BaseButton>
        <BaseButton
          size="sm"
          variant="secondary"
          :disabled="
            activeRun.status === 'running' ||
            activeRun.status === 'queued' ||
            !hasFailedCases
          "
          :title="
            !hasFailedCases
              ? '当前没有失败或异常用例'
              : '仅重跑失败或异常的用例'
          "
          @click="emit('control', activeRun.id, 'retry_failed')"
        >
          仅重跑失败题
        </BaseButton>
        <BaseButton
          size="sm"
          variant="primary"
          @click="emit('openDiagnosis', activeRun.id)"
        >
          呼出 AI 诊断专家
        </BaseButton>
      </div>
    </div>

    <div
      v-if="summary.error"
      class="p-3 rounded-lg border border-rose-200 dark:border-rose-900 bg-rose-50 dark:bg-rose-950/30 text-rose-700 dark:text-rose-300 text-xs space-y-1"
    >
      <div class="font-semibold">批次执行异常原因</div>
      <pre class="whitespace-pre-wrap font-mono text-[11px] leading-relaxed">{{
        String(summary.error)
      }}</pre>
    </div>

    <section class="grid gap-3 md:grid-cols-4">
      <MetricCard
        label="TSR / Pass@1"
        :value="
          summary.tsr_pass_at_1 != null
            ? `${Math.round(summary.tsr_pass_at_1 * 100)}%`
            : '-'
        "
        :hint="`L1 规则通过率 ${summary.l1_pass_rate != null ? Math.round(summary.l1_pass_rate * 100) : 0}%`"
        icon="shield"
        tone="success"
      />
      <MetricCard
        label="TTFT 首字延迟 P50"
        :value="
          summary.ttft_ms?.p50 != null ? `${summary.ttft_ms.p50} ms` : '-'
        "
        :hint="
          summary.timing_breakdown?.first_token_ms?.p50 != null
            ? `P95: ${summary.ttft_ms?.p95 ?? '-'} ms · 模型首Token P50: ${summary.timing_breakdown.first_token_ms.p50} ms`
            : `P95: ${summary.ttft_ms?.p95 ?? '-'} ms`
        "
        icon="activity"
        tone="primary"
      />
      <MetricCard
        label="死循环率"
        :value="
          summary.loop_rate != null
            ? `${Math.round(summary.loop_rate * 100)}%`
            : '0%'
        "
        hint="Trace 信号检测"
        icon="overview"
        tone="warning"
      />
      <MetricCard
        label="异常分层"
        :value="`${summary.error_breakdown?.fail ?? 0} 错 / ${summary.error_breakdown?.runtime_error ?? 0} 故障`"
        :hint="`裁判异常 ${summary.error_breakdown?.eval_error ?? 0}`"
        icon="alert"
        tone="primary"
      />
    </section>

    <!-- 核心维度指标得分卡 (Metrics Breakdown) -->
    <div
      v-if="breakdownItems.length"
      data-testid="metrics-breakdown-cards"
      class="space-y-2"
    >
      <div class="text-xs font-semibold text-gray-700 dark:text-dark-200">
        核心维度指标得分卡 (Metrics Breakdown)
      </div>
      <div class="grid gap-2.5 grid-cols-2 md:grid-cols-4 xl:grid-cols-5">
        <div
          v-for="item in breakdownItems"
          :key="item.name"
          class="p-2.5 rounded-lg bg-white dark:bg-dark-800 border border-gray-200/80 dark:border-dark-700 space-y-1 text-xs"
        >
          <div class="flex items-start justify-between gap-1.5">
            <div class="min-w-0">
              <div
                class="font-mono font-semibold text-gray-800 dark:text-dark-100 truncate"
                :title="
                  getMetricZhName(item.name)
                    ? `${item.name} (${getMetricZhName(item.name)})`
                    : item.name
                "
              >
                {{ item.name }}
              </div>
              <div
                v-if="getMetricZhName(item.name)"
                class="text-[11px] text-gray-500 dark:text-dark-400 truncate"
                :title="getMetricZhName(item.name) || undefined"
              >
                {{ getMetricZhName(item.name) }}
              </div>
            </div>
            <span
              class="px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0"
              :class="
                item.layer === 'L1'
                  ? 'bg-sky-50 border-sky-200 text-sky-700 dark:bg-sky-950/40 dark:border-sky-800 dark:text-sky-300'
                  : 'bg-purple-50 border-purple-200 text-purple-700 dark:bg-purple-950/40 dark:border-purple-800 dark:text-purple-300'
              "
            >
              {{ item.layer }}
            </span>
          </div>
          <div class="flex items-baseline justify-between font-mono">
            <span
              class="text-base font-bold"
              :class="
                (item.scorePct ?? 0) >= 80
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : (item.scorePct ?? 0) >= 50
                    ? 'text-indigo-600 dark:text-indigo-400'
                    : 'text-rose-600 dark:text-rose-400'
              "
            >
              {{ item.scorePct !== null ? `${item.scorePct}` : "N/A" }}
            </span>
            <span class="text-[10px] text-gray-500">
              通过率
              {{ item.passRatePct !== null ? `${item.passRatePct}%` : "--" }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- 用例执行进度看板 (Case Progress Matrix) -->
    <div
      class="p-3 rounded-lg border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-800/80 space-y-2.5 text-xs"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="font-semibold text-gray-800 dark:text-dark-100">
          用例执行进度明细 ({{ caseCounts.completed + caseCounts.issue }}/{{
            caseCounts.total
          }}
          已收口 · {{ caseCounts.running }} 执行中 ·
          {{ caseCounts.pending }} 未开始)
        </div>
        <div class="w-48">
          <BaseInput v-model="caseSearch" placeholder="过滤 case_key..." />
        </div>
      </div>

      <div
        v-if="caseCounts.total > 0"
        class="h-2 w-full rounded-full bg-gray-100 dark:bg-dark-700 overflow-hidden flex"
      >
        <div
          class="bg-emerald-500 transition-all duration-300"
          :style="{ width: barPct(caseCounts.completed) }"
          title="已完成通过"
        />
        <div
          class="bg-rose-500 transition-all duration-300"
          :style="{ width: barPct(caseCounts.issue) }"
          title="未达标/异常/中止"
        />
        <div
          class="bg-sky-500 animate-pulse transition-all duration-300"
          :style="{ width: barPct(caseCounts.running) }"
          title="正在执行"
        />
      </div>

      <div class="flex flex-wrap items-center gap-1.5">
        <button
          v-for="tab in [
            { id: 'all', label: `全部 (${caseCounts.total})` },
            { id: 'running', label: `运行中 (${caseCounts.running})` },
            { id: 'pending', label: `待执行 (${caseCounts.pending})` },
            { id: 'completed', label: `已通过 (${caseCounts.completed})` },
            { id: 'issue', label: `未通过/异常 (${caseCounts.issue})` },
          ]"
          :key="tab.id"
          type="button"
          class="px-2.5 py-1 rounded-md border text-[11px] font-medium transition-colors"
          :class="
            caseFilter === tab.id
              ? 'bg-primary-600 border-primary-600 text-white'
              : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300 hover:bg-gray-50 dark:hover:bg-dark-700'
          "
          @click="caseFilter = tab.id as CaseStatusFilter"
        >
          {{ tab.label }}
        </button>
      </div>
    </div>

    <div class="space-y-2">
      <div
        v-for="rc in filteredRunCases"
        :key="rc.id"
        class="rounded-lg border border-gray-200 dark:border-dark-700 overflow-hidden text-xs bg-white dark:bg-dark-800"
      >
        <div class="p-3 flex flex-wrap items-start justify-between gap-3">
          <div class="space-y-1.5 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-mono font-semibold">{{ rc.case_key }}</span>
              <span class="text-gray-400">#{{ rc.attempt_idx }}</span>
              <StatusPill v-if="rc.case_snapshot" tone="neutral">
                {{ caseModeLabel(rc) }}
              </StatusPill>
              <span
                v-if="rc.case_snapshot?.fixtures?.length"
                class="px-1.5 py-0.5 rounded bg-sky-50 dark:bg-sky-950/40 border border-sky-200 dark:border-sky-800 text-sky-700 dark:text-sky-300 text-[11px]"
                :title="rc.case_snapshot.fixtures.map((f) => f.name).join(', ')"
              >
                📎 {{ rc.case_snapshot.fixtures.length }} 附件
              </span>
              <StatusPill :tone="statusTone(rc.status)">
                <span v-if="rc.status === 'running'" class="animate-pulse"
                  >●
                </span>
                {{ caseStatusLabel(rc.status) }}
              </StatusPill>
              <StatusPill
                v-if="rc.latest_review"
                :tone="
                  rc.latest_review.human_verdict === 'pass'
                    ? 'success'
                    : 'danger'
                "
              >
                L3 标定:
                {{ rc.latest_review.human_verdict === "pass" ? "通过" : "失败"
                }}{{
                  rc.latest_review.aligned_with_judge === false
                    ? " · 人工纠偏"
                    : ""
                }}
              </StatusPill>
              <StatusPill v-if="totalFewShotCount(rc) > 0" tone="info">
                📌 L2 标尺 {{ totalFewShotCount(rc) }} 条
              </StatusPill>
              <span v-if="rc.overall_score != null" class="font-semibold">
                得分 {{ Math.round(rc.overall_score * 100) }}%
              </span>
              <span
                v-if="caseTimingBreakdown(rc).first_token_ms != null"
                class="text-sky-600 dark:text-sky-400 font-medium"
                :title="caseTimingHint(rc)"
              >
                首Token {{ caseTimingBreakdown(rc).first_token_ms }} ms
              </span>
              <span
                v-if="rc.ttft_ms != null"
                class="text-gray-500"
                :title="caseTimingHint(rc)"
              >
                正文TTFT {{ rc.ttft_ms }} ms
              </span>
              <span v-if="rc.duration_ms != null" class="text-gray-500">
                耗时 {{ rc.duration_ms }} ms
              </span>
              <span v-if="rc.status === 'pending'" class="text-gray-400 italic">
                排队等待执行槽位...
              </span>
              <span
                v-if="rc.error_category && rc.error_category !== 'none'"
                class="text-rose-600 dark:text-rose-400"
                :title="errorCategoryLabel(rc.error_category).hint"
              >
                {{ errorCategoryLabel(rc.error_category).text }}
              </span>
            </div>

            <div
              v-if="rc.case_snapshot?.prompt_summary"
              class="text-[11px] text-gray-600 dark:text-dark-300"
            >
              <span
                class="line-clamp-2"
                :title="rc.case_snapshot.prompt_summary"
              >
                <span class="text-gray-400">题目：</span
                >{{ rc.case_snapshot.prompt_summary }}
              </span>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 shrink-0">
            <BaseButton
              size="sm"
              variant="secondary"
              title="呼出 AI 诊断专家，针对当前单题分析 Trace、日志并给出调优方案"
              @click="emit('openDiagnosis', activeRun.id, rc.case_key)"
            >
              🔬 AI 诊断此题
            </BaseButton>
            <BaseButton
              v-if="rc.thread_id || rc.trace_ids?.length"
              size="sm"
              variant="secondary"
              @click="openMlflowTrace(rc, activeRun.target_project_id)"
            >
              MLflow Trace ↗
            </BaseButton>
            <BaseButton
              v-if="
                (rc.thread_id || '').trim() &&
                (activeRun.target_project_id || '').trim()
              "
              size="sm"
              variant="secondary"
              title="在新标签页打开该项目下的原始对话页面，查看完整交互现场"
              @click="openProjectChat(rc, activeRun.target_project_id)"
            >
              查看原对话 ↗
            </BaseButton>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="expandedCaseId = expandedCaseId === rc.id ? null : rc.id"
            >
              {{ expandedCaseId === rc.id ? "收起白盒详情" : "白盒证据详情" }}
            </BaseButton>
          </div>
        </div>

        <!-- 折叠态轻量对照：直达附件下载/预览 + 黄金答案 vs 模型实际回答 + 失败归因与裁判评判理由 -->
        <div
          v-if="
            expandedCaseId !== rc.id &&
            (rc.case_snapshot?.fixtures?.length ||
              rc.case_snapshot?.expected_answer ||
              caseFinalAnswer(rc) ||
              caseMetrics(rc).length ||
              caseSystemError(rc))
          "
          class="px-3 pb-3 space-y-2"
        >
          <FixturePreviewList
            v-if="rc.case_snapshot?.fixtures?.length"
            data-testid="inline-fixture-preview"
            :snapshots="rc.case_snapshot.fixtures"
            inline
          />

          <div
            v-if="rc.case_snapshot?.expected_answer || caseFinalAnswer(rc)"
            class="grid gap-2 md:grid-cols-2 text-[11px]"
          >
            <div
              class="p-2 rounded-md bg-emerald-50/50 dark:bg-emerald-950/20 border border-emerald-200/70 dark:border-emerald-900/40"
            >
              <div
                class="text-[10px] font-semibold text-emerald-700 dark:text-emerald-300 mb-0.5"
              >
                标准黄金答案 (Ground Truth)
              </div>
              <div class="text-gray-700 dark:text-dark-200 line-clamp-3">
                {{
                  rc.case_snapshot?.expected_answer || "（未设置固定参考答案）"
                }}
              </div>
            </div>
            <div
              class="p-2 rounded-md bg-indigo-50/40 dark:bg-indigo-950/20 border border-indigo-200/70 dark:border-indigo-900/40 space-y-1"
            >
              <div
                class="flex items-center justify-between text-[10px] font-semibold text-indigo-700 dark:text-indigo-300"
              >
                <span>模型实际回答 (Actual Answer)</span>
                <button
                  v-if="caseFinalAnswer(rc).length > 90"
                  type="button"
                  class="text-indigo-600 dark:text-indigo-400 hover:underline cursor-pointer font-normal"
                  @click="
                    showFullAnswerByCase[rc.id] = !showFullAnswerByCase[rc.id]
                  "
                >
                  {{ showFullAnswerByCase[rc.id] ? "收起" : "展开全文" }}
                </button>
              </div>
              <div
                v-if="caseExtractedAnswer(rc)"
                class="px-1.5 py-0.5 rounded bg-indigo-100/70 dark:bg-indigo-900/40 text-indigo-800 dark:text-indigo-200 font-mono text-[10px] truncate"
                :title="caseExtractedAnswer(rc)!"
              >
                提取结论: {{ caseExtractedAnswer(rc) }}
              </div>
              <div
                class="text-gray-700 dark:text-dark-200 whitespace-pre-wrap"
                :class="!showFullAnswerByCase[rc.id] ? 'line-clamp-3' : ''"
              >
                {{ caseFinalAnswer(rc) || "（暂无输出正文）" }}
              </div>
            </div>
          </div>

          <!-- 失败/异常题：直接显式呈现系统报错、失败工具与完整裁判/断言评判理由 -->
          <div
            v-if="isCaseFailure(rc)"
            data-testid="case-failure-reasons"
            class="rounded-lg border border-rose-200/90 dark:border-rose-900/60 bg-rose-50/60 dark:bg-rose-950/20 p-2.5 space-y-1.5 text-[11px]"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span
                class="font-semibold text-rose-700 dark:text-rose-300 text-[11px]"
              >
                失败归因与裁判评判理由
              </span>
              <span
                v-if="caseFailedTools(rc).length"
                class="font-mono text-[10px] text-rose-600 dark:text-rose-400"
              >
                异常工具:
                {{
                  caseFailedTools(rc)
                    .map((t) => `${t.name}[${t.status}]`)
                    .join("、")
                }}
              </span>
            </div>

            <div
              v-if="caseSystemError(rc)"
              class="p-2 rounded bg-white/90 dark:bg-dark-900 border border-rose-200/80 dark:border-rose-900/50 font-mono text-[11px] text-rose-700 dark:text-rose-300 whitespace-pre-wrap"
            >
              执行异常：{{ caseSystemError(rc) }}
            </div>

            <div
              v-for="m in caseFailedMetrics(rc)"
              :key="`fail-${rc.id}-${String(m.name)}`"
              class="p-2 rounded bg-white/90 dark:bg-dark-900 border border-rose-200/70 dark:border-rose-900/50 space-y-0.5"
            >
              <div class="flex items-center justify-between gap-2">
                <span
                  class="font-mono font-semibold text-rose-700 dark:text-rose-300"
                >
                  [{{ m.layer }}] {{ m.name }}
                </span>
                <span
                  class="px-1.5 py-0.5 rounded bg-rose-100 dark:bg-rose-900/50 text-rose-700 dark:text-rose-300 font-mono text-[10px] font-semibold"
                >
                  FAIL ({{ m.score ?? 0 }})
                </span>
              </div>
              <div
                class="text-gray-700 dark:text-dark-200 whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed"
              >
                {{
                  m.reason ||
                  "未提供详细评判理由，可点击「AI 诊断此题」或「白盒证据详情」排查。"
                }}
              </div>
            </div>

            <div
              v-if="casePassedMetrics(rc).length"
              class="flex flex-wrap gap-1.5 pt-0.5"
            >
              <span
                v-for="m in casePassedMetrics(rc)"
                :key="`pass-${rc.id}-${String(m.name)}`"
                class="px-2 py-0.5 rounded border font-mono text-[10px] bg-emerald-50 border-emerald-200 text-emerald-700 dark:bg-emerald-950/30 dark:border-emerald-800 dark:text-emerald-300"
                :title="String(m.reason || '')"
              >
                [{{ m.layer }}] {{ m.name }}: {{ m.score ?? "-" }}
              </span>
            </div>
          </div>

          <!-- 通过题：保留紧凑绿色指标药丸 -->
          <div
            v-else-if="caseMetrics(rc).length"
            class="flex flex-wrap gap-1.5"
          >
            <span
              v-for="m in caseMetrics(rc)"
              :key="`pill-${rc.id}-${String(m.name)}`"
              class="px-2 py-0.5 rounded border font-mono text-[10px] bg-emerald-50 border-emerald-200 text-emerald-700 dark:bg-emerald-950/30 dark:border-emerald-800 dark:text-emerald-300"
              :title="String(m.reason || '')"
            >
              [{{ m.layer }}] {{ m.name }}: {{ m.score ?? "-" }}
            </span>
          </div>
        </div>

        <div
          v-if="expandedCaseId === rc.id"
          class="p-3 bg-gray-50 dark:bg-dark-800/50 border-t border-gray-100 dark:border-dark-700 space-y-3"
        >
          <div
            v-if="rc.case_snapshot"
            class="grid gap-3 md:grid-cols-2 p-2.5 rounded-lg bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-700"
          >
            <div class="space-y-2">
              <div class="flex items-center justify-between gap-2">
                <span class="font-semibold text-gray-700 dark:text-dark-200">
                  原题干与输入附件 ({{ caseModeLabel(rc) }})
                </span>
              </div>
              <div
                v-if="rc.case_snapshot.simulation"
                class="text-[11px] space-y-1 text-gray-700 dark:text-dark-200"
              >
                <div>
                  <span class="font-semibold text-indigo-600">仿真目标：</span>
                  <span class="whitespace-pre-wrap">{{
                    String(rc.case_snapshot.simulation.goal || "")
                  }}</span>
                </div>
                <div class="text-gray-500 font-mono">
                  user_mode={{
                    rc.case_snapshot.simulation.user_mode || "cooperative"
                  }}
                  · max_turns={{ rc.case_snapshot.simulation.max_turns || 6 }}
                </div>
              </div>
              <div v-else class="space-y-1.5 max-h-48 overflow-y-auto">
                <div
                  v-for="(t, tidx) in rc.case_snapshot.turns"
                  :key="tidx"
                  class="text-[11px] whitespace-pre-wrap text-gray-700 dark:text-dark-200"
                >
                  <span
                    v-if="rc.case_snapshot.turns.length > 1"
                    class="font-mono font-semibold text-primary-600"
                    >Turn {{ tidx + 1 }} [{{
                      (t as any).role || "user"
                    }}]：</span
                  >{{ String((t as any).content || "") }}
                </div>
              </div>
              <FixturePreviewList
                v-if="rc.case_snapshot.fixtures?.length"
                :snapshots="rc.case_snapshot.fixtures"
                compact
              />
            </div>

            <div class="space-y-2">
              <div class="font-semibold text-gray-700 dark:text-dark-200">
                判定标准与黄金答案
              </div>
              <div
                v-if="rc.case_snapshot.expected_answer"
                class="p-2 rounded bg-emerald-50/60 dark:bg-emerald-950/20 border border-emerald-200/80 dark:border-emerald-900/40 text-[11px]"
              >
                <span
                  class="font-semibold text-emerald-800 dark:text-emerald-200"
                  >标准黄金答案：</span
                >
                <span
                  class="font-mono text-emerald-700 dark:text-emerald-300"
                  >{{ rc.case_snapshot.expected_answer }}</span
                >
              </div>
              <div v-if="rc.case_snapshot.metrics?.length" class="space-y-1">
                <div
                  v-for="(ms, midx) in rc.case_snapshot.metrics"
                  :key="midx"
                  class="text-[11px] px-2 py-1 rounded bg-gray-50 dark:bg-dark-800 border border-gray-200/60 dark:border-dark-700 font-mono text-gray-700 dark:text-dark-200"
                >
                  {{ snapshotMetricSpecText(ms) }}
                </div>
              </div>
              <div
                v-if="rc.error_category && rc.error_category !== 'none'"
                class="p-2 rounded bg-rose-50/60 dark:bg-rose-950/20 border border-rose-200/70 dark:border-rose-900/40 text-[11px] text-rose-700 dark:text-rose-300"
              >
                {{ errorCategoryLabel(rc.error_category).text }} —
                {{ errorCategoryLabel(rc.error_category).hint }}
              </div>
              <div
                v-if="caseSystemError(rc)"
                class="p-2 rounded bg-rose-50/60 dark:bg-rose-950/20 border border-rose-200/70 dark:border-rose-900/40 font-mono text-[11px] text-rose-700 dark:text-rose-300 whitespace-pre-wrap"
              >
                执行异常：{{ caseSystemError(rc) }}
              </div>
            </div>
          </div>

          <div
            v-if="
              caseTimingBreakdown(rc).first_token_ms != null ||
              caseTimingBreakdown(rc).first_thinking_ms != null ||
              caseTimingBreakdown(rc).first_tool_call_ms != null
            "
            class="flex flex-wrap items-center gap-2 px-2.5 py-2 rounded-lg bg-sky-50/50 dark:bg-sky-950/20 border border-sky-200/70 dark:border-sky-900/40 text-[11px]"
          >
            <span class="font-semibold text-sky-900 dark:text-sky-200">
              首字延迟分层对比：
            </span>
            <span class="font-mono text-sky-700 dark:text-sky-300">
              模型首Token={{ caseTimingBreakdown(rc).first_token_ms ?? "-" }} ms
            </span>
            <span class="text-gray-300 dark:text-dark-600">|</span>
            <span class="font-mono text-gray-700 dark:text-dark-200">
              首次思考={{ caseTimingBreakdown(rc).first_thinking_ms ?? "-" }} ms
            </span>
            <span class="text-gray-300 dark:text-dark-600">|</span>
            <span class="font-mono text-gray-700 dark:text-dark-200">
              首次工具={{ caseTimingBreakdown(rc).first_tool_call_ms ?? "-" }}
              ms
            </span>
            <span class="text-gray-300 dark:text-dark-600">|</span>
            <span class="font-mono text-gray-700 dark:text-dark-200">
              首个正文(TTFT)={{ rc.ttft_ms ?? "-" }} ms
            </span>
            <span class="text-gray-300 dark:text-dark-600">|</span>
            <span class="font-mono text-gray-500">
              总耗时={{ rc.duration_ms ?? "-" }} ms
            </span>
          </div>

          <div class="grid gap-3 md:grid-cols-2">
            <div class="space-y-1">
              <div class="font-semibold text-gray-600 dark:text-dark-300">
                实际回复与多轮博弈对话流水
              </div>
              <div
                class="p-2.5 rounded bg-white dark:bg-dark-900 border border-gray-200/70 dark:border-dark-700 whitespace-pre-wrap max-h-56 overflow-y-auto space-y-2"
              >
                <div v-if="caseTranscript(rc).length" class="space-y-1.5">
                  <div
                    v-for="(turn, idx) in caseTranscript(rc)"
                    :key="idx"
                    class="text-[11px]"
                  >
                    <span class="font-mono font-semibold text-primary-600">
                      [{{ turn.role }}]
                    </span>
                    <span>{{ String(turn.content || "") }}</span>
                  </div>
                </div>
                <div
                  v-if="shouldShowFinalAnswer(rc)"
                  :class="
                    caseTranscript(rc).length
                      ? 'border-t border-gray-100 dark:border-dark-800 pt-2'
                      : ''
                  "
                >
                  {{ (rc.results as any)?.final_answer || "尚无输出正文" }}
                </div>
              </div>
            </div>
            <div class="space-y-1">
              <div class="font-semibold text-gray-600 dark:text-dark-300">
                分级打分与裁判理由 (L1 + L2)
              </div>
              <div class="space-y-1.5 max-h-56 overflow-y-auto">
                <div
                  v-for="m in caseMetrics(rc)"
                  :key="String(m.name)"
                  class="p-2 rounded bg-white dark:bg-dark-900 border border-gray-200/70 dark:border-dark-700 flex items-start justify-between gap-2"
                >
                  <div>
                    <span class="font-mono font-semibold"
                      >[{{ m.layer }}] {{ m.name }}</span
                    >
                    <p v-if="m.reason" class="text-[11px] text-gray-500 mt-0.5">
                      {{ m.reason }}
                    </p>
                  </div>
                  <StatusPill :tone="m.passed ? 'success' : 'danger'">
                    {{ `${m.passed ? "PASS" : "FAIL"} (${m.score ?? "-"})` }}
                  </StatusPill>
                </div>
              </div>
            </div>
          </div>

          <div
            v-if="
              Array.isArray((rc.results as any)?.tool_events) &&
              (rc.results as any).tool_events.length
            "
            class="p-2.5 rounded bg-white dark:bg-dark-900 border border-gray-200/70 dark:border-dark-700 space-y-1.5"
          >
            <div class="font-semibold text-gray-600 dark:text-dark-300">
              白盒工具调用链 ({{ (rc.results as any).tool_events.length }} 步)
            </div>
            <div class="flex flex-wrap gap-1.5">
              <span
                v-for="(te, tidx) in (rc.results as any).tool_events"
                :key="tidx"
                class="px-2 py-0.5 rounded border font-mono text-[11px]"
                :class="
                  te.status === 'executed'
                    ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                    : te.status === 'blocked'
                      ? 'bg-amber-50 border-amber-200 text-amber-700'
                      : 'bg-rose-50 border-rose-200 text-rose-700'
                "
              >
                {{ te.name }} [{{ te.status }}]
              </span>
            </div>
          </div>

          <div
            v-if="(rc.results as any)?.simulation"
            class="p-2.5 rounded bg-indigo-50/40 dark:bg-indigo-950/20 border border-indigo-200/70 dark:border-indigo-900/50 space-y-1 text-[11px]"
          >
            <div class="font-semibold text-indigo-700 dark:text-indigo-300">
              动态博弈与中断协商轴 (user_mode={{
                (rc.results as any).simulation.user_mode
              }}
              · 停机原因={{ (rc.results as any).simulation.stop_reason }})
            </div>
            <div class="text-gray-600 dark:text-dark-300 font-mono">
              澄清表单
              {{
                ((rc.results as any).simulation.clarification_rounds || [])
                  .length
              }}
              轮 · Plan 审阅
              {{
                ((rc.results as any).simulation.plan_review_rounds || []).length
              }}
              轮 · 工具审批
              {{
                ((rc.results as any).simulation.approval_decisions || []).length
              }}
              次 · 延迟夹具
              {{
                ((rc.results as any).simulation.injected_fixtures || []).length
              }}
              批 · 事实披露
              {{
                ((rc.results as any).simulation.disclosed_events || []).length
              }}
              条
            </div>
          </div>

          <div
            v-if="rc.latest_review"
            class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-md border border-gray-200/80 dark:border-dark-700 bg-white/70 dark:bg-dark-900/50 text-[11px]"
          >
            <div class="flex flex-wrap items-center gap-2 min-w-0">
              <StatusPill
                :tone="
                  rc.latest_review.human_verdict === 'pass'
                    ? 'success'
                    : 'danger'
                "
              >
                当前 L3 标定：{{
                  rc.latest_review.human_verdict === "pass" ? "通过" : "失败"
                }}
              </StatusPill>
              <span
                v-if="rc.latest_review.aligned_with_judge !== null"
                class="text-gray-500"
              >
                {{
                  rc.latest_review.aligned_with_judge
                    ? "与裁判一致"
                    : "人工纠偏（与裁判不一致）"
                }}
              </span>
              <span
                v-if="rc.latest_review.reason"
                class="text-gray-700 dark:text-dark-200 truncate"
                :title="rc.latest_review.reason"
              >
                理由：{{ rc.latest_review.reason }}
              </span>
            </div>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="handleDeleteReview(rc)"
            >
              撤销标定
            </BaseButton>
          </div>

          <div
            class="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-gray-200/70 dark:border-dark-700"
          >
            <span class="text-gray-500">L3 人工抽检标定:</span>
            <div class="w-56">
              <BaseInput
                :model-value="reviewNotes[rc.id] ?? ''"
                placeholder="填写人工复核说明..."
                @update:model-value="(v) => (reviewNotes[rc.id] = v)"
              />
            </div>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="handleSubmitReview(rc, 'pass')"
            >
              {{ rc.latest_review ? "改标为通过" : "标为通过" }}
            </BaseButton>
            <BaseButton
              size="sm"
              variant="danger"
              @click="handleSubmitReview(rc, 'fail')"
            >
              {{ rc.latest_review ? "改标为失败" : "标为失败" }}
            </BaseButton>
          </div>
          <div
            class="flex flex-wrap items-center justify-end gap-2 text-[11px]"
          >
            <span class="text-gray-500">纠偏沉淀:</span>
            <div class="w-48">
              <BaseSelect
                :model-value="selectedPromoteMetric(rc)"
                :options="caseL2MetricOptions(rc)"
                @update:model-value="(v) => (promoteMetricByCase[rc.id] = v)"
              />
            </div>
            <div class="w-36">
              <BaseSelect
                :model-value="selectedPromoteTier(rc)"
                :options="promoteTierOptions"
                @update:model-value="(v) => (promoteTierByCase[rc.id] = v)"
              />
            </div>
            <BaseButton
              size="sm"
              variant="secondary"
              :disabled="!(reviewNotes[rc.id] ?? '').trim()"
              title="请先在上方填写复核/判定理由，再沉淀为 L2 Few-shot 标尺"
              data-testid="promote-few-shot-btn"
              @click="handlePromoteFewShot(rc)"
            >
              📌 沉淀为 L2 标尺
            </BaseButton>
          </div>
          <div class="text-right text-[11px] text-gray-400">
            沉淀写入草稿题库，前往「考题表格汇总 →
            高级配置」可查看/编辑/删除，「冻结发布」新版本后生效
          </div>
          <div
            v-if="localFeedbacks[rc.id]"
            class="text-right text-[11px] font-medium text-emerald-600 dark:text-emerald-400"
          >
            {{ localFeedbacks[rc.id] }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
