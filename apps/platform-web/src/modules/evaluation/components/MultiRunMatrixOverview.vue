<script setup lang="ts">
import { computed } from "vue";
import {
  formatDurationSeconds,
  formatScorePct,
  formatScoreShort,
  runPassRate,
  runScore,
} from "@/modules/evaluation/utils/runMetrics";
import type { EvalRunItem } from "@/services/evaluation/studio";

const props = defineProps<{
  runs: EvalRunItem[];
  baselineId: string;
  candidateId: string;
}>();

const emit = defineEmits<{
  setBaseline: [runId: string];
  setCandidate: [runId: string];
}>();

const rankedRuns = computed(() =>
  [...props.runs].sort((a, b) => (runScore(b) ?? -1) - (runScore(a) ?? -1)),
);

const topScore = computed(() => {
  const s = rankedRuns.value[0] ? runScore(rankedRuns.value[0]) : null;
  return s;
});

function metricVal(r: EvalRunItem, key: string): string {
  const m = r.summary_metrics as Record<string, any> | undefined;
  const v = m?.[key];
  return typeof v === "number" ? `${Math.round(v * 100)}%` : "-";
}
</script>

<template>
  <div
    v-if="rankedRuns.length >= 3"
    data-testid="multi-run-matrix-overview"
    class="rounded-xl border border-indigo-200/80 dark:border-indigo-900/60 bg-indigo-50/20 dark:bg-indigo-950/15 overflow-hidden text-xs"
  >
    <div
      class="px-4 py-2 bg-indigo-50/80 dark:bg-indigo-950/40 border-b border-indigo-100 dark:border-indigo-900/50 flex flex-wrap items-center justify-between gap-2"
    >
      <span class="font-semibold text-indigo-900 dark:text-indigo-200">
        🏆 多配置同屏横向排行榜 ({{ rankedRuns.length }} 组对决 · 点击可切换下方
        1v1 深度对撞双方)
      </span>
      <span class="text-[11px] text-indigo-700/80 dark:text-indigo-300">
        按综合分自动降序排名
      </span>
    </div>
    <div class="overflow-x-auto">
      <table class="w-full text-xs">
        <thead
          class="bg-white/70 dark:bg-dark-900/60 text-gray-500 border-b border-indigo-100/70 dark:border-dark-700"
        >
          <tr>
            <th class="px-3 py-2 text-left font-medium">场次 / 模型</th>
            <th class="px-3 py-2 text-right font-medium">综合分</th>
            <th class="px-3 py-2 text-right font-medium">TSR</th>
            <th class="px-3 py-2 text-right font-medium">L1 通过</th>
            <th class="px-3 py-2 text-right font-medium">TTFT P95</th>
            <th class="px-3 py-2 text-right font-medium">耗时</th>
            <th class="px-3 py-2 text-right font-medium">Token</th>
            <th class="px-3 py-2 text-right font-medium">指定为 PK 方</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-indigo-100/60 dark:divide-dark-800">
          <tr
            v-for="(r, idx) in rankedRuns"
            :key="r.id"
            class="bg-white/80 dark:bg-dark-900/80 hover:bg-indigo-50/40 dark:hover:bg-indigo-950/30"
          >
            <td class="px-3 py-2">
              <div class="flex items-center gap-1.5 font-medium">
                <span v-if="idx === 0 && topScore !== null">🏆</span>
                <span class="font-mono text-gray-500"
                  >#{{ r.id.slice(0, 6) }}</span
                >
                <span class="text-gray-900 dark:text-dark-100">
                  {{ r.target_model_name || r.target_graph_id }}
                </span>
                <span
                  v-if="r.version_num"
                  class="px-1 rounded bg-gray-100 dark:bg-dark-800 text-[10px] font-mono"
                >
                  v{{ r.version_num }}
                </span>
              </div>
            </td>
            <td class="px-3 py-2 text-right font-mono font-bold">
              {{ formatScorePct(runScore(r)) }}
            </td>
            <td class="px-3 py-2 text-right font-mono">
              {{ formatScoreShort(runPassRate(r)) }}
            </td>
            <td class="px-3 py-2 text-right font-mono">
              {{ metricVal(r, "l1_pass_rate") }}
            </td>
            <td class="px-3 py-2 text-right font-mono">
              {{ (r.summary_metrics as any)?.ttft_ms?.p95 ?? "-" }} ms
            </td>
            <td class="px-3 py-2 text-right font-mono">
              {{
                formatDurationSeconds(r).totalSec !== null
                  ? `${formatDurationSeconds(r).totalSec}s`
                  : "-"
              }}
            </td>
            <td class="px-3 py-2 text-right font-mono">
              {{ (r.summary_metrics as any)?.token_usage?.total_tokens ?? "-" }}
            </td>
            <td class="px-3 py-2 text-right space-x-1 whitespace-nowrap">
              <button
                type="button"
                class="px-2 py-0.5 rounded border text-[11px] cursor-pointer"
                :class="
                  r.id === baselineId
                    ? 'bg-indigo-600 border-indigo-600 text-white font-semibold'
                    : 'border-indigo-200 text-indigo-700 hover:bg-indigo-50'
                "
                @click="emit('setBaseline', r.id)"
              >
                {{ r.id === baselineId ? "✓ 基准 A" : "设为 A" }}
              </button>
              <button
                type="button"
                class="px-2 py-0.5 rounded border text-[11px] cursor-pointer"
                :class="
                  r.id === candidateId
                    ? 'bg-emerald-600 border-emerald-600 text-white font-semibold'
                    : 'border-emerald-200 text-emerald-700 hover:bg-emerald-50'
                "
                @click="emit('setCandidate', r.id)"
              >
                {{ r.id === candidateId ? "✓ 对比 B" : "设为 B" }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
