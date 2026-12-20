import type { CoreState } from "@/components/intelligence-core"
import type { ArchitectJob, QualificationJob } from "@/lib/api"

export function architectMotion(job?: ArchitectJob | null): CoreState {
  switch (job?.state) {
    case "queued": return "waiting"
    case "waiting_for_provider":
      return job.attempt > 1 ? "retrying" : "waiting"
    case "repairing": return "recovering"
    case "provider_processing":
      return job.attempt > 1 ? "retrying" : "processing"
    case "running": return "generating"
    case "completed": return "completed"
    case "failed":
    case "interrupted":
    case "timed_out": return "failed"
    default: return "idle"
  }
}

export function qualificationMotion(job?: QualificationJob | null): CoreState {
  switch (job?.state) {
    case "queued":
    case "paused": return "waiting"
    case "waiting": return job.retry_at ? "retrying" : "waiting"
    case "connecting":
    case "discovering":
    case "running":
    case "pausing":
    case "stopping": return "processing"
    case "completed": return "completed"
    case "failed":
    case "interrupted": return "failed"
    default: return "idle"
  }
}

export function motionEventState(type: string) {
  switch (type) {
    case "provider.wait.started":
    case "execution.queued": return "waiting"
    case "provider.retry.scheduled": return "retrying"
    case "structured_decision.model_switch":
    case "structured_decision.repair.started":
    case "structured_decision.repair.succeeded":
    case "provider.wait.resumed": return "recovering"
    case "execution.failed":
    case "operation.failed": return "failed"
    case "execution.completed":
    case "operation.committed": return "completed"
    default: return undefined
  }
}
