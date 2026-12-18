<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import * as echarts from "echarts";
import BaseButton from "@/components/base/BaseButton.vue";
import SurfaceCard from "@/components/base/SurfaceCard.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import type {
  EvalRunItem,
  PatrolScheduleItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  patrols: PatrolScheduleItem[];
  runs: EvalRunItem[];
  canManage: boolean;
  busy?: boolean;
}>();

const emit = defineEmits<{
  create: [];
  edit: [item: PatrolScheduleItem];
  toggleEnabled: [item: PatrolScheduleItem];
  triggerNow: [item: PatrolScheduleItem];
  delete: [item: PatrolScheduleItem];
  viewRun: [runId: string];
  compare: [baselineId: string, candidateId: string];
}>();

const selectedPatrolId = ref<string | null>(null);
const selectedPkIds = ref<string[]>([]);
const chartEl = ref<HTMLElement | null>(null);
let chart: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;

const selectedPatrol = computed<PatrolScheduleItem | null>(() => {
  if (!selectedPatrolId.value) return null;
  return props.patrols.find((p) => p.id === selectedPatrolId.value) ?? null;
});

function patrolRunTotal(patrolId: string): number {
  return props.runs.filter((r) => r.patrol_schedule_id === patrolId).length;
}

const enabledCount = computed(
  () => props.patrols.filter((p) => p.enabled).length,
);

const alertCount = computed(
  () =>
    props.patrols.filter((p) =>
      ["degraded", "failed", "infra_error", "blocked"].includes(p.last_status),
    ).length,
);

const patrolRunCount = computed(
  () => props.runs.filter((r) => r.trigger_type === "patrol").length,
);

const selectedPatrolRuns = computed(() => {
  if (!selectedPatrol.value) return [];
  return props.runs
    .filter((r) => r.patrol_schedule_id === selectedPatrol.value!.id)
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
});

const chronologicalRuns = computed(() =>
  [...selectedPatrolRuns.value].reverse(),
);

