import { ArrowUpRight, Network } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"
import { AgentAvatar } from "@/components/tree/agent-detail-drawer"
import { layoutTeamGraph } from "@/components/tree/team-graph-layout"
import { TeamGlyph } from "@/components/orbit-art"
import { RunStatusBadge } from "@/components/run-status-badge"
import { Badge } from "@/components/ui/badge"
import { Select } from "@/components/ui/select"
import type { Run, TreeListItem } from "@/lib/api"
import { evidenceProjection, groupRuns, useTeamEvidence, type RunEvidence } from "./monitor-data"

function TeamDiagram({ evidence, stale }: { evidence: RunEvidence; stale: boolean }) {
  const { t } = useTranslation()
  const [agentId,setAgentId] = useState("")
  const viewport = useRef<HTMLDivElement>(null)
  const [width,setWidth] = useState(520)
  useEffect(() => {
    const element = viewport.current
    if (!element || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(() => { if (element.clientWidth) setWidth(element.clientWidth) })
    observer.observe(element)
    return () => observer.disconnect()
  },[])
  const graph = useMemo(() => layoutTeamGraph(evidence.version.agents,width,"proposal"),[evidence.version.agents,width])
  const {states,phases,waiting} = evidenceProjection(evidence)
  function agentState(id: string) {
    if (stale || evidence.incomplete) return undefined
    return waiting.has(id) ? "waiting" : states[id]
  }
  const selected = graph.nodes.find(item => item.agent.id === agentId)?.agent
  return <div>
    <div ref={viewport} className="monitor-team-graph team-graph-viewport" aria-label={t("architect.hierarchy")}>
      <div className="team-graph-content" style={{width:graph.width,height:graph.height}}>
        <svg className="team-graph-wires" width={graph.width} height={graph.height} aria-hidden="true">
          {graph.edges.map(({parent,child,path}) => <path key={child.agent.id} d={path} data-role={child.agent.agent_type}
            data-selected={selected?.id === parent.agent.id || selected?.id === child.agent.id} />)}
        </svg>
        {graph.nodes.map(({agent,x,y,width: nodeWidth}) => {
          const state = agentState(agent.id)
          return <button type="button" key={agent.id} className="team-graph-node monitor-agent" style={{left:x,top:y,width:nodeWidth,height:graph.nodeHeight}}
            data-role={agent.agent_type} aria-pressed={selected?.id === agent.id} data-agent-state={state} onClick={() => setAgentId(agent.id)}>
            <AgentAvatar role={agent.agent_type} />
            <span className="team-graph-copy"><small>{t(`agents.${agent.agent_type}`)}</small><strong>{agent.name}</strong>
              {state && <small>{t(state === "waiting" ? "monitor44.waiting" : `playground.states.${state}`)}</small>}</span>
          </button>
        })}
      </div>
    </div>
    {selected && <div className="monitor-agent-inspector motion-reveal" key={selected.id}>
      <strong>{selected.name}</strong><span>{selected.model_id || t("refinement.modelUnassigned")}</span>
      {agentState(selected.id) && <span>{t(agentState(selected.id) === "waiting" ? "monitor44.waiting" : `playground.states.${agentState(selected.id)}`)}</span>}
      {!stale && !evidence.incomplete && phases[selected.id] && <span>{t(`playground.phases.${phases[selected.id].replaceAll(".","_")}`,{defaultValue:phases[selected.id]})}</span>}
    </div>}
  </div>
}

export function MonitorTeams({ teams, runs, limited, stale }: { teams: TreeListItem[] | null; runs: Run[] | null; limited: boolean; stale: boolean }) {
  const { t } = useTranslation()
  const [teamId,setTeamId] = useState("")
  const [runId,setRunId] = useState("")
  const groups = useMemo(() => groupRuns(runs ?? []),[runs])
  const ordered = useMemo(() => [...(teams ?? [])].sort((a,b) =>
    Number(groups.has(b.id)) - Number(groups.has(a.id)) || a.name.localeCompare(b.name)),[groups,teams])
  const team = ordered.find(item => item.id === teamId)
  const selectedRuns = (team && groups.get(team.id)) ?? []
  const {record,loading} = useTeamEvidence(team?.id ?? "",runId)
  return <section className="monitor-panel monitor-teams" aria-labelledby="monitor-teams">
    <header className="monitor-panel-heading"><Network size={19} /><h2 id="monitor-teams">{t("monitor44.teams")}</h2>
      <Link to="/trees">{t("refinement.teamLibrary")} <ArrowUpRight size={14} /></Link></header>
    {(!runs || limited || stale) && <p className="monitor-note">{t(!runs ? "monitor44.runIndexUnavailable" : limited ? "monitor44.runIndexBound" : "monitor44.stale")}</p>}
    {teams === null ? <p className="monitor-note">{t("systemMonitor.unknown")}</p> : !ordered.length ? <p className="monitor-note">{t("workspace.noTrees")}</p> :
      <div className="monitor-team-scroll">{ordered.map(item => {
        const entries = groups.get(item.id) ?? []
        const queued = entries.filter(run => run.status === "pending").length
        const running = entries.length - queued
        return <button type="button" key={item.id} className="monitor-team-card" aria-pressed={team?.id === item.id}
          onClick={() => { setTeamId(item.id); setRunId("") }}>
          <TeamGlyph managers={item.managers_count} specialists={item.specialists_count} />
          <span><strong>{item.name}</strong><Badge variant={item.status === "ready" ? "success" : "secondary"}>{t(`status.${item.status}`)}</Badge></span>
          <small>{entries.length ? t("monitor44.teamWork",{running,queued}) : t(!runs || limited || stale ? "systemMonitor.unknown" : "monitor44.noActiveRuns")}</small>
        </button>
      })}</div>}
    {team && <div className="monitor-selected-team" aria-label={team.name}>
      <div className="monitor-panel-heading"><h3>{team.name}</h3>
        <Link to={`/trees/${encodeURIComponent(team.id)}`}>{t("architect.openTree")} <ArrowUpRight size={14} /></Link></div>
      {(selectedRuns.length > 0 || runId) && <div className="monitor-run-pick">
        <Select aria-label={t("monitor44.pickRun")} value={runId} onChange={e => setRunId(e.target.value)}>
          <option value="">{t("monitor44.currentVersion")}</option>
          {runId && !selectedRuns.some(run => run.id === runId) && <option value={runId}>#{runId.slice(0,8)}</option>}
          {selectedRuns.map(run => <option key={run.id} value={run.id}>#{run.id.slice(0,8)} · {t(run.status === "pending" ? "live.queued" : `status.${run.status}`)}</option>)}
        </Select>
        {record?.run && <RunStatusBadge {...record.run} />}
        {runId && <Link to={`/executions/${encodeURIComponent(runId)}`}>{t("systemMonitor.openRun")} <ArrowUpRight size={14} /></Link>}
      </div>}
      {loading ? <p className="monitor-note" role="status">{t("common.loading")}</p> : !record ? <p className="monitor-note">{t("monitor44.evidenceUnavailable")}</p> : <>
        <p className="monitor-note">{t(runId ? "monitor44.pinnedVersion" : "monitor44.currentVersion")} · v{record.version.version_number}</p>
        {record.incomplete && <p className="monitor-note">{t("monitor44.evidenceBound")}</p>}
        <TeamDiagram key={record.version.id} evidence={record} stale={stale} />
        {record.run && record.events.length > 0 && <details className="monitor-details">
          <summary>{t("systemMonitor.events")}</summary>
          <ol>{record.events.slice(-5).reverse().map(event => <li key={event.sequence}>{event.agent_name && `${event.agent_name} · `}{event.type}</li>)}</ol>
        </details>}
      </>}
    </div>}
  </section>
}
