import { computed, ref, type Ref } from "vue";
import {
  appendCasesFromSessions,
  archiveSuite,
  checkReadiness,
  isConversionAccepted,
  compareRuns,
  controlRun,
  createMatrixRuns,
  createPatrol,
  createRun,
  createSuite,
  createSuiteFromSessions,
  deleteCase,
  deleteHumanReview,
  deletePatrol,
  deleteRun,
  getRunDetail,
  getRunLogs,
  getSuiteDetail,
  importCasesFromSuite,
  importSuiteCases,
  listPatrols,
  listRuns,
  listSuites,
  previewPatrolCron,
  promoteFewShotExample,
  publishSuiteVersion,
  setSandboxFlag,
  submitHumanReview,
  triggerPatrol,
  updateHumanReview,
  updatePatrol,
  updateSuite,
  upsertCase,
  type CaseUpsertPayload,
  type CompareRunsResult,
  type EvalCaseItem,
  type EvalRunCaseItem,
  type EvalRunItem,
  type EvalSuiteItem,
  type EvalSuiteVersionSummary,
  type PatrolCreatePayload,
  type PatrolScheduleItem,
  type PatrolUpdatePayload,
  type ReadinessResult,
} from "@/services/evaluation/studio";
import { resolvePlatformHttpErrorMessage } from "@/utils/http-error";

