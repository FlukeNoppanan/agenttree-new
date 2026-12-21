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

export type ProgressStageId = "understand" | "organize" | "work" | "review" | "answer"
export type ProgressStageStatus = "completed" | "active" | "waiting" | "pending" | "failed"

export interface FiveStepProgressItem {
  id: ProgressStageId
  status: ProgressStageStatus
}

export interface FiveStepProgressSummary {
  steps: FiveStepProgressItem[]
  completedCount: number
  currentStep: ProgressStageId
  waiting: boolean
}

const STAGE_ORDER: readonly ProgressStageId[] = [
  "understand",
  "organize",
  "work",
  "review",
  "answer",
] as const

const STEP_TO_STAGE_INDEX: Partial<Record<Step, number>> = {
  received: 0,
  understand: 0,
  planning: 0,
  routing: 0,
  organize: 1,
  work: 2,
  tool: 2,
  toolDone: 2,
  gather: 2,
  review: 3,
  revise: 3,
  adjust: 3,
  answer: 4,
  ready: 4,
  completed: 4,
}

const LIFECYCLE_TO_STAGE_INDEX: Record<string, number> = {
  QUEUED: 0,
  DESIGNING: 1,
  SAVING: 1,
  VALIDATING: 1,
  AWAITING_APPROVAL: 1,
  BINDING: 1,
  TEAM_READY: 1,
  STARTING: 2,
  EXECUTING: 2,
  COMPLETED: 4,
}

export function summarizeFiveStepProgress(
  events: LiveEvent[],
  options: {
    active: boolean
    failed?: boolean
    cancelled?: boolean
    lifecycleState?: string | null
  },
): FiveStepProgressSummary {
  const { active, failed = false, cancelled = false, lifecycleState } = options
  const { milestones } = describeChatActivity(events)
  let highestIndex = 0

  for (const item of milestones) {
    const idx = STEP_TO_STAGE_INDEX[item.step]
    if (idx !== undefined && idx > highestIndex) highestIndex = idx
  }

  if (lifecycleState && Object.hasOwn(LIFECYCLE_TO_STAGE_INDEX, lifecycleState)) {
    const lifecycleIdx = LIFECYCLE_TO_STAGE_INDEX[lifecycleState]
    if (lifecycleIdx > highestIndex) highestIndex = lifecycleIdx
  }

  const waiting = waitingProviderRequests(events).length > 0 || lifecycleState === "AWAITING_APPROVAL"
  const finishedCleanly = (!active && !failed && !cancelled) || lifecycleState === "COMPLETED"

  const steps: FiveStepProgressItem[] = STAGE_ORDER.map((id, index) => {
    if (finishedCleanly) return { id, status: "completed" }
    if (failed) {
      if (index < highestIndex) return { id, status: "completed" }
      if (index === highestIndex) return { id, status: "failed" }
      return { id, status: "pending" }
    }
    if (cancelled) {
      return { id, status: index < highestIndex ? "completed" : "pending" }
    }
    if (index < highestIndex) return { id, status: "completed" }
    if (index === highestIndex) return { id, status: waiting ? "waiting" : "active" }
    return { id, status: "pending" }
  })

  const completedCount = steps.filter(step => step.status === "completed").length
  const currentStep = finishedCleanly ? "answer" : STAGE_ORDER[highestIndex]

  return {
    steps,
    completedCount,
    currentStep,
    waiting,
  }
}
