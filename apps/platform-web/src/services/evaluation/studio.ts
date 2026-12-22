import type { BaseMessage } from "@langchain/core/messages";
import {
  contentItems,
  extractReasoningFromMessage,
} from "@/modules/chat/transcript";
import { platformApiBaseUrl, platformHttpClient } from "@/services/http/client";
import { createLanggraphAuthorizedFetch } from "@/services/langgraph/client";
import type { RuntimeModelItem } from "@/types/management";

export interface FewShotExampleItem {
  tier: string;
  input_summary: string;
  output_summary: string;
  rationale: string;
}

export interface EvalSuiteVersionSummary {
  id: string;
  suite_id: string;
  version_num: number;
  content_hash: string;
  case_count: number;
  published_by: string;
  published_at: string | null;
}

export interface EvalSampleCasePreview {
  id: string;
  case_key: string;
  split: "dev" | "holdout";
  mode: "fixed" | "simulation";
  question: string;
  ground_truth: string;
  metrics_count: number;
}

export interface EvalSuiteItem {
  id: string;
  name: string;
  description: string;
  suite_type: "golden" | "regression" | "curated" | "benchmark";
  visibility?: "project" | "shared";
  can_manage?: boolean;
  owner_project_id: string;
  owner_project_name?: string | null;
  source_project_id: string | null;
  source_project_name?: string | null;
  default_graph_id:
    | "dearflow_agent"
    | "showcase_demo"
    | "reference_agent"
    | "workflow_demo";
  created_by: string;
  archived_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  case_count?: number;
  runs_count?: number;
  best_score?: number | null;
  latest_score?: number | null;
  sample_cases?: EvalSampleCasePreview[];
  latest_version?: EvalSuiteVersionSummary | null;
}

export interface EvalCaseItem {
  id: string;
  suite_id: string;
  case_key: string;
  split: "dev" | "holdout";
  schema_version: string;
  required_capabilities: string[];
  turns: Array<Record<string, unknown>>;
  simulation: Record<string, unknown> | null;
  expectations: Record<string, unknown>;
  metrics: Array<Record<string, unknown> | string>;
  metadata: Record<string, unknown>;
  updated_at: string | null;
}

export interface EvalRunProgress {
  total: number;
  active_total?: number;
  done: number;
  completed: number;
  failed: number;
  error: number;
  running: number;
  pending: number;
  paused: number;
  cancelled: number;
  skipped_incompatible: number;
  percent: number;
}

export interface EvalRunLogEntry {
  seq: number;
  level: "INFO" | "WARN" | "ERROR" | string;
  case_key: string | null;
  message: string;
  created_at: string | null;
}

export interface EvalRunLogsResponse {
  run_id: string;
  status: string;
  progress: EvalRunProgress;
  logs: EvalRunLogEntry[];
  last_seq: number;
}

export type SplitFilter = "all" | "dev" | "holdout";

export interface EvalRunItem {
  id: string;
  suite_id: string;
  suite_name?: string | null;
  version_id: string;
  version_num?: number | null;
  owner_project_id: string;
  target_project_id: string;
  target_project_name?: string | null;
  target_graph_id: string;
  target_agent_id: string;
  target_model_id: string;
  target_model_name?: string | null;
  judge_model_id: string | null;
  judge_model_name?: string | null;
  embedding_model_id: string | null;
  matrix_group_id: string | null;
  trigger_type?: string;
  patrol_schedule_id?: string | null;
  patrol_name?: string | null;
  mode: string;
  concurrency: number;
  repeat_k: number;
  split_filter?: SplitFilter;
  judge_position_swap?: boolean;
  judge_reason_language?: "zh" | "en";
  status: string;
  gate_exit_code: number | null;
  summary_metrics: Record<string, unknown>;
  created_by: string;
  created_at: string | null;
  finished_at: string | null;
}

export interface EvalCaseFixturePreview {
  name: string;
  kind: "image" | "text" | "binary";
  mime: string;
  size_bytes: number;
  data_url?: string;
  text_preview?: string;
}

export interface EvalRunCaseSnapshot {
  mode: "single_turn" | "multi_turn" | "simulation";
  prompt_summary: string;
  turns: Array<Record<string, unknown>>;
  simulation: Record<string, unknown> | null;
  expected_answer: string;
  expectations: Record<string, unknown>;
  metrics: Array<Record<string, unknown> | string>;
  fixtures: EvalCaseFixturePreview[];
}

export interface EvalHumanReviewItem {
  id: string;
  run_case_id: string;
  reviewer_id: string;
  human_verdict: "pass" | "fail";
  reason: string;
  aligned_with_judge: boolean | null;
  created_at: string | null;
}

export interface EvalRunCaseItem {
  id: string;
  run_id: string;
  case_key: string;
  attempt_idx: number;
  status: string;
  thread_id: string | null;
  trace_ids: string[];
  rule_passed: boolean | null;
  overall_score: number | null;
  duration_ms: number | null;
  ttft_ms: number | null;
  token_usage: Record<string, unknown>;
  cost_usd: number | null;
  error_category: string | null;
  evidence_path: string | null;
  results: Record<string, unknown>;
  case_snapshot?: EvalRunCaseSnapshot | null;
  latest_review?: EvalHumanReviewItem | null;
  reviews?: EvalHumanReviewItem[];
  few_shot_counts?: Record<string, number>;
}

export interface ReadinessResult {
  ready: boolean;
  contract_ok?: boolean;
  contract_warning?: string | null;
  target_project_id: string;
  graph_id: string;
  graph_features: Record<string, boolean>;
  is_sandbox: boolean;
  sandbox_warning: string | null;
  missing_models: string[];
  incompatible_cases: Array<{
    case_key: string;
    missing_capabilities: string[];
  }>;
}

export interface CompareToolEventItem {
  name: string;
  status: string;
  duration_ms?: number | null;
}

export interface CompareToolDiff {
  jaccard_similarity: number;
  shared_tools: string[];
  baseline_unique_tools: string[];
  candidate_unique_tools: string[];
  baseline_count: number;
  candidate_count: number;
}

export interface CompareMetricDiffItem {
  layer: string;
  baseline: number | null;
  candidate: number | null;
  delta: number | null;
  percentage_delta: number | null;
  baseline_pass_rate?: number | null;
  candidate_pass_rate?: number | null;
}

export interface CompareWinTieLoss {
  total_cases: number;
  candidate_won: number;
  baseline_won: number;
  tie: number;
  regressed: number;
  improved: number;
}

export interface CompareSidePayload {
  status: string;
  rule_passed: boolean | null;
  overall_score: number | null;
  ttft_ms: number | null;
  duration_ms: number | null;
  cost_usd: number | null;
  token_usage?: Record<string, unknown>;
  error_category?: string | null;
  final_answer?: string | null;
  metrics?: Array<Record<string, unknown>>;
  tool_events?: CompareToolEventItem[];
  simulation?: Record<string, unknown> | null;
  timing_breakdown?: Record<string, number | null>;
  transcript?: Array<Record<string, unknown>>;
  thread_id?: string | null;
  trace_ids?: string[];
}

export interface CompareDiffCaseItem {
  case_key: string;
  attempt_idx: number;
  mode?: string;
  question?: string;
  expected_answer?: string;
  baseline_score: number | null;
  candidate_score: number | null;
  score_delta?: number | null;
  baseline_status?: string | null;
  candidate_status?: string | null;
  baseline_ttft_ms?: number | null;
  candidate_ttft_ms?: number | null;
  baseline_duration_ms?: number | null;
  candidate_duration_ms?: number | null;
  baseline?: CompareSidePayload | null;
  candidate?: CompareSidePayload | null;
  tool_diff?: CompareToolDiff | null;
}

