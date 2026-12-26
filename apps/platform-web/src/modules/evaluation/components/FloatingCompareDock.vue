<script setup lang="ts">
import BaseButton from "@/components/base/BaseButton.vue";
import BaseIcon from "@/components/base/BaseIcon.vue";
import {
  formatScoreShort,
  runScore,
} from "@/modules/evaluation/utils/runMetrics";
import type { EvalRunItem } from "@/services/evaluation/studio";

defineProps<{
  selectedRuns: EvalRunItem[];
  limitWarning?: string;
}>();

const emit = defineEmits<{
  remove: [runId: string];
  clear: [];
  compare: [];
  diagnose: [];
}>();
</script>

<template>
  <div
    v-if="selectedRuns.length >= 1"
    data-testid="floating-compare-dock"
    class="fixed bottom-5 left-1/2 -translate-x-1/2 z-40 max-w-[95vw] bg-slate-900/95 dark:bg-slate-950/95 text-white backdrop-blur-md px-4 py-2.5 rounded-2xl shadow-2xl border border-slate-700/70 flex flex-wrap items-center gap-3"
  >
    <div class="flex flex-wrap items-center gap-2 text-xs min-w-0">
      <BaseIcon name="columns" size="sm" class="text-indigo-400 shrink-0" />
      <span class="font-semibold whitespace-nowrap">
        {{
          selectedRuns.length >= 2
            ? `已选 ${selectedRuns.length} 场打擂:`
            : "已选 1 场，可再选 1～3 场对比:"
        }}
      </span>

      <div class="flex flex-wrap items-center gap-1.5 max-w-xl">
        <span
          v-for="r in selectedRuns"
          :key="r.id"
          class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-slate-800 text-slate-100 text-[11px] border border-slate-700"
        >
          <span class="font-mono">#{{ r.id.slice(0, 8) }}</span>
          <span class="text-slate-300 truncate max-w-[120px]">
            {{ r.target_model_name || r.target_graph_id }}
          </span>
          <span class="text-emerald-400 font-mono">
            {{ formatScoreShort(runScore(r)) }}
          </span>
          <button
            type="button"
            class="text-slate-400 hover:text-rose-400 ml-0.5 cursor-pointer"
            :title="`移出对比 #${r.id.slice(0, 8)}`"
            @click="emit('remove', r.id)"
          >
            ×
          </button>
        </span>
      </div>
      <span
        v-if="limitWarning"
        class="text-[11px] text-amber-300 font-medium whitespace-nowrap"
      >
        {{ limitWarning }}
      </span>
    </div>

    <div class="flex max-w-full flex-wrap items-center gap-2 ml-auto">
      <button
        type="button"
        class="px-2.5 py-1 text-xs text-slate-300 hover:text-white transition-colors cursor-pointer"
        @click="emit('clear')"
      >
        清空
      </button>
      <BaseButton
        v-if="selectedRuns.length >= 2"
        size="sm"
        variant="secondary"
        @click="emit('diagnose')"
      >
        🩺 AI 诊断已选
      </BaseButton>
      <button
        type="button"
        data-testid="floating-compare-launch-btn"
        class="px-3.5 py-1.5 text-xs font-bold rounded-xl shadow-lg flex items-center gap-1.5 transition-all cursor-pointer"
        :class="
          selectedRuns.length >= 2
            ? 'bg-indigo-600 hover:bg-indigo-500 text-white shadow-indigo-500/30'
            : 'bg-indigo-900/70 hover:bg-indigo-800 text-indigo-100 border border-indigo-700/70'
        "
        @click="emit('compare')"
      >
        <span>
          {{
            selectedRuns.length >= 2
              ? `✨ 启动多维深度对比 (${selectedRuns.length})`
              : "立即对比 (弹窗内选对比方)"
          }}
        </span>
      </button>
    </div>
  </div>
</template>
