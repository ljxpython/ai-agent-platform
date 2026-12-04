import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import CaseEditorPanel from "@/modules/evaluation/components/CaseEditorPanel.vue";
import LaunchRunModal from "@/modules/evaluation/components/LaunchRunModal.vue";
import type {
  EvalCaseItem,
  EvalSuiteItem,
  EvalSuiteVersionSummary,
  ReadinessResult,
} from "@/services/evaluation/studio";

const mockSuite: EvalSuiteItem = {
  id: "suite-1",
  name: "测试题库",
  description: "desc",
  suite_type: "golden",
  owner_project_id: "p-1",
  source_project_id: null,
  default_graph_id: "dearflow_agent",
  created_by: "u1",
  archived_at: null,
  created_at: null,
  updated_at: null,
  case_count: 2,
  runs_count: 0,
  best_score: null,
  sample_cases: [],
  latest_version: null,
};

const mockCases: EvalCaseItem[] = [
  {
    id: "case-1-id",
    suite_id: "suite-1",
    case_key: "case_001",
    split: "dev",
    schema_version: "3",
    required_capabilities: [],
    turns: [{ role: "user", content: "第一题问题" }],
    simulation: null,
    expectations: { expected_answer: "第一题参考答案" },
    metrics: [{ name: "completion" }],
    metadata: {},
    updated_at: null,
  },
  {
    id: "case-2-id",
    suite_id: "suite-1",
    case_key: "case_002",
    split: "holdout",
    schema_version: "3",
    required_capabilities: [],
    turns: [{ role: "user", content: "第二题问题" }],
    simulation: null,
    expectations: { expected_answer: "第二题参考答案" },
    metrics: [{ name: "completion" }],
    metadata: {},
    updated_at: null,
  },
];

const mockVersions: EvalSuiteVersionSummary[] = [
  {
    id: "ver-1",
    version_num: 1,
    content_hash: "abcdef123456",
    case_count: 2,
    created_at: "2026-11-28",
  },
];

