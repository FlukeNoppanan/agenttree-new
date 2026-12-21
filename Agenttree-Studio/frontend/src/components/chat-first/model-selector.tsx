import { Check, ChevronDown, Cpu, RefreshCw, Sparkles, Star } from "lucide-react"
import { useEffect, useId, useRef, useState } from "react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import type { TopBarModelControl } from "./context"

export function TopBarModelSelector({ control }: { control: TopBarModelControl }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuId = useId()

  const {
    models,
    value,
    busy,
    error,
    localOnly,
    canConfigureProviders,
    onSelect,
    onSaveDefault,
    onRetry,
  } = control

  const available = models?.models ?? []
  const selectedModel = available.find(model => model.id === value)
  const isUnavailable = Boolean(value && models && !selectedModel)
  const isDefault = Boolean(models && value === (models.default_model_id ?? ""))
  const noModels = Boolean(models && available.length === 0)

  const triggerLabel = !models && !error
    ? t("common.loading")
    : noModels
      ? t("chatFirst.noModelConnected")
      : isUnavailable
        ? t("assistantChat.unavailable")
        : selectedModel
          ? selectedModel.label
          : t("assistantChat.auto")

  useEffect(() => {
    if (!open) return
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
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

  function choose(modelId: string) {
    onSelect(modelId)
    setOpen(false)
    triggerRef.current?.focus()
  }

  return (
    <div ref={rootRef} className="cf-model-selector" data-open={open}>
      <button
        ref={triggerRef}
        type="button"
        className="cf-model-pill"
        aria-label={t("assistantChat.model")}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={busy}
        data-empty={noModels}
        onClick={() => setOpen(current => !current)}
      >
        {selectedModel ? <Cpu size={14} aria-hidden="true" /> : <Sparkles size={14} aria-hidden="true" />}
        <span className="cf-model-pill-label">{triggerLabel}</span>
        {selectedModel && (
          <span className="cf-model-badge" data-scope={selectedModel.local ? "local" : "external"}>
            {t(selectedModel.local ? "assistantChat.local" : "assistantChat.external")}
          </span>
        )}
        <ChevronDown size={14} className="cf-model-chevron" aria-hidden="true" />
      </button>

      {open && (
        <div id={menuId} className="cf-model-popover" role="listbox" aria-label={t("assistantChat.model")}>
          {error && (
            <div className="cf-model-status" role="alert">
              <span>{t("assistantChat.modelError")}</span>
              <button type="button" className="cf-model-inline-btn" onClick={onRetry}>
                <RefreshCw size={13} aria-hidden="true" />
                {t("workspace.retry")}
              </button>
            </div>
          )}

          {noModels ? (
            <div className="cf-model-empty">
              <p>{t("assistantChat.errors.ASSISTANT_PROVIDER_REQUIRED")}</p>
              <div className="cf-model-empty-actions">
                {canConfigureProviders && (
                  <Link className="cf-model-link" to="/providers" onClick={() => setOpen(false)}>
                    {t("assistantChat.configure")}
                  </Link>
                )}
                <button type="button" className="cf-model-inline-btn" onClick={onRetry}>
                  {t("workspace.retry")}
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="cf-model-options">
                <button
                  type="button"
                  role="option"
                  aria-selected={value === ""}
                  className="cf-model-option"
                  disabled={busy}
                  onClick={() => choose("")}
                >
                  <span className="cf-model-option-main">
                    <span className="cf-model-option-name">{t("assistantChat.auto")}</span>
                    {models && !models.default_model_id && (
                      <span className="cf-model-default-tag">{t("chatFirst.defaultTag")}</span>
                    )}
                  </span>
                  {value === "" && <Check size={15} className="cf-model-check" aria-hidden="true" />}
                </button>

                {available.map(model => {
                  const disabled = busy || Boolean(localOnly && !model.local)
                  const selected = value === model.id
                  const isSavedDefault = models?.default_model_id === model.id
                  return (
                    <button
                      key={model.id}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className="cf-model-option"
                      disabled={disabled}
                      onClick={() => choose(model.id)}
                    >
                      <span className="cf-model-option-main">
                        <span className="cf-model-option-name">{model.label}</span>
                        <span className="cf-model-meta">
                          <span className="cf-model-badge" data-scope={model.local ? "local" : "external"}>
                            {t(model.local ? "assistantChat.local" : "assistantChat.external")}
                          </span>
                          {isSavedDefault && (
                            <span className="cf-model-default-tag">{t("chatFirst.defaultTag")}</span>
                          )}
                        </span>
                      </span>
                      {selected && <Check size={15} className="cf-model-check" aria-hidden="true" />}
                    </button>
                  )
                })}
              </div>

              {localOnly && <p className="cf-model-hint">{t("assistantChat.localOnly")}</p>}

              {models && (
                <div className="cf-model-footer">
                  <button
                    type="button"
                    className="cf-model-default-btn"
                    disabled={busy || isDefault}
                    onClick={() => {
                      onSaveDefault()
                      setOpen(false)
                    }}
                  >
                    <Star size={14} aria-hidden="true" />
                    {isDefault ? t("chatFirst.isDefaultModel") : t("assistantChat.useDefault")}
                  </button>
                  {canConfigureProviders && (
                    <Link className="cf-model-manage-link" to="/providers" onClick={() => setOpen(false)}>
                      {t("chatFirst.manageProviders")}
                    </Link>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
