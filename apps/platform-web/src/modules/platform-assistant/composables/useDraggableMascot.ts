import {
  computed,
  onMounted,
  onUnmounted,
  ref,
  watch,
  type CSSProperties,
  type Ref,
} from "vue";

export interface MascotPosition {
  x: number;
  y: number;
}

const STORAGE_KEY_DEFAULT = "pw_assistant_mascot_pos_default";
const STORAGE_KEY_IMMERSIVE = "pw_assistant_mascot_pos_immersive";
const DRAG_THRESHOLD_PX = 6;
const VIEWPORT_PADDING_PX = 8;
const FALLBACK_SIZE_PX = 56;

function storageKeyFor(immersive: boolean): string {
  return immersive ? STORAGE_KEY_IMMERSIVE : STORAGE_KEY_DEFAULT;
}

function getElementSize(el: HTMLElement | null): {
  width: number;
  height: number;
} {
  if (!el) {
    return { width: FALLBACK_SIZE_PX, height: FALLBACK_SIZE_PX };
  }
  const rect = el.getBoundingClientRect();
  return {
    width: rect.width > 0 ? rect.width : FALLBACK_SIZE_PX,
    height: rect.height > 0 ? rect.height : FALLBACK_SIZE_PX,
  };
}

export function clampMascotPosition(
  pos: MascotPosition,
  width: number,
  height: number,
  viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1280,
  viewportHeight = typeof window !== "undefined" ? window.innerHeight : 800,
): MascotPosition {
  const maxX = Math.max(
    VIEWPORT_PADDING_PX,
    viewportWidth - width - VIEWPORT_PADDING_PX,
  );
  const maxY = Math.max(
    VIEWPORT_PADDING_PX,
    viewportHeight - height - VIEWPORT_PADDING_PX,
  );
  return {
    x: Math.min(Math.max(VIEWPORT_PADDING_PX, Math.round(pos.x)), maxX),
    y: Math.min(Math.max(VIEWPORT_PADDING_PX, Math.round(pos.y)), maxY),
  };
}

function loadStoredPosition(
  immersive: boolean,
  el: HTMLElement | null,
): MascotPosition | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(storageKeyFor(immersive));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<MascotPosition> | null;
    if (
      !parsed ||
      typeof parsed.x !== "number" ||
      typeof parsed.y !== "number" ||
      !Number.isFinite(parsed.x) ||
      !Number.isFinite(parsed.y)
    ) {
      return null;
    }
    const { width, height } = getElementSize(el);
    return clampMascotPosition(
      { x: parsed.x, y: parsed.y },
      width,
      height,
      window.innerWidth,
      window.innerHeight,
    );
  } catch {
    return null;
  }
}

function saveStoredPosition(immersive: boolean, pos: MascotPosition): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(storageKeyFor(immersive), JSON.stringify(pos));
  } catch {
    // 忽略隐私模式或配额异常
  }
}

/**
 * 桌面端平台助手悬浮入口拖拽控制器：
 * - 对话页（immersive）与普通页（default）分别记忆坐标，未拖拽时回退到各自默认停靠位
 * - 使用 Pointer Events 区分轻点打开（位移 < 6px）与拖拽移动（位移 >= 6px），避免松手误触抽屉
 * - 拖拽与窗口缩放时始终夹回视口安全区内，防止小人飞出屏幕
 */
