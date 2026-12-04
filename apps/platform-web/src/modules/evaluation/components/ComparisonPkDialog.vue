<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import * as echarts from "echarts";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseIcon from "@/components/base/BaseIcon.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import MultiRunMatrixOverview from "@/modules/evaluation/components/MultiRunMatrixOverview.vue";
import { buildRunSelectLabel } from "@/modules/evaluation/utils/runMetrics";
import { buildMlflowTraceUrl } from "@/services/observability/langfuse-url";
import type {
  CompareDiffCaseItem,
  CompareRunsResult,
  CompareSidePayload,
  CompareToolEventItem,
  EvalRunItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  comparison: CompareRunsResult | null;
  runs?: EvalRunItem[];
  selectedRunIds?: string[];
}>();

const emit = defineEmits<{
  close: [];
  switchCompare: [baselineId: string, candidateId: string];
  openDiagnosis: [candidateRunId: string, baselineRunId: string];
}>();

const activeTab = ref<"macro" | "cases" | "perf">("macro");
const radarMode = ref<"perf" | "metrics">("perf");
const caseFilter = ref<"all" | "regressed" | "improved" | "unchanged">("all");
const searchText = ref("");
const expandedCaseIds = ref<Record<string, boolean>>({});
const sameSuiteOnly = ref(false);
const blindMode = ref(false);
const blindRevealed = ref(false);
const blindSwapMap = ref<Record<string, boolean>>({});
const blindVotes = ref<Record<string, "A" | "B" | "tie">>({});
const chartEl = ref<HTMLElement | null>(null);
let chart: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;

const matrixRuns = computed(() => {
  const ids = props.selectedRunIds ?? [];
  if (ids.length < 3 || !props.runs?.length) return [];
  const byId = new Map(props.runs.map((r) => [r.id, r]));
  return ids
    .map((id) => byId.get(id))
    .filter((r): r is EvalRunItem => Boolean(r));
});

const runSelectOptions = computed(() => {
  const list = props.runs ?? [];
  const baseSuiteId = props.comparison?.baseline.suite_id;
  const filtered =
    sameSuiteOnly.value && baseSuiteId
      ? list.filter((r) => r.suite_id === baseSuiteId)
      : list;
  const sorted = [...filtered].sort((a, b) => {
    const aSame = baseSuiteId && a.suite_id === baseSuiteId ? 0 : 1;
    const bSame = baseSuiteId && b.suite_id === baseSuiteId ? 0 : 1;
    if (aSame !== bSame) return aSame - bSame;
    return (b.created_at ?? "").localeCompare(a.created_at ?? "");
  });
  return sorted.map((r) => ({
    label: buildRunSelectLabel(r),
    value: r.id,
  }));
});

const isSameRunComparison = computed(
  () =>
    Boolean(props.comparison) &&
    props.comparison!.baseline.id === props.comparison!.candidate.id,
);

function caseRowKey(item: CompareDiffCaseItem): string {
  return `${item.case_key}-${item.attempt_idx}`;
}

const allDiffCases = computed(() => {
  if (!props.comparison) return [];
  const rows = [
    ...props.comparison.regressed.map((item) => ({
      ...item,
      diffType: "regressed" as const,
    })),
    ...props.comparison.improved.map((item) => ({
      ...item,
      diffType: "improved" as const,
    })),
    ...props.comparison.unchanged.map((item) => ({
      ...item,
      diffType: "unchanged" as const,
    })),
  ];
  const byTab =
    blindMode.value && !blindRevealed.value
      ? [...rows].sort((a, b) => a.case_key.localeCompare(b.case_key))
      : caseFilter.value === "all"
        ? rows
        : rows.filter((r) => r.diffType === caseFilter.value);
  const kw = searchText.value.trim().toLowerCase();
  if (!kw) return byTab;
  return byTab.filter(
    (r) =>
      r.case_key.toLowerCase().includes(kw) ||
      (r.question ?? "").toLowerCase().includes(kw),
  );
});

watch(
  () => props.comparison,
  (cmp) => {
    blindMode.value = false;
    blindRevealed.value = false;
    blindSwapMap.value = {};
    blindVotes.value = {};
    if (!cmp) {
      expandedCaseIds.value = {};
      return;
    }
    // 若仅有少数退化题（<= 2），默认展开第 1 道退化题方便开屏即查
    const firstReg = cmp.regressed[0];
    expandedCaseIds.value = firstReg ? { [caseRowKey(firstReg)]: true } : {};
    const hasSubMetrics =
      Object.keys(cmp.macro_summary?.metric_diffs ?? {}).length >= 3;
    radarMode.value = hasSubMetrics ? "metrics" : "perf";
  },
  { immediate: true },
);

const baseSummary = computed(
  () =>
    (props.comparison?.baseline.summary_metrics ?? {}) as Record<string, any>,
);
const candSummary = computed(
  () =>
    (props.comparison?.candidate.summary_metrics ?? {}) as Record<string, any>,
);

const winTieLoss = computed(() => {
  const backend = props.comparison?.macro_summary?.win_tie_loss;
  if (backend) return backend;
  const counts = props.comparison?.counts;
  return {
    total_cases:
      (counts?.regressed ?? 0) +
      (counts?.improved ?? 0) +
      (counts?.unchanged ?? 0),
    candidate_won: counts?.improved ?? 0,
    baseline_won: counts?.regressed ?? 0,
    tie: counts?.unchanged ?? 0,
    regressed: counts?.regressed ?? 0,
    improved: counts?.improved ?? 0,
  };
});

const metricDiffEntries = computed(() => {
  const raw = props.comparison?.macro_summary?.metric_diffs ?? {};
  return Object.entries(raw).map(([name, d]) => ({
    name,
    ...d,
  }));
});

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function pctLabel(v: unknown): string {
  const n = num(v);
  return n !== null ? `${Math.round(n * 1000) / 10}%` : "-";
}

function msLabel(v: unknown): string {
  const n = num(v);
  return n !== null ? `${Math.round(n)} ms` : "-- (未记录)";
}

function fmtUsd(v: unknown): string {
  const n = num(v);
  if (n === null || n === 0) return "$0.0000";
  return `$${n.toFixed(6)}`;
}

const scorePair = computed(() => {
  const b = num(
    baseSummary.value.overall_score ?? baseSummary.value.tsr_pass_at_1,
  );
  const c = num(
    candSummary.value.overall_score ?? candSummary.value.tsr_pass_at_1,
  );
  const delta =
    b !== null && c !== null ? Math.round((c - b) * 1000) / 10 : null;
  return { b, c, delta };
});

const passRatePair = computed(() => {
  const b = num(baseSummary.value.tsr_pass_at_1);
  const c = num(candSummary.value.tsr_pass_at_1);
  const delta =
    b !== null && c !== null ? Math.round((c - b) * 1000) / 10 : null;
  return { b, c, delta };
});

const engineeringAdvice = computed(() => {
  if (!props.comparison) return null;
  if (isSameRunComparison.value) {
    return {
      tone: "warning" as const,
      text: "当前左右选择了同一场打擂记录，请在右上角下拉框切换另一场历史批次或同矩阵对照模型查看真实差异。",
    };
  }
  const diffPts = scorePair.value.delta;
  const regCount = props.comparison.counts.regressed;
  const impCount = props.comparison.counts.improved;
  const parts: string[] = [];
  if (diffPts !== null) {
    if (diffPts > 0) parts.push(`【质量提升】对比组综合分领先 +${diffPts} 分`);
    else if (diffPts < 0)
      parts.push(`【质量明显退化】对比组综合分落后 ${diffPts} 分`);
    else parts.push("【综合分持平】两组整体得分接近");
  }
  const bP95 = num(baseSummary.value.ttft_ms?.p95);
  const cP95 = num(candSummary.value.ttft_ms?.p95);
  if (bP95 !== null && cP95 !== null) {
    const dMs = Math.round(cP95 - bP95);
    parts.push(
      dMs <= 0
        ? `首字延迟 TTFT P95 优化 ${Math.abs(dMs)} ms`
        : `首字延迟 TTFT P95 变慢 +${dMs} ms`,
    );
  }
  if (regCount > 0) {
    parts.push(
      `检测到 ${regCount} 道题目退化，建议切至「用例胜负榜」逐题核查工具链差异与裁判扣分理由`,
    );
  } else if (impCount > 0) {
    parts.push(`共有 ${impCount} 道题目实现优化突破，0 道退化`);
  }
  return {
    tone: regCount > 0 ? ("warning" as const) : ("success" as const),
    text:
      parts.join("；") || "已完成两场评测全量对比，可切换页签查看详细差异。",
  };
});

