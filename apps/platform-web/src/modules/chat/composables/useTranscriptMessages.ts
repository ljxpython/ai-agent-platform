import { computed, shallowReactive, shallowRef, watch } from "vue";
import { useChannelEffect, useMessages, type AnyStream } from "@langchain/vue";
import {
  coerceMessageLikeToMessage,
  type BaseMessage,
} from "@langchain/core/messages";

const coerce = (value: unknown): BaseMessage[] =>
  Array.isArray(value)
    ? value.map((message) => coerceMessageLikeToMessage(message))
    : [];

export function getMsgType(msg: BaseMessage): string {
  const raw = msg as unknown as { _getType?: () => string; role?: string };
  return (
    msg.type ||
    (typeof raw._getType === "function" ? raw._getType() : "") ||
    raw.role ||
    ""
  );
}

export function hasToolCalls(msg: BaseMessage): boolean {
  const raw = msg as unknown as Record<string, unknown>;
  return Array.isArray(raw.tool_calls) && raw.tool_calls.length > 0;
}

/**
 * 1. 融入思维链（Live Reasoning Deltas）
 */
export function injectLiveReasonings(
  messages: readonly BaseMessage[],
  liveReasonings: Map<string, string>,
  activeMessageId: string | undefined,
  isLoading: boolean,
  owned: Map<string, BaseMessage>,
): BaseMessage[] {
  const current = messages.map((message) => {
    if (!isLoading && message.id && owned.has(message.id)) {
      return owned.get(message.id)!;
    }
    if (isLoading && message.id) {
      const liveReasoning =
        liveReasonings.get(message.id) ?? liveReasonings.get("__live__");
      if (liveReasoning) {
        const raw = message as unknown as Record<string, unknown>;
        const additionalKwargs =
          (raw.additional_kwargs as Record<string, unknown> | undefined) ?? {};
        if (
          !additionalKwargs.reasoning_content &&
          !additionalKwargs.reasoning
        ) {
          return coerceMessageLikeToMessage({
            ...raw,
            additional_kwargs: {
              ...additionalKwargs,
              reasoning_content: liveReasoning,
            },
          } as any);
        }
      }
    }
    return message;
  });

  if (isLoading && liveReasonings.size > 0) {
    const activeReasoning =
      (activeMessageId ? liveReasonings.get(activeMessageId) : undefined) ??
      liveReasonings.get("__live__") ??
      [...liveReasonings.values()][liveReasonings.size - 1];
    if (activeReasoning) {
      const lastMsg = current[current.length - 1];
      const lastIsAi =
        lastMsg &&
        (lastMsg.type === "ai" ||
          (lastMsg as unknown as { _getType?: () => string })._getType?.() ===
            "ai");
      if (!lastIsAi) {
        current.push(
          coerceMessageLikeToMessage({
            id: activeMessageId || "streaming-ai-live",
            type: "ai",
            content: "",
            additional_kwargs: {
              reasoning_content: activeReasoning,
            },
          } as any),
        );
      }
    }
  }

  return current;
}

function getMessageTextLength(msg: BaseMessage): number {
  const content: unknown = msg.content;
  if (typeof content === "string") {
    return content
      .replace(/<(?:think|thinking)>[\s\S]*?(?:<\/(?:think|thinking)>|$)/gi, "")
      .trim().length;
  }
  if (Array.isArray(content)) {
    let total = 0;
    for (const block of content) {
      if (typeof block === "string") {
        total += block.trim().length;
      } else if (block && typeof block === "object") {
        const b = block as Record<string, unknown>;
        if (
          (b.type === "text" || b.type === "text-plain") &&
          typeof b.text === "string"
        ) {
          total += b.text
            .replace(
              /<(?:think|thinking)>[\s\S]*?(?:<\/(?:think|thinking)>|$)/gi,
              "",
            )
            .trim().length;
        } else if (
          (b.type === "document" || b.type === "markdown") &&
          typeof b.content === "string"
        ) {
          total += b.content.trim().length;
        }
      }
    }
    return total;
  }
  return 0;
}

