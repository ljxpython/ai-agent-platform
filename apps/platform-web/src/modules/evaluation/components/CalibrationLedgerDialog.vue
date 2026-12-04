<script setup lang="ts">
import { computed, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StateBanner from "@/components/platform/StateBanner.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import {
  deleteHumanReview,
  getRunReviewSample,
  listHumanReviews,
  listSuiteFewShots,
  submitHumanReview,
  updateCaseFewShots,
  updateHumanReview,
  type BlindReviewSampleItem,
  type EvalRunItem,
  type EvalSuiteItem,
  type HumanReviewLedgerResponse,
  type RunReviewSampleResponse,
  type SuiteFewShotLedgerResponse,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  projectId: string;
  suites: EvalSuiteItem[];
  defaultSuiteId?: string;
  runs?: EvalRunItem[];
  defaultRunId?: string;
}>();

const emit = defineEmits<{
  close: [];
  openRun: [runId: string];
  goPublish: [suiteId: string];
  changed: [];
}>();

const activeTab = ref<"reviews" | "fewshots" | "blind_sample">("reviews");
const loading = ref(false);
const errorMsg = ref("");
const noticeMsg = ref("");

const filterSuiteId = ref("ALL");
const overrideOnly = ref(false);
const reviewLedger = ref<HumanReviewLedgerResponse | null>(null);

const selectedFewShotSuiteId = ref("");
const fewShotLedger = ref<SuiteFewShotLedgerResponse | null>(null);

const selectedSampleRunId = ref("");
const sampleRatio = ref("0.15");
const blindSampleData = ref<RunReviewSampleResponse | null>(null);
const blindReasons = ref<Record<string, string>>({});
const blindSubmitted = ref<
  Record<
    string,
    { human_verdict: "pass" | "fail"; aligned_with_judge: boolean | null }
  >
>({});
const blindBusyId = ref<string | null>(null);

const sampleRatioOptions = [
  { label: "10% 抽检", value: "0.1" },
  { label: "15% 标准抽检（推荐）", value: "0.15" },
  { label: "25% 深度抽检", value: "0.25" },
];

const terminalRunOptions = computed(() =>
  (props.runs ?? [])
    .filter((r) => ["completed", "failed"].includes(r.status))
    .map((r) => ({
      label: `#${r.id.slice(0, 8)} · ${r.suite_name || r.suite_id.slice(0, 8)} (${r.target_model_name || r.target_model_id.slice(0, 8)})`,
      value: r.id,
    })),
);

const kappaDisplay = computed(() => {
  const k = reviewLedger.value?.summary.cohens_kappa;
  return typeof k === "number" ? k.toFixed(3) : "-";
});

const kappaHint = computed(() => {
  const s = reviewLedger.value?.summary;
  if (!s) return "剔除巧合一致率";
  if (s.kappa_status === "warning") return "偏低 (<0.8)，建议校准";
  if (s.kappa_status === "healthy") return "一致度健康 (≥0.8)";
  return `样本 ${s.compared_count ?? s.total}/5 条起评`;
});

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

async function loadBlindSample() {
  if (!props.projectId || !selectedSampleRunId.value) {
    blindSampleData.value = null;
    return;
  }
  loading.value = true;
  errorMsg.value = "";
  try {
    blindSampleData.value = await getRunReviewSample(
      props.projectId,
      selectedSampleRunId.value,
      { ratio: Number(sampleRatio.value || 0.15), blind: true },
    );
  } catch (e: any) {
    errorMsg.value = e?.message || "加载随机盲评样本失败";
  } finally {
    loading.value = false;
  }
}

