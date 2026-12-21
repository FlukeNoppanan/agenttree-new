import { TechnologyArt } from "@/components/technology/technology-art"
import { MotionCheck } from "@/components/motion/motion-feedback"
import { OverflowActions } from "@/components/overflow-actions"
import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import { api, type PolicyView, type ProviderConnection } from "@/lib/api"
import { ModelPresetSummary } from "@/components/model-compatibility"
import { PolicyScopePicker } from "@/components/policy-scope-picker"

const switches = new Set(["adaptive_architect", "staged_architect", "qualification_onboard", "qualification_auto_resume", "failover_independent_quota"])
const optionalLimits = new Set(["provider_rpm", "provider_rph", "provider_rpd", "provider_tpm", "provider_tph", "provider_tpd", "uncached_tpm", "uncached_tpd", "provider_interval_ms", "burst_capacity", "quota_group"])
const tokenQuotas = new Set(["provider_rpm", "provider_rph", "provider_rpd", "provider_tpm", "provider_tph", "provider_tpd", "uncached_tpm", "uncached_tpd"])

export function RuntimeSettings({ targetScope = "system", targetControl = "" }: { targetScope?: string; targetControl?: string }) {
  const {t,i18n} = useTranslation()
  const thai = i18n.language.startsWith("th")
  const [scope, setScope] = useState(targetScope)
  const [scopes, setScopes] = useState<Array<{id:string; name:string}>>([])
  const [providers, setProviders] = useState<ProviderConnection[]>([])
  const [section, setSection] = useState("architect")
  const [search, setSearch] = useState("")
  const [view, setView] = useState<PolicyView | null>(null)
  const [preview, setPreview] = useState<PolicyView | null>(null)
  const [values, setValues] = useState<Record<string,number>>({})
  const [error,setError] = useState("")
  const [busy,setBusy] = useState(false)
  const [saved,setSaved] = useState(false)
  const [reload,setReload] = useState(0)
  useEffect(() => {
    let current = true
    setView(null); setPreview(null); setError(""); setSaved(false)
    Promise.all([
      api.readPolicy(scope),
      api.policyScopes(),
      api.listProviders().catch(() => [] as ProviderConnection[]),
    ]).then(([data, options, connected]) => {
      if (current) {
        setView(data)
        setValues(data.overrides)
        setScopes(options)
        setProviders(connected)
        setSection(data.controls[targetControl]?.section ?? Object.values(data.controls)[0]?.section ?? "architect")
      }
    }).catch(e => { if (current) setError(String(e.message)) })
    return () => { current = false }
  }, [scope,reload,targetControl])
  useEffect(() => {
    if (view?.controls[targetControl] && scope === targetScope) {
      const control = document.getElementById(`policy-${targetControl}`)
      control?.scrollIntoView?.({ block: "center" })
      control?.focus({ preventScroll: true })
    }
  }, [view, scope, targetControl, targetScope])
  const controls = Object.entries(view?.controls ?? {})
  const categories = [...new Set(controls.map(([, control]) => control.section))]
  const term = search.trim().toLocaleLowerCase()
  const visibleControls = controls.filter(([key, control]) => term
    ? [key, control.en, control.th, control.help_en, control.help_th].some(value => value.toLocaleLowerCase().includes(term))
    : control.section === section)

  const effectiveView = preview ?? view
  const dirty = !!view && controls.some(([k]) => values[k] !== view.overrides[k])
  function edit(next: Record<string, number>) {
    setValues(next); setSaved(false); setPreview(null)
  }
  function inherit(keys: string[]) {
    const next = {...values}
    keys.forEach(k => delete next[k])
    edit(next)
  }
  async function showPreview() {
    if (!view || busy) return
    setBusy(true); setError("")
    try { setPreview(await api.previewPolicy(scope, view.revision, values)) }
    catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  async function save() {
    if (!view || busy || !window.confirm(t("policy.confirm"))) return
    setBusy(true); setError("")
    try { const data = await api.savePolicy(scope,view.revision,values); setView(data); edit(data.overrides); setSaved(true) }
    catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  return <section className="studio-policy orbit-policy space-y-4" aria-labelledby="runtime-settings">
    <h2 id="runtime-settings" className="text-lg font-semibold">{t("policy.title")}</h2>
    <p className="text-sm text-muted-foreground">{t("policy.applies")}</p>
    {error && <div role="alert">{error} <Button variant="outline" onClick={()=>setReload(n=>n+1)}>{t("architect.reload")}</Button></div>}
    {view && <><div className="studio-policy-filters">
      <PolicyScopePicker
        label={t("policy.scope")}
        value={scope}
        scopes={scopes}
        providers={providers}
        disabled={busy}
        onChange={nextScope => {
          if (!dirty || window.confirm(t("policy.discard"))) setScope(nextScope)
        }}
      />
      <label>{t("phase4.searchSettings")}<Input type="search" value={search} placeholder={t("phase4.searchSettings")} onChange={event => setSearch(event.target.value)} /></label></div>
      <div className="orbit-policy-workspace">
        <aside aria-label={t("phase41.policyCategories")} className="orbit-policy-categories tech-section"><TechnologyArt kind="circuit" location="settings-category" className="tech-corner" />
          <h3>{t("phase41.policyCategories")}</h3>
          {categories.map(id => <button type="button" key={id} aria-pressed={!term && section === id} onClick={() => {setSearch("");setSection(id)}}>
            {t(`policy.${id}`, {defaultValue:t(`phase33.${id}`)})}
          </button>)}
        </aside>
        <div className="orbit-policy-content">
      {effectiveView?.model_metadata && <ModelPresetSummary preset={effectiveView.model_metadata} />}
      {!!effectiveView?.context_ceiling && <p className="text-xs text-muted-foreground">{t("phase34.contextCeiling", {tokens:effectiveView.context_ceiling.toLocaleString(i18n.language)})}</p>}
      <form onSubmit={e=>{e.preventDefault(); void save()}}><fieldset disabled={busy} className="space-y-4">
      {!visibleControls.length && <p role="status" className="px-1 py-3 text-sm text-muted-foreground">{t("phase4.noSettings")}</p>}
      {visibleControls.map(([key,c])=>{
        const shown = preview?.controls[key] ?? c
        const current = values[key] ?? shown.value
        const choices = key === "profile_mode" ? ["recommended", "automatic", "custom"] : key === "failover_mode" ? ["off", "balanced", "quality", "availability", "cost"] : switches.has(key) ? ["off", "on"] : null
        const account = key.startsWith("account_")
        const optional = account || key === "context_ceiling_tokens" || optionalLimits.has(key)
        const zero = t(account ? "phase34.unknownUpstream" : key === "context_ceiling_tokens" ? "phase33.automatic" : tokenQuotas.has(key) && !(key in values) ? "phase34.inheritQuota" : "phase33.noLocalLimit")
        const format = (n:number) => choices ? t(`phase33.${choices[n]}`) : n===0 && optional ? zero : n
        const source = scopes.find(s=>s.id===shown.source)?.name ?? t(`phase33.${shown.source}`, {defaultValue:t("policy.default")})
        return <div key={key} className="studio-setting-row">
        <div>
        <label htmlFor={`policy-${key}`} className="font-medium">{thai?c.th:c.en}</label>
        <p className="my-1 text-sm text-muted-foreground">{thai?c.help_th:c.help_en}</p>
        </div>
        <div className="studio-setting-input">{choices ? <Select id={`policy-${key}`} aria-describedby={`detail-${key}`} className="w-auto"
          value={current} onChange={e=>edit({...values,[key]:Number(e.target.value)})}>
          {choices.map((choice,index)=><option value={index} key={choice}>{t(`phase33.${choice}`)}</option>)}
        </Select> : <><Input id={`policy-${key}`} aria-describedby={`detail-${key}`}
          type="number" required={key in values && !optional} min={c.low} max={c.high} step={1} className="w-40"
          placeholder={optional ? zero : undefined}
          value={Number.isNaN(values[key]) || current===0 && optional ? "" : current}
          onChange={e=>edit({...values,[key]:optional && e.target.value==="" ? 0 : e.target.valueAsNumber})}/><span>{c.unit}</span></>}
          <Button type="button" size="sm" variant="ghost" disabled={!(key in values)} onClick={()=>inherit([key])}>{t("policy.inherit")}</Button></div>
        <details className="studio-setting-detail" open={preview ? true : undefined}>
        <summary>{t("phase4.settingDetails")}</summary>
        <small id={`detail-${key}`} className="break-words text-muted-foreground">{t("policy.detail",{value:format(shown.value),source,default:format(c.default),low:c.low,high:c.high})}</small>
        <p className="text-xs text-muted-foreground">{t(c.restart_required ? "providerProgress.restart" : "providerProgress.snapshot")}</p>
        {c.layered_limit && <p className="text-xs text-muted-foreground">{t("providerProgress.layers")}</p>}
        {!!shown.quota_ceilings?.length && <ul className="text-xs text-muted-foreground">
          {shown.quota_ceilings.map(limit => <li key={limit.scope}>{t("providerProgress.ceiling", {
            scope: limit.scope === "aggregate" ? t("providerProgress.aggregate") : scopes.find(item => item.id === limit.scope)?.name ?? limit.scope,
            value: limit.value, unit: c.unit,
          })}</li>)}
        </ul>}
        </details>
      </div>})}
      <div className="studio-policy-actions refined-policy-actions tech-section" data-dirty={dirty}><TechnologyArt kind="signal" location="settings-actions" className="tech-corner" /><Button type="submit" disabled={!dirty}>{t("policy.save")}</Button>
        <Button type="button" variant="outline" disabled={!dirty} onClick={()=>void showPreview()}>{t("phase33.preview")}</Button>
        <OverflowActions label={t("refinement.policyChangeActions")}>
        <Button type="button" variant="ghost" disabled={!dirty} onClick={()=>edit(view.overrides)}>{t("policy.cancel")}</Button>
        <Button type="button" variant="ghost" onClick={()=>inherit(controls.filter(([,c])=>c.section===section).map(([k])=>k))}>{t("policy.reset")}</Button>
        {view.controls.profile_mode && <Button type="button" variant="ghost" onClick={()=>edit({ ...Object.fromEntries(Object.entries(values).filter(([key])=>key.startsWith("account_"))), profile_mode:0})}>{t("phase33.restore")}</Button>}
        </OverflowActions>
        <span role="status" className="text-sm">{saved && !dirty && !preview && <MotionCheck />}{preview?t("phase33.previewActive"):dirty?t("policy.unsaved"):saved?t("policy.saved"):""}</span></div>
      </fieldset></form></div></div></>}
  </section>
}
