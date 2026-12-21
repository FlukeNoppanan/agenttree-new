import { useEffect, useState } from "react"
import { Activity, ArrowUpRight, BookOpen, BrainCircuit, Layers3, Network, ScanSearch } from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { api, type KnowledgeAudit, type KnowledgeWorkspace, type LearningReadiness } from "@/lib/api"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { useChatFirst } from "@/components/chat-first/experience"
import { domainLabel, evidenceLink, localizedDate } from "@/lib/learning-presentation"
import { ProductMetrics } from "@/components/product-metrics"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import { RksaEvidence } from "@/components/tree/rksa-evidence"
import { MotionLoading } from "@/components/motion/motion-feedback"
import "@/components/knowledge-intelligence.css"

export const knowledgeViews = ["overview", "knowledge", "patterns", "readiness", "activity"] as const
export type KnowledgeView = typeof knowledgeViews[number]
type KnowledgeItem = KnowledgeWorkspace["items"][number]
type KnowledgeGroup = { item: KnowledgeItem; ids: string[]; topics: string[]; sources: KnowledgeItem["sources"] }

function groupVerifiedStatements(items: KnowledgeItem[]) {
  const grouped = new Map<string, KnowledgeGroup>()
  for (const item of items) {
    const key = JSON.stringify([item.domain, item.statement, [...item.conditions].sort(), item.status])
    const existing = grouped.get(key)
    if (existing) {
      existing.ids.push(item.id)
      if (!existing.topics.includes(item.topic)) existing.topics.push(item.topic)
      for (const source of item.sources) {
        if (!existing.sources.some(row => row.url === source.url && row.content_hash === source.content_hash)) existing.sources.push(source)
      }
    } else {
      grouped.set(key, { item, ids: [item.id], topics: [item.topic], sources: [...item.sources] })
    }
  }
  return [...grouped.values()]
}

function knowledgeTitle(group: KnowledgeGroup) {
  return group.sources.find(source => source.requirement_title)?.requirement_title ||
    group.sources.find(source => source.title)?.title || group.item.statement.trim().split(/(?<=[.!?])\s/)[0]
}

function Overview({ values }: { values: KnowledgeWorkspace }) {
  const { t, i18n } = useTranslation()
  const statistics = values.overview
  const metrics = ["experiences", "verified", "sources", "domains", "reused", "external_sessions", "pending", "patterns"] as const
  const maxSession = Math.max(1, ...statistics.sessions.map(day => day.count))
  const maxDomain = Math.max(1, ...values.readiness.map(domain => domain.knowledge))
  const number = new Intl.NumberFormat(i18n.language)
  return <>
    <dl className="knowledge-summary">
      {metrics.map(key => <div key={key}><dt>{t(key === "patterns" ? "globalProduct.patternMetric" : `productPolish.metric.${key}`)}</dt>
        <dd>{statistics[key] == null ? "—" : number.format(statistics[key])}</dd></div>)}
    </dl>
    {statistics.sample_limited && <p className="text-sm text-muted-foreground">{t("productPolish.sampleLimit")}</p>}
    <div className="knowledge-columns">
      <section className="knowledge-panel">
        <h3>{t("productPolish.learningTrend")}</h3>
        {statistics.sessions.length ? <ul className="knowledge-bars">
          {statistics.sessions.slice(-18).map(day => <li key={day.date}>
            <span>{localizedDate(day.date, i18n.language)}</span><progress max={maxSession} value={day.count} aria-label={localizedDate(day.date, i18n.language)} />
            <strong>{number.format(day.count)}</strong>
          </li>)}</ul> : <p>{t("productPolish.noHistory")}</p>}
      </section>
      <section className="knowledge-panel">
        <h3>{t("productPolish.domainDistribution")}</h3>
        {values.readiness.some(domain => domain.knowledge > 0) ? <ul className="knowledge-bars">
          {values.readiness.filter(domain => domain.knowledge > 0).slice(0, 10).map(domain => <li key={domain.domain}>
            <span>{domainLabel(t, domain.domain)}</span><progress max={maxDomain} value={domain.knowledge} aria-label={domainLabel(t, domain.domain)} />
            <strong>{number.format(domain.knowledge)}</strong>
          </li>)}</ul> : <p>{t("productPolish.noKnowledge")}</p>}
      </section>
    </div>
    {statistics.growth && <LearningGrowth days={statistics.growth} limited={statistics.experience_sample_limited} />}
    <div className="knowledge-columns">
      <section className="knowledge-panel"><h3>{t("globalProduct.evidenceOrigin")}</h3>
        <p className="knowledge-meta">{t("globalProduct.evidenceOriginHelp")}</p>
        <ProductMetrics entries={["internal", "external", "mixed", "none"].map(key => ({
          label: t(`globalProduct.origin.${key}`), value: number.format(statistics.origin_distribution?.[key] ?? 0),
        }))} />
      </section>
      <section className="knowledge-panel"><h3>{t("globalProduct.latestLearning")}</h3>
        {values.activity.length ? <ul className="product-result-list">{values.activity.slice(0, 4).map(item => <li key={item.id}>
          <Link className="hover:underline" to={`/learning?view=activity&audit=${encodeURIComponent(item.id)}`}>
            <strong>{item.title ?? t("productPolish.learningSession")}</strong></Link>
          <p>{t(`productPolish.outcomes.${item.outcome}`)} · {t("globalProduct.reuseRetained", {used: item.internal_reused ?? 0, saved: item.retained})}</p>
        </li>)}</ul> : <p>{t("productPolish.noHistory")}</p>}
      </section>
    </div>
    {Object.keys(statistics.outcomes).length > 0 && <dl className="knowledge-summary">
      {Object.entries(statistics.outcomes).map(([key, count]) => <div key={key}>
        <dt>{t(`productPolish.outcomes.${key}`)}</dt><dd>{number.format(count)}</dd>
      </div>)}
    </dl>}
  </>
}

