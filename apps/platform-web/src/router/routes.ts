import type { RouteRecordRaw } from "vue-router";

const workspaceChildren: RouteRecordRaw[] = [
  {
    path: "projects/:projectId/evaluation",
    name: "workspace-evaluation",
    component: () => import("@/modules/evaluation/EvaluationStudioPage.vue"),
    meta: {
      title: "题库资产全景",
      requiredPermissions: ["project.evaluation.read"],
      permissionProjectSource: "route",
      evalTab: "panorama",
    },
  },
  {
    path: "projects/:projectId/evaluation/cases",
    name: "workspace-evaluation-cases",
    component: () => import("@/modules/evaluation/EvaluationStudioPage.vue"),
    meta: {
      title: "考题表格与出题",
      requiredPermissions: ["project.evaluation.read"],
      permissionProjectSource: "route",
      evalTab: "editor",
    },
  },
  {
    path: "projects/:projectId/evaluation/runs",
    name: "workspace-evaluation-runs",
    component: () => import("@/modules/evaluation/EvaluationStudioPage.vue"),
    meta: {
      title: "打擂任务大厅",
      requiredPermissions: ["project.evaluation.read"],
      permissionProjectSource: "route",
      evalTab: "runs",
    },
  },
  {
    path: "projects/:projectId/evaluation/patrols",
    name: "workspace-evaluation-patrols",
    component: () => import("@/modules/evaluation/EvaluationStudioPage.vue"),
    meta: {
      title: "定时巡检",
      requiredPermissions: ["project.evaluation.read"],
      permissionProjectSource: "route",
      evalTab: "patrols",
    },
  },
  {
    path: "projects/:projectId/evaluation/compare",
    name: "workspace-evaluation-compare",
    redirect: (to) => ({
      name: "workspace-evaluation-runs",
      params: { projectId: to.params.projectId },
    }),
  },
  {
    path: "settings/notifications",
    name: "workspace-settings-notifications",
    component: () =>
      import("@/modules/notifications/views/NotificationChannelsView.vue"),
    meta: {
      title: "告警与通知推送配置",
      eyebrow: "平台管理",
    },
  },
  {
    path: "projects/:projectId/evaluation/:itemId",
    name: "workspace-evaluation-detail",
    component: () => import("@/modules/evaluation/EvaluationStudioPage.vue"),
    meta: {
      title: "评测集详情",
      requiredPermissions: ["project.evaluation.read"],
      permissionProjectSource: "route",
      evalTab: "editor",
    },
  },
  {
    path: "thread-governance",
    name: "workspace-thread-governance",
    component: () => import("@/modules/chat/pages/ThreadGovernancePage.vue"),
    meta: {
      title: "会话治理",
      requiredPermissions: ["platform.super_admin.manage"],
    },
  },
  {
    path: "projects/:projectId/thread-governance",
    name: "workspace-project-thread-governance",
    component: () => import("@/modules/chat/pages/ThreadGovernancePage.vue"),
    meta: {
      title: "项目会话治理",
      requiredPermissions: ["project.runtime.write"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "models",
    name: "workspace-platform-models",
    component: () => import("@/modules/runtime/pages/RuntimeModelsPage.vue"),
    meta: {
      title: "全局模型连接",
      requiredPermissions: ["platform.model.read"],
    },
  },
  {
    path: "projects/:projectId/agents",
    name: "workspace-agents",
    component: () => import("@/modules/agents/pages/AgentsPage.vue"),
    meta: {
      title: "Agents",
      requiredPermissions: ["project.assistant.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/agents/new",
    name: "workspace-agent-new",
    component: () => import("@/modules/agents/pages/AgentEditorPage.vue"),
    meta: {
      title: "创建 Agent",
      requiredPermissions: ["project.assistant.write"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/agents/:agentId",
    name: "workspace-agent-detail",
    component: () => import("@/modules/agents/pages/AgentEditorPage.vue"),
    meta: {
      title: "Agent 详情",
      requiredPermissions: ["project.assistant.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/models",
    name: "workspace-models",
    component: () => import("@/modules/runtime/pages/RuntimeModelsPage.vue"),
    meta: {
      title: "Models",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/graphs",
    name: "workspace-graphs",
    component: () => import("@/modules/graphs/pages/GraphsPage.vue"),
    meta: {
      title: "Graphs",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/knowledge",
    name: "workspace-project-knowledge",
    component: () =>
      import("@/modules/knowledge/pages/ProjectKnowledgePage.vue"),
    meta: {
      title: "知识库",
      requiredPermissions: ["project.knowledge.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/scheduled-tasks",
    name: "workspace-scheduled-tasks",
    component: () =>
      import("@/modules/scheduled-tasks/pages/ScheduledTasksPage.vue"),
    meta: {
      title: "定时任务",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/chat/:threadId?",
    name: "workspace-chat",
    component: () => import("@/modules/chat/pages/ChatPage.vue"),
    meta: {
      title: "Chat",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
      immersive: true,
    },
  },
  {
    path: "projects/:projectId/dear-agent/:threadId?",
    name: "workspace-dear-agent",
    component: () => import("@/modules/dear-agent/pages/DearAgentPage.vue"),
    meta: {
      title: "Dear Agent 对话",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
      immersive: true,
    },
  },
  {
    path: "projects/:projectId/dear-agent-skills",
    name: "workspace-dear-agent-skills",
    component: () =>
      import("@/modules/dear-agent/pages/DearAgentSkillsPage.vue"),
    meta: {
      title: "Dear Agent Skills",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/dear-agent-artifacts",
    name: "workspace-dear-agent-artifacts",
    component: () =>
      import("@/modules/dear-agent/pages/DearAgentArtifactsPage.vue"),
    meta: {
      title: "Dear Agent 成果",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/dear-agent-memory",
    name: "workspace-dear-agent-memory",
    component: () =>
      import("@/modules/dear-agent/pages/DearAgentMemoryPage.vue"),
    meta: {
      title: "Dear Agent 记忆",
      requiredPermissions: ["project.runtime.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "access-unavailable",
    name: "workspace-access-unavailable",
    component: () => import("@/views/workspace/AccessUnavailableView.vue"),
    meta: { title: "无法访问" },
  },
  {
    path: "",
    redirect: "/workspace/overview",
  },
  {
    path: "overview",
    name: "workspace-overview",
    component: () => import("@/modules/overview/pages/OverviewPage.vue"),
    meta: { title: "总览", eyebrow: "Overview" },
  },
  {
    path: "projects",
    name: "workspace-projects",
    component: () => import("@/modules/projects/pages/ProjectsPage.vue"),
    meta: { title: "项目", eyebrow: "Projects" },
  },
  {
    path: "projects/new",
    name: "workspace-project-create",
    component: () => import("@/modules/projects/pages/ProjectCreatePage.vue"),
    meta: {
      title: "新建项目",
      eyebrow: "Projects",
      requiredPermissions: ["platform.project.create"],
    },
  },
  {
    path: "projects/:projectId",
    name: "workspace-project-detail",
    component: () => import("@/modules/projects/pages/ProjectDetailPage.vue"),
    meta: {
      title: "项目详情",
      eyebrow: "Projects",
      requiredPermissions: ["platform.project.read", "project.member.read"],
      permissionMode: "any",
      permissionProjectSource: "route",
    },
  },
  {
    path: "projects/:projectId/members",
    name: "workspace-project-members",
    component: () => import("@/modules/projects/pages/ProjectMembersPage.vue"),
    meta: {
      title: "项目成员",
      eyebrow: "Projects",
      requiredPermissions: ["project.member.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: "users",
    name: "workspace-users",
    component: () => import("@/modules/users/pages/UsersPage.vue"),
    meta: {
      title: "用户",
      eyebrow: "Users",
      requiredPermissions: ["platform.user.read"],
    },
  },
  {
    path: "users/new",
    name: "workspace-user-create",
    component: () => import("@/modules/users/pages/UserCreatePage.vue"),
    meta: {
      title: "新建用户",
      eyebrow: "Users",
      requiredPermissions: ["platform.user.create"],
    },
  },
  {
    path: "users/:userId",
    name: "workspace-user-detail",
    component: () => import("@/modules/users/pages/UserDetailPage.vue"),
    meta: {
      title: "用户详情",
      eyebrow: "Users",
      requiredPermissions: ["platform.user.read"],
    },
  },

  {
    path: "control-plane",
    name: "workspace-control-plane",
    component: () =>
      import("@/modules/control-plane/pages/ControlPlanePage.vue"),
    meta: {
      title: "Control Plane",
      eyebrow: "Governance",
      requiredPermissions: ["platform.config.read"],
      permissionMode: "any",
    },
  },

  {
    path: "announcements",
    name: "workspace-announcements",
    component: () =>
      import("@/modules/announcements/pages/AnnouncementsPage.vue"),
    meta: {
      title: "公告管理",
      eyebrow: "Announcements",
      requiredPermissions: [
        "platform.announcement.write",
        "project.announcement.write",
      ],
      permissionMode: "any",
      permissionProjectSource: "workspace",
      allowWithoutProject: true,
    },
  },
  {
    path: "me",
    name: "workspace-me",
    component: () => import("@/modules/account/pages/ProfilePage.vue"),
    meta: { title: "我的信息", eyebrow: "Account" },
  },
  {
    path: "security",
    name: "workspace-security",
    component: () => import("@/modules/account/pages/SecurityPage.vue"),
    meta: { title: "安全设置", eyebrow: "Account" },
  },
  {
    path: "audit",
    name: "workspace-audit",
    component: () => import("@/modules/audit/pages/AuditPage.vue"),
    meta: {
      title: "审计日志",
      eyebrow: "Audit",
      requiredPermissions: ["platform.audit.read", "project.audit.read"],
      permissionMode: "any",
      permissionProjectSource: "workspace",
      allowWithoutProject: true,
    },
  },
  {
    path: "platform-config",
    name: "workspace-platform-config",
    component: () =>
      import("@/modules/platform-config/pages/PlatformConfigPage.vue"),
    meta: {
      title: "平台配置",
      eyebrow: "Governance",
      requiredPermissions: ["platform.config.read"],
    },
  },
  {
    path: "service-accounts",
    name: "workspace-service-accounts",
    component: () =>
      import("@/modules/service-accounts/pages/ServiceAccountsPage.vue"),
    meta: {
      title: "Service Accounts",
      eyebrow: "Governance",
      requiredPermissions: ["platform.service_account.read"],
    },
  },
  {
    path: "system-governance",
    name: "workspace-system-governance",
    component: () =>
      import("@/modules/system-governance/pages/SystemGovernancePage.vue"),
    meta: {
      title: "System Probes",
      eyebrow: "Governance",
      requiredPermissions: ["platform.config.read"],
    },
  },
  {
    path: "observability",
    name: "workspace-observability",
    component: () =>
      import("@/modules/observability/pages/ObservabilityDashboardPage.vue"),
    meta: {
      title: "指标大盘",
      eyebrow: "Governance",
      requiredPermissions: ["platform.config.read"],
    },
  },
  {
    path: "trace-diagnostics",
    name: "workspace-trace-diagnostics",
    component: () =>
      import("@/modules/observability/pages/TraceDiagnosticsPage.vue"),
    meta: {
      title: "链路诊断",
      eyebrow: "Governance",
      requiredPermissions: ["platform.config.read"],
    },
  },
  {
    path: "usage",
    name: "workspace-usage",
    component: () => import("@/modules/usage/pages/UsageDashboardPage.vue"),
    meta: {
      title: "Token 看板",
      eyebrow: "Governance",
      requiredPermissions: ["platform.usage.read"],
    },
  },
  {
    path: "projects/:projectId/usage",
    name: "workspace-project-usage",
    component: () => import("@/modules/usage/pages/UsageDashboardPage.vue"),
    meta: {
      title: "Token 看板",
      eyebrow: "Projects",
      permissionMode: "any",
      requiredPermissions: ["project.usage.read", "platform.usage.read"],
      permissionProjectSource: "route",
    },
  },
  {
    path: ":pathMatch(.*)*",
    name: "workspace-not-found",
    component: () => import("@/views/workspace/AccessUnavailableView.vue"),
    meta: { title: "页面不存在" },
  },
];

const navigation: Record<
  string,
  { group: string; label: string; icon: string }
> = {
  "workspace-overview": { group: "工作区", label: "总览", icon: "overview" },
  "workspace-projects": { group: "工作区", label: "项目", icon: "folder" },
  "workspace-agents": { group: "项目管理", label: "Agents", icon: "assistant" },
  "workspace-chat": { group: "项目管理", label: "Chat", icon: "chat" },
  "workspace-dear-agent": {
    group: "Dear Agent",
    label: "对话工作台",
    icon: "chat",
  },
  "workspace-dear-agent-skills": {
    group: "Dear Agent",
    label: "Skills 技能",
    icon: "sparkle",
  },
  "workspace-dear-agent-artifacts": {
    group: "Dear Agent",
    label: "任务成果",
    icon: "folder",
  },
  "workspace-dear-agent-memory": {
    group: "Dear Agent",
    label: "长期记忆",
    icon: "shield",
  },
  "workspace-evaluation": {
    group: "评测中心",
    label: "题库资产全景",
    icon: "overview",
  },
  "workspace-evaluation-cases": {
    group: "评测中心",
    label: "考题表格汇总",
    icon: "table",
  },
  "workspace-evaluation-runs": {
    group: "评测中心",
    label: "打擂任务大厅",
    icon: "activity",
  },
  "workspace-evaluation-patrols": {
    group: "评测中心",
    label: "定时巡检",
    icon: "activity",
  },
  "workspace-models": {
    group: "项目管理",
    label: "模型与工具",
    icon: "runtime",
  },
  "workspace-graphs": { group: "项目管理", label: "Graphs", icon: "graph" },
  "workspace-project-knowledge": {
    group: "项目管理",
    label: "知识库",
    icon: "archive",
  },
  "workspace-scheduled-tasks": {
    group: "项目管理",
    label: "定时任务",
    icon: "activity",
  },
  "workspace-users": { group: "平台管理", label: "用户", icon: "users" },
  "workspace-platform-models": {
    group: "平台管理",
    label: "模型连接",
    icon: "runtime",
  },
  "workspace-thread-governance": {
    group: "平台管理",
    label: "会话治理",
    icon: "shield",
  },
  "workspace-project-thread-governance": {
    group: "项目管理",
    label: "会话治理",
    icon: "shield",
  },
  "workspace-control-plane": {
    group: "平台管理",
    label: "控制面",
    icon: "overview",
  },
  "workspace-announcements": { group: "平台管理", label: "公告", icon: "bell" },
  "workspace-platform-config": {
    group: "平台管理",
    label: "平台配置",
    icon: "lock",
  },
  "workspace-service-accounts": {
    group: "平台管理",
    label: "服务账号",
    icon: "users",
  },
  "workspace-system-governance": {
    group: "平台管理",
    label: "系统探测",
    icon: "shield",
  },
  "workspace-observability": {
    group: "平台管理",
    label: "指标大盘",
    icon: "activity",
  },
  "workspace-trace-diagnostics": {
    group: "平台管理",
    label: "链路诊断",
    icon: "search",
  },
  "workspace-project-usage": {
    group: "项目管理",
    label: "Token 看板",
    icon: "activity",
  },
  "workspace-audit": { group: "平台管理", label: "审计", icon: "audit" },
  "workspace-settings-notifications": {
    group: "平台管理",
    label: "告警与通知",
    icon: "alert",
  },
};
export const navigationOrder = Object.keys(navigation);
for (const route of workspaceChildren) {
  const item = navigation[String(route.name)];
  if (item) route.meta = { ...route.meta, navigation: item };
}

export const routes: RouteRecordRaw[] = [
  {
    path: "/",
    redirect: "/workspace",
  },
  {
    path: "/projects",
    redirect: "/workspace/projects",
  },
  {
    path: "/overview",
    redirect: "/workspace/overview",
  },
  {
    path: "/chat",
    redirect: "/workspace",
  },
  {
    path: "/settings/notifications",
    redirect: "/workspace/settings/notifications",
  },
  {
    path: "/auth",
    component: () => import("@/layouts/AuthLayout.vue"),
    children: [
      {
        path: "login",
        name: "auth-login",
        component: () => import("@/views/auth/LoginView.vue"),
      },
      {
        path: "callback",
        name: "auth-callback",
        component: () => import("@/views/auth/AuthCallbackView.vue"),
      },
    ],
  },
  {
    path: "/workspace",
    component: () => import("@/layouts/WorkspaceLayout.vue"),
    children: workspaceChildren,
  },
  {
    path: "/:pathMatch(.*)*",
    redirect: "/workspace/not-found",
  },
];