function getScore(r: EvalRunItem): number | null {
  const sm = (r.summary_metrics ?? {}) as Record<string, any>;
  const raw = sm.overall_score ?? sm.tsr_pass_at_1;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function getTsr(r: EvalRunItem): number | null {
  const sm = (r.summary_metrics ?? {}) as Record<string, any>;
  const raw = sm.tsr_pass_at_1;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function getL1Rate(r: EvalRunItem): number | null {
  const sm = (r.summary_metrics ?? {}) as Record<string, any>;
  const raw = sm.l1_pass_rate ?? sm.rule_pass_rate;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function getTtft(r: EvalRunItem): number | null {
  const sm = (r.summary_metrics ?? {}) as Record<string, any>;
  const val = sm.ttft_ms?.p50 ?? sm.avg_ttft_ms;
  return typeof val === "number" && Number.isFinite(val)
    ? Math.round(val)
    : null;
}

function getCost(r: EvalRunItem): number {
  const sm = (r.summary_metrics ?? {}) as Record<string, any>;
  const raw = sm.total_cost_usd ?? sm.cost_usd;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : 0;
}

function runGateInfo(r: EvalRunItem): {
  label: string;
  tone: "success" | "danger" | "info" | "warning" | "neutral";
} {
  if (["running", "queued", "rescoring"].includes(r.status)) {
    return { label: "执行中", tone: "info" };
  }
  if (r.status === "paused") {
    return { label: "已暂停", tone: "warning" };
  }
  if (r.status === "cancelled") {
    return { label: "已中止", tone: "neutral" };
  }
  if (r.gate_exit_code === 0 && r.status === "completed") {
    return { label: "门禁通过", tone: "success" };
  }
  return { label: "门禁未通过", tone: "danger" };
}

const detailAnalytics = computed(() => {
  const list = selectedPatrolRuns.value;
  const finished = list.filter((r) =>
    ["completed", "failed", "error"].includes(r.status),
  );
  const gatePassed = finished.filter((r) => r.gate_exit_code === 0).length;
  const scores = finished.map(getScore).filter((s): s is number => s !== null);
  const tsrs = finished.map(getTsr).filter((t): t is number => t !== null);
  const ttfts = finished.map(getTtft).filter((t): t is number => t !== null);
  const totalCost = list.reduce((sum, r) => sum + getCost(r), 0);
  const latestScore = scores[0] ?? null;

  return {
    total: list.length,
    finishedCount: finished.length,
    gatePassedCount: gatePassed,
    gatePassRate:
      finished.length > 0
        ? Math.round((gatePassed / finished.length) * 100)
        : null,
    avgScore:
      scores.length > 0
        ? Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 100)
        : null,
    latestScore: latestScore !== null ? Math.round(latestScore * 100) : null,
    avgTsr:
      tsrs.length > 0
        ? Math.round((tsrs.reduce((a, b) => a + b, 0) / tsrs.length) * 100)
        : null,
    avgTtft:
      ttfts.length > 0
        ? Math.round(ttfts.reduce((a, b) => a + b, 0) / ttfts.length)
        : null,
    totalCost: totalCost.toFixed(4),
  };
});

function formatPatrolMessage(raw: string | null | undefined): string {
  if (!raw) return "暂无最新巡检执行回执";
  return raw
    .replace(/\bcost_spike:/g, "单题成本飙升:")
    .replace(/\bavg_agent_cost_usd:/g, "单题均摊Agent成本超限:")
    .replace(/\btotal_cost_usd:/g, "总成本超限:");
}

const gateBanner = computed(() => {
  const p = selectedPatrol.value;
  if (!p) return null;
  const cfg = (p.gate_config ?? {}) as Record<string, any>;
  const minTsr =
    typeof cfg.min_tsr === "number"
      ? `${Math.round(cfg.min_tsr * 100)}%`
      : "70%";
  const minL1 =
    typeof cfg.min_l1_pass_rate === "number"
      ? `${Math.round(cfg.min_l1_pass_rate * 100)}%`
      : "90%";
  const drop =
    typeof cfg.regression_drop_threshold === "number"
      ? `${Math.round(cfg.regression_drop_threshold * 100)}%`
      : "5%";
  const avgCostCap =
    typeof cfg.max_avg_agent_cost_usd === "number"
      ? `$${cfg.max_avg_agent_cost_usd}`
      : "不限";
  const costSpikePct =
    typeof cfg.max_cost_spike_ratio === "number"
      ? `${Math.round(cfg.max_cost_spike_ratio * 100)}%`
      : "50%";

  return {
    label: statusLabel(p.last_status),
    tone: statusTone(p.last_status),
    message: formatPatrolMessage(p.last_message),
    thresholds: `TSR 最低门槛 ${minTsr} · L1 规则最低通过率 ${minL1} · 基线退化告警阈值 ${drop} · 单题 Agent 成本上限 ${avgCostCap} · 成本飙升阈值 ${costSpikePct}`,
  };
});

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    idle: "待首次触发",
    running: "巡检执行中",
    passed: "门禁通过",
    degraded: "质量退化预警",
    failed: "门禁未通过",
    infra_error: "基础设施异常",
    blocked: "预检阻塞",
    skipped_overlap: "防重入已跳过",
  };
  return map[status] || status;
}

function statusTone(
  status: string,
): "success" | "info" | "warning" | "danger" | "neutral" {
  if (status === "passed") return "success";
  if (status === "running") return "info";
  if (status === "degraded" || status === "skipped_overlap") return "warning";
  if (status === "failed" || status === "infra_error" || status === "blocked")
    return "danger";
  return "neutral";
}

function formatTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function openDetail(item: PatrolScheduleItem) {
  selectedPatrolId.value = item.id;
  selectedPkIds.value = [];
}

function backToList() {
  selectedPatrolId.value = null;
  selectedPkIds.value = [];
  disposeChart();
}

function togglePk(runId: string) {
  if (selectedPkIds.value.includes(runId)) {
    selectedPkIds.value = selectedPkIds.value.filter((id) => id !== runId);
    return;
  }
  if (selectedPkIds.value.length >= 2) {
    selectedPkIds.value = [selectedPkIds.value[1], runId];
    return;
  }
  selectedPkIds.value = [...selectedPkIds.value, runId];
}

function triggerCompare() {
  if (selectedPkIds.value.length !== 2) return;
  emit("compare", selectedPkIds.value[0], selectedPkIds.value[1]);
}

function disposeChart() {
  resizeObserver?.disconnect();
  resizeObserver = null;
  chart?.dispose();
  chart = null;
}

