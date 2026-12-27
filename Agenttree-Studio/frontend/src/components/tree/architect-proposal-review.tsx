import { WinterPageAccent } from "@/components/christmas/winter-art"
import { TechnologyArt } from "@/components/technology/technology-art"
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  Check,
  Cpu,
  GitBranch,
  Lightbulb,
  Network,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  Users,
  Workflow,
  Wrench,
} from "lucide-react"
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react"
import { useTranslation } from "react-i18next"

import { IntelligenceCore } from "@/components/intelligence-core"
import {
  ProposedToolsApprovalPanel,
  type ProposedToolDecision,
} from "@/components/tools/proposed-tools-approval-panel"
import { AgentAvatar } from "@/components/tree/agent-detail-drawer"
import { ArchitectAdvancedDetails } from "@/components/tree/architect-advanced-details"
import { ArchitectBlueprint } from "@/components/tree/architect-blueprint"
import { ArchitectKnowledgeSummary } from "@/components/tree/architect-knowledge-summary"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import type {
  AgentDraft,
  ArchitectJob,
  ArchitectProposal,
  ArchitectToolApproval,
  ProvisioningSummary,
  TreeValidation,
} from "@/lib/api"
import "./architect-proposal-review.css"

type ResultTab = "overview" | "knowledge" | "advanced"
type AgentProposal = ArchitectProposal["agents"][number]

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

interface ReviewProps {
  proposal: ArchitectProposal
  approvals: ArchitectToolApproval[]
  name: string
  busy: boolean
  maxAgents?: number
  saved?: boolean
  saveStage?: string
  saveTrigger?: RefObject<HTMLButtonElement | null>
  validation?: TreeValidation
  job?: ArchitectJob | null
  onNameChange: (name: string) => void
  onToolChange: (item: ArchitectToolApproval, checked: boolean) => void
  onSave: (intent?: "draft" | "ready") => void
  onRegenerate: () => void
  onEdit?: () => void
  issues?: ReactNode
  diagnostics?: ReactNode
  learning?: ReactNode
  toolCreationDecisions?: Record<string, ProposedToolDecision>
  onToolCreationDecisionChange?: (proposalToolId: string, patch: Partial<ProposedToolDecision>) => void
  provisioningSummary?: ProvisioningSummary | null
}

function TextList({ values }: { values: string[] }) {
  return (
    <ul className="architect-copy-list">
      {values.map((value, index) => (
        <li key={index}>{value}</li>
      ))}
    </ul>
  )
}

