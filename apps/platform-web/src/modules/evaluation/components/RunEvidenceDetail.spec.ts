import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import RunEvidenceDetail from "./RunEvidenceDetail.vue";

vi.mock("@/services/observability/langfuse-url", () => ({
  buildMlflowTraceUrl: () => null,
  fetchThreadTraces: vi.fn().mockResolvedValue([]),
  getProjectExperimentId: vi.fn().mockResolvedValue(null),
}));

function makeActiveRun() {
  return {
    id: "run-12345678-abcd",
    suite_id: "suite-1",
    suite_name: "Test Suite",
    status: "completed",
    mode: "single_turn",
    total_cases: 1,
    passed_cases: 0,
    failed_cases: 1,
    error_cases: 0,
    created_at: "2026-12-02T00:00:00Z",
    metrics_summary: {},
  } as any;
}

function makeRunCase(results: Record<string, unknown>) {
  return {
    id: "rc-1",
    run_id: "run-12345678-abcd",
    case_key: "gaia-val-1",
    status: "failed",
    passed: false,
    score: 0,
    duration_ms: 1000,
    ttft_ms: 500,
    case_snapshot: {
      mode: "single_turn",
      input_prompt: "test prompt",
    },
    results,
  } as any;
}

async function mountAndExpand(results: Record<string, unknown>) {
  const wrapper = mount(RunEvidenceDetail, {
    props: {
      activeRun: makeActiveRun(),
      runCases: [makeRunCase(results)],
    },
    global: {
      stubs: {
        BaseButton: { template: "<button><slot /></button>" },
        BaseInput: { template: "<div />" },
        BaseSelect: { template: "<div />" },
        MetricCard: { template: "<div><slot /></div>" },
        StatusPill: { template: "<span><slot /></span>" },
        FixturePreviewList: { template: "<div />" },
      },
    },
  });
  const toggleBtn = wrapper
    .findAll("button")
    .find((b) => b.text().includes("白盒证据详情"));
  if (toggleBtn) {
    await toggleBtn.trigger("click");
  }
  return wrapper;
}

describe("RunEvidenceDetail transcript & final_answer rendering", () => {
  it("renders full user message beyond 400 chars and avoids duplicating identical final_answer", async () => {
    const longUserMessage = "U".repeat(450) + "_TAIL_MARKER";
    const assistantReply =
      "The botanical fruits are excluded. FINAL ANSWER: broccoli";
    const wrapper = await mountAndExpand({
      transcript: [
        { role: "user", content: longUserMessage },
        { role: "assistant", content: assistantReply },
      ],
      final_answer: assistantReply,
    });

    const text = wrapper.text();
    expect(text).toContain("_TAIL_MARKER");
    expect(text.split(assistantReply).length - 1).toBe(1);
    wrapper.unmount();
  });

  it("renders final_answer as fallback when transcript is empty", async () => {
    const wrapper = await mountAndExpand({
      transcript: [],
      final_answer: "Only final answer content",
    });

    expect(wrapper.text()).toContain("Only final answer content");
    wrapper.unmount();
  });

  it("renders final_answer when it differs from last assistant turn", async () => {
    const wrapper = await mountAndExpand({
      transcript: [
        { role: "user", content: "hi" },
        { role: "assistant", content: "intermediate reply" },
      ],
      final_answer: "summarized final answer",
    });

    const text = wrapper.text();
    expect(text).toContain("intermediate reply");
    expect(text).toContain("summarized final answer");
    wrapper.unmount();
  });
});
