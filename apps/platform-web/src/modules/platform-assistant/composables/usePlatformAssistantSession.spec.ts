import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { usePlatformAssistantSession } from "./usePlatformAssistantSession";
import { usePlatformAssistantStore } from "../stores/usePlatformAssistantStore";
import { createAssistantScopedClient } from "../services/client";

vi.mock("../services/client", () => ({
  createAssistantScopedClient: vi.fn(),
  bootstrapAssistant: vi.fn(),
  getAssistantCapabilities: vi.fn(),
}));

describe("助手会话失败与项目作用域", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });
  it.each(["send", "history"])(
    "%s 收到403后清空旧消息及证据缓存",
    async (action) => {
      const store = usePlatformAssistantStore();
      const config = {
        project_id: "p",
        personal_project: true,
        assistant_id: "platform_assistant",
        agent_id: "a",
        model_id: "m",
        history: true,
      };
      store.bootstrapConfig = config;
      vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);
      const getState = vi.fn().mockResolvedValue({
        values: {
          messages: [
            { type: "ai", content: "旧资料" },
            {
              type: "tool",
              content: JSON.stringify({
                evidence_id: "evidence-private",
                operation: "diagnostics",
                data: { run_status: "success" },
              }),
            },
          ],
        },
      });
      const denied = Object.assign(new Error("请求失败（HTTP 403）"), {
        status: 403,
      });
      const stream = vi.fn().mockImplementation(() => {
        throw denied;
      });
      vi.mocked(createAssistantScopedClient).mockReturnValue({
        threads: { getState },
        runs: { stream },
      } as unknown as ReturnType<typeof createAssistantScopedClient>);
      const session = usePlatformAssistantSession();
      await session.loadThread("old-thread");
      session.evidenceLookup.openEvidence("evidence-private");
      if (action === "send") await session.sendMessage("继续读取");
      else {
        getState.mockRejectedValueOnce(denied);
        await session.loadThread("another-thread");
      }
      expect(session.messages.value).toEqual([]);
      expect(session.threadId.value).toBeNull();
      expect(store.activeThreadId).toBeNull();
      expect(session.evidenceLookup.evidenceMap.value.size).toBe(0);
      expect(session.evidenceLookup.activeEvidence.value).toBeNull();
      expect(session.errorBanner.value).toContain("权限");
      expect(session.turnStatus.value).toBe("error");
    },
  );
  it("初始化失败转为可见错误，不创建会话也不抛出未处理异常", async () => {
    const store = usePlatformAssistantStore();
    vi.spyOn(store, "ensureBootstrap").mockRejectedValue(
      new Error("助手API不可用"),
    );
    const session = usePlatformAssistantSession();
    await session.sendMessage("排查", {
      title: "错误",
      diagnosticMarkdown: "已有诊断",
    });
    expect(session.turnStatus.value).toBe("error");
    expect(session.errorBanner.value).toBe("助手API不可用");
    expect(createAssistantScopedClient).not.toHaveBeenCalled();
  });
  it("项目绑定变化后重建客户端，不复用另一项目的请求头", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "first",
      personal_project: false,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);
    const create = vi
      .fn()
      .mockRejectedValue(new Error("synthetic unavailable"));
    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: { create },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);
    const session = usePlatformAssistantSession();
    await session.sendMessage("first");
    store.bootstrapConfig = { ...config, project_id: "second" };
    await session.sendMessage("second");
    expect(vi.mocked(createAssistantScopedClient).mock.calls).toEqual([
      ["first"],
      ["second"],
    ]);
  });

  it.each(["project", "new-session"])(
    "%s 切换后丢弃晚到的旧历史，不恢复旧Thread和证据",
    async (change) => {
      const store = usePlatformAssistantStore();
      const config = {
        project_id: "first",
        personal_project: false,
        assistant_id: "platform_assistant",
        agent_id: "a",
        model_id: "m",
        history: true,
      };
      store.bootstrapConfig = config;
      vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);
      let complete!: (state: unknown) => void;
      const getState = vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            complete = resolve;
          }),
      );
      vi.mocked(createAssistantScopedClient).mockReturnValue({
        threads: { getState },
      } as unknown as ReturnType<typeof createAssistantScopedClient>);
      const session = usePlatformAssistantSession();
      const loading = session.loadThread("old-thread");
      await vi.waitFor(() => expect(getState).toHaveBeenCalled());
      if (change === "project") {
        store.bootstrapConfig = { ...config, project_id: "second" };
      } else {
        session.startNewSession();
      }
      complete({
        values: { messages: [{ type: "ai", content: "旧项目消息" }] },
      });
      await loading;
      expect(session.threadId.value).toBeNull();
      expect(store.activeThreadId).toBeNull();
      expect(session.messages.value).toEqual([]);
      expect(session.turnStatus.value).toBe("idle");
    },
  );

  it("项目切换后不采用晚到的Thread创建结果，也不发送到旧项目", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "first",
      personal_project: false,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);
    let complete!: (thread: unknown) => void;
    const create = vi.fn().mockImplementation(
      () =>
        new Promise((resolve) => {
          complete = resolve;
        }),
    );
    const stream = vi.fn();
    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: { create },
      runs: { stream },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);
    const session = usePlatformAssistantSession();
    const sending = session.sendMessage("合成测试");
    await vi.waitFor(() => expect(create).toHaveBeenCalled());
    store.bootstrapConfig = { ...config, project_id: "second" };
    complete({ thread_id: "old-thread" });
    await sending;
    expect(stream).not.toHaveBeenCalled();
    expect(session.threadId.value).toBeNull();
    expect(store.activeThreadId).toBeNull();
  });

  it("多轮工具调用间隙values刷新后不丢失后续流式token，且分离think推理内容", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    async function* fakeStream() {
      yield { event: "metadata", data: { run_id: "run-1" } };
      // 第一轮曾有过旧 assistant 或工具调用帧，末尾为 tool 消息
      yield {
        event: "values",
        data: {
          messages: [
            { type: "human", content: "排查报错" },
            { type: "ai", content: "先查一下日志。" },
            { type: "tool", content: '{"evidence_id":"ev-1"}' },
          ],
        },
      };
      // 工具返回后紧接着的流式 token，包含思考标签与正式中文结论
      yield {
        event: "messages",
        data: [{ delta: { type: "reasoning-delta", reasoning: "内部核对中" } }],
      };
      yield {
        event: "messages",
        data: [
          {
            delta: { text: "<think>英文草稿</think>结论：上游流式请求失败。" },
          },
        ],
      };
    }

    const getState = vi.fn().mockResolvedValue({
      values: {
        messages: [
          { type: "human", content: "排查报错" },
          {
            type: "ai",
            content:
              "<think>内部核对中英文草稿</think>结论：上游流式请求失败。",
          },
        ],
      },
    });
    const getRun = vi.fn().mockResolvedValue({ status: "success" });

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: {
        create: vi.fn().mockResolvedValue({ thread_id: "t-1" }),
        getState,
      },
      runs: {
        stream: vi.fn().mockReturnValue(fakeStream()),
        get: getRun,
      },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    // 预设首轮已有 1 条旧 assistant，模拟追问场景
    session.messages.value = [
      { id: "old-u", role: "user", content: "旧问题" },
      { id: "old-a", role: "assistant", content: "旧回复" },
    ];
    session.threadId.value = "t-1";

    await session.sendMessage("排查报错");
    expect(session.turnStatus.value).toBe("idle");
    const last = session.messages.value[session.messages.value.length - 1];
    expect(last.content).toBe("结论：上游流式请求失败。");
    expect(last.reasoning).toContain("内部核对中");
  });

  it("SSE 中途断流抛错但后台已完成时自动回捞最新消息并清除错误横幅", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p-rec",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    async function* failingStream() {
      yield {
        event: "metadata",
        data: { run_id: "run-rec-1" },
      };
      throw new Error("Runtime execution failed");
    }

    const getRun = vi.fn().mockResolvedValue({
      run_id: "run-rec-1",
      status: "success",
    });
    const getState = vi.fn().mockResolvedValue({
      values: {
        messages: [
          { type: "human", content: "排查报错" },
          { type: "ai", content: "后台已恢复并完成排查。" },
        ],
      },
      interrupts: [],
    });

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: {
        create: vi.fn().mockResolvedValue({ thread_id: "t-rec-1" }),
        getState,
      },
      runs: {
        stream: vi.fn().mockReturnValue(failingStream()),
        get: getRun,
      },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    session.threadId.value = "t-rec-1";

    await session.sendMessage("排查报错");

    expect(session.turnStatus.value).toBe("idle");
    expect(session.errorBanner.value).toBeNull();
    expect(getRun).toHaveBeenCalledWith("t-rec-1", "run-rec-1");
    expect(getState).toHaveBeenCalledWith("t-rec-1");
    expect(
      session.messages.value[session.messages.value.length - 1]?.content,
    ).toBe("后台已恢复并完成排查。");
  });

  it("re-syncs thread state on loadThread even when threadId matches existing messages", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    const getState = vi
      .fn()
      .mockResolvedValueOnce({
        values: {
          messages: [
            { type: "human", content: "排查报错" },
            { type: "ai", content: "旧的半截内容" },
          ],
        },
        interrupts: [],
      })
      .mockResolvedValueOnce({
        values: {
          messages: [
            { type: "human", content: "排查报错" },
            { type: "ai", content: "完整结论已生成" },
          ],
        },
        interrupts: [],
      });

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: { getState },
      runs: {},
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    await session.loadThread("t-reload-1");
    expect(session.messages.value[1]?.content).toBe("旧的半截内容");

    await session.loadThread("t-reload-1");
    expect(getState).toHaveBeenCalledTimes(2);
    expect(session.messages.value[1]?.content).toBe("完整结论已生成");
  });

  it("resumes stream via joinStream when supported after stream disconnect", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    async function* brokenStream() {
      yield { event: "metadata", data: { run_id: "run-join-1" } };
      throw new Error("network interrupted");
    }
    async function* resumedStream() {
      yield {
        event: "messages",
        data: [
          { event: "content-block-delta", delta: { text: "续流完成结论" } },
        ],
      };
    }

    const joinStream = vi.fn().mockReturnValue(resumedStream());
    const getState = vi.fn().mockResolvedValue({
      values: {
        messages: [
          { type: "human", content: "排查报错" },
          { type: "ai", content: "续流完成结论" },
        ],
      },
      interrupts: [],
    });
    const getRun = vi.fn().mockResolvedValue({ status: "success" });

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: { getState },
      runs: {
        stream: vi.fn().mockReturnValue(brokenStream()),
        joinStream,
        get: getRun,
      },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    session.threadId.value = "t-join-1";
    await session.sendMessage("排查报错");

    expect(joinStream).toHaveBeenCalledWith("t-join-1", "run-join-1", {
      streamMode: ["messages", "values"],
    });
    expect(session.turnStatus.value).toBe("idle");
    expect(session.messages.value[1]?.content).toBe("续流完成结论");
  });

  it("loadThread 发现后台仍有 running 的 Run 时自动调用 joinStream 续流输出", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    async function* resumedStream() {
      yield {
        event: "messages",
        data: [
          {
            event: "content-block-delta",
            delta: { text: "刷新后继续吐出的内容" },
          },
        ],
      };
    }

    const joinStream = vi.fn().mockReturnValue(resumedStream());
    const getState = vi
      .fn()
      .mockResolvedValueOnce({
        values: { messages: [{ type: "human", content: "排查问题" }] },
        interrupts: [],
      })
      .mockResolvedValueOnce({
        values: {
          messages: [
            { type: "human", content: "排查问题" },
            { type: "ai", content: "刷新后继续吐出的内容" },
          ],
        },
        interrupts: [],
      });

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: { getState },
      runs: {
        list: vi
          .fn()
          .mockResolvedValue([{ run_id: "run-active-99", status: "running" }]),
        joinStream,
        get: vi.fn().mockResolvedValue({ status: "success" }),
      },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    await session.loadThread("t-refresh-1");

    expect(joinStream).toHaveBeenCalledWith("t-refresh-1", "run-active-99", {
      streamMode: ["messages", "values"],
    });
    expect(session.turnStatus.value).toBe("idle");
    expect(session.messages.value[1]?.content).toBe("刷新后继续吐出的内容");
  });

  it("loadThread 发现最新 Run 为 error 且无回复时设置错误提示", async () => {
    const store = usePlatformAssistantStore();
    const config = {
      project_id: "p",
      personal_project: true,
      assistant_id: "platform_assistant",
      agent_id: "a",
      model_id: "m",
      history: true,
    };
    store.bootstrapConfig = config;
    vi.spyOn(store, "ensureBootstrap").mockResolvedValue(config);

    vi.mocked(createAssistantScopedClient).mockReturnValue({
      threads: {
        getState: vi.fn().mockResolvedValue({
          values: { messages: [{ type: "human", content: "排查问题" }] },
          interrupts: [],
        }),
      },
      runs: {
        list: vi
          .fn()
          .mockResolvedValue([{ run_id: "run-err-1", status: "error" }]),
      },
    } as unknown as ReturnType<typeof createAssistantScopedClient>);

    const session = usePlatformAssistantSession();
    await session.loadThread("t-err-1");

    expect(session.turnStatus.value).toBe("error");
    expect(session.errorBanner.value).toContain("最近一次执行失败");
  });
});
