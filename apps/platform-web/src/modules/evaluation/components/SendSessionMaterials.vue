<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseInput from "@/components/base/BaseInput.vue";
import BaseSelect from "@/components/base/BaseSelect.vue";
import {
  appendCasesFromSessions,
  createSuiteFromSessions,
  isConversionAccepted,
  listSuites,
  pickPreferredDeepSeekModelId,
  type EvalSuiteItem,
  type SessionConversionAccepted,
  type SessionConversionSyncResult,
} from "@/services/evaluation/studio";
import { listRuntimeModels } from "@/services/runtime/runtime.service";
import { useUiStore } from "@/stores/ui";
import { resolvePlatformHttpErrorMessage } from "@/utils/http-error";

const props = defineProps<{
  projectId: string;
  sourceProjectId?: string;
  threadIds: string[];
  show: boolean;
  canAuthorize?: boolean;
  suites?: EvalSuiteItem[];
  defaultSuiteId?: string;
  defaultGraphId?: EvalSuiteItem["default_graph_id"];
  modelOptions?: Array<{ label: string; value: string; isBroken?: boolean }>;
  closeOnSync?: boolean;
}>();

const emit = defineEmits<{
  close: [];
  converted: [
    result: {
      mode: "quick" | "ai_copilot";
      suiteId: string;
      accepted?: SessionConversionAccepted;
      detail?: SessionConversionSyncResult;
    },
  ];
}>();

const router = useRouter();

function triggerToast(
  message: string,
  type: "info" | "success" | "warning" | "error" = "info",
) {
  try {
    useUiStore().pushToast({ message, type });
  } catch {
    // Pinia not active in isolated test environment
  }
}

const graphOptions = [
  { label: "Dear Agent (dearflow_agent)", value: "dearflow_agent" },
  { label: "Python 示教 (showcase_demo)", value: "showcase_demo" },
  { label: "参考助手 (reference_agent)", value: "reference_agent" },
  { label: "标准工作流 (workflow_demo)", value: "workflow_demo" },
];

const conflictOptions = [
  { label: "重命名保留（安全不覆盖）", value: "rename" },
  { label: "跳过同名题目", value: "skip" },
  { label: "覆盖已有同名题目", value: "overwrite" },
];

const targetMode = ref<"create" | "append">("create");
const conversionMode = ref<"ai_copilot" | "quick">("ai_copilot");
const title = ref("线上会话评测集");
const selectedGraphId =
  ref<EvalSuiteItem["default_graph_id"]>("dearflow_agent");
const targetSuiteId = ref("");
const onConflict = ref<"rename" | "skip" | "overwrite">("rename");
const selectedModelId = ref("");
const instruction = ref("");

const loadedSuites = ref<EvalSuiteItem[]>([]);
const loadedModels = ref<Array<{ label: string; value: string }>>([]);

const submitted = ref(false);
const consent = ref(false);
const busy = ref(false);
const error = ref("");
const requestId = ref(crypto.randomUUID());
const syncResult = ref<SessionConversionSyncResult | null>(null);

const availableSuites = computed(() =>
  props.suites && props.suites.length ? props.suites : loadedSuites.value,
);
const suiteOptions = computed(() =>
  availableSuites.value.map((s) => ({
    label: `${s.name} (${s.case_count ?? 0} 题 · ${s.default_graph_id})`,
    value: s.id,
  })),
);
const availableModelOptions = computed(() => {
  if (props.modelOptions && props.modelOptions.length) {
    return props.modelOptions
      .filter((m) => !m.isBroken)
      .map((m) => ({ label: m.label, value: m.value }));
  }
  return loadedModels.value;
});

async function loadOptionsIfNeeded() {
  if (!props.projectId) return;
  if (!props.suites) {
    try {
      loadedSuites.value = await listSuites(props.projectId);
      if (!targetSuiteId.value && loadedSuites.value.length) {
        targetSuiteId.value = loadedSuites.value[0].id;
      }
    } catch {
      loadedSuites.value = [];
    }
  }
  if (!props.modelOptions) {
    try {
      const res = await listRuntimeModels(props.projectId);
      const enabled = (res.models ?? []).filter((m) => m.enabled);
      loadedModels.value = enabled.map((m) => ({
        label: `[${m.provider}] ${m.display_name} (${m.model})`,
        value: m.id,
      }));
      if (!selectedModelId.value) {
        selectedModelId.value = pickPreferredDeepSeekModelId(enabled);
      }
    } catch {
      loadedModels.value = [];
    }
  }
}

