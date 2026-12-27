import { ArchitectSaveDialog } from "@/components/tree/architect-save-dialog"
import { busySaveStages, destinationPath, readSaveSelection, rememberSaveSelection, saveArchitectTeam, type SaveIntent, type SaveState, type TeamDestination } from "@/lib/architect-save"
import { MotionCheck } from "@/components/motion/motion-feedback"
import { ArchitectJobWorkspace } from "@/components/tree/architect-job-workspace"
import "@/components/tree/architect-workspace.css"
import { WinterStage } from "@/components/christmas/winter-art"
import { useEffect, useRef, useState, type FormEvent, type ReactElement } from "react"
import { ArrowLeft, Check, LoaderCircle, Pencil, Sparkles } from "lucide-react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { creationBack, creationParams, creationUrl, readCreationOrigin } from "@/lib/creation-navigation"
import { useAuth } from "@/auth"
import { useChatFirstBridge } from "@/components/chat-first/context"
import {
  buildInitialToolDecisions,
  extractApprovalPayloads,
  type ProposedToolDecision,
} from "@/components/tools/proposed-tools-approval-panel"
import { LearningEvidence } from "@/components/tree/learning-evidence"
import { ArchitectProposalReview } from "@/components/tree/architect-proposal-review"
import { PageHeader } from "@/components/page-header"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import {
  api, ApiError, type ArchitectJob, type ArchitectInput, type ArchitectConfiguration, type ArchitectDesignStrategy, type AgentDraft, type ArchitectCatalog, type ArchitectToolApproval,
  type LearningReadiness, type ProvisioningSummary, type TreeDetail, type TreeValidation,
} from "@/lib/api"

const surface = "rounded-2xl border border-border bg-card p-4 shadow-soft sm:p-6"

function message(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

function TeamHierarchy({ agents }: { agents: AgentDraft[] }) {
  const { t } = useTranslation()

  function renderAgent(agent: AgentDraft): ReactElement {
    const children = agents.filter(item => item.parent_agent_id === agent.id)
    return <li key={agent.id} className="min-w-0">
      <article className="min-w-0 rounded-xl border border-border bg-background p-3">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className="rounded bg-primary/10 px-2 py-1 text-xs font-medium text-primary">{t(`architect.roles.${agent.agent_type}`)}</span>
          <strong className="break-words">{agent.name}</strong>
        </p>
        {agent.description && <p className="mt-2 whitespace-pre-line break-words text-sm text-muted-foreground">{agent.description}</p>}
        <p className="mt-2 break-words text-sm">
          {agent.model_id ? [agent.provider_reference?.name, agent.model_id].filter(Boolean).join(" · ")
            : <span className="text-warning">{t("architect.missingModel")}</span>}
        </p>
        <ul className="mt-2 flex flex-wrap gap-1" aria-label={t("architect.capabilities")}>
          {agent.capabilities.map(capability => <li key={capability} className="max-w-full break-words rounded bg-muted px-2 py-1 text-xs">{capability}</li>)}
        </ul>
        <details className="mt-2">
          <summary className="cursor-pointer text-sm font-medium text-primary">{t("architect.instructions")}</summary>
          <p className="mt-2 whitespace-pre-wrap break-words text-sm text-muted-foreground">{agent.system_instruction}</p>
        </details>
      </article>
      {children.length > 0 && <ul className="mt-2 space-y-2 border-l border-border pl-2 sm:pl-4">{children.map(renderAgent)}</ul>}
    </li>
  }

  return <ul className="space-y-2" aria-label={t("architect.hierarchy")}>
    {agents.filter(agent => agent.parent_agent_id === null).map(renderAgent)}
  </ul>
}

const diagnosticFields = ["context_window", "local_context", "model_input_limit", "model_completion_limit", "quota_token_limit",
  "local_context_ceiling", "effective_context_limit", "context_policy_source", "input_bytes",
  "estimated_input_tokens", "requested_output_tokens", "effective_output_tokens", "output_ceiling", "limiting_factor",
  "observed_input_tokens", "observed_output_tokens", "reasoning_tokens", "finish_reason", "failure_code",
  "provider_category", "provider_http_status", "provider_retryable", "provider_stop_reason", "provider_wait_reason",
  "provider_retry_after", "transport_timeout_seconds", "provider_requests", "proposal_validation", "operation",
  "provider_model", "provider_name", "advisory_bytes", "system_prompt_bytes", "compact_input_bytes_saved",
  "provider_attempt", "quota_reserved_tokens", "provider_policy_source", "provider_transport_stage"]

function GenerationBudget({ job }: { job: ArchitectJob | null }) {
  const {t, i18n} = useTranslation()
  const attempts = new Map<string, {number: number; diagnostics: NonNullable<ArchitectJob["history"][number]["diagnostics"]>}>()
  for (const item of job?.history ?? []) {
    if (!item.diagnostics || !diagnosticFields.some(key => item.diagnostics?.[key] != null)) continue
    const operation = item.diagnostics.operation ?? "design"
    const key = `${operation}:${item.attempt}:${item.diagnostics.provider_attempt ?? ""}`
    attempts.set(key, {number: item.attempt, diagnostics: {...attempts.get(key)?.diagnostics, ...item.diagnostics}})
  }
  const rows = [...attempts]
  if (!rows.length) return null
  return <details className="architect-disclosure text-sm">
    <summary className="cursor-pointer font-medium">{t("phase33.generationBudget")}</summary>
    <ol className="mt-3 space-y-3">{rows.map(([key, {number: attempt, diagnostics: d}])=><li key={key}>
      <p className="font-medium">{t("phase33.attempt", {number:attempt, stage:d.stage ? t(`phase33.stage_${d.stage}`) : t(`architectFlow.stages.${d.operation}`, {defaultValue: String(d.operation ?? "—")})})}</p>
      {d.budget_increased && <p>{t("phase33.adjusting")}</p>}
      {d.truncated && <p>{t("phase33.truncated")}</p>}
      <dl className="mt-1 grid gap-1 text-xs sm:grid-cols-2">{diagnosticFields.filter(key=>d[key]!=null).map(key=><div key={key}>
        <dt className="text-muted-foreground">{t(`architectFlow.diagnostic.${key}`, {defaultValue:t(`phase33.${key}`, {defaultValue:t(`phase34.${key}`)})})}</dt>
        <dd>{typeof d[key] === "number" ? Number(d[key]).toLocaleString(i18n.language) : String(d[key])}</dd>
      </div>)}</dl>
    </li>)}</ol>
  </details>
}

function Issues({ validation }: { validation: TreeValidation | null }) {
  const { t } = useTranslation()
  if (!validation?.errors.length) return null
  return <div role="status" className="mt-3 rounded-lg border border-warning/35 bg-warning/5 p-3 text-sm">
    <h3 className="font-semibold">{t("architect.validationIssues")}</h3>
    <ul className="mt-1 list-disc space-y-1 break-words pl-5">
      {validation.errors.map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.message}</li>)}
    </ul>
  </div>
}

