<script setup lang="ts">
import { computed, ref } from "vue";
import BaseDialog from "@/components/base/BaseDialog.vue";
import type { EvalCaseFixturePreview } from "@/services/evaluation/studio";

const props = defineProps<{
  snapshots?: EvalCaseFixturePreview[] | null;
  rawFixtures?: Record<string, unknown> | null;
  compact?: boolean;
  inline?: boolean;
}>();

const lightboxItem = ref<EvalCaseFixturePreview | null>(null);
const expandedTextNames = ref<Record<string, boolean>>({});

function guessMimeFromName(name: string): string {
  const lower = name.toLowerCase();
  if (lower.endsWith(".png")) return "image/png";
  if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
  if (lower.endsWith(".webp")) return "image/webp";
  if (lower.endsWith(".pdf")) return "application/pdf";
  if (lower.endsWith(".xlsx"))
    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  if (lower.endsWith(".docx"))
    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  if (lower.endsWith(".csv")) return "text/csv";
  if (lower.endsWith(".json")) return "application/json";
  if (lower.endsWith(".md")) return "text/markdown";
  return "text/plain";
}

function formatSize(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function encodeUtf8Base64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin);
}

const items = computed<EvalCaseFixturePreview[]>(() => {
  if (Array.isArray(props.snapshots) && props.snapshots.length) {
    return props.snapshots;
  }
  const raw = props.rawFixtures;
  if (!raw || typeof raw !== "object") return [];
  return Object.entries(raw).map(([name, val]) => {
    const str = String(val ?? "");
    const mime = guessMimeFromName(name);
    if (str.startsWith("base64:")) {
      const b64 = str.slice("base64:".length);
      const approxBytes = Math.floor((b64.length * 3) / 4);
      return {
        name,
        kind: mime.startsWith("image/") ? "image" : "binary",
        mime,
        size_bytes: approxBytes,
        data_url: `data:${mime};base64,${b64}`,
      };
    }
    return {
      name,
      kind: "text",
      mime,
      size_bytes: new TextEncoder().encode(str).length,
      text_preview: str.slice(0, 4000),
      data_url: `data:${mime};charset=utf-8;base64,${encodeUtf8Base64(str)}`,
    };
  });
});

function toggleTextPreview(name: string) {
  expandedTextNames.value = {
    ...expandedTextNames.value,
    [name]: !expandedTextNames.value[name],
  };
}
</script>

<template>
  <div
    v-if="items.length"
    :class="inline ? 'flex flex-wrap gap-2' : 'space-y-2'"
  >
    <div
      v-for="item in items"
      :key="item.name"
      class="rounded-lg border border-gray-200 dark:border-dark-700 bg-white dark:bg-dark-900 text-xs"
      :class="
        inline ? 'px-2.5 py-1.5 space-y-1.5 max-w-full' : 'p-2 space-y-1.5'
      "
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-1.5 min-w-0">
          <span class="text-sm">{{
            item.kind === "image" ? "🖼️" : item.kind === "text" ? "📄" : "📎"
          }}</span>
          <span
            class="font-mono font-medium text-gray-800 dark:text-dark-100 truncate"
            :class="inline ? 'max-w-[200px]' : ''"
            :title="item.name"
            >{{ item.name }}</span
          >
          <span
            class="px-1.5 py-0.5 rounded bg-gray-100 dark:bg-dark-800 text-[10px] text-gray-500 font-mono"
            >{{ formatSize(item.size_bytes) }}</span
          >
        </div>
        <div class="flex flex-wrap items-center gap-2 sm:shrink-0">
          <button
            v-if="item.kind === 'image' && item.data_url"
            type="button"
            class="text-[11px] text-primary-600 hover:underline cursor-pointer"
            @click="lightboxItem = item"
          >
            放大预览
          </button>
          <button
            v-if="item.kind === 'text' && item.text_preview"
            type="button"
            class="text-[11px] text-primary-600 hover:underline cursor-pointer"
            @click="toggleTextPreview(item.name)"
          >
            {{ expandedTextNames[item.name] ? "收起源码" : "查看源码" }}
          </button>
          <a
            v-if="item.data_url"
            :href="item.data_url"
            :download="item.name"
            class="text-[11px] text-emerald-600 hover:underline font-medium"
          >
            下载
          </a>
        </div>
      </div>

      <div
        v-if="!inline && item.kind === 'image' && item.data_url"
        class="pt-1 flex items-start"
      >
        <img
          :src="item.data_url"
          :alt="item.name"
          class="rounded border border-gray-200 dark:border-dark-700 object-contain cursor-zoom-in bg-gray-50 dark:bg-dark-950"
          :class="compact ? 'max-h-28 max-w-full' : 'max-h-48 max-w-full'"
          @click="lightboxItem = item"
        />
      </div>

      <pre
        v-if="item.kind === 'text' && expandedTextNames[item.name]"
        class="p-2 rounded bg-gray-50 dark:bg-dark-950 border border-gray-100 dark:border-dark-800 text-[11px] font-mono overflow-x-auto max-h-44 whitespace-pre-wrap"
        >{{ item.text_preview }}</pre
      >
    </div>

    <BaseDialog
      v-if="lightboxItem"
      :show="true"
      :title="`附件图片预览 · ${lightboxItem?.name || ''}`"
      @close="lightboxItem = null"
    >
      <div v-if="lightboxItem?.data_url" class="space-y-3 text-xs">
        <div
          class="flex items-center justify-center bg-gray-50 dark:bg-dark-950 rounded-lg p-3 border border-gray-200 dark:border-dark-700"
        >
          <img
            :src="lightboxItem.data_url"
            :alt="lightboxItem.name"
            class="max-h-[70vh] max-w-full object-contain"
          />
        </div>
        <div class="flex justify-end">
          <a
            :href="lightboxItem.data_url"
            :download="lightboxItem.name"
            class="px-3 py-1.5 rounded-lg bg-primary-600 text-white hover:bg-primary-700"
          >
            下载原图 ({{ formatSize(lightboxItem.size_bytes) }})
          </a>
        </div>
      </div>
    </BaseDialog>
  </div>
</template>
