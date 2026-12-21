import { Check, ChevronDown, ChevronRight, Cpu, Layers, Server } from "lucide-react"
import { useEffect, useId, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import type { ProviderConnection } from "@/lib/api"

export interface PolicyScopeOption {
  id: string
  name: string
}

interface ProviderScopeGroup {
  id: string
  scopeId: string
  name: string
  providerType?: string
  typeLabel?: string
  familyScope?: PolicyScopeOption
  chatModels: Array<{ id: string; modelId: string }>
  embeddingModels: Array<{ id: string; modelId: string }>
}

const PROVIDER_TYPE_LABELS: Record<string, string> = {
  ollama: "Ollama",
  gemini: "Gemini",
  cerebras: "Cerebras",
  openai: "OpenAI",
  anthropic: "Anthropic",
  groq: "Groq",
  openrouter: "OpenRouter",
  openai_compatible: "OpenAI Compatible",
  deepseek: "DeepSeek",
  mistral: "Mistral",
  xai: "xAI",
  together: "Together",
  fireworks: "Fireworks",
}

const EMBEDDING_MODEL_RE = /(?:^|[-_/:.])(embed|embedding|bge|e5|nomic-embed|mxbai-embed|snowflake-arctic-embed|text-embedding)/i

function formatProviderType(value?: string): string | undefined {
  if (!value) return undefined
  return PROVIDER_TYPE_LABELS[value] ?? value.replaceAll("_", " ").replace(/\b\w/g, ch => ch.toUpperCase())
}

function isEmbeddingModel(modelId: string): boolean {
  return EMBEDDING_MODEL_RE.test(modelId)
}

export function PolicyScopePicker({
  value,
  scopes,
  providers,
  disabled,
  label,
  onChange,
}: {
  value: string
  scopes: PolicyScopeOption[]
  providers?: ProviderConnection[]
  disabled?: boolean
  label: string
  onChange: (nextScope: string) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [activeProviderId, setActiveProviderId] = useState<string | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const labelId = useId()
  const menuId = useId()

  const { systemOption, providerGroups, quotaOptions, fallbackOption } = useMemo(() => {
    const providerById = new Map<string, ProviderConnection>()
    for (const item of providers ?? []) providerById.set(item.id, item)

    const familyByType = new Map<string, PolicyScopeOption>()
    for (const item of scopes) {
      if (item.id.startsWith("family/")) familyByType.set(item.id.slice("family/".length), item)
    }

    const system = scopes.find(item => item.id === "system") ?? { id: "system", name: "System" }
    const quotas = scopes.filter(item => item.id.startsWith("quota/"))
    const modelScopes = scopes.filter(item => item.id.startsWith("model/"))
    const providerScopes = scopes.filter(item => item.id.startsWith("provider/"))

    const groups: ProviderScopeGroup[] = providerScopes.map(item => {
      const rawId = item.id.slice("provider/".length)
      const conn = providerById.get(rawId)
      const providerType = conn?.provider_type
      const prefix = `${item.name} · `
      const chatModels: Array<{ id: string; modelId: string }> = []
      const embeddingModels: Array<{ id: string; modelId: string }> = []
      for (const model of modelScopes) {
        if (!model.name.startsWith(prefix)) continue
        const modelId = model.name.slice(prefix.length)
        if (isEmbeddingModel(modelId)) embeddingModels.push({ id: model.id, modelId })
        else chatModels.push({ id: model.id, modelId })
      }
      return {
        id: rawId,
        scopeId: item.id,
        name: item.name,
        providerType,
        typeLabel: formatProviderType(providerType),
        familyScope: providerType ? familyByType.get(providerType) : undefined,
        chatModels,
        embeddingModels,
      }
    })

    const knownIds = new Set<string>([system.id, ...quotas.map(item => item.id)])
    for (const group of groups) {
      knownIds.add(group.scopeId)
      if (group.familyScope) knownIds.add(group.familyScope.id)
      for (const m of group.chatModels) knownIds.add(m.id)
      for (const m of group.embeddingModels) knownIds.add(m.id)
    }
    const fallback = !knownIds.has(value)
      ? scopes.find(item => item.id === value) ?? (value ? { id: value, name: value } : undefined)
      : undefined

    return {
      systemOption: system,
      providerGroups: groups,
      quotaOptions: quotas,
      fallbackOption: fallback,
    }
  }, [scopes, providers, value])

  const selectedProviderGroup = useMemo(() => {
    for (const group of providerGroups) {
      if (
        group.scopeId === value ||
        group.familyScope?.id === value ||
        group.chatModels.some(m => m.id === value) ||
        group.embeddingModels.some(m => m.id === value)
      ) {
        return group
      }
    }
    return undefined
  }, [providerGroups, value])

  const activeGroup = useMemo(() => {
    if (!providerGroups.length) return undefined
    if (activeProviderId) {
      const found = providerGroups.find(group => group.id === activeProviderId)
      if (found) return found
    }
    return selectedProviderGroup ?? providerGroups[0]
  }, [providerGroups, activeProviderId, selectedProviderGroup])

  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener("pointerdown", onPointerDown)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("pointerdown", onPointerDown)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [open])

  function choose(nextScope: string) {
    setOpen(false)
    if (nextScope !== value) onChange(nextScope)
    triggerRef.current?.focus()
  }

  const triggerDisplay = useMemo(() => {
    if (value === "system") {
      return { primary: systemOption.name, secondary: t("chatFirst.policyScope.systemBadge") }
    }
    if (selectedProviderGroup) {
      const providerLabel = selectedProviderGroup.typeLabel
        ? `${selectedProviderGroup.typeLabel} (${selectedProviderGroup.name})`
        : selectedProviderGroup.name
      if (value === selectedProviderGroup.scopeId) {
        return { primary: providerLabel, secondary: t("chatFirst.policyScope.allProviderShort") }
      }
      if (selectedProviderGroup.familyScope?.id === value) {
        return {
          primary: selectedProviderGroup.typeLabel ?? selectedProviderGroup.familyScope.name,
          secondary: t("chatFirst.policyScope.familyShort"),
        }
      }
      const model =
        selectedProviderGroup.chatModels.find(m => m.id === value) ??
        selectedProviderGroup.embeddingModels.find(m => m.id === value)
      if (model) {
        return { primary: `${providerLabel} › ${model.modelId}`, secondary: undefined }
      }
    }
    const quota = quotaOptions.find(item => item.id === value)
    if (quota) return { primary: quota.name, secondary: undefined }
    if (fallbackOption) {
      const labelText = fallbackOption.id.startsWith("family/")
        ? t("providerProgress.family", { name: formatProviderType(fallbackOption.name) ?? fallbackOption.name })
        : fallbackOption.name
      return { primary: labelText, secondary: undefined }
    }
    return { primary: value, secondary: undefined }
  }, [value, systemOption, selectedProviderGroup, quotaOptions, fallbackOption, t])

  return (
    <div ref={rootRef} className="cf-scope-picker" data-open={open ? "true" : "false"}>
      <span id={labelId} className="cf-scope-label">{label}</span>
      <button
        ref={triggerRef}
        type="button"
        className="cf-scope-trigger"
        disabled={disabled}
        aria-labelledby={labelId}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => {
          if (disabled) return
          setOpen(prev => {
            const next = !prev
            if (next) setActiveProviderId(selectedProviderGroup?.id ?? providerGroups[0]?.id ?? null)
            return next
          })
        }}
      >
        <span className="cf-scope-trigger-text">
          <strong className="truncate">{triggerDisplay.primary}</strong>
          {triggerDisplay.secondary && <span className="cf-scope-badge">{triggerDisplay.secondary}</span>}
        </span>
        <ChevronDown size={15} className="cf-scope-chevron" aria-hidden="true" />
      </button>

      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={label}
          className="cf-scope-popover"
          data-has-submenu={activeGroup ? "true" : "false"}
        >
          <div className="cf-scope-primary">
            <button
              type="button"
              role="menuitemradio"
              aria-checked={value === "system"}
              className="cf-scope-item"
              data-selected={value === "system" ? "true" : "false"}
              onMouseEnter={() => setActiveProviderId(null)}
              onClick={() => choose("system")}
            >
              <Server size={14} aria-hidden="true" />
              <span className="cf-scope-item-copy">
                <strong>{systemOption.name}</strong>
                <small>{t("chatFirst.policyScope.systemHelp")}</small>
              </span>
              {value === "system" && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
            </button>

            <div className="cf-scope-section-title">{t("chatFirst.policyScope.connectedProviders")}</div>

            {providerGroups.length > 0 ? (
              providerGroups.map(group => {
                const isGroupSelected = selectedProviderGroup?.id === group.id
                const isActive = activeGroup?.id === group.id
                return (
                  <button
                    key={group.id}
                    type="button"
                    role="menuitem"
                    aria-haspopup="menu"
                    aria-expanded={isActive}
                    className="cf-scope-item cf-scope-provider-row"
                    data-active={isActive ? "true" : "false"}
                    data-selected={isGroupSelected ? "true" : "false"}
                    onMouseEnter={() => setActiveProviderId(group.id)}
                    onFocus={() => setActiveProviderId(group.id)}
                    onClick={() => setActiveProviderId(group.id)}
                  >
                    <Layers size={14} aria-hidden="true" />
                    <span className="cf-scope-item-copy">
                      <span className="cf-scope-provider-line">
                        <strong className="truncate">{group.name}</strong>
                        {group.typeLabel && <span className="cf-scope-type-pill">{group.typeLabel}</span>}
                      </span>
                      <small>
                        {t("chatFirst.policyScope.modelCount", { count: group.chatModels.length + group.embeddingModels.length })}
                      </small>
                    </span>
                    {isGroupSelected && <Check size={13} className="cf-scope-check" aria-hidden="true" />}
                    <ChevronRight size={14} className="cf-scope-arrow" aria-hidden="true" />
                  </button>
                )
              })
            ) : (
              <p className="cf-scope-empty">{t("chatFirst.policyScope.noProviders")}</p>
            )}

            {quotaOptions.length > 0 && (
              <>
                <div className="cf-scope-section-title">{t("chatFirst.policyScope.quotaGroups")}</div>
                {quotaOptions.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    role="menuitemradio"
                    aria-checked={value === item.id}
                    className="cf-scope-item"
                    data-selected={value === item.id ? "true" : "false"}
                    onMouseEnter={() => setActiveProviderId(null)}
                    onClick={() => choose(item.id)}
                  >
                    <span className="cf-scope-item-copy"><strong>{item.name}</strong></span>
                    {value === item.id && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
                  </button>
                ))}
              </>
            )}

            {fallbackOption && (
              <>
                <div className="cf-scope-section-title">{t("chatFirst.policyScope.currentScope")}</div>
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={value === fallbackOption.id}
                  className="cf-scope-item"
                  data-selected="true"
                  onClick={() => choose(fallbackOption.id)}
                >
                  <span className="cf-scope-item-copy">
                    <strong>
                      {fallbackOption.id.startsWith("family/")
                        ? t("providerProgress.family", { name: formatProviderType(fallbackOption.name) ?? fallbackOption.name })
                        : fallbackOption.name}
                    </strong>
                  </span>
                  <Check size={14} className="cf-scope-check" aria-hidden="true" />
                </button>
              </>
            )}
          </div>

          {activeGroup && (
            <div className="cf-scope-submenu" role="menu" aria-label={activeGroup.name}>
              <div className="cf-scope-submenu-head">
                <strong className="truncate">{activeGroup.name}</strong>
                {activeGroup.typeLabel && <span className="cf-scope-type-pill">{activeGroup.typeLabel}</span>}
              </div>

              <button
                type="button"
                role="menuitemradio"
                aria-checked={value === activeGroup.scopeId}
                className="cf-scope-item cf-scope-all-item"
                data-selected={value === activeGroup.scopeId ? "true" : "false"}
                onClick={() => choose(activeGroup.scopeId)}
              >
                <span className="cf-scope-item-copy">
                  <strong>{t("chatFirst.policyScope.allInProvider", { name: activeGroup.name })}</strong>
                  <small>{t("chatFirst.policyScope.allInProviderHelp")}</small>
                </span>
                {value === activeGroup.scopeId && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
              </button>

              {activeGroup.familyScope && (
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={value === activeGroup.familyScope.id}
                  className="cf-scope-item"
                  data-selected={value === activeGroup.familyScope.id ? "true" : "false"}
                  onClick={() => choose(activeGroup.familyScope!.id)}
                >
                  <span className="cf-scope-item-copy">
                    <strong>{t("chatFirst.policyScope.allInFamily", { type: activeGroup.typeLabel ?? activeGroup.familyScope.name })}</strong>
                  </span>
                  {value === activeGroup.familyScope.id && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
                </button>
              )}

              <div className="cf-scope-submenu-scroll">
                {activeGroup.chatModels.length > 0 && (
                  <>
                    <div className="cf-scope-section-title">{t("chatFirst.policyScope.models")}</div>
                    {activeGroup.chatModels.map(model => (
                      <button
                        key={model.id}
                        type="button"
                        role="menuitemradio"
                        aria-checked={value === model.id}
                        className="cf-scope-item cf-scope-model-item"
                        data-selected={value === model.id ? "true" : "false"}
                        onClick={() => choose(model.id)}
                      >
                        <Cpu size={13} aria-hidden="true" />
                        <span className="truncate">{model.modelId}</span>
                        {value === model.id && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
                      </button>
                    ))}
                  </>
                )}

                {activeGroup.embeddingModels.length > 0 && (
                  <>
                    <div className="cf-scope-section-title">{t("chatFirst.policyScope.embeddingModels")}</div>
                    {activeGroup.embeddingModels.map(model => (
                      <button
                        key={model.id}
                        type="button"
                        role="menuitemradio"
                        aria-checked={value === model.id}
                        className="cf-scope-item cf-scope-model-item"
                        data-selected={value === model.id ? "true" : "false"}
                        onClick={() => choose(model.id)}
                      >
                        <Cpu size={13} aria-hidden="true" />
                        <span className="truncate">{model.modelId}</span>
                        {value === model.id && <Check size={14} className="cf-scope-check" aria-hidden="true" />}
                      </button>
                    ))}
                  </>
                )}

                {activeGroup.chatModels.length === 0 && activeGroup.embeddingModels.length === 0 && (
                  <p className="cf-scope-empty">{t("chatFirst.policyScope.noModels")}</p>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
