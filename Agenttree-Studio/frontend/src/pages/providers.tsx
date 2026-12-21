import { TechnologyArt } from "@/components/technology/technology-art"
import { ConnectionSignal } from "@/components/motion/creative-signals"
import { MotionCheck } from "@/components/motion/motion-feedback"
import { ModelCatalog } from "@/components/model-compatibility"
import type { TFunction } from "i18next"
import {
  ChevronDown,
  ChevronRight,
  ChevronUp,
  KeyRound,
  Pencil,
  Plus,
  RefreshCw,
  ServerCog,
  TestTube2,
  Trash2,
} from "lucide-react"
import { type FormEvent, useCallback, useEffect, useEffectEvent, useRef, useState } from "react"
import { useTranslation } from "react-i18next"

import { Link, useNavigate } from "react-router-dom"
import { useAuth } from "@/auth"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { useChatFirst } from "@/components/chat-first/experience"
import { ActivityProgress } from "@/components/activity-progress"
import { EmptyState } from "@/components/empty-state"
import { OverflowActions } from "@/components/overflow-actions"
import { Notice } from "@/components/notice"
import { PageHeader } from "@/components/page-header"
import { ResourceDependencyDialog } from "@/components/resource-dependency-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import {
  api,
  type QualificationJob,
  type ProviderConnection,
  type ProviderModel,
  type ProviderPayload,
  type ProviderStatus,
  type ProviderType,
  type Secret,
} from "@/lib/api"
import { isProviderVerificationBlocked, isUsableModel, needsQualification, qualificationAttempt, qualificationCounts } from "@/lib/provider-models"

const providerLabels: Record<ProviderType, string> = {
  openai: "OpenAI",
  gemini: "Gemini",
  groq: "Groq",
  openrouter: "OpenRouter",
  cerebras: "Cerebras",
  openai_compatible: "Custom OpenAI-compatible",
  ollama: "Ollama",
}

const activeQualification = new Set(["queued", "connecting", "discovering", "running", "waiting", "pausing", "stopping"])

function VerificationProgress({ id, activeOnly, onStop, onSettled }: {
  id: string; activeOnly?: boolean; onStop: () => void; onSettled?: () => void
}) {
  const {t} = useTranslation()
  const [job,setJob] = useState<QualificationJob|null>(null)
  const notifySettled = useEffectEvent(() => onSettled?.())
  useEffect(() => {
    let disposed = false
    let pending = false
    let wasActive = false
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      if (pending) return
      clearTimeout(timer)
      pending = true
      try {
        const value = await api.qualificationJob(id)
        if (disposed) return
        setJob(value)
        const running = !!value && activeQualification.has(value.state)
        if (wasActive && !running) notifySettled()
        wasActive = running
      } catch { /* Keep the last confirmed state and retry if a job was active. */ }
      finally {
        pending = false
        if (!disposed && (wasActive || !activeOnly)) timer = setTimeout(refresh, 2000)
      }
    }
    void refresh()
    if (activeOnly) window.addEventListener("focus", refresh)
    return () => {
      disposed = true
      clearTimeout(timer)
      window.removeEventListener("focus", refresh)
    }
  }, [id, activeOnly])
  if (!job || (activeOnly && !activeQualification.has(job.state))) return null
  const elapsed = Math.max(0, Math.floor(((job.finished ? Date.parse(job.finished) : Date.now()) - Date.parse(job.started)) / 1000))
  return <div className={activeOnly ? "cf-provider-progress" : "my-2 text-sm"}>
    <p role="status">{t("qualificationFlow.background", { state: t(`qualificationFlow.jobStates.${job.state}`),
      done: job.completed, total: job.total, elapsed })} {job.current} {job.probe && `· ${job.probe} (${job.passed.length}/6)`}</p>
    {activeOnly && (job.total > 0 ? <ActivityProgress label={t("phase34.title")} value={job.completed} total={job.total} /> : <ActivityProgress label={t("phase34.title")} />)}
    {job.state === "running" && <Button size="sm" variant="ghost" onClick={onStop}>{t("qualificationFlow.stop")}</Button>}
  </div>
}

function ProviderStatusBadge({ status }: { status: ProviderStatus }) {
  const { t } = useTranslation()
  const variant = status === "connected" ? "success" : status === "error" ? "destructive" : "secondary"
  return <Badge variant={variant}>{t(status === "disabled" ? "chatFirst.providerDisabled" : status === "not_configured" ? "status.notConfigured" : `status.${status}`)}</Badge>
}

const emptyForm: ProviderPayload = {
  name: "",
  provider_type: "openai",
  secret_id: null,
  base_url: null,
}

type PrimaryProviderPreset = "ollama" | "gemini" | "cerebras"

