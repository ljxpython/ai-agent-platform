import type {
  EvalRunItem,
  EvalRunProgress,
} from "@/services/evaluation/studio";

export type ArenaListEntry =
  | { type: "single"; run: EvalRunItem }
  | {
      type: "matrix";
      matrixGroupId: string;
      runs: EvalRunItem[];
      bestRun: EvalRunItem;
      createdAt: string;
    };

export function runScore(r: EvalRunItem): number | null {
  const m = r.summary_metrics as Record<string, unknown> | undefined;
  const val = m?.overall_score ?? m?.tsr_pass_at_1;
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

export function runPassRate(r: EvalRunItem): number | null {
  const m = r.summary_metrics as Record<string, unknown> | undefined;
  const val = m?.tsr_pass_at_1;
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

export function formatScorePct(val: number | null): string {
  if (val === null) return "-";
  return `${Math.round(val * 1000) / 10}%`;
}

export function formatScoreShort(val: number | null): string {
  if (val === null) return "-";
  return `${Math.round(val * 100)}%`;
}

export function formatDurationSeconds(r: EvalRunItem): {
  totalSec: number | null;
  avgSec: number | null;
} {
  const m = r.summary_metrics as Record<string, any> | undefined;
  const avgMs =
    typeof m?.duration_ms?.avg === "number"
      ? m.duration_ms.avg
      : typeof m?.duration_ms?.p50 === "number"
        ? m.duration_ms.p50
        : null;
  const totalCases =
    typeof m?.total_cases === "number" && m.total_cases > 0
      ? m.total_cases
      : null;

  if (r.created_at && r.finished_at) {
    const diffMs =
      new Date(r.finished_at).getTime() - new Date(r.created_at).getTime();
    if (diffMs > 0) {
      const totalSec = Math.round((diffMs / 1000) * 10) / 10;
      const avgSec = avgMs
        ? Math.round((avgMs / 1000) * 10) / 10
        : totalCases
          ? Math.round((totalSec / totalCases) * 10) / 10
          : null;
      return { totalSec, avgSec };
    }
  }
  if (avgMs !== null) {
    const avgSec = Math.round((avgMs / 1000) * 10) / 10;
    const totalSec = totalCases
      ? Math.round(avgSec * totalCases * 10) / 10
      : null;
    return { totalSec, avgSec };
  }
  return { totalSec: null, avgSec: null };
}

export function runProgress(r: EvalRunItem): EvalRunProgress {
  const m = r.summary_metrics as Record<string, any> | undefined;
  const p = m?.progress as Partial<EvalRunProgress> | undefined;
  if (p && typeof p.total === "number") {
    return {
      total: p.total,
      active_total: p.active_total ?? p.total,
      done: p.done ?? 0,
      completed: p.completed ?? 0,
      failed: p.failed ?? 0,
      error: p.error ?? 0,
      running: p.running ?? 0,
      pending: p.pending ?? 0,
      paused: p.paused ?? 0,
      cancelled: p.cancelled ?? 0,
      skipped_incompatible: p.skipped_incompatible ?? 0,
      percent: p.percent ?? 0,
    };
  }
  const total = typeof m?.total_cases === "number" ? m.total_cases : 0;
  return {
    total,
    active_total: total,
    done: 0,
    completed: 0,
    failed: 0,
    error: 0,
    running: 0,
    pending: total,
    paused: 0,
    cancelled: 0,
    skipped_incompatible: 0,
    percent: 0,
  };
}

export function latestLogLine(r: EvalRunItem): string | null {
  const arr = (r.summary_metrics as Record<string, any> | undefined)
    ?.recent_logs;
  if (Array.isArray(arr) && arr.length > 0) {
    return String(arr[arr.length - 1]);
  }
  return null;
}

export function buildMatrixEntries(runs: EvalRunItem[]): ArenaListEntry[] {
  const sorted = [...runs].sort((a, b) =>
    (b.created_at ?? "").localeCompare(a.created_at ?? ""),
  );
  const matrixBuckets = new Map<string, EvalRunItem[]>();
  for (const run of sorted) {
    if (run.matrix_group_id) {
      const bucket = matrixBuckets.get(run.matrix_group_id) ?? [];
      bucket.push(run);
      matrixBuckets.set(run.matrix_group_id, bucket);
    }
  }

  const emittedMatrix = new Set<string>();
  const entries: ArenaListEntry[] = [];
  for (const run of sorted) {
    if (run.matrix_group_id) {
      const groupRuns = matrixBuckets.get(run.matrix_group_id) ?? [];
      if (groupRuns.length > 1) {
        if (emittedMatrix.has(run.matrix_group_id)) continue;
        emittedMatrix.add(run.matrix_group_id);
        const byScore = [...groupRuns].sort(
          (a, b) => (runScore(b) ?? -1) - (runScore(a) ?? -1),
        );
        entries.push({
          type: "matrix",
          matrixGroupId: run.matrix_group_id,
          runs: groupRuns,
          bestRun: byScore[0],
          createdAt: groupRuns[0]?.created_at ?? "",
        });
        continue;
      }
    }
    entries.push({ type: "single", run });
  }
  return entries;
}

export function buildRunSelectLabel(r: EvalRunItem): string {
  const score = runScore(r);
  const scoreText = score !== null ? `${Math.round(score * 1000) / 10}%` : "--";
  const modelText = r.target_model_name || r.target_graph_id;
  const verText = r.version_num ? ` v${r.version_num}` : "";
  return `#${r.id.slice(0, 8)} · ${r.suite_name || r.suite_id.slice(0, 6)}${verText} · ${modelText} [${scoreText}]`;
}
