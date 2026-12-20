import { ArrowLeft, Bot, Brain, ChevronDown, MessageSquare, Network, PanelLeft, Plus, Settings2, Shapes, ShieldCheck, UserRound, X } from "lucide-react"
import { Suspense, useEffect, useRef, useState } from "react"
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { LanguageSelect } from "@/components/language-select"
import "./tokens.css"

export function ChatFirstLayout() {
  const { t } = useTranslation()
  const { user, can } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const [compact, setCompact] = useState(false)
  const drawer = useRef<HTMLDialogElement>(null)
  const shell = useRef<HTMLDivElement>(null)
  const navigationToggle = useRef<HTMLButtonElement>(null)
  const chat = location.pathname === "/chat" || location.pathname === "/"
  const chatParams = new URLSearchParams(location.search)
  const session = chat ? chatParams.get("session") : null
  const conversationsOpen = chat && chatParams.has("panel")
  const history = (find = false) => {
    const params = new URLSearchParams({ panel: find ? "search" : "history" })
    if (session) params.set("session", session)
    return `/chat?${params}`
  }
  const searchPath = history(true)
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        navigate(searchPath)
        if (drawer.current?.open) drawer.current.close()
      }
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [navigate, searchPath])
  useEffect(() => { if (drawer.current?.open) drawer.current.close() }, [location.key])
  useEffect(() => {
    const viewport = window.visualViewport
    if (!viewport) return
    function sync() {
      if (!viewport || !shell.current) return
      if (viewport.scale < 1.01 && viewport.height < window.innerHeight - 40) {
        shell.current.style.setProperty("--cf-visible-height", `${viewport.height}px`)
      } else {
        shell.current.style.removeProperty("--cf-visible-height")
      }
    }
    viewport.addEventListener("resize", sync)
    sync()
    return () => viewport.removeEventListener("resize", sync)
  }, [])

  function links() {
    return <>
      <Link className="cf-new" to="/chat" state={{ focusComposer: true }}><Plus size={17} />{t("workspace.newChat")}</Link>
      <Link className="cf-nav-item" to={history()} aria-current={conversationsOpen ? "page" : undefined}><MessageSquare size={17} />{t("chatFirst.conversations")}</Link>
      <div className="cf-nav-rule" />
      {can("manage_trees_agents") && <NavLink className="cf-nav-item" to="/trees"><Bot size={17} />{t("chatFirst.multiAgent")}</NavLink>}
      {can("manage_trees_agents") && <NavLink className="cf-nav-item" to="/learning"><Brain size={17} />{t("nav.learning")}</NavLink>}
      <NavLink className="cf-nav-item" to="/capabilities"><Shapes size={17} />{t("chatFirst.capabilities")}</NavLink>
      {can("manage_providers_models") && <NavLink className="cf-nav-item" to="/providers"><Network size={17} />{t("chatFirst.providerManagement")}</NavLink>}
      <NavLink className="cf-nav-item" to="/preferences"><Settings2 size={17} />{t("nav.settings")}</NavLink>
      <details className="cf-nav-advanced">
        <summary className="cf-nav-item"><ShieldCheck size={17}/>{t("chatFirst.advanced")}<ChevronDown size={14}/></summary>
        <NavLink className="cf-nav-item" to="/dashboard">{t("nav.dashboard")}</NavLink>
        <NavLink className="cf-nav-item" to="/apps">{t("nav.apps")}</NavLink>
        <NavLink className="cf-nav-item" to="/getting-started">{t("chatFirst.gettingStarted")}</NavLink>
        {can("manage_trees_agents") && <NavLink className="cf-nav-item" to="/templates">{t("nav.templates")}</NavLink>}
        {can("view_executions") && <NavLink className="cf-nav-item" to="/executions">{t("nav.runs")}</NavLink>}
        {user?.is_admin && <NavLink className="cf-nav-item" to="/system-health">{t("chatFirst.observatory")}</NavLink>}
        {user?.is_admin && <NavLink className="cf-nav-item" to="/users">{t("chatFirst.users")}</NavLink>}
        {user?.is_admin && <NavLink className="cf-nav-item" to="/security-events">{t("audit.title")}</NavLink>}
        <Link className="cf-nav-item" to="/workspace?layout=legacy"><ArrowLeft size={16}/>{t("chatFirst.legacy")}</Link>
      </details>
    </>
  }
  return <div ref={shell} className="cf-shell" data-compact={compact} data-chat={chat}>
    <a className="studio-skip" href="#studio-main">{t("phase4.skip")}</a>
    <aside className="cf-rail" aria-label={t("chatFirst.navigation")}>
      <Link to="/chat" className="cf-identity"><span aria-hidden="true" className="cf-brand"><Bot size={18}/></span>AgentTree</Link>
      <nav>{links()}</nav>
    </aside>
    <div className="cf-workspace">
      <header className="cf-bar">
        <button ref={navigationToggle} type="button" aria-label={t("chatFirst.navigation")} aria-controls="cf-drawer"
          className="cf-icon" onClick={() => {
            if (window.matchMedia("(max-width: 800px)").matches) drawer.current?.showModal()
            else setCompact(value => !value)
          }}><PanelLeft size={18}/></button>
        <span className="cf-bar-title">{chat ? t("nav.chat") : "AgentTree"}</span>
        <div className="cf-language"><LanguageSelect compact /></div>
        <NavLink className="cf-icon" to="/account" aria-label={t("chatFirst.account")} title={t("chatFirst.account")}><UserRound size={18} /></NavLink>
      </header>
      <main id="studio-main" className="cf-main" tabIndex={-1}>
        <Suspense fallback={<p className="cf-loading" role="status">{t("common.loading")}</p>}><Outlet /></Suspense>
      </main>
    </div>
    <dialog id="cf-drawer" ref={drawer} className="cf-drawer" aria-label={t("chatFirst.navigation")}
      onClose={() => navigationToggle.current?.focus()} onKeyDown={event => {
        if (event.key === "Escape") { event.preventDefault(); drawer.current?.close() }
      }}>
      <div className="cf-drawer-head"><span className="cf-identity">AgentTree</span>
        <button type="button" className="cf-icon" aria-label={t("common.close")} onClick={() => drawer.current?.close()}><X size={20}/></button></div>
      <nav>{links()}</nav>
    </dialog>
  </div>
}
