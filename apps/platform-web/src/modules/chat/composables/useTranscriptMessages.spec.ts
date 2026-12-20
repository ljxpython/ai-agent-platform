import { effectScope, shallowRef } from "vue";
import { AIMessage, HumanMessage } from "@langchain/core/messages";
import type { AnyStream } from "@langchain/vue";
import { expect, it, vi } from "vitest";

type Event = {
  method: string;
  params: { namespace: string[]; data: Record<string, unknown> };
};
const hooks = vi.hoisted(() => ({ onEvent: (_event: Event) => {} }));
vi.mock("@langchain/vue", () => ({
  useMessages: (stream: { messages: unknown }) => stream.messages,
  useChannelEffect: (
    _stream: unknown,
    _channels: unknown,
    options: { onEvent: typeof hooks.onEvent },
  ) => {
    hooks.onEvent = options.onEvent;
  },
}));
import { useTranscriptMessages } from "./useTranscriptMessages";

it("accepts changed values with identical IDs and message counts during a run", () => {
  const stream = {
    messages: shallowRef([]),
    values: shallowRef({ messages: [] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const messages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    for (const content of ["partial", "complete answer", "edited shorter"]) {
      hooks.onEvent({
        method: "values",
        params: {
          namespace: [],
          data: {
            messages: [{ type: "ai", id: "same", content }],
          },
        },
      });
      expect(messages.value.map((m) => m.content)).toEqual([content]);
    }
  } finally {
    scope.stop();
  }
});

it("shows child results explicitly promoted to root values, without leaking other child messages", () => {
  const human = new HumanMessage({ id: "u", content: "question" });
  const stream = {
    messages: shallowRef([
      human,
      new AIMessage({ id: "reply", content: "fin" }),
      new AIMessage({ id: "private", content: "PRIVATE" }),
    ]),
    values: shallowRef({ messages: [human] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(
      new Map([["child", { namespace: ["respond:child"] }]]),
    ),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const messages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    for (const id of ["reply", "private"])
      hooks.onEvent({
        method: "messages",
        params: {
          namespace: ["respond:child"],
          data: { event: "message-start", id },
        },
      });
    hooks.onEvent({
      method: "values",
      params: { namespace: [], data: { messages: [human] } },
    });
    expect(messages.value.map((message) => message.id)).toEqual(["u"]);
    stream.values.value = {
      messages: [
        human,
        new AIMessage({ id: "reply", content: "final answer" }),
      ],
    };
    expect(messages.value.map((message) => message.id)).toEqual(["u"]);
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: {
          messages: [
            human,
            { type: "ai", id: "reply", content: "final answer" },
          ],
        },
      },
    });
    expect(messages.value.map((message) => message.content)).toEqual([
      "question",
      "final answer",
    ]);
  } finally {
    scope.stop();
  }
});

it("uses exact-scope final values when late replay leaves a partial message", () => {
  const stream = {
    messages: shallowRef([new AIMessage({ id: "left", content: "LEFT" })]),
    values: shallowRef({ messages: [] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const messages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream, ["left:1"]),
    )!;
    hooks.onEvent({
      method: "values",
      params: {
        namespace: ["left:1"],
        data: {
          messages: [
            { type: "ai", id: "left", content: "LEFT_PRIVATE complete" },
          ],
        },
      },
    });
    hooks.onEvent({
      method: "values",
      params: {
        namespace: ["left:1", "nested:2"],
        data: {
          messages: [{ type: "ai", id: "child", content: "CHILD_PRIVATE" }],
        },
      },
    });
    expect(messages.value.map((message) => message.content)).toEqual([
      "LEFT_PRIVATE complete",
    ]);
  } finally {
    scope.stop();
  }
});

it("preserves tool calls and tool messages from execution subgraphs", () => {
  const toolCallMsg = new AIMessage({
    id: "tool-call-1",
    content: "",
    tool_calls: [
      { name: "read_reference", args: { topic: "test" }, id: "call-1" },
    ],
  });
  const stream = {
    messages: shallowRef([toolCallMsg]),
    values: shallowRef({ messages: [] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(
      new Map([["child", { namespace: ["respond:child"] }]]),
    ),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const messages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: ["respond:child"],
        data: { event: "message-start", id: "tool-call-1" },
      },
    });
    expect(messages.value.map((m) => m.id)).toEqual(["tool-call-1"]);
  } finally {
    scope.stop();
  }
});

