import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import ComparisonPkDialog from "@/modules/evaluation/components/ComparisonPkDialog.vue";
import RunEvidenceDetail from "@/modules/evaluation/components/RunEvidenceDetail.vue";
import RunLogTerminalDialog from "@/modules/evaluation/components/RunLogTerminalDialog.vue";
import RunResultsPanel from "@/modules/evaluation/components/RunResultsPanel.vue";
import SuiteHistoryMetricsDialog from "@/modules/evaluation/components/SuiteHistoryMetricsDialog.vue";
import type {
  CompareRunsResult,
  EvalRunCaseItem,
  EvalRunItem,
  EvalSuiteItem,
} from "@/services/evaluation/studio";

vi.mock("echarts", () => ({
  init: () => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
    isDisposed: () => false,
    getWidth: () => 500,
  }),
}));

const mockSuites: EvalSuiteItem[] = [
  {
    id: "suite-1",
    name: "核心客服黄金集",
    description: "desc",
    suite_type: "golden",
    owner_project_id: "p1",
    source_project_id: null,
    default_graph_id: "dearflow_agent",
    created_by: "u1",
    archived_at: null,
    created_at: "2026-11-28T00:00:00Z",
    updated_at: "2026-11-28T00:00:00Z",
  },
];

const runningRun: EvalRunItem = {
  id: "run-running-1111",
  suite_id: "suite-1",
  suite_name: "核心客服黄金集",
  version_id: "ver-1",
  version_num: 2,
  owner_project_id: "p1",
  target_project_id: "p-target",
  target_project_name: "隔离靶场",
  target_graph_id: "dearflow_agent",
  target_agent_id: "ag-1",
  target_model_id: "m-1",
  target_model_name: "DeepSeek-V4",
  judge_model_id: "m-2",
  embedding_model_id: null,
  matrix_group_id: null,
  mode: "regression",
  concurrency: 3,
  repeat_k: 1,
  status: "running",
  gate_exit_code: null,
  summary_metrics: {
    total_cases: 3,
    progress: {
      total: 3,
      active_total: 3,
      done: 1,
      completed: 1,
      failed: 0,
      error: 0,
      running: 1,
      pending: 1,
      paused: 0,
      cancelled: 0,
      skipped_incompatible: 0,
      percent: 33,
    },
    recent_logs: [
      "[22:10:01] [INFO] [CASE-02 #1] 第 1 轮响应完成 · TTFT=920ms",
    ],
  },
  created_by: "u1",
  created_at: "2026-11-28T10:00:00Z",
  finished_at: null,
};

const historyRun1: EvalRunItem = {
  ...runningRun,
  id: "run-hist-1111",
  status: "failed",
  gate_exit_code: 1,
  created_at: "2026-11-28T08:00:00Z",
  finished_at: "2026-11-28T08:02:00Z",
  summary_metrics: {
    total_cases: 3,
    overall_score: 0.65,
    tsr_pass_at_1: 0.67,
    l1_pass_rate: 0.67,
    loop_rate: 0.33,
    ttft_ms: { p50: 1500, p95: 2400, p99: 2600 },
    duration_ms: { avg: 5200, p50: 5000, p95: 7000, p99: 7200 },
    token_usage: { total_tokens: 2100 },
    total_cost_usd: 0.0021,
    metrics_breakdown: {
      completion: {
        layer: "L1",
        avg_score: 0.67,
        pass_rate: 0.67,
        sample_count: 3,
      },
      faithfulness: {
        layer: "L2",
        avg_score: 0.63,
        pass_rate: 0.67,
        sample_count: 3,
      },
    },
  },
};

const historyRun2: EvalRunItem = {
  ...runningRun,
  id: "run-hist-2222",
  status: "completed",
  gate_exit_code: 0,
  created_at: "2026-11-28T09:00:00Z",
  finished_at: "2026-11-28T09:02:00Z",
  summary_metrics: {
    total_cases: 3,
    overall_score: 0.92,
    tsr_pass_at_1: 1.0,
    l1_pass_rate: 1.0,
    loop_rate: 0.0,
    ttft_ms: { p50: 980, p95: 1400, p99: 1600 },
    duration_ms: { avg: 3400, p50: 3200, p95: 4500, p99: 4800 },
    token_usage: { total_tokens: 1500 },
    total_cost_usd: 0.0014,
    metrics_breakdown: {
      completion: {
        layer: "L1",
        avg_score: 1.0,
        pass_rate: 1.0,
        sample_count: 3,
      },
      faithfulness: {
        layer: "L2",
        avg_score: 0.88,
        pass_rate: 1.0,
        sample_count: 3,
      },
    },
  },
};