/**
 * 2. 权威快照与流式增量正序对齐
 */
export function reconcileSnapshotWithStream(
  snapshot: readonly BaseMessage[],
  current: readonly BaseMessage[],
): BaseMessage[] {
  if (snapshot.length === 0) {
    return [...current];
  }
  const currentById = new Map<string, BaseMessage>();
  let lastHumanIdxInCurrent = -1;
  current.forEach((msg, idx) => {
    if (msg.id) currentById.set(msg.id, msg);
    if (getMsgType(msg) === "human") lastHumanIdxInCurrent = idx;
  });

  let lastHumanIdxInSnapshot = -1;
  snapshot.forEach((msg, idx) => {
    if (getMsgType(msg) === "human") lastHumanIdxInSnapshot = idx;
  });

  // 严格以 snapshot 权威检查点时间线为基底（保留正序），并融入 current 中的实时增强；
  // 但绝不用流式重连期间残缺的投影（例如仅剩 reasoning 而丢掉 text）覆盖已落盘的完整历史正文。
  const merged = snapshot.map((msg, snapshotIdx) => {
    if (!msg.id) return msg;
    const liveMsg = currentById.get(msg.id);
    if (!liveMsg) return msg;

    const isPriorTurnInSnapshot =
      lastHumanIdxInSnapshot !== -1 && snapshotIdx < lastHumanIdxInSnapshot;
    const liveIdx = current.indexOf(liveMsg);
    const isPriorTurnInCurrent =
      lastHumanIdxInCurrent !== -1 &&
      liveIdx !== -1 &&
      liveIdx < lastHumanIdxInCurrent;
    if (isPriorTurnInSnapshot || isPriorTurnInCurrent) {
      return msg;
    }

    if (getMessageTextLength(msg) > 0 && getMessageTextLength(liveMsg) === 0) {
      return msg;
    }

    return liveMsg;
  });
  // 将 current 中尚未落盘到 snapshot 的最新增量消息追加在末尾
  const snapshotIds = new Set(snapshot.map((msg) => msg.id).filter(Boolean));
  for (const msg of current) {
    if (!msg.id || !snapshotIds.has(msg.id)) {
      merged.push(msg);
    }
  }
  return merged;
}

/**
 * 3. 提取子智能体委派任务输入（防止向父/根级泄露）
 */
export function extractSubagentTaskInputs(
  merged: readonly BaseMessage[],
  subagentsList: Iterable<{ taskInput?: string }>,
): Set<string> {
  const inputs = new Set<string>();
  for (const agent of subagentsList) {
    if (typeof agent.taskInput === "string" && agent.taskInput.trim()) {
      inputs.add(agent.taskInput.trim());
    }
  }
  for (const msg of merged) {
    const raw = msg as unknown as Record<string, unknown>;
    if (Array.isArray(raw.tool_calls)) {
      for (const tc of raw.tool_calls as Array<{
        name?: string;
        args?: Record<string, unknown>;
      }>) {
        if (tc?.name === "task" && tc.args && typeof tc.args === "object") {
          for (const key of ["description", "prompt", "task", "instructions"]) {
            const val = tc.args[key];
            if (typeof val === "string" && val.trim()) inputs.add(val.trim());
          }
        }
      }
    }
  }
  return inputs;
}

/**
 * SDK 1.10 root projection includes generic (non task/tools) subgraph text.
 * Use exact-scope values to distinguish returned answers from private child text.
 */
