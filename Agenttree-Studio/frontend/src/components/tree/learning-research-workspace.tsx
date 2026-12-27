import { useState, type ReactNode } from "react"
import {
  Activity,
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  ExternalLink,
  Filter,
  Globe2,
  LoaderCircle,
  Pause,
  Pencil,
  Play,
  PlusCircle,
  Search,
  ShieldAlert,
  Sparkles,
  Square,
} from "lucide-react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import type {
  ArchitectJob,
  EvidenceLibraryItem,
  LearningGateDiagnostics,
  RequirementSufficiencyItem,
  ResearchMode,
} from "@/lib/api"

type EvidenceFilter = "all" | "accepted" | "rejected" | "pending" | "ineligible" | "insufficient"

function requiredTopic(req: RequirementSufficiencyItem) {
  return req.priority !== "supplementary" && req.priority !== "optional"
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function safeHost(url?: string | null): string {
  if (!url) return ""
  try {
    return new URL(url).hostname.replace(/^www\./, "")
  } catch {
    return ""
  }
}

function safeHref(url?: string | null): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href
  } catch {
    return null
  }
  return null
}

function humanTitle(req: RequirementSufficiencyItem): string {
  const candidate = (req.title || "").trim()
  if (candidate && !UUID_PATTERN.test(candidate)) return candidate
  const topic = (req.topic || "").replace(/_/g, " ").trim()
  if (topic && !UUID_PATTERN.test(topic)) return topic
  return (req.description || "Knowledge Topic").slice(0, 88)
}

function requirementVisual(req: RequirementSufficiencyItem, isThai: boolean): {
  tone: "ok" | "warn" | "danger" | "active" | "idle"
  label: string
} {
  const st = (req.status || "").toUpperCase()
  if (req.contradictions?.length || st === "ERROR") {
    return { tone: "danger", label: isThai ? "พบข้อขัดแย้ง / ข้อผิดพลาด" : "Conflict / Error" }
  }
  if (st === "SUFFICIENT" || st === "MET") {
    return { tone: "ok", label: isThai ? "ผ่านเกณฑ์แล้ว" : "Verified" }
  }
  if (st === "RESEARCHING") {
    return { tone: "active", label: isThai ? "กำลังค้นคว้า" : "Researching" }
  }
  if (st === "PENDING") {
    return { tone: "idle", label: isThai ? "รอตรวจสอบ" : "Queued" }
  }
  if (st === "PARTIAL") {
    return { tone: "warn", label: isThai ? "พบข้อมูลบางส่วน" : "Partial" }
  }
  if (st === "BLOCKED") {
    return { tone: "warn", label: isThai ? "ยังขาดหลักฐานสำคัญ" : "Needs Evidence" }
  }
  if (st === "NEEDS_REVIEW") {
    return { tone: "warn", label: isThai ? "รอการยืนยัน" : "Needs Review" }
  }
  if (st === "INSUFFICIENT" || st === "MISSING") {
    return { tone: "warn", label: isThai ? "พบข้อมูลยังไม่ครบ" : "Incomplete" }
  }
  return { tone: "idle", label: isThai ? "ยังไม่เริ่มค้น" : "Not Started" }
}

function researchStatusText(
  termination: string | null | undefined,
  isRunning: boolean,
  isThai: boolean,
): { label: string; tone: "ok" | "warn" | "danger" | "active" } {
  if (isRunning && !termination) {
    return { label: isThai ? "กำลังค้นคว้าและตรวจสอบข้อมูล" : "Researching & Verifying", tone: "active" }
  }
  switch (termination) {
    case "sufficient_after_research":
      return { label: isThai ? "ค้นคว้าครบตามเกณฑ์แล้ว" : "Research Complete", tone: "ok" }
    case "internal_sufficient":
      return { label: isThai ? "ใช้ความรู้เดิมเพียงพอแล้ว" : "Satisfied from Memory", tone: "ok" }
    case "not_required":
      return { label: isThai ? "ไม่จำเป็นต้องค้นเพิ่มเติม" : "No External Search Needed", tone: "ok" }
    case "research_budget":
    case "research_deadline":
      return { label: isThai ? "ครบงบประมาณการค้นคว้า" : "Research Budget Reached", tone: "warn" }
    case "paused":
      return { label: isThai ? "พักการค้นคว้าชั่วคราว" : "Research Paused", tone: "warn" }
    case "stopped":
      return { label: isThai ? "หยุดการค้นคว้าโดยผู้ใช้" : "Stopped by User", tone: "warn" }
    case "no_progress":
    case "no_more_topics":
    case "strategy_exhausted":
    case "no_safe_topic":
      return { label: isThai ? "ยังขาดหลักฐานหลังลองคำค้นที่ใช้ได้" : "Research limited · evidence still needed", tone: "warn" }
    case "research_unavailable":
      return { label: isThai ? "บริการค้นหาไม่พร้อมใช้งาน" : "Search Unavailable", tone: "danger" }
    default:
      return isRunning
        ? { label: isThai ? "กำลังตรวจความรู้" : "Checking knowledge", tone: "active" }
        : { label: isThai ? "ผลการตรวจความรู้" : "Knowledge review", tone: "warn" }
  }
}

