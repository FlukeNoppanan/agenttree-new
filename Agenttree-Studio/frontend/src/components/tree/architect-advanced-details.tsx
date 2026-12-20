import { useState, type ReactNode } from "react"
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  BrainCircuit,
  CheckCircle2,
  Circle,
  ClipboardList,
  Cpu,
  GitBranch,
  Layers3,
  ShieldAlert,
  Sliders,
} from "lucide-react"
import { useTranslation } from "react-i18next"
import type { ArchitectJob, ArchitectProposal, PipelineStageCheckpoint } from "@/lib/api"

type AdvancedSection = "learning" | "generation" | "runtime" | "trace"

type ResourceAssignmentView = {
  agent_id?: string
  agent_name?: string
  role?: string
  skills_assigned?: Array<{ id?: string; name: string; reason?: string }>
  tools_required?: boolean
  tools_assigned?: Array<{ id?: string; name: string; tool_type?: string; reason?: string }>
  tool_decision_reason?: string
  missing_capabilities?: Array<{
    agent_id?: string
    requested_capability: string
    kind: string
    reason: string
    recommended_action?: string
  }>
}

type DagNodeView = {
  task_id: string
  owner_agent_id: string
  reviewer_agent_id?: string | null
  description: string
  depends_on?: string[]
}

const STAGE_LABELS: Record<string, { en: string; th: string }> = {
  learning_retrieval: { en: "1. Learning Retrieval", th: "1. ค้นหาความรู้ (Learning Retrieval)" },
  evidence_evaluation: { en: "2. Evidence Evaluation", th: "2. ประเมินหลักฐาน (Evidence Evaluation)" },
  knowledge_sufficiency: { en: "3. Knowledge Sufficiency (RKSA)", th: "3. เกณฑ์ความเพียงพอ (RKSA)" },
  team_blueprint: { en: "4. Team Blueprint", th: "4. โครงสร้างทีม (Team Blueprint)" },
  agent_definition: { en: "5. Agent Definition", th: "5. นิยาม Agent รายตัว" },
  capability_assignment: { en: "6. Capability Assignment", th: "6. มอบหมาย Skills & Tools" },
  dependency_mapping: { en: "7. Dependency Mapping (DAG)", th: "7. วางลำดับงาน (DAG)" },
  team_validation: { en: "8. Team Validation", th: "8. ตรวจสอบความสมบูรณ์" },
  team_assembly: { en: "9. Team Assembly", th: "9. ประกอบทีมพร้อมใช้งาน" },
}

function formatDuration(startedAt?: string | null, completedAt?: string | null): string | null {
  if (!startedAt) return null
  const s = Date.parse(startedAt)
  const e = completedAt ? Date.parse(completedAt) : Date.now()
  if (Number.isNaN(s) || Number.isNaN(e)) return null
  const secs = Math.max(0, (e - s) / 1000)
  return secs < 10 ? `${secs.toFixed(1)}s` : `${Math.round(secs)}s`
}

