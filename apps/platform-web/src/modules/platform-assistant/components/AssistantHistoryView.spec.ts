import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AssistantHistoryView from "./AssistantHistoryView.vue";
import { usePlatformAssistantStore } from "../stores/usePlatformAssistantStore";

const mockClient = vi.hoisted(() => ({
  threads: {
    search: vi.fn(),
    delete: vi.fn(),
  },
}));

vi.mock("../services/client", () => ({
  bootstrapAssistant: vi.fn(),
  getAssistantCapabilities: vi.fn(),
  createAssistantScopedClient: () => mockClient,
}));

describe("AssistantHistoryView 删除历史会话", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  it("支持二次确认删除历史会话，并在删除当前激活会话时清空 activeThreadId", async () => {
    const store = usePlatformAssistantStore();
    store.bootstrapConfig = {
      project_id: "proj-assist-1",
      model_id: "m1",
      personal_project: true,
    } as never;
    store.activeThreadId = "th-a1";

    mockClient.threads.search.mockResolvedValue([
      {
        thread_id: "th-a1",
        metadata: { title: "第一条平台助手对话" },
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
      {
        thread_id: "th-a2",
        metadata: { title: "第二条平台助手对话" },
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
    ]);
    mockClient.threads.delete.mockResolvedValue({});

    const wrapper = mount(AssistantHistoryView, {
      global: {
        stubs: {
          BaseButton: {
            props: ["disabled", "variant", "size"],
            template:
              '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
          BaseIcon: true,
        },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain("第一条平台助手对话");
    expect(wrapper.text()).toContain("第二条平台助手对话");

    await wrapper
      .find('[data-testid="assistant-history-delete-btn"]')
      .trigger("click");
    await wrapper
      .find('[data-testid="assistant-history-delete-confirm"]')
      .trigger("click");
    await flushPromises();

    expect(mockClient.threads.delete).toHaveBeenCalledWith("th-a1");
    expect(wrapper.text()).not.toContain("第一条平台助手对话");
    expect(wrapper.text()).toContain("第二条平台助手对话");
    expect(store.activeThreadId).toBeNull();
  });
});
