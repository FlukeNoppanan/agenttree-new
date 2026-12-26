import { useEffect, useMemo, useState } from "react"
import {
  Activity,
  ArrowUpRight,
  BookOpen,
  BrainCircuit,
  CheckCircle2,
  ChevronRight,
  Clock,
  Cpu,
  Database,
  Globe,
  Layers3,
  Repeat2,
  ScanSearch,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import {
  api,
  type ExperienceCase,
  type KnowledgeAudit,
  type KnowledgeWorkspace,
  type LearningReadiness,
  type RetrievalIndexing,
} from "@/lib/api"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { domainLabel, evidenceLink, localizedDate } from "@/lib/learning-presentation"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import { RksaEvidence } from "@/components/tree/rksa-evidence"
import { MotionLoading } from "@/components/motion/motion-feedback"
import "@/components/knowledge-intelligence.css"

export const knowledgeViews = ["overview", "knowledge", "patterns", "readiness", "activity"] as const
export type KnowledgeView = (typeof knowledgeViews)[number]
export type LearningTabTarget = {
  view: "overview" | "knowledge" | "experience" | "activity"
  domain?: string
  audit?: string
  reused?: boolean
}

type KnowledgeItem = KnowledgeWorkspace["items"][number]
type KnowledgeGroup = { item: KnowledgeItem; ids: string[]; topics: string[]; sources: KnowledgeItem["sources"] }
type ActivityFilter = "all" | "ready" | "reused" | "blocked"

function groupVerifiedStatements(items: KnowledgeItem[]) {
  const grouped = new Map<string, KnowledgeGroup>()
  for (const item of items) {
    const key = JSON.stringify([item.domain, item.statement, [...item.conditions].sort(), item.status])
    const existing = grouped.get(key)
    if (existing) {
      existing.ids.push(item.id)
      if (!existing.topics.includes(item.topic)) existing.topics.push(item.topic)
      for (const source of item.sources) {
        if (!existing.sources.some(row => row.url === source.url && row.content_hash === source.content_hash)) {
          existing.sources.push(source)
        }
      }
    } else {
      grouped.set(key, { item, ids: [item.id], topics: [item.topic], sources: [...item.sources] })
    }
  }
  return [...grouped.values()]
}

function knowledgeTitle(group: KnowledgeGroup) {
  return (
    group.sources.find(source => source.requirement_title)?.requirement_title ||
    group.sources.find(source => source.title)?.title ||
    group.item.statement.trim().split(/(?<=[.!?])\s/)[0]
  )
}

function urlHostname(rawUrl?: string) {
  if (!rawUrl) return null
  try {
    return new URL(rawUrl).hostname
  } catch {
    return null
  }
}

function formatDuration(ms: number | null | undefined) {
  if (ms == null || !Number.isFinite(ms)) return "—"
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)}s`
}

function shortHash(value?: string | null) {
  if (!value) return "—"
  return value.length > 14 ? `${value.slice(0, 12)}…` : value
}

function outcomeTone(outcome: string): "positive" | "danger" | "warning" | "primary" | undefined {
  if (outcome === "ready") return "positive"
  if (outcome === "blocked") return "danger"
  if (outcome === "review") return "warning"
  if (outcome === "not_required") return "primary"
  return undefined
}

function outcomeBadgeText(outcome: string) {
  if (outcome === "ready") return "READY"
  if (outcome === "blocked") return "BLOCKED"
  if (outcome === "not_required") return "NOT_REQUIRED"
  if (outcome === "review") return "REVIEW"
  return "NOT_EVALUATED"
}

function sumCounts(record?: Record<string, number>) {
  if (!record) return 0
  return Object.values(record).reduce((acc, value) => acc + (Number.isFinite(value) ? value : 0), 0)
}

function summarizeExperiences(list: ExperienceCase[] | null) {
  if (!list) return null
  let executed = 0
  let needsReview = 0
  let generated = 0
  for (const item of list) {
    const state = item.outcomes.state
    const elig = item.eligibility
    if (elig === "needs_review" || state === "poor" || state === "quarantined" || elig === "excluded") {
      needsReview += 1
    } else if (["executed", "evaluated", "validated"].includes(state)) {
      executed += 1
    } else {
      generated += 1
    }
  }
  return { total: list.length, executed, needsReview, generated }
}

function LiveEngineHealthStrip({
  readiness,
  indexing,
}: {
  readiness: LearningReadiness | null
  indexing: RetrievalIndexing | null
}) {
  const { t, i18n } = useTranslation()
  const number = new Intl.NumberFormat(i18n.language)

  const searchState = readiness?.search ?? "unconfigured"
  const searchProviderLabel = readiness?.search_provider === "brave" ? "Brave Search" : "SearXNG"
  const fallbackReady = Boolean(readiness?.search_fallback_enabled && readiness?.search_fallback_available)
  const searchTone = searchState === "ready" ? "positive" : searchState === "unavailable" ? "danger" : "warning"
  const searchValue =
    readiness == null
      ? "—"
      : searchState === "ready"
        ? `${searchProviderLabel} · ${t("learningDash.health.ready")}`
        : searchState === "unavailable"
          ? `${searchProviderLabel} · ${t("learningDash.health.unavailable")}`
          : searchState === "disabled"
            ? t("learningDash.health.disabled")
            : `${searchProviderLabel} · ${t("learningDash.health.unconfigured")}`

  const dims = readiness?.expected_native_dimensions ?? indexing?.expected_native_dimensions ?? 1024
  const knowledgeProj = indexing?.projections?.learning_knowledge
  const expProj = indexing?.projections?.learning_embeddings
  const readyCount = (knowledgeProj?.ready ?? 0) + (expProj?.ready ?? 0)
  const totalCount = sumCounts(knowledgeProj) + sumCounts(expProj)
  const queuePending = (indexing?.queue?.pending ?? 0) + (indexing?.queue?.queued ?? 0) + (indexing?.queue?.running ?? 0)

  const embedTone = readiness?.embedding_available ? "positive" : readiness == null ? undefined : "warning"
  const embedHeadline = readiness?.embedding_model
    ? `${readiness.embedding_model} · ${dims}d`
    : readiness == null
      ? "—"
      : t("learningDash.health.noEmbeddingModel")

  const embedSub =
    indexing && (totalCount > 0 || queuePending > 0)
      ? t("learningDash.health.indexedQueue", {
          ready: number.format(readyCount),
          total: number.format(totalCount),
          queue: number.format(queuePending),
        })
      : readiness?.embedding_available
        ? t("learningDash.health.vectorOnline")
        : t("learningDash.health.vectorOffline")

  const p50 = indexing?.traffic?.latency_ms?.["50"]
  const p95 = indexing?.traffic?.latency_ms?.["95"]
  const hasLatency = p50 != null || p95 != null
  const latencyText = hasLatency
    ? `p50 ${p50 != null ? p50.toFixed(1) : "—"} / p95 ${p95 != null ? p95.toFixed(1) : "—"} ms`
    : "—"
  const latencySub = hasLatency
    ? t("learningDash.health.queriesInWindow", { count: indexing?.traffic?.queries ?? 0 })
    : t("learningDash.health.noRecentTraffic")

  return (
    <section className="sl-health-strip" aria-label={t("learningDash.health.stripLabel")}>
      <div className="sl-health-item">
        <span className="sl-health-dot" data-tone={searchTone} aria-hidden="true" />
        <div className="sl-health-body">
          <span className="sl-health-label">{t("learningDash.health.searchEngine")}</span>
          <span className="sl-health-value-row">
            <span className="sl-health-value">{searchValue}</span>
            {fallbackReady && (
              <span className="sl-health-badge">{t("learningDash.health.fallbackReady")}</span>
            )}
          </span>
          <span className="sl-health-sub">
            {readiness?.research_enabled
              ? t("learningDash.health.researchEnabled")
              : t("learningDash.health.researchPaused")}
          </span>
        </div>
      </div>

      <div className="sl-health-item">
        <span className="sl-health-dot" data-tone={embedTone} aria-hidden="true" />
        <div className="sl-health-body">
          <span className="sl-health-label">{t("learningDash.health.embeddingModel")}</span>
          <span className="sl-health-value">{embedHeadline}</span>
          <span className="sl-health-sub">{embedSub}</span>
        </div>
      </div>

      <div className="sl-health-item">
        <span className="sl-health-dot" data-tone={hasLatency ? "positive" : undefined} aria-hidden="true" />
        <div className="sl-health-body">
          <span className="sl-health-label">{t("learningDash.health.retrievalSpeed")}</span>
          <span className="sl-health-value">{latencyText}</span>
          <span className="sl-health-sub">{latencySub}</span>
        </div>
      </div>
    </section>
  )
}

function OverviewDashboard({
  values,
  readiness,
  indexing,
  experiences,
  onNavigate,
}: {
  values: KnowledgeWorkspace
  readiness: LearningReadiness | null
  indexing: RetrievalIndexing | null
  experiences: ExperienceCase[] | null
  onNavigate?: (target: LearningTabTarget) => void
}) {
  const { t, i18n } = useTranslation()
  const number = new Intl.NumberFormat(i18n.language)
  const stats = values.overview
  const expBreakdown = useMemo(() => summarizeExperiences(experiences), [experiences])

  const originOrder = ["internal", "mixed", "external", "none"] as const
  const originCounts = originOrder.map(key => ({ key, count: stats.origin_distribution?.[key] ?? 0 }))
  const originTotal = originCounts.reduce((acc, item) => acc + item.count, 0)

  const recentSessions = values.activity.slice(0, 6)

  const scrollToDomains = () => {
    const el = document.getElementById("sl-domain-readiness")
    el?.scrollIntoView?.({ behavior: "smooth", block: "start" })
  }

  return (
    <div className="space-y-4">
      {/* 1. Live Engine Health Strip */}
      <LiveEngineHealthStrip readiness={readiness} indexing={indexing} />

      {/* 2. 4 Clickable KPI Cards */}
      <section className="sl-kpi-grid" aria-label={t("learningDash.kpi.sectionLabel")}>
        <button
          type="button"
          className="sl-kpi-card"
          onClick={() => onNavigate?.({ view: "knowledge" })}
        >
          <span className="sl-kpi-head">
            <span>{t("learningDash.kpi.verifiedKnowledge")}</span>
            <BookOpen size={15} aria-hidden="true" />
          </span>
          <strong className="sl-kpi-value">{number.format(stats.verified ?? 0)}</strong>
          <span className="sl-kpi-meta">
            {t("learningDash.kpi.verifiedMeta", { sources: number.format(stats.sources ?? 0) })}
          </span>
        </button>

        <button
          type="button"
          className="sl-kpi-card"
          onClick={() => onNavigate?.({ view: "knowledge", reused: true })}
        >
          <span className="sl-kpi-head">
            <span>{t("learningDash.kpi.knowledgeReused")}</span>
            <Repeat2 size={15} aria-hidden="true" />
          </span>
          <strong className="sl-kpi-value">{number.format(stats.reused ?? 0)}</strong>
          <span className="sl-kpi-meta">{t("learningDash.kpi.reusedMeta")}</span>
        </button>

        <button
          type="button"
          className="sl-kpi-card"
          onClick={scrollToDomains}
        >
          <span className="sl-kpi-head">
            <span>{t("learningDash.kpi.domainsLearned")}</span>
            <Globe size={15} aria-hidden="true" />
          </span>
          <strong className="sl-kpi-value">{number.format(stats.domains ?? 0)}</strong>
          <span className="sl-kpi-meta">{t("learningDash.kpi.domainsMeta")}</span>
        </button>

        <button
          type="button"
          className="sl-kpi-card"
          onClick={() => onNavigate?.({ view: "experience" })}
        >
          <span className="sl-kpi-head">
            <span>{t("learningDash.kpi.teamExperiences")}</span>
            <BrainCircuit size={15} aria-hidden="true" />
          </span>
          <strong className="sl-kpi-value">{number.format(stats.experiences ?? 0)}</strong>
          {expBreakdown ? (
            <div className="sl-kpi-pills">
              <span className="sl-pill" data-tone="positive">
                {t("learningDash.kpi.executedCount", { count: expBreakdown.executed })}
              </span>
              {expBreakdown.needsReview > 0 && (
                <span className="sl-pill" data-tone="warning">
                  {t("learningDash.kpi.needsReviewCount", { count: expBreakdown.needsReview })}
                </span>
              )}
              <span className="sl-pill">
                {t("learningDash.kpi.generatedCount", { count: expBreakdown.generated })}
              </span>
            </div>
          ) : (
            <span className="sl-kpi-meta">{t("learningDash.kpi.experiencesMeta")}</span>
          )}
        </button>
      </section>

      {/* 3. Evidence-First 2-Column Split */}
      <div className="sl-evidence-split">
        {/* Left: Knowledge Origin Breakdown */}
        <section className="knowledge-panel" aria-label={t("learningDash.origin.title")}>
          <div className="sl-panel-head">
            <div>
              <h3>{t("learningDash.origin.title")}</h3>
              <p className="sl-panel-sub">{t("learningDash.origin.subtitle")}</p>
            </div>
            <ShieldCheck size={18} className="text-muted-foreground shrink-0" aria-hidden="true" />
          </div>

          <div className="sl-origin-list">
            {originCounts.map(({ key, count }) => {
              const pct = originTotal > 0 ? Math.round((count / originTotal) * 100) : 0
              return (
                <div key={key} className="sl-origin-row">
                  <div className="sl-origin-label-row">
                    <strong>{t(`learningDash.origin.labels.${key}`)}</strong>
                    <span>
                      {number.format(count)} ({pct}%)
                    </span>
                  </div>
                  <div className="sl-origin-track" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={t(`learningDash.origin.labels.${key}`)}>
                    <div className="sl-origin-fill" data-origin={key} style={{ width: `${pct}%` }} />
                  </div>
                </div>
              )
            })}
          </div>

          <p className="sl-gate-note">{t("learningDash.origin.gateNote")}</p>
        </section>

        {/* Right: Recent Verified Sessions */}
        <section className="knowledge-panel" aria-label={t("learningDash.recent.title")}>
          <div className="sl-panel-head">
            <div>
              <h3>{t("learningDash.recent.title")}</h3>
              <p className="sl-panel-sub">{t("learningDash.recent.subtitle")}</p>
            </div>
            {values.activity.length > 0 && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => onNavigate?.({ view: "activity" })}
              >
                {t("learningDash.recent.viewAll")}
                <ChevronRight size={14} aria-hidden="true" />
              </Button>
            )}
          </div>

          {recentSessions.length > 0 ? (
            <div className="sl-session-list">
              {recentSessions.map(item => {
                const title =
                  item.title ||
                  item.domains.map(value => domainLabel(t, value)).join(", ") ||
                  t("productPolish.learningSession")
                const originKey = item.origin ?? (item.internal_reused && item.queries ? "mixed" : item.internal_reused ? "internal" : item.queries ? "external" : "none")
                return (
                  <button
                    key={item.id}
                    type="button"
                    className="sl-session-row"
                    onClick={() => onNavigate?.({ view: "activity", audit: item.id })}
                  >
                    <div className="sl-session-top">
                      <span className="sl-session-title" title={title}>{title}</span>
                      <span
                        className="sl-pill"
                        data-tone={outcomeTone(item.outcome)}
                        title={item.outcome === "blocked" ? t("learningDash.activity.blockedGateHint") : undefined}
                      >
                        {outcomeBadgeText(item.outcome)}
                      </span>
                    </div>
                    <div className="sl-session-meta">
                      {item.coverage != null && (
                        <span>{t("learningDash.recent.coverage", { percent: Math.round(item.coverage) })}</span>
                      )}
                      <span>
                        {t(`learningDash.origin.short.${originKey}`, { queries: item.queries })}
                      </span>
                      <span>{formatDuration(item.duration_ms)}</span>
                    </div>
                    {item.outcome === "blocked" && (
                      <p className="sl-blocked-reason">{t("learningDash.activity.blockedGateHint")}</p>
                    )}
                  </button>
                )
              })}
            </div>
          ) : (
            <p className="knowledge-meta">{t("learningDash.recent.empty")}</p>
          )}
        </section>
      </div>

      {/* 4. Domain Readiness Grid */}
      <section id="sl-domain-readiness" className="space-y-2.5" aria-label={t("learningDash.domains.title")}>
        <div className="sl-panel-head mb-0">
          <div>
            <h3>{t("learningDash.domains.title")}</h3>
            <p className="sl-panel-sub">{t("learningDash.domains.subtitle")}</p>
          </div>
        </div>

        {values.readiness.length > 0 ? (
          <div className="sl-domain-grid">
            {values.readiness.map(item => {
              const readable = domainLabel(t, item.domain)
              return (
                <button
                  key={item.domain}
                  type="button"
                  className="sl-domain-card"
                  onClick={() => onNavigate?.({ view: "knowledge", domain: item.domain })}
                >
                  <div className="sl-domain-card-head">
                    <div>
                      <h4>{readable}</h4>
                      {readable.toLowerCase() !== item.domain.toLowerCase() && (
                        <span className="text-xs text-muted-foreground">{item.domain}</span>
                      )}
                    </div>
                    <ArrowUpRight size={15} className="text-muted-foreground shrink-0" aria-hidden="true" />
                  </div>

                  <dl className="sl-domain-stats">
                    <div>
                      <dt>{t("learningDash.domains.stored")}</dt>
                      <dd>{number.format(item.knowledge ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>{t("learningDash.domains.reused")}</dt>
                      <dd>{number.format(item.reuse_count ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>{t("learningDash.domains.gaps")}</dt>
                      <dd>{number.format(item.gaps.length)}</dd>
                    </div>
                  </dl>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {item.gaps.length > 0 ? (
                      <span className="sl-pill" data-tone="warning">
                        {t("learningDash.domains.gapsCount", { count: item.gaps.length })}
                      </span>
                    ) : (
                      <span className="sl-pill" data-tone="positive">
                        {t("learningDash.domains.noGaps")}
                      </span>
                    )}
                    {item.sources != null && item.sources > 0 && (
                      <span className="sl-pill">
                        {t("learningDash.domains.sourcesCount", { count: item.sources })}
                      </span>
                    )}
                  </div>
                </button>
              )
            })}
          </div>
        ) : (
          <div className="knowledge-panel knowledge-empty">
            <p className="knowledge-meta">{t("learningDash.domains.empty")}</p>
          </div>
        )}
      </section>
    </div>
  )
}

export function KnowledgeIntelligence({
  view,
  auditId,
  domain,
  reusedOnly: initialReusedOnly = false,
  onNavigate,
  onOpenSettings,
}: {
  view: KnowledgeView
  auditId?: string | null
  domain?: string | null
  reusedOnly?: boolean
  onNavigate?: (target: LearningTabTarget) => void
  onOpenSettings?: () => void
}) {
  const { t, i18n } = useTranslation()
  const { openSettings } = useChatFirstBridge()
  const [readiness, setReadiness] = useState<LearningReadiness | null>(null)
  const [indexing, setIndexing] = useState<RetrievalIndexing | null>(null)
  const [experiences, setExperiences] = useState<ExperienceCase[] | null>(null)
  const [values, setValues] = useState<KnowledgeWorkspace>()
  const [audit, setAudit] = useState<KnowledgeAudit>()
  const [query, setQuery] = useState("")
  const [input, setInput] = useState("")
  const [domainFilter, setDomainFilter] = useState(domain ?? "")
  const [statusFilter, setStatusFilter] = useState("")
  const [reusedOnly, setReusedOnly] = useState(initialReusedOnly)
  const [sort, setSort] = useState(initialReusedOnly ? "reuse" : "recent")
  const [activityFilter, setActivityFilter] = useState<ActivityFilter>("all")
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  const [auditFailed, setAuditFailed] = useState(false)
  const [offset, setOffset] = useState(0)
  const [revision, setRevision] = useState(0)
  const [selectedAudit, setSelectedAudit] = useState<string | null | undefined>()

  const activeAuditId = selectedAudit === undefined ? auditId : selectedAudit

  useEffect(() => {
    setDomainFilter(domain ?? "")
  }, [domain])

  useEffect(() => {
    setReusedOnly(initialReusedOnly)
    if (initialReusedOnly) setSort("reuse")
  }, [initialReusedOnly])

  useEffect(() => {
    let active = true
    const filters: Record<string, string> = {
      domain: domainFilter,
      status: statusFilter,
      sort,
      ...(reusedOnly ? { reused_only: "true" } : {}),
    }
    api
      .knowledgeWorkspace(query, offset, filters)
      .then(result => {
        if (active) {
          setValues(result)
          setFailed(false)
        }
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [query, offset, revision, domainFilter, statusFilter, sort, reusedOnly])

  useEffect(() => {
    if (view !== "overview" && view !== "readiness" && view !== "knowledge" && view !== "patterns") return
    let active = true
    const loadReadiness = () => {
      if (typeof api.learningReadiness === "function") {
        api
          .learningReadiness()
          .then(result => {
            if (active) setReadiness(result)
          })
          .catch(() => {})
      }
    }
    loadReadiness()
    window.addEventListener("agenttree:learning-policy-updated", loadReadiness)
    if ((view === "overview" || view === "readiness") && typeof api.retrievalIndexing === "function") {
      api
        .retrievalIndexing()
        .then(result => {
          if (active) setIndexing(result)
        })
        .catch(() => {})
    }
    if ((view === "overview" || view === "readiness") && typeof api.listExperience === "function") {
      api
        .listExperience("")
        .then(result => {
          if (active) setExperiences(result)
        })
        .catch(() => {})
    }
    return () => {
      active = false
      window.removeEventListener("agenttree:learning-policy-updated", loadReadiness)
    }
  }, [view])

  useEffect(() => {
    let active = true
    setAudit(undefined)
    setAuditFailed(false)
    if (view === "activity" && activeAuditId) {
      api
        .knowledgeAudit(activeAuditId)
        .then(result => {
          if (active) setAudit(result)
        })
        .catch(() => {
          if (active) setAuditFailed(true)
        })
    }
    return () => {
      active = false
    }
  }, [view, activeAuditId])

  const archive = async (id: string) => {
    setPending(true)
    try {
      await api.archiveKnowledge(id)
      setRevision(value => value + 1)
    } catch {
      setFailed(true)
    } finally {
      setPending(false)
    }
  }

  const filtersChanged = (action: () => void) => {
    action()
    setOffset(0)
    setValues(undefined)
  }

  const number = new Intl.NumberFormat(i18n.language)

  const visibleKnowledgeItems = useMemo(() => {
    const raw = values?.items ?? []
    return reusedOnly ? raw.filter(item => item.usage_count > 0) : raw
  }, [values?.items, reusedOnly])

  const groupedKnowledge = useMemo(
    () => groupVerifiedStatements(visibleKnowledgeItems),
    [visibleKnowledgeItems],
  )

  const activityItems = values?.activity ?? []
  const filteredActivity = useMemo(() => {
    if (activityFilter === "all") return activityItems
    if (activityFilter === "ready") return activityItems.filter(item => item.outcome === "ready")
    if (activityFilter === "blocked") return activityItems.filter(item => item.outcome === "blocked")
    return activityItems.filter(item => {
      const origin = item.origin ?? (item.internal_reused && item.queries ? "mixed" : item.internal_reused ? "internal" : item.queries ? "external" : "none")
      return origin === "internal" || origin === "mixed" || (item.internal_reused ?? 0) > 0
    })
  }, [activityItems, activityFilter])

  const selectedSessionRow = useMemo(
    () => activityItems.find(item => item.id === activeAuditId) ?? null,
    [activityItems, activeAuditId],
  )

  const triggerSettings = () => {
    if (onOpenSettings) onOpenSettings()
    else openSettings("learning")
  }

  return (
    <section className="knowledge-center" aria-label={view === "overview" || view === "readiness" ? t("productPolish.overview") : t(`akaa.${view}`)}>
      {failed && (
        <div role="alert" className="knowledge-panel flex flex-wrap items-center gap-3">
          <p>{t("errors.network")}</p>
          <Button variant="outline" onClick={() => setRevision(value => value + 1)}>
            {t("dashboard.refresh")}
          </Button>
        </div>
      )}

      {/* TAB 2: Knowledge Base Filter Controls */}
      {view === "knowledge" && (
        <div className="space-y-2">
          <form
            className="knowledge-controls"
            onSubmit={event => {
              event.preventDefault()
              if (query !== input.trim() || offset !== 0) {
                filtersChanged(() => setQuery(input.trim()))
              }
            }}
          >
            <Input
              value={input}
              onChange={event => setInput(event.target.value)}
              aria-label={t("akaa.search")}
              placeholder={t("akaa.search")}
              maxLength={120}
            />
            <Select
              aria-label={t("learningUx.domainFilter")}
              value={domainFilter}
              onChange={event => filtersChanged(() => setDomainFilter(event.target.value))}
            >
              <option value="">{t("learningUx.allDomains")}</option>
              {(values?.readiness ?? (domainFilter ? [{ domain: domainFilter }] : [])).map(entry => (
                <option key={entry.domain} value={entry.domain}>
                  {domainLabel(t, entry.domain)}
                </option>
              ))}
            </Select>
            <Select
              aria-label={t("learningUx.statusFilter")}
              value={statusFilter}
              onChange={event => filtersChanged(() => setStatusFilter(event.target.value))}
            >
              <option value="">{t("learningUx.allStatuses")}</option>
              {["active", "stale", "quarantined", "archived"].map(value => (
                <option key={value} value={value}>
                  {t(`productPolish.knowledgeStatus.${value}`)}
                </option>
              ))}
            </Select>
            <Select
              aria-label={t("teamWorkspace.sort")}
              value={sort}
              onChange={event => filtersChanged(() => setSort(event.target.value))}
            >
              <option value="recent">{t("teamWorkspace.recent")}</option>
              <option value="reuse">{t("productPolish.sortReuse")}</option>
            </Select>
            <button
              type="button"
              className="sl-filter-pill"
              aria-pressed={reusedOnly}
              onClick={() => filtersChanged(() => setReusedOnly(current => !current))}
            >
              <Repeat2 size={14} aria-hidden="true" />
              {t("learningDash.knowledge.reusedOnly")}
            </button>
            <Button type="submit" variant="outline">
              <ScanSearch size={16} aria-hidden="true" />
              {t("experience.searchAction")}
            </Button>
          </form>

          {domainFilter && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>{t("learningDash.knowledge.filteredByDomain", { domain: domainLabel(t, domainFilter) })}</span>
              <button
                type="button"
                className="inline-flex items-center gap-1 text-primary hover:underline"
                onClick={() => filtersChanged(() => setDomainFilter(""))}
              >
                <X size={12} aria-hidden="true" />
                {t("conversation.clear")}
              </button>
            </div>
          )}
        </div>
      )}

      {!values && !failed && <MotionLoading scene="library" label={t("common.loading")} />}

      {/* TAB 1: Overview Dashboard (also serves legacy ?view=readiness) */}
      {values && (view === "overview" || view === "readiness") && (
        <OverviewDashboard
          values={values}
          readiness={readiness}
          indexing={indexing}
          experiences={experiences}
          onNavigate={onNavigate}
        />
      )}

      {/* TAB 2: Knowledge Base Evidence Cards */}
      {values && view === "knowledge" && (
        <>
          {groupedKnowledge.length === 0 ? (
            <div className="knowledge-panel knowledge-empty">
              <BookOpen size={24} aria-hidden="true" />
              <p className="font-semibold">
                {t(reusedOnly || domainFilter || query || statusFilter ? "learningDash.knowledge.noMatches" : "akaa.empty")}
              </p>
              {readiness && (!readiness.research_enabled || !readiness.embedding_available) && (
                <div className="mt-1 space-y-2 text-xs text-muted-foreground">
                  <p>{t("productPolish.emptyKnowledgeSetupHint")}</p>
                  <Button type="button" size="sm" variant="outline" onClick={triggerSettings}>
                    {t("productPolish.openLearningSettings")}
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <ul className="sl-evidence-cards" aria-label={t("akaa.knowledge")}>
              {groupedKnowledge.map(group => {
                const { item, sources } = group
                const isPrimary = sources.some(source => source.reliability === "primary")
                const hasVector = Boolean(
                  item.has_embedding || sources.some(source => source.has_embedding || source.embedding_status === "embedded"),
                )
                const dims = item.embedding_dimensions ?? readiness?.expected_native_dimensions ?? 1024
                const embeddingModel =
                  item.embedding_model ||
                  sources.find(source => source.embedding_model)?.embedding_model ||
                  (hasVector ? readiness?.embedding_model : null) ||
                  null
                const primarySource = sources.find(source => evidenceLink(source.url)) ?? sources[0]
                const primaryHref = evidenceLink(primarySource?.url)
                const hostname = urlHostname(primarySource?.url)
                const verifications = sources.flatMap(source => source.verification ?? [])
                const latestVerification = verifications.at(-1)
                const policyVersion = latestVerification?.policy ?? null
                const verdict = latestVerification?.verdict ?? null
                const contentHash =
                  primarySource?.content_hash || latestVerification?.source_digest || item.fingerprint || null
                const distinctQuote =
                  primarySource?.supporting_quote && primarySource.supporting_quote !== item.statement
                    ? primarySource.supporting_quote
                    : null

                return (
                  <li key={item.id} className="sl-evidence-card">
                    <div className="sl-evidence-badges">
                      <span className="sl-pill">{domainLabel(t, item.domain)}</span>
                      {isPrimary && (
                        <span className="sl-pill" data-tone="primary">
                          <ShieldCheck size={12} aria-hidden="true" />
                          {t("learningDash.knowledge.primarySource")}
                        </span>
                      )}
                      <span className="sl-pill" data-tone={hasVector ? "positive" : "warning"}>
                        <Cpu size={12} aria-hidden="true" />
                        {hasVector
                          ? t("learningDash.knowledge.vectorReady", { dims })
                          : t("learningDash.knowledge.vectorQueued")}
                      </span>
                      <span className="sl-pill" data-tone={item.usage_count > 0 ? "positive" : undefined}>
                        <Repeat2 size={12} aria-hidden="true" />
                        {t("learningDash.knowledge.reusedCount", { count: item.usage_count })}
                      </span>
                    </div>

                    <h3 className="sl-evidence-title">{knowledgeTitle(group)}</h3>

                    <blockquote
                      className="sl-quote-box"
                      lang={/[ก-๙]/.test(item.statement) ? "th" : "en"}
                    >
                      {item.statement}
                    </blockquote>
                    {distinctQuote && (
                      <blockquote className="sl-quote-box text-xs text-muted-foreground">
                        {distinctQuote}
                      </blockquote>
                    )}

                    <div className="sl-source-bar">
                      {primaryHref ? (
                        <a
                          className="sl-source-link"
                          href={primaryHref}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <Globe size={13} aria-hidden="true" />
                          <span>{hostname ?? primarySource?.title ?? primaryHref}</span>
                          <ArrowUpRight size={13} aria-hidden="true" />
                        </a>
                      ) : (
                        <span>{primarySource?.title ?? t("productPolish.noSource")}</span>
                      )}
                      <span>
                        {t("productPolish.verifiedAt")}: {localizedDate(item.verified_at, i18n.language)}
                        {" · "}
                        {t("productPolish.validUntil")}: {localizedDate(item.expires_at, i18n.language)}
                      </span>
                    </div>

                    <details className="sl-proof-details">
                      <summary>
                        <CheckCircle2 size={13} aria-hidden="true" />
                        {t("learningDash.knowledge.verificationProof")}
                      </summary>
                      <dl className="sl-proof-grid">
                        <div>
                          <dt>{t("learningDash.knowledge.proofPolicy")}</dt>
                          <dd>{policyVersion ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>{t("learningDash.knowledge.proofVerdict")}</dt>
                          <dd>{verdict ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>{t("learningDash.knowledge.proofModel")}</dt>
                          <dd>{embeddingModel ?? "—"}</dd>
                        </div>
                        <div>
                          <dt>{t("learningDash.knowledge.proofHash")}</dt>
                          <dd title={contentHash ?? undefined}>{shortHash(contentHash)}</dd>
                        </div>
                      </dl>

                      {sources.length > 0 && (
                        <ul className="knowledge-source-list">
                          {sources.map((reference, index) => (
                            <li key={index}>
                              {evidenceLink(reference.url) ? (
                                <a
                                  className="sl-source-link text-xs"
                                  href={evidenceLink(reference.url)}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  <span>{reference.title ?? urlHostname(reference.url) ?? reference.url}</span>
                                  <ArrowUpRight size={12} aria-hidden="true" />
                                </a>
                              ) : (
                                <strong className="text-xs">{reference.title ?? t("systemMonitor.unknown")}</strong>
                              )}
                              {reference.requirement_title && (
                                <span className="text-xs text-muted-foreground">
                                  {t("productPolish.requirementMapping", { title: reference.requirement_title })}
                                </span>
                              )}
                              {reference.audit_history?.some(event => event.reason === "off_domain_missing_rpg_context") && (
                                <span className="knowledge-integrity-note">{t("productPolish.rpgIntegrity")}</span>
                              )}
                            </li>
                          ))}
                        </ul>
                      )}

                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        {item.status === "quarantined" && (
                          <Button asChild size="sm" variant="outline">
                            <Link to="/trees/new/architect?from=learning">{t("productPolish.reevaluate")}</Link>
                          </Button>
                        )}
                        {(item.status === "active" || item.status === "stale") && group.ids.length === 1 && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={pending}
                            onClick={() => void archive(item.id)}
                          >
                            {t("experience.archive")}
                          </Button>
                        )}
                      </div>
                    </details>
                  </li>
                )
              })}
            </ul>
          )}
        </>
      )}

      {/* Legacy Patterns view fallback (direct usage) */}
      {values && view === "patterns" && (
        <ul className="sl-pattern-cards">
          {values.patterns.map(item => (
            <li key={item.id} className="knowledge-panel">
              <h3>{domainLabel(t, item.domain)}</h3>
              <p className="knowledge-meta">
                {t(`akaa.status.${item.status}`, { defaultValue: t("systemMonitor.unknown") })} ·{" "}
                {t("akaa.observations", { count: item.observations })}
              </p>
              <ul className="knowledge-pattern-roles">
                {item.roles.map(([role, caps], index) => (
                  <li key={index}>
                    <strong>{t(`architect.roles.${role}`, { defaultValue: t("systemMonitor.unknown") })}</strong>
                    {caps.length > 0 && <span>{caps.join(", ")}</span>}
                  </li>
                ))}
              </ul>
              {item.experience_ids.map((id, index) => (
                <Link key={id} className="block text-xs text-primary hover:underline" to={`/learning?experience=${encodeURIComponent(id)}`}>
                  {t("productPolish.supportingExperience", { index: index + 1 })}
                </Link>
              ))}
            </li>
          ))}
        </ul>
      )}

      {/* TAB 4: Activity & Audit Log */}
      {values && view === "activity" && (
        <div className="space-y-3">
          <div className="sl-filter-pills" role="group" aria-label={t("learningDash.activity.filterLabel")}>
            {(
              [
                { id: "all", count: activityItems.length },
                { id: "ready", count: activityItems.filter(i => i.outcome === "ready").length },
                {
                  id: "reused",
                  count: activityItems.filter(i => {
                    const o = i.origin ?? (i.internal_reused && i.queries ? "mixed" : i.internal_reused ? "internal" : i.queries ? "external" : "none")
                    return o === "internal" || o === "mixed" || (i.internal_reused ?? 0) > 0
                  }).length,
                },
                { id: "blocked", count: activityItems.filter(i => i.outcome === "blocked").length },
              ] as const
            ).map(filter => (
              <button
                key={filter.id}
                type="button"
                className="sl-filter-pill"
                aria-pressed={activityFilter === filter.id}
                onClick={() => setActivityFilter(filter.id)}
              >
                <span>{t(`learningDash.activity.filters.${filter.id}`)}</span>
                <span className="text-xs opacity-75">({number.format(filter.count)})</span>
              </button>
            ))}
          </div>

          {filteredActivity.length === 0 ? (
            <div className="knowledge-panel knowledge-empty">
              <Activity size={24} aria-hidden="true" />
              <p className="font-semibold">{t("learningDash.activity.empty")}</p>
            </div>
          ) : (
            <div className="sl-audit-layout">
              <div className="sl-audit-table-wrap">
                <table className="sl-audit-table">
                  <thead>
                    <tr>
                      <th>{t("learningDash.activity.colTime")}</th>
                      <th>{t("learningDash.activity.colTopic")}</th>
                      <th>{t("learningDash.activity.colStatus")}</th>
                      <th>{t("learningDash.activity.colCoverage")}</th>
                      <th>{t("learningDash.activity.colOrigin")}</th>
                      <th>{t("learningDash.activity.colRetainedReused")}</th>
                      <th>{t("learningDash.activity.colDuration")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredActivity.map(item => {
                      const title =
                        item.title ||
                        item.domains.map(value => domainLabel(t, value)).join(", ") ||
                        t("productPolish.learningSession")
                      const originKey =
                        item.origin ??
                        (item.internal_reused && item.queries
                          ? "mixed"
                          : item.internal_reused
                            ? "internal"
                            : item.queries
                              ? "external"
                              : "none")
                      const isSelected = activeAuditId === item.id
                      return (
                        <tr
                          key={item.id}
                          data-selected={isSelected ? "true" : undefined}
                          onClick={() => setSelectedAudit(isSelected ? null : item.id)}
                        >
                          <td className="whitespace-nowrap text-xs text-muted-foreground">
                            <time dateTime={item.created_at}>
                              {localizedDate(item.created_at, i18n.language, true)}
                            </time>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="text-left font-medium hover:underline"
                              aria-pressed={isSelected}
                              onClick={event => {
                                event.stopPropagation()
                                setSelectedAudit(isSelected ? null : item.id)
                              }}
                            >
                              {title}
                            </button>
                            {item.domains.length > 0 && (
                              <div className="text-xs text-muted-foreground">
                                {item.domains.map(value => domainLabel(t, value)).join(" · ")}
                              </div>
                            )}
                          </td>
                          <td>
                            <span
                              className="sl-pill"
                              data-tone={outcomeTone(item.outcome)}
                              title={item.outcome === "blocked" ? t("learningDash.activity.blockedGateHint") : undefined}
                            >
                              {outcomeBadgeText(item.outcome)}
                            </span>
                            {item.outcome === "blocked" && (
                              <p className="sl-blocked-reason">{t("learningDash.activity.blockedGateHint")}</p>
                            )}
                          </td>
                          <td>{item.coverage != null ? `${Math.round(item.coverage)}%` : "—"}</td>
                          <td>
                            {t(`learningDash.origin.short.${originKey}`, { queries: item.queries })}
                          </td>
                          <td>
                            {t("learningDash.activity.retainedReusedCell", {
                              saved: item.retained,
                              used: item.internal_reused ?? 0,
                            })}
                          </td>
                          <td className="whitespace-nowrap">
                            <span className="inline-flex items-center gap-1 text-muted-foreground">
                              <Clock size={12} aria-hidden="true" />
                              {formatDuration(item.duration_ms)}
                            </span>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>

              {activeAuditId && (
                <aside className="sl-audit-drawer" aria-label={t("productPolish.sessionDetails")}>
                  <div className="sl-audit-drawer-head">
                    <div>
                      <h3 className="text-base font-semibold">
                        {selectedSessionRow?.title ||
                          selectedSessionRow?.domains.map(value => domainLabel(t, value)).join(", ") ||
                          t("productPolish.sessionDetails")}
                      </h3>
                      {selectedSessionRow && (
                        <p className="text-xs text-muted-foreground">
                          {localizedDate(selectedSessionRow.created_at, i18n.language, true)} ·{" "}
                          {t(`productPolish.outcomes.${selectedSessionRow.outcome}`)}
                        </p>
                      )}
                      {selectedSessionRow?.outcome === "blocked" && (
                        <p className="sl-blocked-reason">{t("learningDash.activity.blockedGateHint")}</p>
                      )}
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      aria-label={t("common.close")}
                      onClick={() => setSelectedAudit(null)}
                    >
                      <X size={15} aria-hidden="true" />
                    </Button>
                  </div>

                  {selectedSessionRow && (
                    <dl className="sl-audit-facts">
                      <div>
                        <dt>{t("learningDash.activity.colCoverage")}</dt>
                        <dd>{selectedSessionRow.coverage != null ? `${Math.round(selectedSessionRow.coverage)}%` : "—"}</dd>
                      </div>
                      <div>
                        <dt>{t("learningDash.activity.queries")}</dt>
                        <dd>{number.format(selectedSessionRow.queries)}</dd>
                      </div>
                      <div>
                        <dt>{t("learningDash.activity.colOrigin")}</dt>
                        <dd>{t(`globalProduct.origin.${selectedSessionRow.origin ?? "none"}`)}</dd>
                      </div>
                      <div>
                        <dt>{t("learningDash.activity.colDuration")}</dt>
                        <dd>{formatDuration(selectedSessionRow.duration_ms)}</dd>
                      </div>
                      <div>
                        <dt>{t("learningDash.activity.retainedReused")}</dt>
                        <dd>
                          {t("learningDash.activity.retainedReusedCell", {
                            saved: selectedSessionRow.retained,
                            used: selectedSessionRow.internal_reused ?? 0,
                          })}
                        </dd>
                      </div>
                      <div>
                        <dt>{t("learningDash.activity.termination")}</dt>
                        <dd>{selectedSessionRow.termination ?? audit?.termination ?? "—"}</dd>
                      </div>
                    </dl>
                  )}

                  {auditFailed ? (
                    <p role="alert" className="text-sm text-destructive">{t("errors.network")}</p>
                  ) : audit ? (
                    <RksaEvidence audit={audit} />
                  ) : (
                    <p role="status" className="text-sm text-muted-foreground">{t("common.loading")}</p>
                  )}
                </aside>
              )}
            </div>
          )}
        </div>
      )}

      {/* Pagination */}
      {view !== "overview" && view !== "readiness" && (offset > 0 || values?.has_more?.[view]) && (
        <div className="flex gap-2">
          <Button
            variant="outline"
            disabled={offset === 0}
            onClick={() => {
              setValues(undefined)
              setOffset(value => Math.max(0, value - 25))
            }}
          >
            {t("akaa.previous")}
          </Button>
          <Button
            variant="outline"
            disabled={!values?.has_more?.[view]}
            onClick={() => {
              setValues(undefined)
              setOffset(value => value + 25)
            }}
          >
            {t("akaa.next")}
          </Button>
        </div>
      )}
    </section>
  )
}

export function LearnedTeamPatternsSection({
  experiences,
}: {
  experiences?: ExperienceCase[]
}) {
  const { t, i18n } = useTranslation()
  const [patterns, setPatterns] = useState<KnowledgeWorkspace["patterns"] | null>(null)
  const number = new Intl.NumberFormat(i18n.language)

  useEffect(() => {
    let active = true
    if (typeof api.knowledgeWorkspace === "function") {
      api
        .knowledgeWorkspace("", 0, {})
        .then(result => {
          if (active) setPatterns(result?.patterns ?? [])
        })
        .catch(() => {
          if (active) setPatterns([])
        })
    } else {
      setPatterns([])
    }
    return () => {
      active = false
    }
  }, [])

  const executedCount = useMemo(
    () =>
      (experiences ?? []).filter(item =>
        ["executed", "evaluated", "validated"].includes(item.outcomes.state),
      ).length,
    [experiences],
  )
  const validatedCount = useMemo(
    () =>
      (experiences ?? []).filter(
        item => item.outcomes.state === "validated" || item.eligibility === "validated",
      ).length,
    [experiences],
  )
  const domainCount = useMemo(
    () => new Set((experiences ?? []).map(item => item.presentation_domain ?? item.category).filter(Boolean)).size,
    [experiences],
  )

  return (
    <section className="sl-patterns-section" aria-label={t("learningDash.patterns.title")}>
      <div className="sl-panel-head mb-0">
        <div>
          <h3 className="flex items-center gap-2">
            <Layers3 size={18} aria-hidden="true" />
            {t("learningDash.patterns.title")}
          </h3>
          <p className="sl-panel-sub">{t("learningDash.patterns.description")}</p>
        </div>
      </div>

      {patterns == null ? (
        <p role="status" className="knowledge-meta">{t("common.loading")}</p>
      ) : patterns.length > 0 ? (
        <ul className="sl-pattern-cards">
          {patterns.map(item => (
            <li key={item.id} className="knowledge-panel space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h4 className="font-semibold">{domainLabel(t, item.domain)}</h4>
                <span className="sl-pill" data-tone={item.status === "supported" ? "positive" : "warning"}>
                  {t(`akaa.status.${item.status}`, { defaultValue: item.status })}
                </span>
              </div>
              <p className="knowledge-meta">{t("akaa.observations", { count: item.observations })}</p>
              <ul className="knowledge-pattern-roles">
                {item.roles.map(([role, caps], index) => (
                  <li key={index}>
                    <strong>{t(`architect.roles.${role}`, { defaultValue: role })}</strong>
                    {caps.length > 0 && <span className="text-muted-foreground">{caps.join(", ")}</span>}
                  </li>
                ))}
              </ul>
              {item.experience_ids.length > 0 && (
                <div className="flex flex-wrap gap-2 pt-1">
                  {item.experience_ids.map((id, index) => (
                    <Link
                      key={id}
                      className="text-xs text-primary hover:underline"
                      to={`/learning?experience=${encodeURIComponent(id)}`}
                    >
                      {t("productPolish.supportingExperience", { index: index + 1 })}
                    </Link>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <div className="knowledge-panel knowledge-empty">
          <div className="flex items-center gap-2 font-semibold text-sm">
            <Sparkles size={16} className="text-primary" aria-hidden="true" />
            <span>{t("learningDash.patterns.emptyTitle")}</span>
          </div>
          <p className="knowledge-meta">{t("learningDash.patterns.emptyHint")}</p>
          <div className="flex flex-wrap gap-2 pt-1">
            <span className="sl-pill" data-tone={executedCount > 0 ? "positive" : undefined}>
              <Database size={12} aria-hidden="true" />
              {t("learningDash.patterns.progressExecuted", { count: number.format(executedCount) })}
            </span>
            <span className="sl-pill" data-tone={validatedCount > 0 ? "positive" : undefined}>
              {t("learningDash.patterns.progressValidated", { count: number.format(validatedCount) })}
            </span>
            <span className="sl-pill">
              {t("learningDash.patterns.progressDomains", { count: number.format(domainCount) })}
            </span>
          </div>
        </div>
      )}
    </section>
  )
}