export function useTranscriptMessages(
  stream: AnyStream,
  namespace: readonly string[] = [],
) {
  const messages = useMessages(stream, () => ({ namespace }));
  const sources = shallowReactive(new Map<string, readonly string[]>());
  const scopedSnapshot = shallowRef<readonly BaseMessage[]>([]);
  const liveReasonings = shallowReactive(new Map<string, string>());
  const staleRootStreamIds = shallowReactive(new Set<string>());
  const unownedRootStreamIds = new Set<string>();
  let lastValuesHumanId: string | undefined;
  let activeMessageId: string | undefined;

  const isExactNamespace = (ns: readonly string[]) =>
    ns.length === namespace.length &&
    namespace.every((part, index) => ns[index] === part);

  watch(
    () => stream.isLoading.value,
    (loading, wasLoading) => {
      if (loading && !wasLoading) {
        const snapshotIds = new Set(
          scopedSnapshot.value.map((m) => m.id).filter(Boolean),
        );
        for (const msg of messages.value) {
          if (
            msg.id &&
            getMsgType(msg) !== "human" &&
            !snapshotIds.has(msg.id) &&
            isExactNamespace(sources.get(msg.id) ?? namespace)
          ) {
            staleRootStreamIds.add(msg.id);
          }
        }
      }
    },
    { flush: "sync" },
  );

  useChannelEffect(stream, ["messages", "values"], {
    target: { namespace },
    replay: true,
    onEvent(event) {
      if (event.method === "values") {
        const value = event.params.data as { messages?: unknown };
        if (Array.isArray(value?.messages)) {
          for (const msg of value.messages) {
            const m = msg as { id?: string };
            if (m?.id && !sources.has(m.id))
              sources.set(m.id, event.params.namespace);
          }
        }
        // Only this exact scope owns the snapshot; a descendant must not replace it.
        if (isExactNamespace(event.params.namespace)) {
          if (Array.isArray(value?.messages)) {
            const nextSnapshot = coerce(value.messages);
            scopedSnapshot.value = nextSnapshot;
            const nextValueIds = new Set(
              nextSnapshot
                .map((m) => m.id)
                .filter((id): id is string => Boolean(id)),
            );
            const nextLastHuman = [...nextSnapshot]
              .reverse()
              .find((m) => getMsgType(m) === "human");
            const nextLastHumanId = nextLastHuman?.id;
            const humanAdvanced =
              Boolean(nextLastHumanId) &&
              lastValuesHumanId !== undefined &&
              nextLastHumanId !== lastValuesHumanId;

            if (humanAdvanced) {
              for (const id of [...unownedRootStreamIds]) {
                if (!nextValueIds.has(id)) {
                  staleRootStreamIds.add(id);
                  unownedRootStreamIds.delete(id);
                }
              }
            }
            if (nextLastHumanId) {
              lastValuesHumanId = nextLastHumanId;
            }
            if (!stream.isLoading.value) {
              for (const id of [...unownedRootStreamIds]) {
                if (!nextValueIds.has(id)) {
                  staleRootStreamIds.add(id);
                  unownedRootStreamIds.delete(id);
                }
              }
              liveReasonings.clear();
              activeMessageId = undefined;
            }
          }
        }
        return;
      }
      if (event.method !== "messages") return;
      const data = event.params.data as unknown;
      const items = Array.isArray(data) ? data : [data];
      for (const item of items) {
        if (!item || typeof item !== "object") continue;
        const entry = item as Record<string, unknown>;
        const id = typeof entry.id === "string" ? entry.id : undefined;
        if (id && !sources.has(id)) sources.set(id, event.params.namespace);
        if (id && isExactNamespace(event.params.namespace)) {
          unownedRootStreamIds.add(id);
        }
        if (entry.event === "message-start" && id) {
          activeMessageId = id;
        }
        if (
          entry.event === "content-block-delta" &&
          entry.delta &&
          typeof entry.delta === "object"
        ) {
          const delta = entry.delta as Record<string, unknown>;
          if (
            delta.type === "reasoning-delta" &&
            typeof delta.reasoning === "string"
          ) {
            const targetId =
              activeMessageId ??
              (messages.value[messages.value.length - 1]?.id || "__live__");
            const prev = liveReasonings.get(targetId) ?? "";
            liveReasonings.set(targetId, prev + delta.reasoning);
          }
        }
      }
    },
  });

  return computed(() => {
    const rawValues =
      namespace.length === 0 &&
      Array.isArray((stream.values.value as { messages?: unknown })?.messages)
        ? coerce((stream.values.value as { messages?: unknown }).messages)
        : [];
    const snapshot = scopedSnapshot.value.length
      ? scopedSnapshot.value
      : rawValues;
    const owned = new Map(
      snapshot
        .filter((message) => message.id)
        .map((message) => [message.id!, message]),
    );

    // 1. 融入思维链实时增量
    const current = injectLiveReasonings(
      messages.value,
      liveReasonings,
      activeMessageId,
      stream.isLoading.value,
      owned,
    );

    // 2. 权威快照正序合并
    const merged = reconcileSnapshotWithStream(snapshot, current);

    // 3. 提取子智能体防泄漏白名单
    const subagentsList = [...stream.subagents.value.values()];
    const subagents = subagentsList.map((agent) => agent.namespace);
    const subagentTaskInputs = extractSubagentTaskInputs(merged, subagentsList);

    const children = [
      ...stream.subgraphs.value.values(),
      ...stream.subagents.value.values(),
    ]
      .map((graph) => graph.namespace)
      .filter(
        (child) =>
          child.length > namespace.length &&
          namespace.every((part, index) => child[index] === part),
      );

    const isSameNamespace = (source?: readonly string[]) =>
      !source ||
      (source.length === namespace.length &&
        source.every((part, index) => namespace[index] === part));

    // 4. 重试中间状态识别
    const supersededRetryIds = new Set<string>();
    let pendingToollessAiId: string | undefined;
    for (const msg of merged) {
      const type = getMsgType(msg);
      const source = msg.id ? sources.get(msg.id) : undefined;
      if (!isSameNamespace(source)) continue;
      if (type === "human" || type === "tool") {
        pendingToollessAiId = undefined;
      } else if (type === "ai") {
        if (pendingToollessAiId) supersededRetryIds.add(pendingToollessAiId);
        pendingToollessAiId =
          msg.id && !owned.has(msg.id) && !hasToolCalls(msg)
            ? msg.id
            : undefined;
      }
    }

    const lastCurrentHuman = [...merged]
      .reverse()
      .find((m) => getMsgType(m) === "human");
    const hasSnapshotCaughtUp =
      snapshot.length > 0 &&
      (!lastCurrentHuman?.id || owned.has(lastCurrentHuman.id));

    // 5. 过滤与管道最终输出
    return merged.filter((message) => {
      if (message.id && owned.has(message.id)) return true;
      if (message.id && staleRootStreamIds.has(message.id)) return false;
      if (message.id && supersededRetryIds.has(message.id)) return false;

      const source = message.id ? sources.get(message.id) : undefined;

      if (
        !stream.isLoading.value &&
        hasSnapshotCaughtUp &&
        isSameNamespace(source)
      ) {
        return false;
      }

      const isFromSubagent =
        !!source &&
        source.length > namespace.length &&
        (subagents.some(
          (sub) =>
            sub.length > namespace.length &&
            sub.length >= source.length &&
            source.every((part, index) => sub[index] === part),
        ) ||
          source
            .slice(namespace.length)
            .some(
              (part) => part.startsWith("tools:") || part.startsWith("task:"),
            ));
      if (isFromSubagent) return false;

      const isHuman = getMsgType(message) === "human";
      if (isHuman) {
        const text =
          typeof message.content === "string"
            ? message.content.trim()
            : Array.isArray(message.content)
              ? message.content
                  .map((b) =>
                    b && typeof b === "object" && "text" in b
                      ? String((b as { text?: unknown }).text ?? "")
                      : "",
                  )
                  .join("")
                  .trim()
              : "";
        if (text && subagentTaskInputs.has(text) && namespace.length === 0) {
          return false;
        }
        if (
          source &&
          children.some((child) =>
            child.every((part, index) => source[index] === part),
          )
        ) {
          return false;
        }
      }

      if (hasToolCalls(message)) return true;
      if (message.type === "tool") return true;

      return (
        !source ||
        !children.some((child) =>
          child.every((part, index) => source[index] === part),
        )
      );
    });
  });
}
