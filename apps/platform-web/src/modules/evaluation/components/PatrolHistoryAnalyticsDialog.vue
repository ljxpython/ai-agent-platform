<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import * as echarts from "echarts";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import type {
  EvalRunItem,
  PatrolScheduleItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  patrol: PatrolScheduleItem | null;
  runs: EvalRunItem[];
}>();

const emit = defineEmits<{
  close: [];
  viewRun: [runId: string];
  compareTwo: [baselineId: string, candidateId: string];
}>();

const selectedPkIds = ref<string[]>([]);
const chartEl = ref<HTMLElement | null>(null);
let chart: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;

const patrolRuns = computed(() => {
  if (!props.patrol) return [];
  return props.runs
    .filter((r) => r.patrol_schedule_id === props.patrol!.id)
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
});

const chronologicalRuns = computed(() => [...patrolRuns.value].reverse());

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

const analytics = computed(() => {
  const list = patrolRuns.value;
  const finished = list.filter((r) =>
    ["completed", "failed", "error"].includes(r.status),
  );
  const gatePassed = finished.filter((r) => r.gate_exit_code === 0).length;
  const scores = finished.map(getScore).filter((s): s is number => s !== null);
  const ttfts = finished.map(getTtft).filter((t): t is number => t !== null);
  const totalCost = list.reduce((sum, r) => sum + getCost(r), 0);
  return {
    total: list.length,
    gatePassRate:
      finished.length > 0
        ? Math.round((gatePassed / finished.length) * 100)
        : null,
    avgScore:
      scores.length > 0
        ? Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 100)
        : null,
    avgTtft:
      ttfts.length > 0
        ? Math.round(ttfts.reduce((a, b) => a + b, 0) / ttfts.length)
        : null,
    totalCost: totalCost.toFixed(4),
  };
});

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
  emit("compareTwo", selectedPkIds.value[0], selectedPkIds.value[1]);
}

function renderChart() {
  if (!props.show || !chartEl.value || !chronologicalRuns.value.length) return;
  if (!chart) {
    chart = echarts.init(chartEl.value);
    resizeObserver = new ResizeObserver(() => chart?.resize());
    resizeObserver.observe(chartEl.value);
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
  const ttftSeries = chronologicalRuns.value.map((r) => getTtft(r));

  chart.setOption({
    tooltip: { trigger: "axis" },
    legend: {
      data: ["综合得分 (%)", "TSR 通过率 (%)", "首字延迟 TTFT (ms)"],
      top: 0,
    },
    grid: { left: 48, right: 56, top: 34, bottom: 28 },
    xAxis: { type: "category", data: labels },
    yAxis: [
      { type: "value", name: "%", min: 0, max: 100 },
      { type: "value", name: "ms", min: 0 },
    ],
    series: [
      {
        name: "综合得分 (%)",
        type: "line",
        smooth: true,
        data: scoreSeries,
      },
      {
        name: "TSR 通过率 (%)",
        type: "line",
        smooth: true,
        data: tsrSeries,
      },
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
  () => [props.show, patrolRuns.value.length],
  async ([open]) => {
    if (!open) {
      selectedPkIds.value = [];
      return;
    }
    await nextTick();
    renderChart();
  },
);

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  chart?.dispose();
  chart = null;
});
</script>

<template>
  <BaseDialog
    :show="show"
    :title="`定时巡检批次与数据分析 · ${patrol?.name ?? ''}`"
    width="wide"
    @close="emit('close')"
  >
    <div class="space-y-4">
      <div class="grid gap-3 sm:grid-cols-4">
        <MetricCard
          label="累计巡检批次"
          :value="analytics.total"
          hint="仅统计当前巡检规则"
        />
        <MetricCard
          label="门禁通过率"
          :value="
            analytics.gatePassRate !== null ? `${analytics.gatePassRate}%` : '-'
          "
          hint="exit_code == 0"
        />
        <MetricCard
          label="平均综合分"
          :value="analytics.avgScore !== null ? `${analytics.avgScore}%` : '-'"
          hint="已完结批次均值"
        />
        <MetricCard
          label="平均 TTFT / 累计费用"
          :value="analytics.avgTtft !== null ? `${analytics.avgTtft} ms` : '-'"
          :hint="`累计 \$${analytics.totalCost}`"
        />
      </div>

      <EmptyState
        v-if="!patrolRuns.length"
        title="该巡检规则暂无执行批次"
        description="你可以点击巡检卡片上的「▶ 立即试跑」发起首场巡检，或等待 Cron 到点自动触发。"
      />

      <template v-else>
        <div
          class="rounded-xl border border-gray-200 dark:border-dark-700 p-3 bg-white dark:bg-dark-900"
        >
          <div ref="chartEl" class="h-56 w-full" />
        </div>

        <div class="flex items-center justify-between text-xs">
          <span class="text-gray-500">
            共 {{ patrolRuns.length }} 场历史批次（勾选任意 2 场可发起 7 维 PK
            对比）
          </span>
          <BaseButton
            size="sm"
            variant="primary"
            :disabled="selectedPkIds.length !== 2"
            @click="triggerCompare"
          >
            {{
              selectedPkIds.length === 2
                ? "对比已选 2 场 →"
                : `对比两场 (${selectedPkIds.length}/2)`
            }}
          </BaseButton>
        </div>

        <div class="max-h-72 overflow-y-auto space-y-2 pr-1">
          <div
            v-for="r in patrolRuns"
            :key="r.id"
            class="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 rounded-lg border border-gray-200 dark:border-dark-700 text-xs bg-white dark:bg-dark-800"
          >
            <div class="flex flex-wrap items-center gap-2 min-w-0">
              <input
                type="checkbox"
                :checked="selectedPkIds.includes(r.id)"
                @change="togglePk(r.id)"
              />
              <span class="font-mono font-semibold"
                >#{{ r.id.slice(0, 8) }}</span
              >
              <StatusPill
                :tone="
                  r.status === 'completed'
                    ? 'success'
                    : r.status === 'failed' || r.status === 'error'
                      ? 'danger'
                      : 'info'
                "
              >
                {{ r.status }}
              </StatusPill>
              <StatusPill
                v-if="r.gate_exit_code !== null"
                :tone="r.gate_exit_code === 0 ? 'success' : 'danger'"
              >
                {{ r.gate_exit_code === 0 ? "门禁通过" : "门禁拦截" }}
              </StatusPill>
              <span v-if="getScore(r) !== null" class="font-semibold">
                得分 {{ Math.round(getScore(r)! * 100) }}%
              </span>
              <span v-if="getTtft(r) !== null" class="text-gray-500">
                TTFT {{ getTtft(r) }} ms
              </span>
              <span class="text-gray-400 font-mono">
                {{
                  r.created_at
                    ? r.created_at.slice(0, 19).replace("T", " ")
                    : "-"
                }}
              </span>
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
    </div>
  </BaseDialog>
</template>
