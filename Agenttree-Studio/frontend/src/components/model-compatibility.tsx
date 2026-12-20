import { TechnologyArt } from "@/components/technology/technology-art"
import { CircleCheck, CircleX, Clock3, TriangleAlert } from "lucide-react"
import { useTranslation } from "react-i18next"
import { useState } from "react"
import { Link } from "react-router-dom"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { isSelectableModel, modelCompatibilityKey, qualificationEvidence, qualificationAttempt, supportsAgentRole } from "@/lib/provider-models"
import type { ModelPreset, ProviderModel } from "@/lib/api"

export function ModelPresetSummary({ preset }: { preset: ModelPreset }) {
  const { t, i18n } = useTranslation()
  const format = (value?: number) => value?.toLocaleString(i18n.language) ?? t("phase33.unknown")
  return <details className="motion-expand mt-2 text-xs">
    <summary className="cursor-pointer text-primary">{t("phase33.modelPreset")}</summary>
    <dl className="mt-2 grid gap-2 sm:grid-cols-2">
      <div><dt>{t("phase33.context_window")}</dt><dd>{format(preset.effective.context)}{preset.effective_sources?.context && ` · ${t(`phase34.metadata_${preset.effective_sources.context}`)}`}</dd></div>
      {preset.effective.input_limit && <div><dt>{t("phase33.model_input_limit")}</dt><dd>{format(preset.effective.input_limit)}</dd></div>}
      <div><dt>{t("phase33.model_completion_limit")}</dt><dd>{format(preset.effective.completion)}</dd></div>
      <div><dt>{t("phase33.localPolicy")}</dt><dd>{t("phase33.localLimits", {rpm: preset.recommended.provider_rpm || t("phase33.noLocalLimit"), concurrency:preset.recommended.provider_concurrency})}</dd></div>
      <div><dt>{t("phase33.accountQuota")}</dt><dd>{preset.account_quota ? t("phase34.metadata_administrator_account") : t("phase34.unknownUpstream")}</dd></div>
    </dl>
    {!!preset.bundled?.published_tiers.length && <p className="mt-2">{t("phase33.publishedTier")}{" · "}{preset.bundled.published_tiers.map(([tier, , unit, value])=>`${tier} ${format(value)} ${unit.toUpperCase()}`).join(" · ")}</p>}
    {!!preset.bundled?.context_by_tier?.length && <p className="mt-2">{t("phase33.context_window")}{" · "}{preset.bundled.context_by_tier.map(([tier,value])=>`${tier} ${value}`).join(" · ")}</p>}
    {preset.bundled && <p className="mt-2"><a className="underline" href={preset.bundled.source} target="_blank" rel="noreferrer">{t("phase33.officialSource")}</a>{" · "}{preset.verified_at}{preset.bundled.lifecycle === "deprecated" && ` · ${t("phase33.deprecated")}`}</p>}
    {preset.discovered_at && <p className="mt-1">{t("phase33.discoveredAt", {date:new Date(preset.discovered_at).toLocaleDateString(i18n.language)})}</p>}
    {(preset.bundled_stale || preset.discovery_stale) && <p className="mt-1 text-warning">{t("phase33.stale")}</p>}
  </details>
}

export function ModelCatalog({ models, disabled, showPolicy, onVerify }: { models: ProviderModel[]; disabled?: boolean; showPolicy?: boolean; onVerify: (model: ProviderModel) => void }) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState("")
  const [diagnostics, setDiagnostics] = useState(false)
  const [role, setRole] = useState<"all" | "root" | "manager" | "specialist">("all")
  const term = filter.trim().toLocaleLowerCase()
  const filtered = models.filter(model => `${model.display_name ?? ""} ${model.model_id}`.toLocaleLowerCase().includes(term))
  const selectable = filtered.filter(model => isSelectableModel(model) && (role === "all" || supportsAgentRole(model, role)))
  const ready = selectable.filter(model => model.qualification_status === "qualified" && qualificationAttempt(model).status !== "pending" && (!model.availability || model.availability === "available"))
  const readySet = new Set(ready)
  const selectableSet = new Set(selectable)
  const pending = filtered.filter(model => !isSelectableModel(model) && ["unknown", "transient_error", "verifying"].includes(model.qualification_status))
  const pendingSet = new Set(pending)
  const other = filtered.filter(model => !readySet.has(model) && !pendingSet.has(model) && (!isSelectableModel(model) || selectableSet.has(model)))
  const record = (model: ProviderModel) => <ModelCompatibility key={model.id} model={model} disabled={disabled} showPolicy={showPolicy} onVerify={() => onVerify(model)} />
  return <><h3 className="font-semibold">{t("compatibility.catalog")} ({ready.length})</h3><p className="mt-1 text-xs text-muted-foreground">{t("compatibility.catalogHelp")}</p>
    <div className="orbit-model-filters"><input type="search" aria-label={t("phase41.browseModels")} placeholder={t("phase41.browseModels")} className="rounded-lg border border-input-border bg-input px-3 py-2 text-sm" value={filter} onChange={event => setFilter(event.target.value)} />
    <label className="mt-2 flex w-fit items-center gap-2 text-xs">{t("phase34.roleFilter")} <select className="rounded border border-border bg-card p-1" value={role} onChange={event=>setRole(event.target.value as typeof role)}>
      <option value="all">{t("phase34.allRoles")}</option>{(["root", "manager", "specialist"] as const).map(item=><option value={item} key={item}>{t(`liveV2.role.${item}`)}</option>)}
    </select></label></div>
    {filter && !filtered.length && <p role="status" className="mt-3 text-sm text-muted-foreground">{t("phase41.noModels")}</p>}
    <div className="orbit-model-grid mt-3">{ready.map(record)}</div>
    {role === "all" && pending.length > 0 && <details className="mt-3"><summary className="cursor-pointer text-sm text-primary">{t("qualificationFlow.pendingGroup",{count:pending.length})}</summary>{pending.map(record)}</details>}
    {other.length > 0 && <div className="mt-3"><Button variant="ghost" size="sm" aria-expanded={diagnostics} onClick={() => setDiagnostics(!diagnostics)}>{t("compatibility.otherModels", {count: other.length})}</Button>{diagnostics && <div className="divide-y divide-border">{other.map(record)}</div>}</div>}</>
}

