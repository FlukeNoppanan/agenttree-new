import { ConnectionSignal } from "@/components/motion/creative-signals"
import { useTranslation } from "react-i18next"
import type { LiveEvent } from "@/lib/api"
import { operationInfo, waitingProviderRequests } from "@/lib/playground-execution"
import { ExecutionDiagnostic } from "./execution-diagnostic"

export function ProviderProgress({ events, active, failed = false, admin }: {
  events: LiveEvent[]
  active: boolean
  failed?: boolean
  admin?: boolean
}) {
  const { t, i18n } = useTranslation()
  if (failed) return <ExecutionDiagnostic events={events} admin={admin} />
  const failure = failed ? events.slice().reverse().find(event =>
    event.type === "execution.failed" && typeof operationInfo(event).stop_reason === "string") : undefined
  const requests = active ? waitingProviderRequests(events) : failure ? [failure] : []
  const switches = events.filter(event => event.type === "structured_decision.model_switch").slice(-3)
  if (!requests.length && !switches.length) return null

  return <ul className="space-y-2 p-2 text-sm" aria-live="polite">
    {switches.map(event => {
      const data = operationInfo(event)
      return <li key={`switch-${event.sequence}`} className="motion-live-event rounded-md border border-border p-3" data-event-state="recovering">
        <p className="font-medium">{t("phase34.modelFallback")}</p>
        <p className="break-words text-muted-foreground">{event.agent_name} · {String(data.original_model ?? "")} → {String(data.model ?? "")}</p>
      </li>
    })}
    {requests.map(event => {
      const data = operationInfo(event)
      const known = (value: unknown) => typeof value === "string" ? value : undefined
      const number = (value: unknown) => typeof value === "number" ? value : undefined
      const eligibility = known(data.next_eligible_at)
      const reason = known(data.stop_reason)
      const source = data.policy_source as Record<string, unknown> | undefined
      const remaining = number(data.deadline_remaining_seconds)
      const wait = number(data.wait_seconds)
      const retry = number(data.attempt)
      const budget = number(data.remaining_retries)
      const phase = known(data.strategy)
      const quota = data.rate_limit as { kind?: string; scope?: string } | undefined
      return <li key={known(data.traffic_request_id) ?? event.sequence} role={failed ? "alert" : "status"}
        className="motion-live-event rounded-md border border-border p-3" data-event-state={failed ? "failed" : event.type === "provider.retry.scheduled" ? "retrying" : "waiting"}>
        <p className="motion-chat-activity font-medium">{active && <ConnectionSignal small state="waiting" />}{reason ? t(`providerProgress.stop.${reason}`, { defaultValue: reason })
          : t(event.type === "provider.retry.scheduled" ? "providerProgress.retry"
              : data.reason === "cooldown" ? "providerProgress.cooldown" : "providerProgress.capacity")}</p>
        <p className="break-words text-muted-foreground">{[event.agent_name, known(data.provider), known(data.model), phase?.replaceAll("_", " "), known(data.category), known(quota?.kind), known(quota?.scope)].filter(Boolean).join(" · ")}</p>
        <ul className="mt-1 text-xs text-muted-foreground">
          {wait !== undefined && wait > 0 && <li>{t("providerProgress.wait", { seconds: Math.ceil(wait) })}</li>}
          {eligibility && Number.isFinite(Date.parse(eligibility)) && <li>{t("providerProgress.eligible", { time: new Date(eligibility).toLocaleTimeString(i18n.language) })}</li>}
          {retry !== undefined && budget !== undefined && <li>{t("providerProgress.attempt", { retry, budget })}</li>}
          {remaining !== undefined && <li>{t("providerProgress.deadline", { seconds: Math.floor(remaining) })}</li>}
          {reason === "token_budget" && <>
            {number(data.effective_context_limit) !== undefined && <li>{t("phase34.effective_context_limit")} · {number(data.effective_context_limit)}</li>}
            {number(data.estimated_input_tokens) !== undefined && <li>{t("phase33.estimated_input_tokens")} · {number(data.estimated_input_tokens)}</li>}
            {known(data.context_policy_source) && <li>{t("phase34.context_policy_source")} · {known(data.context_policy_source)}</li>}
          </>}
          {typeof source?.queue_seconds === "string" && <li>{t("providerProgress.source", { scope: t(`providerProgress.scope.${source.queue_seconds}`) })}</li>}
          {typeof source?.provider_retries === "string" && <li>{t("providerProgress.retrySource", { scope: t(`providerProgress.scope.${source.provider_retries}`) })}</li>}
          {reason && data.checkpoint_phase === "manager_review" && <li>{t("providerProgress.checkpoint")}</li>}
        </ul>
      </li>
    })}
  </ul>
}
