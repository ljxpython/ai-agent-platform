<script setup lang="ts">
defineProps<{
  reasoning?: string;
}>();
</script>

<template>
  <!-- 若包含模型推理过程，独立折叠展示，不污染正式结论 -->
  <details
    v-if="reasoning"
    class="group/reasoning rounded-xl px-3 py-1.5 text-[11px] bg-gray-100/70 dark:bg-dark-800/70 border border-gray-200/70 dark:border-dark-700/70 text-gray-500 dark:text-dark-400"
  >
    <summary
      class="cursor-pointer select-none font-medium flex items-center gap-1.5 list-none"
    >
      <span>思考过程</span>
      <span class="text-[10px] text-gray-400 group-open/reasoning:hidden"
        >（点击展开 {{ reasoning.length }} 字）</span
      >
    </summary>
    <div
      class="mt-1.5 pt-1.5 border-t border-gray-200/60 dark:border-dark-700/60 whitespace-pre-wrap break-words leading-relaxed"
    >
      {{ reasoning }}
    </div>
  </details>
</template>