it("filters out subagent delegated task description HumanMessage from root transcript", () => {
  const userMsg = new HumanMessage({
    id: "user-root",
    content: "请委派 research 分析",
  });
  const taskCallMsg = new AIMessage({
    id: "ai-task-call",
    content: "",
    tool_calls: [
      {
        name: "task",
        args: {
          subagent_type: "research",
          description: "只读分析 /workspace/report.py",
        },
        id: "call-task-1",
      },
    ],
  });
  const subagentHumanMsg = new HumanMessage({
    id: "subagent-input-human",
    content: "只读分析 /workspace/report.py",
  });
  const finalAiMsg = new AIMessage({ id: "ai-final", content: "分析完毕" });

  const stream = {
    messages: shallowRef([userMsg, taskCallMsg, subagentHumanMsg, finalAiMsg]),
    values: shallowRef({ messages: [userMsg, taskCallMsg, finalAiMsg] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(
      new Map([
        [
          "call-task-1",
          {
            id: "call-task-1",
            name: "research",
            namespace: ["tools:subagent-1"],
            taskInput: "只读分析 /workspace/report.py",
          },
        ],
      ]),
    ),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    // Even BEFORE subagent values event arrives (source is undefined), taskInput matches and blocks leakage
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "user-root",
      "ai-task-call",
      "ai-final",
    ]);

    // And after subagent values event arrives (source becomes child namespace), it remains filtered
    hooks.onEvent({
      method: "values",
      params: {
        namespace: ["tools:subagent-1"],
        data: { messages: [subagentHumanMsg] },
      },
    });
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "user-root",
      "ai-task-call",
      "ai-final",
    ]);
  } finally {
    scope.stop();
  }
});

it("filters out subagent internal tool calls and tool messages from root transcript", () => {
  const rootAiTaskMsg = new AIMessage({
    id: "root-task-call",
    content: "正在委派 research 进行分析",
    tool_calls: [
      { name: "task", args: { subagent_type: "research" }, id: "task-call-1" },
    ],
  });
  const subagentToolCallMsg = new AIMessage({
    id: "subagent-ls-call",
    content: "",
    tool_calls: [{ name: "ls", args: { path: "/workspace" }, id: "call-ls-1" }],
  });
  const subagentToolMsg = {
    id: "subagent-ls-result",
    type: "tool" as const,
    content: "report.py  README.md",
    tool_call_id: "call-ls-1",
  };
  const rootAiReplyMsg = new AIMessage({
    id: "root-final-reply",
    content: "只读分析结果：report.py 缺陷",
  });

  const stream = {
    messages: shallowRef([
      rootAiTaskMsg,
      subagentToolCallMsg,
      subagentToolMsg,
      rootAiReplyMsg,
    ]),
    values: shallowRef({ messages: [rootAiTaskMsg, rootAiReplyMsg] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(
      new Map([
        [
          "task-call-1",
          {
            id: "task-call-1",
            name: "research",
            namespace: ["tools:subagent-1"],
          },
        ],
      ]),
    ),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    // Dispatch event indicating subagent tool calls are from ["tools:subagent-1"]
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: ["tools:subagent-1"],
        data: { id: "subagent-ls-call" },
      },
    });
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: ["tools:subagent-1"],
        data: { id: "subagent-ls-result" },
      },
    });

    // Root transcript should only contain root-task-call and root-final-reply, NOT subagent-ls-call or subagent-ls-result!
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "root-task-call",
      "root-final-reply",
    ]);
  } finally {
    scope.stop();
  }
});

