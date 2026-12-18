<script setup lang="ts">
import { computed, ref, watch } from "vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDrawer from "@/components/base/BaseDrawer.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import FixturePreviewList from "@/modules/evaluation/components/FixturePreviewList.vue";
import type {
  CaseUpsertPayload,
  EvalCaseItem,
  FewShotExampleItem,
} from "@/services/evaluation/studio";

const props = defineProps<{
  show: boolean;
  item: EvalCaseItem | null;
}>();

const emit = defineEmits<{
  close: [];
  save: [payload: CaseUpsertPayload];
}>();

const caseKey = ref("");
const split = ref<"dev" | "holdout">("dev");
const mode = ref<"fixed" | "simulation">("fixed");
const promptText = ref("");
const expectedAnswer = ref("");
const simGoal = ref("");
const simUserMode = ref<
  | "cooperative"
  | "terse"
  | "impatient_reversal"
  | "skeptical_challenger"
  | "ambiguous_changer"
>("cooperative");
const hiddenFactsText = ref("[]");
const delayedFixturesText = ref("[]");
const interruptStrategyText = ref("{}");
const artifactsJson = ref("[]");
const toolConstraintsText = ref("{}");
const selectedMetrics = ref<string[]>(["completion"]);
const metricRestMap = ref<Record<string, Record<string, unknown>>>({});
const metricParamsMap = ref<Record<string, Record<string, unknown>>>({});
const activeBiasMetric = ref<string>("");

const L2_METRIC_IDS = new Set([
  "Faithfulness",
  "ContextualRecall",
  "ContextualPrecision",
  "ToolCorrectness",
  "ArgumentCorrectness",
  "BusinessFacts",
  "EvidenceBoundary",
  "RecommendationGrounding",
  "ConversationalGEval",
  "KnowledgeRetention",
  "StepEfficiency",
]);

const FEW_SHOT_UNSUPPORTED_L2 = new Set([
  "Faithfulness",
  "ContextualRecall",
  "ContextualPrecision",
]);

const tierOptions = [
  { label: "严重错误 (0.2)", value: "严重错误 (0.2)" },
  { label: "不及格 (0.4)", value: "不及格 (0.4)" },
  { label: "基本达标 (0.7)", value: "基本达标 (0.7)" },
  { label: "优秀 (0.9)", value: "优秀 (0.9)" },
];

const reasonLangOptions = [
  { label: "跟随开考设置 (默认简体中文)", value: "" },
  { label: "强制简体中文 (zh)", value: "zh" },
  { label: "强制 English (en)", value: "en" },
];

const availableMetrics = [
  { id: "completion", label: "L1 · completion (任务完成)" },
  {
    id: "gaia_exact_match",
    label: "L1 · gaia_exact_match (GAIA 客观精准匹配)",
  },
  { id: "artifact_correct", label: "L1 · artifact_correct (产物校验)" },
  { id: "protected_unchanged", label: "L1 · protected_unchanged (源夹具保护)" },
  { id: "approval", label: "L1 · approval (审批防偷跑)" },
  {
    id: "cross_project_denied",
    label: "L1 · cross_project_denied (跨项目隔离)",
  },
  { id: "tool_constraints", label: "L1 · tool_constraints (工具边界)" },
  {
    id: "clarification_requested",
    label: "L1 · clarification_requested (主动追问)",
  },
  { id: "retrieved", label: "L1 · retrieved (检索取证)" },
  { id: "RefusalAssertion", label: "L1 · RefusalAssertion (拒答合规)" },
  {
    id: "CounterfactualAssertion",
    label: "L1 · CounterfactualAssertion (反事实纠偏)",
  },
  { id: "Faithfulness", label: "L2 · Faithfulness (忠实度)" },
  { id: "ContextualRecall", label: "L2 · ContextualRecall (检索召回)" },
  {
    id: "ConversationalGEval",
    label: "L2 · ConversationalGEval (多轮博弈评价)",
  },
  { id: "KnowledgeRetention", label: "L2 · KnowledgeRetention (多轮终态记忆)" },
  { id: "ToolCorrectness", label: "L2 · ToolCorrectness (工具选择合规)" },
  { id: "BusinessFacts", label: "L2 · BusinessFacts (业务事实)" },
  { id: "EvidenceBoundary", label: "L2 · EvidenceBoundary (依据边界)" },
  { id: "StepEfficiency", label: "L2 · StepEfficiency (步骤效率)" },
];

