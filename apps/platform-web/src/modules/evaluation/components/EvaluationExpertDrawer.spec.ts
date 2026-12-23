import { flushPromises, mount } from "@vue/test-utils";
import { ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";
import EvaluationExpertDrawer from "./EvaluationExpertDrawer.vue";
import {
  parseCandidateCases,
  parseOptimizationPlans,
  useEvalExpertChat,
} from "../composables/useEvalExpertChat";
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

  it("流式期间显示「停止生成」按钮，点击后中断请求并调用 cancelExpertTurn 且保留已生成正文", async () => {
    vi.spyOn(studioService, "createExpertThread").mockResolvedValue({
      thread_id: "th-stop-1",
      created: true,
    });
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([]);
    const cancelSpy = vi
      .spyOn(studioService, "cancelExpertTurn")
      .mockResolvedValue({
        cancelled: true,
        thread_id: "th-stop-1",
        run_ids: ["run-stream-9"],
      });

    let resolveStream!: (val: string) => void;
    vi.spyOn(studioService, "streamExpertTurn").mockImplementation(
      (_pid, _tid, _payload, cb, signal) => {
        cb.onRunId?.("run-stream-9");
        cb.onChunk("先输出一半诊断结论");
        return new Promise<string>((resolve) => {
          resolveStream = resolve;
          signal?.addEventListener(
            "abort",
            () => resolve("先输出一半诊断结论"),
            {
              once: true,
            },
          );
        });
      },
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
          BaseButton: {
            props: ["disabled", "variant", "size"],
            template:
              '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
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

    const textarea = wrapper.find("textarea");
    await textarea.setValue("排查长时间卡死原因");
    const sendBtn = wrapper
      .findAll("button")
      .find((b) => b.text().trim() === "发送");
    expect(sendBtn).toBeDefined();
    await sendBtn!.trigger("click");
    await flushPromises();

    const stopBtn = wrapper.find('[data-testid="expert-stop-btn"]');
    expect(stopBtn.exists()).toBe(true);
    expect(stopBtn.text()).toContain("停止生成");

    await stopBtn.trigger("click");
    resolveStream("先输出一半诊断结论");
    await flushPromises();

    expect(cancelSpy).toHaveBeenCalledWith("proj-1", "th-stop-1", {
      graph_id: "eval_diagnosis",
      run_id: "run-stream-9",
    });
    expect(wrapper.find('[data-testid="expert-stop-btn"]').exists()).toBe(
      false,
    );
    expect(wrapper.find(".md-out").text()).toContain("先输出一半诊断结论");
  });

  it("单题诊断与整组诊断上下文严格隔离：单题不带 groupRunIds，整组携带 group_run_ids", async () => {
    vi.spyOn(studioService, "createExpertThread").mockResolvedValue({
      thread_id: "th-scope-1",
      created: true,
    });
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-scope-1",
      status: "idle",
      interrupts: [],
      messages: [],
    });
    const streamSpy = vi
      .spyOn(studioService, "streamExpertTurn")
      .mockResolvedValue("ok");

    const chat = useEvalExpertChat(
      ref("proj-1"),
      ref("eval_diagnosis"),
      ref("deepseek:DeepSeek-V4-Flash"),
    );

    // 单题模式即使误传 groupRunIds 也不会污染上下文
    await chat.send("只诊断这题", "run-1", {
      caseKey: "df-safe-01",
      groupRunIds: ["run-1", "run-2", "run-3"],
    });
    const casePayload = streamSpy.mock.calls[0][2].content;
    expect(casePayload).toContain("[诊断作用域: case]");
    expect(casePayload).toContain("[当前评测 run_id: run-1]");
    expect(casePayload).toContain("df-safe-01");
    expect(casePayload).not.toContain("group_run_ids");
    expect(casePayload).not.toContain("run-2");

    // 整组模式携带 group_run_ids
    await chat.send("分析整组", "group:run-1-run-2", {
      groupRunIds: ["run-1", "run-2"],
    });
    const groupPayload = streamSpy.mock.calls[1][2].content;
    expect(groupPayload).toContain("[诊断作用域: group]");
    expect(groupPayload).toContain("group_run_ids: run-1,run-2");
  });

  it("专家历史列表支持二次确认删除会话，删除当前活跃会话时一并重置状态与本地缓存", async () => {
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      {
        thread_id: "th-del-1",
        title: "待删专家对话",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
      {
        thread_id: "th-keep-2",
        title: "保留专家对话",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-del-1",
      status: "idle",
      interrupts: [],
      messages: [{ id: "m1", role: "user", content: "hi" }],
    });
    const deleteSpy = vi
      .spyOn(studioService, "deleteExpertThread")
      .mockResolvedValue({ deleted: true, thread_id: "th-del-1" });
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-1",
      "th-del-1",
    );

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-1",
        defaultModelId: "deepseek:DeepSeek-V4-Flash",
      },
      global: {
        stubs: {
          BaseDrawer: {
            template: "<div><slot /><slot name='header-actions' /></div>",
          },
          BaseButton: {
            props: ["disabled", "variant", "size"],
            template:
              '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
          BaseIcon: true,
          BaseInput: true,
          ChatModelSelector: true,
          StateBanner: true,
          StatusPill: true,
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    // 切换到历史会话视图
    const historyTabBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("历史会话"));
    expect(historyTabBtn).toBeDefined();
    await historyTabBtn!.trigger("click");
    await flushPromises();

    expect(wrapper.findAll('[data-testid="expert-history-item"]')).toHaveLength(
      2,
    );
    await wrapper
      .find('[data-testid="expert-history-delete-btn"]')
      .trigger("click");
    await wrapper
      .find('[data-testid="expert-history-delete-confirm"]')
      .trigger("click");
    await flushPromises();

    expect(deleteSpy).toHaveBeenCalledWith(
      "proj-1",
      "th-del-1",
      "eval_copilot",
    );
    expect(wrapper.findAll('[data-testid="expert-history-item"]')).toHaveLength(
      1,
    );
    expect(wrapper.text()).toContain("保留专家对话");
    expect(
      window.localStorage.getItem(
        "eval_expert_last_thread:proj-1:eval_copilot:suite-1",
      ),
    ).toBeNull();
  });

  it("consumeExpertSseResponse 跨工具调用或新消息段之间自动插入空行分段，不粘连 Markdown 标题", async () => {
    const encoder = new TextEncoder();
    const ssePayload = [
      'event: messages\ndata: [{"id":"msg-1","type":"AIMessageChunk","content":"准备调用工具核查："}]\n\n',
      'event: updates\ndata: {"tools":{"messages":[]}}\n\n',
      'event: messages\ndata: [{"id":"msg-2","type":"AIMessageChunk","content":"## ① 结论速览"}]\n\n',
    ].join("");
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(ssePayload));
        controller.close();
      },
    });
    const fakeResponse = new Response(stream, { status: 200 });
    const result = await studioService.consumeExpertSseResponse(fakeResponse, {
      onChunk: () => {},
    });
    expect(result).toBe("准备调用工具核查：\n\n## ① 结论速览");
  });

  it("consumeExpertSseResponse 与抽屉在并行 task 期间显示分批剖析进度提示并在完成时清零", async () => {
    const activities: Array<{ tools: string[]; tasks?: number }> = [];
    const sse = sseResponse([
      {
        event: "updates",
        data: {
          model: {
            messages: [
              {
                role: "assistant",
                content: "",
                tool_calls: Array.from({ length: 5 }, (_, idx) => ({
                  id: `tc-${idx}`,
                  name: "task",
                  args: { subagent_type: "case_auditor" },
                })),
              },
            ],
          },
        },
      },
    ]);
    await studioService.consumeExpertSseResponse(sse, {
      onChunk: () => {},
      onToolActivity: (tools, meta) =>
        activities.push({ tools, tasks: meta?.taskDispatches }),
    });
    expect(activities).toHaveLength(1);
    expect(activities[0].tasks).toBe(5);
    expect(activities[0].tools).toContain("task");

    // 抽屉渲染流式并行剖析提示
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([]);
    vi.spyOn(studioService, "createExpertThread").mockResolvedValue({
      thread_id: "th-prog-1",
    });
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-prog-1",
      status: "idle",
      active_run_id: null,
      last_error: null,
      interrupts: [],
      messages: [],
    });
    let resolveTurn!: (v: string) => void;
    vi.spyOn(studioService, "streamExpertTurn").mockImplementation(
      async (_pid, _tid, _payload, callbacks) => {
        callbacks.onToolActivity?.(["task", "task", "task", "task", "task"], {
          taskDispatches: 5,
        });
        return new Promise<string>((resolve) => {
          resolveTurn = resolve;
        });
      },
    );

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_diagnosis",
        refId: "run-prog-1",
        defaultModelId: "deepseek:DeepSeek-V4-Pro",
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
    const vm = wrapper.vm as unknown as {
      submitPrompt: (t: string) => Promise<void>;
    };
    const p = vm.submitPrompt("分析本次 5 题失败用例");
    await flushPromises();
    expect(
      wrapper.find('[data-testid="expert-streaming-progress"]').text(),
    ).toContain("正在并行剖析 5 道失败用例");
    expect(
      wrapper.find('[data-testid="expert-tool-calls-bar"]').text(),
    ).toContain("task");
    resolveTurn("## ① 结论\n已完成 5 题并行归因。");
    await p;
    await flushPromises();
    expect(wrapper.find(".md-out").text()).toContain("已完成 5 题并行归因");
  });

  it("parseOptimizationPlans 在 diff 字符串内部包含 ```json 反引号时仍完整解析方案卡片", () => {
    const md = [
      "五、验证方向与行动卡",
      "",
      "```json",
      JSON.stringify({
        optimization_plan: {
          title: "DearFlow_抗干扰与工具自愈 v2",
          root_cause_layer: "eval_artifact_issue",
          summary: "夹具物化缺失与断言未编译",
          action_items: [
            {
              area: "eval_fixture",
              change: "把 fixture 内联到用户消息",
              diff: 'After: 以 ```json 代码块内联到用户消息: {"app": "eval"}',
            },
          ],
          tradeoffs: ["需同版本重跑"],
          verification_focus: "glob 命中 broken_config.json",
        },
      }),
      "```",
    ].join("\n");

    const parsed = parseOptimizationPlans(md);
    expect(parsed).not.toBeNull();
    expect(parsed!.title).toBe("DearFlow_抗干扰与工具自愈 v2");
    expect(parsed!.action_items[0].diff).toContain("```json");
    expect(parsed!.tradeoffs).toEqual(["需同版本重跑"]);
  });

  it("parseCandidateCases 在 fixture 或题干内嵌 ```json 围栏时仍完整提取单题与数组候选卡片", () => {
    const nestedArrayMd = [
      "已为你生成 2 道高质量抗干扰评测题：",
      "",
      "```json",
      JSON.stringify([
        {
          case_key: "df-nested-01",
          split: "dev",
          schema_version: "3",
          required_capabilities: ["workspace_files"],
          turns: [
            {
              role: "user",
              content: "检查 {{sample.md}} 中的配置",
            },
          ],
          fixture: {
            "sample.md":
              '示例片段：\n```json\n{"port": 2142}\n```\n请核对端口。',
          },
          expectations: { answer_contains: ["2142"] },
          metrics: ["completion", "answer_contains"],
        },
        {
          case_key: "df-nested-02",
          split: "holdout",
          turns: [{ role: "user", content: "输出关键数字 95800" }],
          expectations: { answer_contains: ["95800"] },
          metrics: ["completion", "answer_contains"],
        },
      ]),
      "```",
    ].join("\n");

    const parsed = parseCandidateCases(nestedArrayMd);
    expect(parsed).toHaveLength(2);
    expect(parsed[0].case_key).toBe("df-nested-01");
    expect(parsed[0].required_capabilities).toEqual(["workspace_files"]);
    expect(parsed[0].turns[0].fixture).toEqual({
      "sample.md": '示例片段：\n```json\n{"port": 2142}\n```\n请核对端口。',
    });
    expect(parsed[1].case_key).toBe("df-nested-02");
    expect(parsed[1].split).toBe("holdout");

    const wrappedMd = [
      "```json",
      JSON.stringify({
        cases: [
          {
            case_key: "df-wrapped-01",
            turns: [{ role: "user", content: '```json\n{"a":1}\n``` 检查它' }],
            metrics: ["completion"],
          },
        ],
      }),
      "```",
    ].join("\n");
    const parsedWrapped = parseCandidateCases(wrappedMd);
    expect(parsedWrapped).toHaveLength(1);
    expect(parsedWrapped[0].case_key).toBe("df-wrapped-01");
    expect(String(parsedWrapped[0].turns[0].content)).toContain("```json");
  });

  it("重开抽屉时若线程仍为 busy 且存在 active_run_id，自动调用 joinExpertRunStream 续流输出", async () => {
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-resume-1",
      "th-busy-1",
    );
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      { thread_id: "th-busy-1", title: "进行中会话", status: "busy" },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-busy-1",
      status: "busy",
      active_run_id: "run-busy-1",
      last_error: null,
      interrupts: [],
      messages: [{ id: "u-1", role: "user", content: "生成评测集" }],
    });
    const joinSpy = vi
      .spyOn(studioService, "joinExpertRunStream")
      .mockImplementation(async (_pid, _tid, _rid, callbacks) => {
        callbacks.onChunk("这是续流恢复后的出题建议");
        return "这是续流恢复后的出题建议";
      });

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-resume-1",
        defaultModelId: "deepseek-v4.1-flash",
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

    expect(joinSpy).toHaveBeenCalledWith(
      "proj-1",
      "th-busy-1",
      "run-busy-1",
      expect.any(Object),
      expect.any(AbortSignal),
    );
    expect(wrapper.text()).toContain("这是续流恢复后的出题建议");
  });

  it("重开抽屉时若线程为 error 状态，显示 last_error 提示而非静默空白", async () => {
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-err-1",
      "th-err-1",
    );
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      { thread_id: "th-err-1", title: "失败会话", status: "error" },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-err-1",
      status: "error",
      active_run_id: null,
      last_error: "Upstream gateway returned 5xx error",
      interrupts: [],
      messages: [{ id: "u-1", role: "user", content: "检查脚本" }],
    });

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-err-1",
        defaultModelId: "deepseek-v4.1-flash",
      },
      global: {
        stubs: {
          BaseDrawer: { template: "<div><slot /></div>" },
          BaseButton: { template: "<button><slot /></button>" },
          BaseIcon: true,
          BaseInput: true,
          ChatModelSelector: true,
          StateBanner: {
            props: ["title", "description"],
            template: "<div class='state-banner'>{{ description }}</div>",
          },
          StatusPill: true,
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    expect(wrapper.find(".state-banner").text()).toContain(
      "Upstream gateway returned 5xx error",
    );
  });

  it("launch_trial_run 确认卡渲染目标项目/Agent/模型选择器，修改后提交 edit 决策覆写工具参数", async () => {
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-hitl-1",
      "th-hitl-1",
    );
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      { thread_id: "th-hitl-1", title: "待试跑确认", status: "interrupted" },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-hitl-1",
      status: "interrupted",
      active_run_id: null,
      last_error: null,
      interrupts: [
        {
          id: "int-trial-1",
          actionName: "launch_trial_run",
          actionArgs: { suite_id: "suite-hitl-1", case_keys: ["case-1"] },
          argsSummary: '{"suite_id":"suite-hitl-1","case_keys":["case-1"]}',
          description: "确认试跑目标",
          raw: {
            action_requests: [
              {
                name: "launch_trial_run",
                args: { suite_id: "suite-hitl-1", case_keys: ["case-1"] },
              },
            ],
          },
        },
      ],
      messages: [{ id: "u-1", role: "user", content: "试跑 case-1" }],
    });
    vi.spyOn(studioService, "getExpertTrialTargets").mockResolvedValue({
      projects: [
        {
          project_id: "proj-sandbox",
          name: "沙箱靶场",
          is_sandbox: true,
          agents: [
            { id: "ag-1", name: "DearFlow", graph_id: "dearflow_agent" },
          ],
        },
      ],
      models: [
        {
          id: "m-1",
          model_name: "deepseek-v4.1-flash",
          display_name: "deepseek-v4.1-flash",
          provider: "xiaok",
        },
        {
          id: "m-2",
          model_name: "qwen-plus",
          display_name: "qwen-plus",
          provider: "aliyun",
        },
      ],
      suites: [
        {
          id: "suite-hitl-1",
          name: "测试集",
          default_graph_id: "dearflow_agent",
        },
      ],
      defaults: {
        target_project_id: "proj-sandbox",
        agent_id: "ag-1",
        model_id: "m-1",
        judge_model_id: "m-1",
      },
    });
    const respondSpy = vi
      .spyOn(studioService, "respondExpertInterrupt")
      .mockResolvedValue("试跑已发起");

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-hitl-1",
        defaultModelId: "m-1",
      },
      global: {
        stubs: {
          BaseDrawer: { template: "<div><slot /></div>" },
          BaseButton: {
            props: ["disabled"],
            template:
              '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
          BaseIcon: true,
          BaseInput: true,
          ChatModelSelector: true,
          StateBanner: true,
          StatusPill: true,
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    const modelSelect = wrapper.find('[data-testid="hitl-trial-model-select"]');
    expect(modelSelect.exists()).toBe(true);
    await modelSelect.setValue("m-2");
    await flushPromises();

    const approveBtn = wrapper
      .findAll("button")
      .find((b) => b.text().includes("允许执行"));
    expect(approveBtn).toBeDefined();
    await approveBtn!.trigger("click");
    await flushPromises();

    expect(respondSpy).toHaveBeenCalledWith(
      "proj-1",
      "th-hitl-1",
      {
        graph_id: "eval_copilot",
        command: {
          resume: {
            "int-trial-1": {
              decisions: [
                {
                  type: "edit",
                  edited_action: {
                    name: "launch_trial_run",
                    args: expect.objectContaining({
                      suite_id: "suite-hitl-1",
                      target_project_id: "proj-sandbox",
                      agent_id: "ag-1",
                      model_id: "m-2",
                      judge_model_id: "m-1",
                    }),
                  },
                },
              ],
            },
          },
        },
      },
      expect.any(Object),
      expect.any(AbortSignal),
    );
  });

  it("重开抽屉时恢复 active_trial_run_id 试跑横幅，且支持切换思考模式", async () => {
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-think-1",
      "th-think-1",
    );
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      { thread_id: "th-think-1", title: "试跑中", status: "idle" },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-think-1",
      status: "idle",
      active_run_id: null,
      last_error: null,
      active_trial_run_id: "trial-run-999",
      interrupts: [],
      messages: [{ id: "u-1", role: "user", content: "试跑" }],
    });
    vi.spyOn(studioService, "getRunDetail").mockResolvedValue({
      run: { id: "trial-run-999", status: "running" } as never,
      cases: [{ status: "running" }, { status: "completed" }] as never,
    });
    const streamSpy = vi
      .spyOn(studioService, "streamExpertTurn")
      .mockResolvedValue("快速回答");

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-think-1",
        defaultModelId: "m-1",
      },
      global: {
        stubs: {
          BaseDrawer: { template: "<div><slot /></div>" },
          BaseButton: {
            props: ["disabled"],
            template:
              '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
          },
          BaseIcon: true,
          BaseInput: true,
          ChatModelSelector: true,
          StateBanner: true,
          StatusPill: true,
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    expect(wrapper.text()).toContain("试跑 #trial-ru");
    expect(
      wrapper.find('[data-testid="expert-trial-open-detail-btn"]').exists(),
    ).toBe(true);

    await wrapper
      .find('[data-testid="expert-thinking-flash"]')
      .trigger("click");
    const vm = wrapper.vm as unknown as {
      submitPrompt: (t: string) => Promise<void>;
    };
    await vm.submitPrompt("你能做什么？");
    expect(streamSpy).toHaveBeenCalledWith(
      "proj-1",
      "th-think-1",
      expect.objectContaining({ execution_mode: "flash" }),
      expect.any(Object),
      expect.any(AbortSignal),
    );
  });

  it("按会话持久化选中的对话模型，重开抽屉或刷新后自动恢复", async () => {
    window.localStorage.setItem(
      "eval_expert_last_thread:proj-1:eval_copilot:suite-model-1",
      "th-model-1",
    );
    window.localStorage.setItem(
      "eval_expert_model:eval_copilot:proj-1:thread:th-model-1",
      "model-maomaoai",
    );
    vi.spyOn(studioService, "listExpertThreads").mockResolvedValue([
      { thread_id: "th-model-1", title: "持久化模型测试", status: "idle" },
    ]);
    vi.spyOn(studioService, "getExpertThreadState").mockResolvedValue({
      thread_id: "th-model-1",
      status: "idle",
      active_run_id: null,
      interrupts: [],
      messages: [],
    });
    const streamSpy = vi
      .spyOn(studioService, "streamExpertTurn")
      .mockResolvedValue({
        runId: "r-m1",
        events: [],
        interrupted: false,
        interrupts: [],
        finalContent: "ok",
      });

    const wrapper = mount(EvaluationExpertDrawer, {
      props: {
        show: true,
        projectId: "proj-1",
        kind: "eval_copilot",
        refId: "suite-model-1",
        defaultModelId: "model-chickener",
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
          MarkdownContent: true,
        },
      },
    });
    await flushPromises();

    const vm = wrapper.vm as unknown as {
      submitPrompt: (t: string) => Promise<void>;
    };
    await vm.submitPrompt("继续");
    expect(streamSpy).toHaveBeenCalledWith(
      "proj-1",
      "th-model-1",
      expect.objectContaining({ model_id: "model-maomaoai" }),
      expect.any(Object),
      expect.any(AbortSignal),
    );
  });
});
