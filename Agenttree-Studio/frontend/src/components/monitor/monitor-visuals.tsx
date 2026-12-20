import { Activity, ArrowUpRight, Boxes, BrainCircuit, CircleCheck, Database, GitBranch, LayoutDashboard, Radio, Server, Waves, Workflow, Wrench } from "lucide-react"
import { useState, type ReactNode } from "react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"
import { TechnologyArt } from "@/components/technology/technology-art"
import { ProductMetrics } from "@/components/product-metrics"
import { Badge } from "@/components/ui/badge"
import type { OperationalSnapshot } from "@/lib/api"

type Monitor = NonNullable<OperationalSnapshot["monitor"]>
type Infrastructure = OperationalSnapshot["infrastructure"]
type Format = (value: number | undefined | null) => string
type DateFormat = (value?: string | null) => string

export function MonitorPanel({ id,title,icon,children,action }: {
  id:string; title:string; icon:ReactNode; children:ReactNode; action?:ReactNode
}) {
  return <section id={id} className="monitor-panel" aria-labelledby={`${id}-heading`}>
    <header className="monitor-panel-heading">{icon}<h2 id={`${id}-heading`}>{title}</h2>{action}</header>
    {children}
  </section>
}

export function InfrastructureMap({ health, monitor, number }: { health: Infrastructure; monitor?: Monitor | null; number: Format }) {
  const {t, i18n} = useTranslation()
  const [selected, setSelected] = useState("backend")
  const nodes = [
    { key: "studio", Icon: LayoutDashboard, availability: "observed", value: health.frontend_version },
    { key: "backend", Icon: Server, availability: health.studio_api.available ? "available" : "degraded", value: health.backend_version },
    { key: "core", Icon: Boxes, availability: health.agenttree.available ? "available" : "degraded", value: health.agenttree.version },
    { key: "database", Icon: Database, availability: health.database.available && health.migrations.up_to_date ? "available" : "offline", value: health.database.detail },
    { key: "stream", Icon: Radio, availability: "observed", value: t("systemMonitor.streams", {number: number(monitor?.event_streams)}) },
    { key: "architect", Icon: GitBranch, availability: "observed", value: number(monitor?.runtime.architect_active) },
    { key: "learning", Icon: BrainCircuit, availability: "observed", value: number(monitor?.runtime.research_active) },
    { key: "workers", Icon: Workflow, availability: monitor?.worker ? monitor.worker.accepting ? "available" : "offline" : "observed", value: number(monitor?.worker?.busy) },
    { key: "governor", Icon: Waves, availability: "observed", value: number(monitor?.provider_queue?.active) },
    { key: "tools", Icon: Wrench, availability: monitor?.components?.tools ? "observed" : "unknown", value: null },
  ]
  const node = nodes.find(item => item.key === selected) ?? nodes[1]
  const label = (key: string) => t(`observatory.nodes.${key}.name`)
  const component = monitor?.components
  const runtime = monitor?.runtime
  const seconds = (value?: string) => {
    const observed = monitor?.observed_at
    if (!value || !observed) return null
    return Math.max(0, Math.floor((Date.parse(observed) - Date.parse(value)) / 1000))
  }
  const runHistory = monitor?.history
  const provider = monitor?.provider_queue
  const numbers: Record<string, Record<string, number | null | undefined>> = {
    studio: {},
    backend: { responses: component?.api.responses, errors: component?.api.errors, active: component?.api.active,
      p50: component?.api.p50, p95: component?.api.p95, p99: component?.api.p99, uptime: seconds(component?.api.started_at) },
    database: { probe: component?.database.probe_ms, poolUsed: component?.database.pool?.checked_out,
      poolSize: component?.database.pool?.pool_size, ...component?.database.records },
    core: { runs_active: runtime?.runs_active, completed: runHistory?.totals?.completed, failed: runHistory?.totals?.failed,
      p50: runHistory?.duration_ms?.p50, p95: runHistory?.duration_ms?.p95, samples: runHistory?.duration_sample },
    stream: { streams: monitor?.event_streams, events: component?.streams.events },
    workers: { active: monitor?.worker?.busy, workerSlots: monitor?.worker?.workers, queued: monitor?.worker?.queued },
    architect: { active: runtime?.architect_active, queued: runtime?.architect_queued,
      completed: component?.architect.completed, failed: component?.architect.failed },
    learning: { active: runtime?.research_active, audits: component?.learning.audits, paused: runtime?.research_paused },
    governor: { active: provider?.active, queued: provider?.queued, cooldown: provider?.cooldown_scopes },
    tools: { connections: component?.tools.connections, mcp: component?.tools.mcp, connected: component?.tools.connected, errors: component?.tools.errors,
      invocations: component?.tools.invocations, invocation_errors: component?.tools.invocation_errors },
  }
  const direct = { architect: "/trees/new/architect", learning: "/learning", tools: "/tools", governor: "/providers", core: "/executions", workers: "/executions" } as Record<string, string>
  const dependencyRows = [
    ["studio"], ["backend"], ["database", "stream", "workers", "architect"],
    ["core", "learning"], ["governor", "tools"],
  ]
  return <MonitorPanel id="infrastructure" title={t("systemMonitor.infrastructure")} icon={<GitBranch size={19} />}>
    <div className="monitor-architecture">
      {dependencyRows.map(row => <div key={row[0]} className="monitor-architecture-lane">{row.map(key => {
        const { Icon, availability } = nodes.find(item => item.key === key)!
        return <button type="button" key={key} className="monitor-architecture-node"
          aria-pressed={selected === key} onClick={() => setSelected(key)} data-availability={availability}>
          <Icon size={20} aria-hidden /><strong>{label(key)}</strong>
          <small>{t(availability === "observed" ? "observatory.components.observed" : availability === "offline"
            ? "observatory.components.offline" : `systemMonitor.${availability}`)}</small>
        </button>
      })}</div>)}
    </div>
    <div className="monitor-inline-inspector" aria-live="polite">
      <strong>{label(node.key)}</strong><span>{t(`observatory.nodes.${node.key}.description`)}</span>
      {Object.keys(numbers[node.key]).length > 0 && <ProductMetrics entries={Object.entries(numbers[node.key]).map(([name, value]) =>
        ({ label: t(`globalProduct.metrics.${name}`), value: number(value) }))} />}
      {node.key === "backend" && <p className="monitor-note">{t("globalProduct.apiScope")}</p>}
      {node.key === "workers" && <p className="monitor-note">{t("globalProduct.workerScope")}</p>}
      {node.key === "stream" && <p className="monitor-note">{t("globalProduct.streamScope")}{component?.streams.last_activity &&
        ` · ${new Date(component.streams.last_activity).toLocaleString(i18n.language)}`}</p>}
      {node.key === "database" && <p className="monitor-note">{health.database.detail} · {t("globalProduct.dbScope")}</p>}
      <p className="monitor-note">{t("globalProduct.sampleScope", { hours: runHistory?.hours ?? "—" })}</p>
      {direct[node.key] && <Link to={direct[node.key]}>{t("globalProduct.openRelated")}</Link>}
    </div>
    <p className="monitor-note">{t("observatory.mapLegend")}</p>
    <details className="monitor-details"><summary>{t("runSections.diagnostics")}</summary>
      <p>Studio {health.frontend_version} · Python {health.runtime.python_version} · {health.runtime.platform}</p>
      <p>{t("monitor44.currentSchema", {version: health.migrations.current})} · {t("monitor44.expectedSchema", {version: health.migrations.head})}</p>
    </details>
  </MonitorPanel>
}

