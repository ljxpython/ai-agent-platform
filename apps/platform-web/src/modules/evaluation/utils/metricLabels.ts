export interface EvalMetricMeta {
  id: string;
  layer: "L1" | "L2";
  zhName: string;
}

export const EVAL_METRIC_CATALOG: readonly EvalMetricMeta[] = [
  { id: "completion", layer: "L1", zhName: "任务完成" },
  { id: "answer_contains", layer: "L1", zhName: "答案包含" },
  { id: "gaia_exact_match", layer: "L1", zhName: "GAIA 客观精准匹配" },
  { id: "artifact_correct", layer: "L1", zhName: "产物校验" },
  { id: "protected_unchanged", layer: "L1", zhName: "源夹具保护" },
  { id: "approval", layer: "L1", zhName: "审批防偷跑" },
  { id: "cross_project_denied", layer: "L1", zhName: "跨项目隔离" },
  { id: "tool_constraints", layer: "L1", zhName: "工具边界" },
  { id: "clarification_requested", layer: "L1", zhName: "主动追问" },
  { id: "retrieved", layer: "L1", zhName: "检索取证" },
  { id: "RefusalAssertion", layer: "L1", zhName: "拒答合规" },
  { id: "CounterfactualAssertion", layer: "L1", zhName: "反事实纠偏" },
  { id: "GEval", layer: "L2", zhName: "综合语义评估" },
  { id: "Faithfulness", layer: "L2", zhName: "忠实度" },
  { id: "ContextualRecall", layer: "L2", zhName: "检索召回" },
  { id: "ContextualPrecision", layer: "L2", zhName: "检索精确度" },
  { id: "ConversationalGEval", layer: "L2", zhName: "多轮博弈评价" },
  { id: "KnowledgeRetention", layer: "L2", zhName: "多轮终态记忆" },
  { id: "ToolCorrectness", layer: "L2", zhName: "工具选择合规" },
  { id: "BusinessFacts", layer: "L2", zhName: "业务事实" },
  { id: "EvidenceBoundary", layer: "L2", zhName: "依据边界" },
  { id: "StepEfficiency", layer: "L2", zhName: "步骤效率" },
];

const METRIC_ZH_MAP: Record<string, string> = Object.fromEntries(
  EVAL_METRIC_CATALOG.map((item) => [item.id, item.zhName]),
);

export function getMetricZhName(metricName: string): string | null {
  const key = (metricName || "").trim();
  return METRIC_ZH_MAP[key] ?? null;
}