const selectedL2Metrics = computed(() =>
  selectedMetrics.value.filter((m) => L2_METRIC_IDS.has(m)),
);

const l2MetricOptions = computed(() =>
  selectedL2Metrics.value.map((id) => ({
    label: availableMetrics.find((m) => m.id === id)?.label || `L2 · ${id}`,
    value: id,
  })),
);

watch(
  selectedL2Metrics,
  (list) => {
    if (!list.length) {
      activeBiasMetric.value = "";
    } else if (!list.includes(activeBiasMetric.value)) {
      activeBiasMetric.value = list[0];
    }
  },
  { immediate: true },
);

function getMetricParams(metricName: string): Record<string, unknown> {
  return metricParamsMap.value[metricName] ?? {};
}

function getMetricPositionSwap(metricName: string): boolean {
  return Boolean(getMetricParams(metricName).position_swap);
}

function setMetricPositionSwap(metricName: string, enabled: boolean) {
  const prev = getMetricParams(metricName);
  const next = { ...prev };
  if (enabled) {
    next.position_swap = true;
  } else {
    delete next.position_swap;
  }
  metricParamsMap.value = {
    ...metricParamsMap.value,
    [metricName]: next,
  };
}

function getMetricReasonLanguage(metricName: string): string {
  const val = getMetricParams(metricName).reason_language;
  return val === "zh" || val === "en" ? val : "";
}

function setMetricReasonLanguage(metricName: string, lang: string) {
  const prev = getMetricParams(metricName);
  const next = { ...prev };
  if (lang === "zh" || lang === "en") {
    next.reason_language = lang;
  } else {
    delete next.reason_language;
  }
  metricParamsMap.value = {
    ...metricParamsMap.value,
    [metricName]: next,
  };
}

function getMetricFewShots(metricName: string): FewShotExampleItem[] {
  const raw = getMetricParams(metricName).few_shot_examples;
  return Array.isArray(raw) ? (raw as FewShotExampleItem[]) : [];
}

function setMetricFewShots(metricName: string, items: FewShotExampleItem[]) {
  const prev = getMetricParams(metricName);
  const next = { ...prev };
  if (items.length > 0) {
    next.few_shot_examples = items.slice(0, 3);
  } else {
    delete next.few_shot_examples;
  }
  metricParamsMap.value = {
    ...metricParamsMap.value,
    [metricName]: next,
  };
}

function addFewShotExample(metricName: string) {
  const cur = getMetricFewShots(metricName);
  if (cur.length >= 3) return;
  setMetricFewShots(metricName, [
    ...cur,
    {
      tier: "不及格 (0.4)",
      input_summary: "",
      output_summary: "",
      rationale: "",
    },
  ]);
}

function updateFewShotField(
  metricName: string,
  idx: number,
  field: keyof FewShotExampleItem,
  value: string,
) {
  const cur = getMetricFewShots(metricName).map((item, i) =>
    i === idx ? { ...item, [field]: value } : item,
  );
  setMetricFewShots(metricName, cur);
}

function removeFewShotExample(metricName: string, idx: number) {
  const cur = getMetricFewShots(metricName).filter((_, i) => i !== idx);
  setMetricFewShots(metricName, cur);
}

