<script setup lang="ts">
import { computed, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import SurfaceCard from "@/components/base/SurfaceCard.vue";
import EmptyState from "@/components/platform/EmptyState.vue";
import StatusPill from "@/components/platform/StatusPill.vue";
import CaseAdvancedDrawer from "@/modules/evaluation/components/CaseAdvancedDrawer.vue";
import FixturePreviewList from "@/modules/evaluation/components/FixturePreviewList.vue";
import ImportCasesFromSuiteModal from "@/modules/evaluation/components/ImportCasesFromSuiteModal.vue";
import PickSessionMaterials from "@/modules/evaluation/components/PickSessionMaterials.vue";
import SendSessionMaterials from "@/modules/evaluation/components/SendSessionMaterials.vue";
import type {
  CaseUpsertPayload,
  EvalCaseItem,
  EvalSuiteItem,
  EvalSuiteVersionSummary,
} from "@/services/evaluation/studio";

interface EditableRow {
  case_key: string;
  split: "dev" | "holdout";
  question: string;
  ground_truth: string;
  isNew?: boolean;
  dirty?: boolean;
  raw: EvalCaseItem;
}

const props = defineProps<{
  projectId?: string;
  suites: EvalSuiteItem[];
  suite: EvalSuiteItem | null;
  cases: EvalCaseItem[];
  versions: EvalSuiteVersionSummary[];
  selectedCaseKeys?: string[];
  busy?: boolean;
  projectOptions?: Array<{ label: string; value: string }>;
  modelOptions?: Array<{ label: string; value: string; isBroken?: boolean }>;
}>();

const emit = defineEmits<{
  switchSuite: [suiteId: string];
  saveCase: [payload: CaseUpsertPayload];
  saveBatch: [items: CaseUpsertPayload[]];
  importFromSuite: [
    payload: {
      source_suite_id: string;
      case_keys: string[];
      on_conflict: "skip" | "overwrite";
    },
  ];
  sessionsImported: [
    payload: { mode: "quick" | "ai_copilot"; suiteId: string },
  ];
  deleteCase: [caseKey: string];
  publishVersion: [];
  launchSuite: [suite: EvalSuiteItem];
  openCopilot: [];
  "update:selectedCaseKeys": [keys: string[]];
}>();

const keyword = ref("");
const rows = ref<EditableRow[]>([]);
const drawerItem = ref<EvalCaseItem | null>(null);
const showAdvancedDrawer = ref(false);
const showImportFromSuiteModal = ref(false);
const showPickSessionsModal = ref(false);
const showSendSessionsModal = ref(false);
const pickedSessionIds = ref<string[]>([]);
const pickedSourceProjectId = ref("");
const previewCaseRow = ref<EditableRow | null>(null);
const detailDialogRow = ref<EditableRow | null>(null);
const detailDialogFocus = ref<"question" | "ground_truth">("question");
const detailDraftQuestion = ref("");
const detailDraftGroundTruth = ref("");

function openDetailDialog(
  row: EditableRow,
  focus: "question" | "ground_truth",
) {
  detailDialogRow.value = row;
  detailDialogFocus.value = focus;
  detailDraftQuestion.value = row.question;
  detailDraftGroundTruth.value = row.ground_truth;
}

function applyDetailDialog(saveImmediately = false) {
  const row = detailDialogRow.value;
  if (!row) return;
  const changed =
    detailDraftQuestion.value !== row.question ||
    detailDraftGroundTruth.value !== row.ground_truth;
  row.question = detailDraftQuestion.value;
  row.ground_truth = detailDraftGroundTruth.value;
  if (changed) {
    row.dirty = true;
  }
  detailDialogRow.value = null;
  if (saveImmediately && canManageSuite.value && row.case_key.trim()) {
    emit("saveBatch", [rowToPayload(row)]);
  }
}

function handleEditorSessionsSelected(ids: string[], sourcePid?: string) {
  showPickSessionsModal.value = false;
  if (!ids.length) return;
  pickedSessionIds.value = ids;
  pickedSourceProjectId.value = sourcePid || props.projectId || "";
  showSendSessionsModal.value = true;
}

function rowFewShotCount(row: EditableRow): number {
  let count = 0;
  for (const m of row.raw.metrics || []) {
    if (typeof m === "object" && m !== null) {
      const ex = (m as Record<string, any>).params?.few_shot_examples;
      if (Array.isArray(ex)) count += ex.length;
    }
  }
  return count;
}

function rowFixtureMap(row: EditableRow): Record<string, unknown> {
  const merged: Record<string, unknown> = {};
  const raw = row.raw as unknown as Record<string, unknown>;
  const meta = row.raw.metadata as Record<string, unknown> | undefined;
  const assignMap = (candidate: unknown) => {
    if (
      candidate &&
      typeof candidate === "object" &&
      !Array.isArray(candidate)
    ) {
      Object.assign(merged, candidate as Record<string, unknown>);
    }
  };
  assignMap(meta?.fixture);
  assignMap(raw?.fixture);
  if (Array.isArray(row.raw.turns)) {
    for (const turn of row.raw.turns) {
      if (turn && typeof turn === "object") {
        assignMap((turn as unknown as Record<string, unknown>).fixture);
      }
    }
  }
  const sim = row.raw.simulation as Record<string, unknown> | undefined;
  const delayed = sim?.delayed_fixtures;
  if (Array.isArray(delayed)) {
    for (const entry of delayed) {
      if (entry && typeof entry === "object") {
        assignMap((entry as Record<string, unknown>).files);
      }
    }
  } else {
    assignMap(delayed);
  }
  return merged;
}

function rowFixtureNames(row: EditableRow): string[] {
  return Object.keys(rowFixtureMap(row));
}

function rowModeLabel(row: EditableRow): string {
  if (row.raw.simulation) return "动态仿真";
  if ((row.raw.turns?.length ?? 0) > 1) {
    return `多轮 (${row.raw.turns.length}轮)`;
  }
  return "单轮";
}

const suiteSelectOptions = computed(() =>
  props.suites.map((s) => ({
    label: `${s.name} (${s.case_count ?? 0} 题)${s.owner_project_id !== props.projectId ? " · 共用" : ""}`,
    value: s.id,
  })),
);

const canManageSuite = computed(() => {
  if (!props.suite) return false;
  return (
    props.suite.can_manage ?? props.suite.owner_project_id === props.projectId
  );
});

const currentSuiteId = computed({
  get: () => props.suite?.id ?? "",
  set: (val: string) => {
    if (val && val !== props.suite?.id) emit("switchSuite", val);
  },
});

function toEditableRow(c: EvalCaseItem): EditableRow {
  const firstTurn = c.turns?.[0] as Record<string, unknown> | undefined;
  const question = c.simulation
    ? String(c.simulation.goal ?? "")
    : String(firstTurn?.content ?? "");
  return {
    case_key: c.case_key,
    split: c.split,
    question,
    ground_truth: String(c.expectations?.expected_answer ?? ""),
    dirty: false,
    raw: c,
  };
}

watch(
  () => props.cases,
  (list) => {
    rows.value = list.map(toEditableRow);
  },
  { immediate: true },
);

const filteredRows = computed(() => {
  const q = keyword.value.trim().toLowerCase();
  if (!q) return rows.value;
  return rows.value.filter(
    (r) =>
      r.case_key.toLowerCase().includes(q) ||
      r.question.toLowerCase().includes(q) ||
      r.ground_truth.toLowerCase().includes(q),
  );
});

const dirtyCount = computed(() => rows.value.filter((r) => r.dirty).length);
const devCount = computed(
  () => rows.value.filter((r) => r.split === "dev").length,
);
const holdoutCount = computed(
  () => rows.value.filter((r) => r.split === "holdout").length,
);

const selectedKeysSet = computed(() => new Set(props.selectedCaseKeys || []));
const selectedCount = computed(() => props.selectedCaseKeys?.length ?? 0);

const isAllVisibleSelected = computed(() => {
  if (!filteredRows.value.length) return false;
  return filteredRows.value.every((r) => selectedKeysSet.value.has(r.case_key));
});

const isSomeVisibleSelected = computed(() => {
  if (!filteredRows.value.length) return false;
  return (
    !isAllVisibleSelected.value &&
    filteredRows.value.some((r) => selectedKeysSet.value.has(r.case_key))
  );
});

function toggleSelectAllVisible(checked: boolean) {
  const current = new Set(props.selectedCaseKeys || []);
  if (checked) {
    for (const row of filteredRows.value) {
      if (row.case_key) current.add(row.case_key);
    }
  } else {
    for (const row of filteredRows.value) {
      current.delete(row.case_key);
    }
  }
  emit("update:selectedCaseKeys", Array.from(current));
}

function toggleSelectRow(caseKey: string, checked: boolean) {
  const current = new Set(props.selectedCaseKeys || []);
  if (checked) {
    current.add(caseKey);
  } else {
    current.delete(caseKey);
  }
  emit("update:selectedCaseKeys", Array.from(current));
}

function clearSelection() {
  emit("update:selectedCaseKeys", []);
}

function invertSelection() {
  const current = new Set(props.selectedCaseKeys || []);
  for (const row of filteredRows.value) {
    if (!row.case_key) continue;
    if (current.has(row.case_key)) {
      current.delete(row.case_key);
    } else {
      current.add(row.case_key);
    }
  }
  emit("update:selectedCaseKeys", Array.from(current));
}

function addInlineRow() {
  const nextKey = `case_${String(rows.value.length + 1).padStart(3, "0")}`;
  const blankRaw: EvalCaseItem = {
    id: `draft-${Date.now()}`,
    suite_id: props.suite?.id ?? "",
    case_key: nextKey,
    split: "dev",
    schema_version: "3",
    required_capabilities: [],
    turns: [{ role: "user", content: "" }],
    simulation: null,
    expectations: { expected_answer: "" },
    metrics: [{ name: "completion" }],
    metadata: {},
    updated_at: null,
  };
  rows.value = [
    ...rows.value,
    {
      case_key: nextKey,
      split: "dev",
      question: "",
      ground_truth: "",
      isNew: true,
      dirty: true,
      raw: blankRaw,
    },
  ];
}

function rowToPayload(row: EditableRow): CaseUpsertPayload {
  const sim = row.raw.simulation
    ? { ...row.raw.simulation, goal: row.question }
    : null;
  const turns = sim
    ? []
    : [
        { role: "user", content: row.question },
        ...(row.raw.turns?.slice(1) ?? []),
      ];
  return {
    case_key: row.case_key.trim(),
    split: row.split,
    schema_version: row.raw.schema_version || "3",
    required_capabilities: row.raw.required_capabilities ?? [],
    turns,
    simulation: sim,
    expectations: {
      ...(row.raw.expectations ?? {}),
      expected_answer: row.ground_truth,
    },
    metrics:
      row.raw.metrics && row.raw.metrics.length
        ? row.raw.metrics
        : [{ name: "completion" }],
    metadata: row.raw.metadata ?? {},
  };
}

function saveAllDirty() {
  const payloads = rows.value
    .filter((r) => r.dirty && r.case_key.trim())
    .map(rowToPayload);
  if (!payloads.length) return;
  emit("saveBatch", payloads);
}

function openAdvanced(row: EditableRow) {
  drawerItem.value = {
    ...row.raw,
    case_key: row.case_key,
    split: row.split,
    turns: row.raw.simulation
      ? row.raw.turns
      : [
          { role: "user", content: row.question },
          ...(row.raw.turns?.slice(1) ?? []),
        ],
    expectations: {
      ...(row.raw.expectations ?? {}),
      expected_answer: row.ground_truth,
    },
  };
  showAdvancedDrawer.value = true;
}

function removeRow(row: EditableRow) {
  if (row.isNew) {
    rows.value = rows.value.filter((r) => r.case_key !== row.case_key);
    return;
  }
  emit("deleteCase", row.case_key);
}

/** 折叠列表预览中的冗余工作区附件占位串，保留弹窗原文编辑 */
function formatQuestionPreview(text: string): string {
  if (!text) return "";
  return text
    .replace(
      /\s*\(Attached workspace file:\s*\{\{([^}]+)\}\}\)/g,
      (match, name: string) => {
        const cleanName = name.trim();
        const prefix = text.slice(0, text.indexOf(match));
        return prefix.includes(cleanName) ? "" : ` [${cleanName}]`;
      },
    )
    .trim();
}

