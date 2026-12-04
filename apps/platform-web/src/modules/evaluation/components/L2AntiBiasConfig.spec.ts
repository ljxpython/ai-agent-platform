import { mount } from "@vue/test-utils";
import { ref } from "vue";
import { describe, expect, it, vi } from "vitest";
import CaseAdvancedDrawer from "@/modules/evaluation/components/CaseAdvancedDrawer.vue";
import CaseEditorPanel from "@/modules/evaluation/components/CaseEditorPanel.vue";
import LaunchRunModal from "@/modules/evaluation/components/LaunchRunModal.vue";
import RunEvidenceDetail from "@/modules/evaluation/components/RunEvidenceDetail.vue";
import { useEvaluationStudio } from "@/modules/evaluation/composables/useEvaluationStudio";
import * as studioApi from "@/services/evaluation/studio";
import type {
  EvalCaseItem,
  EvalRunCaseItem,
  EvalRunItem,
  EvalSuiteItem,
  EvalSuiteVersionSummary,
  ReadinessResult,
} from "@/services/evaluation/studio";

const commonStubs = {
  BaseButton: {
    props: ["disabled"],
    template:
      '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
  },
  BaseDrawer: {
    props: ["show", "title"],
    template: '<div v-if="show"><slot /></div>',
  },
  BaseDialog: {
    props: ["show", "title"],
    template: '<div v-if="show"><slot /></div>',
  },
  BaseInput: {
    props: ["modelValue", "placeholder"],
    template:
      '<input :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
  BaseSelect: {
    props: ["modelValue", "options"],
    template:
      '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option></select>',
  },
  MetricCard: { template: "<div />" },
  StatusPill: { template: "<span><slot /></span>" },
  StateBanner: { template: "<div />" },
};

describe("L2 Anti-Bias Configuration UI", () => {
  it("CaseAdvancedDrawer preserves MetricSpec params and edits position_swap + few_shot_examples", async () => {
    const item: EvalCaseItem = {
      id: "c1",
      suite_id: "s1",
      case_key: "case_bias_01",
      split: "dev",
      schema_version: "3",
      required_capabilities: [],
      turns: [{ role: "user", content: "退黑色卫衣" }],
      simulation: null,
      expectations: { expected_answer: "先查单后退款" },
      metrics: [
        {
          name: "BusinessFacts",
          threshold: 0.75,
          params: {
            position_swap: false,
            few_shot_examples: [
              {
                tier: "不及格 (0.4)",
                input_summary: "原输入",
                output_summary: "原输出",
                rationale: "原理由",
              },
            ],
          },
        },
      ],
      metadata: {},
      updated_at: null,
    };

    const wrapper = mount(CaseAdvancedDrawer, {
      props: { show: true, item },
      global: { stubs: commonStubs },
    });

    expect(wrapper.find('[data-testid="l2-anti-bias-panel"]').exists()).toBe(
      true,
    );
    const swapBox = wrapper.find('[data-testid="case-position-swap-checkbox"]');
    await swapBox.setValue(true);
    const langSel = wrapper.find('[data-testid="case-reason-language-select"]');
    await langSel.setValue("zh");

    await wrapper.find('[data-testid="add-few-shot-btn"]').trigger("click");
    const inputs = wrapper.findAll(
      '[data-testid="l2-anti-bias-panel"] input[type="text"], [data-testid="l2-anti-bias-panel"] input:not([type])',
    );
    // Last 3 text inputs belong to the newly added 2nd example
    const last3 = inputs.slice(-3);
    await last3[0].setValue("新输入摘要");
    await last3[1].setValue("新输出摘要");
    await last3[2].setValue("新理由");

    const saveBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("应用并保存此题"));
    expect(saveBtn).toBeTruthy();
    await saveBtn!.trigger("click");

    const emitted = wrapper.emitted("save");
    expect(emitted).toBeTruthy();
    const payload = emitted![0][0] as any;
    expect(payload.metrics).toEqual([
      {
        name: "BusinessFacts",
        threshold: 0.75,
        params: {
          position_swap: true,
          reason_language: "zh",
          few_shot_examples: [
            {
              tier: "不及格 (0.4)",
              input_summary: "原输入",
              output_summary: "原输出",
              rationale: "原理由",
            },
            {
              tier: "不及格 (0.4)",
              input_summary: "新输入摘要",
              output_summary: "新输出摘要",
              rationale: "新理由",
            },
          ],
        },
      },
    ]);
  });

  it("LaunchRunModal emits judge_position_swap when checked", async () => {
    const suite: EvalSuiteItem = {
      id: "s1",
      name: "Suite",
      description: "",
      suite_type: "golden",
      owner_project_id: "p1",
      source_project_id: null,
      default_graph_id: "dearflow_agent",
      created_by: "u1",
      archived_at: null,
      created_at: null,
      updated_at: null,
    };
    const versions: EvalSuiteVersionSummary[] = [
      {
        id: "v1",
        suite_id: "s1",
        version_num: 1,
        content_hash: "12345678",
        case_count: 1,
        published_by: "u1",
        published_at: null,
      },
    ];
    const readiness: ReadinessResult = {
      ready: true,
      target_project_id: "tp1",
      graph_id: "dearflow_agent",
      graph_features: {},
      is_sandbox: true,
      sandbox_warning: null,
      missing_models: [],
      incompatible_cases: [],
    };

    const wrapper = mount(LaunchRunModal, {
      props: {
        show: false,
        suite,
        versions,
        projectOptions: [{ label: "靶场", value: "tp1" }],
        agentOptions: [{ label: "dearflow_agent", value: "a1" }],
        modelOptions: [{ label: "deepseek-v4.1-flash", value: "m1" }],
        defaultModelId: "m1",
        readiness,
      },
      global: { stubs: commonStubs },
    });

    await wrapper.setProps({ show: true });
    const chk = wrapper.find('[data-testid="launch-judge-position-swap"]');
    await chk.setValue(true);
    const langSel = wrapper.find(
      '[data-testid="launch-judge-reason-language"]',
    );
    await langSel.setValue("en");

    const launchBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("开始并发评测"));
    expect(launchBtn).toBeTruthy();
    await launchBtn!.trigger("click");

    const emitted = wrapper.emitted("launch");
    expect(emitted).toBeTruthy();
    expect((emitted![0][0] as any).judge_position_swap).toBe(true);
    expect((emitted![0][0] as any).judge_reason_language).toBe("en");
  });

  it("RunEvidenceDetail shows PositionSwap badge and emits promoteFewShot", async () => {
    const activeRun: EvalRunItem = {
      id: "run-1",
      suite_id: "s1",
      version_id: "v1",
      version_num: 1,
      owner_project_id: "p1",
      target_project_id: "tp1",
      target_graph_id: "dearflow_agent",
      target_agent_id: "a1",
      target_model_id: "m1",
      judge_model_id: "m1",
      embedding_model_id: null,
      matrix_group_id: null,
      mode: "regression",
      concurrency: 3,
      repeat_k: 1,
      judge_position_swap: true,
      status: "completed",
      gate_exit_code: 0,
      summary_metrics: {},
      created_by: "u1",
      created_at: null,
      finished_at: null,
    };
    const runCases: EvalRunCaseItem[] = [
      {
        id: "rc-1",
        run_id: "run-1",
        case_key: "case_bias_01",
        attempt_idx: 1,
        status: "failed",
        thread_id: "t1",
        trace_ids: [],
        rule_passed: true,
        overall_score: 0.4,
        duration_ms: 1000,
        ttft_ms: 200,
        token_usage: {},
        cost_usd: 0.01,
        error_category: "none",
        evidence_path: null,
        results: {
          final_answer: "口头回复已退款",
          metrics: [
            {
              name: "BusinessFacts",
              layer: "L2",
              passed: false,
              score: 0.4,
              reason:
                "缺少查单工具 [PositionSwap: Forward=0.50, Swapped=0.30, Avg=0.40]",
            },
          ],
        },
      },
    ];

    const wrapper = mount(RunEvidenceDetail, {
      props: { activeRun, runCases },
      global: { stubs: commonStubs },
    });

    expect(wrapper.text()).toContain("PositionSwap 已开启");
    const noteInput = wrapper.find('input[placeholder="填写人工复核说明..."]');
    await noteInput.setValue("未调用查单工具直接答应退款");
    await wrapper.find('[data-testid="promote-few-shot-btn"]').trigger("click");

    const emitted = wrapper.emitted("promoteFewShot");
    expect(emitted).toBeTruthy();
    expect(emitted![0]).toEqual([
      "rc-1",
      "BusinessFacts",
      "不及格 (0.4)",
      "未调用查单工具直接答应退款",
    ]);
  });

  it("useEvaluationStudio replaces suiteCases array reference so CaseEditorPanel refreshes immediately", async () => {
    const initialCase: EvalCaseItem = {
      id: "c1",
      suite_id: "s1",
      case_key: "case_001",
      split: "dev",
      schema_version: "3",
      required_capabilities: [],
      turns: [{ role: "user", content: "hi" }],
      simulation: null,
      expectations: { expected_answer: "ok" },
      metrics: [{ name: "completion" }],
      metadata: {},
      updated_at: null,
    };
    const updatedCase: EvalCaseItem = {
      ...initialCase,
      metrics: [
        { name: "completion" },
        { name: "BusinessFacts", params: { position_swap: true } },
      ],
    };

    const upsertSpy = vi
      .spyOn(studioApi, "upsertCase")
      .mockResolvedValue(updatedCase);

    const projectId = ref("p1");
    const studio = useEvaluationStudio(projectId);
    studio.suiteCases.value = [initialCase];
    const prevArrayRef = studio.suiteCases.value;

    const testSuite: EvalSuiteItem = {
      id: "s1",
      name: "Test Suite",
      description: "",
      suite_type: "golden",
      owner_project_id: "p1",
      source_project_id: null,
      default_graph_id: "dearflow_agent",
      created_by: "u1",
      archived_at: null,
      created_at: null,
      updated_at: null,
    };

    const wrapper = mount(CaseEditorPanel, {
      props: {
        suites: [testSuite],
        suite: testSuite,
        cases: studio.suiteCases.value,
        versions: [],
        selectedCaseKeys: [],
      },
      global: {
        stubs: {
          ...commonStubs,
          SurfaceCard: { template: "<div><slot /></div>" },
          EmptyState: { template: "<div />" },
          CaseAdvancedDrawer: { template: "<div />" },
        },
      },
    });
    expect(wrapper.text()).not.toContain("BusinessFacts");

    await studio.saveCase("s1", {
      case_key: "case_001",
      split: "dev",
      turns: initialCase.turns,
      simulation: null,
      expectations: initialCase.expectations,
      metrics: updatedCase.metrics,
      metadata: {},
    });

    expect(studio.suiteCases.value).not.toBe(prevArrayRef);
    await wrapper.setProps({ cases: studio.suiteCases.value });
    expect(wrapper.text()).toContain("BusinessFacts");

    upsertSpy.mockRestore();
  });

  it("RunEvidenceDetail renders case_snapshot prompt summary, expected answer, image preview, and error explanation", async () => {
    const activeRun: EvalRunItem = {
      id: "run-snap-1",
      suite_id: "s1",
      version_id: "v1",
      version_num: 1,
      owner_project_id: "p1",
      target_project_id: "p1",
      target_graph_id: "dearflow_agent",
      target_snapshot: {},
      mode: "single",
      concurrency: 3,
      repeat_k: 1,
      status: "failed",
      gate_exit_code: 1,
      summary_metrics: {},
      created_by: "admin",
      created_at: null,
      finished_at: null,
    };
    const rc: EvalRunCaseItem = {
      id: "rc-snap-1",
      run_id: "run-snap-1",
      case_key: "gaia-img-demo",
      attempt_idx: 1,
      status: "error",
      thread_id: null,
      trace_ids: [],
      rule_passed: false,
      overall_score: 0,
      duration_ms: 1200,
      ttft_ms: 400,
      token_usage: {},
      cost_usd: 0,
      error_category: "runtime_error",
      evidence_path: null,
      results: {
        final_answer: "",
        metrics: [],
        timing_breakdown: {
          first_token_ms: 320,
          first_thinking_ms: 320,
          first_tool_call_ms: 780,
          ttft_ms: 400,
        },
      },
      case_snapshot: {
        mode: "single_turn",
        prompt_summary: "What is the area of the polygon?",
        turns: [{ role: "user", content: "What is the area of the polygon?" }],
        simulation: null,
        expected_answer: "39",
        expectations: { expected_answer: "39" },
        metrics: [{ name: "gaia_exact_match", params: { ground_truth: "39" } }],
        fixtures: [
          {
            name: "poly.png",
            kind: "image",
            mime: "image/png",
            size_bytes: 12,
            data_url: "data:image/png;base64,iVBORw0KGgo=",
          },
        ],
      },
    };
    const wrapper = mount(RunEvidenceDetail, {
      props: { activeRun, runCases: [rc] },
      global: { stubs: { BaseDialog: true } },
    });
    expect(wrapper.text()).toContain("What is the area of the polygon?");
    expect(wrapper.text()).toContain("39");
    expect(wrapper.text()).toContain("📎 1 附件");
    expect(wrapper.text()).toContain("执行中断");

    expect(wrapper.text()).toContain("原题干与输入附件");
    expect(wrapper.text()).toContain("判定标准与黄金答案");
    expect(wrapper.text()).toContain("首Token 320 ms");
    expect(wrapper.text()).toContain("首次思考=320 ms");
    expect(wrapper.text()).toContain("首次工具=780 ms");
    expect(wrapper.find('img[alt="poly.png"]').exists()).toBe(true);
  });

  it("CalibrationLedgerDialog displays Cohen's Kappa warning and runs blind sample review", async () => {
    const { flushPromises } = await import("@vue/test-utils");
    const CalibrationLedgerDialog = (
      await import("@/modules/evaluation/components/CalibrationLedgerDialog.vue")
    ).default;

    const listSpy = vi.spyOn(studioApi, "listHumanReviews").mockResolvedValue({
      summary: {
        total: 5,
        pass_count: 3,
        fail_count: 2,
        aligned_count: 4,
        override_count: 1,
        compared_count: 5,
        alignment_rate: 0.8,
        cohens_kappa: 0.5455,
        kappa_status: "warning",
      },
      items: [],
    });
    const fewSpy = vi.spyOn(studioApi, "listSuiteFewShots").mockResolvedValue({
      suite_id: "s1",
      suite_name: "S1",
      can_manage: true,
      latest_version_num: 1,
      total_examples: 0,
      items: [],
    });
    const sampleSpy = vi
      .spyOn(studioApi, "getRunReviewSample")
      .mockResolvedValue({
        run_id: "run-1",
        blind: true,
        ratio: 0.15,
        eligible_count: 10,
        reviewed_count: 0,
        remaining_count: 10,
        sample_count: 1,
        items: [
          {
            run_case_id: "rc-blind-1",
            run_id: "run-1",
            case_key: "BLIND-01",
            attempt_idx: 1,
            already_reviewed: false,
            case_snapshot: {
              mode: "single_turn",
              prompt_summary: "盲评题干内容",
              turns: [],
              simulation: null,
              expected_answer: "42",
              expectations: {},
              metrics: [],
              fixtures: [],
            },
            final_answer: "最终答案是 42",
            transcript: [],
            tool_events: [{ name: "read_file", status: "executed" }],
            simulation: null,
          },
        ],
      });
    const submitSpy = vi
      .spyOn(studioApi, "submitHumanReview")
      .mockResolvedValue({
        id: "rev-new",
        run_case_id: "rc-blind-1",
        reviewer_id: "admin",
        human_verdict: "pass",
        reason: "准确",
        aligned_with_judge: true,
        created_at: "2026-12-04T12:00:00Z",
      });

    const wrapper = mount(CalibrationLedgerDialog, {
      props: {
        show: false,
        projectId: "p1",
        suites: [
          {
            id: "s1",
            name: "S1",
            description: "",
            suite_type: "curated",
            owner_project_id: "p1",
            source_project_id: null,
            default_graph_id: "dearflow_agent",
            created_by: "u1",
            archived_at: null,
            created_at: null,
            updated_at: null,
          },
        ],
        runs: [
          {
            id: "run-1",
            suite_id: "s1",
            suite_name: "S1",
            version_id: "v1",
            owner_project_id: "p1",
            target_project_id: "p1",
            target_graph_id: "dearflow_agent",
            target_agent_id: "a1",
            target_model_id: "m1",
            target_model_name: "DeepSeek",
            judge_model_id: null,
            embedding_model_id: null,
            matrix_group_id: null,
            mode: "regression",
            concurrency: 3,
            repeat_k: 1,
            status: "completed",
            gate_exit_code: 0,
            summary_metrics: {},
            created_by: "u1",
            created_at: null,
            finished_at: null,
          },
        ],
        defaultRunId: "run-1",
      },
      global: {
        stubs: {
          ...commonStubs,
          BaseDialog: {
            props: ["show", "title"],
            template: '<div v-if="show"><slot /></div>',
          },
          MetricCard: {
            props: ["label", "value", "hint"],
            template: "<div>{{ label }}: {{ value }} ({{ hint }})</div>",
          },
          StateBanner: {
            props: ["title", "description"],
            template: "<div>{{ title }} {{ description }}</div>",
          },
          EmptyState: { template: "<div />" },
        },
      },
    });
    await wrapper.setProps({ show: true });
    await flushPromises();

    expect(wrapper.text()).toContain("Cohen's Kappa: 0.545");
    expect(wrapper.text()).toContain("一致性偏低 (Kappa < 0.8)");

    const blindTabBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("随机盲评抽检"));
    expect(blindTabBtn).toBeTruthy();
    await blindTabBtn!.trigger("click");
    await flushPromises();

    expect(sampleSpy).toHaveBeenCalledWith("p1", "run-1", {
      ratio: 0.15,
      blind: true,
    });
    expect(wrapper.text()).toContain("BLIND-01");
    expect(wrapper.text()).toContain("盲评中（AI 分数已脱敏）");

    const passBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("人工判通过"));
    await passBtn!.trigger("click");
    await flushPromises();

    expect(submitSpy).toHaveBeenCalledWith("p1", "rc-blind-1", {
      human_verdict: "pass",
      reason: "",
    });
    expect(wrapper.text()).toContain("已提交 · 与 AI 一致");

    listSpy.mockRestore();
    fewSpy.mockRestore();
    sampleSpy.mockRestore();
    submitSpy.mockRestore();
  });
});
