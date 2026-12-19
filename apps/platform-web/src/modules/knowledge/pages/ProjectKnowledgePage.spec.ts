import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";
import ProjectKnowledgePage from "./ProjectKnowledgePage.vue";
import * as knowledgeService from "@/services/knowledge/knowledge.service";

const activeProjectIdRef = ref<string>("proj-empty-1");
const activeProjectRef = ref<{ id: string; name: string } | null>({
  id: "proj-empty-1",
  name: "测试项目",
});

vi.mock("@/composables/useWorkspaceProjectContext", () => ({
  useWorkspaceProjectContext: () => ({
    activeProjectId: activeProjectIdRef,
    activeProject: activeProjectRef,
  }),
}));

vi.mock("@/composables/useAuthorization", () => ({
  useAuthorization: () => ({
    currentProjectCan: () => true,
  }),
}));

vi.mock("@/stores/ui", () => ({
  useUiStore: () => ({
    pushToast: vi.fn(),
  }),
}));

vi.mock("@/services/knowledge/knowledge.service", () => ({
  getKnowledgeCapabilities: vi.fn(),
  listKnowledgeDocuments: vi.fn(),
  listKnowledgeJobs: vi.fn(),
}));

describe("ProjectKnowledgePage.vue", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    activeProjectIdRef.value = "proj-empty-1";
    activeProjectRef.value = { id: "proj-empty-1", name: "空项目" };
  });

  it("blocks iframe mount when no project is selected", async () => {
    activeProjectIdRef.value = "";
    activeProjectRef.value = null;

    const wrapper = mount(ProjectKnowledgePage, {
      global: { stubs: { KnowledgePlaygroundDrawer: true, BaseDialog: true } },
    });
    await flushPromises();

    expect(wrapper.find("iframe").exists()).toBe(false);
    expect(wrapper.text()).toContain("请先选择项目");
    expect(knowledgeService.listKnowledgeDocuments).not.toHaveBeenCalled();
    expect(
      wrapper
        .get('[data-testid="btn-open-graph-console"]')
        .attributes("disabled"),
    ).toBeDefined();
  });

  it("blocks iframe mount on empty project (totalDocs=0 and totalJobs=0) across all tabs", async () => {
    vi.mocked(knowledgeService.getKnowledgeCapabilities).mockResolvedValue({
      version: 1,
      read_enabled: true,
      upload_enabled: true,
      supported_mime_types: ["text/markdown"],
      max_file_bytes: 20971520,
      disabled_reason: null,
    });
    vi.mocked(knowledgeService.listKnowledgeDocuments).mockResolvedValue({
      items: [],
      total: 0,
    });
    vi.mocked(knowledgeService.listKnowledgeJobs).mockResolvedValue({
      items: [],
      total: 0,
    });

    const wrapper = mount(ProjectKnowledgePage, {
      global: { stubs: { KnowledgePlaygroundDrawer: true, BaseDialog: true } },
    });
    await flushPromises();

    expect(wrapper.find("iframe").exists()).toBe(false);
    expect(wrapper.text()).toContain("当前项目尚未建立知识库");
    expect(
      wrapper
        .get('[data-testid="btn-open-graph-console"]')
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      wrapper
        .get('[data-testid="btn-fullscreen-console"]')
        .attributes("disabled"),
    ).toBeDefined();

    await wrapper.get('[data-testid="tab-section-graph"]').trigger("click");
    expect(wrapper.find("iframe").exists()).toBe(false);

    await wrapper.get('[data-testid="tab-section-qa"]').trigger("click");
    expect(wrapper.find("iframe").exists()).toBe(false);
  });

  it("blocks iframe mount when knowledge reading is disabled", async () => {
    vi.mocked(knowledgeService.getKnowledgeCapabilities).mockResolvedValue({
      version: 1,
      read_enabled: false,
      upload_enabled: false,
      supported_mime_types: [],
      max_file_bytes: 20971520,
      disabled_reason: "knowledge_not_configured",
    });
    vi.mocked(knowledgeService.listKnowledgeDocuments).mockResolvedValue({
      items: [],
      total: 1,
    });
    vi.mocked(knowledgeService.listKnowledgeJobs).mockResolvedValue({
      items: [],
      total: 0,
    });

    const wrapper = mount(ProjectKnowledgePage, {
      global: { stubs: { KnowledgePlaygroundDrawer: true, BaseDialog: true } },
    });
    await flushPromises();

    expect(wrapper.find("iframe").exists()).toBe(false);
    expect(wrapper.text()).toContain("当前项目未启用知识库");
  });

  it("mounts LightRAG iframe when project has documents and resets immediately on project switch", async () => {
    activeProjectIdRef.value = "proj-ready-1";
    activeProjectRef.value = { id: "proj-ready-1", name: "已建库项目" };

    vi.mocked(knowledgeService.getKnowledgeCapabilities).mockResolvedValue({
      version: 1,
      read_enabled: true,
      upload_enabled: true,
      supported_mime_types: ["text/markdown"],
      max_file_bytes: 20971520,
      disabled_reason: null,
    });
    vi.mocked(knowledgeService.listKnowledgeDocuments).mockResolvedValue({
      items: [
        {
          document_id: "doc-1",
          file_name: "guide.md",
          mime_type: "text/markdown",
          size_bytes: 1024,
          status: "ready",
          searchable: true,
          published_at: "2026-12-05T00:00:00Z",
        },
      ],
      total: 1,
    });
    vi.mocked(knowledgeService.listKnowledgeJobs).mockResolvedValue({
      items: [],
      total: 0,
    });

    const wrapper = mount(ProjectKnowledgePage, {
      global: { stubs: { KnowledgePlaygroundDrawer: true, BaseDialog: true } },
    });
    await flushPromises();

    const iframe = wrapper.find('[data-testid="iframe-knowledge-assets"]');
    expect(iframe.exists()).toBe(true);
    expect(iframe.attributes("src")).toContain("project_id=proj-ready-1");
    expect(iframe.attributes("src")).toContain(
      `project_name=${encodeURIComponent("已建库项目")}`,
    );
    expect(
      wrapper
        .get('[data-testid="btn-open-graph-console"]')
        .attributes("disabled"),
    ).toBeUndefined();

    // 切换到新项目（空项目），在异步请求返回前就应立即卸载旧 iframe，不能用新 UUID 抢跑挂载
    let resolveDocs!: (v: knowledgeService.KnowledgeDocumentPage) => void;
    vi.mocked(knowledgeService.listKnowledgeDocuments).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveDocs = resolve;
        }),
    );

    activeProjectIdRef.value = "proj-empty-2";
    activeProjectRef.value = { id: "proj-empty-2", name: "新空项目" };
    await flushPromises();

    expect(wrapper.find("iframe").exists()).toBe(false);

    resolveDocs({ items: [], total: 0 });
    await flushPromises();
    expect(wrapper.find("iframe").exists()).toBe(false);
    expect(wrapper.text()).toContain("当前项目尚未建立知识库");
  });
});