export function Workload({ monitor, number }: { monitor?: Monitor | null; number: Format }) {
  const {t} = useTranslation()
  const groups = [
    { label:"nav.runs", keys:["runs_active","runs_pending"] },
    { label:"architect.title", keys:["architect_active","architect_queued"] },
    { label:"observatory.kinds.research", keys:["research_active","research_paused"] },
    { label:"systemMonitor.qualification", keys:["qualification_active","qualification_queued","qualification_paused"] },
  ]
  return <MonitorPanel id="runtime-activity" title={t("systemMonitor.runtime")} icon={<Activity size={19} />}
    action={<Link to="/executions">{t("nav.runs")} <ArrowUpRight size={14} /></Link>}>
    <div className="monitor-queue-groups">{groups.map(({label,keys}) => {
      const values = keys.map(key => monitor?.runtime[key])
      const known = values.every(value => typeof value === "number")
      const counts = values.map(value => value ?? 0)
      const total = counts.reduce((sum,value) => sum+value,0)
      return <div className="monitor-queue" key={label}>
        <h3>{t(label)}</h3>
        <div className="monitor-meter" aria-hidden="true" data-measured={known && total > 0}>{total > 0 && counts.map((value,index) =>
          <i key={keys[index]} style={{flexGrow:value}} data-segment={index} />)}</div>
        <dl>{keys.map((key,index) => <div key={key}><dt>{t(["research_active", "research_paused", "architect_failed", "qualification_queued"].includes(key) ? `observatory.runtime.${key}` : `systemMonitor.${key}`)}</dt><dd>{number(values[index])}</dd></div>)}</dl>
      </div>
    })}</div>
    <dl className="monitor-stat-line">
      <div><dt>{t("observatory.runtime.architect_failed")}</dt><dd>{number(monitor?.runtime.architect_failed)}</dd></div>
    </dl>
    <details className="monitor-details"><summary>{t("systemMonitor.workers")}</summary>
      {monitor?.worker ? <><p>{t(monitor.worker.accepting ? "systemMonitor.accepting" : "systemMonitor.unavailable")}</p>
        <dl className="monitor-stat-line">{Object.entries({workerSlots:monitor.worker.available,workerBusy:monitor.worker.busy,workerQueued:monitor.worker.queued,queueSlots:monitor.worker.admission_remaining}).map(([label,value]) =>
          <div key={label}><dt>{t(`systemMonitor.${label}`)}</dt><dd>{number(value)}</dd></div>)}</dl></> : <p>{t("systemMonitor.unknown")}</p>}
    </details>
  </MonitorPanel>
}

