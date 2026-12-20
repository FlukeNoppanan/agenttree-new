import { lazy, Suspense } from "react"
import { createBrowserRouter, Navigate, useSearchParams } from "react-router-dom"
import { ProtectedRoute } from "@/auth"
import { MyTreesRedirect } from "@/pages/legacy-my-trees-redirect"
import { RouteLoading } from "@/components/motion/route-motion"
import { loadChatFirstLayout, ProductExperience, useChatFirst } from "@/components/chat-first/experience"
import { LegacyExecutionRoute } from "@/components/legacy-execution-route"
import { RouteError } from "@/components/route-error"

const WorkspacePage = lazy(() => import("@/pages/workspace").then(module => ({default:module.WorkspacePage})))
const AppsPage = lazy(() => import("@/pages/workspace").then(module => ({default:module.AppsPage})))
const loadUserChat = () => import("@/pages/user-chat").then(module => ({default:module.UserChatPage}))
const UserChatPage = lazy(loadUserChat)
const UsersPage = lazy(() => import("@/pages/users").then(module => ({ default: module.UsersPage })))
const LoginPage = lazy(() => import("@/pages/auth-pages").then(module => ({ default: module.LoginPage })))
const ChangePasswordPage = lazy(() => import("@/pages/auth-pages").then(module => ({ default: module.ChangePasswordPage })))
const WinterEnvironment = lazy(() => import("@/components/christmas/winter-environment").then(module => ({ default: module.WinterEnvironment })))
const AccountPage = lazy(() => import("@/pages/account-page").then(module => ({ default: module.AccountPage })))
const SystemHealthPage = lazy(() => import("@/pages/system-health").then(module => ({ default: module.SystemHealthPage })))
const GettingStartedPage = lazy(() => import("@/pages/getting-started").then(module => ({ default: module.GettingStartedPage })))
const ProvidersPage = lazy(() => import("@/pages/providers").then(module => ({ default: module.ProvidersPage })))
const QualificationPage = lazy(() => import("@/pages/qualification").then(module => ({ default: module.QualificationPage })))
const SecretsPage = lazy(() => import("@/pages/secrets").then(module => ({ default: module.SecretsPage })))
const TreeDetailPage = lazy(() => import("@/pages/trees/tree-detail").then(module => ({ default: module.TreeDetailPage })))
const TemplateSetupPage = lazy(() => import("@/pages/trees/template-setup").then(module => ({ default: module.TemplateSetupPage })))
const TreeLivePage = lazy(() => import("@/pages/trees/tree-live").then(module => ({ default: module.TreeLivePage })))
const TreeListPage = lazy(() => import("@/pages/trees/tree-list").then(module => ({ default: module.TreeListPage })))
const TreeBuilderPage = lazy(() => import("@/pages/trees/tree-builder").then(module => ({ default: module.TreeBuilderPage })))
function ExistingTeamWorkspace() {
  const [params] = useSearchParams()
  return params.has("tab") ? <TreeDetailPage /> : <TreeBuilderPage unified />
}

const TeamArchitectPage = lazy(() => import("@/pages/trees/team-architect").then(module => ({ default: module.TeamArchitectPage })))
const TreeWizard = lazy(() => import("@/components/tree/tree-wizard").then(module => ({ default: module.TreeWizard })))
const RunDetailPage = lazy(() => import("@/pages/runs/run-detail").then(module => ({ default: module.RunDetailPage })))
const RunListPage = lazy(() => import("@/pages/runs/run-list").then(module => ({ default: module.RunListPage })))
const ToolsPage = lazy(() => import("@/pages/tools").then(module => ({ default: module.ToolsPage })))
const SettingsPage = lazy(() => import("@/pages/settings").then(module => ({ default: module.SettingsPage })))
const TemplatesPage = lazy(() => import("@/pages/templates").then(module => ({ default: module.TemplatesPage })))
const LearningPage = lazy(() => import("@/pages/learning").then(module => ({ default: module.LearningPage })))
const SecurityEventsPage = lazy(() => import("@/pages/security-events").then(module => ({ default: module.SecurityEventsPage })))
const ProductSettings = lazy(() => import("@/pages/product-settings").then(module => ({ default: module.ProductSettings })))
const CapabilityCenter = lazy(() => import("@/pages/product-settings").then(module => ({ default: module.CapabilityCenter })))

function ProductHome() {
  return useChatFirst() ? <UserChatPage /> : <WorkspacePage />
}