export function ArchitectAdvancedDetails({
  proposal,
  job,
  maxAgents,
  learning,
  diagnostics,
}: {
  proposal: ArchitectProposal
  job?: ArchitectJob | null
  maxAgents?: number
  learning?: ReactNode
  diagnostics?: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const format = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })
  const [section, setSection] = useState<AdvancedSection>(learning ? "learning" : "generation")

  const stages: PipelineStageCheckpoint[] = proposal.pipeline_trace?.length
    ? proposal.pipeline_trace
    : (job?.stages ?? [])
  const rawResources = (proposal.resource_assignments ?? {}) as Record<string, ResourceAssignmentView>
  const resourceList = Object.values(rawResources)
  const rawDag = (proposal.dependency_dag ?? {}) as {
    nodes?: DagNodeView[]
    parallel_groups?: string[][]
    has_cycle?: boolean
  }
  const dagNodes = Array.isArray(rawDag.nodes) ? rawDag.nodes : []
  const parallelGroups = Array.isArray(rawDag.parallel_groups) ? rawDag.parallel_groups : []
  const history = job?.history ?? []
  const failovers = job?.provider_failovers ?? []
  const budget = job?.context_budget
  const chunking = job?.brief_consolidation

  const navItems: Array<{ id: AdvancedSection; labelEn: string; labelTh: string; icon: typeof BrainCircuit }> = [
    { id: "learning", labelEn: "Learning Diagnostics", labelTh: "Learning Diagnostics (AKAA / RKSA)", icon: BrainCircuit },
    { id: "generation", labelEn: "Generation Diagnostics", labelTh: "Generation & Checkpoints", icon: Layers3 },
    { id: "runtime", labelEn: "Runtime Configuration", labelTh: "Runtime, Tools & DAG", icon: Sliders },
    { id: "trace", labelEn: "Execution Trace", labelTh: "Execution Trace & Logs", icon: Activity },
  ]

  return (
    <div className="apr-advanced-root">
      <div className="apr-subtabs" role="tablist" aria-label={isThai ? "หมวดหมู่รายละเอียดขั้นสูง" : "Advanced diagnostic categories"}>
        {navItems.map((item, index) => {
          const Icon = item.icon
          const active = section === item.id
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              tabIndex={active ? 0 : -1}
              onKeyDown={event => {
                const next = event.key === "Home" ? 0 : event.key === "End" ? navItems.length - 1
                  : event.key === "ArrowRight" ? (index + 1) % navItems.length
                    : event.key === "ArrowLeft" ? (index + navItems.length - 1) % navItems.length : -1
                if (next < 0) return
                event.preventDefault()
                setSection(navItems[next].id)
                event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus()
              }}
              className="apr-subtab"
              data-active={active || undefined}
              onClick={() => setSection(item.id)}
            >
              <Icon size={14} aria-hidden="true" />
              <span>{isThai ? item.labelTh : item.labelEn}</span>
            </button>
          )
        })}
      </div>

      {/* 11.1 Learning Diagnostics (AKAA, RKSA, Evidence Scoring, All Dispositions) */}
      {section === "learning" && (
        <div className="apr-advanced-panel" role="tabpanel" aria-label="Learning Diagnostics">
          {learning ? (
            learning
          ) : (
            <p className="text-sm text-muted-foreground">
              {isThai
                ? "ไม่มีข้อมูล Learning Diagnostics สำหรับการสร้างทีมรอบนี้ (ระบบเรียนรู้ถูกปิดไว้)"
                : "No Learning Diagnostics were recorded for this generation (learning disabled)."}
            </p>
          )}
        </div>
      )}

      {/* 11.2 Generation Diagnostics (9-Stage Trace, Checkpoints, Retries, Context Budget) */}
      {section === "generation" && (
        <div className="apr-advanced-panel space-y-4" role="tabpanel" aria-label="Generation Diagnostics">
          <section className="apr-tech-card">
            <h4 className="apr-tech-title">{isThai ? "ข้อมูล Provenance & Structured Output" : "Generation Provenance & Structured Output"}</h4>
            <dl className="apr-tech-kv">
              <div>
                <dt>Provider / Model</dt>
                <dd>{proposal.provenance?.provider_type ?? job?.provider ?? "—"} · {proposal.provenance?.model_id ?? job?.model ?? "—"}</dd>
              </div>
              <div>
                <dt>Output Format</dt>
                <dd>{proposal.provenance?.format ?? "—"}</dd>
              </div>
              <div>
                <dt>Attempts</dt>
                <dd>{proposal.provenance?.attempts ?? 1}</dd>
              </div>
              <div>
                <dt>Backend Confirmed</dt>
                <dd>{proposal.backend_confirmed ? "Yes" : "No"}</dd>
              </div>
              {budget && typeof budget.effective_context_limit === "number" && (
                <div>
                  <dt>Context Limit</dt>
                  <dd>
                    {format.format(Number(budget.effective_context_limit))} tok
                    {typeof budget.available_input_budget === "number" ? ` (Input ${format.format(Number(budget.available_input_budget))})` : ""}
                  </dd>
                </div>
              )}
              {chunking && Boolean(chunking.was_chunked) && (
                <div>
                  <dt>Brief Consolidation</dt>
                  <dd>
                    {String(chunking.chunk_count ?? 0)} chunks ({format.format(Number(chunking.original_tokens ?? 0))} → {format.format(Number(chunking.consolidated_tokens ?? 0))} tok)
                  </dd>
                </div>
              )}
            </dl>
          </section>

          <section className="apr-tech-card">
            <h4 className="apr-tech-title">
              {isThai ? `บันทึกขั้นตอน Multi-Stage Pipeline (${stages.length} ขั้นตอน)` : `Multi-Stage Pipeline Checkpoints (${stages.length} Stages)`}
            </h4>
            {stages.length === 0 ? (
              <p className="mt-2 text-xs text-muted-foreground">
                {isThai ? "ไม่มี Checkpoint trace ในรายการนี้" : "No pipeline stage checkpoints recorded."}
              </p>
            ) : (
              <ol className="apr-stage-list">
                {stages.map(st => {
                  const label = STAGE_LABELS[st.stage_id]?.[isThai ? "th" : "en"] ?? st.stage_id
                  const dur = formatDuration(st.started_at, st.completed_at)
                  const Icon =
                    st.status === "completed"
                      ? CheckCircle2
                      : st.status === "blocked"
                        ? ShieldAlert
                        : st.status === "failed"
                          ? AlertCircle
                          : st.status === "completed_with_gaps"
                            ? AlertTriangle
                            : Circle
                  return (
                    <li key={st.stage_id} className="apr-stage-row" data-status={st.status}>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 font-semibold">
                          <Icon size={14} aria-hidden="true" />
                          {label}
                        </span>
                        <span className="apr-soft-pill">{st.status}{dur ? ` · ${dur}` : ""}</span>
                      </div>
                      {st.summary && <p className="mt-1 text-xs text-muted-foreground">{st.summary}</p>}
                      <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-muted-foreground">
                        {(st.provider || st.model) && <span>{[st.provider, st.model].filter(Boolean).join(" / ")}</span>}
                        {st.items_processed > 0 && <span>Items: {st.items_processed}</span>}
                        {st.retry_count > 0 && <span>Retries: {st.retry_count}</span>}
                      </div>
                      {st.retry_history.length > 0 && (
                        <ul className="mt-1.5 list-disc pl-4 text-[11px] text-warning">
                          {st.retry_history.map((r, ri) => (
                            <li key={ri}>
                              Attempt #{r.attempt}: {r.reason}
                              {r.truncated ? " [Truncation Recovery]" : ""}
                              {r.failover_from ? ` [Failover: ${r.failover_from} → ${r.model}]` : ""}
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  )
                })}
              </ol>
            )}
          </section>
        </div>
      )}

      {/* 11.3 Runtime Configuration (Models, Skills, Tools, Dependency DAG, Review Policy) */}
      {section === "runtime" && (
        <div className="apr-advanced-panel space-y-4" role="tabpanel" aria-label="Runtime Configuration">
          <section className="apr-tech-card">
            <h4 className="apr-tech-title">
              <ClipboardList size={14} aria-hidden="true" />
              {t("proposal.executionPolicy")}
            </h4>
            <p className="mt-1.5 text-xs text-muted-foreground">
              {t("architect.revisionLimits", {
                manager: proposal.execution.max_manager_revisions,
                root: proposal.execution.max_final_revisions,
              })}
              {maxAgents !== undefined ? ` · ${t("proposal.requestedLimit", { count: maxAgents })}` : ""}
            </p>
            {proposal.execution.constraints.length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                {proposal.execution.constraints.map((c, idx) => (
                  <li key={idx}>{c}</li>
                ))}
              </ul>
            )}
          </section>

          <section className="apr-tech-card">
            <h4 className="apr-tech-title">
              <Cpu size={14} aria-hidden="true" />
              {isThai ? "การจัดสรร Model, Skills และ Tools ราย Agent" : "Agent Models, Skills & Tools Matrix"}
            </h4>
            <div className="mt-2 space-y-2">
              {proposal.draft.agents.map(agent => {
                const detail = proposal.agents.find(a => a.agent_id === agent.id)
                const res = resourceList.find(r => r.agent_name?.toLowerCase() === agent.name.toLowerCase())
                return (
                  <div key={agent.id} className="rounded-lg border border-border/70 bg-background/60 p-2.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <strong>{agent.name}</strong>
                      <span className="apr-soft-pill">
                        {detail?.model?.model_id ?? agent.model_id ?? "Unassigned"}
                      </span>
                    </div>
                    {(res?.skills_assigned?.length ?? 0) > 0 && (
                      <p className="mt-1 text-muted-foreground">
                        <strong>Skills:</strong> {res!.skills_assigned!.map(s => s.name).join(", ")}
                      </p>
                    )}
                    {(res?.tools_assigned?.length ?? 0) > 0 && (
                      <p className="mt-0.5 text-muted-foreground">
                        <strong>Tools:</strong> {res!.tools_assigned!.map(tl => tl.name).join(", ")}
                      </p>
                    )}
                    {(res?.missing_capabilities?.length ?? 0) > 0 && (
                      <p className="mt-0.5 text-warning">
                        <strong>Missing:</strong> {res!.missing_capabilities!.map(m => `${m.requested_capability} (${m.kind})`).join(", ")}
                      </p>
                    )}
                  </div>
                )
              })}
            </div>
          </section>

          <section className="apr-tech-card">
            <h4 className="apr-tech-title">
              <GitBranch size={14} aria-hidden="true" />
              {isThai ? `Dependency DAG (${dagNodes.length} งาน · ${parallelGroups.length || 1} Wave)` : `Dependency DAG (${dagNodes.length} Task(s) · ${parallelGroups.length || 1} Wave(s))`}
            </h4>
            {rawDag.has_cycle && (
              <p className="mt-1 text-xs text-destructive" role="alert">
                {isThai ? "ตรวจพบ Circular Dependency ใน DAG" : "Circular dependency detected in DAG."}
              </p>
            )}
            {dagNodes.length === 0 ? (
              <p className="mt-1.5 text-xs text-muted-foreground">
                {isThai ? "ใช้โครงสร้างลำดับขั้น Root → Manager → Specialist มาตรฐาน" : "Standard hierarchical Root → Manager → Specialist execution flow."}
              </p>
            ) : (
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                {dagNodes.map(node => (
                  <li key={node.task_id}>
                    <strong>{node.task_id}</strong> ({node.owner_agent_id}): {node.description}
                    {node.depends_on && node.depends_on.length > 0 ? ` ← [${node.depends_on.join(", ")}]` : ""}
                    {node.reviewer_agent_id ? ` · Reviewer: ${node.reviewer_agent_id}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}

      {/* 11.4 Execution Trace (Raw Events, Failovers, Token Usage & Timing) */}
      {section === "trace" && (
        <div className="apr-advanced-panel space-y-4" role="tabpanel" aria-label="Execution Trace">
          {diagnostics}

          {failovers.length > 0 && (
            <section className="apr-tech-card">
              <h4 className="apr-tech-title">{isThai ? `ประวัติ Provider Failover (${failovers.length})` : `Provider Failover History (${failovers.length})`}</h4>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                {failovers.map((f, idx) => (
                  <li key={idx}>
                    {f.stage_id}: <code>{f.from_model_id}</code> → <code>{f.to_model_id}</code> ({f.reason})
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="apr-tech-card">
            <h4 className="apr-tech-title">
              {isThai ? `Raw Execution Events (${history.length})` : `Raw Execution Events (${history.length})`}
            </h4>
            {history.length === 0 ? (
              <p className="mt-1.5 text-xs text-muted-foreground">
                {isThai ? "ไม่มีบันทึก Event เพิ่มเติม" : "No raw execution events recorded."}
              </p>
            ) : (
              <ol className="mt-2 space-y-1.5 text-xs">
                {history.map((row, idx) => (
                  <li key={idx} className="grid grid-cols-[auto_minmax(0,1fr)] gap-3 border-b border-border/50 pb-1 last:border-0">
                    <time className="font-mono text-[11px] text-muted-foreground" dateTime={row.at}>
                      {new Date(row.at).toLocaleTimeString(i18n.language)}
                    </time>
                    <div className="break-words">
                      <strong>{row.state}</strong>
                      {row.diagnostics?.completed_operation ? ` · ${String(row.diagnostics.completed_operation)}` : ""}
                      {row.diagnostics?.operation_outcome ? ` (${String(row.diagnostics.operation_outcome)})` : ""}
                      {row.diagnostics?.provider_event ? ` · ${String(row.diagnostics.provider_event)}` : ""}
                      {row.diagnostics && (
                        <details className="mt-1">
                          <summary className="cursor-pointer text-muted-foreground">{isThai ? "ข้อมูลเหตุการณ์ JSON" : "Event JSON"}</summary>
                          <pre className="mt-1 whitespace-pre-wrap break-all rounded-md bg-muted p-2">{JSON.stringify(row, null, 2)}</pre>
                        </details>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {proposal.requirements && (
            <details className="apr-tech-card">
              <summary className="cursor-pointer text-xs font-semibold">
                {isThai ? "โจทย์ต้นฉบับ (Original User Brief)" : "Original User Brief"}
              </summary>
              <p className="mt-2 whitespace-pre-wrap text-xs text-muted-foreground">{proposal.requirements}</p>
            </details>
          )}
        </div>
      )}
    </div>
  )
}