const PRIMARY_PRESETS: ReadonlyArray<{
  id: PrimaryProviderPreset
  label: string
  subtitleKey: string
  providerType: ProviderType
  baseUrl: string | null
  defaultSecretName: string
  namePlaceholder: string
}> = [
  {
    id: "ollama",
    label: "Ollama",
    subtitleKey: "chatFirst.presetOllamaSub",
    providerType: "ollama",
    baseUrl: "http://localhost:11434",
    defaultSecretName: "",
    namePlaceholder: "Ollama Local",
  },
  {
    id: "gemini",
    label: "Gemini",
    subtitleKey: "chatFirst.presetGeminiSub",
    providerType: "gemini",
    baseUrl: null,
    defaultSecretName: "Gemini API Key",
    namePlaceholder: "Gemini Main",
  },
  {
    id: "cerebras",
    label: "Cerebras",
    subtitleKey: "chatFirst.presetCerebrasSub",
    providerType: "cerebras",
    baseUrl: "https://api.cerebras.ai/v1",
    defaultSecretName: "Cerebras API Key",
    namePlaceholder: "Cerebras Main",
  },
]

function defaultSecretNameFor(providerType: ProviderType, preset: PrimaryProviderPreset | null): string {
  if (preset === "cerebras") return "Cerebras API Key"
  if (preset === "gemini") return "Gemini API Key"
  return `${providerLabels[providerType]} API Key`
}

type ProviderWorkflowStep = "connecting" | "connected" | "discovering" | "verifying" | "ready" | "verification_paused" | "connection_failed" | "discovery_failed"
interface ProviderWorkflow {
  step: ProviderWorkflowStep
  message?: string
  modelId?: string
  current?: number
  total?: number
  reason?: string
}

function workflowLabel(workflow: ProviderWorkflow, t: TFunction): string {
  if (workflow.step === "connecting") return t("uiCopy.connecting")
  if (workflow.step === "connected") return t("status.connected")
  if (workflow.step === "discovering") return t("uiCopy.discoveringModels")
  if (workflow.step === "verifying") return t("uiCopy.providerVerifying", { model: workflow.modelId, current: workflow.current, total: workflow.total })
  if (workflow.step === "ready") return t("status.ready")
  if (workflow.step === "verification_paused") return t("qualificationFlow.paused") + (workflow.reason ? ` · ${t(`compatibility.reasons.${workflow.reason}`, {defaultValue:t("qualificationFlow.providerInterrupted")})}` : "")
  if (workflow.step === "connection_failed") return t("uiCopy.providerConnectionFailed", { message: workflow.message ?? t("uiCopy.providerConnectionTestFailed") })
  return t("uiCopy.providerDiscoveryFailed", { message: workflow.message ?? t("uiCopy.providerModelDiscoveryFailed") })
}

