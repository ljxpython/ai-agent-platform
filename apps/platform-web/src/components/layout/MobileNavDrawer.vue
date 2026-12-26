<script setup lang="ts">
import { onMounted, onUnmounted, watch } from "vue";
import { useRoute } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseIcon from "@/components/base/BaseIcon.vue";
import BrandMark from "@/components/layout/BrandMark.vue";
import LocaleSwitcher from "@/components/layout/LocaleSwitcher.vue";
import { appMeta } from "@/config/app-meta";
import { useNavigation } from "@/composables/useNavigation";
import { useThemeStore } from "@/stores/theme";
import { useUiStore } from "@/stores/ui";

const route = useRoute();
const { t } = useI18n();
const uiStore = useUiStore();
const themeStore = useThemeStore();
const groups = useNavigation();

const emit = defineEmits<{
  openAssistant: [];
}>();

function openAssistant() {
  close();
  emit("openAssistant");
}

function isActive(path: string, exact = false): boolean {
  if (exact) return route.path === path;
  return route.path === path || route.path.startsWith(`${path}/`);
}

function close() {
  uiStore.setMobileNavOpen(false);
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && uiStore.mobileNavOpen) {
    close();
  }
}

watch(
  () => route.fullPath,
  () => {
    close();
  },
);

onMounted(() => {
  document.addEventListener("keydown", handleKeydown);
});

onUnmounted(() => {
  document.removeEventListener("keydown", handleKeydown);
});
</script>

<template>
  <Teleport to="body">
    <div
      v-if="uiStore.mobileNavOpen"
      class="fixed inset-0 z-[95] lg:hidden"
      role="dialog"
      aria-modal="true"
      aria-label="移动端导航"
    >
      <div class="absolute inset-0 bg-slate-950/45" @click="close" />
      <aside
        class="pw-safe-top pw-safe-bottom relative z-10 flex h-full w-72 max-w-[84vw] flex-col border-r border-gray-200 !bg-white shadow-2xl dark:border-dark-800 dark:!bg-dark-950"
      >
        <div
          class="flex h-16 shrink-0 items-center justify-between border-b border-gray-100 px-4 dark:border-dark-800"
        >
          <div class="flex min-w-0 items-center gap-2.5">
            <div
              class="flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-xl shadow-glow"
            >
              <BrandMark alt="Agent Platform mark" class="scale-[1.08]" />
            </div>
            <div class="min-w-0">
              <div
                class="truncate text-[15px] font-semibold text-gray-900 dark:text-white"
              >
                {{ appMeta.name }}
              </div>
              <div
                class="text-[10px] font-semibold uppercase tracking-[0.12em] text-gray-400 dark:text-dark-500"
              >
                {{ appMeta.versionLabel }}
              </div>
            </div>
          </div>
          <button
            type="button"
            class="rounded-xl p-2 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-dark-800 dark:hover:text-dark-200"
            aria-label="关闭导航"
            @click="close"
          >
            <BaseIcon name="x" size="sm" />
          </button>
        </div>

        <nav class="flex-1 overflow-y-auto px-3 py-4">
          <section v-for="group in groups" :key="group.id" class="mb-5">
            <h2 class="pw-sidebar-section-title mb-2 px-3">
              {{ group.label }}
            </h2>
            <div class="space-y-1">
              <router-link
                v-for="item in group.items"
                :key="item.to"
                :to="item.to"
                class="pw-sidebar-link"
                :class="
                  isActive(item.to, item.exact) ? 'pw-sidebar-link-active' : ''
                "
                @click="close"
              >
                <BaseIcon
                  :name="item.icon as never"
                  size="md"
                  class="shrink-0"
                />
                <span class="truncate">{{ item.label }}</span>
              </router-link>
            </div>
          </section>
        </nav>

        <div
          class="flex shrink-0 flex-col gap-1 border-t border-gray-100 px-3 py-2.5 dark:border-dark-800"
        >
          <button
            type="button"
            class="pw-sidebar-link w-full justify-start"
            @click="openAssistant"
          >
            <BaseIcon name="sparkle" size="md" class="shrink-0 text-sky-500" />
            <span>平台助手</span>
          </button>
          <div class="flex items-center justify-between gap-2">
            <button
              type="button"
              class="pw-sidebar-link flex-1 justify-start"
              @click="themeStore.toggleMode()"
            >
              <BaseIcon
                :name="themeStore.mode === 'dark' ? 'sun' : 'moon'"
                size="md"
                class="shrink-0"
                :class="themeStore.mode === 'dark' ? 'text-amber-500' : ''"
              />
              <span>
                {{
                  themeStore.mode === "dark"
                    ? t("common.lightMode")
                    : t("common.darkMode")
                }}
              </span>
            </button>
            <LocaleSwitcher />
          </div>
        </div>
      </aside>
    </div>
  </Teleport>
</template>