const mockRunCases: EvalRunCaseItem[] = [
  {
    id: "rc-1",
    run_id: runningRun.id,
    case_key: "CASE-01",
    attempt_idx: 1,
    status: "completed",
    thread_id: "th-1",
    trace_ids: [],
    rule_passed: true,
    overall_score: 1.0,
    duration_ms: 2100,
    ttft_ms: 800,
    token_usage: {},
    cost_usd: 0.001,
    error_category: "none",
    evidence_path: null,
    results: { final_answer: "ok", metrics: [] },
  },
  {
    id: "rc-2",
    run_id: runningRun.id,
    case_key: "CASE-02",
    attempt_idx: 1,
    status: "running",
    thread_id: null,
    trace_ids: [],
    rule_passed: null,
    overall_score: null,
    duration_ms: null,
    ttft_ms: null,
    token_usage: {},
    cost_usd: null,
    error_category: null,
    evidence_path: null,
    results: {},
  },
  {
    id: "rc-3",
    run_id: runningRun.id,
    case_key: "CASE-03",
    attempt_idx: 1,
    status: "pending",
    thread_id: null,
    trace_ids: [],
    rule_passed: null,
    overall_score: null,
    duration_ms: null,
    ttft_ms: null,
    token_usage: {},
    cost_usd: null,
    error_category: null,
    evidence_path: null,
    results: {},
  },
];

