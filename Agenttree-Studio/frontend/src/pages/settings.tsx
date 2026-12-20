import { ThemeToggle } from "@/components/theme-toggle"
import { CheckCircle2, Database, Languages, RefreshCw, Server, TriangleAlert, Waypoints } from "lucide-react"
import { Link } from "react-router-dom"
import { useCallback, useEffect, useState } from "react"
import { useTranslation } from "react-i18next"

import { Notice } from "@/components/notice"
import { PageHeader } from "@/components/page-header"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { CardTitle } from "@/components/ui/card"
import { Select } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { api, type SystemHealth } from "@/lib/api"

import { useAuth } from "@/auth"
import { ExperienceSettings } from "@/components/experience-settings"
import { RuntimeSettings } from "@/components/runtime-settings"

export function SettingsPage() {
  const { user } = useAuth()
  const params = new URLSearchParams(window.location.search)
  const targetScope = params.get("scope") ?? "system"
  const targetControl = params.get("control") ?? ""
  const { t, i18n } = useTranslation()
  const tabParam = params.get("tab")
  const [tab, setTab] = useState<"policy" | "environment" | "learning">(tabParam === "learning" || tabParam === "environment" ? tabParam : "policy")
  const [health, setHealth] = useState<SystemHealth | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try { setHealth(await api.getSystemHealth()) }
    catch { setError(t("errors.network")) }
    finally { setLoading(false) }
  }, [t])
  useEffect(() => { if (tab === "environment" || !user?.is_admin) void load() }, [tab, user?.is_admin, load])

  return <div className="operational-page settings-workspace space-y-5">
    <PageHeader title={t("settings.title")} description={t("settings.description")} />
    <div className="orbit-settings-switch" aria-label={t("settings.title")}>
      {(["policy", "environment", "learning"] as const).filter(id => id === "environment" || user?.is_admin).map(id =>
        <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}>{t(id === "policy" ? "phase41.runtime" : id === "learning" ? "experience.title" : "phase41.environment")}</button>)}
    </div>
    <div hidden={tab !== "environment" && Boolean(user?.is_admin)} className="orbit-settings-environment">
    <section className="appearance-settings"><h2 className="text-sm font-semibold">{t("christmas.appearance")}</h2><ThemeToggle /></section>
    <section className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4"><div><CardTitle className="flex items-center gap-2"><Languages className="size-4" />{t("settings.language")}</CardTitle><p className="mt-1 text-sm text-muted-foreground">{t("settings.languageHelp")}</p></div><div className="w-56"><Select aria-label={t("settings.language")} value={i18n.language.startsWith("th") ? "th" : "en"} onChange={event => void i18n.changeLanguage(event.target.value)}><option value="en">{t("settings.english")}</option><option value="th">{t("settings.thai")}</option></Select></div></section>
    <section className="space-y-3" aria-labelledby="health-heading"><div className="flex flex-wrap items-end justify-between gap-3"><div><h2 id="health-heading" className="text-sm font-semibold">{t("settings.systemHealth")}</h2><p className="mt-1 text-sm text-muted-foreground">{t("settings.systemHealthHelp")}</p></div><div className="flex flex-wrap items-center gap-2">{user?.is_admin && <Link to="/system-health" className="text-sm font-medium text-primary">{t("nav.systemHealth")}</Link>}<Button variant="outline" onClick={() => void load()} disabled={loading}><RefreshCw className={loading ? "size-4 animate-spin" : "size-4"} />{t("settings.refresh")}</Button></div></div>
      {error ? <Notice tone="error" message={error} onDismiss={() => setError(null)} /> : null}
      {loading ? <Skeleton className="h-40 w-full" /> : health ? <><div className={`flex items-center gap-3 rounded-md border px-3 py-2 ${health.status === "ok" ? "border-success/25 bg-success-subtle" : "border-warning/25 bg-warning-subtle"}`}>{health.status === "ok" ? <CheckCircle2 className="size-5 text-success" /> : <TriangleAlert className="size-5 text-warning" />}<p className="font-medium">{t(health.status === "ok" ? "settings.healthy" : "settings.degraded")}</p></div><details className="environment-health-detail"><summary>{t("refinement.advanced")}</summary><div className="resource-list border-border bg-card px-3"><HealthCard icon={Server} title={t("settings.studioApi")} available={health.studio_api.available} detail={`v${health.backend_version}`} /><HealthCard icon={Waypoints} title={t("settings.agenttree")} available={health.agenttree.available} detail={health.agenttree.version ? `v${health.agenttree.version}` : "—"} /><HealthCard icon={Database} title={t("settings.database")} available={health.database.available} detail={health.database.detail ?? "—"} /><HealthCard icon={Database} title={t("settings.migrations")} available={health.migrations.up_to_date} detail={t("settings.currentRevision", { current: health.migrations.current ?? "—", head: health.migrations.head ?? "—" })} /></div><div className="grid gap-3 border-t border-border pt-3 sm:grid-cols-3"><Fact label={t("settings.backendVersion")} value={health.backend_version} /><Fact label={t("settings.frontendVersion")} value={health.frontend_version} /><Fact label={t("settings.runtime")} value={`${health.runtime.platform} · Python ${health.runtime.python_version}`} /></div></details></> : null}
    </section></div>
    {user?.is_admin && <div hidden={tab !== "policy"}><RuntimeSettings key={`${targetScope}:${targetControl}`} targetScope={targetScope} targetControl={targetControl} /></div>}
    {user?.is_admin && tab === "learning" && <ExperienceSettings targetControl={targetControl} />}
  </div>
}

function HealthCard({ icon: Icon, title, available, detail }: { icon: typeof Server; title: string; available: boolean; detail: string }) {
  return <div className="flex items-center justify-between gap-4 py-3"><div className="flex min-w-0 items-start gap-3"><Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" /><div><p className="font-medium">{title}</p><p className="mt-1 break-words text-xs text-muted-foreground">{detail}</p></div></div><Badge variant={available ? "success" : "destructive"}>{available ? "OK" : "Error"}</Badge></div>
}
function Fact({ label, value }: { label: string; value: string }) { return <div><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 break-words text-sm font-medium">{value}</p></div> }