function isStructuredGroundTruth(text: string): boolean {
  const trimmed = text.trim();
  return trimmed.startsWith("{") || trimmed.startsWith("[");
}
</script>

<template>
  <div class="space-y-4">
    <SurfaceCard class="p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-2.5">
          <span class="text-xs font-medium text-gray-500">当前评测集:</span>
          <div class="w-full sm:w-64">
            <BaseSelect
              v-model="currentSuiteId"
              :options="suiteSelectOptions"
              placeholder="请先选择评测集"
            />
          </div>
          <template v-if="suite">
            <StatusPill tone="neutral">开发集 {{ devCount }}</StatusPill>
            <StatusPill tone="warning">盲测集 {{ holdoutCount }}</StatusPill>
            <StatusPill :tone="versions[0] ? 'success' : 'info'">
              {{
                versions[0]
                  ? `最新冻结 v${versions[0].version_num} (${versions[0].content_hash.slice(0, 8)})`
                  : "未冻结草稿"
              }}
            </StatusPill>
            <StatusPill v-if="!canManageSuite" tone="info">
              跨项目共用（只读）
            </StatusPill>
          </template>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <div class="w-full sm:w-52">
            <BaseInput v-model="keyword" placeholder="搜索问题或答案..." />
          </div>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="!canManageSuite"
            @click="addInlineRow"
          >
            + 添加考题
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="!canManageSuite || suites.length < 2 || busy"
            @click="showImportFromSuiteModal = true"
          >
            从其他评测集挑题
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="!canManageSuite || busy"
            @click="showPickSessionsModal = true"
          >
            从线上会话导入
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="!canManageSuite || dirtyCount === 0 || busy"
            @click="saveAllDirty"
          >
            {{ dirtyCount > 0 ? `保存改动 (${dirtyCount})` : "表格已同步" }}
          </BaseButton>
          <BaseButton
            size="sm"
            variant="secondary"
            :disabled="!canManageSuite"
            @click="emit('openCopilot')"
          >
            AI 出题专家
          </BaseButton>
          <BaseButton
            size="sm"
            variant="primary"
            :disabled="!canManageSuite || rows.length === 0 || busy"
            @click="emit('publishVersion')"
          >
            冻结发布 v{{ (versions[0]?.version_num ?? 0) + 1 }}
          </BaseButton>
          <BaseButton
            v-if="suite"
            size="sm"
            variant="primary"
            @click="emit('launchSuite', suite)"
          >
            {{
              selectedCount > 0
                ? `发起评测打擂 (${selectedCount} 题) →`
                : "发起评测打擂 →"
            }}
          </BaseButton>
        </div>
      </div>
    </SurfaceCard>

    <EmptyState
      v-if="!suite"
      title="请先选择一个评测集"
      description="请在上方下拉框选择评测集，或前往“题库资产全景”新建或导入题库。"
    />

    <SurfaceCard v-else class="overflow-hidden">
      <div
        v-if="selectedCount > 0"
        class="px-4 py-2 bg-primary-50/80 dark:bg-primary-950/40 border-b border-primary-200/80 dark:border-primary-900/40 flex flex-wrap items-center justify-between gap-2 text-xs"
      >
        <div
          class="flex items-center gap-2 text-primary-900 dark:text-primary-100"
        >
          <span
            class="inline-flex items-center justify-center min-w-5 h-5 px-1.5 rounded-full bg-primary-600 text-white font-mono text-[11px] font-bold"
          >
            {{ selectedCount }}
          </span>
          <span
            >已勾选
            <strong>{{ selectedCount }}</strong> 道考题用于局部评测打擂</span
          >
        </div>
        <div class="flex items-center gap-3">
          <button
            type="button"
            class="text-[11px] text-gray-600 dark:text-dark-300 hover:text-gray-900 dark:hover:text-white underline cursor-pointer"
            @click="invertSelection"
          >
            反选
          </button>
          <button
            type="button"
            class="text-[11px] text-primary-700 dark:text-primary-300 hover:underline font-medium cursor-pointer"
            @click="clearSelection"
          >
            清空选择
          </button>
        </div>
      </div>

      <div
        v-if="!filteredRows.length"
        class="p-10 text-center text-xs text-gray-500"
      >
        当前评测集暂无考题，点击右上方“+ 添加考题”或“AI 出题专家”快速生成。
      </div>
      <div v-else class="overflow-x-auto">
        <table class="w-full min-w-[960px] table-fixed text-left text-xs">
          <thead>
            <tr
              class="border-b border-gray-200 dark:border-dark-700 bg-gray-50 dark:bg-dark-800/70 text-gray-500"
            >
              <th class="py-2.5 px-3 w-14 text-center">
                <div class="flex items-center justify-center gap-1.5">
                  <input
                    type="checkbox"
                    class="rounded border-gray-300 dark:border-dark-600 text-primary-600 focus:ring-primary-500 cursor-pointer"
                    :checked="isAllVisibleSelected"
                    :indeterminate="isSomeVisibleSelected"
                    title="全选 / 取消全选可见考题"
                    @change="
                      toggleSelectAllVisible(
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  <span>#</span>
                </div>
              </th>
              <th class="py-2.5 px-3 w-44">用例标识与分区</th>
              <th class="py-2.5 px-3 w-[32%]">提问问题 / 仿真目标</th>
              <th class="py-2.5 px-3 w-[28%]">标准黄金答案 (Ground Truth)</th>
              <th class="py-2.5 px-3 w-44">指标与高级断言</th>
              <th class="py-2.5 px-3 w-28 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-gray-100 dark:divide-dark-800">
            <tr
              v-for="(row, idx) in filteredRows"
              :key="row.case_key"
              class="align-top hover:bg-gray-50/70 dark:hover:bg-dark-800/40 transition-colors"
              :class="[
                row.dirty ? 'bg-amber-50/40 dark:bg-amber-950/10' : '',
                selectedKeysSet.has(row.case_key)
                  ? 'bg-primary-50/40 dark:bg-primary-950/20'
                  : '',
              ]"
            >
              <td class="py-3 px-3 text-center font-mono text-gray-400">
                <div class="flex items-center justify-center gap-1.5">
                  <input
                    type="checkbox"
                    class="rounded border-gray-300 dark:border-dark-600 text-primary-600 focus:ring-primary-500 cursor-pointer"
                    :checked="selectedKeysSet.has(row.case_key)"
                    @change="
                      toggleSelectRow(
                        row.case_key,
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  <span>{{ idx + 1 }}</span>
                </div>
              </td>
              <td class="py-3 px-3 space-y-1.5">
                <input
                  v-model="row.case_key"
                  :disabled="!row.isNew"
                  class="pw-input w-full py-1 px-2 text-xs font-mono"
                  @input="row.dirty = true"
                />
                <div class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    class="text-[11px] px-1.5 py-0.5 rounded border border-gray-200 dark:border-dark-700"
                    @click="
                      row.split = row.split === 'dev' ? 'holdout' : 'dev';
                      row.dirty = true;
                    "
                  >
                    {{ row.split }}
                  </button>
                  <StatusPill :tone="row.raw.simulation ? 'info' : 'neutral'">
                    {{ rowModeLabel(row) }}
                  </StatusPill>
                  <button
                    v-if="rowFixtureNames(row).length"
                    type="button"
                    class="text-[11px] px-1.5 py-0.5 rounded bg-sky-50 dark:bg-sky-950/40 border border-sky-200 dark:border-sky-800 text-sky-700 dark:text-sky-300 hover:bg-sky-100 cursor-pointer"
                    :title="rowFixtureNames(row).join(', ')"
                    @click="previewCaseRow = row"
                  >
                    📎 {{ rowFixtureNames(row).length }} 附件
                  </button>
                </div>
              </td>
              <td class="py-3 px-3 align-top">
                <button
                  type="button"
                  data-testid="case-question-trigger"
                  class="group relative w-full text-left rounded-md px-2 py-1.5 -mx-2 -my-1.5 text-xs leading-relaxed text-gray-800 dark:text-dark-100 hover:bg-primary-50/50 dark:hover:bg-primary-950/20 transition-colors cursor-pointer"
                  @click="openDetailDialog(row, 'question')"
                >
                  <template v-if="row.question">
                    <p
                      class="line-clamp-3 whitespace-pre-wrap break-words pr-1"
                    >
                      {{ formatQuestionPreview(row.question) }}
                    </p>
                    <div
                      v-if="row.question.length > 120"
                      class="mt-1 text-[10px] text-gray-400 dark:text-dark-500"
                    >
                      共 {{ row.question.length }} 字
                    </div>
                  </template>
                  <div
                    v-else
                    class="rounded-md border border-dashed border-gray-200 dark:border-dark-700 px-2.5 py-2 text-gray-400 dark:text-dark-500 group-hover:border-primary-300 dark:group-hover:border-primary-700 group-hover:text-primary-600 dark:group-hover:text-primary-400 transition-colors"
                  >
                    {{
                      canManageSuite
                        ? "+ 输入提问指令或仿真目标..."
                        : "暂无提问内容"
                    }}
                  </div>
                  <span
                    v-if="row.question"
                    class="pointer-events-none absolute right-1.5 top-1.5 rounded bg-white/95 dark:bg-dark-800/95 px-1.5 py-0.5 text-[10px] font-medium text-primary-600 dark:text-primary-400 shadow-sm ring-1 ring-primary-200/70 dark:ring-primary-800/70 opacity-0 group-hover:opacity-100 transition-opacity"
                  >
                    {{ canManageSuite ? "查看 / 编辑" : "查看详情" }}
                  </span>
                </button>
              </td>
              <td class="py-3 px-3 align-top">
                <button
                  type="button"
                  data-testid="case-ground-truth-trigger"
                  class="group relative w-full text-left rounded-md px-2 py-1.5 -mx-2 -my-1.5 text-xs leading-relaxed hover:bg-primary-50/50 dark:hover:bg-primary-950/20 transition-colors cursor-pointer"
                  @click="openDetailDialog(row, 'ground_truth')"
                >
                  <div
                    v-if="row.ground_truth"
                    class="border-l-2 border-emerald-400/80 dark:border-emerald-500/60 pl-2.5"
                  >
                    <p
                      class="line-clamp-3 whitespace-pre-wrap break-words"
                      :class="
                        isStructuredGroundTruth(row.ground_truth)
                          ? 'font-mono text-[11px] text-emerald-800 dark:text-emerald-300'
                          : 'text-gray-700 dark:text-dark-200'
                      "
                    >
                      {{ row.ground_truth }}
                    </p>
                  </div>
                  <div
                    v-else
                    class="rounded-md border border-dashed border-gray-200 dark:border-dark-700 px-2.5 py-2 text-gray-400 dark:text-dark-500 group-hover:border-primary-300 dark:group-hover:border-primary-700 group-hover:text-primary-600 dark:group-hover:text-primary-400 transition-colors"
                  >
                    {{
                      canManageSuite
                        ? "+ 补充标准黄金答案..."
                        : "暂无标准黄金答案"
                    }}
                  </div>
                  <span
                    v-if="row.ground_truth"
                    class="pointer-events-none absolute right-1.5 top-1.5 rounded bg-white/95 dark:bg-dark-800/95 px-1.5 py-0.5 text-[10px] font-medium text-primary-600 dark:text-primary-400 shadow-sm ring-1 ring-primary-200/70 dark:ring-primary-800/70 opacity-0 group-hover:opacity-100 transition-opacity"
                  >
                    {{ canManageSuite ? "查看 / 编辑" : "查看详情" }}
                  </span>
                </button>
              </td>
              <td class="py-3 px-3 space-y-1.5">
                <div class="flex flex-wrap gap-1">
                  <StatusPill
                    v-for="m in (row.raw.metrics || []).slice(0, 3)"
                    :key="typeof m === 'string' ? m : String(m.name)"
                    tone="neutral"
                  >
                    {{ typeof m === "string" ? m : String(m.name) }}
                  </StatusPill>
                </div>
                <div
                  v-if="(row.raw.expectations?.artifacts as unknown[])?.length"
                  class="text-[11px] text-primary-600"
                >
                  含
                  {{ (row.raw.expectations.artifacts as unknown[]).length }}
                  项物理产物断言
                </div>
                <div
                  v-if="rowFewShotCount(row) > 0"
                  class="text-[11px] text-amber-600 dark:text-amber-400 font-medium"
                >
                  📌 已沉淀 {{ rowFewShotCount(row) }} 条 L2 标尺
                </div>
              </td>
              <td class="py-3 px-3 text-right">
                <div class="flex items-center justify-end gap-1.5">
                  <BaseButton
                    size="sm"
                    variant="secondary"
                    @click="openAdvanced(row)"
                  >
                    高级
                  </BaseButton>
                  <BaseButton
                    size="sm"
                    variant="danger"
                    @click="removeRow(row)"
                  >
                    删
                  </BaseButton>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </SurfaceCard>

    <CaseAdvancedDrawer
      :show="showAdvancedDrawer"
      :item="drawerItem"
      @close="showAdvancedDrawer = false"
      @save="(payload) => emit('saveCase', payload)"
    />

    <BaseDialog
      v-if="previewCaseRow"
      :show="true"
      :title="`挂载附件预览 · ${previewCaseRow?.case_key || ''}`"
      @close="previewCaseRow = null"
    >
      <div v-if="previewCaseRow" class="space-y-3 text-xs">
        <p class="text-gray-500 dark:text-dark-400">
          以下附件已打包保存在评测集夹具（<code>metadata.fixture</code>）中，开考时会自动解码注入目标线程工作区。
        </p>
        <FixturePreviewList :raw-fixtures="rowFixtureMap(previewCaseRow)" />
      </div>
    </BaseDialog>

    <BaseDialog
      :show="Boolean(detailDialogRow)"
      :title="`考题内容详情 · ${detailDialogRow?.case_key ?? ''}`"
      width="wide"
      @close="detailDialogRow = null"
    >
      <div v-if="detailDialogRow" class="space-y-4 text-xs">
        <div class="flex flex-wrap items-center gap-2 text-gray-500">
          <StatusPill tone="neutral">{{ detailDialogRow.split }}</StatusPill>
          <StatusPill
            :tone="detailDialogRow.raw.simulation ? 'info' : 'neutral'"
          >
            {{ rowModeLabel(detailDialogRow) }}
          </StatusPill>
          <span v-if="!canManageSuite" class="text-amber-600">
            只读模式（仅题库归属项目成员可保存修改）
          </span>
        </div>

        <div
          class="space-y-1.5 rounded-xl p-3 border"
          :class="
            detailDialogFocus === 'question'
              ? 'border-primary-300 dark:border-primary-700 bg-primary-50/20 dark:bg-primary-950/10'
              : 'border-gray-200 dark:border-dark-700'
          "
        >
          <div class="flex items-center justify-between">
            <label class="font-semibold text-gray-800 dark:text-dark-100">
              提问问题 / 仿真目标
            </label>
            <span class="text-[11px] text-gray-400">
              {{ detailDraftQuestion.length }} 字
            </span>
          </div>
          <textarea
            v-model="detailDraftQuestion"
            rows="6"
            :readonly="!canManageSuite"
            placeholder="输入提问指令或仿真任务目标..."
            class="pw-input w-full text-xs leading-relaxed resize-y"
          />
        </div>

        <div
          class="space-y-1.5 rounded-xl p-3 border"
          :class="
            detailDialogFocus === 'ground_truth'
              ? 'border-primary-300 dark:border-primary-700 bg-primary-50/20 dark:bg-primary-950/10'
              : 'border-gray-200 dark:border-dark-700'
          "
        >
          <div class="flex items-center justify-between">
            <label class="font-semibold text-gray-800 dark:text-dark-100">
              标准黄金答案 (Ground Truth)
            </label>
            <span class="text-[11px] text-gray-400">
              {{ detailDraftGroundTruth.length }} 字
            </span>
          </div>
          <textarea
            v-model="detailDraftGroundTruth"
            rows="9"
            :readonly="!canManageSuite"
            placeholder="输入黄金标准答案摘要..."
            class="pw-input w-full text-xs font-mono leading-relaxed resize-y text-emerald-700 dark:text-emerald-300"
          />
        </div>

        <div class="flex justify-end gap-2 pt-2">
          <BaseButton
            size="sm"
            variant="secondary"
            @click="detailDialogRow = null"
          >
            关闭
          </BaseButton>
          <template v-if="canManageSuite">
            <BaseButton
              size="sm"
              variant="secondary"
              @click="applyDetailDialog(false)"
            >
              暂存到表格
            </BaseButton>
            <BaseButton
              size="sm"
              variant="primary"
              :disabled="busy"
              @click="applyDetailDialog(true)"
            >
              保存本题
            </BaseButton>
          </template>
        </div>
      </div>
    </BaseDialog>

    <ImportCasesFromSuiteModal
      v-if="showImportFromSuiteModal"
      :show="showImportFromSuiteModal"
      :project-id="projectId || ''"
      :target-suite="suite"
      :suites="suites"
      :busy="busy"
      @close="showImportFromSuiteModal = false"
      @confirm="
        (payload) => {
          emit('importFromSuite', payload);
          showImportFromSuiteModal = false;
        }
      "
    />

    <PickSessionMaterials
      v-if="showPickSessionsModal"
      :show="showPickSessionsModal"
      :project-id="projectId || ''"
      :project-options="projectOptions"
      @close="showPickSessionsModal = false"
      @select="handleEditorSessionsSelected"
    />

    <SendSessionMaterials
      v-if="suite && showSendSessionsModal"
      :show="showSendSessionsModal"
      :project-id="projectId || ''"
      :source-project-id="pickedSourceProjectId || projectId || ''"
      :thread-ids="pickedSessionIds"
      :suites="suites"
      :default-suite-id="suite.id"
      :default-graph-id="suite.default_graph_id"
      :model-options="modelOptions"
      :can-authorize="true"
      :close-on-sync="true"
      @close="showSendSessionsModal = false"
      @converted="emit('sessionsImported', $event)"
    />
  </div>
</template>
