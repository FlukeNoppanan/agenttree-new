import { CircleCheck, CircleX, Clock3, Zap } from "lucide-react"
import { useTranslation } from "react-i18next"

import { Badge } from "@/components/ui/badge"
import type { LiveEvent, TraceEvent } from "@/lib/api"
import { hasStructuredRepair, recoveredAttempts, runPresentation, type RunPresentationInput } from "@/lib/run-presentation"

export function RunStatusBadge(props: RunPresentationInput) {
  const { t } = useTranslation()
  const item = runPresentation(props)
  const Icon = item.status === "running" ? Zap
    : ["pending", "cancellation_requested"].includes(item.status) ? Clock3
    : item.status === "completed" ? CircleCheck : CircleX
  return <Badge variant={item.variant} className="gap-1.5"><Icon key={item.status} className={item.status === "running" ? "size-3 run-live-icon" : "size-3 run-state-icon"} aria-hidden="true" />{t(item.key)}</Badge>
}

/** Explicit repair evidence is a notice, never a replacement for terminal failure. */
export function RunRecoveryNotice({ events }: { events: readonly (LiveEvent | TraceEvent)[] }) {
  const { t } = useTranslation()
  const repaired = hasStructuredRepair(events)
  if (!repaired && recoveredAttempts(events).size === 0) return null
  const lastRepair = Math.max(-1, ...events.filter(event => /structured_decision\.repair\.succeeded$/.test("type" in event ? event.type : event.event_type)).map(event => event.sequence))
  const laterFailure = events.some(event => event.sequence > lastRepair && /structured_decision\.repair\.failed$/.test("type" in event ? event.type : event.event_type))
  const key = repaired && laterFailure ? "compatibility.partialRepairNotice" : repaired ? "integrationPolish.recoveryNotice" : "integrationPolish.recoveredToolNotice"
  return <p className="mt-3 text-sm text-muted-foreground" role="status">{t(key)}</p>
}
