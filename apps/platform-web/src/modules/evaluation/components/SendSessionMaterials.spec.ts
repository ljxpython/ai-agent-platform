import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, it, vi } from "vitest";
import SendSessionMaterials from "./SendSessionMaterials.vue";

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("@/services/http/client", () => ({ platformHttpClient: http }));
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const props = {
  projectId: "proj-1",
  threadIds: ["thread-1"],
  show: true,
  canAuthorize: true,
  suites: [
    {
      id: "suite-existing",
      name: "现有黄金集",
      description: "",
      suite_type: "golden" as const,
      owner_project_id: "proj-1",
      source_project_id: null,
      default_graph_id: "dearflow_agent" as const,
      created_by: "u1",
      created_at: "2026-11-28",
      updated_at: "2026-11-28",
      case_count: 5,
    },
  ],
  modelOptions: [{ label: "DeepSeek V4", value: "model-1" }],
};

const options = {
  global: { stubs: { BaseDialog: { template: "<div><slot /></div>" } } },
};

const submitButton = (wrapper: ReturnType<typeof mount>) =>
  wrapper
    .findAll("button")
    .find((button) => /转化|写入草稿/.test(button.text()))!;

beforeEach(() => vi.resetAllMocks());

it("submits AI copilot async conversion to studio endpoint and closes on 202", async () => {
  const wrapper = mount(SendSessionMaterials, { props, ...options });
  expect(submitButton(wrapper).attributes("disabled")).toBeDefined();
  await wrapper.get('input[type="checkbox"]').setValue(true);

  http.post.mockResolvedValueOnce({
    status: 202,
    data: {
      status: "accepted",
      mode: "ai_copilot",
      task_id: "task-123",
      suite_id: "suite-new",
      suite_name: "线上会话评测集",
      poll_url: "/api/evaluation/studio/session-conversions/task-123",
      action_url: "/projects/proj-1/evaluation/suite-new",
      message: "AI 出题专家正在后台转化",
    },
  });

  await submitButton(wrapper).trigger("click");
  await flushPromises();

  expect(http.post.mock.calls[0][0]).toBe(
    "/api/evaluation/studio/suites/from-sessions",
  );
  expect(http.post.mock.calls[0][1]).toMatchObject({
    mode: "ai_copilot",
    material_consent: true,
    thread_ids: ["thread-1"],
  });
  expect(wrapper.emitted("converted")?.[0][0]).toMatchObject({
    mode: "ai_copilot",
    suiteId: "suite-new",
  });
  expect(wrapper.emitted("close")).toHaveLength(1);
});

it("supports appending quick structured cases to an existing suite", async () => {
  const wrapper = mount(SendSessionMaterials, {
    props: { ...props, defaultSuiteId: "suite-existing" },
    ...options,
  });
  const quickBtn = wrapper
    .findAll("button")
    .find((b) => b.text().includes("快速结构化保留"))!;
  await quickBtn.trigger("click");
  await wrapper.get('input[type="checkbox"]').setValue(true);

  http.post.mockResolvedValueOnce({
    status: 200,
    data: {
      suite: props.suites[0],
      cases: [{ case_key: "session_1" }],
      versions: [],
      imported: 1,
    },
  });

  await submitButton(wrapper).trigger("click");
  await flushPromises();

  expect(http.post.mock.calls[0][0]).toBe(
    "/api/evaluation/studio/suites/suite-existing/cases/from-sessions",
  );
  expect(http.post.mock.calls[0][1]).toMatchObject({
    mode: "quick",
    on_conflict: "rename",
    thread_ids: ["thread-1"],
  });
  expect(wrapper.text()).toContain("前往考题表格编辑");
});
