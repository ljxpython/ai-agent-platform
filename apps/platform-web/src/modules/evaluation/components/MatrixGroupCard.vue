<script setup lang="ts">
import { computed } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseIcon from "@/components/base/BaseIcon.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import RunEvidenceDetail from "@/modules/evaluation/components/RunEvidenceDetail.vue";
import {
  formatDurationSeconds,
  formatScorePct,
  formatScoreShort,
  runPassRate,
  runScore,
} from "@/modules/evaluation/utils/runMetrics";
import { resolveRunStatusDisplay } from "@/modules/evaluation/utils/runStatus";
import type {
  EvalRunCaseItem,
  EvalRunItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  matrixGroupId: string;
  runs: EvalRunItem[];
  bestRun: EvalRunItem;
  selectedCompareIds: string[];
  expandedRunId: string | null;
  activeRun: EvalRunItem | null;
  runCases: EvalRunCaseItem[];
  showSuiteName?: boolean;
}>();

const emit = defineEmits<{
  toggleCompare: [runId: string];
  toggleEvidence: [runId: string];
  compareMatrix: [runs: EvalRunItem[]];
  openLogs: [run: EvalRunItem];
  openDiagnosis: [runId: string, caseKey?: string];
  deleteRun: [run: EvalRunItem];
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
}>();

const sortedRuns = computed(() =>
  [...props.runs].sort((a, b) => (runScore(b) ?? -1) - (runScore(a) ?? -1)),
);

const activeMatrixRun = computed(() => {
  if (!props.activeRun || !props.expandedRunId) return null;
  if (props.activeRun.id !== props.expandedRunId) return null;
  return props.runs.some((r) => r.id === props.expandedRunId)
    ? props.activeRun
    : null;
});

function metricBreakdownCount(
  run: EvalRunItem,
  key: "l1_pass_rate" | "loop_rate",
): string {
  const m = run.summary_metrics as Record<string, unknown> | undefined;
  const v = m?.[key];
  return typeof v === "number" ? `${Math.round(v * 100)}%` : "--";
}
</script>