export function ProviderNetwork({ monitor, number, date }: { monitor?: Monitor | null; number: Format; date: DateFormat }) {
  const {t} = useTranslation()
  const [selected,setSelected] = useState("")
  const providers = monitor?.providers ?? []
  const picked = providers.find(item => item.id === selected)
  const queue = monitor?.provider_queue
  const counts = [queue?.active,queue?.queued,queue?.cooldown_scopes]
  const maximum = Math.max(1,...counts.map(value => value ?? 0))
  return <MonitorPanel id="provider-health" title={t("systemMonitor.providers")} icon={<Waves size={19} />}
    action={<Link to="/providers">{t("nav.providers")} <ArrowUpRight size={14} /></Link>}>
    <div className="monitor-provider-meter" aria-label={t("systemMonitor.processLocal")}>
      {["providerActive","providerQueued","providerCooldown"].map((key,index) => <div key={key} data-segment={index}>
        <span>{t(`systemMonitor.${key}`)}</span><strong>{number(counts[index])}</strong>
        <div aria-hidden="true" className="monitor-meter"><i style={{transform:`scaleX(${(counts[index] ?? 0)/maximum})`}} /></div>
      </div>)}
    </div>
    <div className="monitor-provider-scroll">
      {providers.map(provider => <button type="button" key={provider.id} className="monitor-provider-node" onClick={() => setSelected(provider.id)} aria-pressed={picked?.id === provider.id}>
        <TechnologyArt kind="signal" location="monitor-provider-node" seed={provider.id} />
        <span><strong>{provider.name}</strong><small>{provider.family}</small></span>
        <Badge variant={provider.status === "connected" ? "success" : provider.status === "error" ? "destructive" : "secondary"}>
          {t(`status.${provider.status === "not_configured" ? "notConfigured" : provider.status}`,{defaultValue:provider.status})}</Badge>
      </button>)}
      {!providers.length && <p className="monitor-note">{t(monitor ? "systemMonitor.noProviders" : "systemMonitor.unknown")}</p>}
    </div>
    {monitor?.providers_truncated && <p className="monitor-note">{t("systemMonitor.truncated")}</p>}
    {picked && <div key={picked.id} className="monitor-provider-inspector motion-reveal">
      <div className="monitor-panel-heading"><h3>{picked.name}</h3>
        <Link to={`/providers?focus=${encodeURIComponent(picked.id)}`}>{t("systemMonitor.openProvider")} <ArrowUpRight size={14} /></Link></div>
      <p className="monitor-note">{t("common.lastChecked")} · {date(picked.checked_at)}</p>
      <p className="monitor-note">{t("observatory.remoteQuota")}</p>
      <dl className="monitor-stat-line">{Object.entries(picked.models).map(([key,count]) =>
        <div key={key}><dt>{t(`systemMonitor.modelStates.${key}`,{defaultValue:key})}</dt><dd>{number(count)}</dd></div>)}</dl>
      <details className="monitor-details">
        <summary>{t("systemMonitor.modelQualification")}</summary>
        {picked.local_limits.map((limits,index) => <p key={index}>{t(index === 0 ? "systemMonitor.sharedConfigured" : "systemMonitor.connectionConfigured")} · {Object.entries(limits).map(([key,value]) =>
          `${t(`systemMonitor.limits.${key}`,{defaultValue:key})} ${number(value)}`).join(" · ")}</p>)}
        <ul>{picked.model_sample.map(model => <li key={model.name}><strong>{model.name}</strong> · {t(`systemMonitor.modelStates.${model.available ? model.qualification : "unavailable"}`)} · {date(model.checked_at)}
          {!!Object.keys(model.overrides).length && <p>{t("systemMonitor.modelOverrides")} · {Object.entries(model.overrides).map(([key,value]) =>
            `${t(`systemMonitor.limits.${key}`,{defaultValue:key})} ${number(value)}`).join(" · ")}</p>}</li>)}</ul>
      </details>
    </div>}
    <details className="monitor-details">
      <summary>{t("monitor44.cooldownDetails")}</summary>
      <p>{t("systemMonitor.processLocal")}</p><p>{t("systemMonitor.nextCooldown",{time:date(queue?.next_cooldown_expiry)})}</p>
      {monitor?.model_circuits && <p>{t("phase34.circuitOpen")} {number(monitor.model_circuits.open)} · {t("phase34.circuitHalf")} {number(monitor.model_circuits.half_open)}</p>}
    </details>
    <details className="monitor-details">
      <summary>{t("systemMonitor.usage")}</summary><p>{t("systemMonitor.usageHelp")}</p>
      {monitor?.usage_truncated && <p>{t("systemMonitor.truncated")}</p>}
      {monitor?.usage.length ? <div className="overflow-x-auto"><table className="mt-2 w-full text-left text-sm">
        <thead><tr>{["model","requests","retries","tokens","estimate"].map(key => <th className="p-2" key={key}>{t(`systemMonitor.${key}`)}</th>)}</tr></thead>
        <tbody>{monitor.usage.map(row => <tr className="border-t border-border" key={`${row.provider}/${row.model}`}><th scope="row" className="p-2">{row.provider} · {row.model ?? t("systemMonitor.unknown")}</th>
          {[row.requests,row.retries,row.reported_tokens,row.estimated_tokens].map((value,index) => <td className="p-2" key={index}>{number(value)}</td>)}</tr>)}</tbody>
      </table></div> : <p>{t(monitor ? "systemMonitor.noUsage" : "systemMonitor.unknown")}</p>}
    </details>
  </MonitorPanel>
}

