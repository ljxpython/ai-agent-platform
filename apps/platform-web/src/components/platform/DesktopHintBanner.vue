<script setup lang="ts">
import { ref } from "vue";
import BaseIcon from "@/components/base/BaseIcon.vue";

withDefaults(
  defineProps<{
    message?: string;
  }>(),
  {
    message: "当前页面为宽屏工作台，横屏或使用桌面端体验更佳。",
  },
);

const dismissed = ref(false);
</script>

<template>
  <div
    v-if="!dismissed"
    role="note"
    class="flex items-center justify-between gap-2 rounded-xl border border-amber-200/80 bg-amber-50/80 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-200 lg:hidden"
  >
    <div class="flex min-w-0 items-center gap-2">
      <BaseIcon name="info" size="xs" class="shrink-0" />
      <span class="min-w-0 leading-4">{{ message }}</span>
    </div>
    <button
      type="button"
      class="shrink-0 rounded-md p-1 text-amber-700/80 hover:bg-amber-100 dark:text-amber-300 dark:hover:bg-amber-900/40"
      aria-label="关闭提示"
      @click="dismissed = true"
    >
      <BaseIcon name="x" size="xs" />
    </button>
  </div>
</template>
