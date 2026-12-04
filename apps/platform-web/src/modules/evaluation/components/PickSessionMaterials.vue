<script setup lang="ts">
import { ref, watch } from "vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import { listBadCaseCandidates } from "@/services/evaluation/studio";
import { platformHttpClient } from "@/services/http/client";
import { resolvePlatformHttpErrorMessage } from "@/utils/http-error";

const props = defineProps<{
  show: boolean;
  projectId: string;
  agentId?: string;
  projectOptions?: Array<{ label: string; value: string }>;
}>();
const emit = defineEmits<{
  close: [];
  select: [ids: string[], sourceProjectId?: string];
}>();

type Session = {
  thread_id: string;
  title: string;
  agent_id?: string | null;
  graph_id?: string | null;
  created_at: string;
  status: string;
  signal_type?: string;
  signal_label?: string;
  already_converted?: boolean;
};
type Page = {
  items: Session[];
  scanned: number;
  next_offset: number | null;
  limited: boolean;
  notice: string;
};

const pickerMode = ref<"sessions" | "bad_cases">("sessions");
const candidateDays = ref(7);
const includeConverted = ref(false);
const sourceProjectId = ref(props.projectId);
const rows = ref<Session[]>([]);
const selected = ref<string[]>([]);
const since = ref("");
const until = ref("");
const status = ref("all");
const next = ref<number | null>(null);
const busy = ref(false);
const error = ref("");
const notice = ref("");
let generation = 0;

async function search(offset = 0) {
  const ticket = ++generation;
  const activeSourcePid = sourceProjectId.value || props.projectId;
  busy.value = true;
  error.value = "";
  if (!offset) {
    rows.value = [];
    selected.value = [];
  }
  try {
    const payload: Record<string, unknown> = {
      offset,
      status: status.value,
      since: since.value ? new Date(since.value).toISOString() : null,
      until: until.value ? new Date(until.value).toISOString() : null,
    };
    if (activeSourcePid && activeSourcePid !== props.projectId) {
      payload.source_project_id = activeSourcePid;
    }
    if (props.agentId) {
      payload.agent_id = props.agentId;
    }
    const { data } = await platformHttpClient.post<Page>(
      "/api/evaluation/studio/source-sessions",
      payload,
      { headers: { "X-Project-Id": props.projectId } },
    );
    if (ticket !== generation) return;
    rows.value = offset
      ? [
          ...rows.value,
          ...data.items.filter(
            (r) => !rows.value.some((old) => old.thread_id === r.thread_id),
          ),
        ]
      : data.items;
    next.value = data.next_offset;
    notice.value =
      data.notice +
      (data.limited ? " 已达到查找上限，请缩小 Agent 或状态范围。" : "");
  } catch (e) {
    if (ticket === generation)
      error.value = resolvePlatformHttpErrorMessage(
        e,
        "读取会话失败。",
        "评测资料筛选",
      );
  } finally {
    if (ticket === generation) busy.value = false;
  }
}

async function searchCandidates() {
  const ticket = ++generation;
  const activeSourcePid = sourceProjectId.value || props.projectId;
  busy.value = true;
  error.value = "";
  rows.value = [];
  selected.value = [];
  next.value = null;
  try {
    const data = await listBadCaseCandidates(props.projectId, {
      source_project_id:
        activeSourcePid && activeSourcePid !== props.projectId
          ? activeSourcePid
          : undefined,
      days: candidateDays.value,
      include_converted: includeConverted.value,
    });
    if (ticket !== generation) return;
    rows.value = data.items;
    notice.value = data.notice;
  } catch (e) {
    if (ticket === generation)
      error.value = resolvePlatformHttpErrorMessage(
        e,
        "读取线上异常线索失败。",
        "异常线索推荐",
      );
  } finally {
    if (ticket === generation) busy.value = false;
  }
}

function switchMode(mode: "sessions" | "bad_cases") {
  if (pickerMode.value === mode) return;
  pickerMode.value = mode;
  if (mode === "sessions") {
    void search();
  } else {
    void searchCandidates();
  }
}

watch(
  () => [props.show, props.projectId, props.agentId],
  ([show, pid]) => {
    generation++;
    sourceProjectId.value = String(pid || props.projectId || "");
    rows.value = [];
    selected.value = [];
    next.value = null;
    if (show && props.projectId) {
      if (pickerMode.value === "sessions") {
        void search();
      } else {
        void searchCandidates();
      }
    }
  },
  { immediate: true },
);
</script>