function LearningGrowth({ days, limited }: { days: NonNullable<KnowledgeWorkspace["overview"]["growth"]>; limited?: boolean }) {
  const { t, i18n } = useTranslation()
  const [series, setSeries] = useState<"knowledge" | "experience" | "reuse" | "search">("knowledge")
  const [cumulative, setCumulative] = useState(false)
  const canAccumulate = series === "experience" || series === "knowledge"
  const key = cumulative && canAccumulate ? (series === "knowledge" ? "accumulated_knowledge" : "accumulated_experiences") : series
  const recent = days.slice(-30)
  const max = Math.max(1, ...recent.map(day => day[key]))
  return <section className="knowledge-panel">
    <h3>{t("globalProduct.learningGrowth")}</h3>
    <p className="knowledge-meta">{t("globalProduct.learningGrowthHelp")}</p>
    {limited && <p className="knowledge-meta">{t("globalProduct.experienceLimit")}</p>}
    <div className="product-toolbar my-3">
      <Select aria-label={t("globalProduct.series")} value={series} onChange={event => setSeries(event.target.value as typeof series)}>
        {(["knowledge", "experience", "reuse", "search"] as const).map(value => <option key={value} value={value}>
          {t(`globalProduct.seriesNames.${value}`)}</option>)}
      </Select>
      {canAccumulate && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={cumulative}
        onChange={event => setCumulative(event.target.checked)} />{t("globalProduct.accumulated")}</label>}
    </div>
    {recent.length > 0 ? <ul className="knowledge-bars">{recent.map(day => <li key={day.date}>
      <span>{localizedDate(day.date, i18n.language)}</span><progress max={max} value={day[key]}
        aria-label={localizedDate(day.date, i18n.language)} /><strong>{day[key].toLocaleString(i18n.language)}</strong>
    </li>)}</ul> : <p>{t("productPolish.noHistory")}</p>}
  </section>
}

