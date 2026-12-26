import {
  Activity,
  Boxes,
  Brain,
  KeyRound,
  LogOut,
  Maximize2,
  Minimize2,
  Settings2,
  ShieldAlert,
  SlidersHorizontal,
  UserRound,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react"
import { lazy, Suspense, useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { LanguageSelect } from "@/components/language-select"
import { MotionPreference } from "@/components/motion/motion-preference"
import { ThemeToggle } from "@/components/theme-toggle"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { api } from "@/lib/api"
import type { SettingsTab } from "./context"
import { ChatFirstSkeleton } from "./loading-skeleton"

const AccountPage = lazy(() => import("@/pages/account-page").then(m => ({ default: m.AccountPage })))
const SecretsPage = lazy(() => import("@/pages/secrets").then(m => ({ default: m.SecretsPage })))
const ToolsPage = lazy(() => import("@/pages/tools").then(m => ({ default: m.ToolsPage })))
const TemplatesPage = lazy(() => import("@/pages/templates").then(m => ({ default: m.TemplatesPage })))
const LearningPage = lazy(() => import("@/pages/learning").then(m => ({ default: m.LearningPage })))
const SettingsPage = lazy(() => import("@/pages/settings").then(m => ({ default: m.SettingsPage })))
const UsersPage = lazy(() => import("@/pages/users").then(m => ({ default: m.UsersPage })))
const SystemHealthPage = lazy(() => import("@/pages/system-health").then(m => ({ default: m.SystemHealthPage })))
const SecurityEventsPage = lazy(() => import("@/pages/security-events").then(m => ({ default: m.SecurityEventsPage })))

type TabItem = {
  id: SettingsTab
  label: string
  icon: LucideIcon
  visible: boolean
}

export function SettingsHubDialog({
  open,
  tab,
  onTabChange,
  onOpenChange,
}: {
  open: boolean
  tab: SettingsTab
  onTabChange: (tab: SettingsTab) => void
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const { user, can, setUser } = useAuth()
  const navigate = useNavigate()
  const [expanded, setExpanded] = useState(false)
  const handleOpenChange = (nextOpen: boolean) => {
    if (!nextOpen) setExpanded(false)
    onOpenChange(nextOpen)
  }
  const close = () => handleOpenChange(false)

  useEffect(() => {
    if (!open) setExpanded(false)
  }, [open])

  async function signOut() {
    close()
    try {
      await api.logout()
    } finally {
      setUser(null)
      navigate("/login", { replace: true })
    }
  }

  const workspaceTabCandidates: TabItem[] = [
    { id: "general", label: t("chatFirst.general"), icon: Settings2, visible: true },
    { id: "account", label: t("chatFirst.account"), icon: UserRound, visible: true },
    { id: "secrets", label: t("nav.secrets"), icon: KeyRound, visible: can("manage_secrets") },
    { id: "tools", label: t("chatFirst.settingsHub.toolsMcp"), icon: Wrench, visible: can("manage_tools_mcp") },
    { id: "templates", label: t("chatFirst.settingsHub.templates"), icon: Boxes, visible: can("manage_trees_agents") },
    { id: "learning", label: t("nav.learning"), icon: Brain, visible: can("manage_trees_agents") },
  ]
  const workspaceTabs = workspaceTabCandidates.filter(item => item.visible)

  const adminTabs: TabItem[] = user?.is_admin
    ? [
        { id: "runtime", label: t("chatFirst.settingsHub.runtimeSettings"), icon: SlidersHorizontal, visible: true },
        { id: "users", label: t("chatFirst.users"), icon: Users, visible: true },
        { id: "systemHealth", label: t("nav.systemHealth"), icon: Activity, visible: true },
        { id: "securityEvents", label: t("audit.title"), icon: ShieldAlert, visible: true },
      ]
    : []

  const allAllowed = new Set([...workspaceTabs, ...adminTabs].map(item => item.id))
  const activeTab: SettingsTab = allAllowed.has(tab) ? tab : "general"

  function renderPane() {
    if (activeTab === "general") {
      return (
        <div className="cf-settings-general">
          <header className="cf-settings-pane-head">
            <h1>{t("chatFirst.general")}</h1>
            <p>{t("chatFirst.settingsHub.generalHelp")}</p>
          </header>
          <div className="cf-settings-general-rows">
            <div className="cf-settings-hub-control">
              <div className="cf-settings-control-copy">
                <strong>{t("settings.language")}</strong>
                <span>{t("settings.languageHelp")}</span>
              </div>
              <div className="cf-settings-control-input">
                <LanguageSelect />
              </div>
            </div>
            <div className="cf-settings-hub-control">
              <div className="cf-settings-control-copy">
                <strong>{t("christmas.appearance")}</strong>
                <span>{t("chatFirst.settingsHub.appearanceHelp")}</span>
              </div>
              <div className="cf-settings-control-input">
                <ThemeToggle />
              </div>
            </div>
            <div className="cf-settings-motion-box">
              <MotionPreference />
            </div>
          </div>
        </div>
      )
    }

    return (
      <Suspense fallback={<ChatFirstSkeleton compact />}>
        {activeTab === "account" && <AccountPage />}
        {activeTab === "secrets" && <SecretsPage />}
        {activeTab === "tools" && <ToolsPage />}
        {activeTab === "templates" && <TemplatesPage embedded onUseTemplate={close} />}
        {activeTab === "learning" && <LearningPage />}
        {activeTab === "runtime" && <SettingsPage />}
        {activeTab === "users" && <UsersPage />}
        {activeTab === "systemHealth" && <SystemHealthPage />}
        {activeTab === "securityEvents" && <SecurityEventsPage />}
      </Suspense>
    )
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="cf-settings-hub-dialog" data-expanded={expanded ? "true" : "false"}>
        <button
          type="button"
          className="cf-settings-expand-btn"
          aria-label={t(expanded ? "chatFirst.settingsHub.restore" : "chatFirst.settingsHub.expand")}
          aria-pressed={expanded}
          title={t(expanded ? "chatFirst.settingsHub.restore" : "chatFirst.settingsHub.expand")}
          onClick={() => setExpanded(current => !current)}
        >
          {expanded ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
        </button>
        <DialogHeader className="cf-settings-hub-header">
          <DialogTitle>{t("nav.settings")}</DialogTitle>
          <DialogDescription>{t("chatFirst.settingsHub.subtitle")}</DialogDescription>
        </DialogHeader>

        <div className="cf-settings-modal-shell">
          <aside className="cf-settings-modal-nav" aria-label={t("nav.settings")}>
            <div className="cf-settings-modal-tabs" role="tablist" aria-orientation="vertical">
              {workspaceTabs.map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === id}
                  className="cf-settings-tab"
                  onClick={() => onTabChange(id)}
                >
                  <Icon size={15} aria-hidden="true" />
                  <span>{label}</span>
                </button>
              ))}

              {adminTabs.length > 0 && (
                <>
                  <div className="cf-settings-tab-group">{t("chatFirst.settingsHub.admin")}</div>
                  {adminTabs.map(({ id, label, icon: Icon }) => (
                    <button
                      key={id}
                      type="button"
                      role="tab"
                      aria-selected={activeTab === id}
                      className="cf-settings-tab"
                      onClick={() => onTabChange(id)}
                    >
                      <Icon size={15} aria-hidden="true" />
                      <span>{label}</span>
                    </button>
                  ))}
                </>
              )}
            </div>

            <div className="cf-settings-modal-footer">
              <button type="button" className="cf-settings-hub-legacy" onClick={() => void signOut()}>
                <LogOut size={14} aria-hidden="true" />
                <span>{t("auth.signOut")}</span>
              </button>
            </div>
          </aside>

          <section className="cf-settings-modal-pane" role="tabpanel" aria-label={activeTab}>
            {open && renderPane()}
          </section>
        </div>
      </DialogContent>
    </Dialog>
  )
}