<template>
  <div
    data-testid="matrix-group-card"
    class="rounded-xl border border-indigo-200/90 dark:border-indigo-900/60 bg-gradient-to-br from-indigo-50/30 via-white to-white dark:from-indigo-950/20 dark:via-dark-900 dark:to-dark-900 overflow-hidden"
  >
    <div
      class="px-3.5 py-2.5 bg-indigo-50/60 dark:bg-indigo-950/30 border-b border-indigo-100 dark:border-indigo-900/50 flex flex-wrap items-center justify-between gap-2 text-xs"
    >
      <div class="flex flex-wrap items-center gap-2 min-w-0">
        <span
          class="px-2 py-0.5 rounded-md bg-indigo-600 text-white font-semibold text-[11px]"
        >
          ⚔️ 多模型矩阵打擂 ({{ runs.length }} 组并行)
        </span>
        <span
          v-if="showSuiteName && bestRun.suite_name"
          class="font-semibold text-gray-800 dark:text-dark-100 truncate"
        >
          {{ bestRun.suite_name }}
        </span>
        <span class="font-mono text-[11px] text-gray-500">
          组 #{{ matrixGroupId.slice(0, 8) }}
        </span>
        <span
          v-if="bestRun.version_num"
          class="px-1.5 py-0.5 rounded bg-white/80 dark:bg-dark-800 border border-indigo-200/70 dark:border-indigo-800/50 font-mono text-[10px]"
        >
          v{{ bestRun.version_num }}
        </span>
        <span
          v-if="runScore(bestRun) !== null"
          class="px-2 py-0.5 rounded bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 border border-amber-200/70 dark:border-amber-800/50 font-medium text-[11px]"
        >
          🏆 领跑:
          {{ bestRun.target_model_name || bestRun.target_graph_id }} ({{
            formatScorePct(runScore(bestRun))
          }})
        </span>
      </div>

      <div class="flex items-center gap-2">
        <span
          v-if="bestRun.created_at"
          class="text-[11px] text-gray-500 font-mono hidden sm:inline"
        >
          {{ new Date(bestRun.created_at).toLocaleString() }}
        </span>
        <BaseButton
          size="sm"
          variant="primary"
          @click="emit('compareMatrix', sortedRuns)"
        >
          ⚖️ 组内多维横向 PK
        </BaseButton>
      </div>
    </div>

    <div class="p-3 grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
      <div
        v-for="(run, idx) in sortedRuns"
        :key="run.id"
        :data-run-id="run.id"
        class="rounded-xl border p-3 transition-all text-xs space-y-2.5"
        :class="
          selectedCompareIds.includes(run.id)
            ? 'border-indigo-500 bg-indigo-50/40 ring-1 ring-indigo-500/40 dark:bg-indigo-950/30'
            : expandedRunId === run.id
              ? 'border-primary-500 bg-primary-50/30 dark:bg-primary-950/20'
              : 'border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900 hover:border-gray-300 dark:hover:border-dark-600'
        "
      >
        <div class="flex items-start justify-between gap-2">
          <div class="flex items-start gap-2 min-w-0">
            <button
              type="button"
              class="mt-0.5 w-4 h-4 rounded border flex items-center justify-center shrink-0 transition-colors cursor-pointer"
              :class="
                selectedCompareIds.includes(run.id)
                  ? 'bg-indigo-600 border-indigo-600 text-white'
                  : 'border-gray-300 dark:border-dark-600 bg-white dark:bg-dark-800 hover:border-indigo-400'
              "
              :title="
                selectedCompareIds.includes(run.id)
                  ? '取消选中对比'
                  : '选中加入深度对比'
              "
              @click.stop="emit('toggleCompare', run.id)"
            >
              <BaseIcon
                v-if="selectedCompareIds.includes(run.id)"
                name="check"
                size="xs"
              />
            </button>
            <div class="min-w-0">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span
                  v-if="idx === 0 && runScore(run) !== null"
                  class="text-[11px]"
                  title="本组最高分"
                >
                  🏆
                </span>
                <span
                  class="font-semibold text-gray-900 dark:text-dark-100 truncate"
                >
                  {{ run.target_model_name || run.target_graph_id }}
                </span>
                <StatusPill :tone="resolveRunStatusDisplay(run).tone">
                  {{ resolveRunStatusDisplay(run).label }}
                </StatusPill>
              </div>
              <div class="text-[11px] font-mono text-gray-500 mt-0.5">
                #{{ run.id.slice(0, 8) }} · {{ run.target_graph_id }}
              </div>
            </div>
          </div>

          <div class="text-right font-mono shrink-0">
            <div
              class="text-sm font-bold"
              :class="
                (runScore(run) ?? 0) >= 0.8
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : (runScore(run) ?? 0) >= 0.5
                    ? 'text-indigo-600 dark:text-indigo-400'
                    : 'text-rose-600 dark:text-rose-400'
              "
            >
              {{ formatScorePct(runScore(run)) }}
            </div>
            <div class="text-[10px] text-gray-500">综合分</div>
          </div>
        </div>

        <div class="grid grid-cols-4 gap-1 text-center font-mono text-[10px]">
          <div class="p-1 rounded bg-gray-50 dark:bg-dark-800">
            <div class="text-gray-400">TSR</div>
            <div class="font-semibold">
              {{ formatScoreShort(runPassRate(run)) }}
            </div>
          </div>
          <div class="p-1 rounded bg-gray-50 dark:bg-dark-800">
            <div class="text-gray-400">L1通过</div>
            <div class="font-semibold">
              {{ metricBreakdownCount(run, "l1_pass_rate") }}
            </div>
          </div>
          <div class="p-1 rounded bg-gray-50 dark:bg-dark-800">
            <div class="text-gray-400">TTFT P95</div>
            <div class="font-semibold">
              {{ (run.summary_metrics as any)?.ttft_ms?.p95 ?? "-" }}ms
            </div>
          </div>
          <div class="p-1 rounded bg-gray-50 dark:bg-dark-800">
            <div class="text-gray-400">耗时</div>
            <div class="font-semibold">
              {{
                formatDurationSeconds(run).totalSec !== null
                  ? `${formatDurationSeconds(run).totalSec}s`
                  : "-"
              }}
            </div>
          </div>
        </div>

        <div
          class="flex flex-wrap items-center justify-between gap-1.5 pt-1 border-t border-gray-100 dark:border-dark-800"
        >
          <div class="flex items-center gap-1">
            <BaseButton
              size="sm"
              variant="secondary"
              @click="emit('openLogs', run)"
            >
              📋 日志
            </BaseButton>
            <BaseButton
              size="sm"
              variant="secondary"
              @click="emit('openDiagnosis', run.id)"
            >
              🩺 诊断
            </BaseButton>
          </div>
          <div class="flex items-center gap-1">
            <BaseButton
              size="sm"
              :variant="
                selectedCompareIds.includes(run.id) ? 'primary' : 'secondary'
              "
              @click="emit('toggleCompare', run.id)"
            >
              {{
                selectedCompareIds.includes(run.id) ? "✓ 已选对比" : "+ 对比"
              }}
            </BaseButton>
            <BaseButton
              size="sm"
              :variant="expandedRunId === run.id ? 'primary' : 'secondary'"
              @click="emit('toggleEvidence', run.id)"
            >
              {{ expandedRunId === run.id ? "收起 ▲" : "取证 ▼" }}
            </BaseButton>
            <BaseButton
              size="sm"
              variant="danger"
              title="彻底删除此场评测结果"
              @click="emit('deleteRun', run)"
            >
              🗑
            </BaseButton>
          </div>
        </div>
      </div>
    </div>

    <RunEvidenceDetail
      v-if="activeMatrixRun"
      :active-run="activeMatrixRun"
      :run-cases="runCases"
      @collapse="emit('toggleEvidence', activeMatrixRun.id)"
      @control="(id, action) => emit('control', id, action)"
      @review="(rcId, verdict, reason) => emit('review', rcId, verdict, reason)"
      @update-review="
        (revId, verdict, reason) => emit('updateReview', revId, verdict, reason)
      "
      @delete-review="(revId) => emit('deleteReview', revId)"
      @promote-few-shot="
        (rcId, metricName, tier, rationale) =>
          emit('promoteFewShot', rcId, metricName, tier, rationale)
      "
      @open-diagnosis="(id, ck) => emit('openDiagnosis', id, ck)"
      @open-logs="(targetRun) => emit('openLogs', targetRun)"
    />
  </div>
</template>