it("drops uncommitted timed-out retry AI messages both during streaming and after completion", () => {
  const userMsg = new HumanMessage({
    id: "user-1",
    content: "你喜欢哪一段剧情呢？",
  });
  const abortedAttempt1 = new AIMessage({
    id: "lc_run--retry-1",
    content: "司法岛篇（半截超时废稿1）",
  });
  const abortedAttempt2 = new AIMessage({
    id: "lc_run--retry-2",
    content: "司法岛篇（半截超时废稿2）",
  });
  const finalAttempt3 = new AIMessage({
    id: "lc_run--retry-3",
    content: "司法岛篇（完整回答）",
  });

  const stream = {
    messages: shallowRef([
      userMsg,
      abortedAttempt1,
      abortedAttempt2,
      finalAttempt3,
    ]),
    values: shallowRef({ messages: [userMsg] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    for (const id of [
      "lc_run--retry-1",
      "lc_run--retry-2",
      "lc_run--retry-3",
    ]) {
      hooks.onEvent({
        method: "messages",
        params: { namespace: [], data: { event: "message-start", id } },
      });
    }

    // While still loading, retry-1 and retry-2 are immediately superseded by retry-3
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "user-1",
      "lc_run--retry-3",
    ]);

    // Once the run finishes and values snapshot only contains committed messages
    stream.values.value = { messages: [userMsg, finalAttempt3] };
    hooks.onEvent({
      method: "values",
      params: { namespace: [], data: { messages: [userMsg, finalAttempt3] } },
    });
    stream.isLoading.value = false;
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "user-1",
      "lc_run--retry-3",
    ]);
  } finally {
    scope.stop();
  }
});

it("streams follow-up root AI reasoning and text in real time even when thread has prior subagents", () => {
  const turn1User = new HumanMessage({ id: "u-1", content: "我想学习一下 Go" });
  const turn1Reply = new AIMessage({
    id: "ai-1",
    content: "Go 学习路线已完成",
  });
  const turn2User = new HumanMessage({
    id: "u-2",
    content: "哎，你喜欢什么游戏啊？",
  });
  const turn2StreamingAi = new AIMessage({
    id: "ai-2-streaming",
    content: [
      { type: "reasoning", reasoning: "用户问我喜欢什么游戏..." },
      { type: "text", text: "作为一个 AI，如果非要选的话..." },
    ],
  });

  const stream = {
    messages: shallowRef([turn1User, turn1Reply, turn2User, turn2StreamingAi]),
    values: shallowRef({ messages: [turn1User, turn1Reply, turn2User] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(
      new Map([
        [
          "call-sub-1",
          {
            id: "call-sub-1",
            name: "general-purpose",
            namespace: ["tools:3583a98c-c8e5-c578-6aae-982cf23554dd"],
          },
        ],
      ]),
    ),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    // Root SSE message-start sets source to [] (empty namespace array)
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: { event: "message-start", id: "ai-2-streaming" },
      },
    });

    // Must stream live BEFORE the final values event arrives!
    expect(rootMessages.value.map((m) => m.id)).toEqual([
      "u-1",
      "ai-1",
      "u-2",
      "ai-2-streaming",
    ]);
  } finally {
    scope.stop();
  }
});

it("accumulates and projects reasoning-delta in real time during live stream", () => {
  const userMsg = new HumanMessage({ id: "user-q", content: "请分析" });
  const stream = {
    messages: shallowRef([userMsg]),
    values: shallowRef({ messages: [userMsg] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;

    // 1. message-start
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: { event: "message-start", id: "ai-live-1" },
      },
    });

    // 2. reasoning-delta chunks arriving
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: {
          event: "content-block-delta",
          delta: { type: "reasoning-delta", reasoning: "思考步骤一..." },
        },
      },
    });

    expect(rootMessages.value).toHaveLength(2);
    const streamingMsg1 = rootMessages.value[1] as any;
    expect(streamingMsg1.id).toBe("ai-live-1");
    expect(streamingMsg1.additional_kwargs?.reasoning_content).toBe(
      "思考步骤一...",
    );

    // 3. More reasoning-delta
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: {
          event: "content-block-delta",
          delta: { type: "reasoning-delta", reasoning: " 思考步骤二。" },
        },
      },
    });

    const streamingMsg2 = rootMessages.value[1] as any;
    expect(streamingMsg2.additional_kwargs?.reasoning_content).toBe(
      "思考步骤一... 思考步骤二。",
    );
  } finally {
    scope.stop();
  }
});

