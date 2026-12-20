import { useState } from "react"
import { useSearchParams } from "react-router-dom"
import { RefreshCw } from "lucide-react"
import { useTranslation } from "react-i18next"
import { TechnologyArt } from "@/components/technology/technology-art"
import { PageHeader } from "@/components/page-header"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { creationUrl } from "@/lib/creation-navigation"
import { sampleState, useMonitor, workload } from "@/components/monitor/monitor-data"
import { InfrastructureMap, ProviderNetwork, Recovery, Workload } from "@/components/monitor/monitor-visuals"
import { ProductMetrics } from "@/components/product-metrics"
import { ProviderStability } from "@/components/monitor/provider-stability"
import { Select } from "@/components/ui/select"
import { ObservedJobs, ObservedRunHistory } from "@/components/monitor/monitor-history"
import { MonitorTeams } from "@/components/monitor/monitor-teams"
import "@/components/monitor/monitor.css"

export function SystemHealthPage() {
  const {t,i18n} = useTranslation()
  const [hours, setHours] = useState("24")
  const [params, setParams] = useSearchParams()
  const views = ["overview", "runtime", "providers", "infrastructure", "history"] as const
  const view = views.find(value => value === params.get("view")) ?? "overview"
  const [autoRefresh, setAutoRefresh] = useState(true)
  const {snapshot,teams,runs,limited,failed,loading,now,refresh} = useMonitor(hours, autoRefresh, view === "runtime")
  const jobUrl = (id: string) => creationUrl("/trees/new/architect", "health", {job: id})
  const health = snapshot?.infrastructure
  const monitor = snapshot?.monitor
  const {timestamp,stale} = sampleState(snapshot,failed,now)
  const number = (value?: number | null) => value == null || !Number.isFinite(value) ? t("systemMonitor.unknown") : value.toLocaleString(i18n.language)
  const date = (value?: string | null) => value ? new Date(value).toLocaleString(i18n.language) : t("systemMonitor.unknown")
  const system = failed ? "unavailable" : health?.status === "ok" && monitor?.worker?.accepting !== false ? "operational" : health ? "degraded" : "unknown"
  const totals = monitor?.history?.hours === Number(hours) ? monitor.history.totals : undefined
  const measured = monitor?.runtime
  const activeCount = measured && (measured.runs_active + measured.architect_active + measured.qualification_active)
  const queuedCount = measured && (measured.runs_pending + measured.architect_queued + (measured.qualification_queued ?? 0))
  const total = (totals?.completed ?? 0) + (totals?.failed ?? 0)
  const ratio = totals && total > 0 ? new Intl.NumberFormat(i18n.language, { style: "percent", maximumFractionDigits: 1 }).format(totals.completed / total) : null
  return <div className="orbit-health approved-health intelligence-monitor global-observatory space-y-5">
    <PageHeader title={t("observatory.title")} description={t("monitor44.description")} action={
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex min-h-9 items-center gap-2 rounded-md border border-border bg-card px-3 text-sm">
          <input type="checkbox" checked={autoRefresh} onChange={event => setAutoRefresh(event.target.checked)} />
          {t("observatory.autoRefresh")}
        </label>
        <Select aria-label={t("observatory.range")} value={hours} onChange={event => setHours(event.target.value)}>
          {["1", "24", "168", "720"].map(value => <option key={value} value={value}>{t(`observatory.ranges.${value}`)}</option>)}
        </Select>
        <Button variant="outline" onClick={refresh} disabled={loading}><RefreshCw className="size-4" />{t("dashboard.refresh")}</Button>
      </div>
    } />
    <nav className="product-navigation" aria-label={t("observatory.title")}>
      {views.map(key => <button key={key} type="button" aria-pressed={view === key}
        onClick={() => setParams(key === "overview" ? {} : { view: key })}>{t(`globalProduct.monitorViews.${key}`)}</button>)}
    </nav>
    <div className="monitor-hero" data-system={system} data-stale={stale}>
      <TechnologyArt kind="neural" location="monitor-ambient" ambient />
      <div><span>{t("monitor44.system")}</span><strong><i aria-hidden="true" />{t(`monitor44.${system}`)}</strong></div>
      <div><span>{t("monitor44.workload")}</span><strong>{t(`monitor44.${stale ? "unknown" : workload(snapshot)}`)}</strong></div>
      <div><span>{t("monitor44.sample")}</span><strong>{Number.isFinite(timestamp) ? date(monitor?.observed_at) : t("systemMonitor.unknown")}</strong>
        {stale && <small>{t("monitor44.stale")}</small>}</div>
      {monitor && <div><span>{t("observatory.providerAvailability")}</span><strong>
        {stale ? number(null) : `${number(monitor.providers.filter(provider => provider.status === "connected").length)} / ${number(monitor.providers.length)}`}
      </strong></div>}
    </div>
    {failed && <p role="alert" className="monitor-note">{t("systemMonitor.loadError")}</p>}
    {loading && !snapshot ? <Skeleton className="h-64" /> : <>
      {view === "overview" && <section className="product-panel">
        <h2 className="product-section-title">{t("globalProduct.overviewKPIs")}</h2>
        <p className="monitor-note">{t("globalProduct.kpiScope", { hours })}</p>
        <ProductMetrics entries={[
          {label: t("globalProduct.metrics.active"), value: number(stale ? null : activeCount)},
          {label: t("globalProduct.metrics.queued"), value: number(stale ? null : queuedCount)},
          {label: t("globalProduct.metrics.completed"), value: number(totals?.completed)},
          {label: t("globalProduct.metrics.failed"), value: number(totals?.failed)},
          {label: t("globalProduct.successRate"), value: ratio ?? t("systemMonitor.unknown")},
          {label: t("globalProduct.metrics.p95"), value: number(stale ? null : monitor?.components?.api.p95)},
        ]} />
      </section>}
      <div className="monitor-grid">
        {view === "infrastructure" && health && <InfrastructureMap health={health} monitor={stale ? undefined : monitor} number={number} />}
        {(view === "overview" || view === "runtime") && <Workload monitor={stale ? undefined : monitor} number={number} />}
        {(view === "overview" || view === "runtime") && <ObservedJobs monitor={monitor} stale={stale} date={date} jobUrl={jobUrl} />}
        {(view === "overview" || view === "history") &&
          <ObservedRunHistory sample={monitor?.history} hours={hours} loading={loading} stale={stale} />}
        {view === "runtime" && <MonitorTeams teams={teams} runs={runs} limited={limited} stale={stale} />}
        {(view === "overview" || view === "providers") &&
          <ProviderStability sample={monitor?.provider_history?.hours === Number(hours) ? monitor.provider_history : undefined} stale={stale} />}
        {view === "providers" && <ProviderNetwork monitor={monitor} number={number} date={date} />}
        {(view === "overview" || view === "history") && <Recovery monitor={monitor} number={number} date={date} jobUrl={jobUrl} />}
      </div>
    </>}
  </div>
}