watch(
  () => props.show,
  (show) => {
    if (!show) return;
    syncResult.value = null;
    error.value = "";
    submitted.value = false;
    requestId.value = crypto.randomUUID();
    consent.value = false;
    instruction.value = "";
    selectedGraphId.value = props.defaultGraphId || "dearflow_agent";
    conversionMode.value =
      props.canAuthorize === false ? "quick" : "ai_copilot";
    if (props.defaultSuiteId) {
      targetMode.value = "append";
      targetSuiteId.value = props.defaultSuiteId;
    } else {
      targetMode.value = "create";
      targetSuiteId.value = availableSuites.value[0]?.id || "";
    }
    void loadOptionsIfNeeded();
  },
  { immediate: true },
);

const canSubmit = computed(() => {
  if (busy.value || !consent.value || !props.threadIds.length) return false;
  if (targetMode.value === "create") return title.value.trim().length > 0;
  return Boolean(targetSuiteId.value);
});

async function submit() {
  if (!canSubmit.value) return;
  submitted.value = true;
  busy.value = true;
  error.value = "";
  const sourcePid = props.sourceProjectId || props.projectId;
  try {
    const common = {
      source_project_id: sourcePid !== props.projectId ? sourcePid : undefined,
      thread_ids: props.threadIds,
      mode: conversionMode.value,
      model_id:
        conversionMode.value === "ai_copilot" && selectedModelId.value
          ? selectedModelId.value
          : undefined,
      request_id: requestId.value,
      data_class: "business" as const,
      material_consent: consent.value,
      instruction:
        conversionMode.value === "ai_copilot"
          ? instruction.value.trim()
          : undefined,
    };
    const res =
      targetMode.value === "append"
        ? await appendCasesFromSessions(props.projectId, targetSuiteId.value, {
            ...common,
            on_conflict: onConflict.value,
          })
        : await createSuiteFromSessions(props.projectId, {
            ...common,
            name: title.value.trim(),
            default_graph_id: selectedGraphId.value,
          });

    if (isConversionAccepted(res)) {
      triggerToast(
        `评测集【${res.suite_name}】AI 转换任务已在后台启动，完成后将在通知中心提醒您。`,
        "info",
      );
      emit("converted", {
        mode: "ai_copilot",
        suiteId: res.suite_id,
        accepted: res,
      });
      emit("close");
      return;
    }

    syncResult.value = res;
    triggerToast(
      `已转化 ${res.imported ?? res.cases.length} 道测试用例至「${res.suite.name}」。`,
      "success",
    );
    emit("converted", {
      mode: "quick",
      suiteId: res.suite.id,
      detail: res,
    });
    if (props.closeOnSync) {
      emit("close");
    }
  } catch (e) {
    submitted.value = false;
    error.value = resolvePlatformHttpErrorMessage(
      e,
      "会话转化未完成，请核对权限或重试。",
      "会话转评测用例",
    );
  } finally {
    busy.value = false;
  }
}

function goToSuiteEditor(suiteId: string) {
  emit("close");
  void router?.push?.({
    name: "workspace-evaluation-detail",
    params: { projectId: props.projectId, itemId: suiteId },
  });
}
</script>

