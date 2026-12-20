import { RksaEvidence } from "@/components/tree/rksa-evidence"
import { WinterLoader } from "@/components/christmas/winter-art"
import { Activity, ArrowRight, BookOpen, BrainCircuit, Check, CircleHelp, Database, ExternalLink, Filter, Globe2, Network, Search, Sparkles } from "lucide-react"
import { useId, useState, type CSSProperties } from "react"
import { useTranslation } from "react-i18next"
import { useIsAdmin } from "@/auth"
import type { ArchitectJob, ArchitectLearningEvidence, LearningCaseMatch, LearningSource } from "@/lib/api"
import "./learning-evidence.css"

export function relevancePercent(score: unknown, locale: string, digits = 1) {
  if (typeof score !== "number" || !Number.isFinite(score) || score < 0 || score > 1) return undefined
  return new Intl.NumberFormat(locale, { style: "percent", minimumFractionDigits: digits, maximumFractionDigits: digits }).format(score)
}

function localizedReason(reason: string, t: ReturnType<typeof useTranslation>["t"]) {
  return t(`experience.reason.${reason}`, { defaultValue: t(`learningUx.facet.${reason}`, { defaultValue: reason }) })
}

function safeLink(value: string) {
  try {
    const url = new URL(value)
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) return url
  } catch { /* Historical source without a usable link. */ }
}

function CaseCard({ match, selected, legacyRanked }: { match: LearningCaseMatch; selected?: boolean; legacyRanked?: boolean }) {
  const { t, i18n } = useTranslation()
  const kind = match.score_kind ?? (legacyRanked ? "hybrid_relevance" : undefined)
  const percent = kind ? relevancePercent(match.score, i18n.language) : undefined
  const band = match.score >= .85 ? "veryHigh" : match.score >= .70 ? "high" : match.score >= .50 ? "partial" : match.score >= .30 ? "low" : "veryLow"
  return <li className="learning-case" data-selected={selected || undefined}>
    <div className="learning-case-top">
      {percent && <span className="learning-ring" style={{ "--relevance": `${match.score * 100}%` } as CSSProperties} aria-hidden="true">{percent}</span>}
      <div className="min-w-0">
        <h4>{match.title}</h4>
        <div className="learning-pills">
          {match.domain && <span>{t(`learningUx.domain.${match.domain}`, { defaultValue: match.domain })}</span>}
          <span data-tone={selected ? "positive" : match.evidence === "rejected" ? "caution" : undefined}>{t(selected ? "learningUx.selected" : match.evidence === "rejected" ? "learningUx.rejected" : "learningUx.considered")}</span>
          {match.evidence !== "rejected" && <span>{t(`experience.state.${match.evidence}`, { defaultValue: match.evidence })}</span>}
        </div>
      </div>
    </div>
    <p className="learning-score-label" title={kind === "hybrid_relevance" ? t("learningUx.scoreMeaning") : undefined}>{kind && percent
      ? <>{t(`learningUx.score.${kind}`)} <strong>{percent}</strong>{kind === "hybrid_relevance" && <> · {t(`learningUx.band.${band}`)}</>}</>
      : t("learningUx.scoreUnavailable")}</p>
    {match.reasons.length > 0 && <ul className="learning-reasons">{match.reasons.map(reason => <li key={reason}>{localizedReason(reason, t)}</li>)}</ul>}
    {!!match.matched_facets?.length && <p className="learning-case-meta">{t("learningUx.matches")} · {match.matched_facets.map(value => localizedReason(value, t)).join(" · ")}</p>}
    {typeof match.score === "number" && Number.isFinite(match.score) && <details className="learning-inline-details">
      <summary>{t("learningUx.scoreDetails")}</summary>
      {percent && <p>{relevancePercent(match.score, i18n.language, 2)} · {t(`learningUx.score.${kind}`)}</p>}
      <p>{t("learningUx.rawScore", { value: String(match.score) })}</p>
    </details>}
  </li>
}

