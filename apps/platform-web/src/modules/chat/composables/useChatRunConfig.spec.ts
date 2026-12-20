import { describe, expect, it, vi, beforeEach } from "vitest";
import { computed, ref } from "vue";
import {
  useChatRunConfig,
  clearProjectModelBundleCache,
} from "./useChatRunConfig";
import * as runtimeService from "@/services/runtime/runtime.service";
import * as policyService from "@/services/runtime-policies/runtime-policies.service";

describe("useChatRunConfig", () => {
  beforeEach(() => {
    clearProjectModelBundleCache();
    vi.restoreAllMocks();
  });

  it("loads runtime models and defaults to project policy default", async () => {
    vi.spyOn(runtimeService, "listRuntimeModels").mockResolvedValue({
      models: [
        {
          id: "model-1",
          name: "Model 1",
          display_name: "Model One",
          enabled: true,
          provider: "openai",
          created_at: "",
        },
        {
          id: "model-2",
          name: "Model 2",
          display_name: "Model Two",
          enabled: true,
          provider: "openai",
          created_at: "",
        },
      ],
    });
    vi.spyOn(policyService, "listRuntimeModelPolicies").mockResolvedValue({
      items: [
        {
          catalog_id: "model-2",
          policy: {
            is_enabled: true,
            is_default_for_project: true,
          },
        },
      ],
    });

    const context = ref({ model_id: "" });
    const recursionLimit = ref(100);
    const isModeLocked = computed(() => false);

    const config = useChatRunConfig({
      projectId: "proj-1",
      graphId: "chat",
      context,
      recursionLimit,
      isModeLocked,
    });

    expect(config.modelsLoading.value).toBe(true);

    // Wait for promise resolution
    await vi.waitFor(() => {
      expect(config.modelsLoading.value).toBe(false);
    });

    expect(config.models.value).toHaveLength(2);
    expect(config.defaultModelId.value).toBe("model-2");
    expect(context.value.model_id).toBe("model-2");
  });

  it("skips broken/test models when selecting default model without project policy", async () => {
    vi.spyOn(runtimeService, "listRuntimeModels").mockResolvedValue({
      models: [
        {
          id: "broken-1",
          model: "broken-primary-model",
          display_name: "🔥 故障测试主模型 (模拟宕机/断网)",
          provider: "openai",
          enabled: true,
          scope_type: "platform",
          created_at: "2026-09-01T00:00:00Z",
          updated_at: "2026-09-01T00:00:00Z",
        },
        {
          id: "model-main",
          model: "deepseek-v4.1-flash",
          display_name: "deepseek-v4.1-flash",
          provider: "maomaoai",
          enabled: true,
          scope_type: "platform",
          created_at: "2026-09-02T00:00:00Z",
          updated_at: "2026-09-02T00:00:00Z",
        },
      ],
    });
    vi.spyOn(policyService, "listRuntimeModelPolicies").mockResolvedValue({
      items: [],
    });

    const context = ref({ model_id: "" });
    const recursionLimit = ref(100);
    const isModeLocked = computed(() => false);

    const config = useChatRunConfig({
      projectId: "new-proj",
      graphId: "chat",
      context,
      recursionLimit,
      isModeLocked,
    });

    await vi.waitFor(() => {
      expect(config.modelsLoading.value).toBe(false);
    });

    expect(config.defaultModelId.value).toBe("model-main");
    expect(context.value.model_id).toBe("model-main");
  });

  it("manages draft options and applies updates with validation", () => {
    vi.spyOn(runtimeService, "listRuntimeModels").mockResolvedValue({
      models: [],
    });
    vi.spyOn(policyService, "listRuntimeModelPolicies").mockResolvedValue({
      items: [],
    });

    const validUuid = "12345678-1234-1234-1234-123456789abc";
    const context = ref({ model_id: validUuid, execution_mode: "standard" });
    const recursionLimit = ref(50);
    const isModeLocked = computed(() => false);

    const config = useChatRunConfig({
      projectId: "proj-2",
      graphId: "dear_agent",
      context,
      recursionLimit,
      isModeLocked,
    });

    config.openOptions();
    expect(config.optionsOpen.value).toBe(true);
    expect(config.draftRunOptions.modelId).toBe(validUuid);
    expect(config.draftRunOptions.recursionLimit).toBe("50");

    // Invalid recursion limit
    config.draftRunOptions.recursionLimit = "0";
    const ok = config.applyOptions();
    expect(ok).toBe(false);
    expect(config.optionsError.value).toContain("1 到 1000");

    // Valid update
    const updatedUuid = "87654321-4321-4321-4321-cba987654321";
    config.draftRunOptions.recursionLimit = "200";
    config.draftRunOptions.modelId = updatedUuid;
    const ok2 = config.applyOptions();
    expect(ok2).toBe(true);
    expect(recursionLimit.value).toBe(200);
    expect(context.value.model_id).toBe(updatedUuid);
    expect(config.optionsOpen.value).toBe(false);
  });

  it("evaluates planModeSupported via two-tier capability checks and manages plan mode state", () => {
    vi.spyOn(runtimeService, "listRuntimeModels").mockResolvedValue({
      models: [],
    });
    vi.spyOn(policyService, "listRuntimeModelPolicies").mockResolvedValue({
      items: [],
    });

    const context = ref({});
    const recursionLimit = ref(100);
    const isModeLocked = computed(() => false);

    // 1. 无 capabilities 时不依赖硬编码白名单，一律按 false 处理
    const noCapsConfig = useChatRunConfig({
      projectId: "proj-1",
      graphId: "dearflow_agent",
      context,
      recursionLimit,
      isModeLocked,
    });
    expect(noCapsConfig.planModeSupported.value).toBe(false);
    expect(noCapsConfig.showExecutionMode.value).toBe(false);

    // 2. 服务端显式 capabilities 具有权威驱动权（plan_mode / execution_modes）
    const serverSupported = ref({ workspace: false, plan_mode: true });
    const dynamicConfig = useChatRunConfig({
      projectId: "proj-1",
      graphId: "unknown_custom_graph",
      capabilities: serverSupported,
      context,
      recursionLimit,
      isModeLocked,
    });
    expect(dynamicConfig.planModeSupported.value).toBe(true);

    serverSupported.value = { workspace: false, plan_mode: false };
    expect(dynamicConfig.planModeSupported.value).toBe(false);

    // 3. planMode 操作方法测试
    serverSupported.value = { workspace: false, plan_mode: true };
    dynamicConfig.setPlanMode(true);
    expect(dynamicConfig.draftPlanMode.value).toBe(true);
    expect(dynamicConfig.draftRunOptions.planMode).toBe(true);

    dynamicConfig.togglePlanMode();
    expect(dynamicConfig.draftPlanMode.value).toBe(false);

    dynamicConfig.togglePlanMode();
    expect(dynamicConfig.draftPlanMode.value).toBe(true);

    dynamicConfig.resetPlanMode();
    expect(dynamicConfig.draftPlanMode.value).toBe(false);
  });

  it("enables executionMode selection and default_execution_mode strictly from capabilities", () => {
    const context = ref({});
    const recursionLimit = ref(100);
    const isModeLocked = computed(() => false);
    const capabilities = ref({
      workspace: false,
      execution_modes: ["flash", "standard", "pro", "ultra"],
      default_execution_mode: "flash",
    });

    const hybridConfig = useChatRunConfig({
      projectId: "proj-1",
      graphId: "enterprise_workflow_hybrid",
      capabilities,
      context,
      recursionLimit,
      isModeLocked,
    });
    expect(hybridConfig.showExecutionMode.value).toBe(true);
    expect(hybridConfig.currentExecutionMode.value).toBe("flash");
    expect(hybridConfig.draftRunOptions.executionMode).toBe("flash");

    hybridConfig.draftRunOptions.executionMode = "pro";
    expect(hybridConfig.applyOptions()).toBe(true);
    expect(context.value).toMatchObject({ execution_mode: "pro" });
  });
});
