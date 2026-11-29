import { mount } from "@vue/test-utils";
import { ref } from "vue";
import { describe, expect, it, vi } from "vitest";
import EvaluationStudioPage from "@/modules/evaluation/EvaluationStudioPage.vue";
import { useEvalExpertChat } from "@/modules/evaluation/composables/useEvalExpertChat";
import { pickPreferredDeepSeekModelId } from "@/services/evaluation/studio";
import type { RuntimeModelItem } from "@/types/management";

vi.mock("vue-router", () => ({
  useRoute: () => ({
    params: { projectId: "proj-1", itemId: "" },
    meta: { evalTab: "panorama" },
  }),
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/services/projects/projects.service", () => ({
  listRuntimeProjects: vi
    .fn()
    .mockResolvedValue([{ id: "proj-1", name: "测试隔离靶场" }]),
}));

vi.mock("@/services/agents/agents.service", () => ({
  listAgents: vi.fn().mockResolvedValue({
    items: [{ id: "agent-1", name: "Dear Agent", graph_id: "dearflow_agent" }],
  }),
}));

vi.mock("@/services/runtime/runtime.service", () => ({
  listRuntimeModels: vi.fn().mockResolvedValue({
    count: 2,
    models: [
      {
        id: "broken-1",
        display_name: "🔥 故障测试主模型",
        provider: "openai",
        model: "broken-primary-model",
        enabled: true,
      },
      {
        id: "xiaok-ds",
        display_name: "deepseek-v4.1-flash",
        provider: "xiaok",
        model: "deepseek-v4.1-flash",
        enabled: true,
      },
    ],
  }),
}));

vi.mock("@/services/evaluation/studio", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/services/evaluation/studio")>();
  return {
    ...actual,
    listSuites: vi.fn().mockResolvedValue([
      {
        id: "suite-1",
        name: "多图回归黄金集",
        description: "测试多 Agent 与 TTFT",
        suite_type: "golden",
        owner_project_id: "proj-1",
        source_project_id: null,
        default_graph_id: "dearflow_agent",
        created_by: "u1",
        archived_at: null,
        created_at: null,
        updated_at: null,
        case_count: 3,
        runs_count: 1,
        best_score: 0.92,
        sample_cases: [
          {
            id: "sc-1",
            case_key: "case_001",
            split: "dev",
            mode: "fixed",
            question: "如何核对成本？",
            ground_truth: "按窗口核算",
            metrics_count: 1,
          },
        ],
        latest_version: null,
      },
    ]),
    listRuns: vi.fn().mockResolvedValue([]),
    listPatrols: vi.fn().mockResolvedValue([]),
    createSuite: vi.fn(),
    getSuiteDetail: vi.fn(),
    upsertCase: vi.fn(),
    deleteCase: vi.fn(),
    publishSuiteVersion: vi.fn(),
    checkReadiness: vi.fn(),
    createRun: vi.fn(),
    getRunDetail: vi.fn(),
    controlRun: vi.fn(),
    deleteRun: vi.fn(),
    getRunLogs: vi.fn(),
    compareRuns: vi.fn(),
    submitHumanReview: vi.fn(),
  };
});

