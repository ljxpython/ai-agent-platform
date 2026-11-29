<script setup lang="ts">
import { computed, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import {
  getSuiteDetail,
  type EvalCaseItem,
  type EvalSuiteItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  projectId: string;
  targetSuite: EvalSuiteItem | null;
  suites: EvalSuiteItem[];
  busy?: boolean;
}>();

const emit = defineEmits<{
  close: [];
  confirm: [
    payload: {
      source_suite_id: string;
      case_keys: string[];
      on_conflict: "skip" | "overwrite";
    },
  ];
}>();

const sourceSuiteId = ref("");
const loadingSource = ref(false);
const loadError = ref("");
const sourceCases = ref<EvalCaseItem[]>([]);
const selectedKeys = ref<string[]>([]);
const keyword = ref("");
const onConflict = ref<"skip" | "overwrite">("skip");

const candidateSuites = computed(() =>
  props.suites.filter((s) => s.id !== props.targetSuite?.id),
);

const suiteOptions = computed(() =>
  candidateSuites.value.map((s) => ({
    value: s.id,
    label: `${s.name} (${s.case_count} 题)`,
  })),
);

const filteredCases = computed(() => {
  const q = keyword.value.trim().toLowerCase();
  if (!q) return sourceCases.value;
  return sourceCases.value.filter((c) => {
    const firstTurn = c.turns?.[0] as Record<string, unknown> | undefined;
    const text = c.simulation
      ? String(c.simulation.goal ?? "")
      : String(firstTurn?.content ?? "");
    return (
      c.case_key.toLowerCase().includes(q) || text.toLowerCase().includes(q)
    );
  });
});

const selectedSet = computed(() => new Set(selectedKeys.value));
const isAllVisibleSelected = computed(
  () =>
    filteredCases.value.length > 0 &&
    filteredCases.value.every((c) => selectedSet.value.has(c.case_key)),
);

async function fetchSourceCases(sid: string) {
  if (!sid || !props.projectId) {
    sourceCases.value = [];
    return;
  }
  loadingSource.value = true;
  loadError.value = "";
  selectedKeys.value = [];
  try {
    const detail = await getSuiteDetail(props.projectId, sid);
    sourceCases.value = detail.cases;
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : "加载源评测集失败";
    sourceCases.value = [];
  } finally {
    loadingSource.value = false;
  }
}

watch(
  () => props.show,
  (visible) => {
    if (!visible) return;
    keyword.value = "";
    onConflict.value = "skip";
    selectedKeys.value = [];
    const first = candidateSuites.value[0]?.id ?? "";
    sourceSuiteId.value = first;
    if (first) {
      void fetchSourceCases(first);
    } else {
      sourceCases.value = [];
    }
  },
  { immediate: true },
);

watch(sourceSuiteId, (sid, prev) => {
  if (props.show && sid && sid !== prev) {
    void fetchSourceCases(sid);
  }
});

function toggleAllVisible(checked: boolean) {
  const next = new Set(selectedKeys.value);
  for (const c of filteredCases.value) {
    if (checked) next.add(c.case_key);
    else next.delete(c.case_key);
  }
  selectedKeys.value = Array.from(next);
}

function toggleKey(key: string, checked: boolean) {
  const next = new Set(selectedKeys.value);
  if (checked) next.add(key);
  else next.delete(key);
  selectedKeys.value = Array.from(next);
}

function previewPrompt(c: EvalCaseItem): string {
  const firstTurn = c.turns?.[0] as Record<string, unknown> | undefined;
  const raw = c.simulation
    ? String(c.simulation.goal ?? "")
    : String(firstTurn?.content ?? "");
  return raw.replace(/\s+/g, " ").trim().slice(0, 110);
}

function submit() {
  if (!sourceSuiteId.value || !selectedKeys.value.length) return;
  emit("confirm", {
    source_suite_id: sourceSuiteId.value,
    case_keys: selectedKeys.value,
    on_conflict: onConflict.value,
  });
}
</script>

<template>
  <BaseDialog
    :show="show"
    title="从其他评测集挑题加入（原评测集不变）"
    size="lg"
    @close="emit('close')"
  >
    <div class="space-y-4">
      <div
        class="text-xs text-gray-500 dark:text-dark-400 bg-gray-50 dark:bg-dark-800/60 px-3 py-2 rounded-lg"
      >
        目标评测集：<span
          class="font-semibold text-gray-900 dark:text-dark-100"
          >{{ targetSuite?.name || "-" }}</span
        >
        ·
        从下方源评测集勾选考题后将深拷贝加入目标草稿，原评测集数据及版本完全不变。
      </div>

      <div class="grid grid-cols-1 md:grid-cols-3 gap-3 items-end">
        <div class="space-y-1">
          <label class="text-xs font-medium text-gray-600 dark:text-dark-300"
            >源评测集</label
          >
          <BaseSelect
            v-model="sourceSuiteId"
            :options="suiteOptions"
            placeholder="请选择源评测集"
          />
        </div>
        <div class="space-y-1">
          <label class="text-xs font-medium text-gray-600 dark:text-dark-300"
            >过滤考题</label
          >
          <BaseInput
            v-model="keyword"
            placeholder="输入 case_key 或题目关键词..."
          />
        </div>
        <div class="space-y-1">
          <label class="text-xs font-medium text-gray-600 dark:text-dark-300"
            >同名 case_key 冲突处理</label
          >
          <BaseSelect
            v-model="onConflict"
            :options="[
              { value: 'skip', label: '跳过同名（保留目标集）' },
              { value: 'overwrite', label: '覆盖目标集同名题' },
            ]"
          />
        </div>
      </div>

      <div
        v-if="loadError"
        class="text-xs text-red-600 bg-red-50 dark:bg-red-950/30 px-3 py-2 rounded-lg"
      >
        {{ loadError }}
      </div>

      <div
        class="border border-gray-200 dark:border-dark-700 rounded-xl overflow-hidden"
      >
        <div
          class="px-3 py-2 bg-gray-50 dark:bg-dark-800/70 border-b border-gray-200 dark:border-dark-700 flex items-center justify-between text-xs"
        >
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              :checked="isAllVisibleSelected"
              :disabled="!filteredCases.length"
              @change="
                toggleAllVisible(($event.target as HTMLInputElement).checked)
              "
            />
            <span>全选当前可见 ({{ filteredCases.length }})</span>
          </label>
          <span class="text-gray-500">已选 {{ selectedKeys.length }} 题</span>
        </div>

        <div
          class="max-h-80 overflow-y-auto divide-y divide-gray-100 dark:divide-dark-800"
        >
          <div
            v-if="loadingSource"
            class="py-10 text-center text-xs text-gray-400"
          >
            正在加载源评测集考题...
          </div>
          <div
            v-else-if="!filteredCases.length"
            class="py-10 text-center text-xs text-gray-400"
          >
            暂无匹配的考题
          </div>
          <label
            v-for="c in filteredCases"
            :key="c.case_key"
            class="flex items-start gap-2.5 px-3 py-2.5 hover:bg-gray-50/80 dark:hover:bg-dark-800/40 cursor-pointer text-xs"
          >
            <input
              type="checkbox"
              class="mt-0.5"
              :checked="selectedSet.has(c.case_key)"
              @change="
                toggleKey(
                  c.case_key,
                  ($event.target as HTMLInputElement).checked,
                )
              "
            />
            <div class="flex-1 min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-1.5">
                <span
                  class="font-mono font-semibold text-gray-900 dark:text-dark-100"
                >
                  {{ c.case_key }}
                </span>
                <StatusPill :tone="c.simulation ? 'info' : 'neutral'">
                  {{ c.simulation ? "多轮仿真" : "单轮" }}
                </StatusPill>
                <StatusPill
                  v-if="
                    c.metadata &&
                    typeof (c.metadata as Record<string, unknown>).fixture ===
                      'object' &&
                    Object.keys(
                      (c.metadata as Record<string, unknown>).fixture as Record<
                        string,
                        unknown
                      >,
                    ).length > 0
                  "
                  tone="info"
                >
                  含附件
                </StatusPill>
              </div>
              <p class="text-[11px] text-gray-500 dark:text-dark-400 truncate">
                {{ previewPrompt(c) || "（无题干预览）" }}
              </p>
            </div>
          </label>
        </div>
      </div>

      <div class="flex items-center justify-end gap-2 pt-2">
        <BaseButton variant="secondary" @click="emit('close')">取消</BaseButton>
        <BaseButton
          variant="primary"
          :disabled="!selectedKeys.length || busy"
          @click="submit"
        >
          {{
            busy ? "正在复制..." : `加入当前评测集 (${selectedKeys.length} 题)`
          }}
        </BaseButton>
      </div>
    </div>
  </BaseDialog>
</template>
