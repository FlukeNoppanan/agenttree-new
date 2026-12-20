import { useTranslation } from "react-i18next"
import type { LiveEvent } from "@/lib/api"
import { operationInfo } from "@/lib/playground-execution"

const directReasons = new Set(["simple_request", "general_request", "team_information", "clarification", "direct_suitable", "capability_missing"])
const specialistReasons = new Set(["specialist_expertise", "authorized_tools", "dependencies", "independent_verification", "multiple_disciplines", "hierarchy_required", "hierarchy_missing"])

export function RoutingFacts({ events }: { events: LiveEvent[] }) {
  const { t } = useTranslation()
  const plan = events.filter(event => event.type === "root.planning.completed").sort((a,b) => b.sequence - a.sequence)[0]
  if (!plan) return null
  const data = operationInfo(plan)
  const path = data.selected_path
  if (path !== "direct" && path !== "delegate" && path !== "unavailable") return null
  const proposedReason = data.policy === "hierarchy_required" && path === "delegate" ? "hierarchy_required" : data.decision_reason
  const reasonKey = typeof proposedReason === "string" &&
    !(path === "direct" && specialistReasons.has(proposedReason)) &&
    !(path === "delegate" && directReasons.has(proposedReason)) ? proposedReason : ""
  const reason = reasonKey && t(`providerProgress.routing.${reasonKey}`, { defaultValue: t(`phase61.routeReason.${reasonKey}`, { defaultValue: "" }) })
  const source = typeof data.decision_source === "string" ? t(`phase61.routeSource.${data.decision_source}`, { defaultValue: "" }) : ""
  const work = new Set(["orchestration.manager_delegation_started", "orchestration.specialist_execution_started"])
  const agents = [...new Set(events.filter(event => work.has(event.type)).map(event => event.agent_name).filter(Boolean))]
  return <div className="my-2 space-y-1 text-sm">
    <p className="font-medium">{t(path === "unavailable" ? "phase61.noRoute" : `providerProgress.routing.${path}`)}
      {reason && <> · {reason}</>}
    </p>
    {typeof data.requested_mode === "string" && <p className="text-xs text-muted-foreground">{t("phase61.requestedMode", { mode: t(`phase61.mode.${data.requested_mode}`) })}
      {typeof data.effective_mode === "string" && <> · {t("phase61.effectiveMode", { mode: t(`phase61.mode.${data.effective_mode}`) })}</>}
      {source && <> · {source}</>}
      {data.policy_override === true && <> · {t("phase61.policyOverride")}</>}
    </p>}
    {agents.length > 0 && <p className="text-xs text-muted-foreground">{t("phase61.agents", { names: agents.join(", ") })}</p>}
  </div>
}
