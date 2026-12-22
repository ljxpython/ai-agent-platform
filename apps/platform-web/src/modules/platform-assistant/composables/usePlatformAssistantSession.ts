import { ref, shallowRef, watch } from "vue";
import type { BaseMessage } from "@langchain/core/messages";
import type { Client } from "@langchain/langgraph-sdk";
import {
  contentItems,
  extractReasoningFromMessage,
} from "@/modules/chat/transcript";
import type {
  AssistantAttachedContext,
  AssistantChatMessage,
  AssistantPendingReview,
  AssistantTurnStatus,
} from "../types";
import { usePlatformAssistantStore } from "../stores/usePlatformAssistantStore";
import { createAssistantScopedClient } from "../services/client";
import {
  buildAssistantReviewCommand,
  parseAssistantReviews,
} from "../services/approval";
import { useEvidenceLookup } from "./useEvidenceLookup";

function splitMessageParts(
  content: unknown,
  key: string,
  extraReasoning = "",
): { content: string; reasoning: string } {
  const items = contentItems(content, key);
  const textParts: string[] = [];
  const reasoningParts: string[] = [];
  for (const item of items) {
    if (item.kind === "reasoning" && item.text) {
      reasoningParts.push(item.text);
    } else if (item.kind === "text" && item.text) {
      textParts.push(item.text);
    }
  }
  if (reasoningParts.length === 0 && extraReasoning) {
    reasoningParts.push(extraReasoning);
  }
  return {
    content: textParts.join("\n"),
    reasoning: reasoningParts.join("\n"),
  };
}

/**
 * 标准化解包 SSE / JSON-RPC 格式的数据包
 * 兼容 { method: "...", params: { data: ... } } 与原生直接返回的数据对象
 */
function unwrapChunkPayload(data: unknown): unknown {
  if (data && typeof data === "object" && "params" in data) {
    const params = (data as { params?: { data?: unknown } }).params;
    if (params && typeof params === "object" && "data" in params) {
      return params.data;
    }
  }
  return data;
}