<template>
  <BaseDialog :show="show" title="筛选线上业务会话" @close="emit('close')">
    <div class="space-y-3 text-xs">
      <p class="text-gray-600 dark:text-dark-300">
        勾选最多 20
        段业务会话（自动排除评测专家内部对话），确认后即可选择新建评测集或追加至已有题库。
      </p>
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          class="px-2.5 py-1 rounded-md border text-[11px] font-medium cursor-pointer transition"
          :class="
            pickerMode === 'sessions'
              ? 'bg-primary-600 text-white border-primary-600'
              : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
          "
          @click="switchMode('sessions')"
        >
          普通业务会话
        </button>
        <button
          type="button"
          data-testid="tab-bad-case-candidates"
          class="px-2.5 py-1 rounded-md border text-[11px] font-medium cursor-pointer transition"
          :class="
            pickerMode === 'bad_cases'
              ? 'bg-rose-600 text-white border-rose-600'
              : 'border-gray-200 dark:border-dark-700 text-gray-600 dark:text-dark-300'
          "
          @click="switchMode('bad_cases')"
        >
          🚨 线上异常线索推荐
        </button>
      </div>
      <div class="flex flex-wrap gap-3 items-end">
        <label v-if="projectOptions && projectOptions.length > 1">
          来源项目
          <select
            v-model="sourceProjectId"
            class="pw-input block"
            @change="pickerMode === 'sessions' ? search() : searchCandidates()"
          >
            <option
              v-for="opt in projectOptions"
              :key="opt.value"
              :value="opt.value"
            >
              {{ opt.label }}
            </option>
          </select>
        </label>
        <template v-if="pickerMode === 'sessions'">
          <label>
            创建时间起
            <input
              v-model="since"
              type="datetime-local"
              class="pw-input block"
            />
          </label>
          <label>
            创建时间止
            <input
              v-model="until"
              type="datetime-local"
              class="pw-input block"
            />
          </label>
          <label>
            执行状态
            <select v-model="status" class="pw-input block">
              <option value="all">全部</option>
              <option value="idle">空闲</option>
              <option value="busy">运行中</option>
              <option value="interrupted">待审批</option>
              <option value="error">异常</option>
            </select>
          </label>
        </template>
        <template v-else>
          <label>
            扫描窗口
            <select
              v-model.number="candidateDays"
              class="pw-input block"
              @change="searchCandidates()"
            >
              <option :value="3">近 3 天</option>
              <option :value="7">近 7 天</option>
              <option :value="14">近 14 天</option>
              <option :value="30">近 30 天</option>
            </select>
          </label>
          <label
            class="inline-flex items-center gap-1.5 pb-1.5 text-[11px] text-gray-600 dark:text-dark-300 cursor-pointer"
          >
            <input
              v-model="includeConverted"
              type="checkbox"
              @change="searchCandidates()"
            />
            <span>含已回流</span>
          </label>
        </template>
      </div>
      <BaseButton
        v-if="pickerMode === 'sessions'"
        size="sm"
        :disabled="busy"
        @click="search()"
      >
        筛选会话
      </BaseButton>
      <BaseButton v-else size="sm" :disabled="busy" @click="searchCandidates()">
        刷新异常线索
      </BaseButton>
      <p v-if="error" role="alert" class="text-red-600">{{ error }}</p>
      <p v-if="notice" class="text-gray-500 dark:text-dark-400">{{ notice }}</p>
      <div class="max-h-80 overflow-auto space-y-2">
        <label
          v-for="row in rows"
          :key="row.thread_id"
          class="flex items-start gap-2 border-b border-gray-100 dark:border-dark-800 py-2 cursor-pointer"
        >
          <input
            v-model="selected"
            type="checkbox"
            :value="row.thread_id"
            :disabled="
              !selected.includes(row.thread_id) && selected.length >= 20
            "
          />
          <span class="min-w-0">
            <span class="flex flex-wrap items-center gap-1.5">
              <span
                class="font-medium text-gray-900 dark:text-dark-100 truncate"
              >
                {{ row.title }}
              </span>
              <span
                v-if="row.signal_label"
                class="px-1.5 py-0.5 rounded text-[10px] font-medium"
                :class="
                  row.signal_type === 'thread_error'
                    ? 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300'
                    : 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300'
                "
              >
                {{ row.signal_label }}
              </span>
              <span
                v-if="row.already_converted"
                class="px-1.5 py-0.5 rounded text-[10px] bg-gray-100 text-gray-600 dark:bg-dark-800 dark:text-dark-300"
              >
                已回流
              </span>
            </span>
            <small class="block text-gray-500 dark:text-dark-400">
              {{ row.created_at }} · {{ row.status }}
              <template v-if="row.graph_id"> · {{ row.graph_id }}</template>
            </small>
          </span>
        </label>
      </div>
      <p v-if="!rows.length && !busy" class="text-gray-500">
        当前已查范围内没有符合条件的会话。
      </p>
      <div class="flex flex-wrap items-center justify-between gap-2 pt-2">
        <BaseButton
          v-if="next !== null"
          size="sm"
          variant="secondary"
          :disabled="busy"
          @click="search(next!)"
        >
          继续查找下一批
        </BaseButton>
        <div class="ml-auto flex gap-2">
          <BaseButton size="sm" variant="secondary" @click="emit('close')">
            取消
          </BaseButton>
          <BaseButton
            size="sm"
            variant="primary"
            :disabled="busy || !selected.length"
            @click="
              emit('select', [...selected], sourceProjectId || props.projectId)
            "
          >
            使用选中的 {{ selected.length }} 个会话
          </BaseButton>
        </div>
      </div>
    </div>
  </BaseDialog>
</template>
