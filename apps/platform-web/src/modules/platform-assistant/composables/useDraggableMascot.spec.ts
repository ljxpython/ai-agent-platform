import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, nextTick, ref } from "vue";
import { clampMascotPosition, useDraggableMascot } from "./useDraggableMascot";

function dispatchPointer(
  target: EventTarget,
  type: string,
  init: {
    clientX?: number;
    clientY?: number;
    button?: number;
    pointerId?: number;
  },
) {
  const event = new Event(type, {
    bubbles: true,
    cancelable: true,
  }) as PointerEvent;
  Object.defineProperties(event, {
    clientX: { value: init.clientX ?? 0 },
    clientY: { value: init.clientY ?? 0 },
    button: { value: init.button ?? 0 },
    pointerId: { value: init.pointerId ?? 1 },
  });
  target.dispatchEvent(event);
}

describe("useDraggableMascot", () => {
  beforeEach(() => {
    window.localStorage.clear();
    Object.defineProperty(window, "innerWidth", {
      value: 1280,
      configurable: true,
    });
    Object.defineProperty(window, "innerHeight", {
      value: 800,
      configurable: true,
    });
  });

  function createHarness(initialImmersive = false) {
    const isImmersive = ref(initialImmersive);
    const onToggle = vi.fn();

    const Comp = defineComponent({
      setup() {
        const drag = useDraggableMascot(isImmersive);
        return {
          ...drag,
          onClick: () => drag.handleMascotClick(onToggle),
        };
      },
      template: `
        <button
          ref="mascotRef"
          type="button"
          :style="mascotStyle"
          @pointerdown="onPointerDown"
          @click="onClick"
        >
          mascot
        </button>
      `,
    });

    const wrapper = mount(Comp, { attachTo: document.body });
    const btn = wrapper.find("button").element as HTMLElement;
    vi.spyOn(btn, "getBoundingClientRect").mockReturnValue({
      left: 1200,
      top: 720,
      width: 56,
      height: 56,
      right: 1256,
      bottom: 776,
      x: 1200,
      y: 720,
      toJSON: () => ({}),
    });

    return { wrapper, btn, isImmersive, onToggle };
  }

  it("clamps coordinates inside viewport safe bounds", () => {
    expect(clampMascotPosition({ x: -50, y: 900 }, 56, 56, 1280, 800)).toEqual({
      x: 8,
      y: 736,
    });
    expect(clampMascotPosition({ x: 1500, y: -10 }, 56, 56, 1280, 800)).toEqual(
      {
        x: 1216,
        y: 8,
      },
    );
  });

  it("triggers click when pointer movement is below drag threshold", async () => {
    const { wrapper, btn, onToggle } = createHarness(false);

    dispatchPointer(btn, "pointerdown", { clientX: 1220, clientY: 740 });
    dispatchPointer(window, "pointermove", { clientX: 1222, clientY: 742 });
    dispatchPointer(window, "pointerup", { clientX: 1222, clientY: 742 });
    await wrapper.find("button").trigger("click");

    expect(onToggle).toHaveBeenCalledTimes(1);
    expect(wrapper.find("button").attributes("style")).toBeUndefined();
    wrapper.unmount();
  });

  it("drags mascot, persists position per mode, and suppresses accidental click", async () => {
    const { wrapper, btn, isImmersive, onToggle } = createHarness(false);

    dispatchPointer(btn, "pointerdown", { clientX: 1220, clientY: 740 });
    dispatchPointer(window, "pointermove", { clientX: 920, clientY: 540 });
    dispatchPointer(window, "pointerup", { clientX: 920, clientY: 540 });
    await nextTick();
    await wrapper.find("button").trigger("click");

    expect(onToggle).not.toHaveBeenCalled();
    expect(wrapper.find("button").attributes("style")).toContain("left: 900px");
    expect(wrapper.find("button").attributes("style")).toContain("top: 520px");

    // 切换到对话页时，未拖拽过应回退默认位置
    isImmersive.value = true;
    await nextTick();
    expect(wrapper.find("button").attributes("style")).toBeUndefined();

    // 切回普通页时恢复已记忆位置
    isImmersive.value = false;
    await nextTick();
    expect(wrapper.find("button").attributes("style")).toContain("left: 900px");
    expect(wrapper.find("button").attributes("style")).toContain("top: 520px");
    wrapper.unmount();
  });

  it("clamps stored position when viewport shrinks on resize", async () => {
    window.localStorage.setItem(
      "pw_assistant_mascot_pos_default",
      JSON.stringify({ x: 1200, y: 700 }),
    );
    const { wrapper } = createHarness(false);
    await nextTick();

    Object.defineProperty(window, "innerWidth", {
      value: 1024,
      configurable: true,
    });
    Object.defineProperty(window, "innerHeight", {
      value: 640,
      configurable: true,
    });
    window.dispatchEvent(new Event("resize"));
    await nextTick();

    expect(wrapper.find("button").attributes("style")).toContain("left: 960px");
    expect(wrapper.find("button").attributes("style")).toContain("top: 576px");
    wrapper.unmount();
  });
});
