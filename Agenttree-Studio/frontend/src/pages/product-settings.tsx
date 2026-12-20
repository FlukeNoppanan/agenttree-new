import { ArrowUpRight, Brain, CircuitBoard, KeyRound, Network, Settings2, ShieldCheck, Shapes, UserRound } from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { LanguageSelect } from "@/components/language-select"
import { setAppearance, useAppearance } from "@/components/christmas/appearance"
import { Select } from "@/components/ui/select"

export function ProductSettings() {
  const { t } = useTranslation()
  const { user, can } = useAuth()
  const theme = useAppearance("theme")
  const sections = [
    { key: "models", icon: CircuitBoard, href: "/chat", visible: true },
    { key: "providerManagement", icon: Network, href: "/providers", visible: can("manage_providers_models") },
    { key: "execution", icon: Settings2, href: "/settings", visible: user?.is_admin },
    { key: "systemConfiguration", icon: Settings2, href: "/settings?tab=environment", visible: user?.is_admin },
    { key: "learning", icon: Brain, href: user?.is_admin ? "/settings?tab=learning" : "/learning", visible: can("manage_trees_agents") },
    { key: "capabilities", icon: Shapes, href: "/capabilities", visible: true },
    { key: "apiKeys", icon: KeyRound, href: "/account?section=api-keys", visible: can("use_trees") },
    { key: "savedSecrets", icon: KeyRound, href: "/secrets", visible: can("manage_secrets") },
    { key: "privacy", icon: ShieldCheck, href: "/account?section=security", visible: true },
    { key: "account", icon: UserRound, href: "/account", visible: true },
  ]
  return <section className="cf-page cf-preferences">
    <h1>{t("settings.title")}</h1>
    <section aria-labelledby="cf-general" className="cf-setting-group">
      <h2 id="cf-general">{t("chatFirst.general")}</h2>
      <div className="cf-setting-line"><span>{t("settings.language")}</span><LanguageSelect /></div>
      <div className="cf-setting-line"><label htmlFor="cf-appearance">{t("christmas.appearance")}</label>
        <Select id="cf-appearance" value={theme} onChange={event => {
          if (event.target.value === "light" || event.target.value === "dark") setAppearance("theme", event.target.value)
        }}>
          {theme === "christmas-wonderland" && <option value={theme}>{t("christmas.themes.christmas-wonderland")}</option>}
          <option value="light">{t("christmas.themes.light")}</option><option value="dark">{t("christmas.themes.dark")}</option>
        </Select>
      </div>
    </section>
    <nav className="cf-setting-group" aria-label={t("settings.title")}>
      {sections.filter(item => item.visible).map(({ key, icon: Icon, href }) => <Link className="cf-setting-line" to={href} key={key}>
        <Icon size={18} aria-hidden="true"/><span>{t(`chatFirst.${key}`)}</span><ArrowUpRight size={16} aria-hidden="true"/>
      </Link>)}
    </nav>
  </section>
}

export function CapabilityCenter() {
  const { t } = useTranslation()
  const { can } = useAuth()
  const entries = [
    { key: "tools", description: "toolsHelp", icon: Shapes, href: can("manage_tools_mcp") ? "/tools" : undefined },
    { key: "skills", description: "skillsHelp", icon: Network, href: can("manage_trees_agents") ? "/trees" : undefined },
  ]
  return <section className="cf-page">
    <h1>{t("chatFirst.capabilities")}</h1>
    <div className="cf-capability-grid">{entries.map(({ key, description, icon: Icon, href }) => <article key={key}>
      <Icon size={22} aria-hidden="true"/><h2>{t(`chatFirst.${key}`)}</h2><p>{t(`chatFirst.${description}`)}</p>
      {href && <Link className="cf-setting-line" to={href}>{t("common.open")}<ArrowUpRight size={16} aria-hidden="true"/></Link>}
    </article>)}</div>
  </section>
}