const macroRows = computed(() => {
  const b = baseSummary.value;
  const c = candSummary.value;
  const pctDelta = (bv: unknown, cv: unknown, higherBetter = true) => {
    const bn = num(bv);
    const cn = num(cv);
    if (bn === null || cn === null) return { text: "-", cls: "text-gray-400" };
    const d = Math.round((cn - bn) * 1000) / 10;
    if (d === 0) return { text: "0%", cls: "text-gray-500" };
    const good = higherBetter ? d > 0 : d < 0;
    return {
      text: `${d > 0 ? "+" : ""}${d}%`,
      cls: good
        ? "text-emerald-600 font-semibold"
        : "text-rose-600 font-semibold",
    };
  };
  const msDelta = (bv: unknown, cv: unknown) => {
    const bn = num(bv);
    const cn = num(cv);
    if (bn === null || cn === null) return { text: "-", cls: "text-gray-400" };
    const d = Math.round(cn - bn);
    if (d === 0) return { text: "0 ms", cls: "text-gray-500" };
    return {
      text: `${d > 0 ? "+" : ""}${d} ms`,
      cls:
        d < 0
          ? "text-emerald-600 font-semibold"
          : "text-rose-600 font-semibold",
    };
  };
  return [
    {
      label: "综合质量评分",
      base: pctLabel(b.overall_score ?? b.tsr_pass_at_1),
      cand: pctLabel(c.overall_score ?? c.tsr_pass_at_1),
      delta: pctDelta(
        b.overall_score ?? b.tsr_pass_at_1,
        c.overall_score ?? c.tsr_pass_at_1,
        true,
      ),
    },
    {
      label: "任务达成率 TSR / Pass@1",
      base: pctLabel(b.tsr_pass_at_1),
      cand: pctLabel(c.tsr_pass_at_1),
      delta: pctDelta(b.tsr_pass_at_1, c.tsr_pass_at_1, true),
    },
    {
      label: "L1 硬规则通过率",
      base: pctLabel(b.l1_pass_rate),
      cand: pctLabel(c.l1_pass_rate),
      delta: pctDelta(b.l1_pass_rate, c.l1_pass_rate, true),
    },
    {
      label: "工具死循环率",
      base: pctLabel(b.loop_rate ?? 0),
      cand: pctLabel(c.loop_rate ?? 0),
      delta: pctDelta(b.loop_rate ?? 0, c.loop_rate ?? 0, false),
    },
    {
      label: "TTFT 首字延迟 P50 / P95",
      base: `${b.ttft_ms?.p50 ?? "-"} / ${b.ttft_ms?.p95 ?? "-"} ms`,
      cand: `${c.ttft_ms?.p50 ?? "-"} / ${c.ttft_ms?.p95 ?? "-"} ms`,
      delta: msDelta(b.ttft_ms?.p95, c.ttft_ms?.p95),
    },
    {
      label: "Agent 单题端到端均耗",
      base: msLabel(b.duration_ms?.avg ?? b.duration_ms?.p50),
      cand: msLabel(c.duration_ms?.avg ?? c.duration_ms?.p50),
      delta: msDelta(
        b.duration_ms?.avg ?? b.duration_ms?.p50,
        c.duration_ms?.avg ?? c.duration_ms?.p50,
      ),
    },
    {
      label: "全量 Token / 预估费用",
      base: `${b.token_usage?.total_tokens ?? "--"} tok · ${fmtUsd(b.total_cost_usd)}`,
      cand: `${c.token_usage?.total_tokens ?? "--"} tok · ${fmtUsd(c.total_cost_usd)}`,
      delta: { text: "-", cls: "text-gray-400" },
    },
  ];
});

function sidePerfStats(sideRun: EvalRunItem, summary: Record<string, any>) {
  const tb = (summary.timing_breakdown ?? {}) as Record<string, any>;
  const avgMs =
    num(tb.agent_duration_ms?.avg) ??
    num(summary.duration_ms?.avg) ??
    num(summary.duration_ms?.p50);
  const p50Gen = num(tb.generation_ms?.p50);
  const avgGen = num(tb.generation_ms?.avg);
  const avgJudge = num(tb.judge_ms?.avg);
  const tok = (summary.token_usage ?? {}) as Record<string, unknown>;
  const bd = (summary.error_breakdown ?? {}) as Record<string, number>;
  return {
    graphId: sideRun.target_graph_id,
    modelName: sideRun.target_model_name || sideRun.target_graph_id,
    avgMs,
    ttftP50: num(summary.ttft_ms?.p50),
    ttftP95: num(summary.ttft_ms?.p95),
    ttftP99: num(summary.ttft_ms?.p99),
    genAvg: avgGen ?? p50Gen,
    judgeAvg: avgJudge,
    totalDurationMs:
      avgMs !== null && num(summary.total_cases) !== null
        ? Math.round(avgMs * Number(summary.total_cases))
        : null,
    agentTokens: num(tok.agent_tokens),
    judgeTokens: num(tok.judge_tokens),
    totalTokens: num(tok.total_tokens),
    totalCost: num(summary.total_cost_usd),
    loopRate: num(summary.loop_rate),
    errorsTotal:
      (bd.fail ?? 0) + (bd.runtime_error ?? 0) + (bd.eval_error ?? 0),
    breakdown: bd,
  };
}

const basePerf = computed(() =>
  props.comparison
    ? sidePerfStats(props.comparison.baseline, baseSummary.value)
    : null,
);
const candPerf = computed(() =>
  props.comparison
    ? sidePerfStats(props.comparison.candidate, candSummary.value)
    : null,
);

function renderRadar() {
  if (!chartEl.value || !props.comparison || activeTab.value !== "macro")
    return;
  const width = chartEl.value.clientWidth;
  const height = chartEl.value.clientHeight;
  if (width === 0 || height === 0) return;
  if (chart && (chart.isDisposed() || chart.getWidth() === 0)) {
    chart.dispose();
    chart = null;
  }
  if (!chart) {
    chart = echarts.init(chartEl.value);
  }
  const b = baseSummary.value;
  const c = candSummary.value;
  const toPct = (v: unknown) =>
    typeof v === "number" ? Math.round(v * 100) : 0;
  const ttftScore = (p95: unknown) =>
    typeof p95 === "number"
      ? Math.max(10, 100 - Math.min(90, Math.round(p95 / 350)))
      : 75;

  const subMetrics = metricDiffEntries.value.slice(0, 6);
  const useSubMetrics = radarMode.value === "metrics" && subMetrics.length >= 3;

  const indicator = useSubMetrics
    ? subMetrics.map((m) => ({ name: m.name, max: 100 }))
    : [
        { name: "任务达成 TSR", max: 100 },
        { name: "L1 规则通过", max: 100 },
        { name: "无死循环率", max: 100 },
        { name: "TTFT 响应", max: 100 },
        { name: "综合评分", max: 100 },
      ];

  const baseValues = useSubMetrics
    ? subMetrics.map((m) => toPct(m.baseline ?? 0))
    : [
        toPct(b.tsr_pass_at_1),
        toPct(b.l1_pass_rate),
        Math.max(0, 100 - toPct(b.loop_rate)),
        ttftScore(b.ttft_ms?.p95),
        toPct(b.overall_score ?? b.tsr_pass_at_1),
      ];

  const candValues = useSubMetrics
    ? subMetrics.map((m) => toPct(m.candidate ?? 0))
    : [
        toPct(c.tsr_pass_at_1),
        toPct(c.l1_pass_rate),
        Math.max(0, 100 - toPct(c.loop_rate)),
        ttftScore(c.ttft_ms?.p95),
        toPct(c.overall_score ?? c.tsr_pass_at_1),
      ];

  chart.setOption(
    {
      tooltip: { trigger: "item" },
      legend: { bottom: 0, data: ["基线版本", "候选版本"] },
      radar: {
        radius: "52%",
        center: ["50%", "46%"],
        axisNameGap: 10,
        axisName: {
          fontSize: 11,
          lineHeight: 14,
          formatter: (val?: string) =>
            val && val.length > 14
              ? `${val.slice(0, 12)}\n${val.slice(12)}`
              : val || "",
        },
        indicator,
      },
      series: [
        {
          type: "radar",
          data: [
            {
              name: "基线版本",
              itemStyle: { color: "#4f46e5" },
              areaStyle: { color: "rgba(79, 70, 229, 0.14)" },
              value: baseValues,
            },
            {
              name: "候选版本",
              itemStyle: { color: "#10b981" },
              areaStyle: { color: "rgba(16, 185, 129, 0.18)" },
              value: candValues,
            },
          ],
        },
      ],
    },
    true,
  );
  chart.resize();
}

