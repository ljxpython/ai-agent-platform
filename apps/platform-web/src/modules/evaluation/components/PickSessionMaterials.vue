<script setup lang="ts">
import { ref, watch } from "vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import BaseButton from "@/components/base/BaseButton.vue";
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
};
type Page = {
  items: Session[];
  scanned: number;
  next_offset: number | null;
  limited: boolean;
  notice: string;
};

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

watch(
  () => [props.show, props.projectId, props.agentId],
  ([show, pid]) => {
    generation++;
    sourceProjectId.value = String(pid || props.projectId || "");
    rows.value = [];
    selected.value = [];
    next.value = null;
    if (show && props.projectId) void search();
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
      <div class="flex flex-wrap gap-3">
        <label v-if="projectOptions && projectOptions.length > 1">
          来源项目
          <select
            v-model="sourceProjectId"
            class="pw-input block"
            @change="search()"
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
        <label>
          创建时间起
          <input v-model="since" type="datetime-local" class="pw-input block" />
        </label>
        <label>
          创建时间止
          <input v-model="until" type="datetime-local" class="pw-input block" />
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
      </div>
      <BaseButton size="sm" :disabled="busy" @click="search()">
        筛选会话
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
            <span
              class="font-medium text-gray-900 dark:text-dark-100 block truncate"
            >
              {{ row.title }}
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
