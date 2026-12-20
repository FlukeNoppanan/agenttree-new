import type { LiveEvent } from "@/lib/api"
import { operationInfo, waitingProviderRequests } from "@/lib/playground-execution"

const steps = {
  "execution.queued": "received",
  "execution.started": "understand",
  "root.planning.started": "planning",
  "root.planning.completed": "routing",
  "root.direct_response": "answer",
  "orchestration.manager_delegation_started": "organize",
  "orchestration.execution_started": "work",
  "orchestration.specialist_execution_started": "work",
  "orchestration.execution_completed": "gather",
  "orchestration.manager_review_started": "review",
  "orchestration.final_review_started": "review",
  "orchestration.revision_started": "revise",
  "orchestration.final_revision_started": "revise",
  "orchestration.tool_execution_started": "tool",
  "orchestration.tool_execution_completed": "toolDone",
  "root.synthesis.started": "answer",
  "output.final.available": "ready",
  "structured_decision.model_switch": "adjust",
  "structured_decision.context_compacted": "adjust",
  "structured_decision.repair.started": "adjust",
  "structured_decision.repair.failed": "requestFailed",
  "orchestration.specialist_execution_failed": "agentFailed",
  "provider.request.failed": "requestFailed",
  "provider.wait.started": "pause",
  "provider.retry.scheduled": "pause",
  "provider.wait.resumed": "resume",
  "execution.completed": "completed",
  "execution.failed": "failed",
  "execution.cancelled": "cancelled",
} as const

const phases = {
  planning: "understand",
  delegation: "organize",
  execution: "work",
  manager_review: "review",
  final_review: "review",
} as const

type Step = (typeof steps)[keyof typeof steps]

function stepFor(event: LiveEvent): Step | undefined {
  if (event.type === "execution.phase.started") {
    const phase = operationInfo(event).phase
    return typeof phase === "string" && Object.hasOwn(phases, phase) ? phases[phase as keyof typeof phases] : undefined
  }
  if (event.type === "operation.in_flight") {
    const operation = operationInfo(event).operation_type
    if (operation === "root.synthesis") return "answer"
    if (operation === "root.direct_response") return "answer"
    return undefined
  }
  return Object.hasOwn(steps, event.type) ? steps[event.type as keyof typeof steps] : undefined
}

const tracking = new Set([
  "provider.request.dispatched", "provider.request.completed", "provider.request.failed",
  "provider.wait.deferred", "provider.retry.stopped",
  "provider.token_budget.rejected", "provider.token_budget.planned",
])

export function isChatActivityEvent(event: LiveEvent): boolean {
  return Number.isSafeInteger(event.sequence) && event.sequence > 0 &&
    (stepFor(event) !== undefined || tracking.has(event.type))
}

export function mergeChatActivity(previous: LiveEvent[], incoming: LiveEvent[]): LiveEvent[] {
  const events = new Map(previous.map(event => [event.sequence, event]))
  for (const event of incoming) {
    if (isChatActivityEvent(event) && !events.has(event.sequence)) events.set(event.sequence, event)
  }
  if (events.size === previous.length) return previous
  return [...events.values()].sort((a, b) => a.sequence - b.sequence).slice(-256)
}

export function describeChatActivity(events: LiveEvent[]) {
  const milestones: { step: Step; sequence: number; at: string; event: LiveEvent }[] = []
  let current: Step = "received"
  const time = (event: LiveEvent) => {
    const occurred = operationInfo(event).occurred_at
    return typeof occurred === "string" ? occurred : event.created_at
  }
  const ordered = [...events].sort((a, b) => Date.parse(time(a)) - Date.parse(time(b)) || a.sequence - b.sequence)
  for (const event of ordered) {
    const step = stepFor(event)
    if (!step) continue
    const previous = milestones.at(-1)
    if (step !== previous?.step || event.agent_id !== previous.event.agent_id) {
      milestones.push({ step, sequence: event.sequence, at: time(event), event })
    }
    if (!["pause", "resume", "requestFailed", "agentFailed"].includes(step)) current = step
  }
  const finishing = ["ready", "completed", "failed", "cancelled"].includes(current)
  return {
    current: finishing ? "ready" : waitingProviderRequests(events).length ? "pause" : current,
    milestones: milestones.slice(-16),
  }
}
