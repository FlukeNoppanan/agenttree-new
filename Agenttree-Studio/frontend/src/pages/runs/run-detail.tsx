import { PartialDeliveryNotice } from "@/components/live/partial-delivery-notice"
import { TechnologyArt } from "@/components/technology/technology-art"
import { MotionCheck, MotionWaves } from "@/components/motion/motion-feedback"
import { ProviderProgress } from "@/components/live/provider-progress"
import { HumanExecutionTrace } from "@/components/human-execution-trace"
import { ArrowLeft, Copy, XCircle } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { useLocation, useNavigate, useParams } from "react-router-dom"

import { ExecutionInspector } from "@/components/execution-inspector"
import { RunArtifacts } from "@/components/live/run-artifacts"
import { RunTimeline } from "@/components/live/run-timeline"
import { PlaygroundResult } from "@/components/playground-result"
import { Notice } from "@/components/notice"
import { RunStatusBadge, RunRecoveryNotice } from "@/components/run-status-badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { api, ApiError, type LiveArtifact, type LiveEvent, type LiveRun, type RunDetail, type TreeDetail } from "@/lib/api"
import { emptyLiveModel, openRunStream, reduceLive, type ConnectionState, type LiveModel } from "@/lib/run-live"
import { useIsAdmin } from "@/auth"

const terminal = new Set(["completed", "failed", "cancelled"])
const terminalEvents = new Set(["execution.completed", "execution.failed", "execution.cancelled"])
const sections = ["overview", "agents", "trace", "results", "metrics", "diagnostics"] as const
const ids = ["run-overview", "agent-execution", "execution-trace", "execution-result", "execution-metrics", "execution-diagnostics"]
const toLiveEvent = (event: RunDetail["trace"][number]): LiveEvent => ({
  sequence: event.sequence, type: event.event_type, agent_id: event.agent_id,
  agent_name: event.agent_name, payload: event.payload, created_at: event.created_at,
})
function metricNumbers(value: unknown, prefix = ""): Array<[string, number]> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return []
  return Object.entries(value).flatMap(([key, item]) => {
    const name = prefix ? `${prefix} · ${key.replaceAll("_", " ")}` : key.replaceAll("_", " ")
    if (typeof item === "number" && Number.isFinite(item)) return [[name, item] as [string, number]]
    if (item && typeof item === "object" && !Array.isArray(item) && prefix.length < 30) return metricNumbers(item, name)
    return []
  }).slice(0, 20)
}