function Sources({ sources, used }: { sources: LearningSource[]; used?: string[] }) {
  const { t, i18n } = useTranslation()
  return <ul className="learning-source-grid">
    {sources.map(source => {
      const url = safeLink(source.url)
      const included = used?.includes(source.content_hash)
      const date = Date.parse(source.retrieved_at)
      return <li key={source.content_hash} className="learning-source">
        <div className="learning-pills"><span>{url?.hostname ?? t("learningUx.unavailable")}</span>
          <span data-tone={included ? "positive" : undefined}>{t(included === undefined ? "learningUx.useUnknown" : included ? "learningUx.sent" : "learningUx.extractedOnly")}</span></div>
        <h4>{url ? <a href={url.href} target="_blank" rel="noopener noreferrer">{source.title}<ExternalLink size={14} aria-hidden="true" /></a> : source.title}</h4>
        <p className="learning-case-meta">{t(`experience.source.${source.reliability}`)}
          {Number.isFinite(date) && <> · <time dateTime={source.retrieved_at}>{new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium" }).format(date)}</time></>}
        </p>
        <p className="learning-source-quote">{source.excerpt}</p>
        {source.query && <p className="learning-case-meta">{t("learningUx.query")} · {source.query}</p>}
      </li>
    })}
  </ul>
}

function Research({ evidence }: { evidence: ArchitectLearningEvidence }) {
  const { t } = useTranslation()
  const admin = useIsAdmin()
  const trace = evidence.research_trace
  const limits = trace?.limits_reached ?? []
  const attempts = trace?.queries.length ?? 0
  const status = evidence.sources.length && attempts && limits.length ? "partial"
    : trace?.service_error === "busy" ? "busy"
    : evidence.research === "unavailable" && trace?.service_error === "search_failed" ? "searchFailed"
    : evidence.research === "no_useful_sources" && trace?.pages.length && trace.extracted === 0 ? "extractionFailed"
    : evidence.research
  const control = limits.includes("time") ? "research_seconds" : limits.includes("pages") ? "fetched_documents" : limits.includes("queries") ? "search_queries"
    : evidence.research === "admin_disabled" ? "research_enabled" : undefined
  const recordedQueries = !trace ? [...new Set(evidence.sources.map(source => source.query).filter(Boolean))] : []
  return <section className="learning-research" aria-label={t("learningUx.research")}>
    <div className="learning-section-heading"><Globe2 aria-hidden="true" /><div>
      <h3>{t("learningUx.research")}</h3>
      <p>{t(`learningUx.researchState.${status}`, { defaultValue: t(`experience.research.${status}`) })}{trace?.provider && <> · {trace.provider}</>}</p>
    </div></div>
    {!!limits.length && <p className="learning-callout">{limits.map(limit => t(`learningUx.limit.${limit}`)).join(" · ")}</p>}
    {control && (admin ? <a className="learning-text-link" href={`/settings?tab=learning&control=${control}#learning-${control}`}>{t("learningUx.openSettings")} <ArrowRight size={14} aria-hidden="true" /></a>
      : <p className="learning-case-meta">{t("phase61.adminRequired")}</p>)}
    {!!evidence.gaps?.length && <p className="learning-research-gaps">{t("learningUx.researchReason")} · {evidence.gaps.map(value => localizedReason(value, t)).join(" · ")}</p>}
    {(!trace || !!trace.queries.length) && <details className="learning-disclosure" open={trace?.queries.length ? true : undefined}>
      <summary>{t("learningUx.queries")}</summary>
      {trace ? <ul className="learning-attempts">{trace.queries.map((item, index) => <li key={`${item.query}-${index}`}>
        <strong>{item.query}</strong><span>{t(`learningUx.queryState.${item.outcome}`)}{item.discoveries != null && <> · {t("learningUx.discoveredCount", { count: item.discoveries })}</>}</span>
        {!!item.results?.length && <details className="learning-inline-details"><summary>{t("learningUx.metric.discovered")}</summary>
          <ul className="learning-reasons">{item.results.map((result, index) => <li key={`${result.domain}-${index}`}>{result.title || result.domain} · {result.domain}</li>)}</ul>
        </details>}
      </li>)}</ul> : <>
        <p className="learning-case-meta">{t("learningUx.historicalQueries")}</p>
        {recordedQueries.length > 0 && <ul className="learning-reasons">{recordedQueries.map(query => <li key={query}>{query}</li>)}</ul>}
      </>}
    </details>}
    {!!trace?.pages.length && <details className="learning-disclosure">
      <summary>{t("learningUx.inspected")}</summary>
      <ul className="learning-attempts">{trace.pages.map((page, index) => <li key={`${page.domain}-${index}`}>
        <strong>{page.title || page.domain}</strong><span>{page.domain} · {t(`learningUx.pageState.${page.outcome}`)}</span>
      </li>)}</ul>
    </details>}
    {evidence.sources.length > 0 && <Sources sources={evidence.sources} used={hasDecisionTrace(evidence) ? evidence.included_source_hashes : undefined} />}
  </section>
}

const stages = [
  { key: "analysis", icon: BrainCircuit }, { key: "retrieval", icon: Search },
  { key: "evaluation", icon: Filter }, { key: "research", icon: Globe2 },
  { key: "recommendation", icon: Network }, { key: "retention", icon: Database },
] as const

const jobStages = new Map([["analysing", "analysis"], ["retrieving", "retrieval"], ["evaluating", "evaluation"],
  ["researching", "research"], ["synthesizing", "recommendation"]])

function hasDecisionTrace(evidence: ArchitectLearningEvidence) {
  return evidence.schema_version === 2 || evidence.schema_version === 3
}

export function LiveLearningJourney({ job }: { job: ArchitectJob | null }) {
  const { t } = useTranslation()
  const observed = [...new Set((job?.history ?? []).map(item => jobStages.get(item.state)).filter(Boolean))]
  if (!observed.length) return null
  const current = job ? jobStages.get(job.state) : undefined
  const progress = job?.history.filter(item => typeof item.diagnostics?.akaa_iteration === "number").at(-1)?.diagnostics
  return <section className="learning-live" aria-label={t("learningUx.title")}>
    <h3>{t("learningUx.title")}</h3>
    {current && <WinterLoader scene={current === "research" ? "research" : "library"} />}
    {typeof progress?.akaa_iteration === "number" && typeof progress?.akaa_coverage === "number" && <p className="text-sm" role="status">
      {t("akaa.round", { count: progress.akaa_iteration })} · {t("akaa.coverage")} {Math.round(progress.akaa_coverage)}%
    </p>}
    <ol className="learning-live-steps">{observed.map(key => <li key={key} data-active={key === current} aria-current={key === current ? "step" : undefined}>
      {key === current ? <Activity size={16} aria-hidden="true" /> : <Check size={16} aria-hidden="true" />}{t(`learningUx.stage.${key}`)}
    </li>)}</ol>
  </section>
}

export function LearningEvidence({ evidence, assumptions = [] }: { evidence: ArchitectLearningEvidence; assumptions?: string[] }) {
  const { t, i18n } = useTranslation()
  const id = useId()
  const [active, setActive] = useState<(typeof stages)[number]["key"]>("analysis")
  const traced = hasDecisionTrace(evidence)
  const selected = new Set(traced ? evidence.selected_case_ids : [])
  const used = evidence.selected_cases ?? evidence.matches.filter(match => selected.has(match.id))
  const considered = evidence.matches.filter(match => !selected.has(match.id))
  const threshold = evidence.thresholds
  const stageNotes = {
    analysis: t(`learningUx.analysis.${evidence.analysis}`),
    retrieval: t(`experience.retrieval.${evidence.retrieval}`),
    evaluation: t(`experience.decision.${evidence.decision}`),
    research: t(`experience.research.${evidence.research}`),
    recommendation: evidence.recommendation_id ? t("learningUx.delivered") : t("learningUx.unavailable"),
    retention: t(`learningUx.retention.${evidence.retention_outcome ?? (evidence.retained ? "saved" : "unknown")}`),
  }
  const format = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })
  const duration = typeof evidence.elapsed_ms === "number" && Number.isFinite(evidence.elapsed_ms)
    ? evidence.elapsed_ms < 1000 ? t("learningUx.milliseconds", { value: format.format(evidence.elapsed_ms) })
      : t("learningUx.seconds", { value: format.format(evidence.elapsed_ms / 1000) }) : undefined
  const metrics = [
    ["retrieved", traced ? evidence.candidate_count : undefined], ["chosen", traced ? evidence.selected_case_ids?.length : undefined], ["filtered", traced ? evidence.rejected_count : undefined],
    ["queries", traced ? evidence.queries_attempted : undefined], ["inspected", traced ? evidence.documents_attempted : undefined],
    ["extracted", evidence.research_trace?.extracted], ["discovered", evidence.research_trace?.discovered], ["sentSources", traced ? evidence.included_source_hashes?.length : undefined],
  ] as const
  return <section className="learning-intelligence" aria-labelledby={`${id}-title`}>
    <header className="learning-intro">
      <span className="learning-intro-icon"><BrainCircuit aria-hidden="true" /></span>
      <div><h2 id={`${id}-title`}>{t("learningUx.title")}</h2>
        <p>{stageNotes.retrieval}{duration && <> · {t("learningUx.metric.duration")} {duration}</>}</p></div>
      <span className="learning-decision" data-outcome={evidence.decision}><Sparkles size={15} aria-hidden="true" />{t("learningUx.coverage")} · {stageNotes.evaluation}</span>
    </header>
    {evidence.akaa?.retrieval_diagnostics?.profile === "native" && <details>
      <summary>{i18n.language.startsWith("th") ? "เส้นทางค้นคืนหลักฐาน" : "Evidence retrieval routes"}</summary>
      <ul>{evidence.akaa.retrieval_diagnostics.queries.map((query, index) => <li key={index}>
        {[query.kind, query.dense, query.lexical, query.fused_count == null ? undefined :
          (i18n.language.startsWith("th") ? `รวม ${query.fused_count} รายการ` : `${query.fused_count} candidates`),
          query.result_cache_hit ? "cache hit" : undefined, ...(query.degraded ?? [])].filter(Boolean).join(" · ")}
      </li>)}</ul>
    </details>}
    {evidence.akaa && <RksaEvidence audit={evidence.akaa} />}
    <dl className="learning-metrics">
      {metrics.map(([key, count]) => <div key={key}><dt>{t(`learningUx.metric.${key}`)}</dt><dd>{count == null ? <span aria-label={t("learningUx.unavailable")}>—</span> : format.format(count)}</dd></div>)}
    </dl>
    <section className="learning-journey" aria-label={t("learningUx.journey")}>
      <h3>{t("learningUx.journey")}</h3>
      <ol>{stages.map(({ key, icon: Icon }) => <li key={key}><button type="button" className="learning-step"
        aria-pressed={active === key} aria-controls={`${id}-stage`} onClick={() => setActive(key)}>
        <span><Icon size={19} aria-hidden="true" /></span>{t(`learningUx.stage.${key}`)}
      </button></li>)}</ol>
      <div id={`${id}-stage`} className="learning-stage-note"><strong>{t(`learningUx.stage.${active}`)}</strong><p>{stageNotes[active]}</p></div>
    </section>
    <div className="learning-evidence-columns">
      <section className="learning-retrieval">
        <div className="learning-section-heading"><BookOpen aria-hidden="true" /><div><h3>{t("experience.usedCases")}</h3>
          <p>{t("learningUx.scoreMeaning")}</p></div></div>
        {used.length ? <ul className="learning-case-list">{used.map(match => <CaseCard key={match.id} match={match} selected legacyRanked={evidence.schema_version === 2} />)}</ul>
          : <p className="learning-case-meta">{t(!traced || selected.size || evidence.selected_case_ids == null ? "learningUx.caseDetailsMissing" : "learningUx.noSelected")}</p>}
        <details className="learning-disclosure">
          <summary>{t("experience.candidateDetails")}{traced && evidence.rejected_count != null && <> · {t("learningUx.rejectedCount", { count: evidence.rejected_count })}</>}</summary>
          {!!evidence.rejected?.length && <><h4>{t("experience.rejectedCases")}</h4><ul className="learning-case-list">{evidence.rejected.map(match => <CaseCard key={match.id} match={match} />)}</ul></>}
          {!!considered.length && <><h4>{t("experience.consideredCases")}</h4><ul className="learning-case-list">{considered.map(match => <CaseCard key={match.id} match={match} legacyRanked={evidence.schema_version === 2} />)}</ul></>}
          {!evidence.rejected?.length && !considered.length && <p>{t(traced && evidence.rejected_count === 0 ? "learningUx.noRejected" : "learningUx.caseDetailsMissing")}</p>}
        </details>
        <details className="learning-disclosure">
          <summary>{t("learningUx.thresholds")}</summary>
          {threshold ? <dl className="learning-thresholds">
            <div><dt>{t("learningUx.sufficientThreshold")}</dt><dd>{relevancePercent(threshold.sufficient, i18n.language)}</dd></div>
            <div><dt>{t("learningUx.partialThreshold")}</dt><dd>{relevancePercent(threshold.partial, i18n.language)}</dd></div>
            <div><dt>{t("learningUx.facetThreshold")}</dt><dd>{relevancePercent(threshold.partial_with_facets, i18n.language)}</dd></div>
          </dl> : <p>{t("learningUx.historicalThresholds")}</p>}
          <p><CircleHelp size={14} className="inline" aria-hidden="true" /> {t("learningUx.thresholdHelp")}</p>
        </details>
      </section>
      <Research evidence={evidence} />
    </div>
    <section className="learning-transfer" aria-label={t("learningUx.transfer")}>
      <header><Network size={19} aria-hidden="true" /><h3>{t("learningUx.transfer")}</h3></header>
      <div>
        {!evidence.akaa && !!evidence.gaps?.length && <article><h4>{t("experience.gaps")}</h4><ul className="learning-reasons">{evidence.gaps.map(gap => <li key={gap}>{localizedReason(gap, t)}</li>)}</ul></article>}
        {!!evidence.adaptation.length && <article><h4>{t("learningUx.adaptation")}</h4><ul className="learning-reasons">{evidence.adaptation.map(item => <li key={item}>{t(`learningUx.adaptationText.${item === "Adapt past role responsibilities and review strategies to the current brief and constraints." ? "roles" : item === "Use public evidence to identify relevant responsibilities and design risks." ? "research" : "other"}`, { defaultValue: item })}</li>)}</ul></article>}
        {!!assumptions.length && <article><h4>{t("learningUx.proposalAssumptions")}</h4><ul className="learning-reasons">{assumptions.map(item => <li key={item}>{item}</li>)}</ul></article>}
        <article><h4>{t("learningUx.stage.retention")}</h4><p>{stageNotes.retention}</p></article>
      </div>
    </section>
    {evidence.recommendation_id && <details className="learning-inline-details">
      <summary>{t("experience.recommendation")}</summary>
      <p className="break-all">{evidence.recommendation_id}</p>
    </details>}
  </section>
}
