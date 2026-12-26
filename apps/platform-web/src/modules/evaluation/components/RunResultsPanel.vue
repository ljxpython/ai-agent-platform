<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseIcon from "@/components/base/BaseIcon.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import SurfaceCard from "@/components/base/SurfaceCard.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import MetricCard from "@/components/platform/MetricCard.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import FloatingCompareDock from "@/modules/evaluation/components/FloatingCompareDock.vue";
import MatrixGroupCard from "@/modules/evaluation/components/MatrixGroupCard.vue";
import RunEvidenceDetail from "@/modules/evaluation/components/RunEvidenceDetail.vue";
import {
  buildMatrixEntries,
  formatDurationSeconds,
  formatScorePct,
  formatScoreShort,
  latestLogLine,
  runPassRate,
  runProgress,
  runScore,
} from "@/modules/evaluation/utils/runMetrics";
import { resolveRunStatusDisplay } from "@/modules/evaluation/utils/runStatus";
import type {
  EvalRunCaseItem,
  EvalRunItem,
  EvalSuiteItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  runs: EvalRunItem[];
  suites: EvalSuiteItem[];
  activeRun: EvalRunItem | null;
  runCases: EvalRunCaseItem[];
}>();

const emit = defineEmits<{
  selectRun: [runId: string];
  control: [
    runId: string,
    action: "pause" | "resume" | "retry_failed" | "rescore" | "cancel",
  ];
  compare: [baselineId: string, candidateId: string];
  compareGroup: [runIds: string[]];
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
  openGroupDiagnosis: [runIds: string[], label: string];
  rerunSuite: [suiteId: string];
  launchNewBattle: [];
  toggleSandbox: [];
  deleteRun: [run: EvalRunItem];
  openLogs: [run: EvalRunItem];
  openSuiteHistory: [suiteId: string, suiteName: string, items: EvalRunItem[]];
}>();

const selectedCompareIds = ref<string[]>([]);
const compareLimitWarning = ref("");
const expandedSuites = ref<Record<string, boolean>>({});
const hasInitializedSuites = ref(false);
const expandedRunId = ref<string | null>(props.activeRun?.id ?? null);
const triggerFilter = ref<"all" | "patrol" | "manual">("all");
const selectedSuiteFilter = ref<string>("all");
const searchText = ref("");
const viewMode = ref<"dataset" | "timeline">("dataset");

const inFlightStatuses = new Set(["queued", "running", "rescoring", "paused"]);

const inFlightRuns = computed(() =>
  props.runs
    .filter((r) => inFlightStatuses.has(r.status))
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? "")),
);

const allHistoryRuns = computed(() =>
  props.runs.filter((r) => !inFlightStatuses.has(r.status)),
);

const suiteFilterOptions = computed(() => {
  const seen = new Map<string, string>();
  const suiteNameById = new Map(props.suites.map((s) => [s.id, s.name]));
  for (const r of allHistoryRuns.value) {
    if (!seen.has(r.suite_id)) {
      seen.set(
        r.suite_id,
        r.suite_name ||
          suiteNameById.get(r.suite_id) ||
          `题库 ${r.suite_id.slice(0, 8)}`,
      );
    }
  }
  return [
    { label: `全部评测集 (${seen.size})`, value: "all" },
    ...Array.from(seen.entries()).map(([id, name]) => ({
      label: name,
      value: id,
    })),
  ];
});

