import { defineComponent, ref } from "vue";
import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

const queries = new Map<string, ReturnType<typeof ref<boolean>>>();

vi.mock("@vueuse/core", () => ({
  useMediaQuery: (query: string) => {
    let state = queries.get(query);
    if (!state) {
      state = ref(false);
      queries.set(query, state);
    }
    return state;
  },
}));

import { useViewport } from "./useViewport";

function setWidth(width: number) {
  const match = (q: string) => {
    const m = q.match(/min-width:\s*(\d+)px/);
    return m ? width >= Number(m[1]) : false;
  };
  for (const [q, state] of queries.entries()) {
    state.value = match(q);
  }
}

describe("useViewport", () => {
  beforeEach(() => {
    queries.clear();
  });

  it("classifies mobile, tablet, compact-desktop, desktop, and wide tiers", () => {
    let api!: ReturnType<typeof useViewport>;
    mount(
      defineComponent({
        setup() {
          api = useViewport();
          return () => null;
        },
      }),
    );

    setWidth(390);
    expect(api.tier.value).toBe("mobile");
    expect(api.isMobile.value).toBe(true);
    expect(api.isPhone.value).toBe(true);
    expect(api.isCompactDesktop.value).toBe(false);

    setWidth(820);
    expect(api.tier.value).toBe("tablet");
    expect(api.isMobile.value).toBe(true);
    expect(api.isPhone.value).toBe(false);

    setWidth(1280);
    expect(api.tier.value).toBe("compact-desktop");
    expect(api.isMobile.value).toBe(false);
    expect(api.isCompactDesktop.value).toBe(true);
    expect(api.isWide.value).toBe(false);

    setWidth(1440);
    expect(api.tier.value).toBe("desktop");
    expect(api.isCompactDesktop.value).toBe(false);
    expect(api.isWide.value).toBe(false);

    setWidth(1920);
    expect(api.tier.value).toBe("wide");
    expect(api.isWide.value).toBe(true);
  });
});