export function KnowledgeIntelligence({ view, auditId, domain }: { view: KnowledgeView; auditId?: string | null; domain?: string | null }) {
  const { t, i18n } = useTranslation()
  const preview = useChatFirst()
  const { openSettings, hasTopBarHost } = useChatFirstBridge()
  const useSettingsModal = preview || hasTopBarHost
  const [readiness, setReadiness] = useState<LearningReadiness | null>(null)
  const [values, setValues] = useState<KnowledgeWorkspace>()
  const [audit, setAudit] = useState<KnowledgeAudit>()
  const [query, setQuery] = useState("")
  const [input, setInput] = useState("")
  const [domainFilter, setDomainFilter] = useState(domain ?? "")
  const [statusFilter, setStatusFilter] = useState("")
  const [source, setSource] = useState("")
  const [sourceFilter, setSourceFilter] = useState("")
  const [sort, setSort] = useState("recent")
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  const [auditFailed, setAuditFailed] = useState(false)
  const [offset, setOffset] = useState(0)
  const [revision, setRevision] = useState(0)
  const [selected, setSelected] = useState<string | null | undefined>()
  const [selectedItem, setSelectedItem] = useState<KnowledgeGroup>()
  const activeAuditId = selected === undefined ? auditId : selected
  useEffect(() => {
    let active = true
    api.knowledgeWorkspace(query, offset, { domain: domainFilter, status: statusFilter, source: sourceFilter, sort })
      .then(result => { if (active) { setValues(result); setFailed(false) } })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [query, offset, revision, domainFilter, statusFilter, sourceFilter, sort])
  useEffect(() => {
    if (view !== "knowledge" && view !== "patterns") return
    let active = true
    if (typeof api.learningReadiness === "function") {
      api.learningReadiness().then(result => { if (active) setReadiness(result) }).catch(() => {})
    }
    return () => { active = false }
  }, [view])
  useEffect(() => {
    let active = true
    setAudit(undefined)
    setAuditFailed(false)
    if (view === "activity" && activeAuditId) {
      api.knowledgeAudit(activeAuditId).then(result => { if (active) setAudit(result) })
        .catch(() => { if (active) setAuditFailed(true) })
    }
    return () => { active = false }
  }, [view, activeAuditId])
  const archive = async (id: string) => {
    setPending(true)
    try { await api.archiveKnowledge(id); setRevision(value => value + 1); setSelectedItem(undefined) }
    catch { setFailed(true) }
    finally { setPending(false) }
  }
  const activeList = view === "overview" ? undefined : values?.[view === "knowledge" ? "items" : view]
  const Icon = { overview: BrainCircuit, knowledge: BookOpen, patterns: Layers3, readiness: Network, activity: Activity }[view]
  const filtersChanged = (action: () => void) => { action(); setOffset(0); setValues(undefined) }
  const digits = new Intl.NumberFormat(i18n.language)

  return <section className="knowledge-center" aria-labelledby="ki-title">
    <h2 id="ki-title"><Icon size={21} aria-hidden />{view === "overview" ? t("productPolish.overview") : t(`akaa.${view}`)}</h2>
    {failed && <div role="alert" className="knowledge-panel flex flex-wrap items-center gap-3">
      <p>{t("errors.network")}</p><Button variant="outline" onClick={() => setRevision(value => value + 1)}>{t("dashboard.refresh")}</Button>
    </div>}
    {view === "knowledge" && <form className="knowledge-controls" onSubmit={event => {
      event.preventDefault()
      if (query !== input.trim() || sourceFilter !== source.trim() || offset !== 0) {
        filtersChanged(() => { setQuery(input.trim()); setSourceFilter(source.trim()) })
      }
    }}>
      <Input value={input} onChange={event => setInput(event.target.value)}
        aria-label={t("akaa.search")} placeholder={t("akaa.search")} maxLength={120} />
      <Input value={source} onChange={event => setSource(event.target.value)}
        aria-label={t("productPolish.sourceFilter")} placeholder={t("productPolish.sourceFilter")} maxLength={120} />
      <Select aria-label={t("learningUx.domainFilter")} value={domainFilter}
        onChange={event => filtersChanged(() => setDomainFilter(event.target.value))}>
        <option value="">{t("learningUx.allDomains")}</option>
        {(values?.readiness ?? (domainFilter ? [{domain: domainFilter}] : [])).map(entry => <option key={entry.domain} value={entry.domain}>
          {domainLabel(t, entry.domain)}</option>)}
      </Select>
      <Select aria-label={t("learningUx.statusFilter")} value={statusFilter}
        onChange={event => filtersChanged(() => setStatusFilter(event.target.value))}>
        <option value="">{t("learningUx.allStatuses")}</option>
        {["active", "stale", "quarantined", "archived"].map(value => <option key={value} value={value}>{t(`productPolish.knowledgeStatus.${value}`)}</option>)}
      </Select>
      <Select aria-label={t("teamWorkspace.sort")} value={sort} onChange={event => filtersChanged(() => setSort(event.target.value))}>
        <option value="recent">{t("teamWorkspace.recent")}</option><option value="reuse">{t("productPolish.sortReuse")}</option>
      </Select>
      <Button type="submit" variant="outline"><ScanSearch size={17} />{t("experience.searchAction")}</Button>
    </form>}
    {!values && !failed && <MotionLoading scene="library" label={t("common.loading")} />}
    {values && view === "overview" && <Overview values={values} />}
    {values && activeList?.length === 0 && <div className="knowledge-panel knowledge-empty">
      <Icon size={26} aria-hidden /><p className="font-semibold">{t(view === "patterns" ? "productPolish.noPatterns" : "akaa.empty")}</p>
      {view === "patterns" && <p>{t("productPolish.patternRules")}</p>}
      {(view === "knowledge" || view === "patterns") && readiness && (!readiness.research_enabled || !readiness.embedding_available) && (
        <div className="mt-2 space-y-2 text-xs text-muted-foreground">
          <p>{t("productPolish.emptyKnowledgeSetupHint")}</p>
          {useSettingsModal ? (
            <Button type="button" size="sm" variant="outline" onClick={() => openSettings("learning")}>
              {t("productPolish.openLearningSettings")}
            </Button>
          ) : (
            <Button asChild size="sm" variant="outline">
              <Link to="/settings?tab=learning">{t("productPolish.openLearningSettings")}</Link>
            </Button>
          )}
        </div>
      )}
    </div>}
    {view === "knowledge" && <ul className="knowledge-cards">
      {groupVerifiedStatements(values?.items ?? []).map(group => {
        const { item } = group
        return <li key={item.id} className="knowledge-panel knowledge-card">
          <span className="knowledge-eyebrow">{domainLabel(t, item.domain)}</span>
          <h3>{knowledgeTitle(group)}</h3>
          <p className="knowledge-preview">{item.statement}</p>
          <p className="knowledge-meta">{t(`productPolish.knowledgeStatus.${item.status}`, {defaultValue: t("systemMonitor.unknown")})}
            {" · "}{t("akaa.uses", { count: item.usage_count })}{" · "}{localizedDate(item.verified_at, i18n.language)}</p>
          <Button variant="outline" onClick={() => setSelectedItem(group)}>{t("productPolish.openEvidence")}<ArrowUpRight size={15} /></Button>
        </li>
      })}
    </ul>}
    <Dialog open={Boolean(selectedItem)} onOpenChange={open => { if (!open) setSelectedItem(undefined) }}>
      {selectedItem && <DialogContent className="knowledge-detail">
        <DialogHeader><DialogTitle>{knowledgeTitle(selectedItem)}</DialogTitle>
          <DialogDescription>{domainLabel(t, selectedItem.item.domain)} · {t(`productPolish.knowledgeStatus.${selectedItem.item.status}`)}</DialogDescription>
        </DialogHeader>
        <section><h3>{t("productPolish.originalEvidence")}</h3><blockquote lang={/[ก-๙]/.test(selectedItem.item.statement) ? "th" : "en"}>
          {selectedItem.item.statement}
        </blockquote></section>
        <dl className="knowledge-detail-facts">
          <div><dt>{t("productPolish.verifiedAt")}</dt><dd>{localizedDate(selectedItem.item.verified_at, i18n.language)}</dd></div>
          <div><dt>{t("productPolish.validUntil")}</dt><dd>{localizedDate(selectedItem.item.expires_at, i18n.language)}</dd></div>
          <div><dt>{t("productPolish.topics")}</dt><dd>{selectedItem.topics.map(topic => topic.replaceAll("_", " ")).join(", ")}</dd></div>
        </dl>
        {selectedItem.item.conditions.length > 0 && <p>{selectedItem.item.conditions.join(" · ")}</p>}
        <section><h3>{t("productPolish.metric.sources")}</h3>
          {selectedItem.sources.length ? <ul className="knowledge-source-list">{selectedItem.sources.map((reference, index) => <li key={index}>
            {evidenceLink(reference.url) ? <a href={evidenceLink(reference.url)} target="_blank" rel="noreferrer">
              {reference.title ?? reference.url}<ArrowUpRight size={14} /></a> : <strong>{reference.title ?? t("systemMonitor.unknown")}</strong>}
            {reference.verified_license || reference.license ? <p>{reference.verified_license ?? reference.license}</p> : null}
            {reference.requirement_title && <p>{t("productPolish.requirementMapping", {title: reference.requirement_title})}</p>}
            {reference.supporting_quote && reference.supporting_quote !== selectedItem.item.statement && <blockquote>{reference.supporting_quote}</blockquote>}
            {reference.audit_history?.some(event => event.reason === "off_domain_missing_rpg_context") &&
              <p className="knowledge-integrity-note">{t("productPolish.rpgIntegrity")}</p>}
          </li>)}</ul> : <p>{t("productPolish.noSource")}</p>}
        </section>
        {selectedItem.item.status === "quarantined" && <Button asChild variant="outline">
          <Link to="/trees/new/architect?from=learning">{t("productPolish.reevaluate")}</Link>
        </Button>}
        {(selectedItem.item.status === "active" || selectedItem.item.status === "stale") && selectedItem.ids.length === 1 &&
          <Button size="sm" variant="outline" disabled={pending} onClick={() => void archive(selectedItem.item.id)}>{t("experience.archive")}</Button>}
      </DialogContent>}
    </Dialog>
    {view === "patterns" && <ul className="knowledge-cards">{values?.patterns.map(item => <li key={item.id} className="knowledge-panel">
      <h3>{domainLabel(t, item.domain)}</h3><p>{t(`akaa.status.${item.status}`, { defaultValue: t("systemMonitor.unknown") })} · {t("akaa.observations", { count: item.observations })}</p>
      <ul className="knowledge-pattern-roles">{item.roles.map(([role, caps], index) => <li key={index}>
        <strong>{t(`architect.roles.${role}`, {defaultValue: t("systemMonitor.unknown")})}</strong>{caps.length > 0 && <span>{caps.join(", ")}</span>}
      </li>)}</ul>
      {item.experience_ids.map((id, index) => <Link key={id} className="block" to={`/learning?experience=${encodeURIComponent(id)}`}>
        {t("productPolish.supportingExperience", {index: index + 1})}
      </Link>)}
    </li>)}</ul>}
    {view === "readiness" && <ul className="knowledge-cards">{values?.readiness.map(item => <li key={item.domain} className="knowledge-panel knowledge-card">
      <h3>{domainLabel(t, item.domain)}</h3>
      <p>{t("akaa.notEvaluated")}</p>
      <dl className="knowledge-detail-facts">
        {(["knowledge", "verified", "experiences", "reuse_count", "sources"] as const).map(metric => <div key={metric}>
          <dt>{t(metric === "sources" ? "productPolish.metric.sources" : `productPolish.domainMetrics.${metric}`)}</dt><dd>{digits.format(item[metric] ?? 0)}</dd>
        </div>)}
      </dl>
      {item.latest && <p className="knowledge-meta">{t("productPolish.verifiedAt")} · {localizedDate(item.latest, i18n.language)}</p>}
      {item.topics.length > 0 && <p>{t("productPolish.topics")} · {item.topics.map(topic => topic.replaceAll("_", " ")).join(", ")}</p>}
      {item.gaps.length > 0 && <details><summary>{t("productPolish.observedGaps")}</summary><ul className="learning-reasons">
        {item.gaps.map(gap => <li key={gap}>{gap}</li>)}</ul></details>}
      <Button variant="outline" asChild><Link to={`/learning?view=knowledge&domain=${encodeURIComponent(item.domain)}`}>
        {t("productPolish.exploreDomain")}<ArrowUpRight size={15} />
      </Link></Button>
    </li>)}</ul>}
    {view === "activity" && <>
      <ol className="knowledge-timeline">{values?.activity.map(item => <li key={item.id} className="knowledge-panel">
        <div>
          <time dateTime={item.created_at}>{localizedDate(item.created_at, i18n.language, true)}</time>
          <h3>{item.title ?? (item.domains.map(value => domainLabel(t, value)).join(", ") || t("productPolish.learningSession"))}</h3>
          <p>{t(`productPolish.outcomes.${item.outcome}`)}</p>
          <p className="knowledge-meta">
            {item.coverage != null && <>{t("productPolish.taskCoverage", { percent: Math.round(item.coverage) })} · </>}
            {t("productPolish.sessionCounts", item)}
            {item.internal_reused != null && <> · {t("globalProduct.reusedEvidence", { count: item.internal_reused })}</>}
            {item.duration_ms != null && <> · {t("productPolish.elapsed", { seconds: Math.round(item.duration_ms / 1000) })}</>}
          </p>
        </div>
        <Button type="button" variant="outline" aria-pressed={activeAuditId === item.id}
          onClick={() => setSelected(activeAuditId === item.id ? null : item.id)}>{t("productPolish.sessionDetails")}</Button>
      </li>)}</ol>
      {activeAuditId && <section className="knowledge-panel" aria-label={t("productPolish.sessionDetails")}>
        {auditFailed ? <p role="alert">{t("errors.network")}</p> : audit ? <RksaEvidence audit={audit} /> : <p role="status">{t("common.loading")}</p>}
      </section>}
    </>}
    {view !== "overview" && view !== "readiness" && (offset > 0 || values?.has_more[view]) && <div className="flex gap-2">
      <Button variant="outline" disabled={offset === 0} onClick={() => {setValues(undefined); setOffset(value => Math.max(0, value - 25))}}>{t("akaa.previous")}</Button>
      <Button variant="outline" disabled={!values?.has_more[view]} onClick={() => {setValues(undefined); setOffset(value => value + 25)}}>{t("akaa.next")}</Button>
    </div>}
  </section>
}
