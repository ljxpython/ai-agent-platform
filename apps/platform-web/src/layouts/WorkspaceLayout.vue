<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { storeToRefs } from "pinia";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import MobileNavDrawer from "@/components/layout/MobileNavDrawer.vue";
import TopContextBar from "@/components/layout/TopContextBar.vue";
import { useUiStore } from "@/stores/ui";
import { useAuthStore } from "@/stores/auth";
import { useWorkspaceStore } from "@/stores/workspace";
import { useViewport } from "@/composables/useViewport";
import { resolveRouteAccess } from "@/services/auth/route-access";
import { accessDeniedDetail } from "@/services/auth/access-events";
import StateBanner from "@/components/platform/StateBanner.vue";
import ChatSessionPool from "@/modules/chat/components/ChatSessionPool.vue";
import {
  createChatSessionPool,
  provideChatSessionPool,
} from "@/modules/chat/composables/useChatSessionPool";
import { useChatSessionStore } from "@/modules/chat/stores/useChatSessionStore";
import {
  PlatformAssistantDrawer,
  useDraggableMascot,
  usePlatformAssistantStore,
} from "@/modules/platform-assistant";

const route = useRoute();
const uiStore = useUiStore();
const authStore = useAuthStore();
const workspaceStore = useWorkspaceStore();
const platformAssistantStore = usePlatformAssistantStore();
const { isCompactDesktop } = useViewport();

// 紧凑笔记本（1024px~1365px，如 1280×800）未显式设置偏好时默认收起侧边栏，抢回 184px 主工作区
watch(
  isCompactDesktop,
  (compact) => {
    if (!uiStore.sidebarHasExplicitPreference) {
      uiStore.setSidebarCollapsed(compact, { persist: false });
    }
  },
  { immediate: true },
);
const chatSessionPool = createChatSessionPool();
const chatSessionStore = useChatSessionStore();
provideChatSessionPool(chatSessionPool);
watch(
  () =>
    `${authStore.user?.id ?? ""}:${authStore.sessionEpoch}:${String(route.params.projectId ?? "")}`,
  (next, previous) => {
    if (previous && next !== previous) {
      chatSessionPool.clearScope();
      chatSessionStore.clearAll();
    }
  },
);

function handleToggleAssistant() {
  const currentPid =
    (typeof route.params.projectId === "string"
      ? route.params.projectId
      : "") ||
    workspaceStore.currentProjectId ||
    undefined;
  if (platformAssistantStore.isOpen) {
    platformAssistantStore.close();
  } else {
    platformAssistantStore.open(
      currentPid ? { projectId: currentPid } : undefined,
    );
  }
}

watch(
  () => route.params.projectId,
  (projectId) => {
    if (
      typeof workspaceStore.setProjectId === "function" &&
      typeof projectId === "string" &&
      projectId &&
      projectId !== workspaceStore.currentProjectId
    ) {
      void workspaceStore.setProjectId(projectId).catch(() => {
        /* Store 提供可重试状态。 */
      });
    }
  },
  { immediate: true },
);

let accessRefreshTimer: number | undefined;
const refreshingAccess = ref(false);

const routeAccess = computed(() =>
  resolveRouteAccess(route, authStore.user, workspaceStore),
);
const routeAccessAllowed = computed(() => routeAccess.value === "allowed");
const accessTitle = computed(
  () =>
    ({
      allowed: "",
      loading: "正在确认访问权限",
      unavailable: "暂时无法确认访问权限",
      denied: "当前页面权限已失效",
    })[routeAccess.value],
);

watch(
  () => workspaceStore.accessStatus,
  (status) => {
    if (status === "denied") {
      chatSessionPool.clearScope();
      chatSessionStore.clearAll();
    }
  },
);

watch(routeAccessAllowed, (allowed) => {
  if (!allowed && !authStore.isAuthenticated) {
    chatSessionPool.clearScope();
    chatSessionStore.clearAll();
  }
});

