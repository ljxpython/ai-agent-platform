import { flushPromises, mount } from "@vue/test-utils";
import { ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EvaluationExpertDrawer from "./EvaluationExpertDrawer.vue";
import { useEvalExpertChat } from "../composables/useEvalExpertChat";
import * as studioService from "@/services/evaluation/studio";

vi.mock("@/stores/auth", () => ({ useAuthStore: () => ({ userAvatar: "" }) }));

function sseResponse(
  events: Array<{ event: string; data: unknown }>,
): Response {
  const payload = events
    .map((e) => `event: ${e.event}\ndata: ${JSON.stringify(e.data)}\n\n`)
    .join("");
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(payload));
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  });
}

describe("评测双专家工业级流式推理与抽屉渲染", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("分离 <think> 与 reasoning_content 推理流，且 values 不覆盖已流式片段或回放旧轮", async () => {
    const resp = sseResponse([
      {
        event: "values",
        data: {
          messages: [
            { role: "human", content: "第一轮问题" },
            { role: "ai", content: "第一轮旧答案" },
            { role: "human", content: "第二轮追问" },
          ],
        },
      },
      {
        event: "messages",
        data: [
          {
            role: "ai",
            delta: { text: "<think>正在核对 Span 耗时" },
            additional_kwargs: { reasoning_content: "补充思考" },
          },
        ],
      },
      {
        event: "messages",
        data: [
          {
            role: "ai",
            delta: { text: "</think>结论：TTFT 过高源于冷启动。" },
          },
        ],
      },
      {
        event: "values",
        data: {
          messages: [
            { role: "human", content: "第一轮问题" },
            { role: "ai", content: "第一轮旧答案" },
            { role: "human", content: "第二轮追问" },
            { role: "ai", content: "截断后的兜底值" },
          ],
        },
      },
    ]);

    const chunks: Array<{ text: string; reasoning?: string }> = [];
    const finalText = await studioService.consumeExpertSseResponse(resp, {
      onChunk: (text, reasoning) => chunks.push({ text, reasoning }),
    });

    expect(chunks[0]?.text ?? "").not.toContain("第一轮旧答案");
    expect(finalText).toBe("结论：TTFT 过高源于冷启动。");
    const last = chunks[chunks.length - 1];
    expect(last?.reasoning).toContain("正在核对 Span 耗时");
    expect(last?.reasoning).toContain("补充思考");
  });

  it("忽略 LangChain content-block-finish 生命周期重复帧，只消费 delta 增量", async () => {
    const resp = sseResponse([
      {
        event: "messages",
        data: [{ event: "message-start", role: "assistant", id: "ai-1" }],
      },
      {
        event: "messages",
        data: [
          {
            event: "content-block-start",
            index: 0,
            content: { type: "reasoning", reasoning: "" },
          },
        ],
      },
      {
        event: "messages",
        data: [
          {
            event: "content-block-delta",
            index: 0,
            delta: { type: "reasoning-delta", reasoning: "先检查工具列表" },
          },
        ],
      },
      {
        event: "messages",
        data: [
          {
            event: "content-block-finish",
            index: 0,
            content: { type: "reasoning", reasoning: "先检查工具列表" },
          },
        ],
      },
      {
        event: "messages",
        data: [
          {
            event: "content-block-delta",
            index: 1,
            delta: { type: "text-delta", text: "考题草稿如下。" },
          },
        ],
      },
      {
        event: "messages",
        data: [
          {
            event: "content-block-finish",
            index: 1,
            content: { type: "text", text: "考题草稿如下。" },
          },
        ],
      },
      {
        event: "messages",
        data: [{ event: "message-finish" }],
      },
    ]);

    let lastReasoning = "";
    const finalText = await studioService.consumeExpertSseResponse(resp, {
      onChunk: (_text, reasoning) => {
        if (reasoning) lastReasoning = reasoning;
      },
    });
    expect(finalText).toBe("考题草稿如下。");
    expect(lastReasoning).toBe("先检查工具列表");
  });

  it("respondInterrupt 恢复诊断会话时解析 optimizationPlan", async () => {
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-diag-1",
      status: "idle",
      interrupts: [],
      messages: [],
    });
    const planJson = JSON.stringify({
      optimization_plan: {
        title: "压缩工具输出",
        root_cause_layer: "reasoning_gap",
        summary: "长输出占用过多上下文",
        action_items: [{ area: "tool", change: "启用摘要裁剪" }],
        tradeoffs: [],
      },
    });
    vi.spyOn(studioService, "respondExpertInterrupt").mockImplementation(
      async (_pid, _tid, _payload, cb) => {
        const text = `改造建议如下：\n\`\`\`json\n${planJson}\n\`\`\``;
        cb.onChunk(text, "推理：定位长输出问题");
        return text;
      },
    );

    const chat = useEvalExpertChat(
      ref("proj-1"),
      ref("eval_diagnosis"),
      ref("deepseek:DeepSeek-V4-Flash"),
    );
    chat.threadId.value = "th-diag-1";
    chat.pendingInterrupts.value = [
      {
        id: "int-1",
        actionName: "tool",
        argsSummary: "{}",
        description: "confirm",
        raw: { action_requests: [{}] },
      },
    ];

    await chat.respondInterrupt("approve");
    const last = chat.messages.value[chat.messages.value.length - 1];
    expect(last?.reasoning).toBe("推理：定位长输出问题");
    expect(last?.optimizationPlan?.title).toBe("压缩工具输出");
  });

  it("EvaluationExpertDrawer 使用共享 ReasoningCollapse 折叠展示思考过程", async () => {
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      {
        thread_id: "th-draw-1",
        title: "诊断会话",
        created_at: "2026-11-29T00:00:00Z",
        updated_at: "2026-11-29T00:00:00Z",
      },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-draw-1",
      status: "idle",
      interrupts: [],
      messages: [
        {
          id: "a-1",
          role: "assistant",
          reasoning: "内部多步链路归因推导",
          content: "正式诊断结论：模型流式中断。",
        },
      ],
    });
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_diagnosis:run-1",
      "th-draw-1",
    );

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_diagnosis",
        refId: "run-1",
        defaultModelId: "deepseek:DeepSeek-V4-Flash",
      },
      global: {
        stubs: {
          BaseDrawer: { template: "<div><slot /></div>" },
          BaseButton: { template: "<button><slot /></button>" },
          BaseIcon: true,
          BaseInput: true,
          ChatModelSelector: true,
          StateBanner: true,
          StatusPill: true,
          MarkdownContent: {
            props: ["content"],
            template: "<div class='md-out'>{{ content }}</div>",
          },
        },
      },
    });
    await flushPromises();
    expect(wrapper.find("details").exists()).toBe(true);
    expect(wrapper.find("details").text()).toContain("内部多步链路归因推导");
    expect(wrapper.find(".md-out").text()).toBe("正式诊断结论：模型流式中断。");
  });

  it("模型选择器位于发送按钮左侧，且存在 threadId 时支持打开专家对话 Trace", async () => {
    const langfuseMod = await import("@/services/observability/langfuse-url");
    vi.spyOn(langfuseMod, "isTracingEnabled").mockReturnValue(true);
    vi.spyOn(langfuseMod, "fetchThreadTraces").mockResolvedValue({
      experimentId: "18",
      traces: [
        {
          requestId: "tr-expert-1",
          timestampMs: 1000,
          sessionId: "th-trace-1",
        },
      ],
    });
    const popupMock = {
      location: { href: "" },
      close: vi.fn(),
    } as unknown as Window;
    const openSpy = vi.spyOn(window, "open").mockReturnValue(popupMock);

    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      {
        thread_id: "th-trace-1",
        title: "诊断会话",
        created_at: "2026-11-29T00:00:00Z",
        updated_at: "2026-11-29T00:00:00Z",
      },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-trace-1",
      status: "idle",
      interrupts: [],
      messages: [],
    });
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_diagnosis:run-trace-1",
      "th-trace-1",
    );

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_diagnosis",
        refId: "run-trace-1",
        defaultModelId: "deepseek:DeepSeek-V4-Flash",
        models: [
          {
            id: "deepseek:DeepSeek-V4-Flash",
            model: "deepseek-v4.1-flash",
            display_name: "DeepSeek Flash",
            provider: "xiaok",
            api_style: "openai-compatible",
            base_url: "https://example.com/v1",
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
          },
          BaseButton: {
            template:
              "<button class='base-btn' @click=\"$emit('click')\"><slot /></button>",
          },
          BaseIcon: true,
          ChatModelSelector: {
            template: "<div data-testid='mock-model-selector' />",
          },
          StateBanner: true,
          StatusPill: true,
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    // 验证模型选择器在发送按钮左侧（同处右侧操作组）
    const actionHtml = wrapper.find(".ml-auto").html();
    expect(actionHtml.indexOf("mock-model-selector")).toBeGreaterThan(-1);
    expect(actionHtml.indexOf("发送")).toBeGreaterThan(
      actionHtml.indexOf("mock-model-selector"),
    );

    // 验证 Trace 跳转按钮解析真实 experimentId
    const traceBtn = wrapper.find('[data-testid="expert-trace-link-btn"]');
    expect(traceBtn.exists()).toBe(true);
    await traceBtn.trigger("click");
    await flushPromises();
    expect(openSpy).toHaveBeenCalledWith("about:blank", "_blank");
    expect(popupMock.opener).toBeNull();
    expect(popupMock.location.href).toContain(
      "#/experiments/18/traces/tr-expert-1",
    );
  });

  it("SSE 断流误报 Runtime execution failed 时自动从 Checkpoint 回捞完整回复并清除报错", async () => {
    vi.spyOn(studioService, "createExpertThread").mockResolvedValue({
      thread_id: "th-recover-1",
      created: true,
    });
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([]);
    vi.spyOn(studioService, "streamExpertTurn").mockImplementation(
      async (_pid, _tid, _payload, cb) => {
        cb.onChunk("我先确认当前评测上下文。", "思考 12815 字");
        throw new Error("Runtime execution failed");
      },
    );
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-recover-1",
      status: "idle",
      interrupts: [],
      messages: [
        { id: "u-1", role: "user", content: "帮我诊断一下这个题目" },
        { id: "a-1", role: "assistant", content: "我先确认当前评测上下文。" },
        {
          id: "a-2",
          role: "assistant",
          content: "一、定性与证据锚点：后台已完成完整诊断。",
        },
      ],
    });

    const chat = useEvalExpertChat(
      ref("proj-1"),
      ref("eval_diagnosis"),
      ref("deepseek:DeepSeek-V4-Flash"),
    );

    await chat.send("帮我诊断一下这个题目", "run-1");

    expect(chat.error.value).toBe("");
    expect(chat.streaming.value).toBe(false);
    expect(chat.messages.value.map((m) => m.content)).toContain(
      "一、定性与证据锚点：后台已完成完整诊断。",
    );
  });
});