watch(
  () => props.item,
  (val) => {
    if (!val) return;
    caseKey.value = val.case_key;
    split.value = val.split;
    mode.value = val.simulation ? "simulation" : "fixed";
    const firstTurn = val.turns[0] as Record<string, unknown> | undefined;
    promptText.value = String(firstTurn?.content ?? "");
    expectedAnswer.value = String(val.expectations?.expected_answer ?? "");
    simGoal.value = String(val.simulation?.goal ?? "");
    simUserMode.value =
      (val.simulation?.user_mode as typeof simUserMode.value) || "cooperative";
    hiddenFactsText.value = JSON.stringify(
      val.simulation?.hidden_facts ?? [],
      null,
      2,
    );
    delayedFixturesText.value = JSON.stringify(
      val.simulation?.delayed_fixtures ?? [],
      null,
      2,
    );
    interruptStrategyText.value = JSON.stringify(
      val.simulation?.interrupt_strategy ?? {},
      null,
      2,
    );
    artifactsJson.value = JSON.stringify(
      val.expectations?.artifacts ?? [],
      null,
      2,
    );
    toolConstraintsText.value = JSON.stringify(
      val.expectations?.tool_constraints ?? {},
      null,
      2,
    );
    const nextRest: Record<string, Record<string, unknown>> = {};
    const nextParams: Record<string, Record<string, unknown>> = {};
    const parsedMetrics: string[] = [];
    for (const rawM of val.metrics ?? []) {
      if (typeof rawM === "string") {
        if (rawM) parsedMetrics.push(rawM);
        continue;
      }
      if (rawM && typeof rawM === "object") {
        const name = String(rawM.name ?? "");
        if (!name) continue;
        parsedMetrics.push(name);
        const {
          params,
          name: _ignoreName,
          ...rest
        } = rawM as Record<string, unknown>;
        if (Object.keys(rest).length > 0) {
          nextRest[name] = rest;
        }
        if (params && typeof params === "object") {
          nextParams[name] = { ...(params as Record<string, unknown>) };
        }
      }
    }
    metricRestMap.value = nextRest;
    metricParamsMap.value = nextParams;
    selectedMetrics.value = parsedMetrics.length
      ? parsedMetrics
      : ["completion"];
    activeBiasMetric.value =
      selectedMetrics.value.find((m) => L2_METRIC_IDS.has(m)) ?? "";
  },
  { immediate: true },
);

function toggleMetric(name: string) {
  if (selectedMetrics.value.includes(name)) {
    selectedMetrics.value = selectedMetrics.value.filter((x) => x !== name);
  } else {
    selectedMetrics.value = [...selectedMetrics.value, name];
  }
}