function scheduleRadarRender() {
  void nextTick().then(() => {
    requestAnimationFrame(() => {
      renderRadar();
      setTimeout(renderRadar, 220);
    });
  });
}

watch(
  () => [props.show, props.comparison, activeTab.value, radarMode.value],
  ([open, , tab]) => {
    if (open && tab === "macro") {
      scheduleRadarRender();
    }
  },
  { immediate: true },
);

watch(
  chartEl,
  (el) => {
    resizeObserver?.disconnect();
    resizeObserver = null;
    if (!el || typeof ResizeObserver === "undefined") return;
    resizeObserver = new ResizeObserver(() => {
      if (props.show && activeTab.value === "macro") {
        renderRadar();
      }
    });
    resizeObserver.observe(el);
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  chart?.dispose();
  chart = null;
});

function swapBaselineAndCandidate() {
  if (!props.comparison) return;
  emit(
    "switchCompare",
    props.comparison.candidate.id,
    props.comparison.baseline.id,
  );
}

function onSelectBaseline(id: string) {
  if (!props.comparison || !id) return;
  emit("switchCompare", id, props.comparison.candidate.id);
}

function onSelectCandidate(id: string) {
  if (!props.comparison || !id) return;
  emit("switchCompare", props.comparison.baseline.id, id);
}

function toggleCaseRow(item: CompareDiffCaseItem) {
  const k = caseRowKey(item);
  expandedCaseIds.value[k] = !expandedCaseIds.value[k];
}

function expandAllCases(expand: boolean) {
  const next: Record<string, boolean> = {};
  if (expand) {
    for (const item of allDiffCases.value) {
      next[caseRowKey(item)] = true;
    }
  }
  expandedCaseIds.value = next;
}

function hasAnyToolActivity(item: CompareDiffCaseItem): boolean {
  const td = item.tool_diff;
  if (td && (td.baseline_count > 0 || td.candidate_count > 0)) return true;
  return (
    Boolean(item.baseline?.tool_events?.length) ||
    Boolean(item.candidate?.tool_events?.length)
  );
}

function toolPillClass(
  ev: CompareToolEventItem,
  sharedTools: string[],
  side: "base" | "cand",
): string {
  if (ev.status !== "executed") {
    return "bg-rose-50 border-rose-200 text-rose-700 dark:bg-rose-950/30 dark:border-rose-800 dark:text-rose-300";
  }
  if (sharedTools.includes(ev.name)) {
    return "bg-gray-50 border-gray-200 text-gray-700 dark:bg-dark-800 dark:border-dark-700 dark:text-dark-200";
  }
  return side === "base"
    ? "bg-indigo-50 border-indigo-300 text-indigo-700 font-semibold dark:bg-indigo-950/40 dark:border-indigo-700 dark:text-indigo-300"
    : "bg-emerald-50 border-emerald-300 text-emerald-700 font-semibold dark:bg-emerald-950/40 dark:border-emerald-700 dark:text-emerald-300";
}

function openSideTrace(
  side: CompareSidePayload | null | undefined,
  projectId: string,
) {
  if (!side?.thread_id && !side?.trace_ids?.length) return;
  const url = buildMlflowTraceUrl(side.trace_ids?.[0] || "", {
    threadId: side.thread_id || undefined,
    projectId,
    view: side.trace_ids?.[0] ? "trace" : "sessions",
  });
  if (url) window.open(url, "_blank", "noopener");
}

function maxBarWidth(val: number | null, other: number | null): string {
  if (val === null) return "0%";
  const top = Math.max(val, other ?? 0, 1);
  return `${Math.max(8, Math.round((val / top) * 100))}%`;
}

const isBlindMasked = computed(() => blindMode.value && !blindRevealed.value);

const blindTotalCases = computed(() => {
  const c = props.comparison;
  if (!c) return 0;
  return c.regressed.length + c.improved.length + c.unchanged.length;
});

const blindVotedCount = computed(() => Object.keys(blindVotes.value).length);

const blindTally = computed(() => {
  let baselineWon = 0;
  let candidateWon = 0;
  let tie = 0;
  for (const [key, vote] of Object.entries(blindVotes.value)) {
    if (vote === "tie") {
      tie += 1;
      continue;
    }
    const swapped = Boolean(blindSwapMap.value[key]);
    if ((vote === "A" && !swapped) || (vote === "B" && swapped)) {
      baselineWon += 1;
    } else {
      candidateWon += 1;
    }
  }
  return {
    baselineWon,
    candidateWon,
    tie,
    totalVoted: baselineWon + candidateWon + tie,
  };
});

function shuffleBlindPairs() {
  const c = props.comparison;
  if (!c) return;
  const map: Record<string, boolean> = {};
  for (const item of [...c.regressed, ...c.improved, ...c.unchanged]) {
    map[caseRowKey(item)] = Math.random() < 0.5;
  }
  blindSwapMap.value = map;
  blindVotes.value = {};
  blindRevealed.value = false;
}

function toggleBlindMode() {
  if (!blindMode.value) {
    blindMode.value = true;
    activeTab.value = "cases";
    caseFilter.value = "all";
    shuffleBlindPairs();
  } else {
    blindMode.value = false;
    blindRevealed.value = false;
  }
}

function setBlindVote(key: string, choice: "A" | "B" | "tie") {
  if (blindRevealed.value) return;
  blindVotes.value = { ...blindVotes.value, [key]: choice };
}

type PkSideColumn = {
  slot: "left" | "right";
  blindSlot: "A" | "B";
  role: "baseline" | "candidate";
  headerTitle: string;
  cardClass: string;
  headerTextClass: string;
  status: string | null | undefined;
  score: number | null | undefined;
  payload: CompareSidePayload | null | undefined;
  targetProjectId: string;
  uniqueCount: number;
  uniqueLabel: "A独占" | "B独占";
  toolDiffSide: "base" | "cand";
};

