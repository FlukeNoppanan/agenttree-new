import { useTranslation } from "react-i18next"
import type { ReactNode } from "react"
import type { LiveEvent } from "@/lib/api"
import { operationInfo } from "@/lib/playground-execution"

const stages: Record<string, string> = {
  root_planning: "root_planning_tokens", decomposition: "manager_planning_tokens",
  manager_review: "manager_review_tokens", final_review: "final_review_tokens", specialist: "specialist_tokens",
}

export function configurationIssue(code: unknown) {
  if (code === "DEEP_HIERARCHY_REQUIRED") return "hierarchy"
  if (code === "MODEL_NOT_QUALIFIED" || code === "MODEL_ROLE_NOT_QUALIFIED" || code === "MODEL_NOT_AVAILABLE" || code === "PROVIDER_MODEL_NOT_FOUND") return "qualification"
  if (code === "PROVIDER_NOT_CONFIGURED" || code === "PROVIDER_NOT_FOUND" || code === "PROVIDER_UNAVAILABLE" || code === "PROVIDER_CONFIGURATION_ERROR" || code === "PROVIDER_AUTH_ERROR") return "provider"
}

export function ExecutionDiagnostic({ events = [], admin, configurationCode, fallback = null }: {
  events?: LiveEvent[]; admin?: boolean; configurationCode?: string; fallback?: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const ordered = [...events].sort((a, b) => b.sequence - a.sequence)
  const failure = ordered.find(event => event.type === "execution.failed")
  if (!failure && !configurationCode) return fallback
  const terminal = failure ? operationInfo(failure) : {}
  const recent = failure && ordered.find(event => event.sequence < failure.sequence &&
    ["provider.token_budget.rejected", "provider.token_budget.planned", "provider.request.failed", "provider.request.completed"].includes(event.type))
  const rejection = recent?.type === "provider.token_budget.rejected" &&
    (!terminal.stop_reason || terminal.stop_reason === "token_budget") ? recent : undefined
  const data = { ...(recent?.type === "provider.request.failed" ? operationInfo(recent) : {}),
    ...terminal, ...(rejection ? operationInfo(rejection) : {}) }
  const reason = rejection ? "token_budget" : terminal.stop_reason
  const category = data.category
  const code = configurationCode ?? data.code ?? data.error_code ?? failure?.payload.error_code
  const operation = typeof data.operation === "string" ? data.operation : ""
  const rateSignal = data.rate_limit && typeof data.rate_limit === "object" ? data.rate_limit as { quota_exhausted?: boolean } : undefined
  const context = reason === "token_budget" && data.limiting_factor !== "quota"
  const boundary = data.limiting_factor
  const scope = typeof data.settings_scope === "string" ? data.settings_scope : "system"
  let diagnosis = ""
  let control: string | undefined
  let providers = false
  let targetScope = "system"

  if (context || code === "CONTEXT_BUDGET_EXCEEDED") {
    diagnosis = "context"
    targetScope = scope
    if (data.context_policy_source === "unknown_model_fallback") control = "unknown_context_tokens"
    else if (boundary === "administrator_context") control = data.settings_control === "unknown_context_tokens" ? "unknown_context_tokens" : "context_ceiling_tokens"
    else if (boundary === "model_completion") diagnosis = "output"
    else if (boundary === "operation_output") { diagnosis = "output"; control = stages[operation] }
    else diagnosis = "actualContext"
  } else if (category === "authorization" || code === "PROVIDER_ACCOUNT_RESTRICTION") {
    diagnosis = "accountRestriction"
    providers = true
  } else if (category === "quota_exhausted" || rateSignal?.quota_exhausted || code === "PROVIDER_TOKEN_QUOTA" || reason === "estimate_exceeds_limit" || reason === "token_budget") {
    diagnosis = "quota"
  } else if (category === "rate_limit" || rateSignal || code === "PROVIDER_RATE_LIMIT") {
    diagnosis = "temporaryRateLimit"
  } else if (reason === "queue_budget" || reason === "queue_full") {
    diagnosis = "queue"
    control = reason === "queue_full" ? "run_queue" : "queue_seconds"
  } else if (reason === "deadline" || code === "RUN_TIMEOUT") {
    diagnosis = "deadline"
    if (category !== "timeout") control = "run_seconds"
  } else if (category === "timeout" || code === "PROVIDER_TIMEOUT") {
    diagnosis = "timeout"
    if (data.provider === "ollama") control = "local_seconds"
    else if (["openai", "groq", "gemini", "openrouter", "cerebras"].includes(String(data.provider))) control = "transport_seconds"
  } else if (reason === "retry_budget") {
    diagnosis = "retry"
    control = "provider_retries"
  } else if (category === "authentication" || code === "PROVIDER_AUTH_ERROR" || code === "PROVIDER_MODEL_NOT_FOUND") {
    diagnosis = "provider"; providers = true
  } else {
    diagnosis = configurationIssue(code) ?? ""
    providers = diagnosis === "provider" || diagnosis === "qualification"
  }
  if (!diagnosis) return fallback

  const format = new Intl.NumberFormat(i18n.language)
  const overflowTokens = typeof data.overflow_tokens === "number"
    ? data.overflow_tokens
    : typeof data.required_total_tokens === "number" && typeof data.effective_context_limit === "number"
      ? Math.max(0, data.required_total_tokens - data.effective_context_limit)
      : undefined
  const chunkCreated = events.filter(e => e.type === "context.chunk.created")
  const chunkDone = events.filter(e => e.type === "context.chunk.completed")
  const chunkFailed = events.filter(e => e.type === "context.chunk.failed")
  const aggregated = events.some(e => e.type === "context.aggregation.completed")
  const facts = [
    ["limit", data.effective_context_limit], ["estimated", data.estimated_input_tokens],
    ["requested", data.requested_output_tokens], ["required", data.required_total_tokens],
    ["overflow", overflowTokens && overflowTokens > 0 ? overflowTokens : undefined],
    ["source", typeof data.context_policy_source === "string" ? t(`phase61.contextSource.${data.context_policy_source}`, { defaultValue: data.context_policy_source }) : undefined],
    ["method", data.estimate_method === "utf8_bytes_with_framing" ? t("phase61.estimateMethod") : typeof data.estimate_method === "string" ? data.estimate_method : undefined],
    ["compacted", context ? t(data.context_compacted ? "phase61.yes" : "phase61.no") : undefined],
  ] as const
  const subject = [rejection?.agent_name || recent?.agent_name || failure?.agent_name, data.model, operation && t(`phase61.operations.${operation}`, { defaultValue: operation })]
    .filter(value => typeof value === "string" && value)
  const href = control ? `/settings?${new URLSearchParams({ scope: targetScope, control })}#policy-${control}` : providers ? "/providers" : ""
  return <section className="my-2 rounded-md border border-border p-3 text-sm" role="status">
    <p className="font-medium">{t(`phase61.diagnosis.${diagnosis}`)}</p>
    {subject.length > 0 && <p className="mt-1 break-words text-muted-foreground">{subject.join(" · ")}</p>}
    {context && <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
      {facts.map(([label, value]) => (typeof value === "number" || typeof value === "string") &&
        <div key={label}><dt className="inline text-muted-foreground">{label === "overflow" ? "Overflow" : t(`phase61.fact.${label}`)} · </dt>
          <dd className="inline">{typeof value === "number" ? format.format(value) : value}</dd></div>)}
    </dl>}
    {chunkCreated.length > 0 && <p className="mt-2 text-xs text-muted-foreground">
      Auto-chunking: {chunkCreated.length} batch(es) · succeeded {chunkDone.length} · failed {chunkFailed.length} · {aggregated ? "aggregation completed" : "processing"}
    </p>}
    <p className="mt-2 text-xs text-muted-foreground">{t(`phase61.action.${diagnosis}`)}</p>
    {href && (admin ? <a className="mt-2 inline-block font-medium text-primary underline" href={href}>{t(context ? "phase61.contextSettings" : providers ? "phase61.providerSettings" : "phase61.runtimeSettings")}</a>
      : <p className="mt-2 text-xs text-muted-foreground">{t("phase61.adminRequired")}</p>)}
  </section>
}