export function LearningResearchWorkspace({
  job,
  gateDiag,
  isRunning,
  elapsedSeconds,
  actionBusy,
  onPause,
  onResume,
  onStop,
  onExtendBudget,
  onReclassify,
  activity,
  onCancel,
}: {
  job: ArchitectJob
  gateDiag: LearningGateDiagnostics
  isRunning: boolean
  elapsedSeconds?: number
  actionBusy?: boolean
  activity?: ReactNode
  onCancel?: () => void
  onPause?: () => void
  onResume?: () => void
  onStop?: () => void
  onExtendBudget?: (opts: {
    extra_iterations: number
    extra_queries: number
    extra_documents: number
    extra_seconds: number
    research_mode?: ResearchMode | null
  }) => void
  onReclassify?: (payload: {
    primary_domain: string
    display_name?: string
    search_concepts?: string[]
    reason: string
    resume_research: boolean
  }) => void
}) {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")

  const intent = gateDiag.intent_analysis ?? null
  const primaryDomain = intent?.primary_domain ?? null
  const reqs: RequirementSufficiencyItem[] =
    gateDiag.requirement_sufficiency && gateDiag.requirement_sufficiency.length > 0
      ? gateDiag.requirement_sufficiency
      : (gateDiag.missing_requirements ?? []).map((m, idx) => {
          const reqId = m.requirement_id ?? `missing-${idx}`
          const desc = m.description ?? ""
          return {
            requirement_id: reqId,
            category: m.category ?? "DOMAIN_KNOWLEDGE",
            domain: m.domain ?? "general",
            topic: m.topic ?? "general",
            title: m.title || m.topic?.replaceAll("_", " ") || desc.slice(0, 80),
            subdomain: m.topic ?? "general",
            priority: m.priority ?? "required",
            description: desc,
            is_critical: m.priority === "critical" || (gateDiag.critical_missing_ids ?? []).includes(reqId),
            critical_reason: m.critical_reason ?? undefined,
            score: 0,
            coverage_pct: 0,
            coverage_computed: false,
            status: "MISSING",
            reason: m.critical_reason ?? "",
            accepted_evidence_ids: [],
            pending_evidence_ids: [],
            rejected_evidence: [],
            missing_information: desc ? [desc] : [],
          }
        })
  const nonDomainReqs = gateDiag.non_domain_requirements ?? []
  const research = gateDiag.research
  const evLibrary: EvidenceLibraryItem[] = gateDiag.evidence_library?.length
    ? gateDiag.evidence_library
    : (gateDiag.discovered_evidence ?? [])
  const evCounts = gateDiag.evidence_counts

  const [expandedReqId, setExpandedReqId] = useState<string | null>(null)
  const [evFilter, setEvFilter] = useState<EvidenceFilter>("accepted")
  const [evLimit, setEvLimit] = useState(10)
  const [view, setView] = useState<"activity" | "topics" | "sources">("activity")
  const [confirmStop, setConfirmStop] = useState(false)
  const [showReclassify, setShowReclassify] = useState(false)
  const [reclassDomain, setReclassDomain] = useState(primaryDomain?.domain_name ?? "")
  const [reclassDisplay, setReclassDisplay] = useState(primaryDomain?.display_name ?? "")
  const [reclassConcepts, setReclassConcepts] = useState((primaryDomain?.search_concepts ?? []).join(", "))
  const [reclassReason, setReclassReason] = useState("")
  const [showExtend, setShowExtend] = useState(false)
  const [extendMode, setExtendMode] = useState<ResearchMode>((research?.mode as ResearchMode) || "extended")
  const [extraIters, setExtraIters] = useState(3)
  const [extraQueries, setExtraQueries] = useState(4)

  const totalReqs = gateDiag.domain_requirements_count ?? reqs.length
  const completedReqs = gateDiag.completed_requirements_count ?? reqs.filter(r => requirementVisual(r, isThai).tone === "ok").length
  const remainingReqs = gateDiag.remaining_requirements_count ?? Math.max(0, totalReqs - completedReqs)
  const critMissing = gateDiag.critical_missing_ids?.length ?? 0
  const contradictions = gateDiag.contradictions_detected ?? 0
  const requiredReqs = reqs.filter(requiredTopic)
  const additionalReqs = reqs.filter(req => !requiredTopic(req))
  const topicGroups = [
    { label: isThai ? "ความรู้ที่จำเป็น" : "Required knowledge", items: requiredReqs },
    { label: isThai ? "ความรู้เพิ่มเติม" : "Supplementary and optional knowledge", items: additionalReqs },
  ]
  const passedTopics = (items: RequirementSufficiencyItem[]) => items.filter(req => req.score === 1).length
  const statusLabel = gateDiag.sufficiency_status === "READY_WITH_GAPS"
    ? (isThai ? "ข้อมูลหลักเพียงพอแล้ว ยังมีข้อมูลเสริมบางส่วนที่ไม่พบ" : "Ready to design · supplementary gaps remain")
    : gateDiag.sufficiency_status === "READY"
      ? (isThai ? "ความรู้ที่จำเป็นครบแล้ว กำลังเริ่มออกแบบทีม" : "Required knowledge is ready for team design")
      : null
  const resStatus = statusLabel ? { label: statusLabel, tone: "ok" } : researchStatusText(research?.termination, isRunning, isThai)
  const budget = research?.budget
  const isNotRequired = gateDiag.sufficiency_status === "NOT_REQUIRED"

  const filteredEvidence = evLibrary.filter(item => {
    const st = (item.status || "").toLowerCase()
    if (evFilter === "all") return true
    if (evFilter === "accepted") return st === "accepted"
    if (evFilter === "rejected") return st === "rejected" || st === "expired"
    if (evFilter === "ineligible") return st === "ineligible"
    if (evFilter === "pending") return st === "pending_evaluation" || st === "pending"
    if (evFilter === "insufficient") return st === "insufficient_evidence"
    return true
  })

  const latestIter = research?.iterations?.at(-1)
  const latestDiag = [...(job.history ?? [])].reverse().find(h => h.diagnostics?.active_query)?.diagnostics
  const currentQuery = gateDiag.is_live ? gateDiag.current_query : null
  const activeQuery = currentQuery || latestIter?.query || latestDiag?.active_query || null
  const activeRequirement = reqs.find(r => r.requirement_id === gateDiag.current_requirement_id)
  const activeTopicTitle =
    gateDiag.current_requirement_title ||
    (activeRequirement ? humanTitle(activeRequirement) : null)
  const activeRound = gateDiag.current_round ?? research?.iterations_count ?? 0
  const displayElapsed = elapsedSeconds ?? (typeof gateDiag.elapsed_seconds === "number" ? Math.round(gateDiag.elapsed_seconds) : undefined)

  const canPauseNow = Boolean(isRunning && onPause && job.can_pause !== false)
  const canStopNow = Boolean(isRunning && onStop && job.can_stop !== false)
  const canResumeNow = Boolean(
    !isRunning && onResume && !(research?.mode === "continuous" && ["research_budget", "research_deadline"].includes(research.termination ?? "")) && (job.state === "paused" || job.state === "stopped" || job.can_continue_research || research?.can_continue_research),
  )
  const canExtendNow = Boolean(!isRunning && onExtendBudget && job.can_extend_budget !== false && ["blocked", "paused", "stopped"].includes(job.state))
  const canReclassifyNow = Boolean(!isRunning && onReclassify && ["blocked", "paused", "stopped", "failed"].includes(job.state))

  return (
    <div className="lrw-root">
      {/* Level 1 — Clean Live Status & Research Controls Banner */}
      <section className="lrw-card lrw-dashboard" aria-label={isThai ? "ภาพรวมการเรียนรู้และค้นคว้า" : "Learning and Research Overview"}>
        <div className="lrw-dash-header">
          <div className="min-w-0 flex-1">
            <div className="lrw-dash-title-row">
              <span className="lrw-status-pill" data-tone={resStatus.tone}>
                {isRunning && <LoaderCircle size={12} className="lrw-spin" aria-hidden="true" />}
                {resStatus.label}
              </span>
            </div>
          </div>

          {(canPauseNow || canStopNow || canResumeNow || canExtendNow || canReclassifyNow || onCancel) && (
            <div className="lrw-controls" role="toolbar" aria-label={isThai ? "ปุ่มควบคุมการค้นคว้า" : "Research Controls"}>
              {canPauseNow && (
                <Button size="sm" variant="outline" disabled={actionBusy} onClick={onPause}>
                  <Pause size={14} />{isThai ? "พักการค้นคว้า" : "Pause Research"}
                </Button>
              )}
              {canStopNow && (
                <Button size="sm" variant="outline" disabled={actionBusy} onClick={() => setConfirmStop(true)}>
                  <Square size={13} />{isThai ? "หยุดค้นคว้า" : "Stop Research"}
                </Button>
              )}
              {canResumeNow && (
                <Button size="sm" disabled={actionBusy} onClick={onResume}>
                  <Play size={14} />{isThai ? "ค้นคว้าต่อ" : "Resume Research"}
                </Button>
              )}
              {canExtendNow && (
                <Button size="sm" variant="outline" disabled={actionBusy} onClick={() => setShowExtend(v => !v)}>
                  <PlusCircle size={14} />{isThai ? "เพิ่มงบการค้น" : "Extend Budget"}
                </Button>
              )}
              {canReclassifyNow && (
                <Button size="sm" variant="outline" disabled={actionBusy} onClick={() => setShowReclassify(v => !v)}>
                  <Pencil size={13} />{isThai ? "แก้ความเข้าใจโจทย์" : "Edit Domain"}
                </Button>
              )}
              {onCancel && <Button size="sm" variant="ghost" disabled={actionBusy} onClick={onCancel}>
                {isThai ? "ยกเลิกการสร้างทีม" : "Cancel team generation"}
              </Button>}
            </div>
          )}
        </div>
        <Dialog open={confirmStop} onOpenChange={setConfirmStop}>
          <DialogContent><DialogHeader>
            <DialogTitle>{isThai ? "หยุดการค้นคว้าหรือไม่" : "Stop research?"}</DialogTitle>
            <DialogDescription>{passedTopics(requiredReqs) < requiredReqs.length
              ? (isThai ? "ยังขาดความรู้ที่จำเป็น การออกแบบทีมจะรอจนกว่าจะมีหลักฐานเพียงพอ" : "Required knowledge still has gaps. Team design will wait for sufficient evidence.")
              : (isThai ? "ระบบจะหยุดส่งคำค้นและเก็บหลักฐานที่พบแล้ว" : "Further searches will stop and the evidence found so far will be kept.")}</DialogDescription>
          </DialogHeader><DialogFooter>
            <Button variant="outline" onClick={() => setConfirmStop(false)}>{isThai ? "ค้นคว้าต่อ" : "Keep researching"}</Button>
            <Button onClick={() => { setConfirmStop(false); onStop?.() }}>{isThai ? "หยุดค้นคว้า" : "Stop research"}</Button>
          </DialogFooter></DialogContent>
        </Dialog>

        {/* Inline Extend Budget drawer */}
        {showExtend && canExtendNow && onExtendBudget && (
          <div className="lrw-inline-form">
            <h3 className="text-sm font-semibold">
              {isThai ? "ขยายงบประมาณการค้นคว้าจาก Checkpoint เดิม" : "Extend Research Budget from Checkpoint"}
            </h3>
            <div className="lrw-inline-grid">
              <label className="text-xs">
                <span>{isThai ? "โหมดการค้นคว้า" : "Research Mode"}</span>
                <select
                  className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
                  value={extendMode}
                  onChange={e => setExtendMode(e.target.value as ResearchMode)}
                >
                  <option value="standard">{isThai ? "Standard (ปกติ)" : "Standard"}</option>
                  <option value="extended">{isThai ? "Extended (หลายรอบ)" : "Extended"}</option>
                  <option value="continuous">{isThai ? "Continuous (ค้นต่อเนื่อง)" : "Continuous Research"}</option>
                </select>
              </label>
              <label className="text-xs">
                <span>{isThai ? "เพิ่มจำนวนรอบ (+Iterations)" : "Extra Iterations"}</span>
                <Input type="number" min={1} max={12} value={extraIters} onChange={e => setExtraIters(Math.max(1, Number(e.target.value) || 1))} />
              </label>
              <label className="text-xs">
                <span>{isThai ? "เพิ่มคำค้น (+Queries)" : "Extra Queries"}</span>
                <Input type="number" min={1} max={16} value={extraQueries} onChange={e => setExtraQueries(Math.max(1, Number(e.target.value) || 1))} />
              </label>
            </div>
            <div className="mt-2 flex gap-2">
              <Button
                size="sm"
                disabled={actionBusy}
                onClick={() => {
                  setShowExtend(false)
                  onExtendBudget({
                    extra_iterations: extraIters,
                    extra_queries: extraQueries,
                    extra_documents: Math.min(24, extraQueries * 2),
                    extra_seconds: extendMode === "continuous" ? 120 : 60,
                    research_mode: extendMode,
                  })
                }}
              >
                {isThai ? "ยืนยันขยายงบและค้นคว้าต่อ" : "Apply & Continue Research"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setShowExtend(false)}>
                {isThai ? "ยกเลิก" : "Cancel"}
              </Button>
            </div>
          </div>
        )}

        {/* Calm summary strip separating Topic Count from RKSA Coverage % */}
        {totalReqs > 0 && (
          <div className="lrw-summary-strip">
            <div className="lrw-summary-stat">
              <span className="lrw-summary-label">{isThai ? "ความรู้ที่จำเป็น" : "Required knowledge"}</span>
              <strong>{passedTopics(requiredReqs)} / {requiredReqs.length}</strong>
              <span className="lrw-summary-hint">
                {isThai ? "หัวข้อที่ผ่านเกณฑ์" : "Topics verified"}
              </span>
            </div>
            <div className="lrw-summary-stat">
              <span className="lrw-summary-label">{isThai ? "หลักฐานที่ยืนยันแล้ว" : "Verified Sources"}</span>
              <strong>{evCounts.accepted}</strong>
              <span className="lrw-summary-hint">
                {isThai ? `จากทั้งหมด ${evCounts.retrieved} รายการ` : `of ${evCounts.retrieved} found`}
              </span>
            </div>
              <div className="lrw-summary-stat">
                <span className="lrw-summary-label">{isThai ? "ความรู้เพิ่มเติม" : "Supplementary and optional"}</span>
                <strong>{passedTopics(additionalReqs)} / {additionalReqs.length}</strong>
                <span className="lrw-summary-hint">
                  {isThai ? "หัวข้อที่ผ่านเกณฑ์" : "Topics verified"}
                </span>
              </div>
            <div className="lrw-summary-stat" data-alert={critMissing > 0 || contradictions > 0 || undefined}>
              <span className="lrw-summary-label">{isThai ? "รอบการค้น / เวลา" : "Round / Elapsed"}</span>
              <strong>
                {activeRound > 0 ? (isThai ? `รอบ ${activeRound}` : `Round ${activeRound}`) : (isThai ? "ตรวจความรู้เดิม" : "Memory Check")}
              </strong>
              <span className="lrw-summary-hint">
                {displayElapsed != null ? `${displayElapsed}s` : (research?.mode || "standard")}
              </span>
            </div>
          </div>
        )}

        {gateDiag.sufficiency_status === "BLOCKED" && (
          <div className="mt-3 flex flex-wrap gap-1.5 text-xs" aria-label={t("learningResearch.evidenceCounts.ariaLabel")}>
            <span className="lrw-chip">{t("learningResearch.evidenceCounts.retrieved")}: <strong>{evCounts.retrieved}</strong></span>
            <span className="lrw-chip">{t("learningResearch.evidenceCounts.accepted")}: <strong>{evCounts.accepted}</strong></span>
            <span className="lrw-chip" data-tone={evCounts.rejected > 0 ? "danger" : undefined}>{t("learningResearch.evidenceCounts.rejected")}: <strong>{evCounts.rejected}</strong></span>
            <span className="lrw-chip">{t("learningResearch.evidenceCounts.pending")}: <strong>{evCounts.pending}</strong></span>
            {evCounts.insufficient > 0 && <span className="lrw-chip">{t("learningResearch.evidenceCounts.insufficient")}: <strong>{evCounts.insufficient}</strong></span>}
            {evCounts.expired > 0 && <span className="lrw-chip">{t("learningResearch.evidenceCounts.expired")}: <strong>{evCounts.expired}</strong></span>}
            {evCounts.ineligible > 0 && <span className="lrw-chip" data-tone="danger">{t("learningResearch.evidenceCounts.ineligible")}: <strong>{evCounts.ineligible}</strong></span>}
            {evCounts.unmapped > 0 && <span className="lrw-chip">{t("learningResearch.evidenceCounts.unmapped")}: <strong>{evCounts.unmapped}</strong></span>}
            {evCounts.evaluation_error > 0 && <span className="lrw-chip" data-tone="danger">{t("learningResearch.evidenceCounts.evaluationError")}: <strong>{evCounts.evaluation_error}</strong></span>}
          </div>
        )}
        {currentQuery && activeTopicTitle && <p role="status" className="lrw-current-topic">
          {isThai ? "กำลังค้นหัวข้อ" : "Researching"} · {activeTopicTitle}
        </p>}
      </section>

      <nav className="product-navigation" aria-label={isThai ? "มุมมองงานออกแบบทีม" : "Team design workspace views"}>
        <button type="button" aria-pressed={view === "activity"} onClick={() => setView("activity")}>{isThai ? "กิจกรรม AI" : "AI activity"}</button>
        <button type="button" aria-pressed={view === "topics"} onClick={() => setView("topics")}>{isThai ? "หัวข้อความรู้" : "Knowledge topics"}</button>
        <button type="button" aria-pressed={view === "sources"} onClick={() => setView("sources")}>{isThai ? "แหล่งข้อมูล" : "Sources"}</button>
      </nav>
      {view === "activity" && activity}
      {/* Level 1 — Plain-Language User Intent & Domain Understanding */}
      {(view === "activity" || showReclassify) && intent && primaryDomain && (
        <section className="lrw-card lrw-card-subtle" aria-label={isThai ? "ความเข้าใจโจทย์" : "Understanding Your Brief"}>
          <div className="lrw-section-head">
            <div className="flex items-center gap-2">
              <Compass size={16} aria-hidden="true" className="text-primary" />
              <h3>{isThai ? "ระบบเข้าใจโจทย์ของคุณว่าอย่างไร" : "How the AI Understands Your Request"}</h3>
            </div>
          </div>
          <p className="mt-1.5 text-sm leading-relaxed">{intent.user_goal}</p>
          <div className="lrw-domain-pills">
            <span className="lrw-chip" data-tone="primary">
              {primaryDomain.display_name || primaryDomain.domain_name}
            </span>
            {(intent.secondary_domains ?? []).map(sd => (
              <span key={sd.domain_name} className="lrw-chip">{sd.display_name || sd.domain_name}</span>
            ))}
          </div>

          {showReclassify && canReclassifyNow && onReclassify && (
            <div className="lrw-inline-form mt-3">
              <h4 className="text-sm font-semibold">
                {isThai ? "แก้ไขความเข้าใจโดเมนและล้างหลักฐานที่ไม่ตรงโจทย์" : "Reclassify Domain & Invalidate Stale Evidence"}
              </h4>
              <div className="lrw-inline-grid">
                <label className="text-xs">
                  <span>{isThai ? "ชื่อ Domain (slug หรือชื่อโดเมน)" : "Primary Domain"}</span>
                  <Input value={reclassDomain} onChange={e => setReclassDomain(e.target.value)} placeholder="e.g. mangrove_ecology" />
                </label>
                <label className="text-xs">
                  <span>{isThai ? "ชื่อที่แสดง (Display Name)" : "Display Name"}</span>
                  <Input value={reclassDisplay} onChange={e => setReclassDisplay(e.target.value)} placeholder="e.g. Mangrove Ecosystem Ecology" />
                </label>
                <label className="text-xs sm:col-span-2">
                  <span>{isThai ? "คำค้นแนวคิดภาษาอังกฤษ (คั่นด้วยจุลภาค)" : "Search Concepts (comma-separated)"}</span>
                  <Input value={reclassConcepts} onChange={e => setReclassConcepts(e.target.value)} placeholder="mangrove ecology, passive acoustic monitoring, remote sensing" />
                </label>
                <label className="text-xs sm:col-span-2">
                  <span>{isThai ? "เหตุผลการแก้ไข" : "Reclassification Reason"}</span>
                  <Input value={reclassReason} onChange={e => setReclassReason(e.target.value)} placeholder={isThai ? "ระบุเหตุผล เช่น โดเมนเดิมเข้าใจผิด..." : "Explain why the previous domain was incorrect..."} />
                </label>
              </div>
              <div className="mt-2 flex gap-2">
                <Button
                  size="sm"
                  disabled={actionBusy || reclassDomain.trim().length < 2}
                  onClick={() => {
                    setShowReclassify(false)
                    onReclassify({
                      primary_domain: reclassDomain.trim(),
                      display_name: reclassDisplay.trim() || undefined,
                      search_concepts: reclassConcepts.split(",").map(s => s.trim()).filter(Boolean),
                      reason: reclassReason.trim() || "User corrected domain classification",
                      resume_research: true,
                    })
                  }}
                >
                  {isThai ? "บันทึกและค้นคว้าใหม่" : "Save & Restart Research"}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setShowReclassify(false)}>
                  {isThai ? "ยกเลิก" : "Cancel"}
                </Button>
              </div>
            </div>
          )}
        </section>
      )}

      {/* PART 4 — REAL-TIME KNOWLEDGE REQUIREMENT BOARD */}
      {view === "topics" && (isNotRequired ? (
        <section className="lrw-card lrw-not-required" aria-label={isThai ? "สถานะความรู้ที่จำเป็น" : "Knowledge Requirement Status"}>
          <div className="flex items-start gap-2.5">
            <Sparkles size={18} className="mt-0.5 shrink-0 text-success" aria-hidden="true" />
            <div>
              <h3 className="text-sm font-semibold">
                {isThai ? "ไม่ต้องค้นความรู้เพิ่มเติม" : "No Additional Research Needed"}
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {isThai
                  ? "งานนี้สามารถออกแบบทีมได้จากข้อมูลที่มีอยู่ โดยไม่จำเป็นต้องค้นความรู้เพิ่มเติม"
                  : "This task can be designed from existing knowledge without additional external research."}
              </p>
            </div>
          </div>
        </section>
      ) : (
        <section className="lrw-card" aria-label={isThai ? "ความรู้ที่ระบบต้องการ" : "Knowledge Requirements"}>
          <div className="lrw-section-head">
            <div className="flex items-center gap-2">
              <BookOpen size={16} aria-hidden="true" className="text-primary" />
              <h3>
                {isThai ? "ความรู้ที่ระบบต้องการค้นคว้า" : "Knowledge Topics Needed"}
              </h3>
            </div>
            {nonDomainReqs.length > 0 && (
              <span className="text-xs text-muted-foreground">
                {isThai ? `+ ${nonDomainReqs.length} ข้อกำหนดโครงสร้าง/การทำงาน` : `+ ${nonDomainReqs.length} workflow & structure notes`}
              </span>
            )}
          </div>

          {reqs.length === 0 && <p className="text-sm text-muted-foreground">
            {isThai ? "งานนี้ยังไม่มีรายการหัวข้อความรู้ในข้อมูลที่บันทึกไว้" : "This job has no recorded knowledge topics yet."}
          </p>}
          {topicGroups.filter(group => group.items.length).map(({label, items}) => (
          <section className="lrw-board-group" key={label}>
          <h4>{label}</h4>
          <div className="lrw-req-grid">
            {items.map(req => {
              const vis = requirementVisual(req, isThai)
              const isExpanded = expandedReqId === req.requirement_id
              const pct = typeof req.coverage_pct === "number" ? req.coverage_pct : Math.round(req.score * 100)
              const showPct = req.coverage_computed !== false && req.status !== "PENDING"
              const isCritical = Boolean(req.is_critical || req.priority === "critical")
              return (
                <article key={req.requirement_id} className="lrw-req-card" data-tone={vis.tone}>
                  <button
                    type="button"
                    className="lrw-req-card-trigger"
                    aria-expanded={isExpanded}
                    onClick={() => setExpandedReqId(prev => (prev === req.requirement_id ? null : req.requirement_id))}
                  >
                    <div className="lrw-req-card-top">
                      <span className="lrw-status-pill" data-tone={vis.tone}>
                        {vis.tone === "active" && <LoaderCircle size={11} className="lrw-spin" aria-hidden="true" />}
                        {vis.label}
                      </span>
                      {isCritical && (
                        <span className="lrw-chip" data-tone="danger">
                          {isThai ? "สำคัญมาก" : "Critical"}
                        </span>
                      )}
                      {!requiredTopic(req) && <span className="lrw-chip">{req.priority === "optional"
                        ? (isThai ? "ข้ามได้" : "Optional") : (isThai ? "ข้อมูลเสริม" : "Supplementary")}</span>}
                      <span className="ml-auto inline-flex items-center gap-1 text-xs font-semibold tabular-nums">
                        {showPct ? `${Math.round(pct)}%` : ""}
                        {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                      </span>
                    </div>
                    <h4 className="lrw-req-title">{humanTitle(req)}</h4>
                    <p className="lrw-req-desc">{req.description}</p>
                    <div className="lrw-req-foot">
                      <span>
                        {isThai
                          ? `หลักฐานรองรับ: ${req.accepted_evidence_ids.length} แหล่ง`
                          : `${req.accepted_evidence_ids.length} supporting source(s)`}
                      </span>
                      {(req.missing_information?.length ?? 0) > 0 && req.score < 1 && req.status !== "PENDING" && (
                        <span className="text-warning">
                          {isThai ? `ยังขาด ${req.missing_information!.length} ประเด็น` : `${req.missing_information!.length} open point(s)`}
                        </span>
                      )}
                    </div>
                  </button>

                  {isExpanded && (
                    <div className="lrw-req-detail">
                      <div className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                        <span className="lrw-chip">{req.domain}{req.subdomain && req.subdomain !== req.domain ? ` / ${req.subdomain}` : ""}</span>
                        <span className="lrw-chip">ID: {req.requirement_id}</span>
                        {showPct && <span className="lrw-chip">RKSA: {Math.round(pct)}%</span>}
                      </div>
                      {(req.priority_rationale || req.critical_reason) && (
                        <p className="text-xs">
                          <strong>{isThai ? "เหตุผลที่จัดกลุ่ม" : "Why this priority"}</strong> · {req.priority_rationale || req.critical_reason}
                        </p>
                      )}
                      {(req.acceptance_criteria?.length ?? 0) > 0 && (
                        <div>
                          <p className="lrw-detail-label">{isThai ? "เกณฑ์ที่ต้องยืนยัน:" : "Verification Criteria:"}</p>
                          <ul className="lrw-detail-list">
                            {req.acceptance_criteria!.map((c, ci) => {
                              const supported = (req.supported_criteria ?? []).includes(c)
                              return (
                                <li key={ci} className="flex items-start gap-1.5">
                                  {supported ? (
                                    <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-success" />
                                  ) : (
                                    <AlertTriangle size={13} className="mt-0.5 shrink-0 text-warning" />
                                  )}
                                  <span>{c}</span>
                                </li>
                              )
                            })}
                          </ul>
                        </div>
                      )}
                      {(req.search_history?.length ?? 0) > 0 && (
                        <div>
                          <p className="lrw-detail-label">{isThai ? "คำค้นที่ใช้สำหรับหัวข้อนี้:" : "Search Queries Used:"}</p>
                          <ul className="lrw-detail-list">
                            {req.search_history!.map((q, qi) => (
                              <li key={qi}><code>{q}</code></li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {req.accepted_evidence_ids.length > 0 && (
                        <div>
                          <p className="lrw-detail-label">{isThai ? "หลักฐานที่รองรับ" : "Supporting evidence"}</p>
                          <ul className="lrw-detail-list">
                            {evLibrary.filter(item => req.accepted_evidence_ids.includes(item.evidence_id)
                              || item.requirement_mappings?.some(mapping => mapping.requirement_id === req.requirement_id && mapping.status.toLowerCase() === "accepted"))
                              .map(item => {
                                const href = safeHref(item.source_url)
                                const label = item.title && !UUID_PATTERN.test(item.title) ? item.title : safeHost(item.source_url) || item.domain
                                return <li key={item.evidence_id}>
                                  {href ? <a href={href} target="_blank" rel="noreferrer" className="underline">{label}</a> : label}
                                </li>
                              })}
                          </ul>
                        </div>
                      )}
                      {req.rejected_evidence.length > 0 && (
                        <div>
                          <p className="lrw-detail-label">{isThai ? "แหล่งข้อมูลที่ไม่ผ่านเกณฑ์:" : "Excluded Sources:"}</p>
                          <ul className="lrw-detail-list">
                            {req.rejected_evidence.map((rej, ri) => (
                              <li key={ri}>
                                {rej.title || rej.evidence_id} — <span className="text-destructive">{rej.reasons.join(", ")}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {(req.missing_information?.length ?? 0) > 0 && req.score < 1 && (
                        <p className="text-xs text-warning">
                          <strong>{isThai ? "ข้อมูลที่ยังขาด:" : "Missing Information:"}</strong> {req.missing_information!.join("; ")}
                        </p>
                      )}
                    </div>
                  )}
                </article>
              )
            })}
          </div>
          </section>))}
        </section>
      ))}

      {/* PART 5 — LIVE RESEARCH ACTIVITY (Only when external research is active or has queries/sources) */}
      {view === "activity" && !isNotRequired && (isRunning || (research?.queries?.length ?? 0) > 0 || (research?.sources_found ?? 0) > 0) && (
        <section className="lrw-card" aria-label={isThai ? "กิจกรรมการค้นคว้าแบบเรียลไทม์" : "Live Research Activity"}>
          <div className="lrw-section-head">
            <div className="flex items-center gap-2">
              <Activity size={16} aria-hidden="true" className="text-primary" />
              <h3>{isThai ? "การค้นคว้าข้อมูลแบบ Real-Time" : "Live Research Activity"}</h3>
            </div>
            <span className="lrw-chip">
              {isThai ? "โหมด:" : "Mode:"} <strong>{research?.mode || "standard"}</strong>
            </span>
          </div>

          {(activeTopicTitle || activeQuery) && (
            <div className="lrw-live-query-box">
              <Search size={14} className="mt-0.5 shrink-0 text-primary" aria-hidden="true" />
              <div className="min-w-0 flex-1 space-y-1">
                {activeTopicTitle && (
                  <p className="text-xs font-semibold">
                    {currentQuery
                      ? (isThai ? `กำลังค้นหัวข้อ: ${activeTopicTitle}` : `Researching topic: ${activeTopicTitle}`)
                      : (isThai ? `หัวข้อล่าสุด: ${activeTopicTitle}` : `Latest topic: ${activeTopicTitle}`)}
                  </p>
                )}
                {activeQuery && (
                  <p className="text-xs text-muted-foreground">
                    <span>{currentQuery ? (isThai ? "คำค้นปัจจุบัน" : "Current query") : (isThai ? "คำค้นล่าสุด" : "Latest query")}</span>{" "}
                    <code className="break-all text-foreground">{String(activeQuery)}</code>
                  </p>
                )}
              </div>
            </div>
          )}

          {budget?.batch && <div className="mt-2 text-sm">
            <p>{isThai ? "ชุดค้นคว้า" : "Research batch"} {budget.batch.number || "–"} · {budget.batch.iterations} {isThai ? "รอบต่อชุด" : "rounds per batch"}</p>
            <p className="text-muted-foreground">{isThai ? "งบรวมที่ใช้" : "Total budget used"} · {budget.queries_used ?? 0}/{budget.max_queries} {isThai ? "คำค้น" : "queries"} · {budget.documents_used ?? 0}/{budget.max_documents} {isThai ? "เอกสาร" : "documents"} · {Math.round(budget.elapsed_seconds ?? 0)}/{budget.max_duration_seconds}s</p>
          </div>}

          <dl className="lrw-activity-metrics">
            <div>
              <dt>{isThai ? "รอบการค้น" : "Research Rounds"}</dt>
              <dd>{activeRound}{budget?.max_iterations ? ` / ${budget.max_iterations}` : ""}</dd>
            </div>
            <div>
              <dt>{isThai ? "แหล่งข้อมูลที่พบ" : "Sources Found"}</dt>
              <dd>{research?.sources_found ?? 0}</dd>
            </div>
            <div>
              <dt>{isThai ? "ผ่านการตรวจสอบ" : "Verified"}</dt>
              <dd>{evCounts.accepted}</dd>
            </div>
            <div>
              <dt>{isThai ? "หัวข้อที่ยังขาด" : "Topics Left"}</dt>
              <dd>{remainingReqs}</dd>
            </div>
          </dl>

          {(research?.queries?.length ?? 0) > 0 && (
            <div className="mt-3">
              <p className="lrw-detail-label">
                {isThai ? `คำค้นหาที่ใช้จริง (${research.queries.length}):` : `Executed Queries (${research.queries.length}):`}
              </p>
              <ul className="lrw-query-chips">
                {research.queries.map((q, qi) => (
                  <li key={`${q}-${qi}`}>{q}</li>
                ))}
              </ul>
            </div>
          )}

          {(research?.strategy_changes?.length ?? 0) > 0 && (
            <div className="mt-3">
              <p className="lrw-detail-label">
                {isThai ? "การปรับกลยุทธ์การค้นคว้า:" : "Search Strategy Adaptations:"}
              </p>
              <ul className="lrw-detail-list">
                {research!.strategy_changes!.slice(-4).map((sc, i) => (
                  <li key={i}>{isThai ? `รอบ ${sc.round}` : `Round ${sc.round}`}: {sc.reason}</li>
                ))}
              </ul>
            </div>
          )}

          {!isRunning && research?.stop_reason && (
            <p className="mt-2.5 text-xs text-muted-foreground">
              <strong>{isThai ? "สถานะการค้นคว้า:" : "Research Status:"}</strong> {research.stop_reason}
            </p>
          )}
        </section>
      )}

      {/* Level 2 — Discovered Sources (Clean filterable list when evidence exists) */}
      {view === "sources" && (
        <section className="lrw-card" aria-label={isThai ? "แหล่งข้อมูลที่พบ" : "Discovered Sources"}>
          <div className="lrw-section-head">
            <div className="flex items-center gap-2">
              <Globe2 size={16} aria-hidden="true" className="text-primary" />
              <h3>
                {isThai
                  ? `แหล่งข้อมูลที่ค้นพบ (${evLibrary.length} แหล่ง · ผ่านการตรวจ ${evCounts.accepted})`
                  : `Discovered Sources (${evLibrary.length} total · ${evCounts.accepted} verified)`}
              </h3>
            </div>
            <div className="lrw-filter-bar" role="group" aria-label={isThai ? "กรองสถานะหลักฐาน" : "Filter evidence status"}>
              <Filter size={13} aria-hidden="true" className="text-muted-foreground" />
              {(["accepted", "all", "rejected", "pending", "ineligible", "insufficient"] as const).map(f => (
                <button
                  key={f}
                  type="button"
                  className="lrw-filter-btn"
                  data-active={evFilter === f || undefined}
                  aria-pressed={evFilter === f}
                  onClick={() => { setEvFilter(f); setEvLimit(10) }}
                >
                  {f === "all"
                    ? (isThai ? "ทั้งหมด" : "All")
                    : f === "accepted"
                      ? (isThai ? "ผ่านการตรวจ" : "Accepted")
                      : f === "rejected"
                        ? (isThai ? "ไม่ผ่าน" : "Rejected")
                        : f === "pending"
                          ? (isThai ? "รอตรวจ" : "Pending")
                          : f === "ineligible" ? (isThai ? "ใช้ไม่ได้" : "Ineligible")
                            : (isThai ? "ยังไม่พอ" : "Insufficient")}
                </button>
              ))}
            </div>
          </div>

          {filteredEvidence.length === 0 ? (
            <p className="mt-2 text-xs text-muted-foreground">
              {isThai ? "ไม่มีแหล่งข้อมูลในหมวดหมู่นี้" : "No sources match this filter."}
            </p>
          ) : (
            <ul className="lrw-ev-list">
              {filteredEvidence.slice(0, evLimit).map((ev, idx) => {
                const href = safeHref(ev.source_url)
                const host = safeHost(ev.source_url)
                const displayTitle = !UUID_PATTERN.test(ev.title || "") && ev.title ? ev.title : (host || ev.domain)
                return (
                  <li key={`${ev.evidence_id}-${idx}`} className="lrw-ev-card"><details>
                    <summary className="lrw-ev-head">
                      <span className="lrw-badge" data-status={(ev.status || "").toLowerCase()}>{ev.status}</span>
                      <strong className="lrw-ev-title">{displayTitle}</strong>
                      {host && <span className="lrw-chip">{host}</span>}
                      <span className="lrw-chip">{ev.kind === "experience" ? (isThai ? "ประสบการณ์" : "Experience") : ev.kind === "source"
                        ? (isThai ? "ภายนอก" : "External") : (isThai ? "คลังความรู้" : "Knowledge memory")}</span>
                    </summary>
                    {href && <a href={href} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline">
                      {isThai ? "เปิดต้นฉบับ" : "Open source"}<ExternalLink size={12} aria-hidden="true" />
                    </a>}
                    {ev.excerpt && <p className="lrw-ev-excerpt">{ev.excerpt}</p>}
                    {ev.reasons?.length > 0 && <p className="lrw-ev-excerpt">{ev.reasons.join(" · ")}</p>}
                    {(ev.requirement_mappings?.length ?? 0) > 0 && (
                      <div className="lrw-ev-mappings">
                        {ev.requirement_mappings!.map((m, mi) => (
                          <span key={`${m.requirement_id}-${mi}`} className="lrw-chip">
                            {m.requirement_title || reqs.find(r => r.requirement_id === m.requirement_id)?.title || (isThai ? "หัวข้อความรู้ที่เกี่ยวข้อง" : "Related knowledge topic")}
                          </span>
                        ))}
                      </div>
                    )}
                  </details></li>
                )
              })}
            </ul>
          )}
          {filteredEvidence.length > evLimit && <Button variant="outline" onClick={() => setEvLimit(value => value + 10)}>
            {isThai ? "แสดงแหล่งข้อมูลเพิ่ม" : "Show more sources"}
          </Button>}
        </section>
      )}
    </div>
  )
}