function PlainTeamSummaryPanel({
  proposal,
  counts,
  onSelectAgent,
}: {
  proposal: ArchitectProposal
  counts: ReadonlyMap<string, number>
  onSelectAgent: (agent: AgentDraft) => void
}) {
  const { i18n, t } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const agents = proposal.draft.agents
  const rootAgent = agents.find(a => a.agent_type === "root")
  const managers = agents.filter(a => a.agent_type === "manager")
  const specialists = agents.filter(a => a.agent_type === "specialist")

  // Part 8.3 — Plain-language Team Workflow truthfully derived from actual roles present
  const workflowSummary = useMemo(() => {
    const rootName = rootAgent?.name || (isThai ? "หัวหน้าทีม (Root)" : "Team Lead (Root)")
    if (managers.length > 0 && specialists.length > 0) {
      return isThai
        ? `${rootName} รับโจทย์และกำหนดเป้าหมายหลัก จากนั้นผู้จัดการ ${managers.length} ตำแหน่งจะแบ่งงานและประสานงานกับผู้เชี่ยวชาญ ${specialists.length} ด้าน เพื่อวิเคราะห์ ตรวจสอบคุณภาพ และรวบรวมส่งผลลัพธ์สุดท้ายให้คุณ`
        : `${rootName} receives your request and sets overall goals, ${managers.length} manager(s) coordinate and delegate tasks across ${specialists.length} specialist(s), then review and synthesize the final deliverable.`
    }
    if (specialists.length > 0) {
      return isThai
        ? `${rootName} รับโจทย์และจ่ายงานโดยตรงให้ผู้เชี่ยวชาญ ${specialists.length} ด้านดำเนินการ จากนั้นรวบรวมและตรวจสอบผลลัพธ์ก่อนส่งมอบ`
        : `${rootName} delegates work directly across ${specialists.length} specialist(s), then verifies and consolidates the final result.`
    }
    return isThai
      ? `${rootName} ดูแลการทำงานและประสานงานร่วมกับสมาชิกทีมทั้งหมด ${agents.length} บทบาทเพื่อให้บรรลุเป้าหมายที่กำหนด`
      : `${rootName} coordinates across all ${agents.length} team role(s) to deliver the requested outcome.`
  }, [rootAgent, managers.length, specialists.length, agents.length, isThai])

  return (
    <div className="space-y-3">
      {proposal.effective_configuration && <section className="architect-inspect-section">
        <h4>{t("architectAi.decision")}</h4>
        <p>{t("architectAi.decisionCount", {
          selected: proposal.effective_configuration.selected_agents,
          limit: proposal.effective_configuration.agent_limit,
          topics: proposal.effective_configuration.scope_topics,
        })}</p>
        {proposal.effective_configuration.suggested_agents != null && <p>{t("architectAi.decisionTarget", {
          count: proposal.effective_configuration.suggested_agents,
        })}</p>}
        <p>{t(`architectAi.strategies.${proposal.effective_configuration.strategy}`)}</p>
        <details>
          <summary>{t("architectAi.modelDecisions")}</summary>
          <ul className="architect-copy-list">{agents.map(agent => <li key={agent.id}>
            {agent.name} · {agent.model_id ?? t("architectAi.noBinding")} · {t(`architectAi.binding.${proposal.effective_configuration?.model_decisions[agent.id] ?? "missing"}`)}
          </li>)}</ul>
        </details>
      </section>}
      {/* Part 8.3 — Plain-language Team Workflow */}
      <section className="architect-inspect-section">
        <h4 className="flex items-center gap-1.5">
          <Workflow size={15} aria-hidden="true" className="text-primary" />
          {isThai ? "การทำงานของทีม (Team Workflow)" : "How This Team Works"}
        </h4>
        <p className="leading-relaxed">{workflowSummary}</p>
      </section>

      {/* Part 8.4 — Why This Team (strictly grounded in proposal.objectives & actual agent roles) */}
      <section className="architect-inspect-section">
        <h4 className="flex items-center gap-1.5">
          <Lightbulb size={15} aria-hidden="true" className="text-primary" />
          {isThai ? "เหตุผลที่ออกแบบทีมนี้ (Why This Team)" : "Why This Team Structure"}
        </h4>
        <p className="leading-relaxed">
          {isThai
            ? `ออกแบบให้มีสมาชิกทั้งหมด ${agents.length} บทบาท (${[
                counts.get("root") ? `หัวหน้าทีม ${counts.get("root")}` : null,
                counts.get("manager") ? `ผู้จัดการ ${counts.get("manager")}` : null,
                counts.get("specialist") ? `ผู้เชี่ยวชาญ ${counts.get("specialist")}` : null,
              ]
                .filter(Boolean)
                .join(" · ")}) เพื่อแยกความรับผิดชอบให้ชัดเจนและลดความผิดพลาดระหว่างขั้นตอน`
            : `Structured with ${agents.length} role(s) (${[
                counts.get("root") ? `${counts.get("root")} Root` : null,
                counts.get("manager") ? `${counts.get("manager")} Manager` : null,
                counts.get("specialist") ? `${counts.get("specialist")} Specialist` : null,
              ]
                .filter(Boolean)
                .join(" · ")}) to separate planning, domain execution, and quality review.`}
        </p>
        {proposal.objectives.length > 0 && (
          <div className="mt-2">
            <p className="text-xs font-semibold text-foreground">
              {isThai ? "เป้าหมายหลักที่ทีมนี้รองรับ:" : "Core objectives covered:"}
            </p>
            <TextList values={proposal.objectives.slice(0, 5)} />
          </div>
        )}
      </section>

      {proposal.clarifications.length > 0 && (
        <details className="architect-inspect-section">
          <summary>{isThai ? "คำถามที่ต้องยืนยัน" : "Open questions"}</summary>
          <TextList values={proposal.clarifications} />
        </details>
      )}

      {/* Quick Role Directory — lets users click any Agent even without finding it on the graph */}
      <section className="architect-inspect-section border-b-0">
        <h4 className="flex items-center gap-1.5">
          <Users size={15} aria-hidden="true" className="text-primary" />
          {isThai ? "เลือกดูหน้าที่ของแต่ละ Agent" : "Inspect Individual Agents"}
        </h4>
        <ul className="apr-agent-quicklist">
          {agents.map(ag => (
            <li key={ag.id}>
              <button type="button" className="apr-agent-quickbtn" onClick={() => onSelectAgent(ag)}>
                <AgentAvatar role={ag.agent_type} />
                <span className="min-w-0 flex-1 text-left">
                  <strong className="block truncate text-xs text-foreground">{ag.name}</strong>
                  <span className="block truncate text-[11px] text-muted-foreground">
                    {ag.description.split("\n")[0]}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function AgentInspector({
  agent,
  allAgents,
  detail,
  resourceAssignment,
  dagNodes,
  approvals,
  busy,
  onToolChange,
}: {
  agent: AgentDraft
  allAgents: AgentDraft[]
  detail?: AgentProposal
  resourceAssignment?: ResourceAssignmentView
  dagNodes: DagNodeView[]
  approvals: ArchitectToolApproval[]
  busy: boolean
  onToolChange: ReviewProps["onToolChange"]
}) {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const responsibilities = detail?.responsibilities ?? []
  const suffix = responsibilities.length ? `\n${responsibilities.join("\n")}` : ""
  const description =
    suffix && agent.description.endsWith(suffix)
      ? agent.description.slice(0, -suffix.length)
      : agent.description
  const assignedSkills = resourceAssignment?.skills_assigned ?? []
  const assignedTools = resourceAssignment?.tools_assigned ?? []
  const missingCaps = resourceAssignment?.missing_capabilities ?? []

  // Collaborators derived truthfully from parent/children links
  const parentAgent = agent.parent_agent_id ? allAgents.find(a => a.id === agent.parent_agent_id) : null
  const childAgents = allAgents.filter(a => a.parent_agent_id === agent.id)

  return (
    <>
      {/* Level 1 — Essential Agent Information */}
      {description && <p className="architect-agent-description">{description}</p>}

      {responsibilities.length > 0 && (
        <section className="architect-inspect-section">
          <h4>{isThai ? "หน้าที่หลัก" : t("proposal.responsibilities")}</h4>
          <TextList values={responsibilities} />
        </section>
      )}

      {agent.capabilities.length > 0 && (
        <section className="architect-inspect-section">
          <h4>{isThai ? "ความเชี่ยวชาญ" : t("architect.capabilities")}</h4>
          <ul className="team-capabilities">
            {agent.capabilities.map(capability => (
              <li key={capability}>{capability}</li>
            ))}
          </ul>
        </section>
      )}

      {(parentAgent || childAgents.length > 0) && (
        <section className="architect-inspect-section">
          <h4>{isThai ? "ทำงานร่วมกับ" : "Collaborates With"}</h4>
          <ul className="architect-copy-list">
            {parentAgent && (
              <li>
                <strong>{isThai ? "รายงานต่อ:" : "Reports to:"}</strong> {parentAgent.name}
              </li>
            )}
            {childAgents.length > 0 && (
              <li>
                <strong>{isThai ? "ประสานงาน/ดูแล:" : "Coordinates:"}</strong>{" "}
                {childAgents.map(c => c.name).join(", ")}
              </li>
            )}
          </ul>
        </section>
      )}

      {detail?.review && (
        <section className="architect-inspect-section">
          <h4>{isThai ? "ผลลัพธ์และการตรวจสอบที่รับผิดชอบ" : t("proposal.reviewResponsibility")}</h4>
          <p>{detail.review}</p>
        </section>
      )}

      {/* Level 2 — Supporting Configuration (Model, Skills, Tools) */}
      <section className="architect-inspect-section">
        <h4 className="flex items-center gap-1.5">
          <Cpu aria-hidden="true" className="size-4" />
          {t("proposal.assignedModel")}
        </h4>
        {detail?.model || agent.model_id ? (
          <p className="architect-model-line">
            {detail?.model?.provider_name ?? agent.provider_reference?.name}
            <span>{detail?.model?.model_id ?? agent.model_id}</span>
          </p>
        ) : (
          <p className="text-warning">{t("architect.missingModel")}</p>
        )}
        {detail?.model_requirement && <p className="text-xs">{detail.model_requirement}</p>}
      </section>

      {assignedSkills.length > 0 && (
        <section className="architect-inspect-section">
          <h4>{isThai ? "Skills ที่ได้รับมอบหมาย" : "Assigned Skills"}</h4>
          <ul className="architect-copy-list">
            {assignedSkills.map((sk, idx) => (
              <li key={`${sk.id ?? sk.name}-${idx}`}>
                <strong>{sk.name}</strong>
                {sk.reason && <details><summary>{t("refinement.advanced")}</summary><p>{sk.reason}</p></details>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="architect-inspect-section">
        <h4 className="flex items-center gap-1.5">
          <Wrench aria-hidden="true" className="size-4" />
          {t("proposal.toolBindings")}
        </h4>
        {resourceAssignment?.tools_required === false && <p>{t("teamWorkspace.noExtraTool")}</p>}
        {resourceAssignment?.tool_decision_reason && <details><summary>{t("refinement.advanced")}</summary><p>{resourceAssignment.tool_decision_reason}</p></details>}
        {assignedTools.length > 0 && (
          <ul className="architect-copy-list">
            {assignedTools.map((tl, idx) => (
              <li key={`${tl.id ?? tl.name}-${idx}`}>
                <strong>{tl.name}</strong> ({tl.tool_type ?? "tool"})
                {tl.reason && <details><summary>{t("refinement.advanced")}</summary><p>{tl.reason}</p></details>}
              </li>
            ))}
          </ul>
        )}
        {missingCaps.length > 0 && (
          <ul className="mt-2 space-y-1 text-xs text-warning">
            {missingCaps.map((mc, idx) => (
              <li key={`${mc.requested_capability}-${idx}`}>
                <strong>Missing ({mc.kind}):</strong> {mc.requested_capability} — {mc.reason}
              </li>
            ))}
          </ul>
        )}
        {detail?.tool_need && (
          <>
            <p className="text-warning">{t("architect.requiredOperation", detail.tool_need)}</p>
            {detail.tool_need.brief_excerpt && <blockquote>{detail.tool_need.brief_excerpt}</blockquote>}
          </>
        )}
        {detail && detail.tools.length > 0 && (
          <fieldset className="architect-proposal-tools">
            <legend>{t("architect.suggestedTools")}</legend>
            {detail.tools.map(tool => {
              const item = { agent_id: agent.id, tool_id: tool.tool_id }
              const checked = approvals.some(value => value.agent_id === agent.id && value.tool_id === tool.tool_id)
              return (
                <label key={tool.tool_id}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={busy || !tool.can_bind}
                    onChange={event => onToolChange(item, event.target.checked)}
                  />
                  <span>
                    <strong>{tool.name}</strong> · {tool.reason}
                    {!tool.can_bind && <small>{t("architect.toolNeedsEvidence")}</small>}
                  </span>
                </label>
              )
            })}
          </fieldset>
        )}
        {!detail?.tools.length && !detail?.tool_need && !assignedTools.length && !resourceAssignment?.tool_decision_reason && (
          <p className="text-xs">
            {isThai
              ? "Agent นี้ทำงานด้วยการวิเคราะห์และเหตุผล ไม่จำเป็นต้องเชื่อมต่อเครื่องมือภายนอก"
              : "Reasoning-focused Agent; no external Tool required."}
          </p>
        )}
      </section>

      {dagNodes.length > 0 && (
        <details className="architect-inspect-section">
          <summary className="flex items-center gap-1.5">
            <GitBranch aria-hidden="true" className="size-3.5" />
            {isThai ? `ลำดับงานที่รับผิดชอบ (${dagNodes.length})` : `Task Dependencies (${dagNodes.length})`}
          </summary>
          <ul className="architect-copy-list">
            {dagNodes.map(node => (
              <li key={node.task_id}>
                <strong>{node.task_id}</strong>: {node.description}
                {node.depends_on && node.depends_on.length > 0 && ` ← [${node.depends_on.join(", ")}]`}
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* Collapsed System Instructions & Runtime Settings (never shown raw on Overview!) */}
      <details className="architect-inspect-section">
        <summary>{t("architect.instructions")}</summary>
        <p className="text-xs">{agent.system_instruction || t("refinement.noInstructions")}</p>
      </details>

      {(detail?.requires_streaming || (agent.settings && Object.keys(agent.settings).length > 0)) && (
        <details className="architect-inspect-section border-b-0">
          <summary>{t("refinement.advanced")}</summary>
          {detail?.requires_streaming && <p className="text-xs">{t("proposal.requiresStreaming")}</p>}
          {agent.settings && <pre>{JSON.stringify(agent.settings, null, 2)}</pre>}
        </details>
      )}
    </>
  )
}

export function ArchitectProposalReview({
  proposal,
  approvals,
  name,
  busy,
  maxAgents,
  saved,
  saveStage,
  saveTrigger,
  validation,
  job,
  onNameChange,
  onToolChange,
  onSave,
  onEdit,
  onRegenerate,
  issues,
  diagnostics,
  learning,
  toolCreationDecisions,
  onToolCreationDecisionChange,
  provisioningSummary,
}: ReviewProps) {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const [activeTab, setActiveTab] = useState<ResultTab>("overview")
  const [selected, setSelected] = useState<AgentDraft | null>(null)
  const [compact, setCompact] = useState(() => Boolean(window.matchMedia?.("(max-width: 960px)").matches))
  const [inspectorOpen, setInspectorOpen] = useState(() => !compact)
  const [workspace, setWorkspace] = useState<HTMLDivElement | null>(null)

  const header = useRef<HTMLElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const inspectorId = useId()
  const inspectorTitleId = useId()

  const details = useMemo(() => new Map(proposal.agents.map(agent => [agent.agent_id, agent])), [proposal.agents])
  const counts = useMemo(() => {
    const map = new Map<string, number>()
    for (const agent of proposal.draft.agents) map.set(agent.agent_type, (map.get(agent.agent_type) ?? 0) + 1)
    return map
  }, [proposal.draft.agents])

  useEffect(() => {
    const media = window.matchMedia?.("(max-width: 960px)")
    if (!media) return
    function resize(event: MediaQueryListEvent) {
      setCompact(event.matches)
      setInspectorOpen(!event.matches)
    }
    media.addEventListener?.("change", resize)
    return () => media.removeEventListener?.("change", resize)
  }, [])

  useLayoutEffect(() => {
    if (!workspace || compact) return
    function measure() {
      if (workspace) workspace.style.setProperty("--proposal-offset", `${Math.max(0, workspace.getBoundingClientRect().top + window.scrollY)}px`)
    }
    measure()
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure)
    if (header.current) observer?.observe(header.current)
    if (workspace.previousElementSibling) observer?.observe(workspace.previousElementSibling)
    window.addEventListener("resize", measure)
    return () => {
      observer?.disconnect()
      window.removeEventListener("resize", measure)
    }
  }, [workspace, compact])

  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = 0
    if (selected && !compact && inspectorOpen) title.current?.focus({ preventScroll: true })
  }, [selected, compact, inspectorOpen])

  const issuesByAgent = useMemo(() => {
    const map = new Map<string, string[]>()
    for (const issue of validation?.errors ?? []) {
      if (issue.agent_id) {
        map.set(issue.agent_id, [...(map.get(issue.agent_id) ?? []), issue.message])
      }
    }
    return map
  }, [validation?.errors])

  const resourceMap = useMemo(() => {
    const raw = (proposal.resource_assignments ?? {}) as Record<string, ResourceAssignmentView>
    const byName = new Map<string, ResourceAssignmentView>()
    for (const entry of Object.values(raw)) {
      if (entry?.agent_name) byName.set(entry.agent_name.toLowerCase(), entry)
    }
    return byName
  }, [proposal.resource_assignments])

  const dagNodesAll = useMemo(() => {
    const raw = (proposal.dependency_dag ?? {}) as { nodes?: DagNodeView[] }
    return Array.isArray(raw.nodes) ? raw.nodes : []
  }, [proposal.dependency_dag])

  const validationErrors = validation?.errors ?? []
  const hasUnresolvedGaps = proposal.draft_status === "draft_with_unresolved_gaps" || Boolean(proposal.learning_gate_override?.approved)
  const hasGaps = proposal.draft_status === "draft_with_gaps"
  const blockedErrors = validationErrors.filter(e => e.code === "learning_gate_blocked_override" || e.step === "learning_gate")

  // Part 7.1 — NEVER show Approve & Ready button if backend disallows!
  const canApproveReady = Boolean(validation?.valid && !hasUnresolvedGaps && blockedErrors.length === 0)

  const readinessPill = saved
    ? { tone: "ok" as const, label: isThai ? "บันทึกทีมแล้ว" : "Team Saved" }
    : hasUnresolvedGaps
      ? { tone: "danger" as const, label: isThai ? "ฉบับร่างมีช่องว่างความรู้สำคัญ" : "Draft With Unresolved Gaps" }
      : hasGaps
        ? { tone: "warn" as const, label: isThai ? "พร้อมบันทึก (มีข้อควรทราบด้านความรู้)" : "Ready to Review (With Gaps)" }
        : canApproveReady
          ? { tone: "ok" as const, label: isThai ? "ผ่านการตรวจสอบ · รออนุมัติ" : "Validated · Awaiting approval" }
          : { tone: "warn" as const, label: isThai ? "รอตรวจสอบ/อนุมัติก่อนใช้งาน" : "Review Required" }

  const selectedResource = selected ? resourceMap.get(selected.name.toLowerCase()) : undefined
  const selectedDagNodes = selected
    ? dagNodesAll.filter(n => n.owner_agent_id === selected.id || n.owner_agent_id === selectedResource?.agent_id)
    : []

  const tabs: Array<{ id: ResultTab; labelTh: string; labelEn: string; icon: typeof Network }> = [
    { id: "overview", labelTh: "โครงสร้างทีม", labelEn: "Team Overview", icon: Network },
    { id: "knowledge", labelTh: "ความรู้ที่นำมาใช้", labelEn: "Research & Knowledge", icon: BookOpen },
    { id: "advanced", labelTh: "รายละเอียดขั้นสูง", labelEn: "Advanced Details", icon: SlidersHorizontal },
  ]

  const agentInspector = (
            <aside
              id={inspectorId}
              className="architect-proposal-inspector tech-section tech-interactive"
              aria-labelledby={inspectorTitleId}
            >
              <TechnologyArt kind="archive" location="proposal-inspector" seed={selected?.id} className="tech-corner" ambient />
              {selected && (
                <button
                  type="button"
                  className="architect-rationale-back"
                  onClick={() => {
                    setSelected(null)
                    if (!compact) trigger.current?.focus({ preventScroll: true })
                  }}
                >
                  <ArrowLeft aria-hidden="true" className="size-4" />
                  {t("proposal.designRationale")}
                </button>
              )}
              <header className="architect-inspector-header">
                {selected ? <AgentAvatar role={selected.agent_type} /> : <Users aria-hidden="true" />}
                <div className="min-w-0">
                  <h3 ref={title} id={inspectorTitleId} tabIndex={-1}>
                    {selected?.name ?? t("proposal.designRationale")}
                  </h3>
                  {selected ? (
                    <p>{t(`architect.roles.${selected.agent_type}`)}</p>
                  ) : (
                    <p>{isThai ? "คลิกที่ Agent บนแผนผังเพื่อดูรายละเอียด" : "Select an Agent in the graph to inspect details"}</p>
                  )}
                </div>
              </header>
              <div ref={scroll} className="architect-inspector-content" tabIndex={0} role="region" aria-labelledby={inspectorTitleId}>
                <div className="motion-reveal" key={selected?.id ?? "overview-summary"}>
                  {selected ? (
                    <div key={selected.id}>
                      {issuesByAgent.has(selected.id) && (
                        <ul className="mb-2 list-disc ps-5 text-warning">
                          {issuesByAgent.get(selected.id)?.map((message, index) => (
                            <li key={index}>{message}</li>
                          ))}
                        </ul>
                      )}
                      <AgentInspector
                        agent={selected}
                        allAgents={proposal.draft.agents}
                        detail={details.get(selected.id)}
                        resourceAssignment={selectedResource}
                        dagNodes={selectedDagNodes}
                        approvals={approvals}
                        busy={busy || Boolean(saved)}
                        onToolChange={onToolChange}
                      />
                    </div>
                  ) : (
                    <PlainTeamSummaryPanel
                      proposal={proposal}
                      counts={counts}
                      onSelectAgent={ag => setSelected(ag)}
                    />
                  )}
                </div>
              </div>
            </aside>
  )

  return (
    <section
      className="studio-architect-preview architect-proposal"
      data-save-stage={saveStage}
      aria-label={t("architect.preview")}
    >
      <WinterPageAccent scene="proposal" />

      {/* PART 7.1 — CLEAN, MINIMAL RESULT HEADER (zero 6-KPI clutter!) */}
      <header ref={header} className="apr-header">
        <div className="apr-header-main">
          <div className="architect-proposal-identity">
            <IntelligenceCore variant="architect" size={46} active={false} state="completed" />
            <div className="min-w-0">
              <div className="architect-status-row">
                <span className="architect-status-pill" data-tone={readinessPill.tone}>
                  {readinessPill.label}
                </span>
                <span className="architect-status-pill" data-tone="neutral">
                  {proposal.draft.agents.length} {isThai ? "เอเจนต์" : "agents"}
                </span>
              </div>
              <h2>{proposal.draft.name}</h2>
              <p>{proposal.draft.description}</p>
            </div>
          </div>

          <form
            className="architect-proposal-actions"
            onSubmit={event => {
              event.preventDefault()
              onSave()
            }}
          >
            <div className="architect-proposal-name">
              <Label htmlFor="architect-draft-name">{t("architect.draftName")}</Label>
              <Input
                id="architect-draft-name"
                value={name}
                maxLength={160}
                disabled={busy || saved}
                onChange={event => onNameChange(event.target.value)}
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button asChild>
                <button ref={saveTrigger} type="submit" disabled={!name.trim() || busy || saved}>
                  <Check aria-hidden="true" className="size-4" />
                  {t("teamSave.title")}
                </button>
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={!name.trim() || busy || saved}
                onClick={onEdit ?? (() => onSave("draft"))}
              >
                {onEdit ? (isThai ? "แก้ไขทีม" : "Edit team") : (isThai ? "บันทึกฉบับร่าง" : "Save Draft")}
              </Button>
              {canApproveReady && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!name.trim() || busy || saved}
                  onClick={() => onSave("ready")}
                >
                  {isThai ? "อนุมัติและตั้งเป็น Ready" : "Save & Mark Ready"}
                </Button>
              )}
              <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onRegenerate}>
                <Sparkles aria-hidden="true" className="size-4" />
                {t("proposal.newGeneration")}
              </Button>
            </div>
          </form>
        </div>

        {/* Part 9.5 — Prominent Warning Callout if Critical Gaps / Override / Validation Issues Exist */}
        {(hasUnresolvedGaps || hasGaps) && (
          <div
            role={hasUnresolvedGaps ? "alert" : "status"}
            className="apr-header-warning"
            data-severity={hasUnresolvedGaps ? "danger" : "warn"}
          >
            {hasUnresolvedGaps ? (
              <ShieldAlert size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            ) : (
              <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            )}
            <p className="text-xs leading-relaxed">
              {hasUnresolvedGaps
                ? isThai
                  ? `ทีมนี้ถูกสร้างแบบ Override โดยมีช่องว่างความรู้สำคัญที่ยังไม่ได้รับการยืนยัน (บันทึกได้เฉพาะฉบับร่าง Draft จนกว่าจะตรวจสอบเพิ่มเติม)${proposal.learning_gate_override?.reason ? ` — เหตุผล: "${proposal.learning_gate_override.reason}"` : ""}`
                  : `Created via Override with unresolved critical knowledge gaps (can be saved as Draft only until verified)${proposal.learning_gate_override?.reason ? ` — Reason: "${proposal.learning_gate_override.reason}"` : ""}`
                : isThai
                  ? "มีหัวข้อความรู้เสริมบางรายการที่ข้อมูลยังไม่สมบูรณ์ คุณสามารถตรวจสอบรายละเอียดได้ที่แท็บ 'ความรู้ที่นำมาใช้'"
                  : "Some non-critical knowledge topics remain partially verified. Review them in the Research & Knowledge tab."}
            </p>
          </div>
        )}

        {/* PART 7 — 3-TAB PROGRESSIVE DISCLOSURE NAVIGATION */}
        <nav className="apr-tabs" role="tablist" aria-label={isThai ? "มุมมองผลลัพธ์ทีม AI" : "Team Result Views"}>
          {tabs.map((tab, index) => {
            const Icon = tab.icon
            const isActive = activeTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                id={`apr-tab-${tab.id}`}
                aria-selected={isActive}
                tabIndex={isActive ? 0 : -1}
                onKeyDown={event => {
                  const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
                    : event.key === "ArrowRight" ? (index + 1) % tabs.length
                      : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : -1
                  if (next < 0) return
                  event.preventDefault()
                  const nextTab = tabs[next].id
                  setActiveTab(nextTab)
                  document.getElementById("apr-tab-" + nextTab)?.focus()
                }}
                aria-controls={`apr-panel-${tab.id}`}
                className="apr-tab-btn"
                data-active={isActive || undefined}
                onClick={() => setActiveTab(tab.id)}
              >
                <Icon size={15} aria-hidden="true" />
                <span>{isThai ? tab.labelTh : tab.labelEn}</span>
              </button>
            )
          })}
        </nav>
      </header>

      {/* TAB 1 (DEFAULT) — TEAM OVERVIEW (Part 8; NO 10-step timeline, NO Learning Journey!) */}
      {activeTab === "overview" && (
        <div id="apr-panel-overview" role="tabpanel" aria-labelledby="apr-tab-overview" className="apr-panel">
          {issues && validationErrors.length > 0 && <details className="apr-issues-stack">
            <summary>{t("architect.validationIssues")} ({validationErrors.length})</summary>
            <div tabIndex={0} role="region" aria-label={t("architect.validationIssues")}>{issues}</div>
          </details>}

          {((proposal.proposed_tools?.length ?? 0) > 0 || provisioningSummary) && (
            <div className="mb-3">
              <ProposedToolsApprovalPanel
                proposedTools={proposal.proposed_tools ?? []}
                agents={proposal.draft.agents.map(a => ({ id: a.id, name: a.name, role: a.agent_type }))}
                decisions={toolCreationDecisions ?? {}}
                onDecisionChange={(id, patch) => onToolCreationDecisionChange?.(id, patch)}
                provisioningSummary={provisioningSummary ?? null}
                disabled={busy || Boolean(saved)}
              />
            </div>
          )}

          <div ref={setWorkspace} className="architect-proposal-workspace" data-inspector={inspectorOpen && !compact ? "open" : "closed"}>
            <ArchitectBlueprint
              agents={proposal.draft.agents}
              details={details}
              selectedId={selected?.id ?? null}
              inspectorId={inspectorId}
              inspectorToggle={<Button size="sm" variant="outline" aria-expanded={inspectorOpen} onClick={event => {
                trigger.current = event.currentTarget
                setInspectorOpen(value => !value)
              }}>{t(inspectorOpen ? "architectAi.hideInspector" : "architectAi.inspect")}</Button>}
              issuesByAgent={issuesByAgent}
              onSelect={(agent, node) => {
                trigger.current = node
                setSelected(agent)
                setInspectorOpen(true)
              }}
            />

            {compact ? <Dialog open={inspectorOpen} onOpenChange={setInspectorOpen}>
              <DialogContent className="architect-inspector-sheet" aria-describedby={undefined} onCloseAutoFocus={event => {
                if (trigger.current) { event.preventDefault(); trigger.current.focus({ preventScroll: true }) }
              }}>
                <DialogHeader className="sr-only"><DialogTitle>{t("architectAi.inspect")}</DialogTitle></DialogHeader>
                {agentInspector}
              </DialogContent>
            </Dialog> : inspectorOpen && agentInspector}
          </div>
        </div>
      )}

      {/* TAB 2 — RESEARCH & KNOWLEDGE (Part 9: Plain language, Accepted-Only used sources) */}
      {activeTab === "knowledge" && (
        <div id="apr-panel-knowledge" role="tabpanel" aria-labelledby="apr-tab-knowledge" className="apr-panel">
          <ArchitectKnowledgeSummary
            proposal={proposal}
            onOpenAdvanced={() => {
              setActiveTab("advanced")
              document.getElementById("apr-tab-advanced")?.focus()
            }}
          />
        </div>
      )}

      {/* TAB 3 — ADVANCED DETAILS (Part 11: Lazy-rendered ONLY when active!) */}
      {activeTab === "advanced" && (
        <div id="apr-panel-advanced" role="tabpanel" aria-labelledby="apr-tab-advanced" className="apr-panel">
          <ArchitectAdvancedDetails
            proposal={proposal}
            job={job}
            maxAgents={maxAgents}
            learning={learning}
            diagnostics={diagnostics}
          />
        </div>
      )}
    </section>
  )
}