let lastRefresh = 0;
let pendingRefresh: ReturnType<typeof setTimeout> | undefined;
async function refreshAccess(force = false) {
  if (document.visibilityState !== "visible" || refreshingAccess.value) return;
  if (!force && lastRefresh && Date.now() - lastRefresh < 10_000) {
    pendingRefresh ??= setTimeout(
      () => {
        pendingRefresh = undefined;
        void refreshAccess();
      },
      10_000 - (Date.now() - lastRefresh),
    );
    return;
  }
  clearTimeout(pendingRefresh);
  pendingRefresh = undefined;
  lastRefresh = Date.now();
  refreshingAccess.value = true;
  try {
    await Promise.allSettled([
      authStore.fetchCurrentUser(),
      workspaceStore.refreshCurrentProjectAccess(),
    ]);
  } catch {
    // 静默吸收后台刷新错误，绝不中断前台交互
  } finally {
    refreshingAccess.value = false;
  }
}

function handleVisibilityChange() {
  void refreshAccess();
}

function handleFocus() {
  void refreshAccess();
}

function handleAccessDenied(event: Event) {
  const detail = accessDeniedDetail(event);
  if (
    detail?.scope === "platform" ||
    (detail?.scope === "project" &&
      detail.projectId === workspaceStore.currentProjectId)
  ) {
    void refreshAccess(true);
  }
}

onMounted(() => {
  accessRefreshTimer = window.setInterval(() => {
    void refreshAccess();
  }, 60_000);
  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", handleFocus);
  window.addEventListener("platform-access-denied", handleAccessDenied);
});
onUnmounted(() => {
  chatSessionPool.clearScope();
  chatSessionStore.clearAll();
  window.clearInterval(accessRefreshTimer);
  clearTimeout(pendingRefresh);
  document.removeEventListener("visibilitychange", handleVisibilityChange);
  window.removeEventListener("focus", handleFocus);
  window.removeEventListener("platform-access-denied", handleAccessDenied);
});
const { sidebarCollapsed } = storeToRefs(uiStore);

const isImmersive = computed(
  () => route.name === "workspace-chat" || Boolean(route.meta?.immersive),
);

const {
  mascotRef,
  position: mascotPosition,
  isDragging: isMascotDragging,
  mascotStyle,
  onPointerDown: onMascotPointerDown,
  handleMascotClick,
} = useDraggableMascot(isImmersive);
</script>

