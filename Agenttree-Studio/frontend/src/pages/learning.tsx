import {
  KnowledgeIntelligence,
  LearnedTeamPatternsSection,
  type KnowledgeView,
  type LearningTabTarget,
} from "@/components/knowledge-intelligence"
import { ExperienceSettings } from "@/components/experience-settings"
import { Archive, ArrowLeft, BrainCircuit, Check, Clock, Cpu, Database, Download, Search, Settings2, ShieldAlert } from "lucide-react"
import { useEffect, useId, useMemo, useRef, useState } from "react"
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom"
import { domainLabel as formatDomain, localizedDate } from "@/lib/learning-presentation"
import { useTranslation } from "react-i18next"

import { Notice } from "@/components/notice"
import { PageHeader } from "@/components/page-header"
import { ArchitectBlueprint } from "@/components/tree/architect-blueprint"
import { LearningEvidence } from "@/components/tree/learning-evidence"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { api, type AgentDraft, type ArchitectProposal, type ExperienceCase, type TreeListItem } from "@/lib/api"

const states = ["generated", "approved", "executed", "evaluated", "validated", "poor", "quarantined", "archived"]
const eligibilities = ["provisional", "validated", "needs_review", "excluded", "archived"]
const emptyBindings = new Map<string, ArchitectProposal["agents"][number]>()

function eligibility(item: ExperienceCase) {
  return item.eligibility ?? (item.outcomes.state === "quarantined" ? "excluded" : item.archived ? "archived" :
    item.outcomes.state === "poor" ? "needs_review" : item.outcomes.state === "validated" ? "validated" : "provisional")
}

function ExperienceStatus({ item }: { item: ExperienceCase }) {
  const { t } = useTranslation()
  const state = item.outcomes.state
  const allowed = eligibility(item)
  return <span className="learning-pills">
    <span title={t(`learningUx.stateHelp.${state}`, { defaultValue: "" })}>{t(`learningUx.lifecycle.${state}`, { defaultValue: t(`experience.state.${state}`) })}</span>
    {(state !== "quarantined" && state !== "archived" || state === "archived" && allowed === "excluded") &&
      <span data-tone={allowed === "excluded" || allowed === "needs_review" ? "caution" : allowed === "validated" ? "positive" : undefined}>
        {t(`learningUx.eligibility.${allowed}`)}
      </span>}
  </span>
}

function ExperienceBlueprint({ blueprint }: { blueprint: NonNullable<ExperienceCase["blueprint"]> }) {
  const { t } = useTranslation()
  const [selected, setSelected] = useState<string | null>(null)
  const inspector = useId()
  const agents = useMemo(() => {
    const roles = new Map()
    return blueprint.agents.flatMap((item): AgentDraft[] => {
      if (item.role !== "root" && item.role !== "manager" && item.role !== "specialist") return []
      const count = (roles.get(item.role) ?? 0) + 1
      roles.set(item.role, count)
      const label = t(`architect.roles.${item.role}`)
      const fallbackName = count === 1 && !blueprint.agents.some(other => other !== item && other.role === item.role) ? label : `${label} ${count}`
      return [{ id: item.key, agent_type: item.role, name: item.name || fallbackName, description: item.responsibilities[0] ?? "", parent_agent_id: item.parent,
        provider_connection_id: null, model_id: null, system_instruction: null, capabilities: item.capabilities, settings: null }]
    })
  }, [blueprint, t])
  const active = blueprint.agents.find(agent => agent.key === selected)
  if (!agents.length) return null
  return <section className="memory-blueprint">
    <h3>{t("experience.blueprint")}</h3>
    <div>
      <ArchitectBlueprint agents={agents} details={emptyBindings} selectedId={selected} inspectorId={inspector} onSelect={agent => setSelected(agent.id)} />
      <aside id={inspector}>
        {active ? <><h4>{agents.find(agent => agent.id === active.key)?.name}</h4>
          <ul className="learning-reasons">{active.responsibilities.filter(Boolean).map(value => <li key={value}>{value}</li>)}</ul>
          {!!active.capabilities.length && <div className="learning-pills">{active.capabilities.map(value => <span key={value}>{value}</span>)}</div>}
          {active.review && <p>{active.review}</p>}
        </> : <p>{t("learningUx.inspectNode")}</p>}
      </aside>
    </div>
  </section>
}

