<script setup lang="ts">
/**
 * 容器查询驱动的双栏工作台布局原语。
 * 根据父容器真实可用宽度切换列数，避免侧边栏展开/收起或 Mac 1280px 下右栏被压瘦。
 */
withDefaults(
  defineProps<{
    ratio?: "balanced" | "form-preview";
  }>(),
  {
    ratio: "form-preview",
  },
);
</script>

<template>
  <div class="@container min-w-0 w-full">
    <div
      class="grid grid-cols-1 gap-6 items-start"
      :class="
        ratio === 'balanced'
          ? '@4xl:grid-cols-2'
          : '@4xl:grid-cols-[minmax(0,1.2fr)_minmax(300px,0.8fr)] @6xl:grid-cols-[minmax(0,1.28fr)_minmax(320px,0.72fr)]'
      "
    >
      <div class="min-w-0 space-y-6">
        <slot name="main" />
      </div>
      <div class="min-w-0 space-y-4">
        <slot name="aside" />
      </div>
    </div>
  </div>
</template>