const historyRuns = computed(() => {
  const kw = searchText.value.trim().toLowerCase();
  return allHistoryRuns.value.filter((r) => {
    if (triggerFilter.value === "patrol" && r.trigger_type !== "patrol") {
      return false;
    }
    if (triggerFilter.value === "manual" && r.trigger_type === "patrol") {
      return false;
    }
    if (
      selectedSuiteFilter.value !== "all" &&
      r.suite_id !== selectedSuiteFilter.value
    ) {
      return false;
    }
    if (kw) {
      const hay = [
        r.id,
        r.suite_name,
        r.target_model_name,
        r.target_graph_id,
        r.target_project_name,
        r.patrol_name,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });
});

const patrolHistoryCount = computed(
  () => allHistoryRuns.value.filter((r) => r.trigger_type === "patrol").length,
);

const runningCount = computed(
  () =>
    props.runs.filter(
      (r) =>
        r.status === "running" ||
        r.status === "queued" ||
        r.status === "rescoring",
    ).length,
);

const averageScore = computed(() => {
  const vals = historyRuns.value
    .map(runScore)
    .filter((v): v is number => v !== null);
  if (!vals.length) return "-";
  return `${Math.round((vals.reduce((a, b) => a + b, 0) / vals.length) * 100)}%`;
});

const bestPassRate = computed(() => {
  const vals = historyRuns.value
    .map(runPassRate)
    .filter((v): v is number => v !== null);
  if (!vals.length) return "0%";
  return `${Math.round(Math.max(...vals) * 100)}%`;
});

const groupedRuns = computed(() => {
  const suiteNameById = new Map(props.suites.map((s) => [s.id, s.name]));
  const map = new Map<string, EvalRunItem[]>();
  for (const run of historyRuns.value) {
    const arr = map.get(run.suite_id) ?? [];
    arr.push(run);
    map.set(run.suite_id, arr);
  }
  return [...map.entries()]
    .map(([suiteId, items]) => {
      const sorted = [...items].sort((a, b) =>
        (b.created_at ?? "").localeCompare(a.created_at ?? ""),
      );
      const scores = sorted
        .map(runScore)
        .filter((v): v is number => v !== null);
      const bestRun =
        [...sorted].sort(
          (a, b) => (runScore(b) ?? -1) - (runScore(a) ?? -1),
        )[0] ?? null;
      const best = scores.length ? Math.max(...scores) : null;
      const bestPass = bestRun ? runPassRate(bestRun) : null;
      const latest = scores[0] ?? null;
      const prev = scores[1] ?? null;
      const delta = latest !== null && prev !== null ? latest - prev : null;
      const models = Array.from(
        new Set(sorted.map((r) => r.target_model_name || r.target_graph_id)),
      );
      return {
        suiteId,
        suiteName:
          sorted[0]?.suite_name ||
          suiteNameById.get(suiteId) ||
          `题库 ${suiteId.slice(0, 8)}`,
        targetProjectName:
          sorted[0]?.target_project_name ||
          sorted[0]?.target_project_id.slice(0, 8),
        items: sorted,
        entries: buildMatrixEntries(sorted),
        models,
        bestScore: best,
        bestPassRate: bestPass,
        latestScore: latest,
        latestCreatedAt: sorted[0]?.created_at ?? "",
        delta,
      };
    })
    .sort((a, b) => b.latestCreatedAt.localeCompare(a.latestCreatedAt));
});

const timelineEntries = computed(() => buildMatrixEntries(historyRuns.value));

const selectedCompareRuns = computed(() => {
  const byId = new Map(props.runs.map((r) => [r.id, r]));
  return selectedCompareIds.value
    .map((id) => byId.get(id))
    .filter((r): r is EvalRunItem => Boolean(r));
});

// 仅首次拉取到归档组时默认展开第 1 个评测集，其余默认折叠且不覆盖用户手工状态
watch(
  groupedRuns,
  (groups) => {
    if (!hasInitializedSuites.value && groups.length > 0) {
      hasInitializedSuites.value = true;
      expandedSuites.value = { [groups[0].suiteId]: true };
    }
  },
  { immediate: true },
);

watch(
  () => props.activeRun?.id,
  async (newId) => {
    if (newId) {
      expandedRunId.value = newId;
      const target = props.runs.find((r) => r.id === newId) ?? props.activeRun;
      if (target) {
        if (
          (triggerFilter.value === "manual" &&
            target.trigger_type === "patrol") ||
          (triggerFilter.value === "patrol" && target.trigger_type !== "patrol")
        ) {
          triggerFilter.value = "all";
        }
        if (target.suite_id) {
          expandedSuites.value[target.suite_id] = true;
        }
      }
      await nextTick();
      if (typeof document !== "undefined") {
        const el = document.querySelector(`[data-run-id="${newId}"]`);
        el?.scrollIntoView?.({ behavior: "smooth", block: "center" });
      }
    } else if (!props.runs.some((r) => r.id === expandedRunId.value)) {
      expandedRunId.value = null;
    }
  },
  { immediate: true },
);

watch(
  () => props.runs,
  (rows) => {
    const existing = new Set(rows.map((r) => r.id));
    selectedCompareIds.value = selectedCompareIds.value.filter((id) =>
      existing.has(id),
    );
  },
);

function isSuiteExpanded(suiteId: string): boolean {
  return Boolean(expandedSuites.value[suiteId]);
}

function toggleSuiteExpand(suiteId: string) {
  expandedSuites.value[suiteId] = !isSuiteExpanded(suiteId);
}

function isRunExpanded(runId: string): boolean {
  return expandedRunId.value === runId && props.activeRun?.id === runId;
}

function toggleRunEvidence(runId: string) {
  if (expandedRunId.value === runId) {
    expandedRunId.value = null;
  } else {
    expandedRunId.value = runId;
    emit("selectRun", runId);
  }
}

function toggleCompare(runId: string) {
  compareLimitWarning.value = "";
  if (selectedCompareIds.value.includes(runId)) {
    selectedCompareIds.value = selectedCompareIds.value.filter(
      (id) => id !== runId,
    );
    return;
  }
  if (selectedCompareIds.value.length >= 4) {
    compareLimitWarning.value = "最多同时选择 4 场打擂进行深度对比";
    return;
  }
  selectedCompareIds.value = [...selectedCompareIds.value, runId];
}

function launchSelectedCompare() {
  if (selectedCompareIds.value.length >= 2) {
    emit("compareGroup", [...selectedCompareIds.value]);
    return;
  }
  if (selectedCompareIds.value.length === 1) {
    const singleId = selectedCompareIds.value[0];
    const peer =
      historyRuns.value.find((r) => r.id !== singleId)?.id ?? singleId;
    emit("compare", peer, singleId);
    return;
  }
  if (historyRuns.value.length >= 2) {
    const sorted = [...historyRuns.value].sort((a, b) =>
      (b.created_at ?? "").localeCompare(a.created_at ?? ""),
    );
    emit("compare", sorted[1].id, sorted[0].id);
  }
}

function handleMatrixCompare(matrixRuns: EvalRunItem[]) {
  const ids = matrixRuns.slice(0, 4).map((r) => r.id);
  if (ids.length >= 2) {
    emit("compareGroup", ids);
  }
}

function triggerGroupDiagnosis() {
  if (selectedCompareIds.value.length >= 2) {
    emit(
      "openGroupDiagnosis",
      [...selectedCompareIds.value],
      `已选 ${selectedCompareIds.value.length} 场打擂`,
    );
    return;
  }
  const latestPerSuite = groupedRuns.value
    .map((g) => g.items[0]?.id)
    .filter((id): id is string => Boolean(id));
  if (latestPerSuite.length > 0) {
    emit(
      "openGroupDiagnosis",
      latestPerSuite,
      `当前归档 ${latestPerSuite.length} 个评测集最新场次`,
    );
  }
}

function resetFilters() {
  triggerFilter.value = "all";
  selectedSuiteFilter.value = "all";
  searchText.value = "";
}
</script>

<template>
  <div class="space-y-4 pb-20">
    <section class="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
      <MetricCard
        label="总打擂场次"
        :value="runs.length"
        hint="已归档+进行中"
        icon="activity"
        tone="primary"
      />
      <MetricCard
        label="正在并发打擂"
        :value="runningCount"
        hint="支持暂停与断点续跑"
        icon="refresh"
        tone="info"
      />
      <MetricCard
        label="历史平均综合分"
        :value="averageScore"
        hint="全题库加权均分"
        icon="overview"
        tone="success"
      />
      <MetricCard
        label="最高全项通过率"
        :value="bestPassRate"
        hint="TSR / Pass@1"
        icon="shield"
        tone="warning"
      />
    </section>

    <!-- 模块 1：正在进行的打擂队列 -->
    <SurfaceCard v-if="inFlightRuns.length" class="p-4 space-y-3">
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2">
          <span class="size-2 rounded-full bg-amber-500 animate-ping" />
          <h3 class="text-sm font-semibold">
            正在进行的打擂队列 ({{ inFlightRuns.length }})
          </h3>
        </div>
        <span class="text-xs text-gray-500">
          支持实时进度追踪、Case 完成度核查与终端日志流
        </span>
      </div>

      <div class="space-y-3">
        <div
          v-for="r in inFlightRuns"
          :key="r.id"
          :data-run-id="r.id"
          class="rounded-xl border border-amber-300/60 dark:border-amber-700/50 bg-amber-50/20 dark:bg-amber-950/10 overflow-hidden"
        >
          <div class="h-1 w-full bg-amber-100 dark:bg-dark-800">
            <div
              class="h-full bg-amber-500 transition-all duration-300"
              :style="{ width: `${runProgress(r).percent}%` }"
            />
          </div>

          <div class="p-3.5 space-y-2.5 text-xs">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="space-y-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="font-mono font-semibold text-sm">
                    打擂 #{{ r.id.slice(0, 8) }}
                  </span>
                  <StatusPill :tone="resolveRunStatusDisplay(r).tone">
                    {{ resolveRunStatusDisplay(r).label }} ·
                    {{ runProgress(r).percent }}%
                  </StatusPill>
                  <StatusPill v-if="r.trigger_type === 'patrol'" tone="info">
                    定时巡检{{ r.patrol_name ? ` · ${r.patrol_name}` : "" }}
                  </StatusPill>
                  <StatusPill tone="neutral">{{
                    r.target_graph_id
                  }}</StatusPill>
                  <span
                    v-if="r.target_model_name"
                    class="px-1.5 py-0.5 rounded bg-gray-100 dark:bg-dark-800 text-gray-600 dark:text-dark-300 text-[11px]"
                  >
                    {{ r.target_model_name }}
                  </span>
                  <span
                    v-if="r.suite_name"
                    class="font-medium text-gray-700 dark:text-dark-200"
                  >
                    {{ r.suite_name }}
                  </span>
                </div>
                <div class="text-[11px] text-gray-500 font-mono">
                  已完成 {{ runProgress(r).done }}/{{
                    runProgress(r).active_total ?? runProgress(r).total
                  }}
                  题 · 执行中 {{ runProgress(r).running }} · 待执行
                  {{ runProgress(r).pending }} · 失败/异常
                  {{ runProgress(r).failed + runProgress(r).error }} · 并发
                  {{ r.concurrency }}
                </div>
              </div>

              <div class="flex flex-wrap items-center gap-1.5">
                <BaseButton
                  size="sm"
                  variant="secondary"
                  @click="emit('openLogs', r)"
                >
                  📋 实时日志
                </BaseButton>
                <BaseButton
                  size="sm"
                  :variant="isRunExpanded(r.id) ? 'primary' : 'secondary'"
                  @click="toggleRunEvidence(r.id)"
                >
                  {{ isRunExpanded(r.id) ? "收起详情 ▲" : "进度详情 ▼" }}
                </BaseButton>
                <BaseButton
                  v-if="r.status === 'running' || r.status === 'queued'"
                  size="sm"
                  variant="secondary"
                  @click="emit('control', r.id, 'pause')"
                >
                  ⏸ 暂停
                </BaseButton>
                <BaseButton
                  v-if="r.status === 'paused'"
                  size="sm"
                  variant="secondary"
                  @click="emit('control', r.id, 'resume')"
                >
                  ▶ 继续
                </BaseButton>
                <BaseButton
                  v-if="r.status !== 'rescoring'"
                  size="sm"
                  variant="danger"
                  @click="emit('control', r.id, 'cancel')"
                >
                  中止
                </BaseButton>
                <BaseButton
                  v-if="r.status === 'paused'"
                  size="sm"
                  variant="danger"
                  @click="emit('deleteRun', r)"
                >
                  🗑 删除
                </BaseButton>
              </div>
            </div>

            <div
              class="h-1.5 w-full rounded-full bg-gray-200 dark:bg-dark-700 overflow-hidden"
            >
              <div
                class="h-full bg-primary-600 transition-all duration-300"
                :style="{ width: `${runProgress(r).percent}%` }"
              />
            </div>

            <div
              v-if="latestLogLine(r)"
              class="px-2.5 py-1.5 rounded bg-slate-900/90 text-slate-200 font-mono text-[11px] truncate"
            >
              &gt; {{ latestLogLine(r) }}
            </div>
          </div>

          <RunEvidenceDetail
            v-if="isRunExpanded(r.id) && activeRun"
            :active-run="activeRun"
            :run-cases="runCases"
            @collapse="toggleRunEvidence(r.id)"
            @control="(id, action) => emit('control', id, action)"
            @review="
              (rcId, verdict, reason) => emit('review', rcId, verdict, reason)
            "
            @update-review="
              (revId, verdict, reason) =>
                emit('updateReview', revId, verdict, reason)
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
      </div>
    </SurfaceCard>

    <!-- 模块 2：历史打擂成果归档 -->
    <SurfaceCard class="p-4 space-y-3.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 class="text-sm font-semibold">
            历史打擂成果归档 ({{ groupedRuns.length }} 个评测集 ·
            {{ historyRuns.length }} 场)
          </h3>
          <p class="text-xs text-gray-500">
            同评测集默认折叠收纳（仅首组展开），支持勾选 2～4
            场或同矩阵批次直接开启多维深度对撞 PK
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <BaseButton
            size="sm"
            variant="secondary"
            @click="emit('toggleSandbox')"
          >
            设为专用测试靶场
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="historyRuns.length === 0"
            data-testid="group-diagnosis-btn"
            @click="triggerGroupDiagnosis"
          >
            {{
              selectedCompareIds.length >= 2
                ? `🩺 AI 诊断已选 (${selectedCompareIds.length} 场)`
                : `🩺 AI 整组诊断 (${groupedRuns.length} 集)`
            }}
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="selectedCompareIds.length < 2 && historyRuns.length < 2"
            @click="launchSelectedCompare"
          >
            {{
              selectedCompareIds.length >= 2
                ? `⚔️ 深度对比已选 (${selectedCompareIds.length})`
                : historyRuns.length >= 2
                  ? "⚖️ 对比最近两场 PK"
                  : `横向对撞 PK (${selectedCompareIds.length}/2)`
            }}
          </BaseButton>
          <BaseButton
            v-if="suites.length > 0"
            size="sm"
            variant="primary"
            @click="emit('launchNewBattle')"
          >
            ⚔️ 发起新打擂
          </BaseButton>
        </div>
      </div>

      <!-- 多维过滤与视图切换工具条 -->
      <div
        class="flex flex-wrap items-center justify-between gap-2.5 p-2.5 rounded-xl bg-gray-50/80 dark:bg-dark-800/50 border border-gray-200/80 dark:border-dark-700"
      >
        <div class="flex flex-wrap items-center gap-2 text-xs">
          <div
            class="inline-flex rounded-lg border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900 p-0.5"
          >
            <button
              type="button"
              class="px-2.5 py-1 rounded-md transition-colors cursor-pointer"
              :class="
                triggerFilter === 'all'
                  ? 'bg-primary-600 text-white'
                  : 'text-gray-600 dark:text-dark-300'
              "
              @click="triggerFilter = 'all'"
            >
              全部
            </button>
            <button
              type="button"
              class="px-2.5 py-1 rounded-md transition-colors cursor-pointer"
              :class="
                triggerFilter === 'patrol'
                  ? 'bg-primary-600 text-white'
                  : 'text-gray-600 dark:text-dark-300'
              "
              @click="triggerFilter = 'patrol'"
            >
              定时巡检 ({{ patrolHistoryCount }})
            </button>
            <button
              type="button"
              class="px-2.5 py-1 rounded-md transition-colors cursor-pointer"
              :class="
                triggerFilter === 'manual'
                  ? 'bg-primary-600 text-white'
                  : 'text-gray-600 dark:text-dark-300'
              "
              @click="triggerFilter = 'manual'"
            >
              手动打擂
            </button>
          </div>

          <div v-if="suiteFilterOptions.length > 2" class="w-48">
            <BaseSelect
              v-model="selectedSuiteFilter"
              :options="suiteFilterOptions"
            />
          </div>

          <div class="w-full sm:w-52">
            <BaseInput
              v-model="searchText"
              data-testid="arena-search-input"
              placeholder="搜索题库/模型/Graph/ID..."
            />
          </div>
        </div>

        <div
          class="inline-flex rounded-lg border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900 p-0.5 text-xs"
        >
          <button
            type="button"
            data-testid="view-mode-dataset"
            class="px-2.5 py-1 rounded-md font-medium transition-colors cursor-pointer"
            :class="
              viewMode === 'dataset'
                ? 'bg-indigo-600 text-white shadow-xs'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="viewMode = 'dataset'"
          >
            📚 评测集聚类
          </button>
          <button
            type="button"
            data-testid="view-mode-timeline"
            class="px-2.5 py-1 rounded-md font-medium transition-colors cursor-pointer"
            :class="
              viewMode === 'timeline'
                ? 'bg-indigo-600 text-white shadow-xs'
                : 'text-gray-600 dark:text-dark-300'
            "
            @click="viewMode = 'timeline'"
          >
            🕒 时间流水
          </button>
        </div>
      </div>

      <EmptyState
        v-if="!historyRuns.length"
        :title="
          allHistoryRuns.length > 0
            ? '未匹配到符合筛选条件的打擂记录'
            : '尚无已归档评测记录'
        "
        :description="
          allHistoryRuns.length > 0
            ? '可尝试清空关键词搜索或重置评测集与触发类型筛选。'
            : '请从“题库资产全景”或“考题表格汇总”点击“发起评测打擂”启动并发评测，运行完成后将在此归档。'
        "
      >
        <template v-if="allHistoryRuns.length > 0" #actions>
          <BaseButton size="sm" variant="secondary" @click="resetFilters">
            重置筛选条件
          </BaseButton>
        </template>
      </EmptyState>

      <!-- 视图 A：按评测集聚类折叠视图 -->
      <div v-else-if="viewMode === 'dataset'" class="space-y-3">
        <div
          v-for="group in groupedRuns"
          :key="group.suiteId"
          :data-suite-group="group.suiteId"
          class="rounded-xl border transition-all overflow-hidden"
          :class="
            isSuiteExpanded(group.suiteId)
              ? 'border-indigo-300/80 dark:border-indigo-800/70 shadow-xs'
              : 'border-gray-200 dark:border-dark-700'
          "
        >
          <!-- 评测集折叠头部（整行可点击展开/收起） -->
          <div
            class="p-3.5 bg-gray-50/90 dark:bg-dark-800/60 flex flex-wrap items-center justify-between gap-3 cursor-pointer select-none hover:bg-gray-100/70 dark:hover:bg-dark-800"
            @click="toggleSuiteExpand(group.suiteId)"
          >
            <div class="flex items-center gap-2.5 text-xs min-w-0">
              <span
                class="p-1 rounded-md bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-700 text-gray-500 shrink-0"
              >
                <BaseIcon
                  :name="
                    isSuiteExpanded(group.suiteId)
                      ? 'chevron-down'
                      : 'chevron-right'
                  "
                  size="xs"
                  :class="
                    isSuiteExpanded(group.suiteId) ? 'text-indigo-600' : ''
                  "
                />
              </span>
              <div class="space-y-1 min-w-0">
                <div class="flex flex-wrap items-center gap-2">
                  <strong
                    class="text-sm text-gray-900 dark:text-dark-100 truncate max-w-md"
                  >
                    {{ group.suiteName }}
                  </strong>
                  <StatusPill tone="neutral">
                    共 {{ group.items.length }} 场打擂
                  </StatusPill>
                  <span class="text-gray-500">
                    靶场: {{ group.targetProjectName }}
                  </span>
                </div>
                <div
                  class="flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500"
                >
                  <span v-if="group.latestCreatedAt" class="font-mono">
                    最近:
                    {{
                      new Date(group.latestCreatedAt).toLocaleString("zh-CN", {
                        month: "2-digit",
                        day: "2-digit",
                        hour: "2-digit",
                        minute: "2-digit",
                      })
                    }}
                  </span>
                  <span>·</span>
                  <span>覆盖模型/图:</span>
                  <span
                    v-for="modelLabel in group.models.slice(0, 4)"
                    :key="modelLabel"
                    class="px-1.5 py-0.5 rounded bg-indigo-50 dark:bg-indigo-950/40 text-indigo-700 dark:text-indigo-300 border border-indigo-200/60 dark:border-indigo-800/40 font-mono text-[10px]"
                  >
                    {{ modelLabel }}
                  </span>
                  <span v-if="group.models.length > 4" class="text-[10px]">
                    +{{ group.models.length - 4 }}
                  </span>
                </div>
              </div>
            </div>

            <div
              class="flex flex-wrap items-center gap-2.5 text-xs"
              @click.stop
            >
              <div
                v-if="group.bestScore !== null"
                class="px-2.5 py-1 rounded-lg bg-amber-50 dark:bg-amber-950/40 border border-amber-200/80 dark:border-amber-800/50 text-amber-700 dark:text-amber-300 text-right"
              >
                <div class="text-[10px] opacity-80">🏆 历史最优</div>
                <div class="font-mono font-bold">
                  {{ formatScorePct(group.bestScore) }}
                  <span
                    v-if="group.bestPassRate !== null"
                    class="text-[10px] font-normal"
                  >
                    ({{ formatScoreShort(group.bestPassRate) }}达标)
                  </span>
                </div>
              </div>
              <div
                v-if="group.latestScore !== null"
                class="px-2.5 py-1 rounded-lg bg-white dark:bg-dark-900 border border-gray-200/80 dark:border-dark-700 text-right"
              >
                <div class="text-[10px] text-gray-500">最新 / 涨跌</div>
                <div class="font-mono font-semibold">
                  {{ formatScorePct(group.latestScore) }}
                  <span
                    v-if="group.delta !== null"
                    :class="
                      group.delta >= 0 ? 'text-emerald-600' : 'text-rose-600'
                    "
                  >
                    ({{ group.delta >= 0 ? "+" : ""
                    }}{{ Math.round(group.delta * 1000) / 10 }}%)
                  </span>
                </div>
              </div>
              <BaseButton
                size="sm"
                variant="secondary"
                @click="
                  emit(
                    'openSuiteHistory',
                    group.suiteId,
                    group.suiteName,
                    group.items,
                  )
                "
              >
                📊 历史指标对比
              </BaseButton>
              <BaseButton
                size="sm"
                variant="secondary"
                @click="
                  group.items.length === 1
                    ? emit('openDiagnosis', group.items[0].id)
                    : emit(
                        'openGroupDiagnosis',
                        group.items.map((r) => r.id),
                        group.suiteName,
                      )
                "
              >
                🩺 AI 诊断本组
              </BaseButton>
              <button
                type="button"
                data-testid="toggle-suite-btn"
                class="px-2 py-1 rounded-md text-indigo-600 dark:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/30 font-medium cursor-pointer"
                @click="toggleSuiteExpand(group.suiteId)"
              >
                {{
                  isSuiteExpanded(group.suiteId)
                    ? "收起时序 ▲"
                    : `展开时序 (${group.items.length}) ▼`
                }}
              </button>
            </div>
          </div>

          <!-- 展开的评测集内层：单场卡片与多模型矩阵卡片混排 -->
          <div
            v-if="isSuiteExpanded(group.suiteId)"
            class="p-3 bg-white dark:bg-dark-900 border-t border-gray-100 dark:border-dark-800 space-y-2.5"
          >
            <template
              v-for="entry in group.entries"
              :key="
                entry.type === 'matrix'
                  ? `m-${entry.matrixGroupId}`
                  : `r-${entry.run.id}`
              "
            >
              <MatrixGroupCard
                v-if="entry.type === 'matrix'"
                :matrix-group-id="entry.matrixGroupId"
                :runs="entry.runs"
                :best-run="entry.bestRun"
                :selected-compare-ids="selectedCompareIds"
                :expanded-run-id="expandedRunId"
                :active-run="activeRun"
                :run-cases="runCases"
                @toggle-compare="toggleCompare"
                @toggle-evidence="toggleRunEvidence"
                @compare-matrix="handleMatrixCompare"
                @open-logs="(r) => emit('openLogs', r)"
                @open-diagnosis="(id, ck) => emit('openDiagnosis', id, ck)"
                @delete-run="(r) => emit('deleteRun', r)"
                @control="(id, action) => emit('control', id, action)"
                @review="
                  (rcId, verdict, reason) =>
                    emit('review', rcId, verdict, reason)
                "
                @update-review="
                  (revId, verdict, reason) =>
                    emit('updateReview', revId, verdict, reason)
                "
                @delete-review="(revId) => emit('deleteReview', revId)"
                @promote-few-shot="
                  (rcId, metricName, tier, rationale) =>
                    emit('promoteFewShot', rcId, metricName, tier, rationale)
                "
              />

              <div
                v-else
                :data-run-id="entry.run.id"
                class="rounded-xl border transition-all overflow-hidden"
                :class="
                  selectedCompareIds.includes(entry.run.id)
                    ? 'border-indigo-500/80 bg-indigo-50/20 ring-1 ring-indigo-500/30 dark:bg-indigo-950/25'
                    : isRunExpanded(entry.run.id)
                      ? 'border-primary-400/80 bg-primary-50/20 dark:bg-primary-950/15'
                      : 'border-gray-200 dark:border-dark-700 hover:border-gray-300 dark:hover:border-dark-600'
                "
              >
                <div
                  class="p-3 flex flex-wrap items-center justify-between gap-3 text-xs cursor-pointer select-none"
                  @click="toggleRunEvidence(entry.run.id)"
                >
                  <div class="flex items-center gap-2.5 min-w-0">
                    <button
                      type="button"
                      class="w-5 h-5 rounded-md border flex items-center justify-center shrink-0 transition-all cursor-pointer"
                      :class="
                        selectedCompareIds.includes(entry.run.id)
                          ? 'bg-indigo-600 border-indigo-600 text-white shadow-xs'
                          : 'bg-white dark:bg-dark-900 border-gray-300 dark:border-dark-600 hover:border-indigo-400'
                      "
                      :title="
                        selectedCompareIds.includes(entry.run.id)
                          ? '已选中，点击取消对比'
                          : '点击勾选加入深度对比'
                      "
                      @click.stop="toggleCompare(entry.run.id)"
                    >
                      <BaseIcon
                        v-if="selectedCompareIds.includes(entry.run.id)"
                        name="check"
                        size="xs"
                      />
                    </button>
                    <span class="text-gray-400 shrink-0">
                      <BaseIcon
                        :name="
                          isRunExpanded(entry.run.id)
                            ? 'chevron-down'
                            : 'chevron-right'
                        "
                        size="xs"
                      />
                    </span>

                    <div class="space-y-0.5 min-w-0">
                      <div class="flex flex-wrap items-center gap-2">
                        <span class="font-mono font-semibold">
                          打擂 #{{ entry.run.id.slice(0, 8) }}
                        </span>
                        <StatusPill
                          :tone="resolveRunStatusDisplay(entry.run).tone"
                        >
                          {{ resolveRunStatusDisplay(entry.run).label }}
                        </StatusPill>
                        <StatusPill
                          v-if="entry.run.trigger_type === 'patrol'"
                          tone="info"
                        >
                          定时巡检{{
                            entry.run.patrol_name
                              ? ` · ${entry.run.patrol_name}`
                              : ""
                          }}
                        </StatusPill>
                        <StatusPill tone="neutral">{{
                          entry.run.target_graph_id
                        }}</StatusPill>
                        <span
                          v-if="entry.run.version_num"
                          class="px-1.5 py-0.5 rounded bg-gray-100 dark:bg-dark-700 font-mono text-[10px]"
                        >
                          v{{ entry.run.version_num }}
                        </span>
                        <span
                          v-if="entry.run.target_model_name"
                          class="text-gray-600 dark:text-dark-300 font-medium"
                        >
                          {{ entry.run.target_model_name }}
                        </span>
                        <span class="text-gray-500">
                          并发 {{ entry.run.concurrency }} · k={{
                            entry.run.repeat_k
                          }}
                        </span>
                      </div>
                      <div class="text-[11px] text-gray-500">
                        靶场
                        {{
                          entry.run.target_project_name ||
                          entry.run.target_project_id.slice(0, 8)
                        }}
                        <span v-if="entry.run.created_at">
                          ·
                          {{ new Date(entry.run.created_at).toLocaleString() }}
                        </span>
                      </div>
                    </div>
                  </div>

                  <div
                    class="flex flex-wrap items-center gap-2 shrink-0"
                    @click.stop
                  >
                    <div
                      class="flex items-center gap-2.5 px-2.5 py-1 rounded-lg bg-gray-50 dark:bg-dark-800 border border-gray-200/70 dark:border-dark-700 font-mono"
                    >
                      <div class="text-right">
                        <div class="text-[10px] text-gray-400">综合分</div>
                        <div class="font-bold text-gray-900 dark:text-dark-100">
                          {{ formatScorePct(runScore(entry.run)) }}
                        </div>
                      </div>
                      <div class="w-px h-5 bg-gray-200 dark:bg-dark-700" />
                      <div class="text-right">
                        <div class="text-[10px] text-gray-400">通过率</div>
                        <div class="font-semibold text-indigo-600">
                          {{ formatScoreShort(runPassRate(entry.run)) }}
                        </div>
                      </div>
                      <div class="w-px h-5 bg-gray-200 dark:bg-dark-700" />
                      <div class="text-right">
                        <div class="text-[10px] text-gray-400">TTFT P95</div>
                        <div class="text-[11px]">
                          {{
                            (entry.run.summary_metrics as any)?.ttft_ms?.p95 ??
                            "-"
                          }}ms
                        </div>
                      </div>
                      <template
                        v-if="
                          formatDurationSeconds(entry.run).totalSec !== null
                        "
                      >
                        <div class="w-px h-5 bg-gray-200 dark:bg-dark-700" />
                        <div class="text-right">
                          <div class="text-[10px] text-gray-400">耗时</div>
                          <div class="text-[11px]">
                            {{ formatDurationSeconds(entry.run).totalSec }}s
                          </div>
                        </div>
                      </template>
                    </div>

                    <BaseButton
                      size="sm"
                      variant="secondary"
                      @click="emit('openLogs', entry.run)"
                    >
                      📋 日志
                    </BaseButton>
                    <BaseButton
                      size="sm"
                      variant="secondary"
                      @click="emit('openDiagnosis', entry.run.id)"
                    >
                      🩺 AI 诊断
                    </BaseButton>
                    <BaseButton
                      size="sm"
                      variant="secondary"
                      @click="emit('rerunSuite', entry.run.suite_id)"
                    >
                      重跑
                    </BaseButton>
                    <BaseButton
                      size="sm"
                      :variant="
                        selectedCompareIds.includes(entry.run.id)
                          ? 'primary'
                          : 'secondary'
                      "
                      @click="toggleCompare(entry.run.id)"
                    >
                      {{
                        selectedCompareIds.includes(entry.run.id)
                          ? "✓ 已选对比"
                          : "+ 对比"
                      }}
                    </BaseButton>
                    <BaseButton
                      size="sm"
                      :variant="
                        isRunExpanded(entry.run.id) ? 'primary' : 'secondary'
                      "
                      @click="toggleRunEvidence(entry.run.id)"
                    >
                      {{
                        isRunExpanded(entry.run.id)
                          ? "收起取证 ▲"
                          : "查看取证 ▼"
                      }}
                    </BaseButton>
                    <BaseButton
                      size="sm"
                      variant="danger"
                      title="彻底删除此场评测结果"
                      @click="emit('deleteRun', entry.run)"
                    >
                      🗑 删除
                    </BaseButton>
                  </div>
                </div>

                <RunEvidenceDetail
                  v-if="isRunExpanded(entry.run.id) && activeRun"
                  :active-run="activeRun"
                  :run-cases="runCases"
                  @collapse="toggleRunEvidence(entry.run.id)"
                  @control="(id, action) => emit('control', id, action)"
                  @review="
                    (rcId, verdict, reason) =>
                      emit('review', rcId, verdict, reason)
                  "
                  @update-review="
                    (revId, verdict, reason) =>
                      emit('updateReview', revId, verdict, reason)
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
          </div>
        </div>
      </div>

      <!-- 视图 B：时间流水视图 -->
      <div v-else class="space-y-3">
        <template
          v-for="entry in timelineEntries"
          :key="
            entry.type === 'matrix'
              ? `tm-${entry.matrixGroupId}`
              : `tr-${entry.run.id}`
          "
        >
          <MatrixGroupCard
            v-if="entry.type === 'matrix'"
            show-suite-name
            :matrix-group-id="entry.matrixGroupId"
            :runs="entry.runs"
            :best-run="entry.bestRun"
            :selected-compare-ids="selectedCompareIds"
            :expanded-run-id="expandedRunId"
            :active-run="activeRun"
            :run-cases="runCases"
            @toggle-compare="toggleCompare"
            @toggle-evidence="toggleRunEvidence"
            @compare-matrix="handleMatrixCompare"
            @open-logs="(r) => emit('openLogs', r)"
            @open-diagnosis="(id, ck) => emit('openDiagnosis', id, ck)"
            @delete-run="(r) => emit('deleteRun', r)"
            @control="(id, action) => emit('control', id, action)"
            @review="
              (rcId, verdict, reason) => emit('review', rcId, verdict, reason)
            "
            @update-review="
              (revId, verdict, reason) =>
                emit('updateReview', revId, verdict, reason)
            "
            @delete-review="(revId) => emit('deleteReview', revId)"
            @promote-few-shot="
              (rcId, metricName, tier, rationale) =>
                emit('promoteFewShot', rcId, metricName, tier, rationale)
            "
          />
          <div
            v-else
            :data-run-id="entry.run.id"
            class="rounded-xl border transition-all overflow-hidden"
            :class="
              selectedCompareIds.includes(entry.run.id)
                ? 'border-indigo-500/80 bg-indigo-50/20 ring-1 ring-indigo-500/30 dark:bg-indigo-950/25'
                : 'border-gray-200 dark:border-dark-700'
            "
          >
            <div
              class="p-3 flex flex-wrap items-center justify-between gap-3 text-xs cursor-pointer select-none"
              @click="toggleRunEvidence(entry.run.id)"
            >
              <div class="flex items-center gap-2.5 min-w-0">
                <button
                  type="button"
                  class="w-5 h-5 rounded-md border flex items-center justify-center shrink-0 transition-all cursor-pointer"
                  :class="
                    selectedCompareIds.includes(entry.run.id)
                      ? 'bg-indigo-600 border-indigo-600 text-white'
                      : 'bg-white dark:bg-dark-900 border-gray-300 dark:border-dark-600'
                  "
                  @click.stop="toggleCompare(entry.run.id)"
                >
                  <BaseIcon
                    v-if="selectedCompareIds.includes(entry.run.id)"
                    name="check"
                    size="xs"
                  />
                </button>
                <div class="space-y-0.5 min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-semibold text-sm">{{
                      entry.run.suite_name || entry.run.suite_id.slice(0, 8)
                    }}</span>
                    <span class="font-mono text-gray-500">
                      #{{ entry.run.id.slice(0, 8) }}
                    </span>
                    <StatusPill :tone="resolveRunStatusDisplay(entry.run).tone">
                      {{ resolveRunStatusDisplay(entry.run).label }}
                    </StatusPill>
                    <StatusPill tone="neutral">{{
                      entry.run.target_graph_id
                    }}</StatusPill>
                    <span
                      v-if="entry.run.target_model_name"
                      class="text-gray-600"
                    >
                      {{ entry.run.target_model_name }}
                    </span>
                  </div>
                  <div class="text-[11px] text-gray-500">
                    <span v-if="entry.run.created_at">
                      {{ new Date(entry.run.created_at).toLocaleString() }}
                    </span>
                    · 综合 {{ formatScorePct(runScore(entry.run)) }} · 通过率
                    {{ formatScoreShort(runPassRate(entry.run)) }}
                  </div>
                </div>
              </div>
              <div class="flex items-center gap-2" @click.stop>
                <BaseButton
                  size="sm"
                  variant="secondary"
                  @click="emit('openLogs', entry.run)"
                >
                  📋 日志
                </BaseButton>
                <BaseButton
                  size="sm"
                  :variant="
                    selectedCompareIds.includes(entry.run.id)
                      ? 'primary'
                      : 'secondary'
                  "
                  @click="toggleCompare(entry.run.id)"
                >
                  {{
                    selectedCompareIds.includes(entry.run.id)
                      ? "✓ 已选对比"
                      : "+ 对比"
                  }}
                </BaseButton>
                <BaseButton
                  size="sm"
                  :variant="
                    isRunExpanded(entry.run.id) ? 'primary' : 'secondary'
                  "
                  @click="toggleRunEvidence(entry.run.id)"
                >
                  {{
                    isRunExpanded(entry.run.id) ? "收起取证 ▲" : "查看取证 ▼"
                  }}
                </BaseButton>
              </div>
            </div>
            <RunEvidenceDetail
              v-if="isRunExpanded(entry.run.id) && activeRun"
              :active-run="activeRun"
              :run-cases="runCases"
              @collapse="toggleRunEvidence(entry.run.id)"
              @control="(id, action) => emit('control', id, action)"
              @review="
                (rcId, verdict, reason) => emit('review', rcId, verdict, reason)
              "
              @update-review="
                (revId, verdict, reason) =>
                  emit('updateReview', revId, verdict, reason)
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
      </div>
    </SurfaceCard>

    <FloatingCompareDock
      :selected-runs="selectedCompareRuns"
      :limit-warning="compareLimitWarning"
      @remove="toggleCompare"
      @clear="
        () => {
          selectedCompareIds = [];
          compareLimitWarning = '';
        }
      "
      @compare="launchSelectedCompare"
      @diagnose="triggerGroupDiagnosis"
    />
  </div>
</template>