function sideColumns(item: CompareDiffCaseItem): PkSideColumn[] {
  const c = props.comparison;
  if (!c) return [];
  const key = caseRowKey(item);
  const swapped = Boolean(blindMode.value && blindSwapMap.value[key]);
  const masked = isBlindMasked.value;
  const baseModel = c.baseline.target_model_name || c.baseline.target_graph_id;
  const candModel =
    c.candidate.target_model_name || c.candidate.target_graph_id;

  const baseRaw = {
    role: "baseline" as const,
    runSlice: c.baseline.id.slice(0, 6),
    modelLabel: baseModel,
    status: item.baseline_status,
    score: item.baseline_score,
    payload: item.baseline,
    targetProjectId: c.baseline.target_project_id,
    uniqueCount: item.tool_diff?.baseline_unique_tools.length ?? 0,
    uniqueLabel: "A独占" as const,
    toolDiffSide: "base" as const,
  };
  const candRaw = {
    role: "candidate" as const,
    runSlice: c.candidate.id.slice(0, 6),
    modelLabel: candModel,
    status: item.candidate_status,
    score: item.candidate_score,
    payload: item.candidate,
    targetProjectId: c.candidate.target_project_id,
    uniqueCount: item.tool_diff?.candidate_unique_tools.length ?? 0,
    uniqueLabel: "B独占" as const,
    toolDiffSide: "cand" as const,
  };

  const ordered = swapped ? [candRaw, baseRaw] : [baseRaw, candRaw];
  return ordered.map((raw, idx) => {
    const slot: "left" | "right" = idx === 0 ? "left" : "right";
    const blindSlot: "A" | "B" = idx === 0 ? "A" : "B";
    const headerTitle = masked
      ? `方案 ${blindSlot} (盲评已隐藏模型)`
      : blindMode.value
        ? `方案 ${blindSlot} · ${raw.role === "baseline" ? "基线" : "对比"} (#${raw.runSlice} · ${raw.modelLabel}) · ${pctLabel(raw.score)}`
        : `${raw.role === "baseline" ? "基线" : "对比"} (#${raw.runSlice}) · ${pctLabel(raw.score)}`;
    const cardClass = masked
      ? "border-slate-200 dark:border-dark-700 bg-slate-50/40 dark:bg-dark-800/40"
      : raw.role === "baseline"
        ? "border-indigo-200/80 dark:border-indigo-900/60 bg-indigo-50/20 dark:bg-indigo-950/10"
        : "border-emerald-200/80 dark:border-emerald-900/60 bg-emerald-50/20 dark:bg-emerald-950/10";
    const headerTextClass = masked
      ? "text-slate-700 dark:text-dark-200"
      : raw.role === "baseline"
        ? "text-indigo-700 dark:text-indigo-300"
        : "text-emerald-700 dark:text-emerald-300";
    return {
      slot,
      blindSlot,
      role: raw.role,
      headerTitle,
      cardClass,
      headerTextClass,
      status: raw.status,
      score: raw.score,
      payload: raw.payload,
      targetProjectId: raw.targetProjectId,
      uniqueCount: raw.uniqueCount,
      uniqueLabel: raw.uniqueLabel,
      toolDiffSide: raw.toolDiffSide,
    };
  });
}
</script>