<template>
  <div
    class="fixed inset-0 flex overflow-hidden bg-gray-50 text-gray-900 dark:bg-dark-950 dark:text-white"
  >
    <div class="pointer-events-none fixed inset-0 bg-mesh-gradient" />

    <AppSidebar />

    <div
      class="relative flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden transition-[margin-left] duration-300"
      :class="sidebarCollapsed ? 'lg:ml-[72px]' : 'lg:ml-64'"
    >
      <TopContextBar
        v-if="!isImmersive"
        class="shrink-0"
        @open-assistant="handleToggleAssistant"
      />
      <main
        class="flex min-h-0 flex-1 flex-col overflow-hidden"
        :class="isImmersive ? 'p-0 m-0' : 'pw-workspace-main'"
      >
        <ChatSessionPool :pool="chatSessionPool" />
        <div
          class="pw-content-container flex min-h-0 w-full flex-1 flex-col [scrollbar-gutter:stable]"
          :class="
            isImmersive
              ? 'overflow-hidden'
              : 'overflow-y-auto overscroll-y-contain'
          "
        >
          <div
            class="flex w-full flex-col"
            :class="
              isImmersive ? 'min-h-0 flex-1 overflow-hidden' : 'flex-1 pb-24'
            "
          >
            <div
              v-if="
                routeAccessAllowed &&
                workspaceStore.currentProjectAccess &&
                workspaceStore.accessStatus === 'unavailable'
              "
              role="status"
              class="flex shrink-0 items-center justify-between gap-3 px-4 py-2 text-sm text-amber-800 dark:text-amber-200"
            >
              <span>权限同步暂时不可用，已保留当前页面。</span>
              <button
                class="pw-btn pw-btn-secondary"
                :disabled="refreshingAccess"
                @click="refreshAccess(true)"
              >
                重试
              </button>
            </div>
            <router-view v-if="routeAccessAllowed" v-slot="{ Component }">
              <keep-alive :include="['ChatPage', 'DearAgentPage']">
                <component
                  :is="Component"
                  :key="
                    route.name === 'workspace-chat' ||
                    route.name === 'workspace-dear-agent'
                      ? `${String(route.name)}:${authStore.sessionEpoch}:${String(route.params.projectId ?? '')}`
                      : `${String(route.name ?? route.path)}:${authStore.sessionEpoch}:${route.fullPath}`
                  "
                />
              </keep-alive>
            </router-view>
            <section v-else class="p-6 space-y-4">
              <StateBanner
                :title="accessTitle"
                :description="
                  routeAccess === 'denied'
                    ? '请切换到有权限的项目，或联系项目管理员申请访问。正在进行的任务不会因页面关闭而自动停止。'
                    : '连接暂时不可用，请稍后重试。正在进行的任务不会因此自动停止。'
                "
                variant="warning"
              />
              <button
                v-if="routeAccess !== 'denied'"
                class="pw-btn pw-btn-secondary"
                :disabled="refreshingAccess || workspaceStore.accessLoading"
                @click="refreshAccess(true)"
              >
                重新连接
              </button>
              <RouterLink
                class="pw-btn pw-btn-secondary"
                to="/workspace/overview"
              >
                返回总览 / 切换项目
              </RouterLink>
            </section>
          </div>
        </div>
      </main>
    </div>

    <!-- 全局平台助手唤起浮动入口：桌面端默认停靠（对话页右侧居中，其他页右下角）且支持拖拽避让，手机端由顶栏与导航抽屉触发 -->
    <button
      ref="mascotRef"
      type="button"
      class="fixed z-40 hidden lg:block p-0 bg-transparent border-0 outline-none ring-0 touch-none select-none group focus:outline-none focus:ring-0"
      :class="[
        isMascotDragging
          ? 'cursor-grabbing opacity-95'
          : 'cursor-grab transition-all duration-300 hover:scale-110 active:scale-95',
        mascotPosition
          ? ''
          : isImmersive
            ? 'right-2 top-1/2 -translate-y-1/2 opacity-85 hover:opacity-100 hover:-translate-x-0.5'
            : 'bottom-4 right-4 hover:-translate-y-1',
      ]"
      :style="mascotStyle"
      title="点击唤起平台助手，按住可拖动位置"
      data-testid="platform-assistant-toggle-btn"
      @pointerdown="onMascotPointerDown"
      @click="handleMascotClick(handleToggleAssistant)"
    >
      <div class="relative" :class="isImmersive ? 'w-11 h-11' : 'w-14 h-14'">
        <!-- 纯小人透明底动图立绘 -->
        <img
          src="/assistant-mascot.gif"
          alt="平台助手"
          draggable="false"
          class="w-full h-full object-contain filter drop-shadow-[0_8px_16px_rgba(56,189,248,0.4)] dark:drop-shadow-[0_8px_20px_rgba(14,165,233,0.5)] pointer-events-none"
        />
        <!-- 极简微弱在线呼吸小绿点 -->
        <span
          class="absolute bottom-1 right-2 w-2.5 h-2.5 rounded-full bg-emerald-400 ring-2 ring-white dark:ring-dark-900 shadow-xs animate-pulse"
        />
      </div>
    </button>

    <!-- 移动端左侧滑出导航抽屉（常规页与沉浸式页共用） -->
    <MobileNavDrawer @open-assistant="handleToggleAssistant" />

    <!-- 全局平台助手滑出抽屉 -->
    <PlatformAssistantDrawer />
  </div>
</template>