export function preloadChatEntry(pathname: string, search: string) {
  const explicitPreview = new URLSearchParams(search).get("layout") === "chat-first"
  if (pathname === "/chat" || (pathname === "/" && explicitPreview)) {
    // Load static chunks while translations and authentication resolve. The
    // protected route still controls access to all conversation information.
    void loadUserChat().catch(() => undefined)
    if (explicitPreview) void loadChatFirstLayout().catch(() => undefined)
  }
}

const TreePlaygroundPage = lazy(() => import("@/pages/trees/tree-playground").then(module => ({ default: module.TreePlaygroundPage })))

export const router = createBrowserRouter([
  { path: "login", element: <Suspense fallback={<RouteLoading scene="login" />}><WinterEnvironment /><LoginPage /></Suspense>, errorElement: <RouteError /> },
  { path: "change-password", element: <Suspense fallback={<RouteLoading />}><WinterEnvironment /><ChangePasswordPage /></Suspense>, errorElement: <RouteError /> },
  {
    element: <ProtectedRoute />,
    errorElement: <RouteError />,
    children: [
    { element: <ProductExperience loading={<RouteLoading />} />, children: [
      { index: true, element: <ProductHome /> },
      { path: "dashboard", element: <WorkspacePage /> },
      { path: "workspace", element: <WorkspacePage /> },
      { path: "chat", element: <UserChatPage /> },
      { path: "preferences", element: <ProductSettings /> },
      { path: "capabilities", element: <CapabilityCenter /> },
      { path: "apps", element: <AppsPage /> },
      { path: "getting-started", element: <GettingStartedPage /> },
      { path: "account", element: <AccountPage /> },
      { path: "my-trees", element: <MyTreesRedirect /> },
      { path: "users", element: <ProtectedRoute admin />, children: [{ index: true, element: <UsersPage /> }] },
      { element: <ProtectedRoute permission="manage_trees_agents" />, children: [
      {
        path: "trees",
        element: <TreeListPage />,
      },
      { path: "trees/new", element: <Navigate replace to="/trees" /> },
      { path: "trees/new/architect", element: <TeamArchitectPage /> },
      { path: "trees/new/visual", element: <TreeBuilderPage /> },
      { path: "trees/new/advanced", element: <TreeWizard /> },
      { path: "trees/:treeId/playground", element: <ProtectedRoute permission="view_executions" />, children: [{ index: true, element: <TreePlaygroundPage /> }] },
      { path: "trees/:treeId/build", element: <TreeBuilderPage /> },
      { path: "trees/:treeId/setup", element: <TemplateSetupPage /> },
      { path: "trees/:treeId/edit", element: <TreeWizard /> },
      { path: "trees/:treeId", element: <ExistingTeamWorkspace /> },
      { path: "templates", element: <TemplatesPage /> },
      { path: "learning", element: <LearningPage /> },
      ] },
      { element: <ProtectedRoute permission="view_executions" />, children: [
      { path: "trees/:treeId/live", element: <TreeLivePage /> },
      {
        path: "executions",
        element: <RunListPage />,
      },
      { path: "executions/:runId", element: <RunDetailPage /> },
      { path: "runs", element: <LegacyExecutionRoute /> },
      { path: "runs/:runId", element: <LegacyExecutionRoute /> },
      { path: "execution-trace", element: <LegacyExecutionRoute /> },
      { path: "execution-trace/:runId", element: <LegacyExecutionRoute trace /> },
      ] },
      { element: <ProtectedRoute permission="manage_providers_models" />, children: [
      {
        path: "providers",
        element: <ProvidersPage />,
      },
      { path: "providers/:providerId/qualification", element: <QualificationPage /> },
      ] },
      { element: <ProtectedRoute permission="manage_tools_mcp" />, children: [
      {
        path: "tools",
        element: <ToolsPage />,
      },
      ] },
      { element: <ProtectedRoute permission="manage_secrets" />, children: [
      {
        path: "secrets",
        element: <SecretsPage />,
      },
      ] },
      { element: <ProtectedRoute admin />, children: [
      { path: "system-health", element: <SystemHealthPage /> },
      { path: "system-overview", element: <Navigate replace to="/system-health" /> },
      { path: "security-events", element: <SecurityEventsPage /> },
      {
        path: "settings",
        element: <SettingsPage />,
      },
      ] },
    ] },
    ],
  },
])