export function usePlatformAssistantSession() {
  const store = usePlatformAssistantStore();
  const evidenceLookup = useEvidenceLookup();

  const threadId = ref<string | null>(null);
  const turnStatus = ref<AssistantTurnStatus>("idle");
  const messages = ref<AssistantChatMessage[]>([]);
  const pendingReview = ref<AssistantPendingReview | null>(null);
  const currentRunId = ref<string | null>(null);
  const errorBanner = ref<string | null>(null);
  let operationGeneration = 0;

  watch(
    () => store.boundProjectId,
    (projectId, previousId) => {
      if (previousId && projectId !== previousId) startNewSession();
    },
    { flush: "sync" },
  );

  // 内部保持唯一的 Scoped Client
  const scopedClient = shallowRef<Client | null>(null);
  let scopedProjectId = "";

  function getClient(): Client {
    if (!store.boundProjectId) {
      throw new Error("平台助手未完成 Bootstrap 初始化");
    }
    if (!scopedClient.value || scopedProjectId !== store.boundProjectId) {
      scopedClient.value = createAssistantScopedClient(store.boundProjectId);
      scopedProjectId = store.boundProjectId;
    }
    return scopedClient.value;
  }

  /**
   * 将后端的原始 Message 投影为前端标准 AssistantChatMessage（分离正文与推理块）
   */
  function normalizeRawMessages(rawList: unknown[]): AssistantChatMessage[] {
    const result: AssistantChatMessage[] = [];
    for (let i = 0; i < rawList.length; i++) {
      const raw = rawList[i];
      if (!raw || typeof raw !== "object") continue;
      const item = raw as Record<string, unknown>;

      const roleStr = (item.role || item.type || "user") as string;
      let role: "user" | "assistant" | "tool" = "user";
      if (roleStr === "assistant" || roleStr === "ai") {
        role = "assistant";
      } else if (roleStr === "tool" || roleStr === "tool_message") {
        role = "tool";
      }

      const msgId = (item.id as string) || `msg-${i}-${Date.now()}`;
      const extraReasoning =
        role === "assistant"
          ? extractReasoningFromMessage(item as unknown as BaseMessage)
          : "";
      const extracted = splitMessageParts(item.content, msgId, extraReasoning);
      const rawPlain =
        typeof item.content === "string" ? item.content : extracted.content;

      const msg: AssistantChatMessage = {
        id: msgId,
        role,
        content: role === "assistant" ? extracted.content : rawPlain,
        ...(role === "assistant" && extracted.reasoning
          ? { reasoning: extracted.reasoning }
          : {}),
        name: typeof item.name === "string" ? item.name : undefined,
        tool_call_id:
          typeof item.tool_call_id === "string" ? item.tool_call_id : undefined,
      };

      if (role === "tool") {
        const evId = evidenceLookup.parseAndIndexToolMessage(rawPlain);
        if (evId) {
          msg.evidence_id = evId;
        }
      }

      result.push(msg);
    }
    return result;
  }

  /**
   * 确保末尾存在活跃助手消息引用并同步更新正文与推理内容
   */
  function syncActiveAssistantBubble(
    activeMsg: AssistantChatMessage,
    rawText: string,
    rawReasoning: string,
  ) {
    const split = splitMessageParts(rawText, activeMsg.id, rawReasoning);
    activeMsg.content = split.content;
    activeMsg.reasoning = split.reasoning || undefined;
    const idx = messages.value.findIndex((m) => m.id === activeMsg.id);
    if (idx >= 0) {
      messages.value[idx] = { ...activeMsg };
    } else {
      messages.value.push({ ...activeMsg });
    }
  }

  /**
   * 消费助手 SSE 流（sendMessage 与 submitReview 共用），避免多轮工具调用间隙丢失流式 token
   */
  async function consumeAssistantStream(
    stream: AsyncIterable<{ event?: unknown; data?: unknown }>,
    operation: number,
    activeMsg: AssistantChatMessage,
    baselineAssistantCount: number,
  ) {
    let rawStreamText = "";
    let rawStreamReasoning = "";

    for await (const chunk of stream) {
      if (operation !== operationGeneration) return false;
      if (!chunk) continue;
      const eventName = chunk.event as string;
      const payload = unwrapChunkPayload(chunk.data);

      if (
        eventName === "metadata" &&
        payload &&
        typeof (payload as { run_id?: string }).run_id === "string"
      ) {
        currentRunId.value = (payload as { run_id: string }).run_id;
      }

      if (eventName === "messages" && Array.isArray(payload)) {
        for (const item of payload) {
          if (!item || typeof item !== "object") continue;
          const itemObj = item as {
            event?: string;
            delta?:
              | {
                  type?: string;
                  text?: string;
                  reasoning?: string;
                }
              | string;
            text?: string;
            content?: unknown;
            additional_kwargs?: unknown;
            response_metadata?: unknown;
          };

          const eventType =
            typeof itemObj.event === "string" ? itemObj.event : "";
          if (eventType && eventType !== "content-block-delta") {
            continue;
          }

          let textDelta = "";
          let reasoningDelta = "";
          if (itemObj.delta && typeof itemObj.delta === "object") {
            if (itemObj.delta.type === "reasoning-delta") {
              reasoningDelta =
                itemObj.delta.reasoning || itemObj.delta.text || "";
            } else if (typeof itemObj.delta.text === "string") {
              textDelta = itemObj.delta.text;
            }
          } else if (typeof itemObj.delta === "string") {
            textDelta = itemObj.delta;
          } else if (typeof itemObj.text === "string") {
            textDelta = itemObj.text;
          } else if (itemObj.content && !eventType) {
            const parts = splitMessageParts(
              itemObj.content,
              `${activeMsg.id}-delta`,
              extractReasoningFromMessage(itemObj as unknown as BaseMessage),
            );
            textDelta = parts.content;
            reasoningDelta = parts.reasoning;
          }

          if (!reasoningDelta) {
            reasoningDelta = extractReasoningFromMessage(
              itemObj as unknown as BaseMessage,
            );
          }

          if (textDelta || reasoningDelta) {
            rawStreamText += textDelta;
            rawStreamReasoning += reasoningDelta;
            syncActiveAssistantBubble(
              activeMsg,
              rawStreamText,
              rawStreamReasoning,
            );
          }
        }
      } else if (eventName === "messages/partial" && Array.isArray(payload)) {
        const lastMsg = payload[payload.length - 1] as
          | Record<string, unknown>
          | undefined;
        if (
          lastMsg &&
          (lastMsg.role === "assistant" || lastMsg.type === "ai")
        ) {
          const parts = splitMessageParts(
            lastMsg.content,
            activeMsg.id,
            extractReasoningFromMessage(lastMsg as unknown as BaseMessage),
          );
          if (parts.content || parts.reasoning) {
            rawStreamText = parts.content;
            rawStreamReasoning = parts.reasoning;
            syncActiveAssistantBubble(
              activeMsg,
              rawStreamText,
              rawStreamReasoning,
            );
          }
        }
      } else if (eventName === "values") {
        const valuesObj = payload as { messages?: unknown[] } | undefined;
        if (valuesObj && Array.isArray(valuesObj.messages)) {
          const newNormalized = normalizeRawMessages(valuesObj.messages);
          if (newNormalized.length > 0) {
            const assistantMsgs = newNormalized.filter(
              (m) => m.role === "assistant" && (m.content || m.reasoning),
            );
            const lastItem = newNormalized[newNormalized.length - 1];
            const hasNewTurnAssistant =
              assistantMsgs.length > baselineAssistantCount &&
              lastItem?.role === "assistant" &&
              Boolean(lastItem.content || lastItem.reasoning);

            if (hasNewTurnAssistant) {
              messages.value = newNormalized;
              activeMsg.content = lastItem.content;
              activeMsg.reasoning = lastItem.reasoning;
              // 后端已落盘这一步结果，重置流式增量缓存以承接可能的新一轮输出
              rawStreamText = "";
              rawStreamReasoning = "";
            } else {
              // 工具刚返回或尚无本轮新回复时，始终保留尾部流式占位气泡，不丢后续 token
              messages.value = [...newNormalized, { ...activeMsg }];
            }
          }
        }
      }
    }
    return true;
  }

  /**
   * 加载指定 Thread 的历史消息与当前状态
   */
  async function loadThread(targetThreadId: string) {
    if (!targetThreadId) return;
    if (turnStatus.value === "running") return;

    const operation = ++operationGeneration;
    turnStatus.value = "running";
    errorBanner.value = null;
    try {
      await store.ensureBootstrap();
      if (operation !== operationGeneration) return;
      const client = getClient();
      const state = await client.threads.getState(targetThreadId);
      if (operation !== operationGeneration) return;
      threadId.value = targetThreadId;
      store.setActiveThreadId(targetThreadId);

      // 提取消息
      const rawMsgs =
        (state.values as { messages?: unknown[] })?.messages || [];
      evidenceLookup.clearAllEvidence();
      messages.value = normalizeRawMessages(rawMsgs);

      // 检查是否有待审批的 Interrupts
      const interrupts = (state as unknown as { interrupts?: unknown[] })
        ?.interrupts;
      if (Array.isArray(interrupts) && interrupts.length > 0) {
        const parsed = parseAssistantReviews(
          interrupts as readonly { id?: string; value?: unknown }[],
        );
        if (parsed.length > 0) {
          pendingReview.value = parsed[0];
          turnStatus.value = "awaiting_review";
          return;
        }
      }

      pendingReview.value = null;

      // 若页面刷新/抽屉重开时后台仍有未完成的 Run，自动接管续流或轮询；若最近 Run 已失败且无回复，提示错误。
      const runsApi = client.runs as unknown as {
        list?: (
          threadId: string,
          options?: { limit?: number },
        ) => Promise<Array<{ run_id?: string; status?: string }>>;
      };
      if (typeof runsApi.list === "function") {
        try {
          const runs = await runsApi.list(targetThreadId, { limit: 3 });
          if (operation !== operationGeneration) return;
          if (Array.isArray(runs) && runs.length > 0) {
            const activeRun = runs.find((r) =>
              ["pending", "running"].includes(
                String(r?.status || "").toLowerCase(),
              ),
            );
            if (activeRun?.run_id) {
              currentRunId.value = String(activeRun.run_id);
              const baselineCount = countEffectiveAssistantMessages(
                messages.value,
              );
              const baselineLast =
                [...messages.value]
                  .reverse()
                  .find((m) => m.role === "assistant")?.content || "";
              await recoverAfterStreamError(
                new Error("流式连接已断开，正在恢复输出..."),
                operation,
                targetThreadId,
                baselineCount,
                baselineLast,
                "会话恢复失败，请重试",
              );
              return;
            }
            const latestStatus = String(runs[0]?.status || "").toLowerCase();
            const lastMsg = messages.value[messages.value.length - 1];
            if (latestStatus === "error" && lastMsg?.role === "user") {
              turnStatus.value = "error";
              errorBanner.value =
                "最近一次执行失败（例如上游模型服务暂时不可用），请重试。";
              return;
            }
          }
        } catch {
          // runs.list 不可用时不影响历史消息读取
        }
      }

      turnStatus.value = "idle";
    } catch (err: unknown) {
      if (operation !== operationGeneration) return;
      if (clearForbiddenSession(err)) return;
      turnStatus.value = "error";
      errorBanner.value = err instanceof Error ? err.message : "读取会话失败";
    }
  }

  /**
   * 重置当前会话以新建
   */
  function startNewSession() {
    // 旧请求可能仍在返回，不能再恢复旧Thread或消息。
    operationGeneration++;
    threadId.value = null;
    currentRunId.value = null;
    messages.value = [];
    pendingReview.value = null;
    turnStatus.value = "idle";
    errorBanner.value = null;
    evidenceLookup.clearAllEvidence();
    store.newSession();
  }

  function clearForbiddenSession(error: unknown): boolean {
    if (
      !error ||
      typeof error !== "object" ||
      !("status" in error) ||
      error.status !== 403
    ) {
      return false;
    }
    startNewSession();
    turnStatus.value = "error";
    errorBanner.value = "此会话或资料的读取权限已变更，请新建会话。";
    return true;
  }

  function countEffectiveAssistantMessages(
    list: readonly AssistantChatMessage[],
  ): number {
    return list.filter(
      (m) => m.role === "assistant" && Boolean(m.content || m.reasoning),
    ).length;
  }

  async function recoverAfterStreamError(
    err: unknown,
    operation: number,
    targetThreadId: string | null | undefined,
    baselineAssistantCount: number,
    baselineLastContent: string,
    fallbackMsg: string,
  ) {
    if (operation !== operationGeneration) return;
    if (clearForbiddenSession(err)) return;

    const client = getClient();
    if (targetThreadId) {
      const syncStateMessages = async (): Promise<{
        synced: AssistantChatMessage[];
        interrupts?: unknown[];
      }> => {
        const state = await client.threads.getState(targetThreadId);
        if (operation !== operationGeneration) return { synced: [] };
        const rawMsgs =
          (state.values as { messages?: unknown[] })?.messages || [];
        const synced = rawMsgs.length > 0 ? normalizeRawMessages(rawMsgs) : [];
        if (synced.length > 0) {
          messages.value = synced;
        }
        return {
          synced,
          interrupts: (state as unknown as { interrupts?: unknown[] })
            ?.interrupts,
        };
      };

      try {
        if (currentRunId.value) {
          const runsApi = client.runs as unknown as {
            joinStream?: (
              threadId: string,
              runId: string,
              options?: { streamMode?: string[] },
            ) => AsyncIterable<{ event?: unknown; data?: unknown }>;
          };
          if (typeof runsApi.joinStream === "function") {
            try {
              const activeMsg =
                [...messages.value]
                  .reverse()
                  .find((m) => m.role === "assistant") ||
                ({
                  id: `assistant-resume-${Date.now()}`,
                  role: "assistant",
                  content: "",
                  reasoning: "",
                } as AssistantChatMessage);
              const resumedStream = runsApi.joinStream(
                targetThreadId,
                currentRunId.value,
                { streamMode: ["messages", "values"] },
              );
              const completed = await consumeAssistantStream(
                resumedStream,
                operation,
                activeMsg,
                baselineAssistantCount,
              );
              if (!completed || operation !== operationGeneration) return;
            } catch (joinErr: unknown) {
              if (operation !== operationGeneration) return;
              if (clearForbiddenSession(joinErr)) return;
            }
          }
        }

        let runStatus = "";
        if (currentRunId.value) {
          let runDetail = await client.runs.get(
            targetThreadId,
            currentRunId.value,
          );
          if (operation !== operationGeneration) return;
          runStatus = String(runDetail?.status || "");
          if (runStatus === "pending" || runStatus === "running") {
            errorBanner.value = "流式连接已断开，正在后台同步最新执行进度...";
          }
          let attempts = 0;
          while (
            (runStatus === "pending" || runStatus === "running") &&
            attempts < 210
          ) {
            attempts += 1;
            const delayMs = attempts <= 20 ? 1500 : 3000;
            await new Promise((resolve) => setTimeout(resolve, delayMs));
            if (operation !== operationGeneration) return;
            runDetail = await client.runs.get(
              targetThreadId,
              currentRunId.value,
            );
            if (operation !== operationGeneration) return;
            runStatus = String(runDetail?.status || "");
            if (
              attempts % 2 === 0 &&
              (runStatus === "pending" || runStatus === "running")
            ) {
              await syncStateMessages();
              if (operation !== operationGeneration) return;
            }
          }
        }

        const { synced, interrupts } = await syncStateMessages();
        if (operation !== operationGeneration) return;

        if (Array.isArray(interrupts) && interrupts.length > 0) {
          const parsed = parseAssistantReviews(
            interrupts as readonly { id?: string; value?: unknown }[],
          );
          if (parsed.length > 0) {
            pendingReview.value = parsed[0];
            turnStatus.value = "awaiting_review";
            errorBanner.value = null;
            return;
          }
        }

        const nextCount = countEffectiveAssistantMessages(synced);
        const lastAsst = [...synced]
          .reverse()
          .find((m) => m.role === "assistant");
        const hasNewReply =
          nextCount > baselineAssistantCount ||
          Boolean(
            lastAsst &&
            lastAsst.content.trim() &&
            lastAsst.content !== baselineLastContent,
          );

        if (runStatus !== "error" && hasNewReply) {
          pendingReview.value = null;
          turnStatus.value = "idle";
          errorBanner.value = null;
          currentRunId.value = null;
          return;
        }
      } catch (recoveryErr: unknown) {
        if (operation !== operationGeneration) return;
        if (clearForbiddenSession(recoveryErr)) return;
      }
    }

    turnStatus.value = "error";
    errorBanner.value = err instanceof Error ? err.message : fallbackMsg;
  }

  /**
   * 发送用户消息
   */
  async function sendMessage(
    prompt: string,
    attachedContext?: AssistantAttachedContext | null,
  ) {
    const trimmed = prompt.trim();
    if (!trimmed && !attachedContext) return;
    if (["running", "awaiting_review"].includes(turnStatus.value)) return;

    const operation = ++operationGeneration;
    try {
      await store.ensureBootstrap();
      if (operation !== operationGeneration) return;
    } catch (err: unknown) {
      if (operation !== operationGeneration) return;
      if (clearForbiddenSession(err)) return;
      turnStatus.value = "error";
      errorBanner.value =
        err instanceof Error ? err.message : "平台助手初始化失败";
      return;
    }
    const client = getClient();

    errorBanner.value = null;
    turnStatus.value = "running";

    // 1. 若当前尚无 Thread，先新建 Thread
    let currentThreadId = threadId.value;
    if (!currentThreadId) {
      try {
        const created = await (
          client.threads as unknown as {
            create: (
              options: Record<string, unknown>,
            ) => Promise<{ thread_id: string }>;
          }
        ).create({
          graphId: "platform_assistant",
          metadata: {
            graph_id: "platform_assistant",
            title: "平台助手",
          },
        });
        if (operation !== operationGeneration) return;
        currentThreadId = created.thread_id;
        threadId.value = currentThreadId;
        store.setActiveThreadId(currentThreadId);
      } catch (err: unknown) {
        if (operation !== operationGeneration) return;
        if (clearForbiddenSession(err)) return;
        turnStatus.value = "error";
        errorBanner.value = err instanceof Error ? err.message : "创建会话失败";
        return;
      }
    }

    // 2. 拼装用户真实发出的 prompt
    let actualInputContent = trimmed;
    if (attachedContext) {
      actualInputContent = `【错误现场上下文】\n标题: ${attachedContext.title}\n摘要: ${attachedContext.summary}\n${attachedContext.diagnosticMarkdown}\n\n【用户问题】:\n${trimmed || "请根据上述诊断信息分析原因并给出指导。"}`;
    }

    const baselineAssistantCount = countEffectiveAssistantMessages(
      messages.value,
    );
    const baselineLastContent =
      [...messages.value].reverse().find((m) => m.role === "assistant")
        ?.content || "";

    // 3. 追加 User 消息到前端本地视图
    const userMsgId = `user-${Date.now()}`;
    messages.value.push({
      id: userMsgId,
      role: "user",
      content:
        trimmed ||
        (attachedContext ? `[已附带错误上下文: ${attachedContext.title}]` : ""),
      created_at: new Date().toISOString(),
    });

    // 4. 追加占位 Assistant 消息
    const assistantMsgId = `asst-${Date.now()}`;
    const assistantMsg: AssistantChatMessage = {
      id: assistantMsgId,
      role: "assistant",
      content: "",
      created_at: new Date().toISOString(),
    };
    messages.value.push(assistantMsg);

    // 5. 启动流式运行
    try {
      const stream = client.runs.stream(currentThreadId, "platform_assistant", {
        input: {
          messages: [{ role: "user", content: actualInputContent }],
        },
        streamMode: ["messages", "values"],
        context: {
          model_id: store.currentModelId,
        },
      });

      const completed = await consumeAssistantStream(
        stream,
        operation,
        assistantMsg,
        baselineAssistantCount,
      );
      if (!completed || operation !== operationGeneration) return;

      // 6. 运行完毕后，再次读取最新 State 检查 Interrupts
      const finalState = await client.threads.getState(currentThreadId);
      if (operation !== operationGeneration) return;
      const finalRawMsgs =
        (finalState.values as { messages?: unknown[] })?.messages || [];
      if (finalRawMsgs.length > 0) {
        messages.value = normalizeRawMessages(finalRawMsgs);
      }

      const interrupts = (finalState as unknown as { interrupts?: unknown[] })
        ?.interrupts;
      if (Array.isArray(interrupts) && interrupts.length > 0) {
        const parsed = parseAssistantReviews(
          interrupts as readonly { id?: string; value?: unknown }[],
        );
        if (parsed.length > 0) {
          pendingReview.value = parsed[0];
          turnStatus.value = "awaiting_review";
          return;
        }
      }

      // 检查运行终态，避免失败时静默吞掉
      if (currentRunId.value) {
        try {
          const runDetail = await client.runs.get(
            currentThreadId,
            currentRunId.value,
          );
          if (operation !== operationGeneration) return;
          if (runDetail && runDetail.status === "error") {
            turnStatus.value = "error";
            errorBanner.value = "智能体执行失败，请检查会话或重试。";
            return;
          }
        } catch (err: unknown) {
          if (operation !== operationGeneration) return;
          if (clearForbiddenSession(err)) return;
          // run 状态查询失败不阻塞
        }
      }

      pendingReview.value = null;
      turnStatus.value = "idle";
      currentRunId.value = null;
    } catch (err: unknown) {
      await recoverAfterStreamError(
        err,
        operation,
        currentThreadId,
        baselineAssistantCount,
        baselineLastContent,
        "智能体运行异常",
      );
    }
  }

  /**
   * 提交审批决定 (approve | reject)
   */
  async function submitReview(
    decision: "approve" | "reject",
    customMessage?: string,
  ) {
    if (!threadId.value || !pendingReview.value) return;
    const operation = ++operationGeneration;
    const reviewThreadId = threadId.value;
    const client = getClient();
    const interruptId = pendingReview.value.interrupt_id;

    const commandPayload = buildAssistantReviewCommand(
      interruptId,
      decision,
      customMessage,
    );

    const baselineAssistantCount = countEffectiveAssistantMessages(
      messages.value,
    );
    const baselineLastContent =
      [...messages.value].reverse().find((m) => m.role === "assistant")
        ?.content || "";

    const assistantMsg: AssistantChatMessage = {
      id: `asst-review-${Date.now()}`,
      role: "assistant",
      content: "",
      created_at: new Date().toISOString(),
    };

    turnStatus.value = "running";
    pendingReview.value = null;
    errorBanner.value = null;
    messages.value.push(assistantMsg);

    try {
      const stream = client.runs.stream(reviewThreadId, "platform_assistant", {
        ...(commandPayload as unknown as Record<string, unknown>),
        streamMode: ["messages", "values"],
      });

      const completed = await consumeAssistantStream(
        stream,
        operation,
        assistantMsg,
        baselineAssistantCount,
      );
      if (!completed || operation !== operationGeneration) return;

      // 审批后再次检查状态
      const finalState = await client.threads.getState(reviewThreadId);
      if (operation !== operationGeneration) return;
      const finalRawMsgs =
        (finalState.values as { messages?: unknown[] })?.messages || [];
      if (finalRawMsgs.length > 0) {
        messages.value = normalizeRawMessages(finalRawMsgs);
      }

      const interrupts = (finalState as unknown as { interrupts?: unknown[] })
        ?.interrupts;
      if (Array.isArray(interrupts) && interrupts.length > 0) {
        const parsed = parseAssistantReviews(
          interrupts as readonly { id?: string; value?: unknown }[],
        );
        if (parsed.length > 0) {
          pendingReview.value = parsed[0];
          turnStatus.value = "awaiting_review";
          return;
        }
      }

      turnStatus.value = "idle";
    } catch (err: unknown) {
      await recoverAfterStreamError(
        err,
        operation,
        reviewThreadId,
        baselineAssistantCount,
        baselineLastContent,
        "提交审批决策失败",
      );
    }
  }

  /**
   * 停止当前运行
   */
  async function stopCurrentRun() {
    if (!threadId.value || !currentRunId.value) return;
    const operation = operationGeneration;
    const client = getClient();
    try {
      await client.runs.cancel(threadId.value, currentRunId.value);
    } catch (err: unknown) {
      if (operation !== operationGeneration) return;
      clearForbiddenSession(err);
      // 容错处理
    } finally {
      if (operation === operationGeneration) {
        turnStatus.value = "idle";
        currentRunId.value = null;
      }
    }
  }

  return {
    threadId,
    turnStatus,
    messages,
    pendingReview,
    currentRunId,
    errorBanner,
    evidenceLookup,
    loadThread,
    startNewSession,
    sendMessage,
    submitReview,
    stopCurrentRun,
  };
}