export interface CompareRunsResult {
  compatible: boolean;
  baseline: EvalRunItem;
  candidate: EvalRunItem;
  counts: { regressed: number; improved: number; unchanged: number };
  macro_summary?: {
    metric_diffs: Record<string, CompareMetricDiffItem>;
    win_tie_loss: CompareWinTieLoss;
  };
  regressed: CompareDiffCaseItem[];
  improved: CompareDiffCaseItem[];
  unchanged: CompareDiffCaseItem[];
}

export interface PatrolGateConfigPayload {
  min_tsr: number;
  min_l1_pass_rate: number;
  max_loop_rate: number;
  max_p95_ttft_ms: number | null;
  max_total_cost_usd?: number | null;
  max_avg_agent_cost_usd?: number | null;
  regression_drop_threshold: number;
  ttft_spike_ratio: number;
  max_cost_spike_ratio?: number;
  consecutive_alert_threshold: number;
}

export interface PatrolScheduleItem {
  id: string;
  name: string;
  suite_id: string;
  suite_name?: string | null;
  version_id: string | null;
  version_policy: "latest_published" | "pinned";
  owner_project_id: string;
  target_project_id: string;
  target_project_name?: string | null;
  target_graph_id: string;
  target_agent_id: string | null;
  target_agent_name?: string | null;
  target_model_id: string | null;
  target_model_name?: string | null;
  judge_model_id: string | null;
  judge_model_name?: string | null;
  embedding_model_id: string | null;
  case_keys: string[];
  split_filter?: SplitFilter;
  concurrency: number;
  repeat_k: number;
  skip_incompatible: boolean;
  confirm_non_sandbox: boolean;
  cron_expr: string;
  timezone: string;
  enabled: boolean;
  concurrency_policy: "forbid" | "allow";
  gate_config: Partial<PatrolGateConfigPayload>;
  notify_channels: string[];
  notify_on_recovery: boolean;
  next_run_at: string | null;
  last_triggered_at: string | null;
  last_status: string;
  last_message: string;
  consecutive_failures: number;
  last_run_id: string | null;
  last_run_status?: string | null;
  last_run_gate_exit_code?: number | null;
  last_run_score?: number | null;
  created_by: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface PatrolCreatePayload {
  name: string;
  suite_id: string;
  version_policy: "latest_published" | "pinned";
  version_id?: string | null;
  target_project_id: string;
  target_graph_id?: EvalSuiteItem["default_graph_id"] | null;
  target_agent_id: string;
  target_model_id: string;
  judge_model_id?: string | null;
  embedding_model_id?: string | null;
  case_keys?: string[];
  split_filter?: SplitFilter;
  concurrency?: number;
  repeat_k?: number;
  skip_incompatible?: boolean;
  confirm_non_sandbox?: boolean;
  cron_expr: string;
  timezone?: string;
  enabled?: boolean;
  concurrency_policy?: "forbid" | "allow";
  gate_config?: Partial<PatrolGateConfigPayload>;
  notify_channels?: string[];
  notify_on_recovery?: boolean;
}

export type PatrolUpdatePayload = Partial<
  Omit<PatrolCreatePayload, "suite_id">
>;

export interface CronPreviewResult {
  cron_expr: string;
  timezone: string;
  next_runs: string[];
  next_runs_utc: string[];
}

export interface CaseUpsertPayload {
  case_key: string;
  split: "dev" | "holdout";
  schema_version?: string;
  required_capabilities?: string[];
  turns: Array<Record<string, unknown>>;
  simulation: Record<string, unknown> | null;
  expectations: Record<string, unknown>;
  metrics: Array<Record<string, unknown> | string>;
  metadata?: Record<string, unknown>;
}

function projectHeaders(projectId: string) {
  return { "X-Project-Id": projectId };
}

export function isFaultInjectionTestModel(
  model: Pick<RuntimeModelItem, "model" | "display_name">,
): boolean {
  const m = (model.model || "").toLowerCase();
  const d = (model.display_name || "").toLowerCase();
  return (
    m.includes("broken") || d.includes("故障测试") || d.includes("模拟宕机")
  );
}

export function pickPreferredDeepSeekModelId(
  models: RuntimeModelItem[],
): string {
  const enabled = models.filter(
    (m) => m.enabled && !isFaultInjectionTestModel(m),
  );
  const candidates =
    enabled.length > 0 ? enabled : models.filter((m) => m.enabled);
  const exactChickener = candidates.find(
    (m) =>
      m.provider.toLowerCase() === "chickener" &&
      (m.model.toLowerCase().includes("deepseek") ||
        m.display_name.toLowerCase().includes("deepseek")),
  );
  if (exactChickener) return exactChickener.id;
  const anyChickener = candidates.find(
    (m) => m.provider.toLowerCase() === "chickener",
  );
  if (anyChickener) return anyChickener.id;
  const exactXiaok = candidates.find(
    (m) =>
      m.provider.toLowerCase() === "xiaok" &&
      (m.model.toLowerCase().includes("deepseek") ||
        m.display_name.toLowerCase().includes("deepseek")),
  );
  if (exactXiaok) return exactXiaok.id;
  const anyXiaok = candidates.find(
    (m) =>
      m.provider.toLowerCase() === "xiaok" ||
      m.display_name.toLowerCase().includes("xiaok"),
  );
  if (anyXiaok) return anyXiaok.id;
  const anyDeepSeek = candidates.find(
    (m) =>
      m.model.toLowerCase().includes("deepseek") ||
      m.display_name.toLowerCase().includes("deepseek"),
  );
  if (anyDeepSeek) return anyDeepSeek.id;
  return candidates[0]?.id ?? "";
}

export async function listSuites(projectId: string): Promise<EvalSuiteItem[]> {
  const { data } = await platformHttpClient.get<{ items: EvalSuiteItem[] }>(
    "/api/evaluation/studio/suites",
    { headers: projectHeaders(projectId) },
  );
  return data.items;
}

export async function createSuite(
  projectId: string,
  payload: {
    name: string;
    description: string;
    suite_type: EvalSuiteItem["suite_type"];
    visibility?: "project" | "shared";
    default_graph_id: EvalSuiteItem["default_graph_id"];
  },
): Promise<EvalSuiteItem> {
  const { data } = await platformHttpClient.post<EvalSuiteItem>(
    "/api/evaluation/studio/suites",
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function updateSuite(
  projectId: string,
  suiteId: string,
  payload: {
    name?: string;
    description?: string;
    suite_type?: EvalSuiteItem["suite_type"];
    visibility?: "project" | "shared";
    default_graph_id?: EvalSuiteItem["default_graph_id"];
    archived?: boolean;
  },
): Promise<EvalSuiteItem> {
  const { data } = await platformHttpClient.patch<EvalSuiteItem>(
    `/api/evaluation/studio/suites/${suiteId}`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function archiveSuite(
  projectId: string,
  suiteId: string,
): Promise<void> {
  await platformHttpClient.delete(`/api/evaluation/studio/suites/${suiteId}`, {
    headers: projectHeaders(projectId),
  });
}

export interface SourceSessionItem {
  thread_id: string;
  title: string;
  agent_id?: string | null;
  graph_id?: string | null;
  created_at: string;
  status: string;
}

export interface SourceSessionPage {
  items: SourceSessionItem[];
  scanned: number;
  next_offset: number | null;
  limited: boolean;
  notice: string;
}

export interface BadCaseCandidateItem extends SourceSessionItem {
  signal_type: "thread_error" | "interrupted_pending" | string;
  signal_label: string;
  already_converted: boolean;
  recommended_suite_type: string;
}

export interface BadCaseCandidatesResponse {
  project_id: string;
  days: number;
  scanned: number;
  total_candidates: number;
  items: BadCaseCandidateItem[];
  notice: string;
}

export interface SessionConversionAccepted {
  status: "accepted";
  mode: "ai_copilot";
  reused?: boolean;
  task_id: string;
  suite_id: string;
  suite_name: string;
  poll_url: string;
  action_url: string;
  message: string;
}

export interface SessionConversionSyncResult {
  suite: EvalSuiteItem;
  cases: EvalCaseItem[];
  versions: EvalSuiteVersionSummary[];
  imported?: number;
  skipped?: string[];
  failures?: Array<{ thread_id?: string; reason: string }>;
  imported_keys?: string[];
}

export function isConversionAccepted(
  res: SessionConversionSyncResult | SessionConversionAccepted,
): res is SessionConversionAccepted {
  return "status" in res && res.status === "accepted";
}

export interface SessionConversionTaskStatus {
  task_id: string;
  project_id: string;
  suite_id: string;
  suite_name: string;
  status: "queued" | "collecting" | "generating" | "completed" | "failed";
  total_sessions: number;
  processed_sessions: number;
  created_case_keys: string[];
  failures: Array<{ thread_id?: string; reason: string }>;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export async function listSourceSessions(
  projectId: string,
  payload: {
    source_project_id?: string;
    agent_id?: string;
    since?: string | null;
    until?: string | null;
    status?: "all" | "idle" | "busy" | "interrupted" | "error";
    offset?: number;
  },
): Promise<SourceSessionPage> {
  const { data } = await platformHttpClient.post<SourceSessionPage>(
    "/api/evaluation/studio/source-sessions",
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function listBadCaseCandidates(
  projectId: string,
  params?: {
    source_project_id?: string;
    days?: number;
    include_converted?: boolean;
  },
): Promise<BadCaseCandidatesResponse> {
  const { data } = await platformHttpClient.get<BadCaseCandidatesResponse>(
    "/api/evaluation/studio/bad-case-candidates",
    {
      headers: projectHeaders(projectId),
      params: {
        ...(params?.source_project_id
          ? { source_project_id: params.source_project_id }
          : {}),
        ...(params?.days ? { days: params.days } : {}),
        ...(params?.include_converted ? { include_converted: true } : {}),
      },
    },
  );
  return data;
}

export async function createSuiteFromSessions(
  projectId: string,
  payload: {
    name: string;
    description?: string;
    suite_type?: EvalSuiteItem["suite_type"];
    source_project_id?: string;
    default_graph_id?: EvalSuiteItem["default_graph_id"];
    thread_ids: string[];
    agent_id?: string;
    mode?: "quick" | "ai_copilot";
    model_id?: string;
    request_id?: string;
    data_class?: "business" | "synthetic";
    material_consent?: boolean;
    synthetic_attestation?: boolean;
    instruction?: string;
  },
): Promise<SessionConversionSyncResult | SessionConversionAccepted> {
  const { data } = await platformHttpClient.post<
    SessionConversionSyncResult | SessionConversionAccepted
  >("/api/evaluation/studio/suites/from-sessions", payload, {
    headers: projectHeaders(projectId),
    timeout: 60000,
  });
  return data;
}

export async function appendCasesFromSessions(
  projectId: string,
  suiteId: string,
  payload: {
    source_project_id?: string;
    thread_ids: string[];
    mode?: "quick" | "ai_copilot";
    on_conflict?: "rename" | "skip" | "overwrite";
    model_id?: string;
    request_id?: string;
    data_class?: "business" | "synthetic";
    material_consent?: boolean;
    synthetic_attestation?: boolean;
    instruction?: string;
  },
): Promise<SessionConversionSyncResult | SessionConversionAccepted> {
  const { data } = await platformHttpClient.post<
    SessionConversionSyncResult | SessionConversionAccepted
  >(`/api/evaluation/studio/suites/${suiteId}/cases/from-sessions`, payload, {
    headers: projectHeaders(projectId),
    timeout: 60000,
  });
  return data;
}

export async function getSessionConversionTask(
  projectId: string,
  taskId: string,
): Promise<SessionConversionTaskStatus> {
  const { data } = await platformHttpClient.get<SessionConversionTaskStatus>(
    `/api/evaluation/studio/session-conversions/${taskId}`,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function getSuiteDetail(
  projectId: string,
  suiteId: string,
): Promise<{
  suite: EvalSuiteItem;
  cases: EvalCaseItem[];
  versions: EvalSuiteVersionSummary[];
}> {
  const { data } = await platformHttpClient.get<{
    suite: EvalSuiteItem;
    cases: EvalCaseItem[];
    versions: EvalSuiteVersionSummary[];
  }>(`/api/evaluation/studio/suites/${suiteId}`, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export async function upsertCase(
  projectId: string,
  suiteId: string,
  payload: CaseUpsertPayload,
): Promise<EvalCaseItem> {
  const { data } = await platformHttpClient.put<EvalCaseItem>(
    `/api/evaluation/studio/suites/${suiteId}/cases`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function importSuiteCases(
  projectId: string,
  suiteId: string,
  items: CaseUpsertPayload[],
): Promise<{ imported: number; items: EvalCaseItem[] }> {
  const { data } = await platformHttpClient.post<{
    imported: number;
    items: EvalCaseItem[];
  }>(
    `/api/evaluation/studio/suites/${suiteId}/cases/import`,
    { items },
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function importCasesFromSuite(
  projectId: string,
  targetSuiteId: string,
  payload: {
    source_suite_id: string;
    case_keys: string[];
    on_conflict: "skip" | "overwrite";
  },
): Promise<{
  imported: number;
  overwritten: number;
  skipped: string[];
  imported_keys: string[];
  overwritten_keys: string[];
}> {
  const { data } = await platformHttpClient.post<{
    imported: number;
    overwritten: number;
    skipped: string[];
    imported_keys: string[];
    overwritten_keys: string[];
  }>(
    `/api/evaluation/studio/suites/${targetSuiteId}/cases/import-from-suite`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function deleteCase(
  projectId: string,
  suiteId: string,
  caseKey: string,
): Promise<void> {
  await platformHttpClient.delete(
    `/api/evaluation/studio/suites/${suiteId}/cases/${encodeURIComponent(caseKey)}`,
    { headers: projectHeaders(projectId) },
  );
}

export async function publishSuiteVersion(
  projectId: string,
  suiteId: string,
  note = "",
): Promise<EvalSuiteVersionSummary> {
  const { data } = await platformHttpClient.post<EvalSuiteVersionSummary>(
    `/api/evaluation/studio/suites/${suiteId}/publish`,
    { note },
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function checkReadiness(
  projectId: string,
  payload: {
    suite_id: string;
    target_project_id: string;
    agent_id: string;
    model_id: string;
    judge_model_id?: string | null;
    embedding_model_id?: string | null;
    case_keys?: string[];
    split_filter?: SplitFilter;
  },
): Promise<ReadinessResult> {
  const { data } = await platformHttpClient.post<ReadinessResult>(
    "/api/evaluation/studio/readiness",
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function createRun(
  projectId: string,
  payload: {
    suite_id: string;
    version_id: string;
    target_project_id: string;
    agent_id: string;
    model_id: string;
    judge_model_id?: string | null;
    embedding_model_id?: string | null;
    concurrency: number;
    repeat_k: number;
    confirm_non_sandbox: boolean;
    skip_incompatible: boolean;
    judge_position_swap?: boolean;
    judge_reason_language?: "zh" | "en";
    case_keys?: string[];
    split_filter?: SplitFilter;
  },
): Promise<EvalRunItem> {
  const { data } = await platformHttpClient.post<EvalRunItem>(
    "/api/evaluation/studio/runs",
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function createMatrixRuns(
  projectId: string,
  payload: {
    suite_id: string;
    version_id: string;
    target_project_id: string;
    judge_model_id?: string | null;
    embedding_model_id?: string | null;
    concurrency: number;
    repeat_k: number;
    confirm_non_sandbox: boolean;
    judge_position_swap?: boolean;
    judge_reason_language?: "zh" | "en";
    variants: Array<{ agent_id: string; model_id: string; label?: string }>;
    case_keys?: string[];
    split_filter?: SplitFilter;
  },
): Promise<{ matrix_group_id: string; runs: EvalRunItem[] }> {
  const { data } = await platformHttpClient.post<{
    matrix_group_id: string;
    runs: EvalRunItem[];
  }>("/api/evaluation/studio/runs/matrix", payload, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export async function listRuns(
  projectId: string,
  suiteId?: string,
): Promise<EvalRunItem[]> {
  const { data } = await platformHttpClient.get<{ items: EvalRunItem[] }>(
    "/api/evaluation/studio/runs",
    {
      headers: projectHeaders(projectId),
      params: suiteId ? { suite_id: suiteId } : undefined,
    },
  );
  return data.items;
}

export async function getRunDetail(
  projectId: string,
  runId: string,
): Promise<{ run: EvalRunItem; cases: EvalRunCaseItem[] }> {
  const { data } = await platformHttpClient.get<{
    run: EvalRunItem;
    cases: EvalRunCaseItem[];
  }>(`/api/evaluation/studio/runs/${runId}`, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export async function controlRun(
  projectId: string,
  runId: string,
  action: "pause" | "resume" | "retry_failed" | "rescore" | "cancel",
): Promise<EvalRunItem> {
  const { data } = await platformHttpClient.post<EvalRunItem>(
    `/api/evaluation/studio/runs/${runId}/control`,
    { action },
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function deleteRun(
  projectId: string,
  runId: string,
): Promise<{ deleted: boolean; run_id: string }> {
  const { data } = await platformHttpClient.delete<{
    deleted: boolean;
    run_id: string;
  }>(`/api/evaluation/studio/runs/${runId}`, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export async function getRunLogs(
  projectId: string,
  runId: string,
  params?: {
    after_seq?: number;
    limit?: number;
    case_key?: string;
    level?: string;
  },
): Promise<EvalRunLogsResponse> {
  const { data } = await platformHttpClient.get<EvalRunLogsResponse>(
    `/api/evaluation/studio/runs/${runId}/logs`,
    {
      headers: projectHeaders(projectId),
      params,
    },
  );
  return data;
}

export async function compareRuns(
  projectId: string,
  baselineId: string,
  candidateId: string,
): Promise<CompareRunsResult> {
  const { data } = await platformHttpClient.get<CompareRunsResult>(
    "/api/evaluation/studio/runs/compare",
    {
      headers: projectHeaders(projectId),
      params: { baseline_id: baselineId, candidate_id: candidateId },
    },
  );
  return data;
}

export async function submitHumanReview(
  projectId: string,
  runCaseId: string,
  payload: { human_verdict: "pass" | "fail"; reason: string },
): Promise<EvalHumanReviewItem> {
  const { data } = await platformHttpClient.post<EvalHumanReviewItem>(
    `/api/evaluation/studio/run-cases/${runCaseId}/review`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function updateHumanReview(
  projectId: string,
  reviewId: string,
  payload: { human_verdict: "pass" | "fail"; reason: string },
): Promise<EvalHumanReviewItem> {
  const { data } = await platformHttpClient.patch<EvalHumanReviewItem>(
    `/api/evaluation/studio/reviews/${reviewId}`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function deleteHumanReview(
  projectId: string,
  reviewId: string,
): Promise<{ deleted: boolean; review_id: string }> {
  const { data } = await platformHttpClient.delete<{
    deleted: boolean;
    review_id: string;
  }>(`/api/evaluation/studio/reviews/${reviewId}`, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export interface HumanReviewLedgerItem extends EvalHumanReviewItem {
  run_id: string;
  suite_id: string;
  suite_name?: string | null;
  case_key: string;
  attempt_idx: number;
  overall_score: number | null;
  judge_verdict: "pass" | "fail";
  run_created_at: string | null;
}

export interface HumanReviewLedgerResponse {
  summary: {
    total: number;
    pass_count: number;
    fail_count: number;
    aligned_count: number;
    override_count: number;
    compared_count?: number;
    alignment_rate: number | null;
    cohens_kappa?: number | null;
    kappa_status?: "insufficient_samples" | "warning" | "healthy";
  };
  items: HumanReviewLedgerItem[];
}

export interface BlindReviewSampleItem {
  run_case_id: string;
  run_id: string;
  case_key: string;
  attempt_idx: number;
  already_reviewed: boolean;
  case_snapshot: EvalRunCaseSnapshot | null;
  final_answer: string;
  transcript: Array<Record<string, unknown>>;
  tool_events: Array<{
    name?: string;
    status?: string;
    args?: Record<string, unknown>;
  }>;
  simulation: Record<string, unknown> | null;
  judge_verdict?: "pass" | "fail";
  overall_score?: number | null;
}

export interface RunReviewSampleResponse {
  run_id: string;
  blind: boolean;
  ratio: number;
  eligible_count: number;
  reviewed_count: number;
  remaining_count: number;
  sample_count: number;
  items: BlindReviewSampleItem[];
}

export async function getRunReviewSample(
  projectId: string,
  runId: string,
  params?: { ratio?: number; blind?: boolean; include_reviewed?: boolean },
): Promise<RunReviewSampleResponse> {
  const { data } = await platformHttpClient.get<RunReviewSampleResponse>(
    `/api/evaluation/studio/runs/${runId}/review-sample`,
    {
      headers: projectHeaders(projectId),
      params,
    },
  );
  return data;
}

export interface SuiteFewShotEntry {
  tier: string;
  rationale: string;
  input_summary: string;
  output_summary: string;
}

export interface SuiteFewShotLedgerItem {
  case_key: string;
  metric_name: string;
  examples: SuiteFewShotEntry[];
  count: number;
  updated_at: string | null;
}

export interface SuiteFewShotLedgerResponse {
  suite_id: string;
  suite_name: string;
  can_manage: boolean;
  latest_version_num: number | null;
  total_examples: number;
  items: SuiteFewShotLedgerItem[];
}

export async function listHumanReviews(
  projectId: string,
  params?: {
    suite_id?: string;
    run_id?: string;
    verdict?: "pass" | "fail";
    override_only?: boolean;
  },
): Promise<HumanReviewLedgerResponse> {
  const { data } = await platformHttpClient.get<HumanReviewLedgerResponse>(
    "/api/evaluation/studio/reviews",
    {
      headers: projectHeaders(projectId),
      params,
    },
  );
  return data;
}

export async function listSuiteFewShots(
  projectId: string,
  suiteId: string,
): Promise<SuiteFewShotLedgerResponse> {
  const { data } = await platformHttpClient.get<SuiteFewShotLedgerResponse>(
    `/api/evaluation/studio/suites/${suiteId}/few-shots`,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function updateCaseFewShots(
  projectId: string,
  suiteId: string,
  caseKey: string,
  payload: { metric_name: string; examples: SuiteFewShotEntry[] },
): Promise<{
  suite_id: string;
  case_key: string;
  metric_name: string;
  examples: SuiteFewShotEntry[];
  count: number;
}> {
  const { data } = await platformHttpClient.patch(
    `/api/evaluation/studio/suites/${suiteId}/cases/${encodeURIComponent(caseKey)}/few-shots`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function promoteFewShotExample(
  projectId: string,
  runCaseId: string,
  payload: {
    metric_name: string;
    tier: string;
    rationale: string;
    input_summary?: string;
    output_summary?: string;
  },
): Promise<{
  case_key: string;
  metric_name: string;
  examples_count: number;
  case: EvalCaseItem;
}> {
  const { data } = await platformHttpClient.post<{
    case_key: string;
    metric_name: string;
    examples_count: number;
    case: EvalCaseItem;
  }>(
    `/api/evaluation/studio/run-cases/${runCaseId}/promote-few-shot`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function listPatrols(
  projectId: string,
): Promise<PatrolScheduleItem[]> {
  const { data } = await platformHttpClient.get<{
    items: PatrolScheduleItem[];
  }>("/api/evaluation/studio/patrols", { headers: projectHeaders(projectId) });
  return data.items;
}

export async function createPatrol(
  projectId: string,
  payload: PatrolCreatePayload,
): Promise<PatrolScheduleItem> {
  const { data } = await platformHttpClient.post<PatrolScheduleItem>(
    "/api/evaluation/studio/patrols",
    payload,
    {
      headers: projectHeaders(projectId),
    },
  );
  return data;
}

export async function updatePatrol(
  projectId: string,
  scheduleId: string,
  payload: PatrolUpdatePayload,
): Promise<PatrolScheduleItem> {
  const { data } = await platformHttpClient.patch<PatrolScheduleItem>(
    `/api/evaluation/studio/patrols/${scheduleId}`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function deletePatrol(
  projectId: string,
  scheduleId: string,
): Promise<{ deleted: boolean; id: string }> {
  const { data } = await platformHttpClient.delete<{
    deleted: boolean;
    id: string;
  }>(`/api/evaluation/studio/patrols/${scheduleId}`, {
    headers: projectHeaders(projectId),
  });
  return data;
}

export async function triggerPatrol(
  projectId: string,
  scheduleId: string,
): Promise<{
  status: string;
  run: EvalRunItem;
  schedule: PatrolScheduleItem;
}> {
  const { data } = await platformHttpClient.post<{
    status: string;
    run: EvalRunItem;
    schedule: PatrolScheduleItem;
  }>(
    `/api/evaluation/studio/patrols/${scheduleId}/trigger`,
    {},
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function previewPatrolCron(
  projectId: string,
  payload: { cron_expr: string; timezone?: string; count?: number },
): Promise<CronPreviewResult> {
  const { data } = await platformHttpClient.post<CronPreviewResult>(
    "/api/evaluation/studio/patrols/cron-preview",
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function setSandboxFlag(
  projectId: string,
  isSandbox: boolean,
): Promise<{ project_id: string; is_sandbox: boolean }> {
  const { data } = await platformHttpClient.put<{
    project_id: string;
    is_sandbox: boolean;
  }>(
    "/api/evaluation/studio/sandbox",
    { is_sandbox: isSandbox },
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export interface ExpertThreadItem {
  thread_id: string;
  title: string;
  ref_id?: string | null;
  status: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export async function listExpertThreads(
  projectId: string,
  graphId: "eval_copilot" | "eval_diagnosis",
  refId?: string | null,
): Promise<ExpertThreadItem[]> {
  const { data } = await platformHttpClient.get<{ items: ExpertThreadItem[] }>(
    "/api/evaluation/studio/experts/threads",
    {
      params: {
        graph_id: graphId,
        ...(refId ? { ref_id: refId } : {}),
      },
      headers: projectHeaders(projectId),
    },
  );
  return data.items ?? [];
}

export async function createExpertThread(
  projectId: string,
  graphId: "eval_copilot" | "eval_diagnosis",
  title = "",
  refId?: string | null,
): Promise<{ thread_id: string }> {
  const { data } = await platformHttpClient.post<{ thread_id: string }>(
    "/api/evaluation/studio/experts/threads",
    { graph_id: graphId, title, ...(refId ? { ref_id: refId } : {}) },
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function getExpertThreadState(
  projectId: string,
  threadId: string,
): Promise<{
  thread_id: string;
  status?: string | null;
  active_run_id?: string | null;
  last_error?: string | null;
  active_trial_run_id?: string | null;
  interrupts: ExpertInterruptRequest[];
  messages: Array<{
    id: string;
    role: "user" | "assistant";
    content: string;
    reasoning?: string;
    toolCalls?: string[];
  }>;
}> {
  const { data } = await platformHttpClient.get<{
    thread_id: string;
    status?: string | null;
    active_run_id?: string | null;
    last_error?: string | null;
    active_trial_run_id?: string | null;
    interrupts?: unknown;
    messages?: Array<{
      id: string;
      role: "user" | "assistant";
      content: unknown;
      reasoning?: unknown;
      tool_calls?: string[];
      additional_kwargs?: Record<string, unknown>;
      response_metadata?: Record<string, unknown>;
    }>;
  }>(
    `/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/state`,
    { headers: projectHeaders(projectId) },
  );
  const messages = Array.isArray(data.messages)
    ? data.messages.map((m) => {
        if (m.role !== "assistant") {
          return {
            id: m.id,
            role: m.role,
            content: extractTextBlocks(m.content),
          };
        }
        const split = splitExpertContentAndReasoning(m.content, m);
        const toolCalls = Array.isArray(m.tool_calls)
          ? m.tool_calls.map(String).filter(Boolean)
          : [];
        return {
          id: m.id,
          role: m.role,
          content: split.content,
          ...(split.reasoning ? { reasoning: split.reasoning } : {}),
          ...(toolCalls.length > 0 ? { toolCalls } : {}),
        };
      })
    : [];
  return {
    thread_id: data.thread_id,
    status: data.status,
    active_run_id: data.active_run_id ?? null,
    last_error: data.last_error ?? null,
    active_trial_run_id: data.active_trial_run_id ?? null,
    interrupts: data.interrupts ? parseExpertInterrupts(data.interrupts) : [],
    messages,
  };
}

export function splitExpertContentAndReasoning(
  rawContent: unknown,
  rawMsg?: unknown,
): { content: string; reasoning: string } {
  const items =
    rawContent == null || rawContent === ""
      ? []
      : contentItems(rawContent, "expert");
  const textParts: string[] = [];
  const reasoningParts: string[] = [];
  for (const item of items) {
    if (item.kind === "reasoning" && item.text.trim()) {
      reasoningParts.push(item.text.trim());
    } else if (item.kind === "text" && item.text) {
      textParts.push(item.text);
    }
  }
  const msgObj =
    rawMsg && typeof rawMsg === "object"
      ? (rawMsg as Record<string, unknown>)
      : null;
  const directReasoning =
    typeof msgObj?.reasoning === "string" ? msgObj.reasoning.trim() : "";
  const metadataReasoning = msgObj
    ? extractReasoningFromMessage(msgObj as unknown as BaseMessage)
    : "";
  const combinedReasoning =
    reasoningParts.join("\n").trim() || directReasoning || metadataReasoning;
  return {
    content: textParts.join(""),
    reasoning: combinedReasoning,
  };
}

function extractTextBlocks(content: unknown): string {
  return splitExpertContentAndReasoning(content).content;
}

function unwrapExpertChunk(
  rawEventName: string,
  parsed: unknown,
): { method: string; data: unknown } {
  const baseEvent = rawEventName.split("|")[0] || "";
  if (
    parsed &&
    typeof parsed === "object" &&
    "method" in parsed &&
    typeof (parsed as { method?: unknown }).method === "string" &&
    "params" in parsed &&
    (parsed as { params?: unknown }).params &&
    typeof (parsed as { params: unknown }).params === "object"
  ) {
    const params = (
      parsed as { method: string; params: Record<string, unknown> }
    ).params;
    const method = baseEvent || (parsed as { method: string }).method;
    return { method, data: "data" in params ? params.data : params };
  }
  return { method: baseEvent, data: parsed };
}

function extractDeltaChunksFromMessagesArray(items: unknown[]): {
  textDelta: string;
  reasoningDelta: string;
  messageId: string;
} {
  let textDelta = "";
  let reasoningDelta = "";
  let messageId = "";
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    const obj = item as Record<string, unknown>;
    if (!messageId) {
      const candidateId = String(obj.id ?? obj.message_id ?? "").trim();
      if (candidateId) messageId = candidateId;
    }
    const eventType = typeof obj.event === "string" ? obj.event : "";
    // LangChain protocol lifecycle events (`message-start`, `content-block-start`,
    // `content-block-finish`, `message-finish`) carry finalized/skeleton blocks that
    // duplicate streamed `content-block-delta` payloads; skip non-delta lifecycle items.
    if (eventType && eventType !== "content-block-delta") {
      continue;
    }

    if (obj.delta && typeof obj.delta === "object") {
      const deltaObj = obj.delta as {
        type?: unknown;
        text?: unknown;
        reasoning?: unknown;
        reasoning_content?: unknown;
      };
      if (deltaObj.type === "reasoning-delta") {
        const r =
          typeof deltaObj.reasoning === "string"
            ? deltaObj.reasoning
            : typeof deltaObj.reasoning_content === "string"
              ? deltaObj.reasoning_content
              : typeof deltaObj.text === "string"
                ? deltaObj.text
                : "";
        if (r) reasoningDelta += r;
      } else {
        if (typeof deltaObj.text === "string") textDelta += deltaObj.text;
        if (typeof deltaObj.reasoning === "string") {
          reasoningDelta += deltaObj.reasoning;
        } else if (typeof deltaObj.reasoning_content === "string") {
          reasoningDelta += deltaObj.reasoning_content;
        }
      }
    } else if (typeof obj.delta === "string") {
      textDelta += obj.delta;
    } else if (typeof obj.text === "string") {
      textDelta += obj.text;
    } else if (
      !eventType &&
      obj.content &&
      (obj.role === "assistant" ||
        obj.type === "ai" ||
        obj.type === "AIMessageChunk" ||
        (!obj.role &&
          obj.type !== "tool" &&
          obj.type !== "ToolMessage" &&
          obj.type !== "human" &&
          obj.type !== "user"))
    ) {
      const split = splitExpertContentAndReasoning(obj.content, obj);
      textDelta += split.content;
      if (split.reasoning) reasoningDelta += split.reasoning;
    }

    const extraReasoning = extractReasoningFromMessage(
      obj as unknown as BaseMessage,
    );
    if (extraReasoning && !reasoningDelta.includes(extraReasoning)) {
      reasoningDelta += extraReasoning;
    }
  }
  return { textDelta, reasoningDelta, messageId };
}

function extractLastAssistantFromValues(payload: unknown): {
  content: string;
  reasoning: string;
} {
  if (!payload || typeof payload !== "object") {
    return { content: "", reasoning: "" };
  }
  const msgs = (payload as { messages?: unknown }).messages;
  if (!Array.isArray(msgs)) return { content: "", reasoning: "" };
  // 只扫描最后一个 user/human 消息之后的本轮助手消息，避免跨轮回放旧回答。
  for (let i = msgs.length - 1; i >= 0; i--) {
    const item = msgs[i] as Record<string, unknown> | undefined;
    if (!item || typeof item !== "object") continue;
    const role = String(item.role ?? item.type ?? "").toLowerCase();
    if (role === "user" || role === "human") break;
    if (role === "assistant" || role === "ai") {
      const split = splitExpertContentAndReasoning(item.content, item);
      if (split.content.trim() || split.reasoning.trim()) {
        return split;
      }
    }
  }
  return { content: "", reasoning: "" };
}

export interface ExpertInterruptRequest {
  id: string;
  actionName: string;
  actionArgs: Record<string, unknown>;
  argsSummary: string;
  description: string;
  raw: Record<string, unknown>;
}

export interface ExpertTrialTargetsPayload {
  projects: Array<{
    project_id: string;
    name: string;
    is_sandbox: boolean;
    agents: Array<{ id: string; name: string; graph_id: string }>;
  }>;
  models: Array<{
    id: string;
    model_name: string;
    display_name: string;
    provider: string;
  }>;
  suites: Array<{
    id: string;
    name: string;
    default_graph_id: string;
  }>;
  defaults: {
    target_project_id: string;
    agent_id: string | null;
    model_id: string | null;
    judge_model_id: string | null;
  };
}

export async function getExpertTrialTargets(
  projectId: string,
  suiteId?: string,
): Promise<ExpertTrialTargetsPayload> {
  const query = suiteId ? `?suite_id=${encodeURIComponent(suiteId)}` : "";
  const { data } = await platformHttpClient.get<ExpertTrialTargetsPayload>(
    `/api/evaluation/studio/experts/trial-targets${query}`,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function uploadExpertMaterial(
  projectId: string,
  threadId: string,
  file: File,
): Promise<{ path?: string; file_path?: string; sha256?: string }> {
  const authorizedFetch = createLanggraphAuthorizedFetch();
  const base = platformApiBaseUrl.replace(/\/+$/, "");
  const url = `${base}/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/upload?file_name=${encodeURIComponent(file.name)}`;
  const response = await authorizedFetch(url, {
    method: "POST",
    headers: {
      "content-type": file.type || "application/octet-stream",
      "x-project-id": projectId,
    },
    body: file,
  });
  if (!response.ok) {
    throw new Error(`参考资料上传失败 (${response.status})`);
  }
  return (await response.json()) as {
    path?: string;
    file_path?: string;
    sha256?: string;
  };
}

function parseExpertInterrupts(raw: unknown): ExpertInterruptRequest[] {
  const out: ExpertInterruptRequest[] = [];
  const pushItem = (id: string, val: unknown) => {
    if (!val || typeof val !== "object") return;
    const v = val as Record<string, unknown>;
    const actions = Array.isArray(v.action_requests)
      ? (v.action_requests as Array<Record<string, unknown>>)
      : [];
    const configs = Array.isArray(v.review_configs)
      ? (v.review_configs as Array<Record<string, unknown>>)
      : [];
    const firstAct = actions[0] ?? {};
    const firstCfg = configs[0] ?? {};
    const actionName = String(firstAct.name || v.name || "sensitive_action");
    const argsObj = firstAct.args ?? firstAct.arguments ?? {};
    let parsedArgs: Record<string, unknown> = {};
    if (argsObj && typeof argsObj === "object" && !Array.isArray(argsObj)) {
      parsedArgs = { ...(argsObj as Record<string, unknown>) };
    } else if (typeof argsObj === "string") {
      try {
        const obj = JSON.parse(argsObj);
        if (obj && typeof obj === "object" && !Array.isArray(obj)) {
          parsedArgs = obj as Record<string, unknown>;
        }
      } catch {
        // Keep empty object when args string is non-JSON.
      }
    }
    const argsStr =
      typeof argsObj === "string" ? argsObj : JSON.stringify(argsObj);
    out.push({
      id: id || `int-${out.length + 1}`,
      actionName,
      actionArgs: parsedArgs,
      argsSummary: argsStr.slice(0, 260),
      description: String(
        firstAct.description ||
          firstCfg.description ||
          "该操作将写入题库或发起定向试跑，请确认是否允许。",
      ),
      raw: v,
    });
  };

  if (Array.isArray(raw)) {
    for (let i = 0; i < raw.length; i++) {
      const item = raw[i] as Record<string, unknown> | undefined;
      if (!item || typeof item !== "object") continue;
      pushItem(String(item.id || `int-${i + 1}`), item.value ?? item);
    }
  } else if (raw && typeof raw === "object") {
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
      if (v && typeof v === "object" && "value" in (v as object)) {
        const inner = v as Record<string, unknown>;
        pushItem(String(inner.id || k), inner.value);
      } else {
        pushItem(k, v);
      }
    }
  }
  return out;
}

function scanToolOutcomesFromValues(
  payload: unknown,
  seenToolCallIds: Set<string>,
  callbacks: {
    onCasesMutated?: () => void;
    onTrialRun?: (runId: string) => void;
    onTrialRunUpdated?: () => void;
    onToolActivity?: (
      tools: string[],
      meta?: { taskDispatches?: number },
    ) => void;
  },
  options?: { emitToolRequests?: boolean },
) {
  if (!payload || typeof payload !== "object") return;
  const msgs = (payload as { messages?: unknown }).messages;
  if (!Array.isArray(msgs)) return;
  for (const item of msgs) {
    if (!item || typeof item !== "object") continue;
    const msg = item as Record<string, unknown>;
    const role = String(msg.role ?? msg.type ?? "").toLowerCase();
    if (
      options?.emitToolRequests &&
      (role === "assistant" || role === "ai") &&
      Array.isArray(msg.tool_calls) &&
      msg.tool_calls.length > 0
    ) {
      const requestedTools: string[] = [];
      let taskCount = 0;
      for (const rawTc of msg.tool_calls) {
        if (!rawTc || typeof rawTc !== "object") continue;
        const tc = rawTc as Record<string, unknown>;
        const name = String(tc.name ?? "").trim();
        const tcId = String(tc.id ?? "");
        const key = tcId
          ? `req:${tcId}`
          : `req:${name}:${requestedTools.length}`;
        if (!name || seenToolCallIds.has(key)) continue;
        seenToolCallIds.add(key);
        requestedTools.push(name);
        if (name === "task") taskCount += 1;
      }
      if (requestedTools.length > 0) {
        callbacks.onToolActivity?.(requestedTools, {
          ...(taskCount > 0 ? { taskDispatches: taskCount } : {}),
        });
      }
    }
    if (role !== "tool") continue;
    const callId = String(msg.tool_call_id ?? msg.id ?? "");
    const dedupKey =
      callId || `${msg.name}:${String(msg.content).slice(0, 80)}`;
    if (seenToolCallIds.has(dedupKey)) continue;
    seenToolCallIds.add(dedupKey);
    const toolName = String(msg.name ?? "");
    const rawContent = extractTextBlocks(msg.content);
    let parsed: Record<string, unknown> | null = null;
    try {
      const candidate = JSON.parse(rawContent);
      if (candidate && typeof candidate === "object") {
        parsed = candidate as Record<string, unknown>;
      }
    } catch {
      parsed = null;
    }
    if (
      (toolName === "create_new_eval_cases" ||
        toolName === "update_existing_eval_cases") &&
      parsed &&
      "suite_id" in parsed
    ) {
      callbacks.onCasesMutated?.();
    } else if (
      toolName === "launch_trial_run" &&
      parsed &&
      typeof parsed.id === "string"
    ) {
      callbacks.onTrialRun?.(parsed.id);
    } else if (
      (toolName === "cancel_own_trial_run" ||
        toolName === "cancel_external_eval_run") &&
      parsed &&
      "status" in parsed
    ) {
      callbacks.onTrialRunUpdated?.();
    }
  }
}

export interface ExpertStreamCallbacks {
  onChunk: (fullText: string, reasoning?: string) => void;
  onReasoning?: (reasoning: string) => void;
  onRunId?: (runId: string) => void;
  onError?: (message: string) => void;
  onInterrupt?: (interrupts: ExpertInterruptRequest[]) => void;
  onCasesMutated?: () => void;
  onTrialRun?: (runId: string) => void;
  onTrialRunUpdated?: () => void;
  onToolActivity?: (
    tools: string[],
    meta?: { taskDispatches?: number },
  ) => void;
}

export async function consumeExpertSseResponse(
  response: Response,
  callbacks: ExpertStreamCallbacks,
): Promise<string> {
  if (!response.ok || !response.body) {
    throw new Error(`专家会话请求失败 (${response.status})`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  let rawStreamText = "";
  let streamReasoning = "";
  let fullText = "";
  let fullReasoning = "";
  let sawMessageDeltas = false;
  let hasLiveContent = false;
  let lastStreamMessageId = "";
  let sawToolBetweenText = false;
  const seenToolOutcomes = new Set<string>();

  const emitProgress = (nextText: string, nextReasoning: string) => {
    fullText = nextText;
    fullReasoning = nextReasoning;
    if (fullReasoning) {
      callbacks.onReasoning?.(fullReasoning);
    }
    callbacks.onChunk(fullText, fullReasoning || undefined);
  };

  const processLine = (rawLine: string) => {
    const line = rawLine.trim();
    if (!line || line.startsWith(":")) return;
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
      return;
    }
    if (!line.startsWith("data:")) return;
    const dataStr = line.slice(5).trim();
    if (!dataStr) return;

    let parsed: unknown;
    try {
      parsed = JSON.parse(dataStr);
    } catch {
      return;
    }

    const { method, data } = unwrapExpertChunk(eventName, parsed);
    if (
      (method === "metadata" || method === "lifecycle") &&
      data &&
      typeof data === "object"
    ) {
      const rid = String(
        (data as Record<string, unknown>).run_id ??
          (data as Record<string, unknown>).id ??
          "",
      ).trim();
      if (rid) {
        callbacks.onRunId?.(rid);
      }
    }
    if (method === "error") {
      const msg = String(
        (data as { message?: string })?.message ?? "专家图执行出错",
      );
      callbacks.onError?.(msg);
      throw new Error(msg);
    }
    if (method === "lifecycle" && data && typeof data === "object") {
      const ev = data as {
        event?: string;
        status?: string;
        error?: { message?: string } | string;
        interrupts?: unknown;
      };
      if (ev.interrupts) {
        const list = parseExpertInterrupts(ev.interrupts);
        if (list.length > 0) callbacks.onInterrupt?.(list);
      }
      if (ev.event === "failed" || ev.status === "error") {
        const msg =
          typeof ev.error === "string"
            ? ev.error
            : String(ev.error?.message || "专家图执行失败");
        callbacks.onError?.(msg);
        throw new Error(msg);
      }
    }

    if (
      (method === "input.requested" || method === "input") &&
      data &&
      typeof data === "object"
    ) {
      const obj = data as Record<string, unknown>;
      const inner = (
        obj.data && typeof obj.data === "object" ? obj.data : obj
      ) as Record<string, unknown>;
      const intId = String(inner.interrupt_id ?? obj.interrupt_id ?? "");
      const val = inner.value ?? inner.payload ?? obj.value ?? inner;
      const list = parseExpertInterrupts(
        intId ? [{ id: intId, value: val }] : [val],
      );
      if (list.length > 0) callbacks.onInterrupt?.(list);
    }

    if (
      (method === "updates" || method === "values") &&
      data &&
      typeof data === "object"
    ) {
      const rawInt = (data as { __interrupt__?: unknown }).__interrupt__;
      if (rawInt) {
        const list = parseExpertInterrupts(rawInt);
        if (list.length > 0) callbacks.onInterrupt?.(list);
      }
    }

    if (method === "messages" && Array.isArray(data)) {
      const { textDelta, reasoningDelta, messageId } =
        extractDeltaChunksFromMessagesArray(data);
      if (textDelta || reasoningDelta) {
        if (textDelta) {
          const isNewAssistantTurn =
            (lastStreamMessageId &&
              messageId &&
              messageId !== lastStreamMessageId) ||
            sawToolBetweenText;
          if (
            isNewAssistantTurn &&
            rawStreamText.trim().length > 0 &&
            !rawStreamText.endsWith("\n\n") &&
            !textDelta.startsWith("\n")
          ) {
            rawStreamText += rawStreamText.endsWith("\n") ? "\n" : "\n\n";
          }
          if (messageId) lastStreamMessageId = messageId;
          sawToolBetweenText = false;
          sawMessageDeltas = true;
          rawStreamText += textDelta;
        }
        if (reasoningDelta) {
          streamReasoning += reasoningDelta;
        }
        const split = splitExpertContentAndReasoning(rawStreamText);
        if (split.content) hasLiveContent = true;
        const mergedReasoning =
          streamReasoning &&
          split.reasoning &&
          streamReasoning !== split.reasoning
            ? `${streamReasoning}\n${split.reasoning}`
            : streamReasoning || split.reasoning;
        emitProgress(split.content, mergedReasoning);
      }
    } else if (method === "messages/partial" && Array.isArray(data)) {
      const last = data[data.length - 1] as Record<string, unknown> | undefined;
      if (last && (last.role === "assistant" || last.type === "ai")) {
        const split = splitExpertContentAndReasoning(last.content, last);
        if (
          (split.content || split.reasoning) &&
          (!sawMessageDeltas || split.content.startsWith(fullText))
        ) {
          if (split.content) hasLiveContent = true;
          emitProgress(
            split.content || fullText,
            split.reasoning || fullReasoning,
          );
        }
      }
    } else if (method === "values") {
      scanToolOutcomesFromValues(data, seenToolOutcomes, callbacks);
      if (rawStreamText.trim().length > 0 && hasLiveContent) {
        const msgs = (data as { messages?: unknown })?.messages;
        const tail = Array.isArray(msgs) ? msgs[msgs.length - 1] : null;
        const tailRole =
          tail && typeof tail === "object"
            ? String(
                (tail as Record<string, unknown>).type ??
                  (tail as Record<string, unknown>).role ??
                  "",
              )
            : "";
        if (tailRole === "tool" || tailRole === "ToolMessage") {
          sawToolBetweenText = true;
        }
      }
      const val = extractLastAssistantFromValues(data);
      const nextText = !hasLiveContent && val.content ? val.content : fullText;
      const nextReasoning =
        !fullReasoning && val.reasoning ? val.reasoning : fullReasoning;
      if (nextText !== fullText || nextReasoning !== fullReasoning) {
        emitProgress(nextText, nextReasoning);
      }
    } else if (method === "updates" && data && typeof data === "object") {
      if (
        rawStreamText.trim().length > 0 &&
        "tools" in (data as Record<string, unknown>)
      ) {
        sawToolBetweenText = true;
      }
      for (const nodeVal of Object.values(data as Record<string, unknown>)) {
        if (nodeVal && typeof nodeVal === "object") {
          scanToolOutcomesFromValues(nodeVal, seenToolOutcomes, callbacks, {
            emitToolRequests: true,
          });
        }
      }
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        if (buffer.trim()) processLine(buffer);
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const raw of lines) {
        processLine(raw);
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return fullText;
    }
    throw err;
  }
  return fullText;
}

export async function streamExpertTurn(
  projectId: string,
  threadId: string,
  payload: {
    graph_id: "eval_copilot" | "eval_diagnosis";
    content: string;
    model_id?: string | null;
    ref_id?: string | null;
    execution_mode?: "flash" | "standard" | "pro" | null;
  },
  callbacks: ExpertStreamCallbacks,
  signal?: AbortSignal,
): Promise<string> {
  const authorizedFetch = createLanggraphAuthorizedFetch();
  const base = platformApiBaseUrl.replace(/\/+$/, "");
  const url = `${base}/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/stream`;
  const response = await authorizedFetch(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-project-id": projectId,
    },
    body: JSON.stringify(payload),
    signal,
  });
  return consumeExpertSseResponse(response, callbacks);
}

export async function joinExpertRunStream(
  projectId: string,
  threadId: string,
  runId: string,
  callbacks: ExpertStreamCallbacks,
  signal?: AbortSignal,
): Promise<string> {
  const authorizedFetch = createLanggraphAuthorizedFetch();
  const base = platformApiBaseUrl.replace(/\/+$/, "");
  const url = `${base}/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/stream`;
  const response = await authorizedFetch(url, {
    method: "GET",
    headers: {
      "x-project-id": projectId,
    },
    signal,
  });
  return consumeExpertSseResponse(response, callbacks);
}

export async function respondExpertInterrupt(
  projectId: string,
  threadId: string,
  payload: {
    graph_id: "eval_copilot" | "eval_diagnosis";
    command: { resume: Record<string, unknown> };
  },
  callbacks: ExpertStreamCallbacks,
  signal?: AbortSignal,
): Promise<string> {
  const authorizedFetch = createLanggraphAuthorizedFetch();
  const base = platformApiBaseUrl.replace(/\/+$/, "");
  const url = `${base}/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/respond`;
  const response = await authorizedFetch(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-project-id": projectId,
    },
    body: JSON.stringify(payload),
    signal,
  });
  return consumeExpertSseResponse(response, callbacks);
}

export async function cancelExpertTurn(
  projectId: string,
  threadId: string,
  payload: {
    graph_id: "eval_copilot" | "eval_diagnosis";
    run_id?: string | null;
  },
): Promise<{ cancelled: boolean; thread_id: string; run_ids: string[] }> {
  const { data } = await platformHttpClient.post<{
    cancelled: boolean;
    thread_id: string;
    run_ids: string[];
  }>(
    `/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}/cancel`,
    payload,
    { headers: projectHeaders(projectId) },
  );
  return data;
}

export async function deleteExpertThread(
  projectId: string,
  threadId: string,
  graphId?: "eval_copilot" | "eval_diagnosis",
): Promise<{ deleted: boolean; thread_id: string }> {
  const query = graphId ? `?graph_id=${encodeURIComponent(graphId)}` : "";
  const { data } = await platformHttpClient.delete<{
    deleted: boolean;
    thread_id: string;
  }>(
    `/api/evaluation/studio/experts/threads/${encodeURIComponent(threadId)}${query}`,
    { headers: projectHeaders(projectId) },
  );
  return data;
}