describe("EvaluationStudioPage", () => {
  it("prioritizes enabled xiaok DeepSeek model over fault-injection test models", () => {
    const models = [
      {
        id: "broken-id",
        display_name: "🔥 故障测试主模型 (模拟宕机/断网)",
        provider: "openai",
        base_url: "http://invalid",
        protocol: "openai-compatible",
        model: "broken-primary-model",
        enabled: true,
        credential_configured: true,
      },
      {
        id: "qwen-id",
        display_name: "qwen3.8-flash",
        provider: "maomaoai",
        base_url: "http://x",
        protocol: "openai-compatible",
        model: "qwen3.8-flash",
        enabled: true,
        credential_configured: true,
      },
      {
        id: "xiaok-ds-id",
        display_name: "deepseek-v4.1-flash",
        provider: "xiaok",
        base_url: "http://xiaok",
        protocol: "openai-compatible",
        model: "deepseek-v4.1-flash",
        enabled: true,
        credential_configured: true,
      },
    ] satisfies RuntimeModelItem[];

    expect(pickPreferredDeepSeekModelId(models)).toBe("xiaok-ds-id");
  });

  it("renders LightRAG-style panorama cards and metrics", async () => {
    const wrapper = mount(EvaluationStudioPage, {
      global: {
        stubs: {
          PageHeader: {
            template: "<div><h1>{{ title }}</h1><slot name='actions' /></div>",
            props: ["title", "description", "eyebrow"],
          },
          MetricCard: {
            template: "<div class='metric'>{{ label }}: {{ value }}</div>",
            props: ["label", "value", "hint", "icon", "tone"],
          },
          BaseSelect: {
            template: "<div class='base-select' />",
            props: ["modelValue", "options", "placeholder"],
          },
          BaseDialog: {
            template: "<div v-if='show'><slot /></div>",
            props: ["show", "title", "width"],
          },
          ConfirmDialog: {
            template: "<div v-if='show'>{{ title }}</div>",
            props: ["show", "title", "message", "danger", "confirmText"],
          },
          BaseDrawer: {
            template: "<div v-if='show'><slot /></div>",
            props: ["show", "title", "width"],
          },
          BaseButton: {
            template: "<button @click=\"$emit('click')\"><slot /></button>",
          },
          BaseInput: {
            props: ["modelValue", "disabled", "placeholder"],
            emits: ["update:modelValue"],
            template:
              "<input data-testid='expert-prompt-input' :value='modelValue' :disabled='disabled' :placeholder='placeholder' @input=\"$emit('update:modelValue', $event.target.value)\" />",
          },
          SurfaceCard: { template: "<div><slot /></div>" },
          StatusPill: { template: "<span><slot /></span>", props: ["tone"] },
          StateBanner: {
            template: "<div>{{ title }}</div>",
            props: ["title", "description", "variant"],
          },
          EmptyState: {
            template: "<div>{{ title }}</div>",
            props: ["title", "description"],
          },
          MarkdownContent: {
            template: "<div>{{ content }}</div>",
            props: ["content"],
          },
          PickSessionMaterials: { template: "<div />" },
        },
      },
    });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(wrapper.text()).toContain("独立评测工坊与白盒诊断平台");
    expect(wrapper.text()).toContain("多图回归黄金集");
    expect(wrapper.text()).toContain("如何核对成本？");
  });

  it("supports queuing multiple mixed reference files and deduplicating by filename", () => {
    const chat = useEvalExpertChat(
      ref("proj-1"),
      ref("eval_copilot"),
      ref("model-1"),
    );
    const md = new File(["# rule"], "rule.md", { type: "text/markdown" });
    const csv = new File(["a,b\n1,2\n"], "sample.csv", { type: "text/csv" });
    const dup = new File(["# dup"], "rule.md", { type: "text/markdown" });
    chat.addPendingFiles([md, csv, dup]);
    expect(chat.pendingFiles.value.map((f) => f.name)).toEqual([
      "rule.md",
      "sample.csv",
    ]);
    chat.removePendingFile("rule.md");
    expect(chat.pendingFiles.value.map((f) => f.name)).toEqual(["sample.csv"]);
    chat.reset();
    expect(chat.pendingFiles.value).toEqual([]);
  });

  it("loads expert thread history and restores messages when selecting a thread", async () => {
    const studioMod = await import("@/services/evaluation/studio");
    vi.spyOn(studioMod, "listExpertThreads").mockResolvedValueOnce([
      {
        thread_id: "th-1",
        title: "历史多轮题讨论",
        status: "idle",
      },
    ]);
    vi.spyOn(studioMod, "getExpertThreadState").mockResolvedValueOnce({
      thread_id: "th-1",
      status: "idle",
      interrupts: [],
      messages: [
        { id: "u1", role: "user", content: "生成一道退款多轮题" },
        { id: "a1", role: "assistant", content: "已落库 COP-NL-01" },
      ],
    });
    const chat = useEvalExpertChat(
      ref("proj-1"),
      ref("eval_copilot"),
      ref("model-1"),
    );
    await chat.initForContext("suite-1");
    expect(chat.threads.value).toHaveLength(1);
    await chat.selectThread("th-1", "suite-1");
    expect(chat.threadId.value).toBe("th-1");
    expect(chat.messages.value).toHaveLength(2);
    expect(chat.messages.value[1]?.content).toBe("已落库 COP-NL-01");
  });

  it("renders EvaluationExpertDrawer with avatar, resizable width toggle, history view, and ChatModelSelector", async () => {
    const { default: EvaluationExpertDrawer } =
      await import("@/modules/evaluation/components/EvaluationExpertDrawer.vue");
    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-1",
        defaultModelId: "model-1",
        models: [
          {
            id: "model-1",
            model: "deepseek-v4.1-flash",
            display_name: "Chickener DeepSeek",
            provider: "chickener",
            api_style: "openai-compatible",
            base_url: "https://chickener.top/v1",
            protocol: "openai-compatible",
            credential_configured: true,
            enabled: true,
            scope_type: "platform",
          },
        ],
      },
      global: {
        stubs: {
          BaseDrawer: {
            template:
              "<div><slot name='title' /><slot name='header-actions' /><slot /></div>",
            props: ["show", "title", "resizable", "customWidth", "minWidth"],
          },
          BaseIcon: { template: "<span />", props: ["name", "size"] },
          BaseButton: {
            template: "<button @click=\"$emit('click')\"><slot /></button>",
          },
          BaseInput: {
            props: ["modelValue", "disabled", "placeholder"],
            emits: ["update:modelValue"],
            template:
              "<input data-testid='expert-prompt-input' :value='modelValue' :disabled='disabled' :placeholder='placeholder' @input=\"$emit('update:modelValue', $event.target.value)\" />",
          },
          MarkdownContent: { template: "<div />", props: ["content"] },
          StateBanner: { template: "<div />" },
          StatusPill: { template: "<span />" },
          RouterLink: { template: "<a><slot /></a>", props: ["to"] },
        },
      },
    });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(wrapper.html()).toContain("/eval-copilot-avatar.png");
    expect(
      wrapper.find('[data-testid="expert-toggle-width-btn"]').text(),
    ).toContain("宽屏");
    await wrapper
      .find('[data-testid="expert-toggle-width-btn"]')
      .trigger("click");
    expect(
      wrapper.find('[data-testid="expert-toggle-width-btn"]').text(),
    ).toContain("标准");
    expect(wrapper.text()).toContain("Chickener DeepSeek");
    await wrapper.find('[data-testid="expert-history-btn"]').trigger("click");
    expect(wrapper.text()).toContain("历史会话");
  });

  it("parses optimization plans and renders diagnosis drawer with caseKey, baselineRunId, and optimization action card", async () => {
    const { parseOptimizationPlans } =
      await import("@/modules/evaluation/composables/useEvalExpertChat");
    const parsed = parseOptimizationPlans(
      '结论如下：\n```json\n{"optimization_plan":{"title":"Prompt 澄清守卫改造","root_cause_layer":"reasoning_gap","summary":"缺少参数时直接猜数","action_items":[{"优先级":"P0","归属":"prompt","动作":"补充 request_information 触发规则","示例":"+ 缺字段必须先追问"}],"tradeoffs":["简单任务可能多问一轮"],"verification_focus":"重跑 CASE-1"}}\n```',
    );
    expect(parsed?.title).toBe("Prompt 澄清守卫改造");
    expect(parsed?.action_items).toHaveLength(1);
    expect(parsed?.action_items[0]?.area).toBe("prompt");
    expect(parsed?.action_items[0]?.change).toBe(
      "补充 request_information 触发规则",
    );
    expect(parsed?.action_items[0]?.diff).toBe("+ 缺字段必须先追问");

    const studioMod = await import("@/services/evaluation/studio");
    vi.spyOn(studioMod, "listExpertThreads").mockResolvedValueOnce([
      { thread_id: "th-diag-1", title: "诊断会话", status: "idle" },
    ]);
    vi.spyOn(studioMod, "getExpertThreadState").mockResolvedValueOnce({
      thread_id: "th-diag-1",
      status: "idle",
      interrupts: [],
      messages: [
        { id: "u1", role: "user", content: "分析失败原因" },
        {
          id: "a1",
          role: "assistant",
          content:
            '建议如下：\n```json\n{"optimization_plan":{"title":"消除 read_file 死循环","root_cause_layer":"reasoning_gap","summary":"连续报错未换策略","action_items":[{"area":"tool_prompt","change":"连续失败2次停止重试","diff":"- 一直重试\\n+ 连续2次失败改问用户"}],"tradeoffs":["需用户补充路径"]}}\n```',
        },
      ],
    });

    const { default: EvaluationExpertDrawer } =
      await import("@/modules/evaluation/components/EvaluationExpertDrawer.vue");
    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_diagnosis",
        refId: "run-cand-1234",
        caseKey: "G-MULT-01",
        baselineRunId: "run-base-5678",
        defaultModelId: "model-1",
      },
      global: {
        stubs: {
          BaseDrawer: {
            template:
              "<div><slot name='title' /><slot name='header-actions' /><slot /></div>",
            props: ["show", "title", "resizable", "customWidth", "minWidth"],
          },
          BaseIcon: { template: "<span />", props: ["name", "size"] },
          BaseButton: {
            template: "<button @click=\"$emit('click')\"><slot /></button>",
          },
          BaseInput: {
            props: ["modelValue", "disabled", "placeholder"],
            emits: ["update:modelValue"],
            template:
              "<input data-testid='expert-prompt-input' :value='modelValue' :disabled='disabled' :placeholder='placeholder' @input=\"$emit('update:modelValue', $event.target.value)\" />",
          },
          MarkdownContent: {
            template: "<div>{{ content }}</div>",
            props: ["content"],
          },
          StateBanner: { template: "<div />" },
          StatusPill: { template: "<span />" },
          RouterLink: { template: "<a><slot /></a>", props: ["to"] },
        },
      },
    });
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(wrapper.text()).toContain("AI 诊断分析师 · Eval Diagnosis");
    expect(wrapper.text()).toContain("用例 G-MULT-01");
    expect(wrapper.text()).toContain("对比基线 #run-base");
    expect(wrapper.text()).toContain("全局失败聚类与三层归因");
    expect(wrapper.text()).toContain("深挖 G-MULT-01 真实链路");

    // Restore history thread containing optimization card.
    await wrapper.find('[data-testid="expert-history-btn"]').trigger("click");
    await wrapper.find('[data-testid="expert-history-item"]').trigger("click");
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(
      wrapper.find('[data-testid="diagnosis-optimization-card"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).toContain("消除 read_file 死循环");
    expect(wrapper.text()).toContain("一键复制改造方案");
  });

  it("injects case_key and baseline_run_id into manual diagnosis prompt wire content", async () => {
    const studioMod = await import("@/services/evaluation/studio");
    const streamSpy = vi
      .spyOn(studioMod, "streamExpertTurn")
      .mockResolvedValue("诊断完成");
    const createSpy = vi
      .spyOn(studioMod, "createExpertThread")
      .mockResolvedValue({ thread_id: "t-case-1", created: true });

    const { default: EvaluationExpertDrawer } =
      await import("@/modules/evaluation/components/EvaluationExpertDrawer.vue");
    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_diagnosis",
        refId: "run-cand-1234",
        caseKey: "gaia-val-8f80e01c",
        baselineRunId: "run-base-5678",
        defaultModelId: "model-1",
      },
      global: {
        stubs: {
          BaseDrawer: {
            template:
              "<div><slot name='title' /><slot name='header-actions' /><slot /></div>",
            props: ["show", "title", "resizable", "customWidth", "minWidth"],
          },
          BaseIcon: { template: "<span />", props: ["name", "size"] },
          BaseButton: {
            template: "<button @click=\"$emit('click')\"><slot /></button>",
          },
          BaseInput: {
            props: ["modelValue", "disabled", "placeholder"],
            emits: ["update:modelValue"],
            template:
              "<input data-testid='expert-prompt-input' :value='modelValue' :disabled='disabled' :placeholder='placeholder' @input=\"$emit('update:modelValue', $event.target.value)\" />",
          },
          MarkdownContent: {
            template: "<div>{{ content }}</div>",
            props: ["content"],
          },
          StateBanner: { template: "<div />" },
          StatusPill: { template: "<span />" },
          RouterLink: { template: "<a><slot /></a>", props: ["to"] },
        },
      },
    });
    const promptInput = wrapper.find('[data-testid="expert-prompt-input"]');
    await promptInput.setValue("为什么这道题答错了？");
    const sendBtn = wrapper
      .findAll("button")
      .find((b) => b.text().trim() === "发送")!;
    await sendBtn.trigger("click");
    await new Promise((resolve) => setTimeout(resolve, 15));

    expect(streamSpy).toHaveBeenCalledTimes(1);
    const payload = streamSpy.mock.calls[0][2];
    expect(payload.content).toContain("[上下文关联ID: run-cand-1234]");
    expect(payload.content).toContain(
      "[当前聚焦用例 case_key: gaia-val-8f80e01c]",
    );
    expect(payload.content).toContain(
      "[对比基线 baseline_run_id: run-base-5678]",
    );
    expect(payload.content).toContain("为什么这道题答错了？");

    streamSpy.mockRestore();
    createSpy.mockRestore();
  });

  it("loads source suite cases in ImportCasesFromSuiteModal and emits selected keys", async () => {
    const studioMod = await import("@/services/evaluation/studio");
    const detailSpy = vi.spyOn(studioMod, "getSuiteDetail").mockResolvedValue({
      suite: {
        id: "suite-src",
        name: "源评测集",
        description: "",
        suite_type: "curated",
        owner_project_id: "proj-1",
        source_project_id: null,
        default_graph_id: "dearflow_agent",
        case_count: 2,
        runs_count: 0,
        best_score: null,
        latest_score: null,
        sample_cases: [],
        latest_version: null,
        created_at: "2026-11-29T00:00:00Z",
        updated_at: "2026-11-29T00:00:00Z",
      },
      cases: [
        {
          id: "c1",
          suite_id: "suite-src",
          case_key: "df-tool-01",
          split: "dev",
          schema_version: "3",
          required_capabilities: ["workspace_files"],
          turns: [{ role: "user", content: "清洗 orders_dirty.csv" }],
          simulation: null,
          expectations: {},
          metrics: [],
          metadata: { fixture: { "orders_dirty.csv": "a,b" } },
          updated_at: "2026-11-29T00:00:00Z",
        },
        {
          id: "c2",
          suite_id: "suite-src",
          case_key: "df-tool-02",
          split: "dev",
          schema_version: "3",
          required_capabilities: [],
          turns: [{ role: "user", content: "修复 billing.py" }],
          simulation: null,
          expectations: {},
          metrics: [],
          metadata: {},
          updated_at: "2026-11-29T00:00:00Z",
        },
      ],
      versions: [],
    });

    const { default: ImportCasesFromSuiteModal } =
      await import("@/modules/evaluation/components/ImportCasesFromSuiteModal.vue");
    const wrapper = mount(ImportCasesFromSuiteModal, {
      props: {
        show: true,
        projectId: "proj-1",
        targetSuite: {
          id: "suite-dst",
          name: "专属评测集",
          description: "",
          suite_type: "golden",
          owner_project_id: "proj-1",
          source_project_id: null,
          default_graph_id: "dearflow_agent",
          case_count: 0,
          runs_count: 0,
          best_score: null,
          latest_score: null,
          sample_cases: [],
          latest_version: null,
          created_at: "2026-11-29T00:00:00Z",
          updated_at: "2026-11-29T00:00:00Z",
        },
        suites: [
          {
            id: "suite-dst",
            name: "专属评测集",
            description: "",
            suite_type: "golden",
            owner_project_id: "proj-1",
            source_project_id: null,
            default_graph_id: "dearflow_agent",
            case_count: 0,
            runs_count: 0,
            best_score: null,
            latest_score: null,
            sample_cases: [],
            latest_version: null,
            created_at: "2026-11-29T00:00:00Z",
            updated_at: "2026-11-29T00:00:00Z",
          },
          {
            id: "suite-src",
            name: "源评测集",
            description: "",
            suite_type: "curated",
            owner_project_id: "proj-1",
            source_project_id: null,
            default_graph_id: "dearflow_agent",
            case_count: 2,
            runs_count: 0,
            best_score: null,
            latest_score: null,
            sample_cases: [],
            latest_version: null,
            created_at: "2026-11-29T00:00:00Z",
            updated_at: "2026-11-29T00:00:00Z",
          },
        ],
      },
      global: {
        stubs: {
          BaseDialog: {
            template: "<div><slot /></div>",
            props: ["show", "title", "size"],
          },
          BaseSelect: {
            template: "<select />",
            props: ["modelValue", "options"],
          },
          BaseInput: { template: "<input />", props: ["modelValue"] },
          BaseButton: {
            template: "<button @click=\"$emit('click')\"><slot /></button>",
          },
          StatusPill: { template: "<span><slot /></span>", props: ["tone"] },
        },
      },
    });
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(detailSpy).toHaveBeenCalledWith("proj-1", "suite-src");
    expect(wrapper.text()).toContain("df-tool-01");
    expect(wrapper.text()).toContain("df-tool-02");

    const checkboxes = wrapper.findAll('input[type="checkbox"]');
    await checkboxes[1].setValue(true);
    const confirmBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("加入当前评测集"))!;
    await confirmBtn.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]).toEqual([
      {
        source_suite_id: "suite-src",
        case_keys: ["df-tool-01"],
        on_conflict: "skip",
      },
    ]);
    detailSpy.mockRestore();
  });
});
