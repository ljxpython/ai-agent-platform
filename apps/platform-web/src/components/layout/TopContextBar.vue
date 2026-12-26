<script setup lang="ts">
import { computed, watch } from "vue";
import { useRoute } from "vue-router";
import { useI18n } from "vue-i18n";
import AnnouncementCenter from "@/components/layout/AnnouncementCenter.vue";
import RunNotificationCenter from "@/components/layout/RunNotificationCenter.vue";
import NotificationCenterDropdown from "@/modules/notifications/components/NotificationCenterDropdown.vue";
import LocaleSwitcher from "@/components/layout/LocaleSwitcher.vue";
import UserMenu from "@/components/layout/UserMenu.vue";
import WorkspaceProjectSwitcher from "@/components/platform/WorkspaceProjectSwitcher.vue";
import { useUiStore } from "@/stores/ui";

const uiStore = useUiStore();
const route = useRoute();
watch(
  () => route.fullPath,
  () => {
    uiStore.setMobileNavOpen(false);
  },
);
const { t } = useI18n();

const routeTitle = computed(() => String(route.meta.title || t("brand.title")));
const routeEyebrow = computed(() =>
  String(route.meta.eyebrow || t("common.workspace")),
);
</script>

<template>
  <header class="pw-topbar pw-safe-top">
    <div
      class="flex h-full items-center justify-between gap-2 px-3 sm:gap-4 sm:px-4 md:px-6"
    >
      <div class="flex min-w-0 shrink-0 items-center gap-2 sm:gap-3 md:flex-1">
        <button
          type="button"
          class="pw-topbar-action shrink-0 lg:hidden"
          aria-label="打开导航"
          @click="uiStore.setMobileNavOpen(true)"
        >
          ☰
        </button>
        <div class="hidden min-w-0 md:block">
          <div
            class="text-[10px] font-semibold uppercase tracking-[0.12em] text-gray-400 dark:text-dark-500"
          >
            {{ routeEyebrow }}
          </div>
          <div
            class="mt-0.5 truncate text-[17px] font-semibold tracking-[-0.01em] text-gray-900 dark:text-white md:text-lg"
          >
            {{ routeTitle }}
          </div>
        </div>
      </div>

      <div
        class="flex min-w-0 flex-1 items-center justify-end gap-1 sm:gap-1.5 md:flex-none md:gap-2"
      >
        <div class="min-w-0 flex-1 flex justify-end sm:flex-none">
          <WorkspaceProjectSwitcher />
        </div>
        <LocaleSwitcher class="hidden sm:flex shrink-0" />
        <NotificationCenterDropdown class="shrink-0" />
        <RunNotificationCenter class="hidden sm:flex shrink-0" />
        <AnnouncementCenter class="hidden sm:flex shrink-0" />
        <UserMenu class="shrink-0" />
      </div>
    </div>
  </header>
</template>