function renderChart() {
  if (
    !selectedPatrol.value ||
    !chartEl.value ||
    !chronologicalRuns.value.length
  ) {
    disposeChart();
    return;
  }
  if (!chart) {
    chart = echarts.init(chartEl.value);
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => chart?.resize());
      resizeObserver.observe(chartEl.value);
    }
  }
  const labels = chronologicalRuns.value.map((r) =>
    r.created_at
      ? r.created_at.slice(5, 16).replace("T", " ")
      : r.id.slice(0, 6),
  );
  const scoreSeries = chronologicalRuns.value.map((r) => {
    const s = getScore(r);
    return s !== null ? Math.round(s * 1000) / 10 : null;
  });
  const tsrSeries = chronologicalRuns.value.map((r) => {
    const t = getTsr(r);
    return t !== null ? Math.round(t * 1000) / 10 : null;
  });
  const l1Series = chronologicalRuns.value.map((r) => {
    const l = getL1Rate(r);
    return l !== null ? Math.round(l * 1000) / 10 : null;
  });
  const ttftSeries = chronologicalRuns.value.map((r) => getTtft(r));

  chart.setOption({
    tooltip: { trigger: "axis" },
    legend: {
      data: [
        "综合得分 (%)",
        "TSR 通过率 (%)",
        "L1 规则通过率 (%)",
        "首字延迟 TTFT (ms)",
      ],
      top: 0,
    },
    grid: { left: 48, right: 56, top: 36, bottom: 28 },
    xAxis: { type: "category", data: labels },
    yAxis: [
      { type: "value", name: "%", min: 0, max: 100 },
      { type: "value", name: "ms", min: 0 },
    ],
    series: [
      { name: "综合得分 (%)", type: "line", smooth: true, data: scoreSeries },
      { name: "TSR 通过率 (%)", type: "line", smooth: true, data: tsrSeries },
      { name: "L1 规则通过率 (%)", type: "line", smooth: true, data: l1Series },
      {
        name: "首字延迟 TTFT (ms)",
        type: "bar",
        yAxisIndex: 1,
        barMaxWidth: 24,
        itemStyle: { opacity: 0.45 },
        data: ttftSeries,
      },
    ],
  });
}

watch(
  () => [selectedPatrol.value?.id, selectedPatrolRuns.value.length],
  async ([patrolId]) => {
    if (!patrolId) {
      disposeChart();
      return;
    }
    await nextTick();
    renderChart();
  },
);

onBeforeUnmount(() => {
  disposeChart();
});
</script>

