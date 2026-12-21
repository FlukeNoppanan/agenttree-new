import {
  Activity,
  AppWindow,
  ArrowLeft,
  ArrowUpRight,
  Brain,
  FileCode2,
  KeyRound,
  Settings2,
  ShieldAlert,
  SlidersHorizontal,
  UserRound,
  Users,
  Wrench,
} from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { LanguageSelect } from "@/components/language-select"
import { ThemeToggle } from "@/components/theme-toggle"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"

export function SettingsHubDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const { user, can } = useAuth()
  const close = () => onOpenChange(false)

  const workspaceLinks = [
    { to: "/tools", label: t("chatFirst.settingsHub.toolsMcp"), icon: Wrench, visible: can("manage_tools_mcp") },
    { to: "/secrets", label: t("nav.secrets"), icon: KeyRound, visible: can("manage_secrets") },
    { to: "/learning", label: t("chatFirst.settingsHub.learningMemory"), icon: Brain, visible: can("manage_trees_agents") },
    { to: "/templates", label: t("nav.templates"), icon: FileCode2, visible: can("manage_trees_agents") },
    { to: "/apps", label: t("nav.apps"), icon: AppWindow, visible: true },
  ].filter(item => item.visible)

  const adminLinks = user?.is_admin
    ? [
        { to: "/system-health", label: t("nav.systemHealth"), icon: Activity },
        { to: "/users", label: t("chatFirst.users"), icon: Users },
        { to: "/security-events", label: t("audit.title"), icon: ShieldAlert },
        { to: "/settings", label: t("chatFirst.settingsHub.runtimeSettings"), icon: SlidersHorizontal },
      ]
    : []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="cf-settings-hub-dialog">
        <DialogHeader>
          <DialogTitle>{t("nav.settings")}</DialogTitle>
          <DialogDescription>{t("chatFirst.settingsHub.subtitle")}</DialogDescription>
        </DialogHeader>

        <div className="cf-settings-hub-body">
          <section className="cf-settings-hub-section" aria-labelledby="cf-hub-general">
            <h3 id="cf-hub-general">{t("chatFirst.settingsHub.general")}</h3>
            <div className="cf-settings-hub-controls">
              <div className="cf-settings-hub-control">
                <span>{t("settings.language")}</span>
                <LanguageSelect compact />
              </div>
              <div className="cf-settings-hub-control">
                <span>{t("christmas.appearance")}</span>
                <ThemeToggle />
              </div>
            </div>
            <div className="cf-settings-hub-grid">
              <Link className="cf-settings-hub-link" to="/preferences" onClick={close}>
                <Settings2 size={16} aria-hidden="true" />
                <span>{t("chatFirst.settingsHub.preferences")}</span>
                <ArrowUpRight size={14} aria-hidden="true" />
              </Link>
              <Link className="cf-settings-hub-link" to="/account" onClick={close}>
                <UserRound size={16} aria-hidden="true" />
                <span>{t("chatFirst.settingsHub.accountApiKeys")}</span>
                <ArrowUpRight size={14} aria-hidden="true" />
              </Link>
            </div>
          </section>

          {workspaceLinks.length > 0 && (
            <section className="cf-settings-hub-section" aria-labelledby="cf-hub-workspace">
              <h3 id="cf-hub-workspace">{t("chatFirst.settingsHub.workspace")}</h3>
              <div className="cf-settings-hub-grid">
                {workspaceLinks.map(({ to, label, icon: Icon }) => (
                  <Link key={to} className="cf-settings-hub-link" to={to} onClick={close}>
                    <Icon size={16} aria-hidden="true" />
                    <span>{label}</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </Link>
                ))}
              </div>
            </section>
          )}

          {adminLinks.length > 0 && (
            <section className="cf-settings-hub-section" aria-labelledby="cf-hub-admin">
              <h3 id="cf-hub-admin">{t("chatFirst.settingsHub.admin")}</h3>
              <div className="cf-settings-hub-grid">
                {adminLinks.map(({ to, label, icon: Icon }) => (
                  <Link key={to} className="cf-settings-hub-link" to={to} onClick={close}>
                    <Icon size={16} aria-hidden="true" />
                    <span>{label}</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </Link>
                ))}
              </div>
            </section>
          )}
        </div>

        <footer className="cf-settings-hub-footer">
          <Link className="cf-settings-hub-legacy" to="/workspace?layout=legacy" onClick={close}>
            <ArrowLeft size={15} aria-hidden="true" />
            <span>{t("chatFirst.legacy")}</span>
          </Link>
        </footer>
      </DialogContent>
    </Dialog>
  )
}
