import { useEffect, useState } from "react"
import { api, type LiveEvent, type LiveRun, type OperationalSnapshot, type Run, type RunStatus, type TreeListItem, type TreeVersion } from "@/lib/api"
import { executionProjection, isTerminal, waitingProviderRequests } from "@/lib/playground-execution"

export const pollMs = 15_000
const maxEventPages = 4
const sampleTimeoutMs = 10_000
const statusFilters = ["running","pending","cancellation_requested"] as const

export function groupRuns(runs: Run[]) {
  const groups = new Map<string, Run[]>()
  for (const run of runs) {
    const previous = groups.get(run.tree_id) ?? []
    if (!previous.some(item => item.id === run.id)) groups.set(run.tree_id,[...previous,run])
  }
  return groups
}

export function sampleState(snapshot: OperationalSnapshot | undefined, failed: boolean, now: number) {
  const timestamp = Date.parse(snapshot?.monitor?.observed_at ?? "")
  return { timestamp, stale: Boolean(snapshot && (failed || (Number.isFinite(timestamp) && now - timestamp > 2.5 * pollMs))) }
}

export function workload(snapshot?: OperationalSnapshot) {
  const runtime = snapshot?.monitor?.runtime
  const fields = ["runs_active","runs_pending","architect_active","architect_queued","qualification_active"] as const
  if (!runtime || !fields.every(key => typeof runtime[key] === "number")) return "unknown"
  return fields.some(key => runtime[key] > 0) || (runtime.qualification_queued ?? 0) > 0 ? "busy" : "idle"
}

export function useMonitor(hours = "24", autoRefresh = true, trackRuns = true) {
  const [snapshot,setSnapshot] = useState<OperationalSnapshot>()
  const [teams,setTeams] = useState<TreeListItem[] | null>(null)
  const [runs,setRuns] = useState<Run[] | null>(null)
  const [limited,setLimited] = useState(false)
  const [failed,setFailed] = useState(false)
  const [loading,setLoading] = useState(true)
  const [revision,setRevision] = useState(0)
  const [now,setNow] = useState(Date.now)
  useEffect(() => {
    if (!trackRuns) return
    let active = true
    api.listTrees().then(items => { if (active) setTeams(items) }).catch(() => { if (active) setTeams(null) })
    return () => { active = false }
  },[revision, trackRuns])
  useEffect(() => {
    let disposed = false
    let timer: ReturnType<typeof setTimeout>
    let request: AbortController | undefined
    async function sample() {
      if (disposed) return
      setNow(Date.now())
      if (!document.hidden || !autoRefresh) {
        request = new AbortController()
        setLoading(true)
        const controller = request
        const signal = controller.signal
        const timeout = setTimeout(() => controller.abort(), sampleTimeoutMs)
        const infrastructure = api.getOperationalSnapshot(signal, hours).then(value => {
          if (!disposed) { setSnapshot(value); setFailed(false); setNow(Date.now()) }
        }).catch(() => { if (!disposed) setFailed(true) })
        const currentRuns = trackRuns ? Promise.all(statusFilters.map(status => api.listRunPage(activeRunQuery(status), signal)))
          .then(pages => {
            if (!disposed) { setRuns(pages.flatMap(page => page.items)); setLimited(pages.some(page => page.total > page.items.length)) }
          }).catch(() => { if (!disposed) setRuns(null) }) : Promise.resolve()
        await Promise.all([infrastructure, currentRuns]).finally(() => clearTimeout(timeout))
        if (!disposed) setLoading(false)
      }
      if (!disposed && autoRefresh) timer = setTimeout(sample,pollMs)
    }
    void sample()
    return () => { disposed = true; clearTimeout(timer); request?.abort() }
  },[revision, hours, autoRefresh, trackRuns])
  useEffect(() => {
    const ticker = setInterval(() => setNow(Date.now()), pollMs)
    return () => clearInterval(ticker)
  }, [])
  return {snapshot,teams,runs,limited,failed,loading,now,refresh: () => setRevision(value => value + 1)}
}
function activeRunQuery(status: RunStatus) {
  return new URLSearchParams({ status, page: "1", page_size: "100" })
}

export interface RunEvidence { run?: LiveRun; version: TreeVersion; events: LiveEvent[]; incomplete?: boolean }
export function useTeamEvidence(teamId: string, runId: string) {
  const [result,setResult] = useState<{ key: string; record?: RunEvidence }>()
  const key = `${teamId}:${runId}`
  useEffect(() => {
    if (!teamId) return
    let disposed = false
    let timer: ReturnType<typeof setTimeout>
    let record: RunEvidence | undefined
    const controller = new AbortController()
    async function sample() {
      if (disposed) return
      if (!document.hidden) {
        try {
          if (!runId) {
            const tree = await api.getTree(teamId,controller.signal)
            record = { version: tree.version, events: [] }
          } else {
            const run = await api.getLiveRun(runId,controller.signal)
            if (run.tree_id !== teamId) throw new Error("Run changed teams")
            const version = record?.version.id === run.tree_version_id ? record.version : await api.getTreeVersion(teamId,run.tree_version_id,controller.signal)
            const events = [...(record?.events ?? [])]
            let cursor = events.at(-1)?.sequence ?? 0
            let more = true
            for (let i = 0; i < maxEventPages && more; i++) {
              const page = await api.getLiveEvents(runId,cursor,controller.signal)
              events.push(...page.events)
              more = page.has_more
              if (page.next_after <= cursor) break
              cursor = page.next_after
            }
            // Keep memory bounded. A missing prefix prevents claiming current per-Agent activity.
            const limited = events.length > 2000 || Boolean(record?.incomplete && record.events.length >= 2000)
            record = { run, version, events: events.slice(-2000), incomplete: more || limited }
          }
          if (!disposed) setResult({key,record})
        } catch {
          if (!disposed) setResult({key})
        }
      }
      if (runId && !disposed && (!record?.run || !isTerminal(record.run.status))) timer = setTimeout(sample,pollMs)
    }
    void sample()
    return () => { disposed = true; clearTimeout(timer); controller.abort() }
  },[teamId,runId,key])
  return { loading: result?.key !== key, record: result?.key === key ? result.record : undefined }
}

export function evidenceProjection(record: RunEvidence) {
  const hasLiveEvidence = Boolean(record.run && !record.incomplete && !isTerminal(record.run.status))
  const projection = hasLiveEvidence
    ? executionProjection(record.version.agents, record.events, record.run?.status)
    : {states:{},phases:{}}
  const waiting = hasLiveEvidence
    ? new Set(waitingProviderRequests(record.events).flatMap(event => event.agent_id ? [event.agent_id] : []))
    : new Set<string>()
  return { ...projection, waiting }
}