describe("Selective Evaluation Components", () => {
  describe("CaseEditorPanel", () => {
    it("renders row checkboxes and emits update:selectedCaseKeys on toggle", async () => {
      const wrapper = mount(CaseEditorPanel, {
        props: {
          suites: [mockSuite],
          suite: mockSuite,
          cases: mockCases,
          versions: mockVersions,
          selectedCaseKeys: [],
        },
        global: {
          stubs: {
            BaseButton: {
              template: "<button @click=\"$emit('click')\"><slot /></button>",
            },
            BaseDialog: {
              template: "<div v-if='show'><div>{{ title }}</div><slot /></div>",
              props: ["show", "title", "width"],
            },
            BaseInput: { template: "<input />" },
            BaseSelect: { template: "<div />" },
            SurfaceCard: { template: "<div><slot /></div>" },
            StatusPill: { template: "<span><slot /></span>" },
            EmptyState: { template: "<div />" },
            CaseAdvancedDrawer: { template: "<div />" },
          },
        },
      });

      const rowCheckboxes = wrapper.findAll('tbody input[type="checkbox"]');
      expect(rowCheckboxes.length).toBe(2);

      // 勾选第一行
      await rowCheckboxes[0].setValue(true);
      expect(wrapper.emitted("update:selectedCaseKeys")).toBeTruthy();
      expect(wrapper.emitted("update:selectedCaseKeys")![0]).toEqual([
        ["case_001"],
      ]);

      // 点击问题单元格弹出详情弹窗
      await wrapper
        .find('[data-testid="case-question-trigger"]')
        .trigger("click");
      expect(wrapper.text()).toContain("考题内容详情 · case_001");
      expect(wrapper.text()).toContain("提问问题 / 仿真目标");
      expect(wrapper.text()).toContain("标准黄金答案 (Ground Truth)");
    });

    it("handles select all, invert and clear selection", async () => {
      const wrapper = mount(CaseEditorPanel, {
        props: {
          suites: [mockSuite],
          suite: mockSuite,
          cases: mockCases,
          versions: mockVersions,
          selectedCaseKeys: ["case_001"],
        },
        global: {
          stubs: {
            BaseButton: {
              template: "<button @click=\"$emit('click')\"><slot /></button>",
            },
            BaseDialog: {
              template: "<div v-if='show'><div>{{ title }}</div><slot /></div>",
              props: ["show", "title", "width"],
            },
            BaseInput: { template: "<input />" },
            BaseSelect: { template: "<div />" },
            SurfaceCard: { template: "<div><slot /></div>" },
            StatusPill: { template: "<span><slot /></span>" },
            EmptyState: { template: "<div />" },
            CaseAdvancedDrawer: { template: "<div />" },
          },
        },
      });

      // 验证提示与按钮文案联动
      expect(wrapper.text()).toContain("已勾选 1 道考题用于局部评测打擂");
      expect(wrapper.text()).toContain("发起评测打擂 (1 题) →");

      // 反选测试
      const invertBtn = wrapper
        .findAll("button")
        .find((b) => b.text().includes("反选"));
      expect(invertBtn).toBeDefined();
      await invertBtn!.trigger("click");
      expect(wrapper.emitted("update:selectedCaseKeys")).toBeTruthy();
      const emittedKeys = wrapper.emitted(
        "update:selectedCaseKeys",
      )![0][0] as string[];
      expect(emittedKeys).toEqual(["case_002"]);

      // 清空测试
      const clearBtn = wrapper
        .findAll("button")
        .find((b) => b.text().includes("清空选择"));
      expect(clearBtn).toBeDefined();
      await clearBtn!.trigger("click");
      expect(wrapper.emitted("update:selectedCaseKeys")![1]).toEqual([[]]);
    });
  });

  describe("LaunchRunModal", () => {
    const mockReadiness: ReadinessResult = {
      pass: true,
      suite_id: "suite-1",
      target_project_id: "p-target",
      agent_id: "agent-1",
      model_id: "model-1",
      judge_model_id: "model-1",
      embedding_model_id: null,
      is_sandbox: true,
      incompatible_cases: [],
      target_project_name: "靶场项目",
      agent_graph_id: "dearflow_agent",
      eval_contract: {
        package_digest: "pkg-123",
        git_commit: "abc",
        available: true,
      },
    };

    it("displays selected cases info card and passes case_keys to readiness and launch", async () => {
      const wrapper = mount(LaunchRunModal, {
        props: {
          show: false,
          suite: mockSuite,
          versions: mockVersions,
          projectOptions: [{ label: "靶场项目", value: "p-target" }],
          agentOptions: [
            { label: "Dear Agent (dearflow_agent)", value: "agent-1" },
          ],
          modelOptions: [{ label: "Model 1", value: "model-1" }],
          defaultModelId: "model-1",
          readiness: mockReadiness,
          selectedCaseKeys: ["case_001"],
        },
        global: {
          stubs: {
            BaseButton: {
              template: "<button @click=\"$emit('click')\"><slot /></button>",
            },
            BaseDialog: {
              template: '<div v-if="show"><slot /></div>',
              props: ["show"],
            },
            BaseSelect: { template: "<div />" },
            StateBanner: { template: "<div><slot /></div>" },
          },
        },
      });

      // 打开弹窗触发初始化与 readiness
      await wrapper.setProps({ show: true });

      // 验证局部打擂提示
      expect(wrapper.text()).toContain("已选局部打擂用例：");
      expect(wrapper.text()).toContain("case_001");
      expect(wrapper.text()).toContain("仅运行勾选题目");

      // 验证 checkReadiness 是否透传了 case_keys
      expect(wrapper.emitted("checkReadiness")).toBeTruthy();
      const lastCheck = wrapper.emitted("checkReadiness")!.slice(-1)[0][0] as {
        case_keys?: string[];
      };
      expect(lastCheck.case_keys).toEqual(["case_001"]);

      // 触发开考
      const launchBtn = wrapper
        .findAll("button")
        .find((b) => b.text().includes("开始并发评测"));
      expect(launchBtn).toBeDefined();
      await launchBtn!.trigger("click");

      expect(wrapper.emitted("launch")).toBeTruthy();
      const launchPayload = wrapper.emitted("launch")![0][0] as {
        case_keys?: string[];
      };
      expect(launchPayload.case_keys).toEqual(["case_001"]);
    });

    it("blocks submit when contract_ok is false and resets agentId when agentOptions change", async () => {
      const wrapper = mount(LaunchRunModal, {
        props: {
          show: false,
          suite: mockSuite,
          versions: mockVersions,
          projectOptions: [
            { label: "项目 A", value: "p-a" },
            { label: "项目 B", value: "p-b" },
          ],
          agentOptions: [
            { label: "Agent A (dearflow_agent)", value: "agent-a" },
          ],
          modelOptions: [{ label: "Model 1", value: "model-1" }],
          defaultModelId: "model-1",
          readiness: {
            ...mockReadiness,
            ready: false,
            contract_ok: false,
            contract_warning: "缺少证据契约",
          },
        },
        global: {
          stubs: {
            BaseButton: {
              props: ["disabled"],
              template: '<button :disabled="disabled"><slot /></button>',
            },
            BaseDialog: {
              template: '<div v-if="show"><slot /></div>',
              props: ["show"],
            },
            BaseSelect: { template: "<div />" },
            StateBanner: {
              props: ["title", "description"],
              template: "<div>{{ title }} {{ description }}</div>",
            },
          },
        },
      });

      await wrapper.setProps({ show: true });
      expect(wrapper.text()).toContain("执行环境缺少可用的评测版本与证据契约");
      const launchBtn = wrapper
        .findAll("button")
        .find((b) => b.text().includes("开始并发评测"));
      expect(launchBtn?.attributes("disabled")).toBeDefined();

      await wrapper.setProps({
        agentOptions: [{ label: "Agent B (dearflow_agent)", value: "agent-b" }],
      });
      const checks = wrapper.emitted("checkReadiness") ?? [];
      expect(
        (checks[checks.length - 1][0] as { agent_id: string }).agent_id,
      ).toBe("agent-b");
    });

    it("clears agent selection and skips checkReadiness while agentOptions is empty, then triggers once new options arrive", async () => {
      const wrapper = mount(LaunchRunModal, {
        props: {
          show: false,
          suite: mockSuite,
          versions: mockVersions,
          projectOptions: [
            { label: "Project A", value: "proj-a" },
            { label: "Project B", value: "proj-b" },
          ],
          agentOptions: [
            { label: "Agent A (dearflow_agent)", value: "agent-a" },
          ],
          modelOptions: [{ label: "Model 1", value: "model-1" }],
          defaultModelId: "model-1",
          readiness: null,
          readinessLoading: false,
          readinessError: "",
          submitError: "",
          busy: false,
        },
        global: {
          stubs: {
            BaseDialog: {
              props: ["show", "title"],
              template: '<div v-if="show"><slot /></div>',
            },
            BaseButton: {
              props: ["disabled"],
              template: '<button :disabled="disabled"><slot /></button>',
            },
            BaseSelect: { template: "<select />" },
            StatusPill: { template: "<span><slot /></span>" },
            StateBanner: {
              props: ["title", "description"],
              template: "<div>{{ title }} {{ description }}</div>",
            },
          },
        },
      });

      await wrapper.setProps({ show: true });
      const initialChecks = (wrapper.emitted("checkReadiness") ?? []).length;
      expect(initialChecks).toBeGreaterThan(0);

      // 模拟切换项目时父组件先清空 agentOptions，此时不应再触发 checkReadiness
      await wrapper.setProps({ agentOptions: [] });
      expect((wrapper.emitted("checkReadiness") ?? []).length).toBe(
        initialChecks,
      );

      // 新项目 agentOptions 返回后，应自动选中并只触发一次 checkReadiness
      await wrapper.setProps({
        agentOptions: [{ label: "Agent B (dearflow_agent)", value: "agent-b" }],
      });
      const afterChecks = wrapper.emitted("checkReadiness") ?? [];
      expect(afterChecks.length).toBe(initialChecks + 1);
      expect(
        (afterChecks[afterChecks.length - 1][0] as { agent_id: string })
          .agent_id,
      ).toBe("agent-b");
    });

    it("supports split_filter selection for holdout isolation and forwards it to readiness and launch", async () => {
      const wrapper = mount(LaunchRunModal, {
        props: {
          show: false,
          suite: mockSuite,
          versions: mockVersions,
          projectOptions: [{ label: "Sandbox", value: "proj-sb" }],
          agentOptions: [{ label: "Agent A", value: "agent-a" }],
          modelOptions: [{ label: "Model 1", value: "model-1" }],
          defaultModelId: "model-1",
          readiness: {
            ready: true,
            contract_ok: true,
            is_sandbox: true,
            sandbox_warning: null,
            missing_models: [],
            incompatible_cases: [],
            capabilities: {},
          } as any,
          readinessLoading: false,
          readinessError: "",
          submitError: "",
          busy: false,
        },
        global: {
          stubs: {
            BaseDialog: {
              props: ["show", "title"],
              template: '<div v-if="show"><slot /></div>',
            },
            BaseButton: {
              props: ["disabled"],
              template: '<button :disabled="disabled"><slot /></button>',
            },
            BaseSelect: {
              props: ["modelValue", "options"],
              emits: ["update:modelValue"],
              template:
                '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option></select>',
            },
            StatusPill: { template: "<span><slot /></span>" },
            StateBanner: {
              props: ["title", "description"],
              template: "<div>{{ title }} {{ description }}</div>",
            },
          },
        },
      });

      await wrapper.setProps({ show: true });
      const splitSelect = wrapper.find('[data-testid="launch-split-filter"]');
      expect(splitSelect.exists()).toBe(true);
      await splitSelect.setValue("holdout");
      expect(wrapper.text()).toContain("已启用盲测集隔离执行 (holdout)");

      const checks = wrapper.emitted("checkReadiness") ?? [];
      expect(
        (checks[checks.length - 1][0] as { split_filter?: string })
          .split_filter,
      ).toBe("holdout");

      const launchBtn = wrapper
        .findAll("button")
        .find((b) => b.text().includes("开始并发评测"));
      expect(launchBtn).toBeTruthy();
      await launchBtn!.trigger("click");
      const launchEmits = wrapper.emitted("launch") ?? [];
      expect(launchEmits.length).toBe(1);
      expect(
        (launchEmits[0][0] as { split_filter?: string }).split_filter,
      ).toBe("holdout");
    });
  });
});