export function ProvidersPage() {
  const navigate = useNavigate()
  const { can, user } = useAuth()
  const chatFirst = useChatFirst()
  const { openSettings } = useChatFirstBridge()
  const canManageSecrets = can("manage_secrets")
  const { t, i18n } = useTranslation()
  const [query, setQuery] = useState("")
  const [providers, setProviders] = useState<ProviderConnection[]>([])
  const [secrets, setSecrets] = useState<Secret[]>([])
  const [modelsByProvider, setModelsByProvider] = useState<Record<string, ProviderModel[]>>({})
  const [workflowByProvider, setWorkflowByProvider] = useState<Record<string, ProviderWorkflow>>({})
  const [expandedProviders, setExpandedProviders] = useState<Set<string>>(() => new Set())
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<string | null>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<ProviderConnection | null>(null)
  const [form, setForm] = useState<ProviderPayload>(emptyForm)
  const [selectedPreset, setSelectedPreset] = useState<PrimaryProviderPreset | null>("gemini")
  const [showMoreProviders, setShowMoreProviders] = useState(false)
  const [newKey, setNewKey] = useState<{name: string; value: string} | null>(null)
  const [notice, setNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null)
  const [deletingProvider, setDeletingProvider] = useState<ProviderConnection | null>(null)
  const editTrigger = useRef<HTMLButtonElement | null>(null)
  const activeProviderWork = useRef(new Set<string>())

  const loadPage = useCallback(async () => {
    setLoading(true)
    try {
      const [providerResult, secretResult] = await Promise.allSettled([api.listProviders(), canManageSecrets ? api.listSecrets() : Promise.resolve([])])
      if (providerResult.status === "rejected") throw providerResult.reason
      setProviders(providerResult.value)
      if (secretResult.status === "fulfilled") {
        setSecrets(secretResult.value)
      } else {
        setSecrets([])
        const message = secretResult.reason instanceof Error ? secretResult.reason.message : "Unable to load saved Secrets"
        setNotice({ tone: "error", message: `Providers loaded, but saved Secrets could not be loaded: ${message}` })
      }
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to load providers" })
    } finally {
      setLoading(false)
    }
  }, [canManageSecrets])

  useEffect(() => { void loadPage() }, [loadPage])
  const focusedProviderId = new URLSearchParams(window.location.search).get("focus")
  useEffect(() => {
    if (focusedProviderId && providers.some((item) => item.id === focusedProviderId)) {
      document.getElementById(`provider-${focusedProviderId}`)?.scrollIntoView?.({ block: "center" })
    }
  }, [focusedProviderId, providers])

  function openCreate() {
    editTrigger.current = null
    setEditing(null)
    setShowMoreProviders(false)
    if (chatFirst) {
      setSelectedPreset("gemini")
      setForm({ name: "", provider_type: "gemini", secret_id: null, base_url: null })
      setNewKey(canManageSecrets ? { name: "Gemini API Key", value: "" } : null)
    } else {
      setSelectedPreset(null)
      setForm(emptyForm)
      setNewKey(null)
    }
    setDialogOpen(true)
  }

  function openEdit(provider: ProviderConnection, trigger: HTMLButtonElement) {
    editTrigger.current = trigger
    setEditing(provider)
    setSelectedPreset(null)
    setShowMoreProviders(true)
    setNewKey(null)
    setForm({
      name: provider.name,
      provider_type: provider.provider_type,
      secret_id: provider.secret_id,
      base_url: provider.base_url,
    })
    setDialogOpen(true)
  }

  function applyPrimaryPreset(presetId: PrimaryProviderPreset) {
    const preset = PRIMARY_PRESETS.find(item => item.id === presetId)
    if (!preset) return
    setSelectedPreset(presetId)
    setShowMoreProviders(false)
    setForm(current => ({
      ...current,
      provider_type: preset.providerType,
      secret_id: preset.providerType === "ollama" ? null : current.secret_id,
      base_url: preset.baseUrl,
    }))
    if (preset.providerType === "ollama") {
      setNewKey(null)
    } else if (canManageSecrets && (newKey !== null || secrets.length === 0)) {
      setNewKey(current => ({ name: preset.defaultSecretName, value: current?.value ?? "" }))
    }
  }

  function setProviderType(providerType: ProviderType) {
    setSelectedPreset(
      providerType === "ollama"
        ? "ollama"
        : providerType === "gemini"
          ? "gemini"
          : providerType === "cerebras"
            ? "cerebras"
            : null,
    )
    if (providerType === "ollama") {
      setNewKey(null)
    } else if (chatFirst && canManageSecrets && (newKey !== null || secrets.length === 0)) {
      setNewKey(current => ({ name: defaultSecretNameFor(providerType, null), value: current?.value ?? "" }))
    } else if (!chatFirst) {
      setNewKey(null)
    }
    setForm((current) => ({
      ...current,
      provider_type: providerType,
      secret_id: providerType === "ollama" ? null : current.secret_id,
      base_url:
        providerType === "ollama"
          ? "http://localhost:11434"
          : providerType === "cerebras"
            ? "https://api.cerebras.ai/v1"
            : null,
    }))
  }

  function applyClaudeCompatible() {
    setSelectedPreset(null)
    setForm(current => ({
      ...current,
      provider_type: "openai_compatible",
      base_url: "https://api.anthropic.com/v1",
    }))
    if (chatFirst && canManageSecrets && (newKey !== null || secrets.length === 0)) {
      setNewKey(current => ({ name: "Claude API Key", value: current?.value ?? "" }))
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy("save")
    try {
      const previous = editing
      let payload = form
      if (newKey && canManageSecrets && form.provider_type !== "ollama") {
        const secretName = newKey.name.trim() || defaultSecretNameFor(form.provider_type, selectedPreset)
        const secret = await api.createSecret({ name: secretName, secret_type: "api_key", value: newKey.value.trim() })
        payload = { ...form, secret_id: secret.id }
        setSecrets(current => [...current, secret])
        setForm(payload)
        setNewKey(null)
      }
      const mustRevalidate = !previous ||
        previous.provider_type !== payload.provider_type ||
        previous.secret_id !== payload.secret_id ||
        previous.base_url !== payload.base_url
      const saved = previous
        ? await api.updateProvider(previous.id, payload)
        : await api.createProvider(payload)
      if (previous) replaceProvider(saved)
      else setProviders((current) => [saved, ...current])
      if (previous && mustRevalidate) {
        setModelsByProvider((current) => {
          const next = { ...current }
          delete next[previous.id]
          return next
        })
      }
      setDialogOpen(false)
      setEditing(null)
      setForm(emptyForm)
      if (mustRevalidate && saved.status !== "disabled") {
        await api.onboardProvider(saved.id)
        navigate(`/providers/${saved.id}/qualification`)
      } else {
        setNotice({ tone: "success", message: "Provider updated." })
      }
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to save provider" })
    } finally {
      setBusy(null)
    }
  }

  function replaceProvider(updated: ProviderConnection) {
    setProviders((current) => current.map((item) => item.id === updated.id ? updated : item))
  }

  async function toggleProvider(provider: ProviderConnection) {
    setBusy(`toggle:${provider.id}`)
    try {
      const enabled = provider.status === "disabled"
      const updated = await api.updateProvider(provider.id, { enabled })
      replaceProvider(updated)
      setWorkflowByProvider(current => {
        const next = { ...current }
        delete next[provider.id]
        return next
      })
      setNotice({ tone: "success", message: t(enabled ? "chatFirst.providerEnabled" : "chatFirst.providerDisabled") })
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("errors.network") })
    } finally {
      setBusy(null)
    }
  }

  async function refreshProvider(providerId: string) {
    try {
      const latest = await api.listProviders()
      setProviders(latest)
      return latest.find((item) => item.id === providerId)
    } catch {
      return undefined
    }
  }

  async function testConnection(provider: ProviderConnection) {
    if (activeProviderWork.current.has(provider.id)) return
    activeProviderWork.current.add(provider.id)
    setBusy(`test:${provider.id}`)
    setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connecting" } }))
    try {
      const updated = await api.testProvider(provider.id)
      replaceProvider(updated)
      setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connected" } }))
      setNotice({ tone: "success", message: `${provider.name} connected successfully.` })
    } catch (error) {
      const message = error instanceof Error ? error.message : "Connection test failed"
      await refreshProvider(provider.id)
      setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connection_failed", message } }))
      setNotice({ tone: "error", message })
    } finally {
      activeProviderWork.current.delete(provider.id)
      setBusy(null)
    }
  }

  const stoppedQualification = useRef(new Set<string>())
  function cooldownMessage(value: string | null | undefined) {
    if (!value || !(Date.parse(value) > Date.now())) return null
    return t("qualificationFlow.providerRetryAt", { time: new Date(value).toLocaleTimeString(i18n.language) })
  }
  async function stopQualification(id: string) {
    stoppedQualification.current.add(id)
    try { await api.stopProviderQualification(id) }
    catch (error) { setNotice({ tone: "error", message: error instanceof Error ? error.message : t("qualificationFlow.stopFailed") }) }
  }

  async function runDiscoveryWorkflow(provider: ProviderConnection, testFirst: boolean, resume = false) {
    if (activeProviderWork.current.has(provider.id)) return
    const cooldown = cooldownMessage(provider.qualification_retry_at)
    if (cooldown) { setNotice({ tone: "error", message: cooldown }); return }
    activeProviderWork.current.add(provider.id)
    setBusy(`${testFirst ? "onboard" : "discover"}:${provider.id}`)
    setExpandedProviders((current) => new Set(current).add(provider.id))

    if (testFirst) {
      setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connecting" } }))
      try {
        const connected = await api.testProvider(provider.id)
        replaceProvider(connected)
        setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connected" } }))
      } catch (error) {
        const message = error instanceof Error ? error.message : "Connection test failed"
        await refreshProvider(provider.id)
        setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "connection_failed", message } }))
        setNotice({ tone: "error", message })
        activeProviderWork.current.delete(provider.id)
        setBusy(null)
        return
      }
    }

    setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "discovering" } }))
    try {
      stoppedQualification.current.delete(provider.id)
      await api.startProviderQualification(provider.id)
      const catalog = resume ? null : await api.discoverModelCatalog(provider.id)
      if (catalog) replaceProvider(catalog.provider)
      let models = catalog ? catalog.models : await api.listModels(provider.id, true)
      setModelsByProvider((current) => ({ ...current, [provider.id]: models }))
      const candidates = models.filter(needsQualification)
      let verificationPaused = false
      let pauseReason: string | undefined

      for (const [index, model] of candidates.entries()) {
        if (stoppedQualification.current.has(provider.id)) { verificationPaused = true; pauseReason = "verification_stopped"; break }
        setWorkflowByProvider((current) => ({
          ...current,
          [provider.id]: {
            step: "verifying", modelId: model.model_id,
            current: index + 1, total: candidates.length,
          },
        }))
        models = models.map((item) => item.model_id === model.model_id
          ? { ...item, qualification_status: "verifying", qualification_message: "Verification in progress" }
          : item)
        setModelsByProvider((current) => ({ ...current, [provider.id]: models }))
        try {
          const result = await api.verifyProviderModel(provider.id, model.model_id, false)
          replaceProvider(result.provider)
          if (result.batch) {
            models = result.batch.models
            verificationPaused = result.batch.job.state !== "completed"
            pauseReason = result.batch.job.reason ?? result.provider.qualification_pause_code ?? undefined
            setModelsByProvider(current => ({ ...current, [provider.id]: models }))
            break
          }
          models = models.map((item) => item.model_id === result.model.model_id ? result.model : item)
          verificationPaused = !!cooldownMessage(result.provider.qualification_retry_at) || isProviderVerificationBlocked(result.model)
          pauseReason = qualificationAttempt(result.model).reason_code ?? result.provider.qualification_pause_code ?? result.model.qualification_error_code ?? undefined
        } catch {
          // A transport failure is not evidence that the model is incompatible.
          // Pause rather than sending more requests while the API is unavailable.
          verificationPaused = true
          models = models.map(item => item.model_id === model.model_id ? {
            ...model,
            qualification_status: ["qualified", "limited"].includes(model.qualification_status) ? model.qualification_status : "transient_error",
            metadata:{...model.metadata, qualification_attempt:{status:"pending",scope:"provider",reason_code:"verification_failed"}},
          } : item)
        }
        setModelsByProvider((current) => ({ ...current, [provider.id]: models }))
        if (verificationPaused) break
      }

      const counts = qualificationCounts(models)
      verificationPaused ||= counts.pending > 0 || counts.rechecks > 0
      setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: verificationPaused ? "verification_paused" : "ready", reason:pauseReason } }))
      setNotice({ tone: "success", message: t("qualificationFlow.saved", { checked:counts.checked, total:counts.total, pending:counts.pending }) })
    } catch (error) {
      const message = error instanceof Error ? error.message : "Model discovery failed"
      await refreshProvider(provider.id)
      setWorkflowByProvider((current) => ({ ...current, [provider.id]: { step: "discovery_failed", message } }))
      setNotice({ tone: "error", message })
    } finally {
      activeProviderWork.current.delete(provider.id)
      setBusy(null)
    }
  }

  async function discover(provider: ProviderConnection) {
    await runDiscoveryWorkflow(provider, false)
  }

  async function verifySingle(provider: ProviderConnection, model: ProviderModel) {
    if (activeProviderWork.current.has(provider.id)) return
    const cooldown = cooldownMessage(provider.qualification_retry_at) ?? cooldownMessage(qualificationAttempt(model).retry_at)
    if (cooldown) { setNotice({ tone: "error", message: cooldown }); return }
    activeProviderWork.current.add(provider.id)
    setBusy(`verify:${provider.id}`)
    setModelsByProvider(current => ({ ...current, [provider.id]: (current[provider.id] ?? []).map(item => item.id === model.id ? { ...item, qualification_status: "verifying" } : item) }))
    try {
      await api.startProviderQualification(provider.id)
      const result = await api.verifyProviderModel(provider.id, model.model_id)
      replaceProvider(result.provider)
      const retry = cooldownMessage(result.provider.qualification_retry_at) ?? cooldownMessage(qualificationAttempt(result.model).retry_at)
      if (retry) setNotice({ tone: "error", message: retry })
      setModelsByProvider(current => ({ ...current, [provider.id]: (current[provider.id] ?? []).map(item => item.id === model.id ? result.model : item) }))
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("compatibility.checkFailed") })
      const models = await api.listModels(provider.id, true).catch(() => null)
      if (models) setModelsByProvider(current => ({ ...current, [provider.id]: models }))
    } finally { activeProviderWork.current.delete(provider.id); setBusy(null) }
  }

  async function viewModels(provider: ProviderConnection) {
    if (expandedProviders.has(provider.id)) {
      setExpandedProviders((current) => { const next = new Set(current); next.delete(provider.id); return next })
      return
    }
    setBusy(`models:${provider.id}`)
    try {
      const models = await api.listModels(provider.id, true)
      setModelsByProvider((current) => ({ ...current, [provider.id]: models }))
      setExpandedProviders((current) => new Set(current).add(provider.id))
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to load models" })
    } finally {
      setBusy(null)
    }
  }

  const matching = providers.filter(provider =>
    `${provider.name} ${providerLabels[provider.provider_type]}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
  return (
    <div className={chatFirst ? "cf-page cf-provider-page space-y-4" : "orbit-model-library space-y-4"}>
      {chatFirst ? <header className="cf-provider-header">
        <div><h1>{t("chatFirst.providerManagement")}</h1><p>{t("providers.description")}</p></div>
        <div className="cf-provider-header-actions">
          {canManageSecrets && (
            <Button type="button" variant="outline" onClick={() => openSettings("secrets")}>
              <KeyRound className="size-4" aria-hidden="true" />{t("chatFirst.manageSecrets")}
            </Button>
          )}
          <Button onClick={openCreate}><Plus className="size-4" />{t("providers.add")}</Button>
        </div>
      </header> : <PageHeader
        title={t("phase41.providerLibrary")}
        description={t("providers.description")}
        action={<div className="cf-provider-header-actions">
          {canManageSecrets && (
            <Button asChild variant="outline">
              <Link to="/secrets"><KeyRound className="size-4" aria-hidden="true" />{t("chatFirst.manageSecrets")}</Link>
            </Button>
          )}
          <Button onClick={openCreate}><Plus className="size-4" />{t("providers.add")}</Button>
        </div>}
      />}

      {notice ? <Notice {...notice} onDismiss={() => setNotice(null)} /> : null}

      {!loading && providers.length > 0 && <div className="orbit-provider-search tech-search tech-interactive">
        <Input type="search" aria-label={t("phase41.browseProviders")} placeholder={t("phase41.browseProviders")} value={query} onChange={event => setQuery(event.target.value)} />
        {!chatFirst && <TechnologyArt kind="signal" location="provider-search" />}
      </div>}
      {loading ? (
        <div className="space-y-3 rounded-xl border border-border bg-card p-5">
          {[0, 1, 2].map((item) => <Skeleton key={item} className="h-14 w-full" />)}
        </div>
      ) : providers.length === 0 ? (
        <EmptyState
          title={t("providers.empty")}
          description={t("providers.emptyHelp")}
          icon={ServerCog}
          action={<Button onClick={openCreate}>{t("onboarding.providerAction")}</Button>}
        />
      ) : (
        <ul className="studio-provider-list orbit-provider-gallery">
              {matching.map((provider) => {
                const workflow = workflowByProvider[provider.id]
                const disabledProvider = provider.status === "disabled"
                const readyCount = chatFirst && provider.status !== "connected" ? 0 : provider.models_count
                return (
                <li key={provider.id} className="studio-provider-card" data-type={provider.provider_type}>
                <article id={`provider-${provider.id}`} className="studio-provider-body tech-section tech-interactive" data-focused={focusedProviderId === provider.id || undefined}>
                  {!chatFirst && <TechnologyArt kind="signal" location="provider-card-edge" seed={provider.provider_type} className="tech-corner" />}
                  <header className="provider-compact-heading">
                    <div className="orbit-provider-identity">
                      <span className="orbit-provider-mark" aria-hidden="true">{providerLabels[provider.provider_type][0]}</span>
                      <div className="min-w-0">
                        <h2 className={chatFirst ? "font-semibold" : "truncate font-semibold"} title={provider.name}>{provider.name}</h2>
                        <p className="text-xs text-muted-foreground">{providerLabels[provider.provider_type]}</p>
                      </div>
                    </div>
                    {!chatFirst && <Button type="button" size="sm" variant="ghost" disabled={busy !== null}
                      onClick={event => openEdit(provider, event.currentTarget)}>
                      <Pencil aria-hidden="true" className="size-4" />{t("uiCopy.edit")}
                    </Button>}
                  </header>
                  <div className="provider-compact-summary">
                    <div className="provider-compact-health">
                      <ProviderStatusBadge status={provider.status} />
                      {(chatFirst || !disabledProvider) && <span>{t("providers.modelsReady", { count: readyCount })}</span>}
                    </div>
                    {chatFirst && <VerificationProgress id={provider.id} activeOnly onStop={() => void stopQualification(provider.id)}
                      onSettled={() => {
                        void refreshProvider(provider.id)
                        if (expandedProviders.has(provider.id)) void api.listModels(provider.id, true).then(models => {
                          setModelsByProvider(current => ({ ...current, [provider.id]: models }))
                        }).catch(() => { /* Keep the last catalog on a transient refresh error. */ })
                      }} />}
                    {workflow && <p key={workflow.step} role={workflow.step.endsWith("failed") ? "alert" : "status"}
                      data-outcome={workflow.step.endsWith("failed") ? "error" : undefined} className={`motion-result motion-provider-feedback ${workflow.step.endsWith("failed") ? "text-destructive" : "text-muted-foreground"}`}>
                      {["connecting", "discovering", "verifying"].includes(workflow.step) && <ConnectionSignal small state="active" />}
                      {["connected", "ready"].includes(workflow.step) && <MotionCheck />}
                      {workflowLabel(workflow, t)}
                    </p>}
                    {provider.last_error && (provider.status === "error" || !workflowByProvider[provider.id]) && <p className="text-destructive">{provider.last_error}</p>}
                    {provider.qualification_pause_code && !workflowByProvider[provider.id] && <div>
                      <p className="text-warning">{t("qualificationFlow.paused")} · {t(`compatibility.reasons.${provider.qualification_pause_code}`, { defaultValue: t("qualificationFlow.providerInterrupted") })}</p>
                      <p className="text-muted-foreground">{t("qualificationFlow.progress", { checked: provider.checked_models_count ?? 0, total: provider.candidate_models_count ?? provider.discovered_models_count })}</p>
                    </div>}
                    {cooldownMessage(provider.qualification_retry_at) && <p className="text-warning">{cooldownMessage(provider.qualification_retry_at)}</p>}
                    <div className="provider-compact-links">
                      <details className="motion-expand provider-compact-details">
                        <summary>{t("refinement.providerDetails")}</summary>
                        <p>{t("qualificationFlow.counts", { limited: provider.limited_models_count ?? 0, unavailable: provider.unavailable_models_count, pending: provider.pending_models_count ?? provider.transient_models_count })}</p>
                        {(!provider.qualification_pause_code || workflowByProvider[provider.id]) && <p>{t("qualificationFlow.progress", { checked: provider.checked_models_count ?? 0, total: provider.candidate_models_count ?? provider.discovered_models_count })}</p>}
                        {provider.pending_rechecks_count ? <p>{t("qualificationFlow.rechecks", { count: provider.pending_rechecks_count })}</p> : null}
                        <p>{t("common.lastChecked")} · {provider.last_checked_at ? new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(new Date(provider.last_checked_at)) : t("common.never")}</p>
                      </details>
                      <Link className="provider-qualification-link" to={`/providers/${provider.id}/qualification`}>
                        {t("providers.qualificationLink")}<ChevronRight aria-hidden="true" className="size-3.5 shrink-0" />
                      </Link>
                      {chatFirst && user?.is_admin && <Link className="provider-qualification-link" to={`/settings?${new URLSearchParams({ scope: `provider/${provider.id}`, control: "provider_rpm" })}`}>
                        {t("chatFirst.providerPolicy")}<ChevronRight aria-hidden="true" className="size-3.5 shrink-0" />
                      </Link>}
                    </div>
                    {activeProviderWork.current.has(provider.id) && workflowByProvider[provider.id]?.step === "verifying" &&
                      <Button size="sm" variant="outline" className="justify-self-start" onClick={() => void stopQualification(provider.id)}>{t("qualificationFlow.stop")}</Button>}
                    {!disabledProvider && provider.qualification_pause_code &&
                      <Button size="sm" variant="outline" className="justify-self-start" disabled={busy !== null} onClick={() => void runDiscoveryWorkflow(provider, false, true)}>{t("qualificationFlow.continue")}</Button>}
                  </div>
                  <footer>
                    <div className="studio-provider-actions provider-compact-actions">
                      {chatFirst && <>
                        <Button size="sm" variant="outline" disabled={busy !== null} onClick={event => openEdit(provider, event.currentTarget)}>
                          <Pencil aria-hidden="true" className="size-4" />{t("uiCopy.edit")}
                        </Button>
                        <Button size="sm" variant="outline" disabled={busy !== null || disabledProvider} onClick={() => void testConnection(provider)}>
                          <TestTube2 aria-hidden="true" className="size-4" />{t("providers.test")}
                        </Button>
                      </>}
                      <Button size="sm" variant="outline" disabled={busy !== null || disabledProvider} onClick={() => void discover(provider)}>
                        <RefreshCw aria-hidden="true" className={busy === `discover:${provider.id}` ? "size-4 discovery-icon" : "size-4"} />{t("providers.discover")}
                      </Button>
                      <Button size="sm" variant="ghost" aria-expanded={expandedProviders.has(provider.id)} aria-controls={expandedProviders.has(provider.id) ? `models-${provider.id}` : undefined} disabled={busy !== null} onClick={() => void viewModels(provider)}>
                        {expandedProviders.has(provider.id) ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
                        {t(expandedProviders.has(provider.id) ? "providers.hideModels" : "providers.viewModels")}
                      </Button>
                      <OverflowActions>
                        {!chatFirst && <Button variant="ghost" disabled={busy !== null || disabledProvider} onClick={() => void testConnection(provider)}><TestTube2 className="size-4" />{t("providers.test")}</Button>}
                        <Button variant="ghost" disabled={busy !== null} onClick={() => void toggleProvider(provider)}>{t(disabledProvider ? "chatFirst.enableProvider" : "chatFirst.disableProvider")}</Button>
                        {!disabledProvider && !provider.qualification_pause_code && <Button variant="ghost" disabled={busy !== null} onClick={() => void runDiscoveryWorkflow(provider, false, true)}>{t("qualificationFlow.continue")}</Button>}
                        <Button variant="ghost" className="text-destructive" disabled={busy !== null} onClick={() => setDeletingProvider(provider)}><Trash2 className="size-4" />{t("uiCopy.delete")}</Button>
                      </OverflowActions>
                    </div>
                  </footer>
                </article>
                {expandedProviders.has(provider.id) ? <div id={`models-${provider.id}`} className="motion-reveal studio-provider-catalog">
                  {!chatFirst && <VerificationProgress id={provider.id} onStop={() => void stopQualification(provider.id)} />}
                  <ModelCatalog models={modelsByProvider[provider.id] ?? []} disabled={busy !== null || disabledProvider} onVerify={model => void verifySingle(provider, model)} showPolicy={chatFirst && user?.is_admin} />
                </div> : null}
                </li>
              )})}
        </ul>
      )}
      {!loading && providers.length > 0 && !matching.length && <p role="status" className="p-4 text-muted-foreground">{t("phase41.noProviders")}</p>}

      <Dialog open={dialogOpen} onOpenChange={open => { setDialogOpen(open); if (!open) setNewKey(null) }}>
        <DialogContent className={chatFirst ? "cf-provider-dialog" : "studio-provider-dialog orbit-provider-setup"} onCloseAutoFocus={event => {
          if (editTrigger.current?.isConnected && !editTrigger.current.disabled) {
            event.preventDefault()
            editTrigger.current.focus()
          }
        }}>
          <DialogHeader>
            <DialogTitle>{editing ? t("uiCopy.editProvider") : t("uiCopy.addProvider")}</DialogTitle>
            <DialogDescription>{t("uiCopy.providerCredentialHelp")}</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit}>
            <div className={chatFirst ? undefined : "orbit-setup-columns"}>
            {!chatFirst && <div className="orbit-setup-illustration"><ConnectionSignal key={form.provider_type} state={busy === "save" ? "active" : "idle"} /><strong key={form.provider_type} className="motion-reveal">{providerLabels[form.provider_type]}</strong></div>}
            <div className="space-y-4">
              <div className="space-y-2"><Label htmlFor="provider-name">{t("uiCopy.name")}</Label><Input id="provider-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={PRIMARY_PRESETS.find(item => item.id === selectedPreset)?.namePlaceholder ?? "OpenAI Main"} required autoFocus /></div>

              {chatFirst && !editing ? (
                <div className="space-y-2">
                  <Label>{t("uiCopy.providerType")}</Label>
                  <div className="cf-provider-primary-grid" role="group" aria-label={t("uiCopy.providerType")}>
                    {PRIMARY_PRESETS.map(preset => (
                      <button
                        key={preset.id}
                        type="button"
                        className="cf-provider-choice"
                        aria-pressed={selectedPreset === preset.id && !showMoreProviders}
                        onClick={() => applyPrimaryPreset(preset.id)}
                      >
                        <strong>{preset.label}</strong>
                        <span>{t(preset.subtitleKey)}</span>
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    className="cf-provider-more-toggle"
                    aria-expanded={showMoreProviders}
                    onClick={() => setShowMoreProviders(value => !value)}
                  >
                    {t(showMoreProviders ? "chatFirst.hideMoreProviders" : "chatFirst.moreProviders")}
                  </button>
                  {showMoreProviders && (
                    <div className="space-y-2">
                      <Select id="provider-type" aria-label={t("uiCopy.providerType")} value={form.provider_type} onChange={(e) => setProviderType(e.target.value as ProviderType)}>
                        <option value="openai">OpenAI</option>
                        <option value="gemini">Gemini</option>
                        <option value="groq">Groq</option>
                        <option value="openrouter">OpenRouter</option>
                        <option value="cerebras">Cerebras</option>
                        <option value="openai_compatible">Custom OpenAI-compatible</option>
                        <option value="ollama">Ollama</option>
                      </Select>
                      <button
                        type="button"
                        className="cf-provider-more-toggle"
                        onClick={applyClaudeCompatible}
                      >
                        Claude (Anthropic) · OpenAI-compatible
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <div className="space-y-2"><Label htmlFor="provider-type">{t("uiCopy.providerType")}</Label><Select id="provider-type" value={form.provider_type} onChange={(e) => setProviderType(e.target.value as ProviderType)}><option value="openai">OpenAI</option><option value="gemini">Gemini</option><option value="groq">Groq</option><option value="openrouter">OpenRouter</option><option value="cerebras">Cerebras</option><option value="openai_compatible">Custom OpenAI-compatible</option><option value="ollama">Ollama</option></Select></div>
              )}

              {form.provider_type !== "ollama" ? (
                <div className="space-y-2">
                  <Label htmlFor={newKey ? "provider-key-value" : "provider-secret"}>
                    {chatFirst && canManageSecrets ? "API Key" : "Secret"}
                  </Label>
                  {chatFirst && canManageSecrets && (
                    <div className="cf-key-mode-tabs" role="group" aria-label="API Key">
                      <button
                        type="button"
                        aria-pressed={Boolean(newKey)}
                        onClick={() => setNewKey(current => current ?? { name: defaultSecretNameFor(form.provider_type, selectedPreset), value: "" })}
                      >
                        {t("chatFirst.enterNewApiKey")}
                      </button>
                      <button
                        type="button"
                        aria-pressed={!newKey}
                        onClick={() => setNewKey(null)}
                      >
                        {t("chatFirst.selectSavedSecret")}
                      </button>
                    </div>
                  )}
                  {newKey ? (
                    <div className="space-y-2">
                      <Label htmlFor="provider-key-value">{t("chatFirst.providerKeyValue")}</Label>
                      <Input id="provider-key-value" type="password" autoComplete="off" value={newKey.value} onChange={event => setNewKey({ ...newKey, value: event.target.value })} placeholder="sk-... / AIza..." required />
                      <Label htmlFor="provider-key-name">{t("chatFirst.providerKeyName")}</Label>
                      <Input id="provider-key-name" value={newKey.name} onChange={event => setNewKey({ ...newKey, name: event.target.value })} maxLength={120} required />
                    </div>
                  ) : (
                    <>
                      <Select id="provider-secret" value={form.secret_id ?? ""} onChange={(e) => setForm({ ...form, secret_id: e.target.value || null })} required>
                        <option value="" disabled>{t("uiCopy.selectASavedSecret")}</option>
                        {secrets.map((secret) => <option key={secret.id} value={secret.id}>{secret.name} · {secret.masked_value}</option>)}
                      </Select>
                      {secrets.length === 0 ? <p className="text-xs text-warning">{canManageSecrets ? (chatFirst ? <button type="button" className="underline underline-offset-2" onClick={() => { setDialogOpen(false); openSettings("secrets") }}>{t("onboarding.saveSecret")}</button> : <Link className="underline underline-offset-2" to="/secrets">{t("onboarding.saveSecret")}</Link>) : t("uiCopy.askAnAdministratorToSaveProviderCredentialsInSecretsFirst")}</p> : null}
                    </>
                  )}
                </div>
              ) : null}

              {form.provider_type !== "gemini" ? (
                <div className="space-y-2">
                  <Label htmlFor="provider-base-url">Base URL {["ollama", "openai_compatible"].includes(form.provider_type) ? "" : t("uiCopy.optional")}</Label>
                  <Input id="provider-base-url" type="url" value={form.base_url ?? ""} onChange={(e) => setForm({ ...form, base_url: e.target.value || null })} placeholder={form.provider_type === "ollama" ? "http://localhost:11434" : "https://api.example.com/v1"} required={["ollama", "openai_compatible"].includes(form.provider_type)} />
                </div>
              ) : null}
            </div>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => { setDialogOpen(false); setNewKey(null) }}>{t("uiCopy.cancel")}</Button>
              <Button type="submit" disabled={busy !== null || (form.provider_type !== "ollama" && !(newKey ? newKey.name.trim() && newKey.value.trim() : form.secret_id))}>{busy === "save" ? t("uiCopy.saving") : editing ? t("uiCopy.saveChanges") : t("uiCopy.addProvider")}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <ResourceDependencyDialog resource={deletingProvider && { id: deletingProvider.id, name: deletingProvider.name, type: "provider" }} inspect={api.getProviderDependencies} remove={api.deleteProvider} onClose={() => setDeletingProvider(null)} onDeleted={async () => { await loadPage(); if (deletingProvider) { setExpandedProviders((current) => { const next = new Set(current); next.delete(deletingProvider.id); return next }); setModelsByProvider((current) => { const next = { ...current }; delete next[deletingProvider.id]; return next }) } setNotice({ tone: "success", message: t("resourceDeletion.deleted", { type: t("resourceDeletion.types.provider") }) }) }} />
    </div>
  )
}
