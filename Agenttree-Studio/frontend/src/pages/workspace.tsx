import { SignatureField } from "@/components/motion/signature-field"
import { TechnologyArt } from "@/components/technology/technology-art"
import { creationUrl, originOfPage } from "@/lib/creation-navigation"
import { useEffect, useState } from "react"
import { Activity, ArrowRight, ArrowUpRight, MessageCircle, Network, Plug, Sparkles } from "lucide-react"
import { Link, useLocation } from "react-router-dom"
import { isChristmas, useAppearance } from "@/components/christmas/appearance"
import { WinterStage } from "@/components/christmas/winter-art"
import { useTranslation } from "react-i18next"
import { useAuth } from "@/auth"
import { Badge } from "@/components/ui/badge"
import { HomeBloom } from "@/components/motion/creative-scenes"
import { TeamGlyph } from "@/components/orbit-art"
import { RunStatusBadge } from "@/components/run-status-badge"
import { WorkspaceApps } from "@/components/workspace-apps"
import { api, type ProviderConnection, type Run, type TreeListItem } from "@/lib/api"
import { useWorkspaceCatalog } from "@/lib/workspace"
import "./dashboard.css"

export function WorkspacePage() {
  const architectUrl = creationUrl("/trees/new/architect", originOfPage(useLocation().pathname))
  const { user } = useAuth()
  const { t, i18n } = useTranslation()
  const seasonal = isChristmas(useAppearance("theme"))
  const { catalog, error, reload } = useWorkspaceCatalog()
  const canArchitect = Boolean(user?.is_admin || user?.permissions?.includes("manage_trees_agents"))
  const canReadRuns = Boolean(user?.is_admin || user?.permissions?.includes("view_executions"))
  const canReadProviders = Boolean(user?.is_admin || user?.permissions?.includes("manage_providers_models"))
  const [teamLibrary, setTeamLibrary] = useState<TreeListItem[]>([])
  const [providers, setProviders] = useState<ProviderConnection[] | null>(null)
  const [providerFailed, setProviderFailed] = useState(false)

  useEffect(() => {
    if (!canReadProviders) return
    let active = true
    void api.listProviders().then(value => {
      if (active) setProviders(value)
    }).catch(() => {
      if (active) setProviderFailed(true)
    })
    return () => { active = false }
  }, [canReadProviders, user?.id])

  useEffect(() => {
    if (!canArchitect) return
    let active = true
    void api.listTrees().then(value => { if (active) setTeamLibrary(value) }).catch(() => {})
    return () => { active = false }
  }, [canArchitect, user?.id])

  const [runs, setRuns] = useState<Run[] | null>(null)
  const [runsFailed, setRunsFailed] = useState(false)

  useEffect(() => {
    if (!canReadRuns) return
    let active = true
    void api.listRunPage(new URLSearchParams({ page: "1", page_size: "5" })).then(value => {
      if (active) setRuns(value.items)
    }).catch(() => {
      if (active) setRunsFailed(true)
    })
    return () => { active = false }
  }, [canReadRuns, user?.id])

  const readyTeams = catalog?.trees.filter(tree => tree.ready) ?? []
  const readyTeamIds = new Set(readyTeams.map(team => team.id))
  const teamDetails = new Map(teamLibrary.map(team => [team.id, team]))
  const dashboardTeams = [...readyTeams, ...teamLibrary.filter(team => !readyTeamIds.has(team.id) && team.status === "draft")].slice(0,8)
  const currentRun = runs?.find(run => run.status === "running" || run.status === "pending")

  return (
    <div className="studio-dashboard approved-home">
      <section className="dashboard-hero tech-interactive" aria-labelledby="dashboard-title">
        <WinterStage scene="home" />
        <div className="dashboard-hero-copy">
          <h1 id="dashboard-title">{t(seasonal ? "christmas.homeTitle" : "phase42.homeTitle")}</h1>
          <p>{t("phase41.homeHelp")}</p>
          <p className="sr-only">{t("workspace.welcome", { name: user?.username })}</p>
          <div className="approved-hero-actions">
            {canArchitect && <Link to={architectUrl} className="motion-button approved-action-primary"><Sparkles size={16} aria-hidden="true" />{t("phase42.createTeam")}</Link>}
            <Link to="/chat" className="motion-button approved-action-secondary"><MessageCircle size={16} aria-hidden="true" />{t("workspace.openChat")}</Link>
            <Link to="/chat?layout=chat-first" className="motion-button approved-action-secondary">{t("chatFirst.tryPreview")}<ArrowUpRight size={15} aria-hidden="true"/></Link>
          </div>
        </div>
        {!seasonal && <>
          <TechnologyArt kind="neural" location="home-hero-edge" className="tech-home-edge" ambient />
          <SignatureField scene="awakening" />
          <div className="dashboard-hero-art" aria-hidden="true"><HomeBloom /></div>
        </>}
      </section>

      <div className="dashboard-content" data-has-activity={canReadProviders || canReadRuns}>
        <section className="dashboard-teams tech-section tech-interactive" aria-labelledby="studio-ready-teams">
          <TechnologyArt kind="neural" location="home-team-band" className="tech-corner" ambient />
          <header className="dashboard-section-heading">
            <div><h2 id="studio-ready-teams">{t("phase42.yourTeams")}</h2><p>{t(canArchitect ? "dashboardUx.teamChoices" : "workspace.treeHelp")}</p></div>
            {canArchitect && <Link className="dashboard-text-link" to="/trees">{t("phase4.manageTrees")}<ArrowUpRight aria-hidden="true" /></Link>}
          </header>
          {error ? (
            <p className="dashboard-empty" role="alert">{t("workspace.loadError")} <button className="dashboard-text-link" type="button" onClick={() => void reload()}>{t("workspace.retry")}</button></p>
          ) : !catalog ? (
            <p className="dashboard-empty" role="status">{t("workspace.loading")}</p>
          ) : dashboardTeams.length ? (
            <ul className="dashboard-team-list">{dashboardTeams.map(team => {
              const detail = teamDetails.get(team.id)
              const ready = readyTeamIds.has(team.id)
              const status = detail?.status ?? "ready"
              return <li key={team.id}>
                <Link className="dashboard-team-tile tech-section tech-interactive" to={ready ? `/chat?tree=${encodeURIComponent(team.id)}` : `/trees/${team.id}`}>
                  <TechnologyArt kind="neural" location="home-team-tile" seed={team.id} className="tech-corner" />
                  <span className="dashboard-team-map" aria-hidden="true">
                    {detail ? <TeamGlyph managers={detail.managers_count} specialists={detail.specialists_count} /> : <Network size={21} />}
                  </span>
                  <span className="dashboard-team-name">
                    <strong title={team.name}>{team.name}</strong>
                    <span title={team.description || undefined}>{team.description || t("trees.noDescription")}</span>
                  </span>
                  <span className="dashboard-team-meta"><Badge variant={ready ? "success" : "secondary"}>{t(`status.${status}`)}</Badge>{detail && <small>v{detail.version_number}</small>}</span>
                  <ArrowUpRight className="dashboard-team-arrow" aria-hidden="true" />
                </Link>
              </li>
            })}</ul>
          ) : (
            <p className="dashboard-empty">{t(catalog.access_status ? `userAccess.empty.${catalog.access_status}` : "workspace.noTrees")}{" "}
              {canArchitect ? <Link className="dashboard-text-link" to={architectUrl}>{t("architect.open")}</Link> : <button className="dashboard-text-link" type="button" onClick={() => void reload()}>{t("workspace.retry")}</button>}
            </p>
          )}
        </section>

        {(canReadProviders || canReadRuns) && <div className="dashboard-activity">
          {canReadProviders && <section className="dashboard-panel tech-section" aria-labelledby="dashboard-provider-readiness">
            <TechnologyArt kind="signal" location="home-provider-panel" className="tech-corner" ambient />
            <header className="dashboard-panel-heading">
              <h2 id="dashboard-provider-readiness"><Plug aria-hidden="true" />{t("phase42.providerReady")}</h2>
              <Link className="dashboard-text-link" to="/providers">{providers?.length === 0 ? t("onboarding.providerAction") : t("nav.providers")}<ArrowUpRight aria-hidden="true" /></Link>
            </header>
            {providerFailed ? <p className="dashboard-empty" role="status">{t("workspace.loadError")}</p> : providers ? (
              <dl className="dashboard-readiness">
                <div><dt>{t("phase42.connections")}</dt><dd>{providers.filter(provider => provider.status === "connected").length}<small> / {providers.length}</small></dd></div>
                <div><dt>{t("phase42.qualifiedModels")}</dt><dd>{providers.reduce((total, provider) => total + provider.models_count, 0)}</dd></div>
              </dl>
            ) : <p className="dashboard-empty" role="status">{t("workspace.loading")}</p>}
          </section>}

          {canReadRuns && <section className="dashboard-panel tech-section" aria-labelledby="studio-recent-runs">
            <TechnologyArt kind="telemetry" location="home-run-panel" className="tech-corner" ambient />
            <header className="dashboard-panel-heading">
              <h2 id="studio-recent-runs"><Activity aria-hidden="true" />{t("phase4.recentRuns")}</h2>
              <Link className="dashboard-text-link" to="/executions">{t("nav.runs")}<ArrowUpRight aria-hidden="true" /></Link>
            </header>
            {currentRun && <Link className="dashboard-run-active" to={`/executions/${currentRun.id}`}>
              <span><small>{t("phase41.activeWork")}</small><strong>{currentRun.tree_name}</strong></span><RunStatusBadge {...currentRun} />
            </Link>}
            {runsFailed ? <p className="dashboard-empty" role="status">{t("phase4.runsUnavailable")}</p> :
              !runs ? <p className="dashboard-empty" role="status">{t("workspace.loading")}</p> :
              !runs.length ? <p className="dashboard-empty">{t("phase4.runsEmpty")}</p> :
              <ul className="dashboard-run-list">{runs.filter(run => currentRun?.id !== run.id).map(run => (
                <li key={run.id}><Link to={`/executions/${run.id}`}><span className="studio-row-copy"><strong title={run.tree_name}>{run.tree_name}</strong><small>{new Date(run.started_at).toLocaleString(i18n.language)}</small></span><RunStatusBadge {...run} /></Link></li>
              ))}</ul>}
          </section>}
        </div>}

        <section className="dashboard-apps tech-section" aria-labelledby="studio-dashboard-apps">
          <TechnologyArt kind="layers" location="home-app-section" className="tech-corner" />
          <div className="dashboard-section-heading">
            <h2 id="studio-dashboard-apps">{t("workspace.appsTitle")}</h2>
            <Link className="dashboard-text-link" to="/apps">{t("workspace.allApps")}<ArrowRight aria-hidden="true" /></Link>
          </div>
          <WorkspaceApps download={catalog?.cli_download} />
        </section>
      </div>
    </div>
  )
}

export function AppsPage() {
 const {t} = useTranslation(); const {catalog,error,reload} = useWorkspaceCatalog()
 return <div className="user-workspace"><header className="user-page-heading tech-section"><TechnologyArt kind="layers" location="apps-heading" className="tech-corner" ambient /><h1>{t("workspace.appsTitle")}</h1><p>{t("workspace.appsSubtitle")}</p></header><WorkspaceApps download={catalog?.cli_download}/>{error && <p role="alert" className="user-inline-notice">{t("workspace.loadError")} <button onClick={() => void reload()}>{t("workspace.retry")}</button></p>}<section className="user-install-guide"><TerminalTitle/><h2>{t("workspace.installTitle")}</h2><p>{t("workspace.installHelp")}</p><ol><li>{t("workspace.installStep1")}</li><li>{t("workspace.installStep2")} <code>python -m pip install .</code></li><li>{t("workspace.installStep3")} <Link to="/account?section=api-keys">API Keys</Link></li><li><code>agenttree --base-url http://localhost:8000</code></li></ol><p className="text-sm text-muted-foreground">{t("workspace.localNote")}</p></section></div>
}
function TerminalTitle(){return <span className="user-eyebrow">AGENTTREE CLI · PYTHON 3.10+</span>}