export function Recovery({ monitor, date, number, jobUrl }: { monitor?: Monitor | null; date: DateFormat; number: Format; jobUrl: (id:string) => string }) {
  const {t} = useTranslation()
  const events = monitor?.events ?? []
  return <MonitorPanel id="recovery" title={t("systemMonitor.reliability")} icon={<CircleCheck size={19} />}>
    <div className="monitor-recovery-heading"><h3>{t("systemMonitor.events")}</h3>
      {monitor?.runtime.interrupted_jobs !== undefined && <Badge variant="secondary">{t("systemMonitor.interrupted_jobs")} · {number(monitor.runtime.interrupted_jobs)}</Badge>}</div>
    {events.length ? <ol className="monitor-event-line">{events.slice(0,8).map(event => <li key={`${event.kind}/${event.id}`}
      data-tone={event.kind.endsWith("completed") ? "good" : /fail|blocked|stopped|interrupted/.test(event.kind) ? "warn" : "neutral"}>
      <div><strong>{t(`systemMonitor.eventLabels.${event.kind.replaceAll(".","_")}`,{defaultValue:t("observatory.event")})}</strong><time>{date(event.at)}</time></div>
      <details className="monitor-details">
        <summary>{t("runSections.diagnostics")}</summary>
        <p>{[event.provider,event.model,event.code].filter(Boolean).join(" · ")}</p>
        {typeof event.checkpoints === "number" && <p>{t("systemMonitor.checkpoints",{number:number(event.checkpoints)})}</p>}
        <div className="flex flex-wrap gap-3">
          {event.run_id && <Link to={`/executions/${encodeURIComponent(event.run_id)}#execution-trace`}>{t("systemMonitor.openRun")}</Link>}
          {event.job_id && <Link to={jobUrl(event.job_id)}>{t("systemMonitor.openJob")}</Link>}
          {event.provider_id && <Link to={`/providers?focus=${encodeURIComponent(event.provider_id)}`}>{t("systemMonitor.openProvider")}</Link>}
        </div>
      </details>
    </li>)}</ol> : <p className="monitor-note">{t(monitor ? "systemMonitor.noEvents" : "systemMonitor.unknown")}</p>}
    {events.length > 8 && <details className="monitor-details"><summary>{t("monitor44.moreEvents")}</summary><ul>{events.slice(8).map(event =>
      <li key={`${event.kind}/${event.id}`}><strong>{t(`systemMonitor.eventLabels.${event.kind.replaceAll(".","_")}`,{defaultValue:t("observatory.event")})}</strong> · {date(event.at)}
        {event.run_id && <> · <Link to={`/executions/${encodeURIComponent(event.run_id)}#execution-trace`}>{t("systemMonitor.openRun")}</Link></>}
        {event.job_id && <> · <Link to={jobUrl(event.job_id)}>{t("systemMonitor.openJob")}</Link></>}
        {event.provider_id && <> · <Link to={`/providers?focus=${encodeURIComponent(event.provider_id)}`}>{t("systemMonitor.openProvider")}</Link></>}
        <p>{[event.provider,event.model,event.code].filter(Boolean).join(" · ")}</p>
        {typeof event.checkpoints === "number" && <p>{t("systemMonitor.checkpoints",{number:number(event.checkpoints)})}</p>}</li>)}</ul></details>}
    <details className="monitor-details"><summary>{t("systemMonitor.heartbeat")}</summary>
      {monitor?.heartbeats.length ? <ul>{monitor.heartbeats.map(job => <li key={job.id}>
        {job.can_open ? <Link to={jobUrl(job.id)}>#{job.id.slice(0,8)}</Link> : `#${job.id.slice(0,8)}`} · {t(job.stale ? "systemMonitor.stale" : "systemMonitor.heartbeatSeen")} · {date(job.at)}
      </li>)}</ul> : <p>{t(monitor ? "systemMonitor.noHeartbeats" : "systemMonitor.unknown")}</p>}
    </details>
    <details className="monitor-details"><summary>{t("systemMonitor.qualification")}</summary>
      {monitor?.qualification_jobs.length ? <ul>{monitor.qualification_jobs.map(job => <li key={job.id}>
        <Link to={`/providers/${encodeURIComponent(job.provider_id)}/qualification`}>#{job.id.slice(0,8)}</Link> · {t(`qualificationFlow.jobStates.${job.state}`,{defaultValue:job.state})} · {number(job.completed)} / {number(job.total)}
      </li>)}</ul> : <p>{t(monitor ? "monitor44.noQualification" : "systemMonitor.unknown")}</p>}
    </details>
  </MonitorPanel>
}
