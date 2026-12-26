import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import FilterToolbar from "./FilterToolbar.vue";

describe("FilterToolbar", () => {
  it("renders default slot directly inside container-query filter bar for legacy grid pages", () => {
    const wrapper = mount(FilterToolbar, {
      slots: {
        default: '<div data-testid="legacy-grid" class="grid">filters</div>',
      },
    });

    const root = wrapper.find(".pw-filter-bar");
    expect(root.exists()).toBe(true);
    expect(root.classes()).toContain("@container");
    expect(root.classes()).toContain("min-w-0");
    expect(wrapper.find('[data-testid="legacy-grid"]').exists()).toBe(true);
    // 未提供 #actions 插槽时不额外包一层 flex 容器，确保现有 grid 布局 100% 兼容
    expect(wrapper.find(".\\@3xl\\:flex-row").exists()).toBe(false);
  });

  it("wraps filter controls and actions responsively when #actions slot is provided", () => {
    const wrapper = mount(FilterToolbar, {
      slots: {
        default: '<input data-testid="search-input" />',
        actions: '<button data-testid="apply-btn" type="button">筛选</button>',
      },
    });

    const layout = wrapper.find(".\\@3xl\\:flex-row");
    expect(layout.exists()).toBe(true);
    expect(layout.classes()).toContain("flex-col");

    const filterArea = wrapper.find('[data-testid="search-input"]').element
      .parentElement;
    expect(filterArea?.className).toContain("min-w-0");
    expect(filterArea?.className).toContain("flex-wrap");

    const actionsArea = wrapper.find('[data-testid="apply-btn"]').element
      .parentElement;
    expect(actionsArea?.className).toContain("flex-wrap");
  });
});