const commonStubs = {
  BaseButton: {
    props: ["disabled", "variant", "size"],
    template: '<button :disabled="disabled"><slot /></button>',
  },
  BaseInput: {
    props: ["modelValue", "placeholder"],
    template:
      '<input :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
  BaseSelect: {
    props: ["modelValue", "options"],
    template: '<div class="base-select-stub" />',
  },
  BaseDialog: {
    props: ["show", "title", "width"],
    template:
      '<div v-if="show"><div class="dialog-title">{{ title }}</div><slot /></div>',
  },
  SurfaceCard: { template: "<div><slot /></div>" },
  MetricCard: {
    props: ["label", "value", "hint"],
    template: "<div><span>{{ label }}</span><span>{{ value }}</span></div>",
  },
  StatusPill: {
    props: ["tone"],
    template: '<span :data-tone="tone"><slot /></span>',
  },
  EmptyState: { template: "<div>empty</div>" },
};

describe("Task Hall Optimization Components", () => {
  it("renders in-flight queue with progress and emits deleteRun / openLogs / openSuiteHistory", async () => {
    const wrapper = mount(RunResultsPanel, {
      props: {
        runs: [runningRun, historyRun2, historyRun1],
        suites: mockSuites,
        activeRun: runningRun,
        runCases: mockRunCases,
      },
      global: { stubs: commonStubs },
    });

    expect(wrapper.text()).toContain("正在进行的打擂队列 (1)");
    expect(wrapper.text()).toContain("已完成 1/3 题 · 执行中 1 · 待执行 1");
    expect(wrapper.text()).toContain("[CASE-02 #1] 第 1 轮响应完成");

    const logBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("实时日志"));
    expect(logBtn).toBeDefined();
    await logBtn!.trigger("click");
    expect(wrapper.emitted("openLogs")![0]).toEqual([runningRun]);

    const historyBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("历史指标对比"));
    expect(historyBtn).toBeDefined();
    await historyBtn!.trigger("click");
    expect(wrapper.emitted("openSuiteHistory")).toBeTruthy();

    const delBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("🗑 删除"));
    expect(delBtn).toBeDefined();
    await delBtn!.trigger("click");
    expect(wrapper.emitted("deleteRun")).toBeTruthy();
  });

  it("filters run cases by execution status in RunEvidenceDetail", async () => {
    const wrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: runningRun,
        runCases: mockRunCases,
      },
      global: { stubs: commonStubs },
    });

    expect(wrapper.text()).toContain("1/3 已收口 · 1 执行中 · 1 未开始");
    expect(wrapper.text()).toContain("CASE-01");
    expect(wrapper.text()).toContain("CASE-02");
    expect(wrapper.text()).toContain("CASE-03");

    const runningTab = wrapper
      .findAll("button")
      .find((b) => b.text().includes("运行中 (1)"));
    await runningTab!.trigger("click");
    expect(wrapper.text()).toContain("CASE-02");
    expect(wrapper.text()).not.toContain("CASE-01");
    expect(wrapper.text()).not.toContain("CASE-03");

    const pendingTab = wrapper
      .findAll("button")
      .find((b) => b.text().includes("待执行 (1)"));
    await pendingTab!.trigger("click");
    expect(wrapper.text()).toContain("CASE-03");
    expect(wrapper.text()).not.toContain("CASE-02");
  });

  it("pulls and filters logs in RunLogTerminalDialog", async () => {
    const fetchLogs = vi.fn().mockResolvedValue({
      run_id: runningRun.id,
      status: "completed",
      progress: runningRun.summary_metrics.progress,
      logs: [
        {
          seq: 1,
          level: "INFO",
          case_key: null,
          message: "[批次] 开始执行评测",
          created_at: "2026-11-28T10:00:00Z",
        },
        {
          seq: 2,
          level: "ERROR",
          case_key: "CASE-02",
          message: "[CASE-02 #1] 模型超时",
          created_at: "2026-11-28T10:00:05Z",
        },
      ],
      last_seq: 2,
    });

    const wrapper = mount(RunLogTerminalDialog, {
      props: {
        show: true,
        run: runningRun,
        fetchLogs,
      },
      global: { stubs: commonStubs },
    });

    await flushPromises();
    expect(fetchLogs).toHaveBeenCalledWith(runningRun.id, {
      after_seq: 0,
      limit: 300,
    });
    expect(wrapper.text()).toContain("[批次] 开始执行评测");
    expect(wrapper.text()).toContain("[CASE-02 #1] 模型超时");

    const filterInput = wrapper.find("input");
    await filterInput.setValue("CASE-02");
    expect(wrapper.text()).toContain("模型超时");
    expect(wrapper.text()).not.toContain("开始执行评测");
  });

  it("renders multi-run metrics matrix and triggers PK in SuiteHistoryMetricsDialog", async () => {
    const wrapper = mount(SuiteHistoryMetricsDialog, {
      props: {
        show: true,
        suiteName: "核心客服黄金集",
        runs: [historyRun1, historyRun2],
      },
      global: { stubs: commonStubs },
    });

    expect(wrapper.text()).toContain(
      "同评测集历史各指标对比与趋势 · 核心客服黄金集",
    );
    expect(wrapper.text()).toContain("子指标 · completion");
    expect(wrapper.text()).toContain("子指标 · faithfulness");
    expect(wrapper.text()).toContain("+25%");
    expect(wrapper.text()).toContain("🏆");

    const pkBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("对比最近两场逐题 PK"));
    expect(pkBtn).toBeDefined();
    await pkBtn!.trigger("click");
    expect(wrapper.emitted("compareTwo")![0]).toEqual([
      historyRun1.id,
      historyRun2.id,
    ]);
  });

  it("displays summary_metrics.error banner in RunEvidenceDetail and RunLogTerminalDialog", async () => {
    const errRun: EvalRunItem = {
      ...runningRun,
      id: "run-err-9999",
      status: "error",
      summary_metrics: {
        error: "1 validation error for Case: turns.1.role",
      },
    };
    const detailWrapper = mount(RunEvidenceDetail, {
      props: { activeRun: errRun, runCases: [] },
      global: { stubs: commonStubs },
    });
    expect(detailWrapper.text()).toContain("批次执行异常原因");
    expect(detailWrapper.text()).toContain("turns.1.role");

    const logWrapper = mount(RunLogTerminalDialog, {
      props: {
        show: true,
        run: errRun,
        fetchLogs: vi.fn().mockResolvedValue({
          run_id: errRun.id,
          status: "error",
          progress: {
            total: 1,
            done: 0,
            completed: 0,
            failed: 0,
            error: 0,
            running: 0,
            pending: 1,
            paused: 0,
            cancelled: 0,
            skipped_incompatible: 0,
            percent: 0,
          },
          logs: [],
          last_seq: 0,
        }),
      },
      global: { stubs: commonStubs },
    });
    await flushPromises();
    expect(logWrapper.text()).toContain("批次级错误摘要");
    expect(logWrapper.text()).toContain("turns.1.role");
  });

  it("RunEvidenceDetail clicks MLflow Trace and resolves whole-session URL when threadId exists, falling back to trace view without threadId", async () => {
    const langfuseMod = await import("@/services/observability/langfuse-url");
    vi.spyOn(langfuseMod, "fetchThreadTraces").mockResolvedValue({
      experimentId: "23",
      traces: [
        {
          requestId: "tr-real-999",
          timestampMs: 1000,
          sessionId: "th-case-1",
          runId: "uuid-run-1",
        },
      ],
    });
    const popupMock = {
      location: { href: "" },
      close: vi.fn(),
    } as unknown as Window;
    const openSpy = vi.spyOn(window, "open").mockReturnValue(popupMock);

    const wrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: { ...runningRun, target_project_id: "proj-eval-1" },
        runCases: [
          {
            id: "rc-trace-1",
            case_key: "gaia-val-27d5d136",
            status: "completed",
            thread_id: "th-case-1",
            trace_ids: ["uuid-run-1"],
            results: {},
          } as unknown as EvalRunCaseItem,
          {
            id: "rc-trace-2",
            case_key: "gaia-val-no-thread",
            status: "completed",
            thread_id: null,
            trace_ids: ["tr-single-only"],
            results: {},
          } as unknown as EvalRunCaseItem,
        ],
      },
      global: { stubs: commonStubs },
    });

    const traceBtns = wrapper
      .findAll("button")
      .filter((b) => b.text().includes("MLflow Trace"));
    expect(traceBtns.length).toBe(2);
    await traceBtns[0].trigger("click");
    await flushPromises();

    expect(openSpy).toHaveBeenCalledWith("about:blank", "_blank");
    expect(popupMock.opener).toBeNull();
    expect(popupMock.location.href).toContain(
      "#/experiments/23/chat-sessions/th-case-1",
    );

    await traceBtns[1].trigger("click");
    await flushPromises();
    expect(openSpy).toHaveBeenLastCalledWith(
      expect.stringContaining("/traces/tr-single-only"),
      "_blank",
      "noopener",
    );
  });

  it("RunResultsPanel emits openGroupDiagnosis for archive group", async () => {
    const wrapper = mount(RunResultsPanel, {
      props: {
        runs: [historyRun2, historyRun1],
        suites: mockSuites,
        activeRun: null,
        runCases: [],
      },
      global: { stubs: commonStubs },
    });

    const groupBtn = wrapper.find('[data-testid="group-diagnosis-btn"]');
    expect(groupBtn.exists()).toBe(true);
    await groupBtn.trigger("click");
    expect(wrapper.emitted("openGroupDiagnosis")?.[0]?.[0]).toEqual([
      historyRun2.id,
    ]);
  });

  it("RunEvidenceDetail disables resume when all cases are settled, hides rescore, and toggles retry_failed by failed cases", () => {
    const settledFailedRun: EvalRunItem = {
      ...historyRun1,
      id: "run-settled-failed",
      status: "failed",
    };
    const failedCase: EvalRunCaseItem = {
      id: "rc-failed-only",
      run_id: "run-settled-failed",
      case_key: "CASE-FAIL",
      status: "failed",
      score: 0,
      passed: false,
      verdict_reason: "未通过",
      latency_ms: 1000,
      ttft_ms: 200,
      trace_ids: [],
      thread_id: null,
      case_snapshot: { user_input: "q1" },
      judge_detail: {},
      metrics: {},
      evidence_bundle: {},
    };

    const settledWrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: settledFailedRun,
        runCases: [failedCase],
        loading: false,
      },
      global: { stubs: commonStubs },
    });

    const buttons = settledWrapper.findAll("button");
    const resumeBtn = buttons.find((b) => b.text().includes("继续未完成"));
    const retryFailedBtn = buttons.find((b) =>
      b.text().includes("仅重跑失败题"),
    );
    const rescoreBtn = buttons.find((b) => b.text().includes("同证据重评"));

    expect(resumeBtn?.attributes("disabled")).toBeDefined();
    expect(retryFailedBtn?.attributes("disabled")).toBeUndefined();
    expect(rescoreBtn).toBeUndefined();

    const pausedPendingRun: EvalRunItem = {
      ...historyRun1,
      id: "run-paused-pending",
      status: "paused",
    };
    const pendingCase: EvalRunCaseItem = {
      ...failedCase,
      id: "rc-pending-only",
      run_id: "run-paused-pending",
      status: "pending",
      passed: null,
    };

    const pausedWrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: pausedPendingRun,
        runCases: [pendingCase],
        loading: false,
      },
      global: { stubs: commonStubs },
    });

    const pausedBtns = pausedWrapper.findAll("button");
    const pausedResumeBtn = pausedBtns.find((b) =>
      b.text().includes("继续未完成"),
    );
    const pausedRetryBtn = pausedBtns.find((b) =>
      b.text().includes("仅重跑失败题"),
    );
    expect(pausedResumeBtn?.attributes("disabled")).toBeUndefined();
    expect(pausedRetryBtn?.attributes("disabled")).toBeDefined();
  });

  it("RunResultsPanel distinguishes partial failure (warning) from infra error (danger) and completed (success)", () => {
    const partialFailedRun: EvalRunItem = {
      ...historyRun1,
      id: "run-partial-failed",
      status: "failed",
      summary_metrics: {
        overall_score: 0.67,
        progress: {
          total: 3,
          active_total: 3,
          completed: 2,
          failed: 1,
          error: 0,
        },
      },
    };
    const partialWithErrorRun: EvalRunItem = {
      ...historyRun1,
      id: "run-partial-with-error",
      status: "failed",
      created_at: "2026-11-28T00:30:00Z",
      summary_metrics: {
        overall_score: 0.89,
        progress: {
          total: 38,
          active_total: 38,
          completed: 33,
          failed: 3,
          error: 2,
        },
      },
    };
    const infraErrorRun: EvalRunItem = {
      ...historyRun1,
      id: "run-infra-error",
      status: "failed",
      created_at: "2026-11-28T01:00:00Z",
      summary_metrics: {
        overall_score: 0,
        error: "上游模型 503",
        progress: {
          total: 3,
          active_total: 3,
          completed: 0,
          failed: 1,
          error: 2,
        },
      },
    };

    const wrapper = mount(RunResultsPanel, {
      props: {
        runs: [
          historyRun2,
          partialFailedRun,
          partialWithErrorRun,
          infraErrorRun,
        ],
        suites: mockSuites,
        activeRun: null,
        runCases: [],
      },
      global: { stubs: commonStubs },
    });

    const pills = wrapper.findAll("[data-tone]");
    const partialPill = pills.find((p) =>
      p.text().includes("部分未达标 (2/3 通过)"),
    );
    const partialWithErrorPill = pills.find((p) =>
      p.text().includes("部分未达标 (33/38 通过 · 2 故障)"),
    );
    const errorPill = pills.find((p) => p.text().includes("执行异常"));
    const successPill = pills.find((p) => p.text().includes("全部达标"));

    expect(partialPill?.attributes("data-tone")).toBe("warning");
    expect(partialWithErrorPill?.attributes("data-tone")).toBe("warning");
    expect(errorPill?.attributes("data-tone")).toBe("danger");
    expect(successPill?.attributes("data-tone")).toBe("success");
  });

  it("RunResultsPanel defaults to expanding only the first suite group and preserves toggle state across updates", async () => {
    const suite2: EvalSuiteItem = {
      ...mockSuites[0],
      id: "suite-2",
      name: "工具自愈二号集",
    };
    const suite2Run: EvalRunItem = {
      ...historyRun1,
      id: "run-suite2-1",
      suite_id: "suite-2",
      suite_name: "工具自愈二号集",
      created_at: "2026-11-27T08:00:00Z",
    };

    const wrapper = mount(RunResultsPanel, {
      props: {
        runs: [historyRun2, suite2Run],
        suites: [mockSuites[0], suite2],
        activeRun: null,
        runCases: [],
      },
      global: { stubs: commonStubs },
    });

    // 首组展开，第二组默认折叠
    expect(wrapper.find('[data-run-id="run-hist-2222"]').exists()).toBe(true);
    expect(wrapper.find('[data-run-id="run-suite2-1"]').exists()).toBe(false);

    // 点击第二组头部展开
    await wrapper.find('[data-suite-group="suite-2"] > div').trigger("click");
    expect(wrapper.find('[data-run-id="run-suite2-1"]').exists()).toBe(true);

    // 模拟轮询刷新 runs：用户的展开选择应被保留
    await wrapper.setProps({
      runs: [{ ...historyRun2 }, { ...suite2Run }],
    });
    expect(wrapper.find('[data-run-id="run-suite2-1"]').exists()).toBe(true);
  });

  it("RunResultsPanel aggregates matrix_group_id runs and renders FloatingCompareDock for selected runs", async () => {
    const matrixA: EvalRunItem = {
      ...historyRun2,
      id: "run-mx-a",
      matrix_group_id: "mx-group-1",
      target_model_name: "DeepSeek-V4",
    };
    const matrixB: EvalRunItem = {
      ...historyRun1,
      id: "run-mx-b",
      matrix_group_id: "mx-group-1",
      target_model_name: "Qwen-3.8",
      created_at: "2026-11-28T09:00:00Z",
    };

    const wrapper = mount(RunResultsPanel, {
      props: {
        runs: [matrixA, matrixB],
        suites: mockSuites,
        activeRun: null,
        runCases: [],
      },
      global: { stubs: commonStubs },
    });

    const matrixCard = wrapper.find('[data-testid="matrix-group-card"]');
    expect(matrixCard.exists()).toBe(true);
    expect(matrixCard.text()).toContain("多模型矩阵打擂 (2 组并行)");
    expect(matrixCard.text()).toContain("DeepSeek-V4");
    expect(matrixCard.text()).toContain("Qwen-3.8");

    // 勾选两场打擂后弹出底部悬浮动作栏
    const compareToggleBtns = matrixCard
      .findAll("button")
      .filter((b) => b.text().includes("+ 对比"));
    expect(compareToggleBtns.length).toBe(2);
    await compareToggleBtns[0].trigger("click");
    expect(wrapper.find('[data-testid="floating-compare-dock"]').exists()).toBe(
      true,
    );
    await compareToggleBtns[1].trigger("click");

    const launchBtn = wrapper.find(
      '[data-testid="floating-compare-launch-btn"]',
    );
    expect(launchBtn.text()).toContain("启动多维深度对比 (2)");
    await launchBtn.trigger("click");
    expect(wrapper.emitted("compareGroup")?.[0]?.[0]).toEqual([
      "run-mx-a",
      "run-mx-b",
    ]);
  });

  it("RunEvidenceDetail renders metrics_breakdown cards and compact answer preview without duplicate expected_answer", () => {
    const wrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: historyRun2,
        runCases: [
          {
            ...mockRunCases[0],
            case_snapshot: {
              mode: "single_turn",
              prompt_summary: "核对账单",
              turns: [{ role: "user", content: "核对账单" }],
              simulation: null,
              expected_answer: "UNIQUE_GROUND_TRUTH_100",
              expectations: {},
              metrics: [],
              fixtures: [],
            },
            results: {
              final_answer: "已核对，实际输出为 100。",
              metrics: [
                {
                  name: "completion",
                  layer: "L1",
                  passed: true,
                  score: 1,
                  reason: "命中关键词",
                },
              ],
            },
          },
          { ...mockRunCases[1], id: "rc-other" },
        ],
      },
      global: { stubs: commonStubs },
    });

    const breakdown = wrapper.find('[data-testid="metrics-breakdown-cards"]');
    expect(breakdown.exists()).toBe(true);
    expect(breakdown.text()).toContain("completion");
    expect(breakdown.text()).toContain("faithfulness");
    // 标准答案只在折叠对照卡出现一次，不重复出现
    const answerHits = wrapper.text().match(/UNIQUE_GROUND_TRUTH_100/g) ?? [];
    expect(answerHits.length).toBe(1);
    expect(wrapper.text()).toContain("已核对，实际输出为 100。");
  });

  it("RunEvidenceDetail renders inline fixture download/preview and explicit failure reasons in collapsed card", () => {
    const wrapper = mount(RunEvidenceDetail, {
      props: {
        activeRun: historyRun1,
        runCases: [
          {
            ...mockRunCases[0],
            id: "rc-gaia-fail",
            case_key: "gaia-val-3cef",
            status: "failed",
            overall_score: 0,
            case_snapshot: {
              mode: "single_turn",
              prompt_summary: "Create a list of vegetables",
              turns: [{ role: "user", content: "Create a list of vegetables" }],
              simulation: null,
              expected_answer: "broccoli, celery, fresh basil",
              expectations: {},
              metrics: [],
              fixtures: [
                {
                  name: "grocery.csv",
                  kind: "text",
                  mime: "text/csv",
                  size_bytes: 128,
                  text_preview: "item,kind\nbroccoli,veg",
                  data_url: "data:text/csv;base64,aXRlbSxraW5k",
                },
              ],
            },
            results: {
              final_answer:
                "Thought process...\n\nFINAL ANSWER: broccoli, celery",
              error: "",
              tool_events: [{ name: "read_file", status: "error" }],
              metrics: [
                {
                  name: "gaia_exact_match",
                  layer: "L1",
                  passed: false,
                  score: 0,
                  reason:
                    "extracted='broccoli, celery',expected='broccoli, celery, fresh basil'",
                },
              ],
            },
          },
          { ...mockRunCases[1], id: "rc-gaia-pass" },
        ],
      },
      global: { stubs: commonStubs },
    });

    // 1. 折叠态直接展示附件名与下载链接
    const inlineFixture = wrapper.find(
      '[data-testid="inline-fixture-preview"]',
    );
    expect(inlineFixture.exists()).toBe(true);
    expect(inlineFixture.text()).toContain("grocery.csv");
    expect(inlineFixture.find("a[download='grocery.csv']").exists()).toBe(true);

    // 2. 提取结论与显式失败原因/裁判评判理由直接可见
    expect(wrapper.text()).toContain("提取结论: broccoli, celery");
    const reasonBox = wrapper.find('[data-testid="case-failure-reasons"]');
    expect(reasonBox.exists()).toBe(true);
    expect(reasonBox.text()).toContain("gaia_exact_match");
    expect(reasonBox.text()).toContain("extracted='broccoli, celery'");
    expect(reasonBox.text()).toContain("read_file[error]");
  });

  it("ComparisonPkDialog renders 4-card macro KPI, tool trajectory diff, and expandable case reasons", async () => {
    const cmp: CompareRunsResult = {
      compatible: true,
      baseline: historyRun1,
      candidate: historyRun2,
      counts: { regressed: 1, improved: 0, unchanged: 1 },
      macro_summary: {
        metric_diffs: {
          completion: {
            layer: "L1",
            baseline: 0.5,
            candidate: 1.0,
            delta: 0.5,
            percentage_delta: 100,
          },
        },
        win_tie_loss: {
          total_cases: 2,
          candidate_won: 0,
          baseline_won: 1,
          tie: 1,
          regressed: 1,
          improved: 0,
        },
      },
      regressed: [
        {
          case_key: "CASE-REG-1",
          attempt_idx: 1,
          question: "如何读取配置",
          expected_answer: "先读 config.yaml",
          baseline_score: 0.9,
          candidate_score: 0.3,
          baseline_status: "completed",
          candidate_status: "failed",
          baseline_ttft_ms: 800,
          candidate_ttft_ms: 1200,
          tool_diff: {
            jaccard_similarity: 0.3333,
            shared_tools: ["read_file"],
            baseline_unique_tools: ["grep"],
            candidate_unique_tools: ["bash"],
            baseline_count: 2,
            candidate_count: 2,
          },
          baseline: {
            status: "completed",
            rule_passed: true,
            overall_score: 0.9,
            ttft_ms: 800,
            duration_ms: 2000,
            cost_usd: 0.001,
            final_answer: "通过 read_file 读取 config.yaml",
            tool_events: [
              { name: "read_file", status: "executed" },
              { name: "grep", status: "executed" },
            ],
            metrics: [
              {
                name: "completion",
                layer: "L1",
                passed: true,
                score: 1,
                reason: "正确回答",
              },
            ],
          },
          candidate: {
            status: "failed",
            rule_passed: false,
            overall_score: 0.3,
            ttft_ms: 1200,
            duration_ms: 2500,
            cost_usd: 0.002,
            final_answer: "未找到配置",
            tool_events: [
              { name: "read_file", status: "executed" },
              { name: "bash", status: "error" },
            ],
            metrics: [
              {
                name: "completion",
                layer: "L1",
                passed: false,
                score: 0,
                reason: "工具 bash 执行报错且遗漏核心配置项",
              },
            ],
          },
        },
      ],
      improved: [],
      unchanged: [
        {
          case_key: "CASE-TIE-2",
          attempt_idx: 1,
          question: "常规打招呼",
          baseline_score: 1,
          candidate_score: 1,
          baseline_status: "completed",
          candidate_status: "completed",
        },
      ],
    };

    const wrapper = mount(ComparisonPkDialog, {
      props: {
        show: true,
        comparison: cmp,
        runs: [historyRun1, historyRun2],
        selectedRunIds: [historyRun1.id, historyRun2.id],
      },
      global: { stubs: commonStubs },
    });

    // Tab 1 战局 4 联 KPI 卡与子指标差分
    const kpiCards = wrapper.find('[data-testid="pk-macro-kpi-cards"]');
    expect(kpiCards.exists()).toBe(true);
    expect(kpiCards.text()).toContain("退化预警");
    expect(kpiCards.text()).toContain("1 道");
    expect(wrapper.text()).toContain("completion");

    // 切换到 Tab 2 用例胜负榜
    const casesTabBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("用例胜负榜"));
    expect(casesTabBtn).toBeDefined();
    await casesTabBtn!.trigger("click");

    expect(wrapper.find('[data-testid="case-tool-jaccard"]').text()).toContain(
      "工具重合: 33%",
    );
    // 第 1 道退化题默认展开并直接展示裁判理由与工具归因
    expect(wrapper.text()).toContain("工具 bash 执行报错且遗漏核心配置项");
    expect(wrapper.text()).toContain("A独占: grep");
    expect(wrapper.text()).toContain("B独占: bash");
    // 持平题默认折叠
    expect(wrapper.find('[data-case-diff-key="CASE-TIE-2-1"]').exists()).toBe(
      true,
    );
  });

  it("ComparisonPkDialog supports A/B blind pairwise swap mode, hides identity/scores, and reveals tallies", async () => {
    const cmp: CompareRunsResult = {
      compatible: true,
      baseline: historyRun1,
      candidate: historyRun2,
      counts: { regressed: 1, improved: 0, unchanged: 1 },
      macro_summary: { metric_diffs: {} },
      regressed: [
        {
          case_key: "CASE-REG-1",
          attempt_idx: 1,
          question: "如何读取配置",
          baseline_score: 0.9,
          candidate_score: 0.3,
          baseline_status: "completed",
          candidate_status: "failed",
          baseline: {
            status: "completed",
            rule_passed: true,
            overall_score: 0.9,
            final_answer: "通过 read_file 读取 config.yaml",
            tool_events: [{ name: "read_file", status: "executed" }],
            metrics: [
              {
                name: "completion",
                layer: "L1",
                passed: true,
                score: 1,
                reason: "基线正确完成",
              },
            ],
          },
          candidate: {
            status: "failed",
            rule_passed: false,
            overall_score: 0.3,
            final_answer: "未找到配置",
            tool_events: [{ name: "bash", status: "error" }],
            metrics: [
              {
                name: "completion",
                layer: "L1",
                passed: false,
                score: 0,
                reason: "对比报错泄题理由",
              },
            ],
          },
        },
      ],
      improved: [],
      unchanged: [
        {
          case_key: "CASE-TIE-2",
          attempt_idx: 1,
          question: "常规打招呼",
          baseline_score: 1,
          candidate_score: 1,
          baseline_status: "completed",
          candidate_status: "completed",
        },
      ],
    };

    // CASE-REG-1 (<0.5) 随机互换到左侧为对比组；CASE-TIE-2 (>=0.5) 保持不互换
    const randomSpy = vi
      .spyOn(Math, "random")
      .mockReturnValueOnce(0.1)
      .mockReturnValueOnce(0.9);

    const wrapper = mount(ComparisonPkDialog, {
      props: {
        show: true,
        comparison: cmp,
        runs: [historyRun1, historyRun2],
        selectedRunIds: [historyRun1.id, historyRun2.id],
      },
      global: { stubs: commonStubs },
    });

    await wrapper.get('[data-testid="toggle-blind-pk-btn"]').trigger("click");
    await flushPromises();

    // 盲评遮罩生效：模型名、Run ID、裁判理由、退化标签均被隐藏
    expect(
      wrapper.find('[data-testid="blind-pk-masked-status"]').exists(),
    ).toBe(true);
    expect(wrapper.text()).not.toContain("DeepSeek-V4");
    expect(wrapper.text()).not.toContain("对比报错泄题理由");
    expect(wrapper.text()).not.toContain("严重退化");

    // 验证 CASE-REG-1 已随机互换：方案 A 显示 candidate 答案，方案 B 显示 baseline 答案
    const slotA = wrapper.get('[data-blind-slot="A"]');
    const slotB = wrapper.get('[data-blind-slot="B"]');
    expect(slotA.text()).toContain("方案 A (盲评已隐藏模型)");
    expect(slotA.text()).toContain("未找到配置");
    expect(slotB.text()).toContain("方案 B (盲评已隐藏模型)");
    expect(slotB.text()).toContain("通过 read_file 读取 config.yaml");

    // 人类盲投选择方案 B（实际归属为 baseline）
    const voteBar = wrapper.get('[data-testid="blind-vote-bar-CASE-REG-1-1"]');
    const voteBtnB = voteBar
      .findAll("button")
      .find((b) => b.text().includes("方案 B 更好"));
    await voteBtnB!.trigger("click");

    // 揭晓结果并还原真实归属
    await wrapper.get('[data-testid="reveal-blind-pk-btn"]').trigger("click");
    await flushPromises();

    const summary = wrapper.get('[data-testid="blind-pk-reveal-summary"]');
    expect(summary.text()).toContain("胜 1 题");
    expect(summary.text()).toContain("对比");
    expect(summary.text()).toContain("胜 0 题");
    expect(wrapper.text()).toContain("对比报错泄题理由");

    randomSpy.mockRestore();
  });
});