export function RunDetailPage() {
  const admin = useIsAdmin()
  const { runId } = useParams()
  const { hash, search } = useLocation()
  const section = new URLSearchParams(search).get("section")
  const navigate = useNavigate()
  const { t, i18n } = useTranslation()
  const [run, setRun] = useState<LiveRun | null>(null)
  const [tree, setTree] = useState<TreeDetail | null>(null)
  const [legacy, setLegacy] = useState<RunDetail | null>(null)
  const [model, setModel] = useState<LiveModel>(emptyLiveModel)
  const [artifacts, setArtifacts] = useState<LiveArtifact[]>([])
  const [connection, setConnection] = useState<ConnectionState>("connecting")
  const [error, setError] = useState<string | null>(null)
  const [lostAccess, setLostAccess] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [rawResult, setRawResult] = useState(false)
  const [clock, setClock] = useState(Date.now())
  const cursor = useRef(0)
  const refresh = useRef<() => Promise<void>>(async () => {})
  const inspectorRef = useRef<HTMLDivElement | null>(null)
  const stickyHeadRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!runId) return
    let active = true
    let closeStream: (() => void) | null = null
    let currentStatus = "queued"
    let terminalLoad: Promise<void> | null = null
    let stateLoad: Promise<void> | null = null
    let artifactLoad: Promise<void> | null = null
    let deltaTimer: number | null = null
    let pendingDeltas: Parameters<typeof reduceLive>[1][] = []
    cursor.current = 0
    setModel(emptyLiveModel); setRun(null); setTree(null); setLegacy(null); setArtifacts([]); setLostAccess(false)
    const loseAccess = () => {
      if (!active) return
      setLostAccess(true); setRun(null); setModel(emptyLiveModel); setArtifacts([]); setLegacy(null)
      closeStream?.()
    }
    const update = (caught: unknown) => {
      if (!active) return
      if (caught instanceof ApiError && [401, 403, 404].includes(caught.status)) loseAccess()
      else setError(caught instanceof Error ? caught.message : t("liveV2.loadError"))
    }
    const loadArtifacts = () => {
      artifactLoad ??= api.getLiveArtifacts(runId)
        .then(page => { if (active) setArtifacts(page.artifacts) })
        .catch(update).finally(() => { artifactLoad = null })
      return artifactLoad
    }
    const loadEvents = async () => {
      do {
        const page = await api.getLiveEvents(runId, cursor.current)
        if (!active) return
        cursor.current = Math.max(cursor.current, page.next_after)
        setModel(previous => page.events.reduce((current, event) => reduceLive(current, { event }), previous))
        if (!page.has_more || !page.events.length) return
      } while (active)
    }
    const loadStored = async (state: LiveRun) => {
      try {
        const stored = await api.getRun(runId)
        if (!active) return
        setLegacy(stored)
        if (stored && terminal.has(state.status)) {
          const events = (stored.trace ?? []).map(toLiveEvent).sort((a, b) => a.sequence - b.sequence)
          if (events.length) {
            const highestSequence = events.reduce((max, item) => Math.max(max, item.sequence), 0)
            cursor.current = Math.max(cursor.current, highestSequence, events.length)
            setModel(previous => ({
              ...previous,
              events,
              cursor: Math.max(previous.cursor, highestSequence, events.length),
            }))
          }
          else if (state.latest_event_sequence) await loadEvents()
        }
      } catch (caught) {
        if (caught instanceof ApiError && [401, 403, 404].includes(caught.status)) update(caught)
        else if (state.latest_event_sequence) await loadEvents()
      }
    }
    const settle = (state: LiveRun) => {
      if (!terminalLoad) {
        closeStream?.(); closeStream = null; setConnection("ended")
        terminalLoad = Promise.all([loadStored(state), loadArtifacts()]).then(() => {})
      }
      return terminalLoad
    }
    const loadState = () => {
      if (terminalLoad) return terminalLoad
      if (!stateLoad) stateLoad = (async () => {
        try {
          const state = await api.getLiveRun(runId)
          if (!active) return
          currentStatus = state.status
          setRun(state); setError(null)
          if (terminal.has(state.status)) await settle(state)
        } catch (caught) { update(caught) }
      })().finally(() => { stateLoad = null })
      return stateLoad
    }
    refresh.current = loadState
    const boot = async () => {
      try {
        const state = await api.getLiveRun(runId)
        if (!active) return
        currentStatus = state.status
        setRun(state)
        const initial = terminal.has(state.status) ? settle(state) : Promise.all([
          loadArtifacts(), state.latest_event_sequence === 0 ? loadStored(state) : loadEvents().catch(update),
        ])
        const detail = await api.getTree(state.tree_id).catch(() => null)
        if (!active) return
        if (detail && detail.current_version_id !== state.tree_version_id) {
          const pinned = await api.getTreeVersion(state.tree_id, state.tree_version_id).catch(() => null)
          if (!active) return
          setTree(pinned ? { ...detail, version: pinned, current_version_id: pinned.id } : null)
        } else setTree(detail)
        await initial
        if (!active || terminal.has(currentStatus)) return
        closeStream = openRunStream(runId, {
          cursor: () => cursor.current,
          onEvent: event => {
            if (!active) return
            cursor.current = Math.max(cursor.current, event.sequence)
            setModel(previous => reduceLive(previous, { event }))
            if (event.type === "artifact.committed") void loadArtifacts()
            if (["output.final.available", "output.partial.available"].includes(event.type) || terminalEvents.has(event.type)) void loadState()
          },
          onDelta: delta => {
            if (!active) return
            pendingDeltas.push({ delta })
            if (deltaTimer === null) deltaTimer = window.setTimeout(() => {
              const batch = pendingDeltas
              pendingDeltas = []; deltaTimer = null
              if (active) setModel(previous => batch.reduce(reduceLive, previous))
            }, 50)
          },
          onConnection: value => { if (active) setConnection(value) },
          onAuthorizationLost: loseAccess,
        })
      } catch (caught) { update(caught) }
    }
    const initialLoad = window.setTimeout(boot, 0)
    const timer = window.setInterval(() => { if (active && !document.hidden && !terminal.has(currentStatus)) void loadState() }, 3000)
    return () => { active = false; window.clearTimeout(initialLoad); window.clearInterval(timer); if (deltaTimer !== null) window.clearTimeout(deltaTimer); closeStream?.() }
  }, [runId, t])
  useEffect(() => { const timer = window.setInterval(() => setClock(Date.now()), 1000); return () => window.clearInterval(timer) }, [])

  const ready = Boolean(run)
  useEffect(() => {
    const head = stickyHeadRef.current
    const root = inspectorRef.current
    if (!ready || !head || !root) return
    const syncOffset = () => {
      const h = head.getBoundingClientRect().height
      if (h > 0) root.style.setProperty("--run-sticky-offset", `${Math.ceil(h + 10)}px`)
    }
    syncOffset()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(syncOffset)
    observer.observe(head)
    return () => observer.disconnect()
  }, [ready, run?.status, error])
  useEffect(() => {
    if (!ready) return
    const requested = hash || (new URLSearchParams(search).get("trace") === "1" ? "#execution-trace"
      : section === "timeline" ? "#agent-execution" : "")
    if (requested) document.getElementById(requested.slice(1))?.scrollIntoView?.()
  }, [ready, hash, search, section])

  const cancel = async () => {
    if (!runId || cancelling || !window.confirm(t("liveV2.cancelConfirm"))) return
    setCancelling(true)
    try { await api.cancelLiveRun(runId); await refresh.current() }
    catch (caught) { setError(caught instanceof Error ? caught.message : t("liveV2.loadError")) }
    finally { setCancelling(false) }
  }
  if (lostAccess) return <div className="space-y-4"><Notice tone="error" message={t("liveV2.accessLost")} onDismiss={() => navigate("/executions")} /><Button onClick={() => navigate("/executions")}>{t("liveV2.back")}</Button></div>
  if (!run) return error ? <Notice tone="error" message={error} onDismiss={() => setError(null)} /> : <Skeleton className="h-96 w-full" />
  const active = !terminal.has(run.status)
  const elapsed = run.started_at ? Math.max(0, Math.floor(((run.finished_at ? new Date(run.finished_at).getTime() : clock) - new Date(run.started_at).getTime()) / 1000)) : 0
  const rootText = Object.entries(model.text).filter(([key]) => key.startsWith("root:")).map(([, value]) => value).join("\n")
  return <div ref={inspectorRef} className="studio-run-inspector min-w-0">
    <div ref={stickyHeadRef} className="studio-run-sticky-head">
      <button className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-primary" onClick={() => navigate("/executions")}><ArrowLeft className="size-4" />{t("consolidation.backExecutions")}</button>
      {error ? <Notice tone="error" message={error} onDismiss={() => setError(null)} /> : null}
      <header id="run-overview" className="studio-run-overview tech-section scroll-mt-20">
      <TechnologyArt kind="telemetry" location="run-inspector-summary" className="tech-corner" />
      <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs font-semibold uppercase tracking-widest text-primary">{t("consolidation.detail")}</p>{tree && <Button variant="outline" onClick={() => navigate(`/trees/${run.tree_id}/playground?run=${runId}`)}>{t("refinement.playground")}</Button>}</div>
      <div className="mt-2 flex flex-wrap items-center gap-3"><h1 className="studio-run-title">{tree?.name ?? run.tree_id}</h1><RunStatusBadge {...run} />{run.status === "completed" && <MotionCheck />}</div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">{t("liveV2.elapsed")}: {elapsed}s</span>
        {active && <span role="status" className="motion-chat-activity text-sm">{run.status === "running" && connection === "connected" && <MotionWaves />}{t("liveV2.connection")}: {t(`liveV2.connectionState.${connection}`)}</span>}
        {active && run.status !== "cancellation_requested" && <Button variant="outline" disabled={cancelling} onClick={() => void cancel()}><XCircle className="size-4" />{t("liveV2.cancel")}</Button>}
      </div>
      {run.status === "queued" ? <p className="mt-3 text-sm text-muted-foreground">{t("liveV2.queued")}</p> : null}
      {run.status === "cancellation_requested" ? <p className="mt-3 text-sm text-warning">{t("liveV2.cancellationRequested")}</p> : null}
      {active && connection === "reconnecting" ? <p className="mt-3 text-sm text-warning">{t("liveV2.reconnectingHelp")}</p> : null}
      {run.status === "failed" && run.error ? <p role="alert" className="mt-3 text-sm text-destructive">{t(`liveV2.errors.${run.error.code}`, { defaultValue: run.error.code.replaceAll("_", " ") })}: {t("chatInput.failure."+run.error.code, { defaultValue: run.error.message })}</p> : null}
      {run.status === "cancelled" ? <p className="mt-3 text-sm">{t("liveV2.cancelled")}</p> : null}
      {active && <ProviderProgress events={model.events} active />}
      </header>
    </div>
    <div className="orbit-inspector-workspace approved-run-inspector"><nav aria-label={t("runSections.navigation")} className="studio-run-links">
      {sections.map((name, index) => <a className="hover:underline" key={name} href={`#${ids[index]}`}>{t(`runSections.${name}`)}</a>)}
    </nav>
    <div className="orbit-inspector-sections"><section id="agent-execution" className="studio-run-section scroll-mt-20">
      <h2 className="mb-3 text-base font-semibold">{t("runSections.agents")}</h2>
      <RunTimeline model={model} tree={tree} versionId={run.tree_version_id} active={active} />
      {legacy && <details className="mt-3"><summary className="cursor-pointer text-sm">{t("runSections.inputReviews")}</summary>
        <ExecutionInspector run={legacy} tree={tree} showTrace={false} sectionsOnly />
        {legacy.state?.manager_review_result != null && <details className="mt-3 min-w-0">
          <summary className="cursor-pointer text-sm">{t("runSections.reviewDetails")}</summary>
          <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-all bg-muted p-3 text-xs">{JSON.stringify(legacy.state.manager_review_result, null, 2)}</pre>
        </details>}
      </details>}
    </section>
    <div id="execution-trace" className="studio-run-section scroll-mt-20"><HumanExecutionTrace events={legacy?.trace?.length ? legacy.trace : model.events.map(event => ({ ...event, id: String(event.sequence), run_id: run.run_id, event_type: event.type }))} tree={tree} /></div>
    <section id="execution-result" className="studio-run-section scroll-mt-20" aria-live="polite"><h2 className="text-base font-semibold">{t("runSections.results")}</h2><p className="mt-1 text-sm text-muted-foreground">{t("baseline.resultHelp")}</p>{run.final_output !== null ? <><div className="mt-2 flex gap-1"><Button size="sm" variant={rawResult ? "ghost" : "outline"} aria-pressed={!rawResult} onClick={() => setRawResult(false)}>{t("playground.formatted")}</Button><Button size="sm" variant={rawResult ? "outline" : "ghost"} aria-pressed={rawResult} onClick={() => setRawResult(true)}>{t("playground.raw")}</Button></div><PlaygroundResult value={run.final_output} raw={rawResult} /></> : run.partial_output ? <>
      <PartialDeliveryNotice delivery={run.partial_delivery} />
      <PlaygroundResult value={run.partial_output} raw={false} />
    </> : rootText && active ? <pre className="mt-4 max-h-64 overflow-auto whitespace-pre-wrap break-words font-sans text-sm">{rootText}</pre> : <p className="mt-3 text-sm text-muted-foreground">{t(active ? "liveV2.outputPending" : "live.noFinalResult")}</p>}<div id="execution-artifacts" className="mt-4 scroll-mt-20"><RunArtifacts runId={run.run_id} artifacts={artifacts} /></div></section>
    <section id="execution-metrics" className="studio-run-section tech-section scroll-mt-20">
      <TechnologyArt kind="telemetry" location="run-inspector-metrics" className="tech-corner" />
      <h2 className="text-base font-semibold">{t("runSections.metrics")}</h2>
      {run.usage || run.metrics ? <details className="motion-expand pt-2"><summary className="cursor-pointer text-sm font-medium">{t("liveV2.metrics")}</summary><dl className="mt-3 grid gap-3 text-sm sm:grid-cols-3">{metricNumbers({ usage: run.usage, metrics: run.metrics }).map(([label, value]) => <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="font-medium">{value.toLocaleString(i18n.language)}</dd></div>)}</dl></details> : <p className="text-sm text-muted-foreground">{t("systemMonitor.unknown")}</p>}
    </section>
    <section id="execution-diagnostics" className="studio-run-section tech-section scroll-mt-20">
      <TechnologyArt kind="circuit" location="run-inspector-diagnostics" className="tech-corner" />
      <h2 className="text-base font-semibold">{t("runSections.diagnostics")}</h2>
      <details className="mt-2">
        <summary className="cursor-pointer text-sm font-medium">{t("refinement.runMetadata")}</summary>
        <dl className="mt-3 grid gap-3 text-xs text-muted-foreground sm:grid-cols-3">
          <div><dt>{t("liveV2.version")}</dt><dd>{tree?.version.id === run.tree_version_id ? `v${tree.version.version_number}` : run.tree_version_id.slice(0, 8)}</dd></div>
          <div><dt>{t("liveV2.created")}</dt><dd>{new Date(run.created_at).toLocaleString(i18n.language)}</dd></div>
          <div><dt>{t("liveV2.started")}</dt><dd>{run.started_at ? new Date(run.started_at).toLocaleString(i18n.language) : "—"}</dd></div>
          {run.finished_at && <div><dt>{t("liveV2.finished")}</dt><dd>{new Date(run.finished_at).toLocaleString(i18n.language)}</dd></div>}
          <div><dt>{t("liveV2.connection")}</dt><dd>{t(`liveV2.connectionState.${connection}`)}</dd></div>
          <div><dt>{t("liveV2.runId")}</dt><dd className="break-all">{run.run_id}</dd></div>
        </dl>
        <Button className="mt-3" size="sm" variant="outline" onClick={() => void navigator.clipboard?.writeText(run.run_id)}><Copy className="size-4" />{t("liveV2.copyId")}</Button>
      </details>
      {!active && <ProviderProgress events={model.events} active={false} failed={run.status === "failed"} admin={admin} />}
      <RunRecoveryNotice events={model.events} />
    {tree?.version.agents.some(agent => agent.provider_reference) && <details className="border-t border-border pt-4"><summary className="cursor-pointer text-sm font-medium">{t("ecosystem.savedBindings")}</summary><ul className="mt-3 space-y-2 text-sm">{tree.version.agents.map(agent => <li key={agent.id}><span className="font-medium">{agent.name} · {agent.agent_type}</span><p className="text-xs text-muted-foreground">{agent.provider_reference?.name ?? "—"} · {agent.model_id ?? "—"}</p>{agent.provider_reference?.deleted && <p className="text-xs text-warning">{t("ecosystem.deletedResource")}</p>}</li>)}{tree.version.tool_assignments.map(binding => binding.tool_reference && <li key={`${binding.agent_config_id}:${binding.tool_connection_id}`}><span>{binding.tool_reference.name} · {binding.tool_reference.resource_type}</span>{binding.tool_reference.deleted && <p className="text-xs text-warning">{t("ecosystem.deletedResource")}</p>}</li>)}</ul></details>}

      <details className="border-t border-border pt-4 text-xs text-muted-foreground"><summary className="cursor-pointer">{t("liveV2.durability")}</summary><p className="mt-2">{t("liveV2.durabilityHelp")}</p></details>
    </section></div></div>
  </div>
}