export function TeamArchitectPage() {
  const { t } = useTranslation()
  const { can, user } = useAuth()
  const { openSettings } = useChatFirstBridge()
  const navigate = useNavigate()
  const [saveOpen, setSaveOpen] = useState(false)
  const [saveState, setSaveState] = useState<SaveState>()
  const [intent, setIntent] = useState<SaveIntent>("draft")
  const [destination, setDestination] = useState<TeamDestination>("teams")
  const saveTrigger = useRef<HTMLButtonElement>(null)
  const saving = useRef(false)
  const attached = useRef(true)
  useEffect(() => {
    attached.current = true
    return () => { attached.current = false }
  }, [])
  const [params, setParams] = useSearchParams()
  const draftId = params.get("draft")
  const origin = readCreationOrigin(params, draftId)
  const back = creationBack(origin, draftId ?? undefined)
  const backLink = <Button asChild size="sm" variant="ghost">
    <Link to={back.path} replace><ArrowLeft size={16} />{t(back.label)}</Link>
  </Button>
  const [catalog, setCatalog] = useState<ArchitectCatalog | null>(null)
  const [requirements, setRequirements] = useState("")
  const [model, setModel] = useState("")
  const [preferred, setPreferred] = useState("")
  const [maxAgents, setMaxAgents] = useState(6)
  const [submittedLimit, setSubmittedLimit] = useState<{ jobId: string; maxAgents: number }>()
  const [modelMode, setModelMode] = useState<ArchitectConfiguration["model_mode"]>("automatic")
  const [countMode, setCountMode] = useState<ArchitectConfiguration["count_mode"]>("automatic")
  const [strategy, setStrategy] = useState<ArchitectDesignStrategy>("automatic")
  const [teamProvider, setTeamProvider] = useState("")
  const [roleModels, setRoleModels] = useState<NonNullable<ArchitectConfiguration["role_model_ids"]>>({})
  const localArchitects = catalog?.models.filter(item => item.architect_eligible && item.local_endpoint)
  const localArchitect = localArchitects?.find(item => item.architect_status === "verified") ?? localArchitects?.[0]
  const architectModel = catalog?.models.find(item => item.id === model && item.architect_eligible) ?? (!model ? localArchitect : undefined)
  const effectiveModel = architectModel?.id ?? ""
  const teamLimit = architectModel?.team_limit ?? 12
  const localByDefault = Boolean(architectModel?.local_endpoint)
  const [learningChoice, setLearningChoice] = useState<boolean>()
  const useMemory = learningChoice ?? localByDefault
  const [retainChoice, setRetain] = useState<boolean>()
  const retain = retainChoice ?? localByDefault
  const [learningModel, setLearningModel] = useState("")
  const [research, setResearch] = useState(false)
  const learning = Boolean(useMemory || retain || research || learningModel)
  const [researchMode, setResearchMode] = useState<"standard" | "extended" | "continuous">("standard")
  const [continuousChoice, setContinuousChoice] = useState<"automatic" | "duration" | "budget" | "until">("automatic")
  const [confirmedContinuous, setConfirmedContinuous] = useState(false)
  const [researchSeconds, setResearchSeconds] = useState(180)
  const [researchQueries, setResearchQueries] = useState(12)
  const [researchDocuments, setResearchDocuments] = useState(20)
  const [researchRounds, setResearchRounds] = useState(8)
  const [learningReadiness, setLearningReadiness] = useState<LearningReadiness>()
  useEffect(() => {
    let active = true
    api.learningReadiness().then(value => { if (active) setLearningReadiness(value) }).catch(() => {})
    return () => { active = false }
  }, [])
  const [resumeFrom, setResumeFrom] = useState<string>()
  const [name, setName] = useState("")
  const [approvals, setApprovals] = useState<ArchitectToolApproval[]>([])
  const [toolCreationDecisions, setToolCreationDecisions] = useState<Record<string, ProposedToolDecision>>({})
  const [draft, setDraft] = useState<TreeDetail | null>(null)
  const [reviewed, setReviewed] = useState(false)
  const [validation, setValidation] = useState<TreeValidation | null>(null)
  const [busy, setBusy] = useState<"generate" | "save" | "approve" | "repair" | null>(null)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [reload, setReload] = useState(0)
  const jobId = params.get("job")
  const [jobSnapshot, setJob] = useState<ArchitectJob | null>(null)
  const job = jobSnapshot?.id === jobId ? jobSnapshot : null
  const signed = job?.result ?? null
  const proposalToolsKey = `${signed?.proposal.id ?? ""}:${(signed?.proposal.proposed_tools ?? []).map(item => item.proposal_tool_id).join(",")}`
  useEffect(() => {
    setToolCreationDecisions(buildInitialToolDecisions(signed?.proposal.proposed_tools))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [proposalToolsKey])
  const jobAction = useRef<{ jobId: string; pending: boolean } | null>(null)
  const submission = useRef({payload:"", key:""})
  const previousRequest = useRef<ArchitectInput | undefined>(undefined)
  const [clock, setClock] = useState(Date.now)
  const [pollRetry, setPollRetry] = useState(0)
  const activeReview = useRef(false)
  const loadedInput = useRef<string | undefined>(undefined)
  const loadedPreferences = useRef<string | undefined>(undefined)
  const reviewFeedback = useRef<HTMLDivElement>(null)
  const [waiveTools, setWaiveTools] = useState<string[]>([])
  const [waiveStreaming, setWaiveStreaming] = useState<string[]>([])

  useEffect(() => {
    if (!user?.id || jobId || draftId || loadedPreferences.current === user.id) return
    loadedPreferences.current = user.id
    try {
      const stored = sessionStorage.getItem(`studio:architect:${user.id}`)
      const input = stored ? (JSON.parse(stored) as { payload?: ArchitectInput }).payload : undefined
      if (!input?.configuration) return
      setModel(input.architect_model_id)
      setPreferred(input.preferred_model_id ?? "")
      setMaxAgents(input.max_agents ?? 6)
      setModelMode(input.configuration.model_mode)
      setCountMode(input.configuration.count_mode)
      setStrategy(input.configuration.strategy)
      setTeamProvider(input.configuration.team_provider_id ?? "")
      setRoleModels(input.configuration.role_model_ids ?? {})
    } catch { /* Stored preferences are optional. */ }
  }, [user?.id, jobId, draftId])

  useEffect(() => {
    if (!user || !jobId || job?.id !== jobId || loadedInput.current === jobId) return
    loadedInput.current = jobId
    try {
      const raw = sessionStorage.getItem(`studio:architect:${user.id}`)
      const saved = raw ? JSON.parse(raw) as {id: string; payload: ArchitectInput} : undefined
      if (saved?.id !== jobId) return
      const input = saved.payload
      previousRequest.current = input
      setRequirements(input.requirements)
      setModel(input.architect_model_id)
      setPreferred(input.preferred_model_id ?? "")
      setMaxAgents(input.max_agents ?? 6)
      setModelMode(input.configuration?.model_mode ?? "manual")
      setCountMode(input.configuration?.count_mode ?? "manual")
      setStrategy(input.configuration?.strategy ?? (input.budget === "low_cost" ? "economy" : "balanced"))
      setTeamProvider(input.configuration?.team_provider_id ?? "")
      setRoleModels(input.configuration?.role_model_ids ?? {})
      setLearningChoice(Boolean(input.learning && input.learning.use_memory !== false))
      setResearch(input.learning?.external_research ?? false)
      setResearchMode(input.learning?.research_mode ?? "standard")
      const limits = input.learning?.continuous_limits
      if (limits?.duration_seconds != null) {
        setContinuousChoice("duration")
        setResearchSeconds(limits.duration_seconds)
      } else if (limits) {
        setContinuousChoice("budget")
        if (limits.queries != null) setResearchQueries(limits.queries)
        if (limits.documents != null) setResearchDocuments(limits.documents)
        if (limits.iterations != null) setResearchRounds(limits.iterations)
      } else {
        setContinuousChoice("automatic")
      }
      setRetain(input.learning?.retain ?? false)
      setLearningModel(input.learning?.analysis_mode === "deterministic" ? "builtin" : input.learning?.model_id ?? "")
    } catch { /* A blocked browser store does not prevent generation. */ }
  }, [user, jobId, job?.id])

  useEffect(() => {
    if (!jobId || draftId) return
    let current = true
    let timer: ReturnType<typeof setTimeout>
    let tick: ReturnType<typeof setInterval>
    async function loadJob() {
      try {
        const action = jobAction.current
        const next = await api.architectJob(jobId!)
        if (!current) return
        if (next.id !== jobId || jobAction.current !== action || (action?.jobId === jobId && action.pending)) {
          timer = setTimeout(loadJob, next.refresh_ms ?? 800)
          return
        }
        setJob(next)
        setError("")
        if (next.result) {
          clearInterval(tick)
          const saved = readSaveSelection(next.result.proposal.id)
          setName(saved?.name ?? next.result.proposal.draft.name)
          setApprovals(saved?.approvals ?? [])
        } else if (next.state === "cancelled") {
          setNotice(t("architect.cancelled"))
          setParams(creationParams(origin), { replace: true })
        } else if (next.state === "blocked") {
          clearInterval(tick)
          setError(next.error || "Knowledge Sufficiency is BLOCKED.")
        } else if (next.state === "paused" || next.state === "stopped") {
          clearInterval(tick)
          setError(next.error || "")
        } else if (["failed", "timed_out", "interrupted"].includes(next.state)) {
          clearInterval(tick)
          setError(next.error || t("architect.failed"))
        } else timer = setTimeout(loadJob, next.refresh_ms ?? 800)
      } catch (caught) {
        if (current && !jobAction.current?.pending) {
          setError(message(caught, t("teamActivity.reconnecting")))
          if (!(caught instanceof ApiError) || caught.status >= 500 || caught.status === 429) {
            timer = setTimeout(loadJob, 2000)
          }
        }
      }
    }
    void loadJob()
    tick = setInterval(() => setClock(Date.now()), 1000)
    return () => { current = false; clearTimeout(timer); clearInterval(tick) }
  }, [jobId, draftId, origin, pollRetry, setParams, t])
  useEffect(() => { if (error) reviewFeedback.current?.focus() }, [error])

  useEffect(() => {
    let current = true
    setError("")
    setValidation(null)
    setReviewed(false)
    setDraft(null)
    setWaiveTools([])
    setWaiveStreaming([])
    if (draftId) {
      void api.getTree(draftId).then(tree => {
        if (!current) return
        if (!tree.version.architect_provenance) {
          setError(t("architect.notArchitectDraft"))
          return
        }
        setDraft(tree)
        if (tree.status === "draft") void api.reviewArchitectDraft(tree.id)
          .then(result => { if (current) setValidation(result) })
          .catch(caught => { if (current) setError(message(caught, t("architect.failed"))) })
      }).catch(caught => { if (current) setError(message(caught, t("architect.failed"))) })
    } else {
      setCatalog(null)
      void api.architectCatalog().then(value => { if (current) setCatalog(value) })
        .catch(caught => { if (current) setError(message(caught, t("architect.failed"))) })
    }
    return () => { current = false }
  }, [draftId, reload, t])

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (requirements.trim().length < 12 || !effectiveModel || busy || (
      learning && research && researchMode === "continuous" && continuousChoice === "until" && !confirmedContinuous
    )) return
    const continuousLimits = continuousChoice === "duration" ? { duration_seconds: researchSeconds }
      : continuousChoice === "budget" ? { queries: researchQueries, documents: researchDocuments, iterations: researchRounds }
        : undefined
    const payload: ArchitectInput = {
      requirements: requirements.trim(), architect_model_id: effectiveModel,
      preferred_model_id: modelMode === "manual" ? preferred || null : null,
      ...(countMode === "manual" ? {max_agents: maxAgents} : {}),
      budget: strategy === "economy" ? "low_cost" : "balanced",
      configuration: { model_mode: modelMode, count_mode: countMode, strategy,
        ...(teamProvider ? {team_provider_id: teamProvider} : {}),
        ...(modelMode === "manual" ? {role_model_ids: roleModels} : {}) },
      ...(learning ? { learning: { external_research: research, retain, model_id: learningModel === "builtin" ? null : learningModel || null, knowledge_mode: "akaa", ...(research ? { research_mode: researchMode } : {}),
                       ...(!useMemory ? {use_memory: false} : {}),
                       ...(learningModel === "builtin" ? {analysis_mode:"deterministic"} : {}),
                       ...(research && researchMode === "continuous" && continuousLimits ? { continuous_limits: continuousLimits } : {}) } } : {})}
    const fingerprint = JSON.stringify(payload)
    if (submission.current.payload !== fingerprint) submission.current = {payload:fingerprint, key:crypto.randomUUID()}
    setBusy("generate")
    setJob(null)
    setNotice("")
    setError("")
    setApprovals([])
    try {
      const prior = previousRequest.current
      const sameLearning = !prior || (prior.requirements === payload.requirements && prior.max_agents === payload.max_agents
        && prior.budget === payload.budget && JSON.stringify(prior.learning) === JSON.stringify(payload.learning)
        && JSON.stringify(prior.configuration) === JSON.stringify(payload.configuration))
      const next = await (resumeFrom && sameLearning ? api.submitArchitectJob(payload, submission.current.key, resumeFrom)
        : api.submitArchitectJob(payload, submission.current.key))
      previousRequest.current = payload
      setResumeFrom(undefined)
      submission.current.payload = ""
      setJob(next)
      if (user) {
        try { sessionStorage.setItem(`studio:architect:${user.id}`, JSON.stringify({id: next.id, payload})) }
        catch { /* An active page still has the original input. */ }
      }
      setSubmittedLimit(payload.max_agents == null ? undefined : { jobId: next.id, maxAgents: payload.max_agents })
      setParams(creationParams(origin, { job: next.id }), { replace: true })
    } catch (caught) {
      setError(message(caught, t("architect.failed")))
    } finally { setBusy(null) }
  }

  async function stopGeneration() {
    if (!jobId) return
    try {
      const next = await api.cancelArchitectJob(jobId)
      if (next.state === "cancelled") {
        setNotice(t("architect.cancelled"))
        setParams(creationParams(origin), { replace: true })
      } else setPollRetry(n => n + 1)
    } catch (caught) { setError(message(caught, t("architect.failed"))) }
  }

  async function updateJob(request: (id: string) => Promise<ArchitectJob>) {
    if (!jobId || busy || jobAction.current?.pending) return
    jobAction.current = { jobId, pending: true }
    setBusy("generate")
    setError("")
    try {
      const next = await request(jobId)
      if (next.id === jobId) setJob(next)
    } catch (caught) {
      setError(message(caught, t("architect.failed")))
    } finally {
      jobAction.current = { jobId, pending: false }
      setPollRetry(n => n + 1)
      setBusy(null)
    }
  }

  const resumeActiveJob = () => updateJob(id => api.resumeArchitectJob(id))
  const retryActiveStage = (stageId: string) => updateJob(id => api.retryArchitectStage(id, stageId))
  const overrideBlockedGate = (reason: string) => updateJob(id => api.resumeArchitectJob(id, {
    learning_gate_override: { approved: true, reason },
  }))
  const continueBlockedResearch = () => updateJob(id => api.resumeArchitectJob(id, { continue_research: true }))
  const pauseActiveResearch = () => updateJob(id => api.pauseArchitectJob(id))
  const stopActiveResearch = () => updateJob(id => api.stopArchitectJob(id))
  const extendActiveBudget = (opts: Parameters<typeof api.extendArchitectBudget>[1]) =>
    updateJob(id => api.extendArchitectBudget(id, { ...opts, resume_now: true }))
  const reclassifyActiveDomain = (payload: Parameters<typeof api.reclassifyArchitectDomain>[1]) =>
    updateJob(id => api.reclassifyArchitectDomain(id, payload))

  async function save() {
    if (!signed || !name.trim() || busy || saving.current) return
    saving.current = true
    const teamName = name.trim()
    const extracted = signed.proposal.proposed_tools?.length
      ? extractApprovalPayloads(signed.proposal.proposed_tools, toolCreationDecisions)
      : null
    rememberSaveSelection(signed.proposal.id, teamName, approvals)
    try {
      const outcome = await saveArchitectTeam(
        signed,
        teamName,
        approvals,
        intent,
        next => {
          if (attached.current) setSaveState(next)
        },
        saveState,
        extracted?.approved_tool_creations,
      )
      if (!attached.current) return
      setSaveState(outcome)
      if (!outcome.tree || (outcome.stage !== "ready" && (outcome.stage !== "draft" || intent !== "draft"))) return
      const provSummary = (outcome.tree.version.architect_provenance as { provisioning_summary?: ProvisioningSummary } | null | undefined)?.provisioning_summary
      if (provSummary && provSummary.needs_setup_tool_ids.length > 0) {
        setSaveOpen(false)
        setNotice(t("proposedTools.needsSetupBanner", { count: provSummary.needs_setup_tool_ids.length }))
        return
      }
      setSaveOpen(false)
      navigate(destinationPath(destination, outcome.tree.id), { replace: true, state: { teamSaved: { name: outcome.tree.name, status: outcome.stage, id: outcome.tree.id } } })
    } finally {
      saving.current = false
    }
  }

  async function approve() {
    if (!draft || !reviewed || !validation?.valid || busy || activeReview.current) return
    activeReview.current = true
    setBusy("approve")
    setError("")
    try {
      const result = await api.approveArchitectDraft(draft)
      setValidation(result)
      setReviewed(false)
      if (result.valid) {
        const confirmed = await api.getTree(draft.id)
        setDraft(confirmed)
        if (confirmed.status === "ready" && confirmed.version.status === "ready") {
          setNotice(t("architect.readyNotice"))
        } else {
          setError(t("teamSave.stage.uncertain"))
        }
      } else {
        setError(t("architect.approvalBlocked"))
      }
    } catch (caught) {
      reportReviewError(caught)
    } finally {
      activeReview.current = false
      setBusy(null)
    }
  }

  function reportReviewError(caught: unknown) {
    const status = caught instanceof ApiError ? caught.status : 0
    const hint = status === 403 ? "permissionHint" : status === 409 ? "conflictHint"
      : status === 400 || status === 422 ? "validationHint" : "retryHint"
    setReviewed(false)
    setError(`${message(caught, t("architect.failed"))} ${t(`architect.${hint}`)}`)
  }

  async function repair() {
    if (!draft || busy || activeReview.current) return
    activeReview.current = true
    setBusy("repair")
    setError("")
    setNotice("")
    try {
      await api.repairArchitectDraft(draft, { waive_tool_requirements: waiveTools, waive_streaming_requirements: waiveStreaming })
      setReload(value => value + 1)
      setNotice(t("architect.repairSaved"))
    } catch (caught) {
      reportReviewError(caught)
    } finally {
      activeReview.current = false
      setBusy(null)
    }
  }

  function toggle(item: ArchitectToolApproval, checked: boolean) {
    setApprovals(previous => checked ? [...previous, item] : previous.filter(value =>
      value.agent_id !== item.agent_id || value.tool_id !== item.tool_id))
  }

  const eligible = [...(catalog?.models.filter(item => item.architect_eligible) ?? [])].sort((a, b) => {
    const aVerified = a.architect_status === "verified" ? 0 : 1
    const bVerified = b.architect_status === "verified" ? 0 : 1
    return aVerified - bVerified
  })
  const teamModels = (catalog?.models ?? []).filter(item => item.roles.length > 0
    && item.provider_connection_id === (teamProvider || architectModel?.provider_connection_id))
  const providerOptions = [...new Map((catalog?.models ?? []).filter(item => item.roles.length > 0).map(item => [item.provider_connection_id,item])).values()]
  const learners = catalog?.models.filter(item => item.learning_eligible ?? item.architect_eligible) ?? []
  const proposal = signed?.proposal
  const savePending = Boolean(saveState && busySaveStages.has(saveState.stage))

  async function proceedWithoutExternalKnowledge() {
    if (!effectiveModel || requirements.trim().length < 12 || busy) return
    setLearningChoice(false)
    setResearch(false)
    setRetain(false)
    setLearningModel("")
    setBusy("generate")
    setError("")
    setNotice("")
    try {
      const payload: ArchitectInput = {
        requirements: requirements.trim(),
        architect_model_id: effectiveModel,
        preferred_model_id: modelMode === "manual" ? preferred || null : null,
        ...(countMode === "manual" ? { max_agents: maxAgents } : {}),
        budget: strategy === "economy" ? "low_cost" : "balanced",
        configuration: {
          model_mode: modelMode,
          count_mode: countMode,
          strategy,
          ...(teamProvider ? { team_provider_id: teamProvider } : {}),
          ...(modelMode === "manual" ? { role_model_ids: roleModels } : {}),
        },
      }
      const next = await api.submitArchitectJob(payload, crypto.randomUUID())
      previousRequest.current = payload
      setResumeFrom(undefined)
      setJob(next)
      setParams(creationParams(origin, { job: next.id }), { replace: true })
    } catch (caught) {
      setError(message(caught, t("architect.failed")))
    } finally {
      setBusy(null)
    }
  }

  if (jobId && !draftId && !signed) {
    function edit(resume: boolean) {
      setResumeFrom(resume && job?.can_resume ? job.id : undefined)
      setError("")
      setJob(null)
      setParams(creationParams(origin), { replace: true })
    }
    return <div className="architect-workbench architect-workbench-running">
      {backLink}
      <ArchitectJobWorkspace key={jobId} job={job} clock={clock} error={error}
        actionBusy={busy !== null}
        onResumeJob={() => void resumeActiveJob()}
        onRetryStage={stageId => void retryActiveStage(stageId)}
        onContinueResearch={() => void continueBlockedResearch()}
        onPauseResearch={() => void pauseActiveResearch()}
        onStopResearch={() => void stopActiveResearch()}
        onExtendBudget={opts => void extendActiveBudget(opts)}
        onReclassifyDomain={payload => void reclassifyActiveDomain(payload)}
        onOverrideGate={reason => void overrideBlockedGate(reason)}
        onProceedWithoutKnowledge={() => void proceedWithoutExternalKnowledge()}
        onCancel={() => void stopGeneration()} onEdit={edit} onRefresh={() => setPollRetry(n => n + 1)}>
        <GenerationBudget job={job} />
      </ArchitectJobWorkspace>
    </div>
  }
  return <div className={proposal || draftId ? "orbit-architect space-y-5" : "architect-workbench architect-workbench-input"}>
    {backLink}
    {proposal && !draftId
      ? <h1 className="text-xl font-semibold">{t("architect.title")}</h1>
      : draftId ? <PageHeader title={t("architect.title")} description={t("architect.subtitle")} />
      : <header className="architect-workbench-heading"><h1>{t("architect.title")}</h1><p>{t("architect.subtitle")}</p></header>}
    {error && <div ref={reviewFeedback} role="alert" tabIndex={-1} className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
      {error} {busy === null && <button className="ml-2 underline" type="button" onClick={() => setReload(value => value + 1)}>{t("architect.reload")}</button>}
    </div>}
    {notice && <p role="status" className="motion-result flex items-center gap-2 text-sm text-primary"><MotionCheck />{notice}</p>}

    {draftId ? (
      draft ? <section className={surface} aria-labelledby="architect-draft">
        <h2 id="architect-draft" className="text-xl font-semibold">{draft.name}</h2>
        <p className="mt-1 break-words text-sm text-muted-foreground">{draft.description} · {t(`status.${draft.status}`)}</p>
        <Issues validation={validation} />
        {draft.status === "draft" && !validation && !error && <p role="status" className="mt-3 text-sm">{t("architect.checking")}</p>}
        {draft.status === "draft" && validation && !validation.valid && <div className="mt-4 space-y-3">
          <div className="flex flex-wrap gap-3">
            <Link className="text-sm underline" to={creationUrl(`/trees/${draft.id}/build`, origin)}>{t("architect.editBuilder")}</Link>
            {can("manage_providers_models") && <Link className="text-sm underline" to="/providers">{t("architect.providers")}</Link>}
            {can("manage_tools_mcp") && <Link className="text-sm underline" to="/tools">{t("architect.openTools")}</Link>}
          </div>
          {can("manage_providers_models") && <fieldset disabled={busy !== null} className="space-y-2 rounded-md border border-border p-3 text-sm">
            <legend className="px-1 font-medium">{t("architect.repairTitle")}</legend>
            <p className="mb-2 text-muted-foreground">{t("architect.repairHelp")}</p>
            {draft.version.agents.flatMap(agent => {
              const flags = draft.version.architect_provenance?.agent_requirements?.[agent.id]
              return ([[flags?.tools, "waiveTool", waiveTools, setWaiveTools],
                [flags?.streaming, "waiveStreaming", waiveStreaming, setWaiveStreaming]] as const).map(
                ([needed, key, selected, setSelected]) => needed && <label key={agent.id + key} className="flex items-start gap-2">
                  <input type="checkbox" checked={selected.includes(agent.id)} onChange={event =>
                    setSelected(event.target.checked ? [...selected, agent.id] : selected.filter(id => id !== agent.id))} />
                  <span>{t(`architect.${key}`, { name: agent.name })}
                    {key === "waiveTool" && flags?.tool_need && <small className="block">{flags.tool_need.operation}</small>}
                  </span>
                </label>)
            })}
            <Button type="button" variant="outline" disabled={busy !== null} onClick={() => void repair()}>
              {t(busy === "repair" ? "architect.repairing" : "architect.resolveBindings")}
            </Button>
          </fieldset>}
        </div>}
        <div className="my-4"><TeamHierarchy agents={draft.version.agents} /></div>
        {draft.version.tool_assignments.length > 0 && <section className="my-3">
          <h3 className="font-semibold">{t("architect.approvedTools")}</h3>
          <ul className="mt-1 list-disc pl-5 text-sm text-muted-foreground">
            {draft.version.tool_assignments.map(item => <li key={`${item.agent_config_id}-${item.tool_connection_id}`}>
              {draft.version.agents.find(agent => agent.id === item.agent_config_id)?.name} · {item.tool_reference?.name ?? item.tool_connection_id}
            </li>)}
          </ul>
        </section>}
        <div className="mt-4 flex flex-wrap items-center gap-3">
          {!(draft.status === "draft" && validation && !validation.valid) && <>
            <Button asChild variant="outline"><Link to={creationUrl(`/trees/${draft.id}/build`, origin)}><Pencil size={16} />{t("architect.editBuilder")}</Link></Button>
            <Button asChild variant="outline"><Link to={`/trees/${draft.id}/edit`}><Pencil size={16} />Edit in Wizard</Link></Button>
          </>}
          {draft.status === "ready" && <Button asChild variant="outline"><Link to={`/trees/${draft.id}`}>{t("architect.openTree")}</Link></Button>}
          {draft.status === "ready" && can("use_trees") && can("view_executions") &&
            <Button asChild><Link to={`/trees/${draft.id}/playground`}>{t("architect.playground")}</Link></Button>}
        </div>
        {draft.status === "ready" && draft.version.architect_provenance?.approved_at && (
          <p className="mt-3 text-xs text-muted-foreground">
            Approved {new Date(draft.version.architect_provenance.approved_at).toLocaleString()}
            {draft.version.architect_provenance.approved_by ? ` · By ${draft.version.architect_provenance.approved_by}` : ""}
          </p>
        )}
        {draft.status === "draft" && <div className="mt-4 flex flex-col items-start gap-3 border-t border-border pt-4">
          <label className="flex items-start gap-2 text-sm">
            <input className="mt-1 accent-[var(--primary)]" type="checkbox" checked={reviewed} disabled={busy !== null || !validation?.valid}
              onChange={event => setReviewed(event.target.checked)} />{t("architect.confirmReview")}
          </label>
          <Button type="button" disabled={!reviewed || busy !== null || !validation?.valid || !!error} onClick={() => void approve()}>
            {busy === "approve" ? <LoaderCircle size={16} className="animate-spin" /> : <Check size={16} />}
            {t(busy === "approve" ? "architect.approving" : "architect.approve")}
          </Button>
        </div>}
      </section> : !error && <p role="status">{t("common.loading")}</p>
    ) : (
      <div className={proposal ? "orbit-architect-stage" : "architect-composer-scene"} data-proposal={Boolean(proposal)}>
        {!proposal && <div className="architect-season-art"><WinterStage scene="workshop" /></div>}
        {!proposal && <form className="architect-composer studio-architect-brief" onSubmit={event => void generate(event)}>
          <div>
            <Label htmlFor="team-requirements" className="architect-brief-caption">{t("architect.requirements")}</Label>
            <Textarea id="team-requirements" className="architect-brief-input mt-2 resize-y" required minLength={12} maxLength={100000}
              value={requirements} placeholder={t("architect.placeholder")} disabled={busy !== null}
              onChange={event => setRequirements(event.target.value)} />
            {requirements.length > 0 && (
              <p className="mt-1 text-right text-xs text-muted-foreground">
                {requirements.length.toLocaleString()} / 100,000 chars
              </p>
            )}
          </div>
          <div className="space-y-2">
            <Label htmlFor="architect-model">{t("architect.model")}</Label>
            <Select id="architect-model" required value={effectiveModel} disabled={!eligible.length || busy !== null}
              onChange={event => {
                setModel(event.target.value)
                if (!teamProvider) { setPreferred(""); setRoleModels({}) }
              }}>
              <option value="">{t("architect.selectModel")}</option>
              {eligible.map(item => <option key={item.id} value={item.id}>
                {item.provider_name} · {item.label}{item.architect_status ? ` · ${t(`architect.modelStatus.${item.architect_status}`)}` : ""}
              </option>)}
            </Select>
            {architectModel?.architect_status && architectModel.architect_status !== "verified" && (
              <p role="status" className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-100">
                {t("architect.unverifiedModelWarning")}
              </p>
            )}
            {catalog && !eligible.length && <p className="text-sm text-muted-foreground">
              {t(catalog.can_view_models ? "architect.noModel" : "architect.noModelPermission")}
              {catalog.can_view_models && <Link className="ml-1 underline" to="/providers">{t("architect.providers")}</Link>}
            </p>}
          </div>
          <div className="architect-config-columns">
            <fieldset className="architect-config-group">
              <legend>{t("architectAi.design")}</legend>
              <div className="architect-option-fields">
                <label className="space-y-1"><span>{t("architectAi.modelMode")}</span>
                  <Select value={modelMode} onChange={event => setModelMode(event.target.value as ArchitectConfiguration["model_mode"])}>
                    <option value="automatic">{t("architectAi.automatic")}</option>
                    <option value="manual">{t("architectAi.manual")}</option>
                  </Select>
                </label>
                <label className="space-y-1"><span>{t("architectAi.teamProvider")}</span>
                  <Select value={teamProvider} onChange={event => { setTeamProvider(event.target.value); setPreferred(""); setRoleModels({}) }}>
                    <option value="">{t("architectAi.sameProvider")}</option>
                    {providerOptions.map(item => <option key={item.provider_connection_id} value={item.provider_connection_id}>
                      {item.provider_name} · {item.provider_type}
                    </option>)}
                  </Select>
                </label>
                <p className="text-xs text-muted-foreground">{t("architectAi.providerHelp")}</p>
                {modelMode === "manual" && <>
                  <label className="space-y-1"><span>{t("architect.preferredModel")}</span>
                    <Select value={preferred} onChange={event => setPreferred(event.target.value)}>
                      <option value="">{t("architectAi.bestQualified")}</option>
                      {teamModels.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                    </Select>
                  </label>
                  {(["root", "manager", "specialist"] as const).map(role => <label className="space-y-1" key={role}>
                    <span>{t("architectAi.roleModel", {role: t(`architect.roles.${role}`)})}</span>
                    <Select value={roleModels[role] ?? ""} onChange={event => {
                      const {value} = event.target
                      setRoleModels(previous => {
                        const next = {...previous}
                        if (value) next[role] = value
                        else delete next[role]
                        return next
                      })
                    }}>
                      <option value="">{t("architectAi.bestQualified")}</option>
                      {teamModels.filter(item => item.roles.includes(role)).map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                    </Select>
                  </label>)}
                </>}
                <label className="space-y-1"><span>{t("architectAi.countMode")}</span>
                  <Select value={countMode} onChange={event => {
                    setCountMode(event.target.value as ArchitectConfiguration["count_mode"])
                    if (event.target.value === "manual") setMaxAgents(value => Math.min(value, teamLimit))
                  }}>
                    <option value="automatic">{t("architectAi.automatic")}</option>
                    <option value="manual">{t("architectAi.manual")}</option>
                  </Select>
                </label>
                {countMode === "manual" && <label className="space-y-1"><span>{t("architect.maxAgents")}</span>
                  <Input type="number" min={3} max={teamLimit} required value={maxAgents}
                    onChange={event => setMaxAgents(Number(event.target.value))} />
                </label>}
                <p className="text-xs text-muted-foreground">{t(countMode === "manual" ? "architectAi.manualSize" : "architectAi.autoSize")}</p>
                <label className="space-y-1"><span>{t("architectAi.strategy")}</span>
                  <Select value={strategy} onChange={event => setStrategy(event.target.value as ArchitectDesignStrategy)}>
                    {(["automatic", "economy", "balanced", "quality"] as const).map(item => (
                      <option key={item} value={item}>{t(`architectAi.strategies.${item}`)}</option>
                    ))}
                  </Select>
                </label>
              </div>
            </fieldset>
            <fieldset className="architect-config-group">
              <legend>{t("architectAi.learningResearch")}</legend>
              <div className="architect-option-fields">
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={useMemory}
                  onChange={event => setLearningChoice(event.target.checked)} />{t("experience.useMemory")}</label>
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={retain}
                  onChange={event => setRetain(event.target.checked)} />{t("experience.retain")}</label>
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={research}
                  onChange={event => setResearch(event.target.checked)} />{t("experience.allowSearch")}</label>
                <p className="text-xs text-muted-foreground">{t("architectAi.searchHelp")}</p>
                <label className="space-y-1"><span>{t("architect.researchMode.label")}</span>
                  <Select value={researchMode} disabled={!research} onChange={event => setResearchMode(event.target.value as typeof researchMode)}>
                    <option value="standard">{t("architect.researchMode.standard")}</option>
                    <option value="extended">{t("architect.researchMode.extended")}</option>
                    <option value="continuous">{t("architect.researchMode.continuous")}</option>
                  </Select>
                </label>
                <p className="text-xs text-muted-foreground">{t(research ? `architectAi.researchModes.${researchMode}` : "architectAi.webOff")}</p>
                {research && researchMode === "continuous" && <fieldset className="space-y-3 rounded-lg border border-border p-3">
                  <legend className="px-1 text-sm font-medium">{t("continuousResearch.strategy")}</legend>
                  <Select aria-label={t("continuousResearch.strategy")} value={continuousChoice} onChange={event => {
                    setContinuousChoice(event.target.value as typeof continuousChoice)
                    setConfirmedContinuous(false)
                  }}>
                    {(["automatic", "duration", "budget", "until"] as const).map(value =>
                      <option value={value} key={value}>{t(`continuousResearch.${value}`)}</option>)}
                  </Select>
                  <p className="text-sm text-muted-foreground">{t("continuousResearch.limitHelp")}</p>
                  {continuousChoice === "duration" && <label className="block text-sm">{t("continuousResearch.seconds")}
                    <Input type="number" min={3} max={600} required value={researchSeconds} onChange={event => setResearchSeconds(event.target.valueAsNumber)} />
                  </label>}
                  {continuousChoice === "budget" && <div className="grid gap-2 sm:grid-cols-3">
                    {([
                      ["rounds", researchRounds, setResearchRounds, 30],
                      ["queries", researchQueries, setResearchQueries, 40],
                      ["documents", researchDocuments, setResearchDocuments, 60],
                    ] as const).map(([key, value, update, max]) => <label className="text-sm" key={key}>{t(`continuousResearch.${key}`)}
                      <Input type="number" min={1} max={max} required value={value} onChange={event => update(event.target.valueAsNumber)} />
                    </label>)}
                  </div>}
                  {continuousChoice === "until" && <label className="flex items-start gap-2 text-sm">
                    <input className="mt-1" type="checkbox" required checked={confirmedContinuous} onChange={event => setConfirmedContinuous(event.target.checked)} />
                    {t("continuousResearch.confirm")}
                  </label>}
                </fieldset>}
                {learningReadiness && <p className="text-xs text-muted-foreground">
                  {t(!learningReadiness.research_enabled ? "experience.research.admin_disabled"
                    : `experience.readiness.${learningReadiness.search}`)}
                </p>}
                <div className="space-y-1"><Label htmlFor="learning-model">{t("experience.learningModel")}</Label>
                  <Select id="learning-model" value={learningModel} onChange={event => setLearningModel(event.target.value)}>
                    <option value="">{t("architectAi.automaticAnalysis")}</option>
                    <option value="builtin">{t("experience.deterministic")}</option>
                    {learners.map(item => <option key={item.id} value={item.id}>{item.provider_name} · {item.label}</option>)}
                  </Select><p className="text-xs text-muted-foreground">{t("architectAi.analysisHelp")}</p></div>
              </div>
            </fieldset>
          </div>
          {resumeFrom && <p className="text-sm text-muted-foreground">{t("experience.resumeHint")} <button
            className="text-primary underline" type="button" onClick={() => setResumeFrom(undefined)}>{t("experience.newRequest")}</button></p>}
          <div className="architect-composer-actions">
            <p className="text-xs text-muted-foreground">{t("architect.dataNotice")}</p>
            <Button type="submit" disabled={!effectiveModel || requirements.trim().length < 12 || busy !== null}>
              {busy === "generate" ? <LoaderCircle size={16} className="animate-spin" /> : <Sparkles size={16} />}
              {t(busy === "generate" ? "architect.generating" : "architect.generate")}
            </Button>

          </div>
        </form>}

        {proposal && (() => {
          const savedProvSummary = (saveState?.tree?.version?.architect_provenance as { provisioning_summary?: ProvisioningSummary } | null | undefined)?.provisioning_summary ?? null
          const activeValidation = saveState?.validation ?? proposal.validation
          const extractedCreations = proposal.proposed_tools?.length
            ? extractApprovalPayloads(proposal.proposed_tools, toolCreationDecisions).approved_tool_creations
            : []
          const nonToolErrors = (activeValidation?.errors ?? []).filter(err => err.code !== "architect_tool_approval_required")
          const canResolveToolsOnSave = !activeValidation?.valid && nonToolErrors.length === 0 && extractedCreations.length > 0
          return <>
            {savedProvSummary && savedProvSummary.needs_setup_tool_ids.length > 0 && (
              <div role="status" className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3.5 py-2.5 text-sm">
                <span>{t("proposedTools.needsSetupBanner", { count: savedProvSummary.needs_setup_tool_ids.length })}</span>
                <div className="flex items-center gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => openSettings("tools")}>
                    {t("proposedTools.openToolsSettings")}
                  </Button>
                  {saveState?.tree && (
                    <Button type="button" size="sm" onClick={() => navigate(destinationPath(destination, saveState.tree!.id), { replace: true })}>
                      {t("teamLifecycle.teamDetails")}
                    </Button>
                  )}
                </div>
              </div>
            )}
            <ArchitectProposalReview key={proposal.id} proposal={proposal} approvals={approvals} job={job}
              name={name} busy={busy !== null || savePending} saved={Boolean(saveState?.tree)} saveStage={saveOpen ? saveState?.stage : undefined} saveTrigger={saveTrigger} maxAgents={submittedLimit?.jobId === jobId ? submittedLimit?.maxAgents : undefined}
              toolCreationDecisions={toolCreationDecisions}
              onToolCreationDecisionChange={(id, patch) => setToolCreationDecisions(prev => ({
                ...prev,
                [id]: { ...(prev[id] ?? { enabled: true, secret_id: null }), ...patch },
              }))}
              provisioningSummary={savedProvSummary}
              onNameChange={setName} onToolChange={toggle} onSave={chosen => {
                setIntent(chosen ?? "draft")
                setDestination("teams")
                setSaveOpen(true)
              }}
              onEdit={() => { setIntent("draft"); setDestination("builder"); setSaveOpen(true) }}
              onRegenerate={() => { setSaveState(undefined); setIntent("draft"); setDestination("teams"); setJob(null); setParams(creationParams(origin), { replace: true }) }}
              validation={activeValidation} issues={<Issues validation={activeValidation} />}
              learning={proposal.learning && <LearningEvidence evidence={proposal.learning} assumptions={proposal.assumptions} />} diagnostics={<GenerationBudget job={job} />} />
            <ArchitectSaveDialog open={saveOpen} name={name} intent={intent} destination={destination}
              state={saveState} canApprove={Boolean((activeValidation?.valid || canResolveToolsOnSave)
                && proposal.draft_status !== "draft_with_unresolved_gaps" && !proposal.learning_gate_override?.approved)}
              canChat={can("use_trees")} canPlayground={can("view_executions") && can("use_trees")}
              trigger={saveTrigger} onOpenChange={setSaveOpen} onDestination={setDestination} onIntent={choice => {
                setIntent(choice)
                if (choice === "draft" && (destination === "chat" || destination === "playground")) setDestination("teams")
              }} onConfirm={() => void save()} />
          </>
        })()}
      </div>
    )}
  </div>
}
