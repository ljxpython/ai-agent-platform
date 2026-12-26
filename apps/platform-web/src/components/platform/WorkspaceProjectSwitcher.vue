<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import BaseIcon from "@/components/base/BaseIcon.vue";
import { useTopbarDropdown } from "@/composables/useTopbarDropdown";
import { useWorkspaceProjectContext } from "@/composables/useWorkspaceProjectContext";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { activeProjectId, activeProjects, setActiveProjectId, workspaceStore } =
  useWorkspaceProjectContext();
const refreshing = ref(false);
const {
  close,
  dropdownPlacement,
  dropdownRef,
  dropdownStyle,
  isOpen,
  rootRef,
  toggle: toggleDropdown,
  triggerRef,
} = useTopbarDropdown({
  alignment: "end",
  fallbackWidth: 260,
  minWidth: 220,
});

const projectOptions = computed(() =>
  activeProjects.value.map((project) => ({
    value: project.id,
    label: project.name,
  })),
);

const currentProjectLabel = computed(
  () =>
    projectOptions.value.find(
      (project) => project.value === activeProjectId.value,
    )?.label || t("topbar.projectPlaceholder"),
);

async function ensureProjectOptions() {
  if (
    refreshing.value ||
    (workspaceStore.contextLoaded && !workspaceStore.error)
  ) {
    return;
  }

  refreshing.value = true;

  try {
    await workspaceStore.hydrateContext();
  } finally {
    refreshing.value = false;
  }
}

async function toggle() {
  await ensureProjectOptions();

  if (!projectOptions.value.length) {
    return;
  }

  toggleDropdown();
}

async function selectProject(projectId: string) {
  if (projectId === activeProjectId.value) {
    close();
    return;
  }

  try {
    if (typeof route.params.projectId === "string") {
      const section = route.path.match(
        /\/projects\/[^/]+\/(agents|chat|models|graphs|knowledge|scheduled-tasks|dear-agent|dear-agent-skills|dear-agent-artifacts|dear-agent-memory|members|usage|thread-governance|evaluation)/,
      )?.[1];
      await router.replace(
        `/workspace/projects/${encodeURIComponent(projectId)}${section ? `/${section}` : ""}`,
      );
    } else {
      await setActiveProjectId(projectId);
    }
  } catch {
    // The store exposes the loading error; keep the selector available to retry.
    return;
  }

  close();
}

withDefaults(
  defineProps<{
    compact?: boolean;
  }>(),
  {
    compact: false,
  },
);

onMounted(() => {
  if (projectOptions.value.length <= 1) {
    void ensureProjectOptions();
  }
});
</script>

<template>
  <div ref="rootRef" class="relative max-w-full shrink-0">
    <button
      ref="triggerRef"
      type="button"
      class="pw-topbar-action min-w-0 max-w-full justify-start gap-1.5 shrink-0"
      :class="[
        isOpen ? 'pw-topbar-action-active' : '',
        compact ? '!min-h-7 !h-7 !px-2 !gap-1 text-xs' : 'min-h-9 px-2.5',
      ]"
      :disabled="refreshing || !projectOptions.length"
      :aria-label="t('common.project')"
      @click="void toggle()"
    >
      <BaseIcon
        name="project"
        size="xs"
        class="shrink-0 text-gray-400 dark:text-dark-400"
      />
      <span
        class="truncate font-medium text-gray-800 dark:text-gray-100"
        :class="
          compact
            ? 'max-w-[96px] xl:max-w-[140px] 2xl:max-w-[200px] text-xs'
            : 'max-w-[min(128px,32vw)] text-sm sm:max-w-[180px] lg:max-w-[220px] xl:max-w-[280px]'
        "
        :title="currentProjectLabel"
      >
        {{ currentProjectLabel }}
      </span>
      <BaseIcon
        name="chevron-down"
        size="xs"
        class="shrink-0 text-gray-400 transition"
        :class="isOpen ? 'rotate-180' : ''"
      />
    </button>

    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="translate-y-1 opacity-0"
      enter-to-class="translate-y-0 opacity-100"
      leave-active-class="transition duration-120 ease-in"
      leave-from-class="translate-y-0 opacity-100"
      leave-to-class="translate-y-1 opacity-0"
    >
      <Teleport to="body">
        <div
          v-if="isOpen"
          ref="dropdownRef"
          class="pw-topbar-dropdown p-2"
          :class="dropdownPlacement === 'top' ? 'origin-bottom' : 'origin-top'"
          :style="dropdownStyle"
        >
          <div class="max-h-72 overflow-y-auto overscroll-contain">
            <button
              v-for="project in projectOptions"
              :key="project.value"
              type="button"
              class="pw-dropdown-item items-start justify-between gap-3"
              @click="selectProject(project.value)"
            >
              <span
                class="min-w-0 flex-1 break-words text-left font-medium leading-5"
                :title="project.label"
              >
                {{ project.label }}
              </span>
              <BaseIcon
                v-if="project.value === activeProjectId"
                name="check"
                size="sm"
                class="mt-0.5 shrink-0 text-primary-500"
              />
            </button>
          </div>
        </div>
      </Teleport>
    </Transition>
  </div>
</template>
