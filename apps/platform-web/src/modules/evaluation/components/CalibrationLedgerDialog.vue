<script setup lang="ts">
import { computed, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import {
  deleteHumanReview,
  listHumanReviews,
  listSuiteFewShots,
  updateCaseFewShots,
  updateHumanReview,
  type EvalSuiteItem,
  type HumanReviewLedgerResponse,
  type SuiteFewShotLedgerResponse,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  projectId: string;
  suites: EvalSuiteItem[];
  defaultSuiteId?: string;
}>();

const emit = defineEmits<{
  close: [];
  openRun: [runId: string];
  goPublish: [suiteId: string];
  changed: [];
}>();

const activeTab = ref<"reviews" | "fewshots">("reviews");
const loading = ref(false);
const errorMsg = ref("");
const noticeMsg = ref("");

const filterSuiteId = ref("ALL");
const overrideOnly = ref(false);
const reviewLedger = ref<HumanReviewLedgerResponse | null>(null);

const selectedFewShotSuiteId = ref("");
const fewShotLedger = ref<SuiteFewShotLedgerResponse | null>(null);

const suiteFilterOptions = computed(() => [
  { label: "全部评测集", value: "ALL" },
  ...props.suites.map((s) => ({ label: s.name, value: s.id })),
]);

const fewShotSuiteOptions = computed(() =>
  props.suites.map((s) => ({ label: s.name, value: s.id })),
);

async function loadReviews() {
  if (!props.projectId) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    reviewLedger.value = await listHumanReviews(props.projectId, {
      suite_id: filterSuiteId.value === "ALL" ? undefined : filterSuiteId.value,
      override_only: overrideOnly.value || undefined,
    });
  } catch (e: any) {
    errorMsg.value = e?.message || "加载 L3 人工标定台账失败";
  } finally {
    loading.value = false;
  }
}

async function loadFewShots() {
  if (!props.projectId || !selectedFewShotSuiteId.value) {
    fewShotLedger.value = null;
    return;
  }
  loading.value = true;
  errorMsg.value = "";
  try {
    fewShotLedger.value = await listSuiteFewShots(
      props.projectId,
      selectedFewShotSuiteId.value,
    );
  } catch (e: any) {
    errorMsg.value = e?.message || "加载 L2 标尺总览失败";
  } finally {
    loading.value = false;
  }
}

async function handleToggleVerdict(
  reviewId: string,
  nextVerdict: "pass" | "fail",
  reason: string,
) {
  errorMsg.value = "";
  noticeMsg.value = "";
  try {
    await updateHumanReview(props.projectId, reviewId, {
      human_verdict: nextVerdict,
      reason,
    });
    noticeMsg.value = `已改标为「${nextVerdict === "pass" ? "通过" : "失败"}」。`;
    await loadReviews();
    emit("changed");
  } catch (e: any) {
    errorMsg.value = e?.message || "更新标定失败";
  }
}

async function handleDeleteReview(reviewId: string) {
  errorMsg.value = "";
  noticeMsg.value = "";
  try {
    await deleteHumanReview(props.projectId, reviewId);
    noticeMsg.value = "已撤销该条人工标定。";
    await loadReviews();
    emit("changed");
  } catch (e: any) {
    errorMsg.value = e?.message || "撤销标定失败";
  }
}

async function handleRemoveFewShotEntry(
  caseKey: string,
  metricName: string,
  indexToRemove: number,
) {
  if (!fewShotLedger.value) return;
  const target = fewShotLedger.value.items.find(
    (it) => it.case_key === caseKey && it.metric_name === metricName,
  );
  if (!target) return;
  const nextExamples = target.examples.filter((_, i) => i !== indexToRemove);
  errorMsg.value = "";
  noticeMsg.value = "";
  try {
    await updateCaseFewShots(
      props.projectId,
      fewShotLedger.value.suite_id,
      caseKey,
      { metric_name: metricName, examples: nextExamples },
    );
    noticeMsg.value = `已移除「${caseKey} · ${metricName}」中的标尺样例（冻结发布后生效）。`;
    await loadFewShots();
    emit("changed");
  } catch (e: any) {
    errorMsg.value = e?.message || "移除标尺失败";
  }
}

watch(
  () => props.show,
  (open) => {
    if (!open) return;
    noticeMsg.value = "";
    errorMsg.value = "";
    if (!selectedFewShotSuiteId.value) {
      selectedFewShotSuiteId.value =
        props.defaultSuiteId || props.suites[0]?.id || "";
    }
    void loadReviews();
    if (selectedFewShotSuiteId.value) void loadFewShots();
  },
);