<template>
  <BaseDialog :show="show" title="将对话转化为评测用例" @close="emit('close')">
    <div class="space-y-4 text-sm">
      <div
        class="flex items-center gap-3 rounded-lg border border-primary-100 bg-primary-50/60 p-3 text-xs text-primary-900 dark:border-primary-900/40 dark:bg-primary-950/30 dark:text-primary-200"
      >
        <div
          class="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-primary-100 text-primary-600 dark:bg-primary-900/60 dark:text-primary-300"
        >
          <svg
            class="h-4 w-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            stroke-width="1.8"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 0 0-9-9Z"
            />
          </svg>
        </div>
        <div class="min-w-0 space-y-0.5">
          <div class="font-semibold text-gray-900 dark:text-white">
            已选择 {{ threadIds.length }} 段业务会话
          </div>
          <div class="text-[11px] text-gray-500 dark:text-dark-400">
            系统自动拉取完整多轮记录与执行前文件快照，写入评测中台草稿库，不自动发布或运行。
          </div>
        </div>
      </div>

      <!-- 目标归属切换：新建 vs 追加 -->
      <div class="grid grid-cols-2 gap-2 text-xs">
        <button
          type="button"
          class="rounded-lg border px-3 py-2 text-left transition-colors"
          :class="
            targetMode === 'create'
              ? 'border-primary-500 bg-primary-50/70 text-primary-900 dark:bg-primary-950/30 dark:text-primary-200'
              : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
          "
          :disabled="busy || !!syncResult"
          @click="targetMode = 'create'"
        >
          <div class="font-semibold">新建评测集</div>
          <div class="text-[11px] opacity-75">独立建库并保留源会话血缘</div>
        </button>
        <button
          type="button"
          class="rounded-lg border px-3 py-2 text-left transition-colors disabled:opacity-45"
          :class="
            targetMode === 'append'
              ? 'border-primary-500 bg-primary-50/70 text-primary-900 dark:bg-primary-950/30 dark:text-primary-200'
              : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
          "
          :disabled="busy || !!syncResult || availableSuites.length === 0"
          @click="targetMode = 'append'"
        >
          <div class="font-semibold">
            追加到已有评测集
            <span v-if="availableSuites.length"
              >({{ availableSuites.length }})</span
            >
          </div>
          <div class="text-[11px] opacity-75">
            {{
              availableSuites.length
                ? "直接补充至现有题库草稿"
                : "当前项目暂无可选评测集"
            }}
          </div>
        </button>
      </div>

      <!-- 新建配置 -->
      <div
        v-if="targetMode === 'create'"
        class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs"
      >
        <div>
          <label
            class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
          >
            评测集名称
          </label>
          <BaseInput
            v-model="title"
            placeholder="如：11月业务退款核对"
            maxlength="120"
            :disabled="busy || !!syncResult"
          />
        </div>
        <div>
          <label
            class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
          >
            默认目标 Graph
          </label>
          <BaseSelect
            v-model="selectedGraphId"
            :options="graphOptions"
            :disabled="busy || !!syncResult"
          />
        </div>
      </div>

      <!-- 追加配置 -->
      <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
        <div>
          <label
            class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
          >
            目标评测集
          </label>
          <BaseSelect
            v-model="targetSuiteId"
            :options="suiteOptions"
            :disabled="busy || !!syncResult"
          />
        </div>
        <div>
          <label
            class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
          >
            同名 Case 处理
          </label>
          <BaseSelect
            v-model="onConflict"
            :options="conflictOptions"
            :disabled="busy || !!syncResult"
          />
        </div>
      </div>

      <!-- 转化模式：AI 出题专家 vs 快速结构化 -->
      <div class="space-y-2 text-xs">
        <div class="font-medium text-gray-700 dark:text-dark-300">转化方式</div>
        <div class="grid grid-cols-2 gap-2">
          <button
            type="button"
            class="rounded-lg border px-3 py-2 text-left transition-colors"
            :class="
              conversionMode === 'ai_copilot'
                ? 'border-primary-500 bg-primary-50/70 text-primary-900 dark:bg-primary-950/30 dark:text-primary-200'
                : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
            "
            :disabled="busy || !!syncResult"
            @click="conversionMode = 'ai_copilot'"
          >
            <div class="font-semibold">AI 出题专家精炼（推荐）</div>
            <div class="text-[11px] opacity-75">
              后台异步拆解多条单/多轮 L1+L2 Case，完成后站内信直达
            </div>
          </button>
          <button
            type="button"
            class="rounded-lg border px-3 py-2 text-left transition-colors"
            :class="
              conversionMode === 'quick'
                ? 'border-primary-500 bg-primary-50/70 text-primary-900 dark:bg-primary-950/30 dark:text-primary-200'
                : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
            "
            :disabled="busy || !!syncResult"
            @click="conversionMode = 'quick'"
          >
            <div class="font-semibold">快速结构化保留</div>
            <div class="text-[11px] opacity-75">
              零模型耗时同步直写多轮问答与初态文件快照
            </div>
          </button>
        </div>

        <div
          v-if="conversionMode === 'ai_copilot'"
          class="space-y-2 rounded-lg border border-gray-100 bg-gray-50/70 p-2.5 dark:border-dark-800 dark:bg-dark-800/40"
        >
          <div v-if="availableModelOptions.length">
            <label
              class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
            >
              AI 出题模型（可选，留空自动选用平台可用模型）
            </label>
            <BaseSelect
              v-model="selectedModelId"
              :options="[
                { label: '自动选用默认可用模型', value: '' },
                ...availableModelOptions,
              ]"
              :disabled="busy || !!syncResult"
            />
          </div>
          <div>
            <label
              class="block font-medium text-gray-700 dark:text-dark-300 mb-1"
            >
              补充出题要求（可选）
            </label>
            <textarea
              v-model="instruction"
              rows="2"
              maxlength="2000"
              class="pw-input w-full text-xs"
              placeholder="例如：把澄清追问拆成动态仿真 Case，并补充文件防篡改和工具约束断言"
              :disabled="busy || !!syncResult"
            />
          </div>
        </div>
      </div>

      <div
        class="flex items-center gap-2 rounded-md border border-gray-100 bg-gray-50/80 px-2.5 py-1.5 text-xs text-gray-500 dark:border-dark-800 dark:bg-dark-800/40 dark:text-dark-400"
      >
        <svg
          class="h-3.5 w-3.5 shrink-0 text-emerald-500"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          stroke-width="2"
        >
          <path
            stroke-linecap="round"
            stroke-linejoin="round"
            d="M9 12.75 11.25 15 15 9.75m-3-7.036A11.959 11.959 0 0 1 3.598 6 11.99 11.99 0 0 0 3 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285Z"
          />
        </svg>
        <span class="text-[11px]">
          敏感信息（手机号、邮箱、身份证等）自动脱敏，明文密钥自动阻断
        </span>
      </div>

      <label
        class="flex items-center gap-2.5 py-0.5 cursor-pointer select-none text-xs text-gray-700 dark:text-dark-200"
      >
        <input
          v-model="consent"
          type="checkbox"
          :disabled="busy || !!syncResult"
          class="h-4 w-4 rounded border-gray-300 text-primary-600 focus:ring-primary-500 dark:border-dark-600 dark:bg-dark-800 shrink-0"
        />
        <span>确认将脱敏后的会话与环境文件快照写入当前项目评测集草稿</span>
      </label>

      <p
        v-if="error"
        role="alert"
        class="text-xs text-red-600 dark:text-red-400"
      >
        {{ error }}
      </p>

      <div
        v-if="syncResult"
        class="rounded-lg border border-emerald-200 bg-emerald-50/50 p-3 text-xs space-y-2 dark:border-emerald-800/50 dark:bg-emerald-950/20"
      >
        <div
          class="flex items-center justify-between font-medium"
          role="status"
        >
          <span>
            ✅ 已导入
            {{ syncResult.imported ?? syncResult.cases.length }} 道用例至「{{
              syncResult.suite.name
            }}」
          </span>
          <button
            type="button"
            class="text-primary-600 font-semibold underline hover:text-primary-700 dark:text-primary-400"
            @click="goToSuiteEditor(syncResult.suite.id)"
          >
            前往考题表格编辑 →
          </button>
        </div>
        <p
          v-for="failure in syncResult.failures || []"
          :key="failure.thread_id"
          class="text-amber-700 dark:text-amber-300"
        >
          {{ failure.thread_id }}：{{ failure.reason }}
        </p>
      </div>

      <div class="flex justify-end gap-2 pt-1">
        <BaseButton variant="secondary" @click="emit('close')">
          {{ syncResult ? "关闭" : "取消" }}
        </BaseButton>
        <BaseButton
          v-if="!syncResult"
          variant="primary"
          :disabled="!canSubmit"
          @click="submit"
        >
          {{
            busy
              ? "正在处理..."
              : conversionMode === "ai_copilot"
                ? "启动 AI 后台转化"
                : "立即转化并写入草稿"
          }}
        </BaseButton>
      </div>
    </div>
  </BaseDialog>
</template>