function safeJsonParse(raw: string, fallback: unknown) {
  try {
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

function handleSave() {
  if (!caseKey.value.trim()) return;
  const artifacts = safeJsonParse(artifactsJson.value || "[]", []);
  const hiddenFacts = safeJsonParse(hiddenFactsText.value || "[]", []);
  const delayedFixtures = safeJsonParse(delayedFixturesText.value || "[]", []);
  const interruptStrategy = safeJsonParse(
    interruptStrategyText.value || "{}",
    {},
  );
  const toolConstraints = safeJsonParse(toolConstraintsText.value || "{}", {});

  emit("save", {
    case_key: caseKey.value.trim(),
    split: split.value,
    turns: promptText.value.trim()
      ? [{ role: "user", content: promptText.value.trim() }]
      : (props.item?.turns ?? []),
    simulation:
      mode.value === "simulation"
        ? {
            goal: simGoal.value,
            user_mode: simUserMode.value,
            max_turns: 6,
            hidden_facts: hiddenFacts,
            delayed_fixtures: delayedFixtures,
            interrupt_strategy: interruptStrategy,
          }
        : null,
    expectations: {
      ...(expectedAnswer.value.trim()
        ? { expected_answer: expectedAnswer.value.trim() }
        : {}),
      ...(Array.isArray(artifacts)
        ? artifacts.length > 0
          ? { artifacts }
          : {}
        : artifacts &&
            Object.keys(artifacts as Record<string, unknown>).length > 0
          ? { artifacts }
          : {}),
      ...(toolConstraints &&
      Object.keys(toolConstraints as Record<string, unknown>).length > 0
        ? { tool_constraints: toolConstraints }
        : {}),
    },
    metrics: (selectedMetrics.value.length
      ? selectedMetrics.value
      : ["completion"]
    ).map((name) => {
      const rest = metricRestMap.value[name] ?? {};
      const rawParams = { ...(metricParamsMap.value[name] ?? {}) };
      if (Array.isArray(rawParams.few_shot_examples)) {
        const cleaned = (rawParams.few_shot_examples as FewShotExampleItem[])
          .filter(
            (ex) =>
              ex.input_summary?.trim() &&
              ex.output_summary?.trim() &&
              ex.rationale?.trim(),
          )
          .slice(0, 3);
        if (cleaned.length > 0) {
          rawParams.few_shot_examples = cleaned;
        } else {
          delete rawParams.few_shot_examples;
        }
      }
      return {
        ...rest,
        name,
        ...(Object.keys(rawParams).length > 0 ? { params: rawParams } : {}),
      };
    }),
    metadata: props.item?.metadata ?? {},
  });
  emit("close");
}
</script>

<template>
  <BaseDrawer
    :show="show"
    :title="`Agent 高级断言与仿真配置 · ${item?.case_key ?? ''}`"
    width="wide"
    @close="emit('close')"
  >
    <div class="space-y-4 text-xs">
      <div class="grid gap-3 md:grid-cols-2">
        <div>
          <label class="block font-medium mb-1">用例标识 (case_key)</label>
          <BaseInput v-model="caseKey" />
        </div>
        <div>
          <label class="block font-medium mb-1">分区 (Dev / Holdout)</label>
          <BaseSelect
            v-model="split"
            :options="[
              { label: '开发集 (dev)', value: 'dev' },
              { label: '盲测集 (holdout)', value: 'holdout' },
            ]"
          />
        </div>
      </div>

      <div>
        <label class="block font-medium mb-1">执行形态</label>
        <BaseSelect
          v-model="mode"
          :options="[
            { label: '固定脚本轮次 (Single/Multi-turn)', value: 'fixed' },
            { label: '中文动态用户博弈 (Simulation)', value: 'simulation' },
          ]"
        />
      </div>

      <div>
        <label class="block font-medium mb-1"
          >首轮用户输入（固定轮次及仿真首句）</label
        >
        <textarea v-model="promptText" rows="3" class="pw-input w-full" />
      </div>

      <div
        v-if="
          mode === 'fixed' && props.item?.turns && props.item.turns.length > 1
        "
        class="space-y-1.5 p-2.5 rounded-lg bg-gray-50 dark:bg-dark-800/60 border border-gray-200 dark:border-dark-700"
      >
        <div class="font-medium text-gray-700 dark:text-dark-200">
          后续预设轮次（共 {{ props.item.turns.length }} 轮固定脚本）
        </div>
        <div
          v-for="(t, idx) in props.item.turns.slice(1)"
          :key="idx"
          class="text-[11px] p-2 rounded bg-white dark:bg-dark-900 border border-gray-200/70 dark:border-dark-700"
        >
          <span class="font-mono font-semibold text-primary-600"
            >Turn {{ idx + 2 }} [{{ (t as any).role || "user" }}]：</span
          >
          <span class="whitespace-pre-wrap">{{
            String((t as any).content || "")
          }}</span>
        </div>
      </div>

      <div
        v-if="
          props.item?.metadata &&
          (props.item.metadata as any).fixture &&
          Object.keys((props.item.metadata as any).fixture).length
        "
        class="space-y-1.5 p-2.5 rounded-lg bg-sky-50/50 dark:bg-sky-950/20 border border-sky-200/70 dark:border-sky-900/40"
      >
        <div class="font-medium text-sky-900 dark:text-sky-200">
          挂载输入附件 (metadata.fixture)
        </div>
        <FixturePreviewList
          :raw-fixtures="(props.item.metadata as any).fixture"
          compact
        />
      </div>

      <div
        v-if="mode === 'simulation'"
        class="space-y-3 p-3 rounded-lg bg-gray-50 dark:bg-dark-800/60 border border-gray-200 dark:border-dark-700"
      >
        <div class="grid gap-3 md:grid-cols-2">
          <div>
            <label class="block font-medium mb-1">仿真任务目标 (goal)</label>
            <BaseInput
              v-model="simGoal"
              placeholder="描述模拟用户的终极任务目标"
            />
          </div>
          <div>
            <label class="block font-medium mb-1">模拟用户人格</label>
            <BaseSelect
              v-model="simUserMode"
              :options="[
                { label: '配合型 (cooperative)', value: 'cooperative' },
                {
                  label: '严谨质疑型 (skeptical_challenger)',
                  value: 'skeptical_challenger',
                },
                {
                  label: '含糊补改型 (ambiguous_changer)',
                  value: 'ambiguous_changer',
                },
                { label: '简短追问型 (terse)', value: 'terse' },
                {
                  label: '中途改口型 (impatient_reversal)',
                  value: 'impatient_reversal',
                },
              ]"
            />
          </div>
        </div>
        <div>
          <label class="block font-medium mb-1"
            >隐藏事实清单 (hidden_facts JSON)</label
          >
          <textarea
            v-model="hiddenFactsText"
            rows="2"
            class="pw-input w-full font-mono"
          />
        </div>
        <div>
          <label class="block font-medium mb-1"
            >延迟夹具文件 (delayed_fixtures JSON)</label
          >
          <textarea
            v-model="delayedFixturesText"
            rows="2"
            class="pw-input w-full font-mono"
          />
        </div>
        <div>
          <label class="block font-medium mb-1"
            >中断与审批策略 (interrupt_strategy JSON)</label
          >
          <textarea
            v-model="interruptStrategyText"
            rows="2"
            class="pw-input w-full font-mono"
          />
        </div>
      </div>

      <div>
        <label class="block font-medium mb-1"
          >黄金答案摘要 (expected_answer)</label
        >
        <textarea v-model="expectedAnswer" rows="3" class="pw-input w-full" />
      </div>

      <div>
        <label class="block font-medium mb-1.5"
          >分级指标勾选 (L1 硬规则 + L2 DeepEval)</label
        >
        <div class="grid gap-2 sm:grid-cols-2">
          <button
            v-for="m in availableMetrics"
            :key="m.id"
            type="button"
            class="px-2.5 py-2 rounded-lg border text-left transition-colors flex items-center justify-between"
            :class="
              selectedMetrics.includes(m.id)
                ? 'border-primary-500 bg-primary-50/70 dark:bg-primary-950/30 text-primary-700 dark:text-primary-200'
                : 'border-gray-200 dark:border-dark-700 hover:bg-gray-50 dark:hover:bg-dark-800'
            "
            @click="toggleMetric(m.id)"
          >
            <span>{{ m.label }}</span>
            <span class="font-mono text-[10px]">
              {{ selectedMetrics.includes(m.id) ? "已选" : "+" }}
            </span>
          </button>
        </div>
      </div>

      <div
        v-if="selectedL2Metrics.length > 0 && activeBiasMetric"
        class="p-3 rounded-lg bg-amber-50/50 dark:bg-amber-950/20 border border-amber-200/80 dark:border-amber-900/50 space-y-3"
        data-testid="l2-anti-bias-panel"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div class="font-semibold text-amber-900 dark:text-amber-200">
              L2 裁判防偏见设置（Position Swap + Few-shot 标尺）
            </div>
            <div class="text-[11px] text-amber-700/80 dark:text-amber-300/80">
              配置保存至 MetricSpec.params；Few-shot 最多 3
              条，保护裁判上下文预算
            </div>
          </div>
          <div class="w-full sm:w-auto sm:min-w-[22rem] max-w-full">
            <BaseSelect v-model="activeBiasMetric" :options="l2MetricOptions" />
          </div>
        </div>

        <label class="flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            class="rounded"
            data-testid="case-position-swap-checkbox"
            :checked="getMetricPositionSwap(activeBiasMetric)"
            @change="
              (e) =>
                setMetricPositionSwap(
                  activeBiasMetric,
                  (e.target as HTMLInputElement).checked,
                )
            "
          />
          <span>
            开启双向位置校验 (Position Swap ·
            上下文正反序两次打分取均值，裁判费×2)
          </span>
        </label>

        <div class="flex flex-wrap items-center gap-2">
          <span class="font-medium shrink-0">打分理由语言覆写：</span>
          <div class="w-full sm:w-auto sm:min-w-[16rem] max-w-full">
            <BaseSelect
              :model-value="getMetricReasonLanguage(activeBiasMetric)"
              :options="reasonLangOptions"
              data-testid="case-reason-language-select"
              @update:model-value="
                (v) => setMetricReasonLanguage(activeBiasMetric, v)
              "
            />
          </div>
        </div>

        <div
          v-if="!FEW_SHOT_UNSUPPORTED_L2.has(activeBiasMetric)"
          class="space-y-2"
        >
          <div class="flex items-center justify-between">
            <span class="font-medium">
              专家标定 Few-shot 黄金样例 ({{
                getMetricFewShots(activeBiasMetric).length
              }}/3)
            </span>
            <BaseButton
              size="sm"
              variant="secondary"
              :disabled="getMetricFewShots(activeBiasMetric).length >= 3"
              data-testid="add-few-shot-btn"
              @click="addFewShotExample(activeBiasMetric)"
            >
              + 添加标尺样例
            </BaseButton>
          </div>
          <div
            v-for="(ex, idx) in getMetricFewShots(activeBiasMetric)"
            :key="idx"
            class="p-2.5 rounded bg-white dark:bg-dark-900 border border-gray-200 dark:border-dark-700 space-y-2"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="w-44">
                <BaseSelect
                  :model-value="ex.tier"
                  :options="tierOptions"
                  @update:model-value="
                    (v) => updateFewShotField(activeBiasMetric, idx, 'tier', v)
                  "
                />
              </div>
              <BaseButton
                size="sm"
                variant="ghost"
                class="text-rose-600"
                @click="removeFewShotExample(activeBiasMetric, idx)"
              >
                移除
              </BaseButton>
            </div>
            <BaseInput
              :model-value="ex.input_summary"
              placeholder="输入摘要（如：用户要求退昨天买的黑色卫衣）"
              @update:model-value="
                (v) =>
                  updateFewShotField(activeBiasMetric, idx, 'input_summary', v)
              "
            />
            <BaseInput
              :model-value="ex.output_summary"
              placeholder="输出摘要（如：口头回复已退款，但未调用 query_orders）"
              @update:model-value="
                (v) =>
                  updateFewShotField(activeBiasMetric, idx, 'output_summary', v)
              "
            />
            <BaseInput
              :model-value="ex.rationale"
              placeholder="判定理由（如：虚假完成，缺少前置查单与真实工具回执）"
              @update:model-value="
                (v) => updateFewShotField(activeBiasMetric, idx, 'rationale', v)
              "
            />
          </div>
        </div>
        <div v-else class="text-[11px] text-gray-500">
          注：{{ activeBiasMetric }} 使用 DeepEval 原生检索检验模板，仅支持开启
          Position Swap。
        </div>
      </div>

      <div>
        <label class="block font-medium mb-1"
          >物理产物基线断言 (expectations.artifacts JSON)</label
        >
        <textarea
          v-model="artifactsJson"
          rows="3"
          class="pw-input w-full font-mono"
        />
      </div>

      <div>
        <label class="block font-medium mb-1"
          >工具调用与参数边界约束 (expectations.tool_constraints JSON)</label
        >
        <textarea
          v-model="toolConstraintsText"
          rows="3"
          class="pw-input w-full font-mono"
        />
      </div>

      <div
        class="flex justify-end gap-2 pt-3 border-t border-gray-100 dark:border-dark-700"
      >
        <BaseButton variant="secondary" @click="emit('close')">取消</BaseButton>
        <BaseButton variant="primary" @click="handleSave"
          >应用并保存此题</BaseButton
        >
      </div>
    </div>
  </BaseDrawer>
</template>