<template>
  <BaseDialog
    :show="show"
    title="评测多维横向对撞与回溯工坊 (Head-to-Head PK)"
    width="full"
    @close="emit('close')"
  >
    <div v-if="comparison" class="space-y-4">
      <!-- 顶部上下文信息条 -->
      <div
        class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-gray-100 dark:border-dark-800"
      >
        <div class="flex flex-wrap items-center gap-2 text-xs text-gray-500">
          <StatusPill :tone="comparison.compatible ? 'success' : 'warning'">
            {{
              comparison.compatible ? "同冻结版本可比" : "跨版本注意口径差异"
            }}
          </StatusPill>
          <template v-if="isBlindMasked">
            <span
              data-testid="blind-pk-masked-status"
              class="font-medium text-amber-700 dark:text-amber-300"
            >
              🕶️ 盲评进行中：已隐藏模型名称、Run
              ID、裁判分与胜负标签（每题随机互换左右位置）
            </span>
          </template>
          <template v-else>
            <span class="font-medium text-indigo-700 dark:text-indigo-300">
              基线 #{{ comparison.baseline.id.slice(0, 8) }} ({{
                comparison.baseline.target_model_name ||
                comparison.baseline.target_graph_id
              }})
            </span>
            <span class="font-bold text-gray-400">VS</span>
            <span class="font-medium text-emerald-700 dark:text-emerald-300">
              对比 #{{ comparison.candidate.id.slice(0, 8) }} ({{
                comparison.candidate.target_model_name ||
                comparison.candidate.target_graph_id
              }})
            </span>
            <span class="text-rose-600 font-semibold">
              退化: {{ comparison.counts.regressed }}
            </span>
            <span class="text-emerald-600 font-semibold">
              提升: {{ comparison.counts.improved }}
            </span>
            <span>持平: {{ comparison.counts.unchanged }}</span>
          </template>
        </div>

        <div class="flex items-center gap-2">
          <BaseButton
            v-if="!isSameRunComparison"
            size="sm"
            data-testid="toggle-blind-pk-btn"
            :variant="blindMode ? 'primary' : 'secondary'"
            @click="toggleBlindMode"
          >
            {{ blindMode ? "退出盲评模式" : "🕶️ A/B 盲评对比" }}
          </BaseButton>
          <BaseButton
            v-if="!isSameRunComparison && !isBlindMasked"
            size="sm"
            variant="primary"
            @click="
              emit(
                'openDiagnosis',
                comparison.candidate.id,
                comparison.baseline.id,
              )
            "
          >
            🩺 AI 诊断分析 PK 退化
          </BaseButton>
          <BaseButton
            v-if="!isBlindMasked"
            size="sm"
            variant="secondary"
            @click="swapBaselineAndCandidate"
          >
            <BaseIcon name="refresh" size="xs" />
            <span class="ml-1">对调基准</span>
          </BaseButton>
        </div>
      </div>

      <!-- 多模型矩阵同屏榜（选入 3～4 场时显示，盲评未揭晓前隐藏防泄题） -->
      <MultiRunMatrixOverview
        v-if="!isBlindMasked"
        :runs="matrixRuns"
        :baseline-id="comparison.baseline.id"
        :candidate-id="comparison.candidate.id"
        @set-baseline="onSelectBaseline"
        @set-candidate="onSelectCandidate"
      />

      <!-- 工程诊断建议横幅（盲评未揭晓前隐藏防泄题） -->
      <div
        v-if="engineeringAdvice && !isBlindMasked"
        class="rounded-xl px-4 py-2.5 text-xs flex items-start gap-2 border"
        :class="
          engineeringAdvice.tone === 'warning'
            ? 'bg-amber-50/80 dark:bg-amber-950/30 border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200'
            : 'bg-emerald-50/80 dark:bg-emerald-950/30 border-emerald-200 dark:border-emerald-800 text-emerald-900 dark:text-emerald-200'
        "
      >
        <span class="font-semibold shrink-0">工程诊断建议：</span>
        <span>{{ engineeringAdvice.text }}</span>
      </div>

      <!-- 页签导航 + 左右对比切换器 -->
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div
          class="inline-flex rounded-lg border border-gray-200 dark:border-dark-700 p-0.5 text-xs bg-gray-50 dark:bg-dark-800"
        >
          <button
            v-if="!isBlindMasked"
            type="button"
            class="px-3 py-1.5 rounded-md font-medium transition cursor-pointer"
            :class="
              activeTab === 'macro'
                ? 'bg-primary-600 text-white shadow-sm'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'macro'"
          >
            宏观概览对决
          </button>
          <button
            type="button"
            class="px-3 py-1.5 rounded-md font-medium transition cursor-pointer"
            :class="
              activeTab === 'cases'
                ? 'bg-primary-600 text-white shadow-sm'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'cases'"
          >
            用例胜负榜 (Side-by-Side Diff ·
            {{
              comparison.counts.regressed +
              comparison.counts.improved +
              comparison.counts.unchanged
            }})
          </button>
          <button
            v-if="!isBlindMasked"
            type="button"
            class="px-3 py-1.5 rounded-md font-medium transition cursor-pointer"
            :class="
              activeTab === 'perf'
                ? 'bg-primary-600 text-white shadow-sm'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'perf'"
          >
            性能与时延剖析
          </button>
        </div>

        <div
          v-if="runSelectOptions.length && !isBlindMasked"
          class="flex flex-wrap items-center gap-2 text-xs"
        >
          <label
            class="inline-flex items-center gap-1 text-[11px] text-gray-500 cursor-pointer"
          >
            <input v-model="sameSuiteOnly" type="checkbox" class="rounded" />
            <span>仅同题库</span>
          </label>
          <span class="text-gray-500">基准:</span>
          <div class="w-60">
            <BaseSelect
              :model-value="comparison.baseline.id"
              :options="runSelectOptions"
              @update:model-value="onSelectBaseline"
            />
          </div>
          <span class="font-semibold text-gray-400">VS</span>
          <span class="text-gray-500">对比:</span>
          <div class="w-60">
            <BaseSelect
              :model-value="comparison.candidate.id"
              :options="runSelectOptions"
              @update:model-value="onSelectCandidate"
            />
          </div>
        </div>
      </div>

      <!-- Tab 1: 4联战局KPI + 雷达图 + 效能与子指标差分矩阵 -->
      <div v-if="activeTab === 'macro'" class="space-y-4">
        <div
          data-testid="pk-macro-kpi-cards"
          class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs"
        >
          <div
            class="p-3.5 rounded-xl bg-gray-50/80 dark:bg-dark-800/60 border border-gray-200/80 dark:border-dark-700"
          >
            <div class="text-gray-500">综合得分对撞</div>
            <div class="flex items-baseline gap-2 mt-1.5">
              <span class="text-xl font-bold font-mono">
                {{ pctLabel(scorePair.c) }}
              </span>
              <span class="text-[11px] text-gray-400 font-mono">
                vs {{ pctLabel(scorePair.b) }}
              </span>
            </div>
            <div
              class="mt-1.5 font-semibold font-mono"
              :class="
                (scorePair.delta ?? 0) >= 0
                  ? 'text-emerald-600'
                  : 'text-rose-600'
              "
            >
              {{
                scorePair.delta !== null
                  ? `${scorePair.delta >= 0 ? "+" : ""}${scorePair.delta}% (${scorePair.delta >= 0 ? "增益" : "落后"})`
                  : "-"
              }}
            </div>
          </div>

          <div
            class="p-3.5 rounded-xl bg-gray-50/80 dark:bg-dark-800/60 border border-gray-200/80 dark:border-dark-700"
          >
            <div class="text-gray-500">业务通过率对撞 (TSR)</div>
            <div class="flex items-baseline gap-2 mt-1.5">
              <span class="text-xl font-bold font-mono">
                {{ pctLabel(passRatePair.c) }}
              </span>
              <span class="text-[11px] text-gray-400 font-mono">
                vs {{ pctLabel(passRatePair.b) }}
              </span>
            </div>
            <div
              class="mt-1.5 font-semibold font-mono"
              :class="
                (passRatePair.delta ?? 0) >= 0
                  ? 'text-emerald-600'
                  : 'text-rose-600'
              "
            >
              {{
                passRatePair.delta !== null
                  ? `${passRatePair.delta >= 0 ? "+" : ""}${passRatePair.delta}% (${passRatePair.delta >= 0 ? "领先" : "下滑"})`
                  : "-"
              }}
            </div>
          </div>

          <div
            class="p-3.5 rounded-xl bg-gray-50/80 dark:bg-dark-800/60 border border-gray-200/80 dark:border-dark-700"
          >
            <div class="text-gray-500">胜负平战况 (Win / Tie / Loss)</div>
            <div class="flex items-center gap-3 mt-1.5 font-mono">
              <span class="text-lg font-bold text-emerald-600">
                {{ winTieLoss.candidate_won }}
                <span class="text-[11px] font-normal text-gray-400">胜</span>
              </span>
              <span class="text-lg font-bold text-gray-500">
                {{ winTieLoss.tie }}
                <span class="text-[11px] font-normal text-gray-400">平</span>
              </span>
              <span class="text-lg font-bold text-rose-600">
                {{ winTieLoss.baseline_won }}
                <span class="text-[11px] font-normal text-gray-400">负</span>
              </span>
            </div>
            <div class="mt-1.5 text-[11px] text-gray-500">
              共 {{ winTieLoss.total_cases }} 道题目全面对撞
            </div>
          </div>

          <div
            class="p-3.5 rounded-xl border"
            :class="
              winTieLoss.regressed > 0
                ? 'bg-amber-50/70 dark:bg-amber-950/30 border-amber-200/80 dark:border-amber-800/50'
                : 'bg-emerald-50/50 dark:bg-emerald-950/20 border-emerald-200/70 dark:border-emerald-800/50'
            "
          >
            <div class="text-gray-600 dark:text-dark-300">
              退化预警 (Regressed)
            </div>
            <div class="text-xl font-bold font-mono mt-1.5">
              {{ winTieLoss.regressed }} 道
            </div>
            <div
              class="mt-1.5 font-medium"
              :class="
                winTieLoss.regressed > 0
                  ? 'text-rose-600 dark:text-rose-400'
                  : 'text-emerald-600 dark:text-emerald-400'
              "
            >
              {{
                winTieLoss.regressed > 0
                  ? "⚠️ 存在原通过却退化的题目"
                  : "✓ 零退化用例，可安全迭代"
              }}
            </div>
          </div>
        </div>

        <div class="grid gap-4 lg:grid-cols-12 items-start">
          <div
            class="lg:col-span-5 rounded-xl border border-gray-200 dark:border-dark-700 p-4 bg-white dark:bg-dark-900"
          >
            <div class="flex items-center justify-between gap-2 mb-2">
              <span
                class="text-xs font-semibold text-gray-700 dark:text-dark-200"
              >
                多维能力对撞雷达图
              </span>
              <div
                v-if="metricDiffEntries.length >= 3"
                class="inline-flex rounded border border-gray-200 dark:border-dark-700 p-0.5 text-[11px]"
              >
                <button
                  type="button"
                  class="px-2 py-0.5 rounded cursor-pointer"
                  :class="
                    radarMode === 'metrics'
                      ? 'bg-indigo-600 text-white'
                      : 'text-gray-500'
                  "
                  @click="radarMode = 'metrics'"
                >
                  L1/L2 子指标
                </button>
                <button
                  type="button"
                  class="px-2 py-0.5 rounded cursor-pointer"
                  :class="
                    radarMode === 'perf'
                      ? 'bg-indigo-600 text-white'
                      : 'text-gray-500'
                  "
                  @click="radarMode = 'perf'"
                >
                  通用效能
                </button>
              </div>
            </div>
            <div ref="chartEl" class="w-full h-72 min-h-[288px]" />
          </div>

          <div
            class="lg:col-span-7 rounded-xl border border-gray-200 dark:border-dark-700 overflow-hidden bg-white dark:bg-dark-900 space-y-0"
          >
            <div
              class="px-4 py-2.5 bg-gray-50 dark:bg-dark-800 border-b border-gray-100 dark:border-dark-700 text-xs font-semibold"
            >
              7 维执行效能与 L1/L2 质检指标并排对比表
            </div>
            <div class="overflow-x-auto">
              <table class="w-full text-xs">
                <thead
                  class="bg-gray-50/60 dark:bg-dark-800/40 text-gray-500 border-b border-gray-100 dark:border-dark-700"
                >
                  <tr>
                    <th class="px-3 py-2 text-left font-medium">维度指标</th>
                    <th
                      class="px-3 py-2 text-right font-medium text-indigo-600"
                    >
                      基线 #{{ comparison.baseline.id.slice(0, 6) }}
                    </th>
                    <th
                      class="px-3 py-2 text-right font-medium text-emerald-600"
                    >
                      对比 #{{ comparison.candidate.id.slice(0, 6) }}
                    </th>
                    <th class="px-3 py-2 text-right font-medium">涨跌 Delta</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-100 dark:divide-dark-800">
                  <tr v-for="row in macroRows" :key="row.label">
                    <td
                      class="px-3 py-2 text-gray-700 dark:text-dark-200 font-medium"
                    >
                      {{ row.label }}
                    </td>
                    <td class="px-3 py-2 text-right font-mono">
                      {{ row.base }}
                    </td>
                    <td class="px-3 py-2 text-right font-mono">
                      {{ row.cand }}
                    </td>
                    <td
                      class="px-3 py-2 text-right font-mono"
                      :class="row.delta.cls"
                    >
                      {{ row.delta.text }}
                    </td>
                  </tr>
                  <tr
                    v-for="md in metricDiffEntries"
                    :key="`md-${md.name}`"
                    class="bg-indigo-50/15 dark:bg-indigo-950/10"
                  >
                    <td
                      class="px-3 py-2 text-gray-700 dark:text-dark-200 font-medium"
                    >
                      <span
                        class="px-1 py-0.5 rounded text-[10px] font-mono mr-1.5 border"
                        :class="
                          md.layer === 'L1'
                            ? 'bg-sky-50 border-sky-200 text-sky-700'
                            : 'bg-purple-50 border-purple-200 text-purple-700'
                        "
                      >
                        {{ md.layer }}
                      </span>
                      <span class="font-mono">{{ md.name }}</span>
                    </td>
                    <td class="px-3 py-2 text-right font-mono">
                      {{ pctLabel(md.baseline) }}
                    </td>
                    <td class="px-3 py-2 text-right font-mono">
                      {{ pctLabel(md.candidate) }}
                    </td>
                    <td class="px-3 py-2 text-right font-mono">
                      <span v-if="md.delta === null" class="text-gray-400">
                        -
                      </span>
                      <span v-else-if="md.delta === 0" class="text-gray-500">
                        0%
                      </span>
                      <span
                        v-else
                        :class="
                          md.delta > 0
                            ? 'text-emerald-600 font-semibold'
                            : 'text-rose-600 font-semibold'
                        "
                      >
                        {{ md.delta > 0 ? "+" : ""
                        }}{{ Math.round(md.delta * 1000) / 10 }}%
                        <span
                          v-if="md.percentage_delta !== null"
                          class="ml-1 px-1 py-0.5 rounded text-[10px]"
                          :class="
                            md.delta > 0
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-rose-50 text-rose-700'
                          "
                        >
                          ({{ md.percentage_delta > 0 ? "+" : ""
                          }}{{ md.percentage_delta }}%)
                        </span>
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 2: 可折叠用例胜负榜 + Agent 工具轨迹归因 + 显式裁判理由 -->
      <div v-else-if="activeTab === 'cases'" class="space-y-3 text-xs">
        <div
          v-if="blindMode"
          data-testid="blind-pk-banner"
          class="rounded-xl border px-4 py-2.5 flex flex-wrap items-center justify-between gap-2"
          :class="
            blindRevealed
              ? 'border-emerald-200 dark:border-emerald-800 bg-emerald-50/70 dark:bg-emerald-950/25'
              : 'border-amber-200 dark:border-amber-800 bg-amber-50/70 dark:bg-amber-950/25'
          "
        >
          <div class="space-y-0.5">
            <div class="font-semibold">
              {{
                blindRevealed
                  ? "盲评结果已揭晓（已按每题随机位置还原基线与对比真实胜负）"
                  : "成对盲评对比（已随机互换左右位置并隐去双方模型与分数）"
              }}
            </div>
            <div
              v-if="blindRevealed"
              data-testid="blind-pk-reveal-summary"
              class="text-[11px] text-gray-700 dark:text-dark-200"
            >
              基线 #{{ comparison.baseline.id.slice(0, 6) }} ({{
                comparison.baseline.target_model_name ||
                comparison.baseline.target_graph_id
              }}) 胜 {{ blindTally.baselineWon }} 题 · 对比 #{{
                comparison.candidate.id.slice(0, 6)
              }}
              ({{
                comparison.candidate.target_model_name ||
                comparison.candidate.target_graph_id
              }}) 胜 {{ blindTally.candidateWon }} 题 · 平局
              {{ blindTally.tie }} 题（已投 {{ blindTally.totalVoted }} /
              {{ blindTotalCases }} 题）
            </div>
            <div v-else class="text-[11px] text-amber-800 dark:text-amber-200">
              已盲评投票 {{ blindVotedCount }} / {{ blindTotalCases }}
              题；请在每题展开区选择「方案 A 更好」「平局」或「方案 B
              更好」，完成后点击揭晓。
            </div>
          </div>
          <div class="flex items-center gap-2">
            <BaseButton
              size="sm"
              variant="secondary"
              @click="shuffleBlindPairs"
            >
              重新随机洗牌
            </BaseButton>
            <BaseButton
              v-if="!blindRevealed"
              size="sm"
              variant="primary"
              data-testid="reveal-blind-pk-btn"
              @click="blindRevealed = true"
            >
              揭晓盲评结果
            </BaseButton>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2">
          <div v-if="!isBlindMasked" class="flex flex-wrap items-center gap-2">
            <BaseButton
              size="sm"
              :variant="caseFilter === 'all' ? 'primary' : 'secondary'"
              @click="caseFilter = 'all'"
            >
              全部 ({{
                comparison.counts.regressed +
                comparison.counts.improved +
                comparison.counts.unchanged
              }})
            </BaseButton>
            <BaseButton
              size="sm"
              :variant="caseFilter === 'regressed' ? 'danger' : 'secondary'"
              @click="caseFilter = 'regressed'"
            >
              仅看退化 ({{ comparison.counts.regressed }})
            </BaseButton>
            <BaseButton
              size="sm"
              :variant="caseFilter === 'improved' ? 'primary' : 'secondary'"
              @click="caseFilter = 'improved'"
            >
              仅看提升 ({{ comparison.counts.improved }})
            </BaseButton>
            <BaseButton
              size="sm"
              :variant="caseFilter === 'unchanged' ? 'primary' : 'secondary'"
              @click="caseFilter = 'unchanged'"
            >
              持平 ({{ comparison.counts.unchanged }})
            </BaseButton>
          </div>
          <div v-else class="text-[11px] text-gray-500">
            按题号正序盲评展示（已隐藏退化/提升分类）
          </div>

          <div class="flex items-center gap-2">
            <div class="w-56">
              <BaseInput
                v-model="searchText"
                placeholder="搜索 case_key 或题目关键词..."
              />
            </div>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="expandAllCases(true)"
            >
              全部展开
            </BaseButton>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="expandAllCases(false)"
            >
              全部收起
            </BaseButton>
          </div>
        </div>

        <div class="space-y-2.5">
          <div
            v-for="item in allDiffCases"
            :key="caseRowKey(item)"
            :data-case-diff-key="caseRowKey(item)"
            class="rounded-xl border overflow-hidden transition-colors"
            :class="
              isBlindMasked
                ? 'border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900'
                : item.diffType === 'regressed'
                  ? 'border-rose-200 dark:border-rose-900/60 bg-rose-50/15 dark:bg-rose-950/10'
                  : item.diffType === 'improved'
                    ? 'border-emerald-200 dark:border-emerald-900/60 bg-emerald-50/15 dark:bg-emerald-950/10'
                    : 'border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900'
            "
          >
            <!-- 紧凑折叠头部（点击展开双列 Diff 与工具归因） -->
            <div
              class="px-4 py-3 flex flex-wrap items-center justify-between gap-2 cursor-pointer select-none hover:bg-gray-50/70 dark:hover:bg-dark-800/40"
              @click="toggleCaseRow(item)"
            >
              <div class="flex flex-wrap items-center gap-2 min-w-0 flex-1">
                <BaseIcon
                  :name="
                    expandedCaseIds[caseRowKey(item)]
                      ? 'chevron-down'
                      : 'chevron-right'
                  "
                  size="xs"
                  class="text-gray-400 shrink-0"
                />
                <StatusPill
                  v-if="isBlindMasked"
                  :tone="blindVotes[caseRowKey(item)] ? 'success' : 'neutral'"
                >
                  {{
                    blindVotes[caseRowKey(item)]
                      ? blindVotes[caseRowKey(item)] === "tie"
                        ? "已盲投: 平局"
                        : `已盲投: 方案 ${blindVotes[caseRowKey(item)]}`
                      : "待盲评"
                  }}
                </StatusPill>
                <StatusPill
                  v-else
                  :tone="
                    item.diffType === 'regressed'
                      ? 'danger'
                      : item.diffType === 'improved'
                        ? 'success'
                        : 'neutral'
                  "
                >
                  {{
                    item.diffType === "regressed"
                      ? "严重退化"
                      : item.diffType === "improved"
                        ? "优化提升"
                        : "持平"
                  }}
                </StatusPill>
                <span class="font-mono font-semibold shrink-0">
                  {{ item.case_key }} #{{ item.attempt_idx }}
                </span>
                <span
                  class="text-gray-700 dark:text-dark-200 font-medium truncate max-w-xl"
                  :title="item.question || ''"
                >
                  {{ item.question || "（暂无题目原文）" }}
                </span>
              </div>

              <div
                v-if="!isBlindMasked"
                class="flex flex-wrap items-center gap-2.5 font-mono text-[11px] shrink-0"
              >
                <span
                  v-if="hasAnyToolActivity(item) && item.tool_diff"
                  data-testid="case-tool-jaccard"
                  class="px-2 py-0.5 rounded bg-gray-100 dark:bg-dark-800 text-gray-600 dark:text-dark-300 border border-gray-200/80 dark:border-dark-700"
                  title="两侧工具调用集合 Jaccard 相似度"
                >
                  工具重合:
                  {{ Math.round(item.tool_diff.jaccard_similarity * 100) }}%
                </span>
                <span class="font-semibold">
                  {{ pctLabel(item.baseline_score) }} →
                  {{ pctLabel(item.candidate_score) }}
                </span>
                <span class="text-gray-500">
                  TTFT {{ item.baseline_ttft_ms ?? "-" }}ms →
                  {{ item.candidate_ttft_ms ?? "-" }}ms
                </span>
              </div>
            </div>

            <!-- 展开后的深度双列对比区 -->
            <div
              v-if="expandedCaseIds[caseRowKey(item)]"
              class="px-4 pb-4 pt-3 border-t border-gray-100 dark:border-dark-800 space-y-3 bg-white dark:bg-dark-900"
            >
              <div
                v-if="item.expected_answer"
                class="p-2.5 rounded-lg bg-gray-50 dark:bg-dark-800/60 border border-gray-200/80 dark:border-dark-700 text-[11px]"
              >
                <span class="font-semibold text-gray-600 dark:text-dark-300">
                  🎯 参考黄金答案：
                </span>
                <span class="text-gray-800 dark:text-dark-100">
                  {{ item.expected_answer }}
                </span>
              </div>

              <div class="grid gap-3 md:grid-cols-2">
                <div
                  v-for="col in sideColumns(item)"
                  :key="col.slot"
                  :data-blind-slot="blindMode ? col.blindSlot : undefined"
                  class="rounded-lg border p-3 space-y-2.5"
                  :class="col.cardClass"
                >
                  <div class="flex items-center justify-between gap-2">
                    <span class="font-semibold" :class="col.headerTextClass">
                      {{ col.headerTitle }}
                    </span>
                    <div
                      v-if="!isBlindMasked"
                      class="flex items-center gap-1.5"
                    >
                      <StatusPill
                        :tone="
                          col.status === 'completed' ? 'success' : 'danger'
                        "
                      >
                        {{ col.status || "缺失" }}
                      </StatusPill>
                      <BaseButton
                        v-if="
                          col.payload?.thread_id ||
                          col.payload?.trace_ids?.length
                        "
                        size="sm"
                        variant="secondary"
                        @click="openSideTrace(col.payload, col.targetProjectId)"
                      >
                        Trace ↗
                      </BaseButton>
                    </div>
                  </div>

                  <!-- Agent 工具链归因 -->
                  <div
                    v-if="hasAnyToolActivity(item)"
                    class="space-y-1 text-[11px]"
                  >
                    <div
                      class="flex items-center justify-between text-gray-600 dark:text-dark-300"
                    >
                      <span class="font-semibold">
                        工具调用链 ({{ col.payload?.tool_events?.length ?? 0 }}
                        步)
                      </span>
                      <span
                        v-if="item.tool_diff && !isBlindMasked"
                        class="text-[10px] text-gray-400"
                      >
                        共有 {{ item.tool_diff.shared_tools.length }} ·
                        {{ col.uniqueLabel }} {{ col.uniqueCount }}
                      </span>
                    </div>
                    <div
                      class="flex flex-wrap gap-1 p-1.5 rounded bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-700"
                    >
                      <template v-if="col.payload?.tool_events?.length">
                        <span
                          v-for="(ev, idx) in col.payload.tool_events"
                          :key="`${col.slot}-t-${idx}`"
                          class="px-1.5 py-0.5 rounded border font-mono text-[10px]"
                          :class="
                            isBlindMasked
                              ? 'bg-gray-50 border-gray-200 text-gray-700 dark:bg-dark-800 dark:border-dark-700 dark:text-dark-200'
                              : toolPillClass(
                                  ev,
                                  item.tool_diff?.shared_tools ?? [],
                                  col.toolDiffSide,
                                )
                          "
                        >
                          <template v-if="isBlindMasked">
                            {{ ev.name }} [{{ ev.status }}]
                          </template>
                          <template v-else>
                            {{
                              item.tool_diff?.shared_tools.includes(ev.name)
                                ? "共有"
                                : col.uniqueLabel
                            }}: {{ ev.name }} [{{ ev.status }}]
                          </template>
                        </span>
                      </template>
                      <span v-else class="text-gray-400 italic px-1">
                        无工具调用
                      </span>
                    </div>
                  </div>

                  <div class="space-y-1">
                    <div class="text-[11px] font-semibold text-gray-600">
                      模型回复正文:
                    </div>
                    <div
                      class="p-2.5 rounded bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-700 whitespace-pre-wrap max-h-48 overflow-y-auto text-[11px]"
                    >
                      {{ col.payload?.final_answer || "（无输出正文）" }}
                    </div>
                  </div>

                  <div
                    v-if="!isBlindMasked && col.payload?.metrics?.length"
                    class="space-y-1 text-[11px]"
                  >
                    <div class="font-semibold text-gray-600">
                      指标打分与裁判理由:
                    </div>
                    <div
                      v-for="m in col.payload.metrics"
                      :key="`${col.slot}-${String(m.name)}`"
                      class="p-1.5 rounded bg-white dark:bg-dark-900 border border-gray-200/70 dark:border-dark-700 space-y-0.5"
                    >
                      <div class="flex items-center justify-between gap-2">
                        <span class="font-mono font-semibold">
                          [{{ m.layer }}] {{ m.name }}
                        </span>
                        <span
                          class="px-1.5 py-0.5 rounded font-mono text-[10px]"
                          :class="
                            m.passed
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-rose-50 text-rose-700'
                          "
                        >
                          {{ m.passed ? "PASS" : "FAIL" }} ({{
                            m.score ?? "-"
                          }})
                        </span>
                      </div>
                      <p v-if="m.reason" class="text-[10px] text-gray-500">
                        {{ m.reason }}
                      </p>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 盲评人工投票栏 -->
              <div
                v-if="blindMode"
                :data-testid="`blind-vote-bar-${caseRowKey(item)}`"
                class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-gray-100 dark:border-dark-800"
              >
                <span class="text-[11px] text-gray-500">
                  {{
                    blindRevealed
                      ? `本场真实站位：方案 A = ${blindSwapMap[caseRowKey(item)] ? "对比" : "基线"}，方案 B = ${blindSwapMap[caseRowKey(item)] ? "基线" : "对比"}`
                      : "盲评裁决（位置已随机打乱，请凭回答与工具链路判断）："
                  }}
                </span>
                <div class="flex items-center gap-2">
                  <BaseButton
                    size="sm"
                    :variant="
                      blindVotes[caseRowKey(item)] === 'A'
                        ? 'primary'
                        : 'secondary'
                    "
                    :disabled="blindRevealed"
                    @click="setBlindVote(caseRowKey(item), 'A')"
                  >
                    👈 方案 A 更好
                  </BaseButton>
                  <BaseButton
                    size="sm"
                    :variant="
                      blindVotes[caseRowKey(item)] === 'tie'
                        ? 'primary'
                        : 'secondary'
                    "
                    :disabled="blindRevealed"
                    @click="setBlindVote(caseRowKey(item), 'tie')"
                  >
                    🤝 难分伯仲 / 平局
                  </BaseButton>
                  <BaseButton
                    size="sm"
                    :variant="
                      blindVotes[caseRowKey(item)] === 'B'
                        ? 'primary'
                        : 'secondary'
                    "
                    :disabled="blindRevealed"
                    @click="setBlindVote(caseRowKey(item), 'B')"
                  >
                    👉 方案 B 更好
                  </BaseButton>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 3: Performance & Latency/Cost Breakdown -->
      <div v-else-if="basePerf && candPerf" class="space-y-4 text-xs">
        <div class="grid gap-4 md:grid-cols-2">
          <div
            class="rounded-xl border border-indigo-200 dark:border-indigo-900/70 bg-indigo-50/20 dark:bg-indigo-950/10 p-4 space-y-2.5"
          >
            <div class="flex items-center justify-between">
              <span class="font-semibold text-indigo-700 dark:text-indigo-300">
                基线 #{{ comparison.baseline.id.slice(0, 8) }} ({{
                  basePerf.modelName
                }}) 耗时与成本拓扑
              </span>
              <span class="font-mono font-semibold text-indigo-600">
                单题均耗: {{ msLabel(basePerf.avgMs) }}
              </span>
            </div>
            <div class="space-y-1.5 font-mono text-[11px]">
              <div class="flex justify-between">
                <span class="text-gray-600">
                  TTFT 首字响应延迟 (P50 / P95):
                </span>
                <span>
                  {{ basePerf.ttftP50 ?? "--" }} /
                  {{ basePerf.ttftP95 ?? "--" }} ms
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">首字后生成与工具耗时 (均值):</span>
                <span>{{ msLabel(basePerf.genAvg) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">DeepEval L2 裁判思考均耗:</span>
                <span>{{ msLabel(basePerf.judgeAvg) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">整场累计推理总耗时:</span>
                <span>{{ msLabel(basePerf.totalDurationMs) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">
                  全量 Token (Agent / 裁判 / 总计):
                </span>
                <span>
                  {{ basePerf.agentTokens ?? "--" }} /
                  {{ basePerf.judgeTokens ?? "--" }} /
                  {{ basePerf.totalTokens ?? "--" }}
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">网关与裁判累计预估费用:</span>
                <span class="font-semibold">{{
                  fmtUsd(basePerf.totalCost)
                }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">死循环信号 / 异常病例数:</span>
                <span>
                  {{ pctLabel(basePerf.loopRate ?? 0) }} ·
                  {{ basePerf.errorsTotal }} 异常
                </span>
              </div>
            </div>
          </div>

          <div
            class="rounded-xl border border-emerald-200 dark:border-emerald-900/70 bg-emerald-50/20 dark:bg-emerald-950/10 p-4 space-y-2.5"
          >
            <div class="flex items-center justify-between">
              <span
                class="font-semibold text-emerald-700 dark:text-emerald-300"
              >
                对比 #{{ comparison.candidate.id.slice(0, 8) }} ({{
                  candPerf.modelName
                }}) 耗时与成本拓扑
              </span>
              <span class="font-mono font-semibold text-emerald-600">
                单题均耗: {{ msLabel(candPerf.avgMs) }}
              </span>
            </div>
            <div class="space-y-1.5 font-mono text-[11px]">
              <div class="flex justify-between">
                <span class="text-gray-600">
                  TTFT 首字响应延迟 (P50 / P95):
                </span>
                <span>
                  {{ candPerf.ttftP50 ?? "--" }} /
                  {{ candPerf.ttftP95 ?? "--" }} ms
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">首字后生成与工具耗时 (均值):</span>
                <span>{{ msLabel(candPerf.genAvg) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">DeepEval L2 裁判思考均耗:</span>
                <span>{{ msLabel(candPerf.judgeAvg) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">整场累计推理总耗时:</span>
                <span>{{ msLabel(candPerf.totalDurationMs) }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">
                  全量 Token (Agent / 裁判 / 总计):
                </span>
                <span>
                  {{ candPerf.agentTokens ?? "--" }} /
                  {{ candPerf.judgeTokens ?? "--" }} /
                  {{ candPerf.totalTokens ?? "--" }}
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">网关与裁判累计预估费用:</span>
                <span class="font-semibold">{{
                  fmtUsd(candPerf.totalCost)
                }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-gray-600">死循环信号 / 异常病例数:</span>
                <span>
                  {{ pctLabel(candPerf.loopRate ?? 0) }} ·
                  {{ candPerf.errorsTotal }} 异常
                </span>
              </div>
            </div>
          </div>
        </div>

        <div
          class="rounded-xl border border-gray-200 dark:border-dark-700 p-4 space-y-3 bg-white dark:bg-dark-900"
        >
          <div class="font-semibold text-gray-700 dark:text-dark-200">
            耗时对比直观进度条
          </div>
          <div class="space-y-2">
            <div>
              <div class="flex justify-between text-[11px] mb-1">
                <span>TTFT P95 首字响应</span>
                <span class="font-mono">
                  基线 {{ basePerf.ttftP95 ?? "--" }}ms vs 对比
                  {{ candPerf.ttftP95 ?? "--" }}ms
                </span>
              </div>
              <div class="space-y-1">
                <div
                  class="h-2 rounded bg-indigo-500/80"
                  :style="{
                    width: maxBarWidth(basePerf.ttftP95, candPerf.ttftP95),
                  }"
                />
                <div
                  class="h-2 rounded bg-emerald-500/80"
                  :style="{
                    width: maxBarWidth(candPerf.ttftP95, basePerf.ttftP95),
                  }"
                />
              </div>
            </div>
            <div>
              <div class="flex justify-between text-[11px] mb-1">
                <span>Agent 单题端到端均耗</span>
                <span class="font-mono">
                  基线 {{ basePerf.avgMs ?? "--" }}ms vs 对比
                  {{ candPerf.avgMs ?? "--" }}ms
                </span>
              </div>
              <div class="space-y-1">
                <div
                  class="h-2 rounded bg-indigo-500/80"
                  :style="{
                    width: maxBarWidth(basePerf.avgMs, candPerf.avgMs),
                  }"
                />
                <div
                  class="h-2 rounded bg-emerald-500/80"
                  :style="{
                    width: maxBarWidth(candPerf.avgMs, basePerf.avgMs),
                  }"
                />
              </div>
            </div>
          </div>
        </div>

        <div
          class="rounded-xl border border-gray-200 dark:border-dark-700 bg-gray-50/80 dark:bg-dark-800/50 p-3.5 text-[11px] text-gray-600 dark:text-dark-300 space-y-1"
        >
          <div class="font-semibold">耗时分段与数据真实度口径说明</div>
          <p>
            1) TTFT 首字延迟与端到端总耗时均由 <code>eval-runner</code> 通过流式
            SSE 真实到达时刻计算； 2) 若某场历史打擂早于本版本
            Token/分段计时上线或未配置模型单价，对应 Token、生成阶段或 L2
            裁判耗时将按事实显示为
            <code>-- (未记录)</code
            >；新发起的评测会自动穿透采集平台网关用量与单价计费。
          </p>
        </div>
      </div>

      <div
        class="flex items-center justify-between pt-2 border-t border-gray-100 dark:border-dark-800"
      >
        <span class="text-xs text-gray-400">
          支持 2 到 4 组任意打擂模型/版本横向排行与逐题轨迹深度对撞
        </span>
        <BaseButton variant="secondary" @click="emit('close')">
          关闭工作台
        </BaseButton>
      </div>
    </div>
  </BaseDialog>
</template>