export function LearningPage() {
  const { t, i18n } = useTranslation()
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const selected = params.get("experience") ?? ""
  const requested = params.get("view")
  const activeTab: "overview" | "knowledge" | "experience" | "activity" =
    selected || requested === "experience" || requested === "patterns"
      ? "experience"
      : requested === "knowledge"
        ? "knowledge"
        : requested === "activity" || params.has("audit")
          ? "activity"
          : "overview"
  const activeView: KnowledgeView | undefined = activeTab === "experience" ? undefined : activeTab
  const [list, setList] = useState<ExperienceCase[]>()
  const [trees, setTrees] = useState<TreeListItem[]>()
  const [importOpen, setImportOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [tree, setTree] = useState("")
  const [input, setInput] = useState("")
  const [query, setQuery] = useState("")
  const [stateFilter, setStateFilter] = useState("")
  const [domainFilter, setDomainFilter] = useState("")
  const [eligibleFilter, setEligibleFilter] = useState("")
  const [detail, setDetail] = useState<ExperienceCase>()
  const [rating, setRating] = useState("")
  const [feedback, setFeedback] = useState("")
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [pending, setPending] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const scroll = useRef(0)
  const lastCard = useRef("")
  const heading = useRef<HTMLHeadingElement>(null)
  const cardRefs = useRef(new Map<string, HTMLButtonElement>())
  const overview = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (activeView) return
    let active = true
    api.listExperience(query).then(value => { if (active) setList(value) })
      .catch(() => { if (active) setError(t("errors.network")) })
    return () => { active = false }
  }, [activeView, query, refresh, t])

  useEffect(() => {
    if (!importOpen) return
    let active = true
    api.listTrees().then(value => { if (active) setTrees(value) })
      .catch(() => { if (active) setTrees([]) })
    return () => { active = false }
  }, [importOpen])

  useEffect(() => {
    if (!selected) return
    let active = true
    api.getExperience(selected).then(value => {
      if (!active) return
      setDetail(value)
      setRating(value.rating?.toString() ?? "")
      setFeedback(value.feedback ?? "")
    }).catch(() => { if (active) setError(t("errors.network")) })
    return () => { active = false }
  }, [selected, refresh, t])

  useEffect(() => {
    if (selected) {
      heading.current?.focus({ preventScroll: true })
      heading.current?.scrollIntoView?.({ block: "start" })
    } else if (lastCard.current) {
      const card = cardRefs.current.get(lastCard.current)
      if (card) card.focus({ preventScroll: true })
      else overview.current?.focus({ preventScroll: true })
      const scrolling = document.scrollingElement
      if (scrolling) scrolling.scrollTop = scroll.current
    }
    setConfirmDelete(false)
  }, [selected])

  function open(id: string) {
    lastCard.current = id
    scroll.current = document.scrollingElement?.scrollTop ?? 0
    setError("")
    setMessage("")
    setParams(next => { next.set("experience", id); return next }, { state: { fromMemoryOverview: true } })
  }

  function close(replace = false) {
    setError("")
    if (!replace && location.state?.fromMemoryOverview) navigate(-1)
    else setParams(next => { next.delete("experience"); next.set("view", "experience"); return next }, { replace: true })
  }

  async function mutate(action: () => Promise<unknown>, success?: string) {
    setPending(true)
    setError("")
    setMessage("")
    try {
      await action()
      setRefresh(value => value + 1)
      if (success) setMessage(success)
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errors.network"))
    } finally {
      setPending(false)
    }
  }

  const selectedDetail = detail?.id === selected ? detail : undefined
  const domains = [...new Set(list?.map(item => item.presentation_domain ?? item.category))].sort()
  const cards = list?.filter(item => (!stateFilter || item.outcomes.state === stateFilter) &&
    (!domainFilter || (item.presentation_domain ?? item.category) === domainFilter) && (!eligibleFilter || eligibility(item) === eligibleFilter))
  const metrics = [
    { icon: Database, label: "visible", value: list?.length },
    { icon: Check, label: "available", value: list?.filter(item => ["provisional", "validated"].includes(eligibility(item))).length },
    { icon: Archive, label: "archived", value: list?.filter(item => item.archived).length },
  ]
  const domainLabel = (value: string) => formatDomain(t, value)

  const navigateTab = (target: LearningTabTarget) => {
    const next = new URLSearchParams()
    if (target.view !== "overview") next.set("view", target.view)
    if (target.domain) next.set("domain", target.domain)
    if (target.audit) next.set("audit", target.audit)
    if (target.reused) next.set("reused", "1")
    setParams(next)
  }

  const views = ["overview", "knowledge", "experience", "activity"] as const
  const navigation = <nav className="product-navigation" aria-label={t("globalProduct.learningTitle")}>
    {views.map(view => <button key={view} type="button" aria-pressed={view === activeTab}
      onClick={() => navigateTab({ view })}>{t(`globalProduct.learningViews.${view}`)}</button>)}
  </nav>
  const header = <PageHeader
    title={t("globalProduct.learningTitle")}
    description={t("productPolish.knowledgeCenterDescription")}
    action={!selected ? (
      <div className="flex flex-wrap items-center gap-2">
        {!activeView && (
          <Button size="sm" variant="outline" onClick={() => { setTree(""); setImportOpen(true) }}>
            <Download size={15} aria-hidden="true" />
            {t("experience.import")}
          </Button>
        )}
        <Button size="sm" variant="outline" onClick={() => setSettingsOpen(true)}>
          <Settings2 size={15} aria-hidden="true" />
          {t("learningDash.settingsButton")}
        </Button>
      </div>
    ) : undefined}
  />

  return <div className="experience-memory space-y-5 cf-page cf-learning" ref={overview} tabIndex={-1}>
    {!selected ? <>
      {header}
      {navigation}
      {activeView ? (
        <div className="cf-learning-content">
          <KnowledgeIntelligence
            key={`${activeView}:${params.get("domain") ?? ""}:${params.get("reused") ?? ""}`}
            view={activeView}
            auditId={params.get("audit")}
            domain={params.get("domain")}
            reusedOnly={params.get("reused") === "1"}
            onNavigate={navigateTab}
            onOpenSettings={() => setSettingsOpen(true)}
          />
        </div>
      ) : <>
        <h2 className="text-xl font-semibold">{t("experience.title")}</h2>
        <p className="sl-gate-note flex items-start gap-2 mt-0">
          <ShieldAlert size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{t("learningDash.teamMemory.poorFilterNotice")}</span>
        </p>
        <dl className="memory-metrics" aria-label={t("learningUx.listCounts")}>{metrics.map(({ icon: Icon, label, value }) =>
          <div key={label}><Icon size={19} aria-hidden="true" /><div><dt>{t(`learningUx.list.${label}`)}</dt><dd>{value ?? "—"}</dd></div></div>)}</dl>
        <div className="memory-controls">
          <form role="search" onSubmit={event => { event.preventDefault(); setQuery(input.trim()) }}>
            <Input value={input} onChange={event => setInput(event.target.value)} aria-label={t("experience.search")}
              placeholder={t("experience.search")} maxLength={120} />
            <Button type="submit" variant="outline"><Search size={17} aria-hidden="true" />{t("experience.searchAction")}</Button>
          </form>
          <div className="memory-filters">
            <Select aria-label={t("learningUx.statusFilter")} value={stateFilter} onChange={event => setStateFilter(event.target.value)}>
              <option value="">{t("learningUx.allStatuses")}</option>{states.map(state => <option key={state} value={state}>{t(`learningUx.lifecycle.${state}`, { defaultValue: t(`experience.state.${state}`) })}</option>)}
            </Select>
            <Select aria-label={t("learningUx.domainFilter")} value={domainFilter} onChange={event => setDomainFilter(event.target.value)}>
              <option value="">{t("learningUx.allDomains")}</option>{domains.map(domain => <option key={domain} value={domain}>{domainLabel(domain)}</option>)}
            </Select>
            <Select aria-label={t("learningUx.eligibilityFilter")} value={eligibleFilter} onChange={event => setEligibleFilter(event.target.value)}>
              <option value="">{t("learningUx.allEligibility")}</option>{eligibilities.map(state => <option key={state} value={state}>{t(`learningUx.eligibility.${state}`)}</option>)}
            </Select>
          </div>
        </div>
      </>}
    </> : <div className="memory-detail-nav">
      <Button type="button" variant="outline" onClick={() => close()} disabled={pending}><ArrowLeft size={17} aria-hidden="true" />{t("learningUx.back")}</Button>
      <span>{t("experience.title")}</span>
    </div>}
    {!activeView && error && <Notice tone="error" message={error} onDismiss={() => setError("")} />}
    {!activeView && message && <p role="status" className="text-sm font-medium text-primary">{message}</p>}

    {!activeView && !selected && <>
      {!list && !error && <p role="status">{t("common.loading")}</p>}
      {cards?.length === 0 && <section className="memory-empty">
        <BrainCircuit className="mb-3 size-7 text-primary" aria-hidden="true" />
        <h2>{t(query || stateFilter || domainFilter || eligibleFilter ? "experience.noMatches" : "experience.empty")}</h2>
        {!query && !stateFilter && !domainFilter && !eligibleFilter && <p>{t("experience.emptyHelp")}</p>}
      </section>}
      {!!cards?.length && <ul className="memory-cards">
        {cards.map(item => <li key={item.id}><button ref={element => { if (element) cardRefs.current.set(item.id, element); else cardRefs.current.delete(item.id) }}
          type="button" className="memory-case" onClick={() => open(item.id)}>
          <span className="memory-case-domain"><BrainCircuit size={16} aria-hidden="true" />{domainLabel(item.presentation_domain ?? item.category)}</span>
          <strong>{item.title}</strong><span className="memory-case-summary">{item.summary}</span>
          <ExperienceStatus item={item} />
          <span className="memory-case-outcome">{item.outcomes.latest_run
            ? t("experience.runCounts", item.outcomes) : t("productPolish.untested")}</span>
          <span className="memory-case-meta">{item.agent_count != null && t("productPolish.agentCount", { count: item.agent_count })}
            {item.outcomes.mean_duration_ms != null && <> · <Clock size={12} className="inline" aria-hidden="true" /> {item.outcomes.mean_duration_ms >= 1000 ? `${(item.outcomes.mean_duration_ms / 1000).toFixed(1)}s` : `${Math.round(item.outcomes.mean_duration_ms)}ms`}</>}
            {item.outcomes.usage?.total_tokens != null && <> · <Cpu size={12} className="inline" aria-hidden="true" /> {item.outcomes.usage.total_tokens.toLocaleString(i18n.language)} tok</>}
            {item.outcomes.last_run_at && <> · {localizedDate(item.outcomes.last_run_at, i18n.language)}</>}</span>
        </button></li>)}
      </ul>}
      <LearnedTeamPatternsSection experiences={list} />
    </>}

    {!activeView && selected && <section className="memory-detail" aria-label={t("experience.caseDetails")}>
      <header><h2 ref={heading} tabIndex={-1}>{selectedDetail?.title ?? t("experience.caseDetails")}</h2>
        {selectedDetail && <><p>{selectedDetail.requirements?.objective ?? selectedDetail.summary}</p><ExperienceStatus item={selectedDetail} /></>}
      </header>
      {!selectedDetail && !error && <p role="status">{t("common.loading")}</p>}
      {selectedDetail && <>
        <p className="learning-callout"><strong>{t(selectedDetail.approved ? "productPolish.teamApproved" : "productPolish.teamPending")}</strong>{" "}{t(`learningUx.stateHelp.${selectedDetail.outcomes.state}`, { defaultValue: "" })}
          {selectedDetail.outcomes.state === "archived" && eligibility(selectedDetail) === "excluded" && <> {t("learningUx.stateHelp.quarantined")}</>}
        </p>
        <div className="memory-detail-metrics"><p>{t("experience.runCounts", selectedDetail.outcomes)} · {t("experience.revisions", { count: selectedDetail.outcomes.revisions })}</p>
          {selectedDetail.outcomes.mean_duration_ms != null && <p>{t("experience.meanDuration", { value: selectedDetail.outcomes.mean_duration_ms })}</p>}
          {selectedDetail.outcomes.usage.total_tokens != null && <p>{t("experience.tokens", { value: selectedDetail.outcomes.usage.total_tokens })}</p>}
        </div>
        {!!selectedDetail.blueprint?.objectives?.length && <section><h3>{t("learningUx.objectives")}</h3>
          <ul className="learning-reasons">{selectedDetail.blueprint.objectives.map(value => <li key={value}>{value}</li>)}</ul></section>}
        {selectedDetail.blueprint && <ExperienceBlueprint key={selectedDetail.id} blueprint={selectedDetail.blueprint} />}
        {selectedDetail.provenance?.retrieval && <LearningEvidence evidence={selectedDetail.provenance} />}
        <section className="memory-reuse"><h3>{t("learningUx.reuseHistory")}</h3>
          {!!selectedDetail.reuse_history?.length ? <ul className="learning-reasons">{selectedDetail.reuse_history.map(item => <li key={item.id}>
            <Link to={`/learning?experience=${encodeURIComponent(item.id)}`} className="learning-text-link">{item.title}</Link> · <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleDateString(i18n.language)}</time>
          </li>)}</ul> : <p>{t("learningUx.reuseUnknown")}</p>}
        </section>
        <details className="memory-management"><summary>{t("learningUx.manage")}</summary>
          <form onSubmit={event => {
            event.preventDefault()
            void mutate(() => api.updateExperience(selectedDetail, { rating: rating ? Number(rating) : null, feedback }), t("experience.savedFeedback"))
          }}>
            <label htmlFor="experience-rating">{t("experience.rating")}</label>
            <Select id="experience-rating" value={rating} onChange={event => setRating(event.target.value)} disabled={pending}>
              <option value="">{t("experience.unrated")}</option>
              {[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>{value} / 5</option>)}
            </Select>
            <Textarea aria-label={t("experience.feedback")} placeholder={t("experience.feedback")} maxLength={600}
              value={feedback} onChange={event => setFeedback(event.target.value)} disabled={pending} />
            <Button type="submit" disabled={pending}>{t("experience.saveFeedback")}</Button>
          </form>
          <div className="memory-actions">
            <Button type="button" variant="outline" size="sm" disabled={pending || (selectedDetail.archived && eligibility(selectedDetail) === "excluded")}
              onClick={() => void mutate(() => api.updateExperience(selectedDetail, { archived: !selectedDetail.archived }))}>
              {t(selectedDetail.archived ? "experience.restore" : "experience.archive")}
            </Button>
            <Button type="button" variant="outline" size="sm" disabled={pending || selectedDetail.archived || eligibility(selectedDetail) === "excluded"}
              onClick={() => void mutate(() => api.reindexExperience(selectedDetail.id), t("experience.indexed"))}>{t("experience.reindex")}</Button>
            <Button type="button" variant="outline" size="sm" disabled={pending || !selectedDetail.archived}
              onClick={() => setConfirmDelete(true)}>{t("experience.delete")}</Button>
          </div>
          <p className="learning-case-meta">{t(selectedDetail.archived ? "learningUx.deleteScope" : "learningUx.archiveFirst")}</p>
          {selectedDetail.indexes?.map(index => <p key={index.digest} className="learning-case-meta break-all">{index.model} · {t("experience.dimensions", { count: index.dimensions })}</p>)}
        </details>
        <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
          <DialogContent><DialogHeader><DialogTitle>{t("experience.delete")}</DialogTitle><DialogDescription>{t("experience.confirmDelete")}</DialogDescription></DialogHeader>
            <p className="text-sm text-muted-foreground">{t("learningUx.deleteScope")}</p>
            <DialogFooter><Button variant="outline" onClick={() => setConfirmDelete(false)}>{t("architect.cancel")}</Button>
              <Button variant="destructive" disabled={pending} onClick={() => void mutate(async () => {
                await api.deleteExperience(selectedDetail.id)
                close(true)
              }, t("learningUx.deleted"))}>{t("experience.delete")}</Button></DialogFooter>
          </DialogContent>
        </Dialog>
      </>}
    </section>}

    <Dialog open={importOpen} onOpenChange={setImportOpen}>
      <DialogContent><DialogHeader><DialogTitle>{t("experience.import")}</DialogTitle><DialogDescription>{t("learningUx.importHelp")}</DialogDescription></DialogHeader>
        <form className="space-y-4" onSubmit={event => {
          event.preventDefault()
          if (tree) void mutate(async () => {
            const response = await api.importExperience(tree)
            setImportOpen(false)
            setMessage(t(response.imported ? "experience.imported" : "experience.alreadyImported"))
          })
        }}>
          <label className="block space-y-2"><span>{t("experience.pickTree")}</span>
            <Select value={tree} onChange={event => setTree(event.target.value)} disabled={pending || !trees?.length}>
              <option value="">{t(trees ? "experience.pickTree" : "common.loading")}</option>
              {trees?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </Select>
          </label>
          <p className="text-sm text-muted-foreground">{t("learningUx.importEligibility")}</p>
          <DialogFooter><Button type="button" variant="outline" onClick={() => setImportOpen(false)}>{t("architect.cancel")}</Button>
            <Button type="submit" disabled={!tree || pending}>{t("experience.import")}</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>

    <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
      <DialogContent className="sl-settings-dialog">
        <DialogHeader>
          <DialogTitle>{t("learningDash.settingsButton")}</DialogTitle>
          <DialogDescription>{t("learningDash.settingsDescription")}</DialogDescription>
        </DialogHeader>
        {settingsOpen && <ExperienceSettings />}
      </DialogContent>
    </Dialog>
  </div>
}