async function handleSubmitBlindReview(
  item: BlindReviewSampleItem,
  verdict: "pass" | "fail",
) {
  errorMsg.value = "";
  noticeMsg.value = "";
  blindBusyId.value = item.run_case_id;
  try {
    const res = await submitHumanReview(props.projectId, item.run_case_id, {
      human_verdict: verdict,
      reason: blindReasons.value[item.run_case_id] ?? "",
    });
    blindSubmitted.value = {
      ...blindSubmitted.value,
      [item.run_case_id]: {
        human_verdict: verdict,
        aligned_with_judge: res.aligned_with_judge,
      },
    };
    noticeMsg.value =
      res.aligned_with_judge === true
        ? `「${item.case_key}」盲评已提交：与 AI 裁判一致。`
        : res.aligned_with_judge === false
          ? `「${item.case_key}」盲评已提交：人工纠正了 AI 裁判判定。`
          : `「${item.case_key}」盲评已提交。`;
    await loadReviews();
    emit("changed");
  } catch (e: any) {
    errorMsg.value = e?.message || "提交盲评失败";
  } finally {
    blindBusyId.value = null;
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
    if (!selectedSampleRunId.value) {
      selectedSampleRunId.value =
        props.defaultRunId || terminalRunOptions.value[0]?.value || "";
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

watch([selectedSampleRunId, sampleRatio], () => {
  if (props.show && activeTab.value === "blind_sample") void loadBlindSample();
});

watch(activeTab, (tab) => {
  if (!props.show) return;
  if (tab === "reviews") void loadReviews();
  else if (tab === "fewshots") void loadFewShots();
  else void loadBlindSample();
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
          <button
            type="button"
            class="px-3 py-1 rounded-md font-medium"
            :class="
              activeTab === 'blind_sample'
                ? 'bg-primary-600 text-white'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="activeTab = 'blind_sample'"
          >
            🎲 随机盲评抽检
          </button>
        </div>
        <BaseButton
          size="sm"
          variant="secondary"
          @click="
            activeTab === 'reviews'
              ? loadReviews()
              : activeTab === 'fewshots'
                ? loadFewShots()
                : loadBlindSample()
          "
        >
          {{ activeTab === "blind_sample" ? "重新拉取队列" : "刷新台账" }}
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
        <div class="grid gap-3 sm:grid-cols-5">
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
            hint="简单一致比例"
          />
          <MetricCard
            label="Cohen's Kappa"
            :value="kappaDisplay"
            :hint="kappaHint"
          />
          <MetricCard
            label="人工纠偏条数"
            :value="reviewLedger?.summary.override_count ?? 0"
            hint="与裁判意见不一致"
          />
        </div>

        <StateBanner
          v-if="reviewLedger?.summary.kappa_status === 'warning'"
          variant="warning"
          title="AI 裁判与人工专家一致性偏低 (Kappa < 0.8)"
          :description="`当前基于 ${reviewLedger.summary.compared_count ?? reviewLedger.summary.total} 条抽检样本的 Cohen's Kappa 为 ${kappaDisplay}，建议结合纠偏记录沉淀 Few-shot 标尺或校准裁判 Prompt。`"
        />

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

      <template v-else-if="activeTab === 'fewshots'">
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

      <template v-else>
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-gray-500">抽检场次:</span>
            <div class="w-64">
              <BaseSelect
                v-model="selectedSampleRunId"
                :options="terminalRunOptions"
              />
            </div>
            <div class="w-40">
              <BaseSelect v-model="sampleRatio" :options="sampleRatioOptions" />
            </div>
          </div>
          <span v-if="blindSampleData" class="text-gray-500">
            可抽检 {{ blindSampleData.eligible_count }} 题 · 已评
            {{ blindSampleData.reviewed_count }} 题 · 本次抽取
            {{ blindSampleData.sample_count }} 题（已隐藏 AI 原判）
          </span>
        </div>

        <EmptyState
          v-if="!terminalRunOptions.length"
          title="暂无可抽检的终态评测场次"
          description="请先在「打擂任务大厅」完成至少一场评测，再发起 10%~15% 随机盲评抽检。"
        />
        <EmptyState
          v-else-if="!loading && !blindSampleData?.items.length"
          title="该场次待盲评抽检病例已全部复核"
          description="可切换其他打擂场次继续抽检，或在「L3 人工抽检标定台账」查看 Cohen's Kappa 一致度。"
        />

        <div v-else class="max-h-96 overflow-y-auto space-y-3 pr-1">
          <div
            v-for="item in blindSampleData?.items || []"
            :key="item.run_case_id"
            class="p-3 rounded-lg border border-gray-200 dark:border-dark-700 text-xs bg-white dark:bg-dark-800 space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <span class="font-mono font-semibold">{{ item.case_key }}</span>
                <StatusPill tone="info">盲评中（AI 分数已脱敏）</StatusPill>
                <StatusPill
                  v-if="blindSubmitted[item.run_case_id]"
                  :tone="
                    blindSubmitted[item.run_case_id].aligned_with_judge ===
                    false
                      ? 'warning'
                      : 'success'
                  "
                >
                  {{
                    blindSubmitted[item.run_case_id].aligned_with_judge ===
                    false
                      ? "已纠偏 AI 裁判"
                      : "已提交 · 与 AI 一致"
                  }}
                </StatusPill>
              </div>
            </div>
            <div
              v-if="item.case_snapshot?.prompt_summary"
              class="text-gray-700 dark:text-dark-200"
            >
              <span class="font-medium text-gray-500">题目：</span>
              {{ item.case_snapshot.prompt_summary }}
            </div>
            <div class="grid gap-2 sm:grid-cols-2">
              <div
                class="p-2 rounded bg-emerald-50/50 dark:bg-emerald-950/20 border border-emerald-200/60 dark:border-emerald-800/40"
              >
                <div
                  class="text-[11px] font-medium text-emerald-700 dark:text-emerald-300 mb-0.5"
                >
                  期望参考答案
                </div>
                <div
                  class="text-gray-800 dark:text-dark-100 whitespace-pre-wrap break-words"
                >
                  {{
                    item.case_snapshot?.expected_answer ||
                    "（主观/行为题，无字面参考答案）"
                  }}
                </div>
              </div>
              <div
                class="p-2 rounded bg-gray-50 dark:bg-dark-900/60 border border-gray-200/70 dark:border-dark-700"
              >
                <div class="text-[11px] font-medium text-gray-500 mb-0.5">
                  Agent 实际回答
                </div>
                <div
                  class="text-gray-800 dark:text-dark-100 whitespace-pre-wrap break-words max-h-28 overflow-y-auto"
                >
                  {{ item.final_answer || "（无文本输出）" }}
                </div>
              </div>
            </div>
            <div
              v-if="item.tool_events.length"
              class="flex flex-wrap gap-1.5 text-[11px]"
            >
              <span class="text-gray-400">工具轨迹:</span>
              <span
                v-for="(t, idx) in item.tool_events"
                :key="idx"
                class="px-1.5 py-0.5 rounded bg-gray-100 dark:bg-dark-900 font-mono"
              >
                {{ t.name }} [{{ t.status || "executed" }}]
              </span>
            </div>
            <div
              v-if="!blindSubmitted[item.run_case_id]"
              class="flex flex-wrap items-center gap-2 pt-1"
            >
              <input
                v-model="blindReasons[item.run_case_id]"
                type="text"
                placeholder="填写盲评判定依据（可选）"
                class="flex-1 min-w-[180px] rounded border border-gray-300 dark:border-dark-600 bg-white dark:bg-dark-900 px-2.5 py-1 text-xs"
              />
              <BaseButton
                size="sm"
                variant="primary"
                :disabled="blindBusyId === item.run_case_id"
                @click="handleSubmitBlindReview(item, 'pass')"
              >
                ✓ 人工判通过
              </BaseButton>
              <BaseButton
                size="sm"
                variant="danger"
                :disabled="blindBusyId === item.run_case_id"
                @click="handleSubmitBlindReview(item, 'fail')"
              >
                ✗ 人工判未达标
              </BaseButton>
            </div>
          </div>
        </div>
      </template>
    </div>
  </BaseDialog>
</template>
