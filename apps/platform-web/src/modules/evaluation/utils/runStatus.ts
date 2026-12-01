import type { EvalRunItem } from "@/services/evaluation/studio";

export type StatusPillTone =
  | "neutral"
  | "info"
  | "success"
  | "warning"
  | "danger";

export interface RunStatusDisplay {
  tone: StatusPillTone;
  label: string;
}

const STATIC_RUN_STATUS_MAP: Record<string, RunStatusDisplay> = {
  completed: { tone: "success", label: "全部达标" },
  success: { tone: "success", label: "全部达标" },
  error: { tone: "danger", label: "执行异常" },
  cancelled: { tone: "neutral", label: "已中止" },
  paused: { tone: "warning", label: "已暂停" },
  running: { tone: "info", label: "评测中" },
  queued: { tone: "info", label: "排队中" },
  rescoring: { tone: "info", label: "重评中" },
};

/**
 * 将评测批次状态映射为语义化颜色与中文文案：
 * - 区分「部分未达标 / 未达标」（warning）与「执行异常」（danger）
 */
export function resolveRunStatusDisplay(
  run: Pick<EvalRunItem, "status" | "summary_metrics">,
): RunStatusDisplay {
  const status = run.status;
  if (status === "failed") {
    const summary = (run.summary_metrics ?? {}) as Record<string, any>;
    const progress = (summary.progress ?? {}) as Record<string, any>;
    const completed = Number(progress.completed ?? 0);
    const errorCount = Number(progress.error ?? 0);
    const activeTotal = Number(
      progress.active_total ?? progress.total ?? summary.total_cases ?? 0,
    );
    if (Boolean(summary.error) || (completed === 0 && errorCount > 0)) {
      return { tone: "danger", label: "执行异常" };
    }
    if (completed > 0 && activeTotal > 0) {
      const suffix = errorCount > 0 ? ` · ${errorCount} 故障` : "";
      return {
        tone: "warning",
        label: `部分未达标 (${completed}/${activeTotal} 通过${suffix})`,
      };
    }
    return { tone: "warning", label: "未达标" };
  }

  return STATIC_RUN_STATUS_MAP[status] ?? { tone: "neutral", label: status };
}