watch([filterSuiteId, overrideOnly], () => {
  if (props.show && activeTab.value === "reviews") void loadReviews();
});

watch(selectedFewShotSuiteId, () => {
  if (props.show && activeTab.value === "fewshots") void loadFewShots();
});

watch(activeTab, (tab) => {
  if (!props.show) return;
  if (tab === "reviews") void loadReviews();
  else void loadFewShots();
});
</script>

<template>
  <BaseDialog
    :show="show"
    title="L3 人工抽检标定与 L2 标尺全局台账"
    width="wide"
    @close="emit('close')"
  >
    <div class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div
          class="inline-flex rounded-lg border border-gray-200 dark:border-dark-700 p-0.5"
        >
          <button
            type="button"
            class="px-3 py-1 rounded-md font-medium"
            :class="
              activeTab === 'reviews'
                ? 'bg-primary-600 text-white'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'reviews'"
          >
            L3 人工抽检标定台账
          </button>
          <button
            type="button"
            class="px-3 py-1 rounded-md font-medium"
            :class="
              activeTab === 'fewshots'
                ? 'bg-primary-600 text-white'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'fewshots'"
          >
            L2 黄金标尺总览（单题独立）
          </button>
        </div>
        <BaseButton
          size="sm"
          variant="secondary"
          @click="activeTab === 'reviews' ? loadReviews() : loadFewShots()"
        >
          刷新台账
        </BaseButton>
      </div>

      <div
        v-if="errorMsg"
        class="px-3 py-2 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 text-rose-700 dark:text-rose-300 text-xs"
      >
        {{ errorMsg }}
      </div>
      <div
        v-if="noticeMsg"
        class="px-3 py-2 rounded-lg bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 text-emerald-700 dark:text-emerald-300 text-xs"
      >
        {{ noticeMsg }}
      </div>

      <template v-if="activeTab === 'reviews'">
        <div class="grid gap-3 sm:grid-cols-4">
          <MetricCard
            label="累计 L3 标定"
            :value="reviewLedger?.summary.total ?? 0"
            hint="人工抽检留痕"
          />
          <MetricCard
            label="通过 / 失败"
            :value="`${reviewLedger?.summary.pass_count ?? 0} / ${reviewLedger?.summary.fail_count ?? 0}`"
            hint="人工最终判定"
          />
          <MetricCard
            label="人机一致率"
            :value="
              reviewLedger?.summary.alignment_rate != null
                ? `${Math.round(reviewLedger.summary.alignment_rate * 100)}%`
                : '-'
            "
            hint="与机器裁判口径对比"
          />
          <MetricCard
            label="人工纠偏条数"
            :value="reviewLedger?.summary.override_count ?? 0"
            hint="与裁判意见不一致"
          />
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div class="w-56">
            <BaseSelect v-model="filterSuiteId" :options="suiteFilterOptions" />
          </div>
          <label
            class="flex items-center gap-2 cursor-pointer text-gray-600 dark:text-dark-300"
          >
            <input v-model="overrideOnly" type="checkbox" class="rounded" />
            <span>仅看人工纠偏（与机器裁判不一致）</span>
          </label>
        </div>

        <EmptyState
          v-if="!loading && !reviewLedger?.items.length"
          title="暂无符合条件的 L3 人工标定记录"
          description="在「打擂任务大厅 → 展开单题详情」点击标为通过/失败后，所有标定记录都会汇总在此。"
        />

        <div v-else class="max-h-80 overflow-y-auto space-y-2 pr-1">
          <div
            v-for="item in reviewLedger?.items || []"
            :key="item.id"
            class="p-3 rounded-lg border border-gray-200 dark:border-dark-700 text-xs bg-white dark:bg-dark-800 space-y-1.5"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-mono font-semibold">{{ item.case_key }}</span>
                <span class="text-gray-400">
                  {{ item.suite_name || item.suite_id.slice(0, 8) }} · #{{
                    item.run_id.slice(0, 8)
                  }}
                </span>
                <StatusPill
                  :tone="item.human_verdict === 'pass' ? 'success' : 'danger'"
                >
                  人工: {{ item.human_verdict === "pass" ? "通过" : "失败" }}
                </StatusPill>
                <StatusPill
                  v-if="item.aligned_with_judge !== null"
                  :tone="item.aligned_with_judge ? 'neutral' : 'warning'"
                >
                  {{ item.aligned_with_judge ? "人机一致" : "人工纠偏" }}
                </StatusPill>
                <span v-if="item.overall_score != null" class="text-gray-500">
                  机器得分 {{ Math.round(item.overall_score * 100) }}%
                </span>
              </div>
              <div class="flex items-center gap-1.5">
                <BaseButton
                  size="sm"
                  variant="secondary"
                  @click="
                    handleToggleVerdict(
                      item.id,
                      item.human_verdict === 'pass' ? 'fail' : 'pass',
                      item.reason,
                    )
                  "
                >
                  {{ item.human_verdict === "pass" ? "改标失败" : "改标通过" }}
                </BaseButton>
                <BaseButton
                  size="sm"
                  variant="secondary"
                  @click="emit('openRun', item.run_id)"
                >
                  跳转详情
                </BaseButton>
                <BaseButton
                  size="sm"
                  variant="danger"
                  @click="handleDeleteReview(item.id)"
                >
                  撤销
                </BaseButton>
              </div>
            </div>
            <div v-if="item.reason" class="text-gray-700 dark:text-dark-200">
              理由：{{ item.reason }}
            </div>
          </div>
        </div>
      </template>

      <template v-else>
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div class="flex items-center gap-2">
            <span class="text-gray-500">选择评测集:</span>
            <div class="w-60">
              <BaseSelect
                v-model="selectedFewShotSuiteId"
                :options="fewShotSuiteOptions"
              />
            </div>
            <span v-if="fewShotLedger" class="text-gray-500">
              共 {{ fewShotLedger.total_examples }} 条黄金标尺（当前版本:
              {{
                fewShotLedger.latest_version_num
                  ? `v${fewShotLedger.latest_version_num}`
                  : "未冻结"
              }}）
            </span>
          </div>
          <BaseButton
            v-if="fewShotLedger?.can_manage"
            size="sm"
            variant="primary"
            @click="emit('goPublish', fewShotLedger.suite_id)"
          >
            前往考题表格冻结发布 →
          </BaseButton>
        </div>

        <EmptyState
          v-if="!loading && !fewShotLedger?.items.length"
          title="该评测集暂未沉淀 L2 黄金标尺"
          description="可在「打擂任务大厅 → 展开单题详情」填写判定理由并点击「📌 沉淀为 L2 标尺」，或到「考题表格汇总 → 高级配置」添加。"
        />

        <div v-else class="max-h-80 overflow-y-auto space-y-2.5 pr-1">
          <div
            v-for="group in fewShotLedger?.items || []"
            :key="`${group.case_key}-${group.metric_name}`"
            class="p-3 rounded-lg border border-gray-200 dark:border-dark-700 text-xs bg-white dark:bg-dark-800 space-y-2"
          >
            <div class="flex items-center justify-between">
              <div class="flex items-center gap-2">
                <span class="font-mono font-semibold">{{
                  group.case_key
                }}</span>
                <StatusPill tone="info"
                  >L2 · {{ group.metric_name }}</StatusPill
                >
                <span class="text-gray-500">槽位 {{ group.count }}/3</span>
              </div>
            </div>
            <div
              v-for="(ex, idx) in group.examples"
              :key="idx"
              class="p-2.5 rounded border border-gray-100 dark:border-dark-700 bg-gray-50 dark:bg-dark-900/60 space-y-1"
            >
              <div class="flex items-center justify-between">
                <StatusPill tone="warning">{{ ex.tier }}</StatusPill>
                <BaseButton
                  v-if="fewShotLedger?.can_manage"
                  size="sm"
                  variant="danger"
                  @click="
                    handleRemoveFewShotEntry(
                      group.case_key,
                      group.metric_name,
                      idx,
                    )
                  "
                >
                  移除
                </BaseButton>
              </div>
              <div v-if="ex.input_summary" class="text-gray-500 truncate">
                输入：{{ ex.input_summary }}
              </div>
              <div v-if="ex.output_summary" class="text-gray-500 truncate">
                输出：{{ ex.output_summary }}
              </div>
              <div class="text-gray-800 dark:text-dark-100">
                判定理由：{{ ex.rationale }}
              </div>
            </div>
          </div>
        </div>
      </template>
    </div>
  </BaseDialog>
</template>