it("debounces redundant values frames during live stream and protects live reasoning until final hydration", () => {
  const userMsg = new HumanMessage({ id: "user-1", content: "请分析" });
  const stream = {
    messages: shallowRef([userMsg]),
    values: shallowRef({ messages: [userMsg] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };

  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;

    // Initial values event sets the snapshot
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [userMsg] },
      },
    });

    // Start streaming an AI message with reasoning
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: { event: "message-start", id: "ai-1" },
      },
    });
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: {
          event: "content-block-delta",
          delta: { type: "reasoning-delta", reasoning: "深度推演中..." },
        },
      },
    });

    // Verify reasoning is alive
    expect(rootMessages.value).toHaveLength(2);
    expect(
      (rootMessages.value[1] as any).additional_kwargs?.reasoning_content,
    ).toBe("深度推演中...");

    // Redundant values frame with the exact same messages arrives while streaming (v3 high-frequency step event)
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [userMsg] },
      },
    });

    // Live reasoning should NOT be wiped out by the redundant intermediate values frame
    expect(rootMessages.value).toHaveLength(2);
    expect(
      (rootMessages.value[1] as any).additional_kwargs?.reasoning_content,
    ).toBe("深度推演中...");

    // Now stream completes (isLoading = false) and final values with completed AI message arrives
    stream.isLoading.value = false;
    const finalAiMsg = new AIMessage({
      id: "ai-1",
      content: "推演完成",
      additional_kwargs: { reasoning_content: "深度推演中..." },
    });

    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [userMsg, finalAiMsg] },
      },
    });

    expect(rootMessages.value).toHaveLength(2);
    expect(rootMessages.value[1].content).toBe("推演完成");
    expect(
      (rootMessages.value[1] as any).additional_kwargs?.reasoning_content,
    ).toBe("深度推演中...");
  } finally {
    scope.stop();
  }
});

it("preserves chronological order of snapshot history when stream messages only contains late streaming chunk", () => {
  const userMsg = new HumanMessage({
    id: "user-1",
    content: "请帮我设计一个五子棋网页小游戏",
  });
  const aiMsg = new AIMessage({ id: "ai-1", content: "好，我来为你设计" });
  const stream = {
    messages: shallowRef([aiMsg]),
    values: shallowRef({ messages: [userMsg, aiMsg] }),
    isLoading: shallowRef(true),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    expect(rootMessages.value.map((m) => m.id)).toEqual(["user-1", "ai-1"]);
  } finally {
    scope.stop();
  }
});

it("preserves prior turn text when next turn starts streaming and stream messages degrades prior AI content to reasoning-only", () => {
  const turn1User = new HumanMessage({ id: "u-1", content: "你好" });
  const turn1FullAi = new AIMessage({
    id: "ai-1",
    content: [
      { type: "reasoning", reasoning: "Thinking about greeting..." },
      { type: "text", text: "你好！我是 Dear Agent。" },
    ],
    additional_kwargs: { reasoning_content: "Thinking about greeting..." },
  });
  const turn1DegradedAi = new AIMessage({
    id: "ai-1",
    content: [
      { type: "reasoning", reasoning: "Thinking about greeting..." },
      { type: "text", text: "" },
    ],
    additional_kwargs: { reasoning_content: "Thinking about greeting..." },
  });
  const turn2User = new HumanMessage({ id: "u-2", content: "你叫什么名字" });

  const stream = {
    messages: shallowRef([turn1FullAi]),
    values: shallowRef({ messages: [turn1User, turn1FullAi] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [turn1User, turn1FullAi] },
      },
    });

    // Turn 2 starts: stream.isLoading becomes true and stream.messages temporarily
    // holds a degraded projection of ai-1 (reasoning only, empty text) before turn 2 values arrive
    stream.isLoading.value = true;
    stream.messages.value = [turn1User, turn1DegradedAi, turn2User];

    const ai1 = rootMessages.value.find((m) => m.id === "ai-1");
    expect(ai1).toBeDefined();
    expect(ai1?.content).toEqual([
      { type: "reasoning", reasoning: "Thinking about greeting..." },
      { type: "text", text: "你好！我是 Dear Agent。" },
    ]);
  } finally {
    scope.stop();
  }
});

