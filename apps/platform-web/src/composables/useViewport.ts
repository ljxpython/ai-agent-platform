import { computed } from "vue";
import { useMediaQuery } from "@vueuse/core";

export type ViewportTier =
  | "mobile"
  | "tablet"
  | "compact-desktop"
  | "desktop"
  | "wide";

/**
 * 统一视口分档入口（复用 @vueuse/core，业务组件禁止散装绑定 resize）。
 * - mobile:          < 768px
 * - tablet:          768px ~ 1023px
 * - compact-desktop: 1024px ~ 1365px（覆盖 1280×800 Retina 2x 笔记本）
 * - desktop:         1366px ~ 1919px（覆盖 1440×900 / 1512×982 Mac 主流）
 * - wide:            >= 1920px（外接大屏）
 */
export function useViewport() {
  const isTabletUp = useMediaQuery("(min-width: 768px)");
  const isDesktopShell = useMediaQuery("(min-width: 1024px)");
  const isStandardDesktopUp = useMediaQuery("(min-width: 1366px)");
  const isWide = useMediaQuery("(min-width: 1920px)");

  const isMobile = computed(() => !isDesktopShell.value);
  const isPhone = computed(() => !isTabletUp.value);
  const isCompactDesktop = computed(
    () => isDesktopShell.value && !isStandardDesktopUp.value,
  );

  const tier = computed<ViewportTier>(() => {
    if (!isTabletUp.value) return "mobile";
    if (!isDesktopShell.value) return "tablet";
    if (!isStandardDesktopUp.value) return "compact-desktop";
    if (isWide.value) return "wide";
    return "desktop";
  });

  return {
    tier,
    isPhone,
    isMobile,
    isCompactDesktop,
    isWide,
  };
}