export function useEvaluationStudio(projectId: Ref<string>) {
  const loading = ref(false);
  const busyAction = ref(false);
  const error = ref("");
  const notice = ref("");
  const suites = ref<EvalSuiteItem[]>([]);
  const activeSuite = ref<EvalSuiteItem | null>(null);
  const suiteCases = ref<EvalCaseItem[]>([]);
  const suiteVersions = ref<EvalSuiteVersionSummary[]>([]);
  const runs = ref<EvalRunItem[]>([]);
  const activeRun = ref<EvalRunItem | null>(null);
  const runCases = ref<EvalRunCaseItem[]>([]);
  const patrols = ref<PatrolScheduleItem[]>([]);
  const readiness = ref<ReadinessResult | null>(null);
  const readinessLoading = ref(false);
  const readinessError = ref("");
  const comparison = ref<CompareRunsResult | null>(null);

  const totalCasesCount = computed(() =>
    suites.value.reduce((acc, s) => acc + (s.case_count ?? 0), 0),
  );
  const publishedSuitesCount = computed(
    () => suites.value.filter((s) => Boolean(s.latest_version)).length,
  );

  async function runSafely<T>(
    label: string,
    fn: () => Promise<T>,
  ): Promise<T | null> {
    error.value = "";
    busyAction.value = true;
    try {
      return await fn();
    } catch (cause) {
      error.value = resolvePlatformHttpErrorMessage(
        cause,
        `${label}失败，请稍后重试。`,
        label,
      );
      return null;
    } finally {
      busyAction.value = false;
    }
  }

  async function refreshAll() {
    if (!projectId.value) return;
    loading.value = true;
    error.value = "";
    try {
      const [suiteRows, runRows, patrolRows] = await Promise.all([
        listSuites(projectId.value),
        listRuns(projectId.value),
        listPatrols(projectId.value).catch(() => [] as PatrolScheduleItem[]),
      ]);
      suites.value = suiteRows;
      runs.value = runRows;
      patrols.value = patrolRows;
    } catch (cause) {
      error.value = resolvePlatformHttpErrorMessage(
        cause,
        "加载评测数据失败。",
        "评测工坊",
      );
    } finally {
      loading.value = false;
    }
  }

  async function openSuite(suiteId: string) {
    return runSafely("加载题库详情", async () => {
      const detail = await getSuiteDetail(projectId.value, suiteId);
      activeSuite.value = detail.suite;
      suiteCases.value = detail.cases;
      suiteVersions.value = detail.versions;
      return detail;
    });
  }

  async function addSuite(payload: Parameters<typeof createSuite>[1]) {
    return runSafely("创建评测集", async () => {
      const created = await createSuite(projectId.value, payload);
      await refreshAll();
      notice.value = `已创建评测集「${created.name}」。`;
      return created;
    });
  }

  async function removeSuite(suiteId: string) {
    return runSafely("删除评测集", async () => {
      await archiveSuite(projectId.value, suiteId);
      if (activeSuite.value?.id === suiteId) {
        activeSuite.value = null;
        suiteCases.value = [];
        suiteVersions.value = [];
      }
      await refreshAll();
      notice.value = "评测集已归档移除。";
      return true;
    });
  }

  async function toggleSuiteVisibility(suite: EvalSuiteItem) {
    const nextVisibility = suite.visibility === "shared" ? "project" : "shared";
    return runSafely("切换评测集可见性", async () => {
      const updated = await updateSuite(projectId.value, suite.id, {
        visibility: nextVisibility,
      });
      suites.value = suites.value.map((item) =>
        item.id === suite.id ? { ...item, ...updated } : item,
      );
      if (activeSuite.value?.id === suite.id) {
        activeSuite.value = { ...activeSuite.value, ...updated };
      }
      notice.value =
        nextVisibility === "shared"
          ? `已将「${suite.name}」设为租户内共用，其他项目可直接选用评测。`
          : `已将「${suite.name}」设为仅当前项目私有。`;
      return updated;
    });
  }

  async function convertSessionsToSuite(
    payload: Parameters<typeof createSuiteFromSessions>[1],
  ) {
    return runSafely("从线上会话转化题库", async () => {
      const res = await createSuiteFromSessions(projectId.value, payload);
      if (isConversionAccepted(res)) {
        await refreshAll();
        notice.value = res.message;
        return res;
      }
      activeSuite.value = res.suite;
      suiteCases.value = res.cases;
      suiteVersions.value = res.versions;
      await refreshAll();
      notice.value = `已从会话沉淀题库「${res.suite.name}」（共 ${res.cases.length} 题）。`;
      return res;
    });
  }

  async function appendSessionsToSuite(
    suiteId: string,
    payload: Parameters<typeof appendCasesFromSessions>[2],
  ) {
    return runSafely("从线上会话追加考题", async () => {
      const res = await appendCasesFromSessions(
        projectId.value,
        suiteId,
        payload,
      );
      if (isConversionAccepted(res)) {
        notice.value = res.message;
        return res;
      }
      activeSuite.value = res.suite;
      suiteCases.value = res.cases;
      suiteVersions.value = res.versions;
      await refreshAll();
      notice.value = `已从会话向「${res.suite.name}」导入 ${res.imported ?? res.cases.length} 道考题。`;
      return res;
    });
  }

  async function saveCase(suiteId: string, payload: CaseUpsertPayload) {
    return runSafely("保存考题草稿", async () => {
      const saved = await upsertCase(projectId.value, suiteId, payload);
      const idx = suiteCases.value.findIndex(
        (c) => c.case_key === saved.case_key,
      );
      if (idx >= 0) {
        suiteCases.value = suiteCases.value.map((c) =>
          c.case_key === saved.case_key ? saved : c,
        );
      } else {
        suiteCases.value = [...suiteCases.value, saved];
      }
      notice.value = `用例「${saved.case_key}」已保存。`;
      return saved;
    });
  }

  async function importCasesBatch(suiteId: string, items: CaseUpsertPayload[]) {
    return runSafely("批量导入考题", async () => {
      const res = await importSuiteCases(projectId.value, suiteId, items);
      await openSuite(suiteId);
      await refreshAll();
      notice.value = `已保存/导入 ${res.imported} 道考题。`;
      return res;
    });
  }

  async function copyCasesFromSuite(
    targetSuiteId: string,
    payload: {
      source_suite_id: string;
      case_keys: string[];
      on_conflict: "skip" | "overwrite";
    },
  ) {
    return runSafely("从其他评测集挑题导入", async () => {
      const res = await importCasesFromSuite(
        projectId.value,
        targetSuiteId,
        payload,
      );
      await openSuite(targetSuiteId);
      await refreshAll();
      notice.value = `已从源评测集加入 ${res.imported} 题${res.overwritten ? `，覆盖 ${res.overwritten} 题` : ""}${res.skipped.length ? `，跳过同名 ${res.skipped.length} 题` : ""}（原评测集保持不变）。`;
      return res;
    });
  }

  async function removeCase(suiteId: string, caseKey: string) {
    return runSafely("删除考题", async () => {
      await deleteCase(projectId.value, suiteId, caseKey);
      suiteCases.value = suiteCases.value.filter((c) => c.case_key !== caseKey);
      notice.value = `用例「${caseKey}」已删除。`;
      return true;
    });
  }

  async function publishSuite(suiteId: string) {
    return runSafely("冻结发布版本", async () => {
      const ver = await publishSuiteVersion(projectId.value, suiteId);
      suiteVersions.value = [ver, ...suiteVersions.value];
      await refreshAll();
      notice.value = `已冻结发布新版本 v${ver.version_num} (${ver.content_hash.slice(0, 8)})。`;
      return ver;
    });
  }

  let readinessSeq = 0;

  async function runReadiness(payload: Parameters<typeof checkReadiness>[1]) {
    const seq = ++readinessSeq;
    readinessLoading.value = true;
    readinessError.value = "";
    try {
      const res = await checkReadiness(projectId.value, payload);
      if (seq !== readinessSeq) return null;
      readiness.value = res;
      return res;
    } catch (cause) {
      if (seq !== readinessSeq) return null;
      readiness.value = null;
      readinessError.value = resolvePlatformHttpErrorMessage(
        cause,
        "就绪度检查失败，请核对项目权限或模型状态。",
        "就绪度守卫",
      );
      return null;
    } finally {
      if (seq === readinessSeq) {
        readinessLoading.value = false;
      }
    }
  }

  async function launchRun(payload: Parameters<typeof createRun>[1]) {
    return runSafely("发起并发评测", async () => {
      const created = await createRun(projectId.value, payload);
      runs.value = [created, ...runs.value];
      activeRun.value = created;
      notice.value = `评测批次 #${created.id.slice(0, 8)} 已入队（并发度 ${created.concurrency}）。`;
      return created;
    });
  }

  async function launchMatrixRun(
    payload: Parameters<typeof createMatrixRuns>[1],
  ) {
    return runSafely("发起矩阵打擂", async () => {
      const res = await createMatrixRuns(projectId.value, payload);
      runs.value = [...res.runs, ...runs.value];
      if (res.runs[0]) activeRun.value = res.runs[0];
      notice.value = `矩阵打擂已启动（共 ${res.runs.length} 组平行配置）。`;
      return res;
    });
  }

  async function openRun(runId: string) {
    return runSafely("读取批次详情", async () => {
      const detail = await getRunDetail(projectId.value, runId);
      activeRun.value = detail.run;
      runCases.value = detail.cases;
      const idx = runs.value.findIndex((r) => r.id === detail.run.id);
      if (idx >= 0) {
        runs.value.splice(idx, 1, detail.run);
      } else {
        runs.value = [detail.run, ...runs.value];
      }
      return detail;
    });
  }

  async function pollRunningRuns() {
    if (!projectId.value) return;
    try {
      const latestRuns = await listRuns(projectId.value);
      runs.value = latestRuns;
      if (activeRun.value) {
        const detail = await getRunDetail(projectId.value, activeRun.value.id);
        activeRun.value = detail.run;
        runCases.value = detail.cases;
      }
    } catch {
      // Background polling swallows transient errors to avoid noisy banners.
    }
  }

  async function sendRunControl(
    runId: string,
    action: "pause" | "resume" | "retry_failed" | "rescore" | "cancel",
  ) {
    return runSafely("控制评测任务", async () => {
      const updated = await controlRun(projectId.value, runId, action);
      runs.value = runs.value.map((r) => (r.id === updated.id ? updated : r));
      if (activeRun.value?.id === updated.id) {
        const detail = await getRunDetail(projectId.value, runId);
        activeRun.value = detail.run;
        runCases.value = detail.cases;
      }
      return updated;
    });
  }

  async function removeRun(runId: string) {
    return runSafely("删除评测结果", async () => {
      await deleteRun(projectId.value, runId);
      runs.value = runs.value.filter((r) => r.id !== runId);
      if (activeRun.value?.id === runId) {
        activeRun.value = null;
        runCases.value = [];
      }
      notice.value = `评测记录 #${runId.slice(0, 8)} 已彻底删除。`;
      return true;
    });
  }

  async function fetchRunLogs(
    runId: string,
    params?: Parameters<typeof getRunLogs>[2],
  ) {
    if (!projectId.value) return null;
    return getRunLogs(projectId.value, runId, params);
  }

  async function loadComparison(baselineId: string, candidateId: string) {
    return runSafely("加载横向对比 PK", async () => {
      comparison.value = await compareRuns(
        projectId.value,
        baselineId,
        candidateId,
      );
      return comparison.value;
    });
  }

  async function reviewCase(
    runCaseId: string,
    verdict: "pass" | "fail",
    reason: string,
  ) {
    return runSafely("提交人工抽检标定", async () => {
      const created = await submitHumanReview(projectId.value, runCaseId, {
        human_verdict: verdict,
        reason,
      });
      runCases.value = runCases.value.map((rc) =>
        rc.id === runCaseId
          ? {
              ...rc,
              latest_review: created,
              reviews: [created, ...(rc.reviews ?? [])],
            }
          : rc,
      );
      notice.value = `已提交人工抽检意见 (${verdict})。`;
      return created;
    });
  }

  async function editReviewCase(
    reviewId: string,
    verdict: "pass" | "fail",
    reason: string,
  ) {
    return runSafely("更新人工抽检标定", async () => {
      const updated = await updateHumanReview(projectId.value, reviewId, {
        human_verdict: verdict,
        reason,
      });
      runCases.value = runCases.value.map((rc) => {
        if (rc.id !== updated.run_case_id) return rc;
        const nextReviews = (rc.reviews ?? []).map((r) =>
          r.id === reviewId ? updated : r,
        );
        return {
          ...rc,
          latest_review:
            rc.latest_review?.id === reviewId ? updated : rc.latest_review,
          reviews: nextReviews,
        };
      });
      notice.value = `已更新人工抽检意见 (${verdict})。`;
      return updated;
    });
  }

  async function removeReviewCase(reviewId: string) {
    return runSafely("删除人工抽检标定", async () => {
      await deleteHumanReview(projectId.value, reviewId);
      runCases.value = runCases.value.map((rc) => {
        const hasTarget =
          rc.latest_review?.id === reviewId ||
          (rc.reviews ?? []).some((r) => r.id === reviewId);
        if (!hasTarget) return rc;
        const nextReviews = (rc.reviews ?? []).filter((r) => r.id !== reviewId);
        return {
          ...rc,
          latest_review: nextReviews[0] ?? null,
          reviews: nextReviews,
        };
      });
      notice.value = "已撤销人工抽检标定。";
      return true;
    });
  }

  async function promoteFewShot(
    runCaseId: string,
    metricName: string,
    tier: string,
    rationale: string,
  ) {
    return runSafely("沉淀为 L2 Few-shot 标尺", async () => {
      const res = await promoteFewShotExample(projectId.value, runCaseId, {
        metric_name: metricName,
        tier,
        rationale,
      });
      runCases.value = runCases.value.map((rc) =>
        rc.id === runCaseId
          ? {
              ...rc,
              few_shot_counts: {
                ...(rc.few_shot_counts ?? {}),
                [res.metric_name]: res.examples_count,
              },
            }
          : rc,
      );
      const idx = suiteCases.value.findIndex(
        (c) => c.case_key === res.case.case_key,
      );
      if (idx >= 0) {
        suiteCases.value = suiteCases.value.map((c) =>
          c.case_key === res.case.case_key ? res.case : c,
        );
      }
      notice.value = `已沉淀至「${res.case_key}」的 ${res.metric_name} 标尺（共 ${res.examples_count} 条，冻结发布新版本后生效）。`;
      return res;
    });
  }

  async function addPatrol(payload: PatrolCreatePayload) {
    return runSafely("创建定时巡检", async () => {
      const created = await createPatrol(projectId.value, payload);
      patrols.value = await listPatrols(projectId.value);
      notice.value = `已创建定时巡检「${created.name}」。`;
      return created;
    });
  }

  async function editPatrol(scheduleId: string, payload: PatrolUpdatePayload) {
    return runSafely("更新定时巡检", async () => {
      const updated = await updatePatrol(projectId.value, scheduleId, payload);
      patrols.value = await listPatrols(projectId.value);
      notice.value = `已更新定时巡检「${updated.name}」。`;
      return updated;
    });
  }

  async function removePatrol(scheduleId: string) {
    return runSafely("删除定时巡检", async () => {
      await deletePatrol(projectId.value, scheduleId);
      patrols.value = patrols.value.filter((p) => p.id !== scheduleId);
      notice.value = "定时巡检配置已删除（历史巡检打擂记录已保留）。";
      return true;
    });
  }

  async function runPatrolNow(scheduleId: string) {
    return runSafely("立即触发巡检", async () => {
      const res = await triggerPatrol(projectId.value, scheduleId);
      const [patrolRows, runRows] = await Promise.all([
        listPatrols(projectId.value),
        listRuns(projectId.value),
      ]);
      patrols.value = patrolRows;
      runs.value = runRows;
      if (res.run) {
        await openRun(res.run.id);
      }
      notice.value = `巡检「${res.schedule?.name || ""}」已立即入队执行。`;
      return res;
    });
  }

  async function checkPatrolCron(
    cronExpr: string,
    timezone = "Asia/Shanghai",
    count = 5,
  ) {
    if (!projectId.value) return null;
    return previewPatrolCron(projectId.value, {
      cron_expr: cronExpr,
      timezone,
      count,
    });
  }

  async function toggleSandbox(isSandbox: boolean) {
    return runSafely("更新隔离靶场标记", async () => {
      const res = await setSandboxFlag(projectId.value, isSandbox);
      notice.value = res.is_sandbox
        ? "已将当前项目设为专用测试靶场。"
        : "已取消当前项目专用靶场标记。";
      return res;
    });
  }

  return {
    loading,
    busyAction,
    error,
    notice,
    suites,
    activeSuite,
    suiteCases,
    suiteVersions,
    runs,
    activeRun,
    runCases,
    patrols,
    readiness,
    readinessLoading,
    readinessError,
    comparison,
    totalCasesCount,
    publishedSuitesCount,
    refreshAll,
    openSuite,
    addSuite,
    removeSuite,
    toggleSuiteVisibility,
    convertSessionsToSuite,
    appendSessionsToSuite,
    saveCase,
    importCasesBatch,
    copyCasesFromSuite,
    removeCase,
    publishSuite,
    runReadiness,
    launchRun,
    launchMatrixRun,
    openRun,
    pollRunningRuns,
    sendRunControl,
    removeRun,
    fetchRunLogs,
    loadComparison,
    reviewCase,
    editReviewCase,
    removeReviewCase,
    promoteFewShot,
    addPatrol,
    editPatrol,
    removePatrol,
    runPatrolNow,
    checkPatrolCron,
    toggleSandbox,
  };
}