it("never resurfaces prior turn orphan streamed message after turn 2 starts", () => {
  const turn1User = new HumanMessage({ id: "u-1", content: "核对合同" });
  const turn1Streamed = new AIMessage({
    id: "lc_run--turn1",
    content: "第一轮合同核对正文",
  });
  const turn1Committed = new AIMessage({
    id: "ai-1",
    content: "第一轮合同核对正文",
  });
  const turn2User = new HumanMessage({
    id: "u-2",
    content: "第 3 处非红线变更是什么",
  });

  const stream = {
    messages: shallowRef<BaseMessage[]>([
      turn1User,
      turn1Committed,
      turn1Streamed,
    ]),
    values: shallowRef({ messages: [turn1User, turn1Committed] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;

    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: { event: "message-start", id: "lc_run--turn1" },
      },
    });
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [turn1User, turn1Committed] },
      },
    });
    expect(rootMessages.value.map((m) => m.id)).toEqual(["u-1", "ai-1"]);

    // User sends Turn 2: isLoading flips true before Turn 2 reply arrives
    stream.isLoading.value = true;
    stream.messages.value = [
      turn1User,
      turn1Committed,
      turn2User,
      turn1Streamed,
    ];
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [turn1User, turn1Committed, turn2User] },
      },
    });

    expect(rootMessages.value.map((m) => m.id)).toEqual(["u-1", "ai-1", "u-2"]);
  } finally {
    scope.stop();
  }
});

it("drops replayed prior-turn unowned stream message once next human turn lands in values", () => {
  const turn1User = new HumanMessage({ id: "u-1", content: "核对合同" });
  const turn1Committed = new AIMessage({
    id: "ai-1",
    content: "第一轮合同核对正文",
  });
  const turn1ReplayedStream = new AIMessage({
    id: "lc_run--turn1-replay",
    content: "第一轮合同核对正文",
  });
  const turn2User = new HumanMessage({
    id: "u-2",
    content: "第 3 处非红线变更是什么",
  });

  const stream = {
    messages: shallowRef<BaseMessage[]>([turn1User, turn1Committed]),
    values: shallowRef({ messages: [turn1User, turn1Committed] }),
    isLoading: shallowRef(false),
    subgraphs: shallowRef(new Map()),
    subagents: shallowRef(new Map()),
  };
  const scope = effectScope();
  try {
    const rootMessages = scope.run(() =>
      useTranscriptMessages(stream as unknown as AnyStream),
    )!;
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [turn1User, turn1Committed] },
      },
    });

    // Turn 2 submit triggers deferred seq=0 replay of prior run's lc_run stream chunk
    stream.isLoading.value = true;
    hooks.onEvent({
      method: "messages",
      params: {
        namespace: [],
        data: { event: "message-start", id: "lc_run--turn1-replay" },
      },
    });
    stream.messages.value = [
      turn1User,
      turn1Committed,
      turn2User,
      turn1ReplayedStream,
    ];
    hooks.onEvent({
      method: "values",
      params: {
        namespace: [],
        data: { messages: [turn1User, turn1Committed, turn2User] },
      },
    });

    expect(rootMessages.value.map((m) => m.id)).toEqual(["u-1", "ai-1", "u-2"]);
  } finally {
    scope.stop();
  }
});
