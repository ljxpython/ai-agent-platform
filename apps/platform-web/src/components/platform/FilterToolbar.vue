<template>
  <div class="pw-filter-bar @container min-w-0 w-full">
    <div
      v-if="$slots.actions"
      class="flex flex-col gap-3 @3xl:flex-row @3xl:items-center @3xl:justify-between"
    >
      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-3">
        <slot />
      </div>
      <div class="flex shrink-0 flex-wrap items-center gap-2">
        <slot name="actions" />
      </div>
    </div>
    <slot v-else />
  </div>
</template>