export function useDraggableMascot(isImmersive: Ref<boolean>) {
  const mascotRef = ref<HTMLElement | null>(null);
  const position = ref<MascotPosition | null>(null);
  const isDragging = ref(false);

  let suppressNextClick = false;
  let suppressTimer: number | undefined;
  let activePointerId: number | null = null;
  let startX = 0;
  let startY = 0;
  let originX = 0;
  let originY = 0;
  let elementWidth = FALLBACK_SIZE_PX;
  let elementHeight = FALLBACK_SIZE_PX;
  let moved = false;

  const mascotStyle = computed<CSSProperties | undefined>(() => {
    if (!position.value) return undefined;
    return {
      left: `${position.value.x}px`,
      top: `${position.value.y}px`,
    };
  });

  function clearSuppressFlagSoon() {
    if (typeof window === "undefined") return;
    if (suppressTimer !== undefined) {
      window.clearTimeout(suppressTimer);
    }
    suppressTimer = window.setTimeout(() => {
      suppressNextClick = false;
      suppressTimer = undefined;
    }, 0);
  }

  function handlePointerMove(event: PointerEvent) {
    if (activePointerId !== event.pointerId) return;
    const dx = event.clientX - startX;
    const dy = event.clientY - startY;
    if (!moved && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) {
      return;
    }
    moved = true;
    isDragging.value = true;
    position.value = clampMascotPosition(
      { x: originX + dx, y: originY + dy },
      elementWidth,
      elementHeight,
    );
  }

  function detachDragListeners() {
    if (typeof window === "undefined") return;
    window.removeEventListener("pointermove", handlePointerMove);
    window.removeEventListener("pointerup", handlePointerUp);
    window.removeEventListener("pointercancel", handlePointerUp);
  }

  function handlePointerUp(event: PointerEvent) {
    if (activePointerId !== event.pointerId) return;
    const target = mascotRef.value;
    if (target && typeof target.releasePointerCapture === "function") {
      try {
        if (target.hasPointerCapture?.(event.pointerId)) {
          target.releasePointerCapture(event.pointerId);
        }
      } catch {
        // 忽略已释放指针异常
      }
    }
    detachDragListeners();
    activePointerId = null;

    if (moved && position.value) {
      saveStoredPosition(isImmersive.value, position.value);
      suppressNextClick = true;
      clearSuppressFlagSoon();
    }
    isDragging.value = false;
    moved = false;
  }

  function onPointerDown(event: PointerEvent) {
    if (event.button !== 0) return;
    const target =
      mascotRef.value ?? (event.currentTarget as HTMLElement | null);
    if (!target) return;

    const rect = target.getBoundingClientRect();
    activePointerId = event.pointerId;
    startX = event.clientX;
    startY = event.clientY;
    originX = position.value ? position.value.x : rect.left;
    originY = position.value ? position.value.y : rect.top;
    elementWidth = rect.width > 0 ? rect.width : FALLBACK_SIZE_PX;
    elementHeight = rect.height > 0 ? rect.height : FALLBACK_SIZE_PX;
    moved = false;

    if (typeof target.setPointerCapture === "function") {
      try {
        target.setPointerCapture(event.pointerId);
      } catch {
        // 忽略非活动指针捕获异常
      }
    }
    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerUp);
  }

  function handleMascotClick(onToggle: () => void) {
    if (suppressNextClick) {
      suppressNextClick = false;
      if (suppressTimer !== undefined) {
        window.clearTimeout(suppressTimer);
        suppressTimer = undefined;
      }
      return;
    }
    onToggle();
  }

  function handleResize() {
    if (!position.value) return;
    const { width, height } = getElementSize(mascotRef.value);
    position.value = clampMascotPosition(
      position.value,
      width,
      height,
      window.innerWidth,
      window.innerHeight,
    );
  }

  watch(
    isImmersive,
    (immersive) => {
      position.value = loadStoredPosition(immersive, mascotRef.value);
    },
    { immediate: true },
  );

  onMounted(() => {
    window.addEventListener("resize", handleResize);
    // 挂载后再按真实元素尺寸修正一次边界，防止不同尺寸（44px / 56px）贴边偏差
    if (position.value) {
      handleResize();
    }
  });

  onUnmounted(() => {
    detachDragListeners();
    window.removeEventListener("resize", handleResize);
    if (suppressTimer !== undefined) {
      window.clearTimeout(suppressTimer);
      suppressTimer = undefined;
    }
  });

  return {
    mascotRef,
    position,
    isDragging,
    mascotStyle,
    onPointerDown,
    handleMascotClick,
  };
}
