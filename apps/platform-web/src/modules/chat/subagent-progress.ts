export type SubagentProgressStatus = "started" | "step" | "completed" | "error";
export type SubagentStepStatus = "running" | "ok" | "error";

export interface SubagentProgressEventData {
  type: "subagent_progress";
  task_id: string;
  domain: string;
  tool_name: string;
  status: SubagentProgressStatus;
  run_id?: string;
  step_index?: number;
  step_call_id?: string;
  step_tool?: string;
  step_status?: SubagentStepStatus;
  step_args?: unknown;
  summary?: string;
  duration_ms?: number;
  timestamp_ms?: number;
}

export interface LiveSubagentStep {
  index: number;
  callId?: string;
  tool: string;
  status: SubagentStepStatus;
  args?: unknown;
  summary?: string;
}

export interface LiveSubagentTask {
  taskId: string;
  domain: string;
  toolName: string;
  status: "running" | "completed" | "error";
  summary?: string;
  durationMs?: number;
  steps: LiveSubagentStep[];
}

export function parseSubagentProgressEvent(
  event: unknown,
): SubagentProgressEventData | null {
  if (!event || typeof event !== "object") return null;
  const raw = event as {
    method?: unknown;
    params?: {
      namespace?: unknown;
      data?: unknown;
    };
  };

  if (raw.method !== "custom" || !raw.params) return null;
  const ns = raw.params.namespace;
  if (!Array.isArray(ns) || ns.length !== 0) return null;

  const data = raw.params.data as Record<string, unknown> | undefined;
  if (!data || typeof data !== "object") return null;
  if (data.type !== "subagent_progress") return null;

  const status = data.status;
  if (
    status !== "started" &&
    status !== "step" &&
    status !== "completed" &&
    status !== "error"
  ) {
    return null;
  }

  const taskId = typeof data.task_id === "string" ? data.task_id.trim() : "";
  const domain = typeof data.domain === "string" ? data.domain.trim() : "";
  const toolName =
    typeof data.tool_name === "string" ? data.tool_name.trim() : "";
  if (!taskId || !domain || !toolName) return null;

  const stepStatus =
    data.step_status === "running" ||
    data.step_status === "ok" ||
    data.step_status === "error"
      ? data.step_status
      : undefined;

  return {
    type: "subagent_progress",
    task_id: taskId,
    domain,
    tool_name: toolName,
    status,
    run_id: typeof data.run_id === "string" ? data.run_id : undefined,
    step_index:
      typeof data.step_index === "number" ? data.step_index : undefined,
    ...(typeof data.step_call_id === "string"
      ? { step_call_id: data.step_call_id }
      : {}),
    step_tool: typeof data.step_tool === "string" ? data.step_tool : undefined,
    step_status: stepStatus,
    ...(data.step_args !== undefined ? { step_args: data.step_args } : {}),
    summary: typeof data.summary === "string" ? data.summary : undefined,
    duration_ms:
      typeof data.duration_ms === "number" ? data.duration_ms : undefined,
    timestamp_ms:
      typeof data.timestamp_ms === "number" ? data.timestamp_ms : undefined,
  };
}

export function applySubagentProgressEvent(
  current: readonly LiveSubagentTask[],
  event: SubagentProgressEventData,
): LiveSubagentTask[] {
  const idx = current.findIndex((item) => item.taskId === event.task_id);
  const existing: LiveSubagentTask =
    idx >= 0
      ? {
          ...current[idx]!,
          steps: current[idx]!.steps.map((s) => ({ ...s })),
        }
      : {
          taskId: event.task_id,
          domain: event.domain,
          toolName: event.tool_name,
          status: "running",
          steps: [],
        };

  if (event.status === "started") {
    existing.status = "running";
    if (event.summary) existing.summary = event.summary;
  } else if (event.status === "step" && event.step_tool) {
    existing.status = "running";
    const stepIndex = event.step_index ?? existing.steps.length + 1;
    const stepStatus = event.step_status ?? "running";
    const existingStepIdx = existing.steps.findIndex((s) =>
      event.step_call_id && s.callId
        ? s.callId === event.step_call_id
        : s.index === stepIndex && s.tool === event.step_tool,
    );
    if (existingStepIdx >= 0) {
      const prevStep = existing.steps[existingStepIdx]!;
      existing.steps[existingStepIdx] = {
        index: prevStep.index,
        ...((event.step_call_id ?? prevStep.callId)
          ? { callId: event.step_call_id ?? prevStep.callId }
          : {}),
        tool: event.step_tool,
        status: stepStatus,
        ...(event.step_args !== undefined
          ? { args: event.step_args }
          : prevStep.args !== undefined
            ? { args: prevStep.args }
            : {}),
        summary: event.summary ?? prevStep.summary,
      };
    } else {
      existing.steps.push({
        index: stepIndex,
        ...(event.step_call_id ? { callId: event.step_call_id } : {}),
        tool: event.step_tool,
        status: stepStatus,
        ...(event.step_args !== undefined ? { args: event.step_args } : {}),
        summary: event.summary,
      });
      existing.steps.sort((a, b) => a.index - b.index);
    }
  } else if (event.status === "completed") {
    existing.status = "completed";
    if (event.summary) existing.summary = event.summary;
    if (event.duration_ms !== undefined)
      existing.durationMs = event.duration_ms;
  } else if (event.status === "error") {
    existing.status = "error";
    if (event.summary) existing.summary = event.summary;
    if (event.duration_ms !== undefined)
      existing.durationMs = event.duration_ms;
  }

  if (idx >= 0) {
    return [...current.slice(0, idx), existing, ...current.slice(idx + 1)];
  }
  return [...current, existing];
}