export function ModelCompatibility({ model, disabled, showPolicy, onVerify }: { model: ProviderModel; disabled?: boolean; showPolicy?: boolean; onVerify: () => void }) {
  const { t, i18n } = useTranslation()
  const evidence = qualificationEvidence(model)
  const attempt = qualificationAttempt(model)
  const StatusIcon = model.qualification_status === "qualified" ? CircleCheck : model.qualification_status === "limited" ? TriangleAlert : ["unknown", "transient_error", "verifying"].includes(model.qualification_status) ? Clock3 : CircleX
  const delayed = Boolean(attempt.retry_at && Date.parse(attempt.retry_at) > Date.now())
  return <article className="orbit-model-record tech-section tech-interactive py-3">
    <TechnologyArt kind="layers" location="model-record" seed={model.id} className="tech-corner" />
    <div className="flex flex-wrap items-center justify-between gap-3"><div className="model-record-identity min-w-0"><p className="break-words font-medium">{model.display_name || model.model_id.replace(/^models\//, "")}</p><p className="model-record-id mt-1 break-all font-mono text-xs text-muted-foreground">{model.model_id}</p></div><div className="model-record-actions flex items-center gap-2"><Badge className="gap-1.5" variant={model.qualification_status === "qualified" ? "success" : model.qualification_status === "limited" ? "warning" : "secondary"}><StatusIcon className="size-3" aria-hidden="true" />{t(modelCompatibilityKey(model))}</Badge><Button size="sm" variant="outline" disabled={disabled || delayed || model.qualification_status === "verifying" || !model.is_available || !model.generation_candidate} onClick={onVerify}>{t("compatibility.verify")}</Button></div></div>
    <p className="mt-2 text-xs text-muted-foreground">{t(model.qualification_status === "qualified" ? "compatibility.readyHelp" : model.qualification_status === "limited" ? "compatibility.limitedHelp" : "compatibility.unverifiedHelp")}</p>
    {model.availability && ["open", "half_open", "degraded"].includes(model.availability) && <p className="mt-1 text-xs text-warning">{t(`phase34.availability_${model.availability}`)}</p>}
    {model.model_preset && <ModelPresetSummary preset={model.model_preset} />}
    {showPolicy && <Link className="mt-2 inline-block text-xs text-primary underline" to={{ pathname: "/settings", search: new URLSearchParams({ scope: "model/" + model.id, control: "context_ceiling_tokens" }).toString() }}>{t("chatFirst.providerModelPolicy")}</Link>}
    {attempt.status === "pending" && <p className="mt-1 text-xs text-warning">{t("qualificationFlow.pendingRecheck")}{attempt.retry_at && ` · ${t("qualificationFlow.retryAt",{time:new Date(attempt.retry_at).toLocaleString(i18n.language)})}`}</p>}
    {model.qualification_checked_at && <p className="mt-1 text-xs text-muted-foreground">{t("compatibility.checked")}: {new Date(model.qualification_checked_at).toLocaleString(i18n.language)}</p>}
    {evidence && <details className="mt-2 text-xs"><summary className="cursor-pointer text-primary">{t("compatibility.evidence")}</summary><dl className="mt-2 grid gap-1 sm:grid-cols-2">{Object.entries(evidence.checks).map(([name, check]) => <div key={name}><dt>{t(`compatibility.checks.${name}`)}</dt><dd className={check.status === "passed" ? "text-success" : "text-warning"}>{t(`compatibility.checkStatus.${check.status}`)}{check.reason_code ? ` · ${t(`compatibility.reasons.${check.reason_code}`, {defaultValue: t("compatibility.checkFailed")})}` : ""}</dd>{check.field && <p className="font-mono text-muted-foreground">{check.field}</p>}{check.diagnostics && <details className="mt-1 text-muted-foreground"><summary className="cursor-pointer">{t("compatibility.diagnostics")}</summary><p>{t("compatibility.diagnosticSummary", {count: check.diagnostics.requests.length, mode: check.diagnostics.requests.map(request => request.request_mode).join(" / "), validation: check.diagnostics.validation, repair: check.diagnostics.repair_result})}</p>{check.diagnostics.representation && <p className="font-mono">{check.diagnostics.representation}</p>}</details>}</div>)}</dl><p className="mt-2 text-muted-foreground">{t("compatibility.scope")}</p></details>}
    {model.qualification_error_code && <p className="mt-1 text-xs text-warning">{t(`compatibility.reasons.${model.qualification_error_code}`, {defaultValue: t("compatibility.checkFailed")})}</p>}
  </article>
}
