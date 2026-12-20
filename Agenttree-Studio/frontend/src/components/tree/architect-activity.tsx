import { useTranslation } from "react-i18next"
import type { ArchitectJob, EvidenceLibraryItem, LearningGateDiagnostics } from "@/lib/api"

export type ArchitectActivity = {
  id: string
  jobId: string
  stage: string
  kind: string
  at: string
  sequence: number
  status: "running" | "completed" | "paused" | "failed"
  requirementId?: string | null
  agentId?: string | null
  message: string
  values?: Record<string, string | number>
  result?: string
  sources?: EvidenceLibraryItem[]
}

export function architectActivities(job: ArchitectJob, knowledge?: LearningGateDiagnostics | null): ArchitectActivity[] {
  const rows: ArchitectActivity[] = []
  const stages = job.stages ?? []
  const topics = new Map((knowledge?.requirement_sufficiency ?? []).map(topic => [
    topic.requirement_id, topic.title || topic.description,
  ]))
  const events = knowledge?.learning_events ?? []
  const records = knowledge?.evidence_library ?? []
  const types: Record<string, string> = {
    "learning.intent.analysis_started": "analyzing",
    "learning.retrieval.started": "checkingMemory",
    "learning.requirements.created": "requirements",
    "learning.research.batch_started": "batch",
    "learning.research.started": "searching",
    "learning.evidence.evaluated": "evaluated",
    "learning.research.completed": "round",
    "learning.research.strategy_changed": "reformulated",
    "learning.knowledge.retained": "retained",
    "learning.research.paused": "paused",
    "learning.research.stagnation_detected": "stagnant",
    "learning.research.stopped": "stopped",
  }
  for (const event of events) {
    const kind = types[event.event_type]
    if (!kind || (event.job_id && event.job_id !== job.id)) continue
    const meta = event.metadata ?? {}
    const topic = topics.get(event.requirement_id ?? "")
    const query = typeof meta.query === "string" ? meta.query : ""
    const batch = Number(meta.batch ?? 0)
    const round = Number(meta.iteration ?? 0)
    const count = Number(meta.domain_knowledge_count ?? meta.evaluated_count ?? 0)
    const sources = kind === "evaluated" && event.requirement_id
      ? records.filter(source => source.requirement_mappings?.some(mapping => mapping.requirement_id === event.requirement_id)).slice(0, 3)
      : undefined
    rows.push({
      id: [job.id, event.at, kind, event.requirement_id, batch, round, query].join("|"),
      jobId: job.id, stage: "learning_retrieval", kind, at: event.at, sequence: Date.parse(event.at),
      status: kind === "paused" || kind === "stagnant" || kind === "stopped" ? "paused" : ["batch", "searching", "analyzing", "checkingMemory"].includes(kind) ? "running" : "completed",
      requirementId: event.requirement_id, message: kind === "searching" && topic ? "searchingTopic" : kind,
      values: { topic: topic ?? "", query, batch, round, count },
      result: query || undefined, sources,
    })
  }
  for (const stage of stages.slice(3)) {
    if (stage.job_id !== job.id || !stage.started_at || stage.status === "pending") continue
    const known = ["team_blueprint", "agent_definition", "capability_assignment", "dependency_mapping", "team_validation", "team_assembly"]
    if (!known.includes(stage.stage_id)) continue
    const done = stage.status === "completed" || stage.status === "completed_with_gaps"
    const message = stage.status === "failed" ? "generationFailed" : done ? stage.stage_id + "_done" : stage.stage_id
    const at = stage.completed_at ?? stage.started_at
    rows.push({
      id: [job.id, stage.stage_id, stage.started_at].join("|"),
      jobId: job.id, stage: stage.stage_id, kind: "generation", at, sequence: Date.parse(at),
      message, status: stage.status === "failed" ? "failed" : done ? "completed" : "running",
      values: { count: stage.items_processed },
      result: typeof stage.output_snapshot?.agent_name === "string" ? stage.output_snapshot.agent_name : undefined,
    })
  }
  return [...new Map(rows.map(row => [row.id, row])).values()]
    .sort((a, b) => b.sequence - a.sequence || b.id.localeCompare(a.id))
}

function sourceHref(value?: string | null) {
  try {
    const url = new URL(value ?? "")
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) return url.href
  } catch { /* A source without a public link remains readable. */ }
  return undefined
}

export function ArchitectActivityStream({ job, knowledge }: { job: ArchitectJob; knowledge?: LearningGateDiagnostics | null }) {
  const { t, i18n } = useTranslation()
  const rows = architectActivities(job, knowledge)
  const show = (item: ArchitectActivity) => <li key={item.id} data-activity={item.kind} data-status={item.status}>
    <p>{t(`teamActivity.${item.message}`, item.values)}</p>
    <time dateTime={item.at}>{new Date(item.at).toLocaleTimeString(i18n.language)}</time>
    {item.result && <p className="architect-activity-result">{item.result}</p>}
    {item.sources?.map(source => {
      const href = sourceHref(source.source_url)
      return href ? <a className="architect-activity-result underline" key={source.evidence_id} href={href} target="_blank" rel="noreferrer">{source.title}</a> : null
    })}
  </li>
  return <section className="architect-human-activity" aria-label={t("teamActivity.title")}>
    <h2>{t("teamActivity.title")}</h2>
    {rows.length ? <>
      <ol aria-live="polite" aria-relevant="additions text">{rows.slice(0, 5).map(show)}</ol>
      {rows.length > 5 && <details><summary>{t("teamActivity.earlier", { count: rows.length - 5 })}</summary><ol>{rows.slice(5).map(show)}</ol></details>}
    </> : <p className="text-muted-foreground">{t("teamActivity.waiting")}</p>}
  </section>
}