<template>
  <div class="space-y-4">
    <!-- 视图 A：定时巡检任务详情页 -->
    <template v-if="selectedPatrol">
      <SurfaceCard class="p-4 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <BaseButton
                size="sm"
                variant="secondary"
                data-testid="patrol-back-btn"
                @click="backToList"
              >
                ← 返回巡检列表
              </BaseButton>
              <h3
                class="text-base font-semibold text-gray-900 dark:text-dark-100"
              >
                {{ selectedPatrol.name }}
              </h3>
              <StatusPill :tone="selectedPatrol.enabled ? 'info' : 'neutral'">
                {{ selectedPatrol.enabled ? "调度已启用" : "已停用" }}
              </StatusPill>
            </div>
            <p class="text-xs text-gray-500">
              题库：{{
                selectedPatrol.suite_name || selectedPatrol.suite_id.slice(0, 8)
              }}
              · 靶场：{{
                selectedPatrol.target_project_name ||
                selectedPatrol.target_project_id.slice(0, 8)
              }}
              ·
              {{
                selectedPatrol.target_agent_name ||
                selectedPatrol.target_graph_id
              }}
              <template v-if="selectedPatrol.target_model_name">
                · {{ selectedPatrol.target_model_name }}
              </template>
              · Cron：<span class="font-mono">{{
                selectedPatrol.cron_expr
              }}</span>
              ({{ selectedPatrol.timezone }})
            </p>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <BaseButton
              v-if="canManage"
              size="sm"
              variant="primary"
              :disabled="
                busy ||
                !selectedPatrol.target_agent_id ||
                !selectedPatrol.target_model_id
              "
              @click="emit('triggerNow', selectedPatrol)"
            >
              ▶ 立即试跑
            </BaseButton>
            <BaseButton
              v-if="canManage"
              size="sm"
              variant="secondary"
              :disabled="busy"
              @click="emit('toggleEnabled', selectedPatrol)"
            >
              {{ selectedPatrol.enabled ? "停用" : "启用" }}
            </BaseButton>
            <BaseButton
              v-if="canManage"
              size="sm"
              variant="secondary"
              :disabled="busy"
              @click="emit('edit', selectedPatrol)"
            >
              编辑配置
            </BaseButton>
          </div>
        </div>

        <!-- 门禁判定与通过状态横幅 -->
        <div
          v-if="gateBanner"
          class="rounded-xl border p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs"
          :class="
            gateBanner.tone === 'success'
              ? 'border-emerald-200 bg-emerald-50/70 dark:border-emerald-800/60 dark:bg-emerald-950/20'
              : gateBanner.tone === 'danger'
                ? 'border-rose-200 bg-rose-50/70 dark:border-rose-800/60 dark:bg-rose-950/20'
                : gateBanner.tone === 'warning'
                  ? 'border-amber-200 bg-amber-50/70 dark:border-amber-800/60 dark:bg-amber-950/20'
                  : 'border-gray-200 bg-gray-50/70 dark:border-dark-700 dark:bg-dark-800/40'
          "
        >
          <div class="space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold text-gray-800 dark:text-dark-100">
                最新巡检门禁结论：
              </span>
              <StatusPill
                :tone="gateBanner.tone"
                data-testid="patrol-detail-gate-status"
              >
                {{ gateBanner.label }}
              </StatusPill>
              <span
                v-if="selectedPatrol.consecutive_failures > 0"
                class="px-2 py-0.5 rounded bg-rose-100 dark:bg-rose-900/50 text-rose-700 dark:text-rose-300 font-semibold"
              >
                连续未通过 {{ selectedPatrol.consecutive_failures }} 次
              </span>
            </div>
            <p class="text-gray-700 dark:text-dark-200">
              {{ gateBanner.message }}
            </p>
            <p class="text-[11px] text-gray-500">
              当前门禁配置：{{ gateBanner.thresholds }}
            </p>
          </div>
          <BaseButton
            v-if="selectedPatrol.last_run_id"
            size="sm"
            variant="secondary"
            @click="emit('viewRun', selectedPatrol.last_run_id)"
          >
            查看最新批次白盒取证 →
          </BaseButton>
        </div>
      </SurfaceCard>

      <!-- 数据分析指标卡 -->
      <section class="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <MetricCard
          label="累计巡检批次"
          :value="detailAnalytics.total"
          :hint="`已完结 ${detailAnalytics.finishedCount} 场`"
          icon="activity"
          tone="primary"
        />
        <MetricCard
          label="门禁通过率"
          :value="
            detailAnalytics.gatePassRate !== null
              ? `${detailAnalytics.gatePassRate}%`
              : '-'
          "
          :hint="`通过 ${detailAnalytics.gatePassedCount} / ${detailAnalytics.finishedCount} 场`"
          icon="shield"
          :tone="
            detailAnalytics.gatePassRate !== null &&
            detailAnalytics.gatePassRate >= 70
              ? 'success'
              : 'warning'
          "
        />
        <MetricCard
          label="平均综合得分"
          :value="
            detailAnalytics.avgScore !== null
              ? `${detailAnalytics.avgScore}%`
              : '-'
          "
          :hint="
            detailAnalytics.latestScore !== null
              ? `最新 ${detailAnalytics.latestScore}%`
              : '暂无得分'
          "
          icon="overview"
          tone="info"
        />
        <MetricCard
          label="平均 TSR 通过率"
          :value="
            detailAnalytics.avgTsr !== null ? `${detailAnalytics.avgTsr}%` : '-'
          "
          hint="全部用例达标率均值"
          icon="activity"
          tone="primary"
        />
        <MetricCard
          label="平均 TTFT / 累计费用"
          :value="
            detailAnalytics.avgTtft !== null
              ? `${detailAnalytics.avgTtft} ms`
              : '-'
          "
          :hint="`累计费用 \$${detailAnalytics.totalCost}`"
          icon="refresh"
          tone="neutral"
        />
      </section>

      <!-- 趋势图与巡检结果明细 -->
      <SurfaceCard class="p-4 space-y-4">
        <EmptyState
          v-if="!selectedPatrolRuns.length"
          title="该巡检任务暂无执行结果"
          description="点击右上角「▶ 立即试跑」即可发起首场巡检，完成后这里将展示指标走势与各批次通过情况。"
        />

        <template v-else>
          <div class="space-y-1.5">
            <h4 class="text-xs font-semibold text-gray-700 dark:text-dark-200">
              巡检指标走势分析（综合分 / TSR / L1 规则 / TTFT）
            </h4>
            <div
              class="rounded-xl border border-gray-200 dark:border-dark-700 p-3 bg-white dark:bg-dark-900"
            >
              <div ref="chartEl" class="h-60 w-full" />
            </div>
          </div>

          <div
            class="flex flex-wrap items-center justify-between gap-2 text-xs"
          >
            <span class="font-semibold text-gray-800 dark:text-dark-100">
              巡检执行结果列表（共 {{ selectedPatrolRuns.length }} 场，勾选 2
              场可发起 7 维 PK 对比）
            </span>
            <BaseButton
              size="sm"
              variant="primary"
              :disabled="selectedPkIds.length !== 2"
              @click="triggerCompare"
            >
              对比选中 2 轮 (PK)
            </BaseButton>
          </div>

          <div
            class="divide-y divide-gray-100 dark:divide-dark-800 rounded-xl border border-gray-200 dark:border-dark-700"
          >
            <div
              v-for="r in selectedPatrolRuns"
              :key="r.id"
              class="p-3 flex flex-wrap items-center justify-between gap-3 text-xs hover:bg-gray-50/70 dark:hover:bg-dark-800/40"
            >
              <div class="flex items-center gap-3">
                <input
                  type="checkbox"
                  :checked="selectedPkIds.includes(r.id)"
                  @change="togglePk(r.id)"
                />
                <div class="space-y-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-mono font-semibold"
                      >批次 #{{ r.id.slice(0, 8) }}</span
                    >
                    <StatusPill :tone="runGateInfo(r).tone">
                      {{ runGateInfo(r).label }}
                    </StatusPill>
                    <StatusPill tone="neutral">{{ r.status }}</StatusPill>
                    <span class="text-[11px] text-gray-500">
                      {{ formatTime(r.created_at) }}
                    </span>
                  </div>
                  <div
                    class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-gray-500 font-mono"
                  >
                    <span
                      >综合分
                      {{
                        getScore(r) !== null
                          ? `${Math.round(getScore(r)! * 100)}%`
                          : "-"
                      }}</span
                    >
                    <span
                      >TSR
                      {{
                        getTsr(r) !== null
                          ? `${Math.round(getTsr(r)! * 100)}%`
                          : "-"
                      }}</span
                    >
                    <span
                      >L1 规则
                      {{
                        getL1Rate(r) !== null
                          ? `${Math.round(getL1Rate(r)! * 100)}%`
                          : "-"
                      }}</span
                    >
                    <span
                      >TTFT
                      {{ getTtft(r) !== null ? `${getTtft(r)}ms` : "-" }}</span
                    >
                    <span>费用 ${{ getCost(r).toFixed(4) }}</span>
                  </div>
                </div>
              </div>

              <BaseButton
                size="sm"
                variant="secondary"
                @click="emit('viewRun', r.id)"
              >
                查看白盒详情 →
              </BaseButton>
            </div>
          </div>
        </template>
      </SurfaceCard>
    </template>

    <!-- 视图 B：定时巡检任务配置列表 -->
    <template v-else>
      <section class="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label="巡检规则总数"
          :value="patrols.length"
          hint="无人值守质量回归"
          icon="activity"
          tone="primary"
        />
        <MetricCard
          label="已启用自动调度"
          :value="enabledCount"
          hint="Worker 周期安全领锁"
          icon="refresh"
          tone="info"
        />
        <MetricCard
          label="异常 / 退化规则"
          :value="alertCount"
          hint="点击任务可查看门禁详情"
          icon="shield"
          tone="warning"
        />
        <MetricCard
          label="累计巡检场次"
          :value="patrolRunCount"
          hint="支持进入任务看多维走势"
          icon="overview"
          tone="success"
        />
      </section>

      <SurfaceCard class="p-4 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 class="text-sm font-semibold">定时巡检任务配置</h3>
            <p class="text-xs text-gray-500">
              点击任意巡检任务可进入详情页查看各批次门禁通过情况与指标分析趋势。
            </p>
          </div>
          <BaseButton
            v-if="canManage"
            size="sm"
            variant="primary"
            :disabled="busy"
            @click="emit('create')"
          >
            + 新建定时巡检
          </BaseButton>
        </div>

        <EmptyState
          v-if="!patrols.length"
          title="暂未配置定时巡检规则"
          description="点击右上角“新建定时巡检”，为黄金回归集或核心冒烟集配置夜间/定时自动回归与退化告警。"
        />

        <div v-else class="space-y-3">
          <div
            v-for="item in patrols"
            :key="item.id"
            class="rounded-xl border border-gray-200 dark:border-dark-700 p-4 space-y-2.5 text-xs hover:border-primary-300 dark:hover:border-primary-700 transition-colors"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="space-y-1">
                <div class="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="text-sm font-semibold text-gray-900 dark:text-dark-100 hover:text-primary-600 dark:hover:text-primary-400 text-left cursor-pointer"
                    data-testid="patrol-enter-detail"
                    @click="openDetail(item)"
                  >
                    {{ item.name }}
                  </button>
                  <StatusPill :tone="item.enabled ? 'info' : 'neutral'">
                    {{ item.enabled ? "调度已启用" : "已停用" }}
                  </StatusPill>
                  <span class="text-[11px] text-gray-500">
                    已执行 {{ patrolRunTotal(item.id) }} 次
                  </span>
                </div>
                <div
                  class="flex flex-wrap items-center gap-x-3 gap-y-1 text-gray-500"
                >
                  <span>
                    题库：<strong class="text-gray-700 dark:text-dark-200">{{
                      item.suite_name || item.suite_id.slice(0, 8)
                    }}</strong>
                    ({{
                      item.version_policy === "pinned"
                        ? "锁定版本"
                        : "跟随最新冻结版"
                    }})
                  </span>
                  <span>
                    靶场：{{
                      item.target_project_name ||
                      item.target_project_id.slice(0, 8)
                    }}
                    · {{ item.target_agent_name || item.target_graph_id }}
                    <template v-if="item.target_model_name">
                      · {{ item.target_model_name }}</template
                    >
                  </span>
                  <span v-if="item.case_keys?.length">
                    冒烟范围：{{ item.case_keys.length }} 题
                  </span>
                </div>
                <div
                  class="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px] text-gray-500"
                >
                  <span>Cron: {{ item.cron_expr }} ({{ item.timezone }})</span>
                  <span
                    >下次触发:
                    {{
                      item.enabled ? formatTime(item.next_run_at) : "已停用"
                    }}</span
                  >
                  <span
                    >上次触发: {{ formatTime(item.last_triggered_at) }}</span
                  >
                </div>
              </div>

              <div class="flex flex-wrap items-center gap-1.5">
                <BaseButton
                  size="sm"
                  variant="secondary"
                  data-testid="patrol-history-btn"
                  @click="openDetail(item)"
                >
                  巡检详情 ({{ patrolRunTotal(item.id) }})
                </BaseButton>
                <BaseButton
                  v-if="item.last_run_id"
                  size="sm"
                  variant="secondary"
                  @click="emit('viewRun', item.last_run_id)"
                >
                  最近结果
                  <template
                    v-if="
                      item.last_run_score !== null &&
                      item.last_run_score !== undefined
                    "
                  >
                    ({{ Math.round(item.last_run_score * 100) }}%)
                  </template>
                </BaseButton>
                <BaseButton
                  v-if="canManage"
                  size="sm"
                  variant="primary"
                  :disabled="
                    busy || !item.target_agent_id || !item.target_model_id
                  "
                  @click="emit('triggerNow', item)"
                >
                  ▶ 立即试跑
                </BaseButton>
                <BaseButton
                  v-if="canManage"
                  size="sm"
                  variant="secondary"
                  :disabled="busy"
                  @click="emit('toggleEnabled', item)"
                >
                  {{ item.enabled ? "停用" : "启用" }}
                </BaseButton>
                <BaseButton
                  v-if="canManage"
                  size="sm"
                  variant="secondary"
                  :disabled="busy"
                  @click="emit('edit', item)"
                >
                  编辑
                </BaseButton>
                <BaseButton
                  v-if="canManage"
                  size="sm"
                  variant="danger"
                  :disabled="busy"
                  @click="emit('delete', item)"
                >
                  删除
                </BaseButton>
              </div>
            </div>
          </div>
        </div>
      </SurfaceCard>
    </template>
  </div>
</template>
