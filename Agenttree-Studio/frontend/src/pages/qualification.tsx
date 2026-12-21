import { WinterLoader } from "@/components/christmas/winter-art"
import { SignatureField } from "@/components/motion/signature-field"
import { TechnologyArt } from "@/components/technology/technology-art"
import { DiscoveryScanner } from "@/components/motion/creative-scenes"
import { qualificationMotion } from "@/components/motion/operational-states"
import { ActivityProgress } from "@/components/activity-progress"
import { useEffect, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { CircleCheck, CircleX, Pause, Play, RefreshCw, ServerCog, Sparkles } from "lucide-react"

import { PageHeader } from "@/components/page-header"
import { useChatFirst } from "@/components/chat-first/experience"
import { ChatFirstSkeleton } from "@/components/chat-first/loading-skeleton"
import { Button } from "@/components/ui/button"
import { api, type ProviderConnection, type QualificationJob } from "@/lib/api"

const active = new Set(["queued", "connecting", "discovering", "running", "waiting", "pausing", "stopping"])

export function QualificationPage() {
  const { t, i18n } = useTranslation()
  const chatFirst = useChatFirst()
  const { providerId = "" } = useParams()
  const navigate = useNavigate()
  const [provider, setProvider] = useState<ProviderConnection | null>(null)
  const [job, setJob] = useState<QualificationJob | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState("")
  const [clock, setClock] = useState(Date.now)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let disposed = false
    let timer: ReturnType<typeof setTimeout>
    async function read() {
      try {
        const [status, owner] = await Promise.all([api.qualificationJob(providerId), api.getProvider(providerId)])
        if (disposed) return
        setJob(status)
        setProvider(owner)
        setProblem("")
        setClock(Date.now())
      } catch {
        if (!disposed) setProblem(t("phase34.readError"))
      }
      if (!disposed) timer = setTimeout(read, 1000)
    }
    void read()
    return () => { disposed = true; clearTimeout(timer) }
  }, [providerId, revision, t])

  useEffect(() => {
    if (job?.state !== "completed" || !job.finished || Date.now() - Date.parse(job.finished) > 6000) return
    const timer = setTimeout(() => navigate(`/providers?focus=${providerId}`, { replace: true }), 4500)
    return () => clearTimeout(timer)
  }, [job?.id, job?.state, job?.finished, navigate, providerId])

  async function action(work: () => Promise<unknown>) {
    setBusy(true)
    try { await work(); setRevision(n => n+1) }
    catch (error) { setProblem(error instanceof Error ? error.message : t("phase34.readError")) }
    finally { setBusy(false) }
  }

  const running = !!job && active.has(job.state)
  const beforeInventory = !job?.phase || job.phase === "connecting" || job.phase === "discovering"
  const fraction = !beforeInventory && job && job.total > 0 ? job.completed / job.total : undefined
  const motion = qualificationMotion(job)
  const retrySeconds = job?.retry_at ? Math.ceil((Date.parse(job.retry_at) - clock) / 1000) : 0
  const StateIcon = motion === "completed" ? CircleCheck : motion === "failed" ? CircleX : ServerCog
  const elapsed = job ? Math.max(0, Math.round(((job.finished ? Date.parse(job.finished) : clock) - Date.parse(job.started))/1000)) : 0
  const displayTime = (date: string) => new Date(date).toLocaleTimeString(i18n.language)
  const counts: Record<string, number | undefined> = job ? {
    inventory: job.inventory, eligible: job.eligible, skipped: job.skipped, completed: job.completed,
    qualified: job.outcomes?.qualified, limited: job.outcomes?.limited, unavailable: job.outcomes?.unavailable,
    deferred: job.deferred, remaining: job.remaining, unresolved: job.outcomes?.unresolved,
  } : {}
  const percent = fraction !== undefined ? Math.round(fraction * 100) : null
  const progressTone: "default" | "warning" | "danger" | "success" =
    motion === "failed"
      ? "danger"
      : motion === "completed"
        ? "success"
        : job?.state === "waiting" || job?.state === "paused"
          ? "warning"
          : "default"

  if (chatFirst) {
    const providerStatusTone =
      provider?.status === "connected"
        ? "success"
        : provider?.status === "error"
          ? "danger"
          : "neutral"
    const secondaryCounts = ([
      ["eligible", counts.eligible],
      ["skipped", counts.skipped],
      ["completed", counts.completed],
      ["deferred", counts.deferred],
      ["unresolved", counts.unresolved],
    ] as const).filter(([, count]) => count !== undefined)
    const unavailableTotal = (counts.unavailable ?? 0) + (counts.limited ?? 0)
    const showKpis = Boolean(job && !beforeInventory)

    return (
      <div className="cf-page cf-provider-page cf-qual-page space-y-5">
        <header className="cf-qual-header">
          <div className="cf-qual-header-title">
            <h1>{t("phase34.title")}</h1>
            <div className="cf-qual-header-meta">
              <span className="cf-qual-provider-pill">{provider?.name || t("phase34.loading")}</span>
              {provider && (
                <span className="cf-status-pill" data-tone={providerStatusTone}>
                  <span className="cf-live-dot" data-tone={providerStatusTone === "success" ? "success" : providerStatusTone === "danger" ? "danger" : "neutral"} aria-hidden="true" />
                  {t(provider.status === "disabled" ? "chatFirst.providerDisabled" : `providers.status.${provider.status}`, { defaultValue: provider.status })}
                </span>
              )}
            </div>
          </div>
        </header>

        {!job && !provider && !problem ? (
          <ChatFirstSkeleton />
        ) : (
          <section className="cf-qualification-job cf-qual-shell" data-motion-state={motion}>
            <div className="cf-qual-spotlight" data-tone={progressTone}>
              <div className="cf-qual-spotlight-head">
                <div className="cf-qual-state-lockup">
                  <span className="cf-qual-icon-halo" data-tone={progressTone} aria-hidden="true">
                    <StateIcon key={motion} className="size-5" />
                  </span>
                  <div className="min-w-0">
                    <div className="cf-qual-state-row">
                      {running && <span className="cf-live-dot" data-tone={progressTone === "warning" ? "warning" : "active"} aria-hidden="true" />}
                      <h2 role="status">{job ? t(`phase34.state_${job.state}`) : t("phase34.noJob")}</h2>
                    </div>
                    {job && (
                      <p className="cf-qual-timing cf-tabular">
                        {t("phase34.timing", { elapsed, completed: job.completed, total: job.total })}
                      </p>
                    )}
                  </div>
                </div>
                {job && (
                  <div className="cf-qual-spotlight-stat cf-tabular">
                    {percent !== null ? (
                      <span className="cf-qual-percent">{percent}%</span>
                    ) : running ? (
                      <span className="cf-qual-percent-label">{t("chatFirst.qualScanning")}</span>
                    ) : null}
                  </div>
                )}
              </div>

              {running && (
                fraction === undefined
                  ? <ActivityProgress label={t("phase34.title")} tone={progressTone} />
                  : job.total > 0
                    ? <ActivityProgress label={t("phase34.title")} value={job.completed} total={job.total} tone={progressTone} />
                    : null
              )}

              {job?.current && (
                <div className="cf-qual-active-model">
                  <Sparkles size={14} aria-hidden="true" />
                  <span className="cf-qual-active-label">{t("chatFirst.qualActiveModel")}</span>
                  <strong key={job.current} className="break-all">
                    {job.current}
                    {job.probe ? ` · ${t(`compatibility.checks.${job.probe}`, { defaultValue: job.probe })}` : ""}
                  </strong>
                </div>
              )}

              {job?.state === "waiting" && <p className="cf-qual-banner" data-tone="warning">{t("phase34.autoWait")}</p>}
              {job?.reason && (
                <p className="cf-qual-banner" data-tone={motion === "failed" ? "danger" : "neutral"}>
                  {t(`compatibility.reasons.${job.reason}`, { defaultValue: t(`phase34.reason_${job.reason}`, { defaultValue: job.reason }) })}
                </p>
              )}
              {job?.retry_at && running && (
                <p className="cf-qual-banner cf-tabular" data-tone="warning">
                  {t("phase34.retry", { time: displayTime(job.retry_at), attempt: job.retry_attempt ?? 0 })}
                  {retrySeconds > 0 && <span className="motion-cooldown">{t("motion.cooldown", { seconds: retrySeconds })}</span>}
                </p>
              )}
            </div>

            {showKpis && (
              <>
                <dl className="cf-qual-kpi-grid" aria-label={t("phase34.title")}>
                  <div className="cf-qual-kpi" data-tone="success">
                    <dt>{t("phase34.count_qualified")}</dt>
                    <dd className="cf-tabular">{counts.qualified ?? 0}</dd>
                  </div>
                  <div className="cf-qual-kpi" data-tone={running ? "warning" : "neutral"}>
                    <dt>{t("phase34.count_remaining")}</dt>
                    <dd className="cf-tabular">{counts.remaining ?? 0}</dd>
                  </div>
                  <div className="cf-qual-kpi" data-tone="neutral">
                    <dt>{t("phase34.count_inventory")}</dt>
                    <dd className="cf-tabular">{counts.inventory ?? 0}</dd>
                  </div>
                  <div className="cf-qual-kpi" data-tone={unavailableTotal > 0 ? "danger" : "neutral"}>
                    <dt>{t("chatFirst.qualUnavailableLimited")}</dt>
                    <dd className="cf-tabular">
                      {unavailableTotal}
                      {(counts.limited ?? 0) > 0 && (
                        <small>{t("phase34.count_limited")}: {counts.limited}</small>
                      )}
                    </dd>
                  </div>
                </dl>

                {secondaryCounts.length > 0 && (
                  <details className="cf-qual-breakdown">
                    <summary>{t("chatFirst.qualBreakdown")}</summary>
                    <dl className="cf-qual-breakdown-grid">
                      {secondaryCounts.map(([label, count]) => (
                        <div key={label} className="cf-qual-chip">
                          <dt>{t(`phase34.count_${label}`)}</dt>
                          <dd className="cf-tabular">{count}</dd>
                        </div>
                      ))}
                    </dl>
                  </details>
                )}
              </>
            )}

            {!!job?.recent?.length && (
              <details className="cf-qual-breakdown">
                <summary>{t("phase34.recent")}</summary>
                <ul className="cf-qual-recent-list">
                  {job.recent.map(row => (
                    <li className="motion-result break-all" key={row.model + row.outcome}>
                      {row.outcome === "qualified" && <CircleCheck size={14} className="shrink-0 text-success" aria-hidden="true" />}
                      {row.outcome === "unavailable" && <CircleX size={14} className="shrink-0 text-destructive" aria-hidden="true" />}
                      <span className="font-medium">{row.model}</span>
                      <span className="text-muted-foreground">· {t(`phase34.count_${row.outcome}`)}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}

            {problem && <p role="alert" className="cf-qual-banner" data-tone="danger">{problem}</p>}

            <footer className="cf-qual-actions">
              <div className="cf-qual-actions-primary">
                {running && job?.state !== "pausing" && job?.state !== "stopping" && (
                  <>
                    <Button variant="outline" size="sm" disabled={busy} onClick={() => void action(() => api.pauseProviderQualification(providerId))}>
                      <Pause size={14} aria-hidden="true" />{t("phase34.pause")}
                    </Button>
                    <Button variant="outline" size="sm" disabled={busy} onClick={() => void action(() => api.stopProviderQualification(providerId))}>
                      {t("phase34.cancel")}
                    </Button>
                  </>
                )}
                {job?.state === "paused" && (
                  <>
                    <Button size="sm" disabled={busy || provider?.status === "disabled"} onClick={() => void action(() => api.resumeProviderQualification(providerId))}>
                      <Play size={14} aria-hidden="true" />{t("phase34.resume")}
                    </Button>
                    <Button variant="outline" size="sm" disabled={busy} onClick={() => void action(() => api.stopProviderQualification(providerId))}>
                      {t("phase34.cancel")}
                    </Button>
                  </>
                )}
                {!running && job?.state !== "paused" && provider && (
                  <Button size="sm" disabled={busy || provider.status === "disabled"} onClick={() => void action(() => api.onboardProvider(providerId, provider.status !== "connected"))}>
                    <RefreshCw size={14} aria-hidden="true" />{t("phase34.start")}
                  </Button>
                )}
              </div>
              <Link className="cf-qual-back-link" to={`/providers?focus=${providerId}`}>
                {t(running ? "phase34.background" : "phase34.back")}
              </Link>
            </footer>
          </section>
        )}
      </div>
    )
  }

  return <div className="orbit-qualification space-y-5">
    <PageHeader title={t("phase34.title")} description={provider?.name || t("phase34.loading")} />
    <section className="studio-job-panel orbit-qualification-job"><div className="orbit-scan-stage tech-station" data-winter-state={motion}>
      <TechnologyArt kind="circuit" location="qualification-grid" className="tech-station-top" ambient />
      <TechnologyArt kind="signal" location="qualification-channel" className="tech-station-bottom" ambient />
        <div className="motion-scan-visual">
          <WinterLoader scene="qualification" />
          <SignatureField scene="verification" repeat={running} /><DiscoveryScanner running={running} state={motion} fraction={fraction} />
        </div>
        {fraction !== undefined && job && <strong><span className="motion-count" key={job.completed}>{job.completed}</span> <small>/ {job.total}</small></strong>}
      </div><div className="orbit-scan-details tech-section space-y-4">
      <TechnologyArt kind="telemetry" location="qualification-details" className="tech-corner" ambient />
      <div className="flex gap-3">
        <StateIcon key={motion} className="motion-reveal mt-1 size-7 shrink-0 text-primary" aria-hidden="true" />
        <div>
          <h2 className="text-lg font-semibold" role="status">{job ? t(`phase34.state_${job.state}`) : t("phase34.noJob")}</h2>
          {provider && <p className="text-sm text-muted-foreground">{t(provider.status === "disabled" ? "chatFirst.providerDisabled" : `providers.status.${provider.status}`, {defaultValue:provider.status})}</p>}
        </div>
      </div>
      {running && (fraction === undefined ? <ActivityProgress label={t("phase34.title")} />
        : job.total > 0 ? <ActivityProgress label={t("phase34.title")} value={job.completed} total={job.total} /> : null)}
      {job && <div className="space-y-2 text-sm">
        <p>{t("phase34.timing", {elapsed, completed:job.completed, total:job.total})}</p>
        {job.current && <p key={job.current} className="motion-reveal break-all font-medium">{job.current} {job.probe && `· ${t(`compatibility.checks.${job.probe}`, {defaultValue:job.probe})}`}</p>}
        {job.state === "waiting" && <p className="text-warning">{t("phase34.autoWait")}</p>}
        {job.reason && <p>{t(`compatibility.reasons.${job.reason}`, {defaultValue:t(`phase34.reason_${job.reason}`, {defaultValue:job.reason})})}</p>}
        {job.retry_at && running && <p>{t("phase34.retry", {time:displayTime(job.retry_at), attempt:job.retry_attempt ?? 0})}
          {retrySeconds > 0 && <span className="motion-cooldown">{t("motion.cooldown", {seconds:retrySeconds})}</span>}
        </p>}
        {!beforeInventory && <dl className="grid grid-cols-2 gap-2 rounded-lg bg-muted/60 p-3 sm:grid-cols-3">
          {Object.entries(counts).filter(([,count])=>count !== undefined).map(([label,count])=><div key={label}>
            <dt className="text-xs text-muted-foreground">{t(`phase34.count_${label}`)}</dt><dd className="text-lg tabular-nums">{count}</dd>
          </div>)}
        </dl>}
        {!!job.recent?.length && <details className="motion-expand">
          <summary className="cursor-pointer">{t("phase34.recent")}</summary>
          <ul className="mt-2 space-y-1">{job.recent.map(row=><li className="motion-result break-all" key={row.model + row.outcome}>
            {row.outcome === "qualified" && <CircleCheck size={14} className="mr-1 inline text-success" aria-hidden="true" />}
            {row.outcome === "unavailable" && <CircleX size={14} className="mr-1 inline text-destructive" aria-hidden="true" />}
            {row.model} · {t(`phase34.count_${row.outcome}`)}</li>)}</ul>
        </details>}
      </div>}
      {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
      <div className="flex flex-wrap gap-2">
        {running && job?.state !== "pausing" && job?.state !== "stopping" && <>
          <Button variant="outline" disabled={busy} onClick={()=>void action(()=>api.pauseProviderQualification(providerId))}>{t("phase34.pause")}</Button>
          <Button variant="outline" disabled={busy} onClick={()=>void action(()=>api.stopProviderQualification(providerId))}>{t("phase34.cancel")}</Button>
        </>}
        {job?.state === "paused" && <>
          <Button disabled={busy || provider?.status === "disabled"} onClick={()=>void action(()=>api.resumeProviderQualification(providerId))}>{t("phase34.resume")}</Button>
          <Button variant="outline" disabled={busy} onClick={()=>void action(()=>api.stopProviderQualification(providerId))}>{t("phase34.cancel")}</Button>
        </>}
        {!running && job?.state !== "paused" && provider && <Button disabled={busy || provider.status === "disabled"} onClick={()=>void action(()=>api.onboardProvider(providerId, provider.status !== "connected"))}>{t("phase34.start")}</Button>}
        <Link className="inline-flex items-center rounded-md px-3 text-sm font-medium text-primary hover:underline" to={`/providers?focus=${providerId}`}>{t(running ? "phase34.background" : "phase34.back")}</Link>
      </div>
      </div>
    </section>
  </div>
}
