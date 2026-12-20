import { AppLauncher } from "@/components/workspace-apps"
import { CircleHelp, Menu } from "lucide-react"
import { Link, useLocation } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { useAuth } from "@/auth"
import { AccountMenu } from "@/components/account-menu"
import { LanguageSelect } from "@/components/language-select"
import { WinterLights } from "@/components/christmas/winter-art"
import { ThemeToggle } from "@/components/theme-toggle"

const contexts: Record<string, string> = {
  dashboard: "nav.dashboard", "system-health": "nav.systemHealth", workspace: "workspace.home", chat: "nav.chat", apps: "nav.apps",
  trees: "refinement.teamLibrary", runs: "nav.runs", executions: "nav.runs", templates: "nav.templates",
  providers: "nav.providers", tools: "nav.tools", secrets: "nav.secrets",
  "execution-trace": "nav.executionTrace", "security-events": "audit.title",
  users: "auth.users", settings: "nav.settings", account: "accountUx.myAccount",
  "getting-started": "onboarding.title", learning: "nav.learning",
}

export function AppTopbar({ menuOpen = false, onMenu }: { menuOpen?: boolean; onMenu?: () => void } = {}) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const { user } = useAuth()
  const context = contexts[pathname.split("/")[1]] ?? (user?.is_admin ? "nav.dashboard" : "workspace.home")
  return <header className="app-topbar" aria-label={t("integrationPolish.utilities")}>
    <WinterLights />
    <div className="orbit-breadcrumb flex min-w-0 items-center gap-2 text-sm">
      {onMenu && <button className="approved-mobile-menu" type="button" aria-label={t("phase4.menu")} aria-controls="studio-navigation" aria-expanded={menuOpen} onClick={onMenu}><Menu className="size-5" /></button>}
      <strong className="approved-top-brand">AgentTree Studio</strong><span aria-hidden="true" className="approved-top-divider">/</span>
      <span className="truncate font-medium">{t(context)}</span>
    </div>
    <div className="flex shrink-0 items-center gap-2">
      <AppLauncher />
      <Link to="/getting-started" className="flex h-9 items-center gap-2 rounded-md px-2 text-sm text-muted-foreground hover:bg-accent hover:text-foreground" aria-label={t("onboarding.title")} title={t("onboarding.title")}>
        <CircleHelp className="size-4" aria-hidden="true" /><span className="hidden xl:inline">{t("onboarding.title")}</span>
      </Link>
      <div className="w-[94px]"><LanguageSelect compact /></div>
      <ThemeToggle />
      <AccountMenu compact placement="below"  />
    </div>
  </header>
}
