import { describe, expect, it } from "vitest";
import {
  applySubagentProgressEvent,
  parseSubagentProgressEvent,
  type LiveSubagentTask,
} from "./subagent-progress";

describe("subagent-progress module", () => {
  it("parses valid root-namespace subagent_progress events", () => {
    const parsed = parseSubagentProgressEvent({
      method: "custom",
      params: {
        namespace: [],
        data: {
          type: "subagent_progress",
          task_id: "t1",
          domain: "contract_audit",
          tool_name: "run_contract_audit",
          status: "step",
          run_id: "run-1",
          step_index: 2,
          step_tool: "diff_contract_versions",
          step_status: "ok",
          summary: "已对比 v2->v3 差异",
        },
      },
    });
    expect(parsed).toEqual({
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      run_id: "run-1",
      step_index: 2,
      step_tool: "diff_contract_versions",
      step_status: "ok",
      summary: "已对比 v2->v3 差异",
      duration_ms: undefined,
      timestamp_ms: undefined,
    });
  });

  it("ignores non-root namespaces and unrelated custom payloads", () => {
    expect(
      parseSubagentProgressEvent({
        method: "custom",
        params: {
          namespace: ["child"],
          data: {
            type: "subagent_progress",
            task_id: "t1",
            domain: "contract_audit",
            tool_name: "run_contract_audit",
            status: "started",
          },
        },
      }),
    ).toBeNull();
    expect(
      parseSubagentProgressEvent({
        method: "custom",
        params: {
          namespace: [],
          data: { type: "conversation_offloading", status: "started" },
        },
      }),
    ).toBeNull();
  });

  it("accumulates started -> running -> ok -> completed steps cleanly per task_id", () => {
    let tasks: LiveSubagentTask[] = [];
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "started",
      summary: "正在启动...",
    });
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 1,
      step_tool: "diff_contract_versions",
      step_status: "running",
    });
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 1,
      step_tool: "diff_contract_versions",
      step_status: "ok",
      summary: "发现 2 条违约修改",
    });
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "completed",
      summary: "审计完成",
      duration_ms: 4200,
    });

    expect(tasks).toHaveLength(1);
    expect(tasks[0]!.status).toBe("completed");
    expect(tasks[0]!.durationMs).toBe(4200);
    expect(tasks[0]!.steps).toEqual([
      {
        index: 1,
        tool: "diff_contract_versions",
        status: "ok",
        summary: "发现 2 条违约修改",
      },
    ]);
  });

  it("matches concurrent tool completions by step_call_id and retains step_args and summary", () => {
    let tasks: LiveSubagentTask[] = [];
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 1,
      step_call_id: "call_1",
      step_tool: "list_contract_versions",
      step_status: "running",
      step_args: { contract_id: "CTR-CLOUD-2026" },
    });
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 2,
      step_call_id: "call_2",
      step_tool: "search_legal_redlines",
      step_status: "running",
      step_args: { query: "付款" },
    });
    // Out-of-order completion: call_2 finishes first, then call_1 finishes
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 2,
      step_call_id: "call_2",
      step_tool: "search_legal_redlines",
      step_status: "ok",
      summary: '{"status":"ok","redlines":[]}',
    });
    tasks = applySubagentProgressEvent(tasks, {
      type: "subagent_progress",
      task_id: "t1",
      domain: "contract_audit",
      tool_name: "run_contract_audit",
      status: "step",
      step_index: 1,
      step_call_id: "call_1",
      step_tool: "list_contract_versions",
      step_status: "ok",
      summary: '{"status":"ok","versions":["v1","v2","v3"]}',
    });

    expect(tasks[0]!.steps).toEqual([
      {
        index: 1,
        callId: "call_1",
        tool: "list_contract_versions",
        status: "ok",
        args: { contract_id: "CTR-CLOUD-2026" },
        summary: '{"status":"ok","versions":["v1","v2","v3"]}',
      },
      {
        index: 2,
        callId: "call_2",
        tool: "search_legal_redlines",
        status: "ok",
        args: { query: "付款" },
        summary: '{"status":"ok","redlines":[]}',
      },
    ]);
  });
});
