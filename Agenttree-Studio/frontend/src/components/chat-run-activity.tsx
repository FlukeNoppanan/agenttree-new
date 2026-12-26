import { Activity, ArrowUpRight, CheckCircle2, ChevronDown, Circle, CircleAlert, Clock, Loader2, Sparkles, Square } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"

import { Link } from "react-router-dom"
import { ChatMarkdown } from "@/components/chat-markdown"
import { api, type LiveEvent } from "@/lib/api"
import { describeActiveExecution, describeChatActivity, mergeChatActivity, summarizeFiveStepProgress, type FiveStepProgressItem } from "@/lib/chat-activity"
import { ExecutionDiagnostic } from "@/components/live/execution-diagnostic"
import { RoutingFacts } from "@/components/live/routing-facts"
import { operationInfo } from "@/lib/playground-execution"
import "./chat-run-activity.css"

const emptyEvents: LiveEvent[] = []

export function FiveStepProgressList({ steps }: { steps: FiveStepProgressItem[] }) {
  const { t } = useTranslation()
  return (
    <ol className="cf-progress-steps" aria-label={t("chatFirst.progressSteps")}>
      {steps.map(step => (
        <li key={step.id} className="cf-progress-step" data-status={step.status}>
          <span className="cf-progress-step-icon" aria-hidden="true">
            {step.status === "completed" ? (
              <CheckCircle2 size={14} />
            ) : step.status === "active" ? (
              <Loader2 size={14} className="cf-spin" />
            ) : step.status === "waiting" ? (
              <Clock size={14} />
            ) : step.status === "failed" ? (
              <CircleAlert size={14} />
            ) : (
              <Circle size={13} />
            )}
          </span>
          <span className="cf-progress-step-label">{t(`chatFirst.steps.${step.id}`)}</span>
          <span className="cf-progress-step-state">{t(`chatFirst.stepStatus.${step.status}`)}</span>
        </li>
      ))}
    </ol>
  )
}

export function ChatProgressStatus({
  state,
  streaming = false,
  agentName,
  waitSeconds,
  waitMessage,
}: {
  state: string
  streaming?: boolean
  agentName?: string | null
  waitSeconds?: number | null
  waitMessage?: string | null
}) {
  const { t } = useTranslation()
  const tone = state === "pause" || state === "reconnecting" ? "warning" : state === "stopping" ? "neutral" : "active"
  const baseLabel =
    state === "pause" && typeof waitSeconds === "number" && waitSeconds > 0
      ? t("chatProgress.waitingProviderSeconds", { seconds: waitSeconds })
      : state === "pause" && waitMessage
        ? waitMessage
        : t(`chatProgress.status.${state}`)
  const displayLabel = agentName && state !== "sending" && state !== "stopping" && state !== "reconnecting"
    ? `${agentName} · ${baseLabel}`
    : baseLabel
  return (
    <div className="chat-progress-status cf-status-bubble" data-state={state} data-streaming={streaming} role="status" aria-atomic="true">
      <span className="cf-status-bubble-indicator" aria-hidden="true">
        {state === "stopping" ? <Square size={11} /> : state === "pause" ? <Clock size={12} /> : <span className="cf-live-dot" data-tone={tone} />}
      </span>
      <span className="chat-progress-label cf-status-shimmer" key={`${state}:${agentName ?? ""}:${waitSeconds ?? ""}`}>{displayLabel}</span>
    </div>
  )
}

export function ChatRunActivity({ runId, active, events = emptyEvents, partial, disconnected, stopping, failed, admin, failureCode, retryAfterSeconds, runLinks }: {
  runId: string
  active: boolean
  events?: LiveEvent[]
  partial?: string
  disconnected?: boolean
  stopping?: boolean
  failed?: boolean
  admin?: boolean
  failureCode?: string | null
  retryAfterSeconds?: number | null
  runLinks?: boolean
}) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const [history, setHistory] = useState<LiveEvent[] | null>(null)
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [technical, setTechnical] = useState(false)
  const sourceEvents = history ?? events
  const { current, milestones } = useMemo(() => describeChatActivity(sourceEvents), [sourceEvents])
  const activeDetail = useMemo(() => describeActiveExecution(sourceEvents), [sourceEvents])
  const fiveStep = useMemo(
    () => summarizeFiveStepProgress(sourceEvents, { active, failed }),
    [sourceEvents, active, failed],
  )
  const calls = sourceEvents.filter(event => event.type === "provider.request.dispatched").slice(-12)
  let state: string = current
  if (stopping) state = "stopping"
  else if (disconnected) state = "reconnecting"
  else if (partial && current !== "ready" && current !== "pause") state = "writing"
  const formatTime = useMemo(() => new Intl.DateTimeFormat(i18n.language, {
    hour: "numeric", minute: "2-digit", second: "2-digit",
  }), [i18n.language])

  useEffect(() => {
    if ((!open && !failed) || active || history) return
    const controller = new AbortController()
    async function load() {
      try {
        let after = 0
        let result: LiveEvent[] = []
        for (;;) {
          const page = await api.chatRunEvents(runId, after, controller.signal)
          if (controller.signal.aborted) return
          result = mergeChatActivity(result, page.events)
          if (!page.has_more || page.next_after <= after) break
          after = page.next_after
        }
        setUnavailable(false)
        setHistory(result)
      } catch {
        if (!controller.signal.aborted) setUnavailable(true)
      }
    }
    void load()
    return () => controller.abort()
  }, [open, failed, active, history, runId, attempt])

  const showDirectBadge = !active && !failed && fiveStep.directAnswer
  const progressNumerator = failed ? fiveStep.reachedCount : fiveStep.completedCount

  return (
    <div className="chat-run-progress cf-progress-bubble" data-active={active} data-failed={Boolean(failed)} data-direct={showDirectBadge ? "true" : undefined}>
      <div className="cf-progress-head">
        {active ? (
          <ChatProgressStatus
            state={state}
            streaming={Boolean(partial)}
            agentName={activeDetail.agentName}
            waitSeconds={activeDetail.waitSeconds}
            waitMessage={activeDetail.waitMessage}
          />
        ) : showDirectBadge ? (
          <div className="cf-progress-summary">
            <Sparkles size={15} aria-hidden="true" />
            <span>{t("chatFirst.directAnswer")}</span>
          </div>
        ) : (
          <div className="cf-progress-summary">
            {failed ? <CircleAlert size={15} aria-hidden="true" /> : <CheckCircle2 size={15} aria-hidden="true" />}
            <span>{t(failed ? "chatFirst.run.failed" : "chatFirst.run.completed")}</span>
          </div>
        )}
        <div className="cf-progress-head-end">
          {showDirectBadge ? (
            <span className="cf-progress-counter">{t("chatFirst.directAnswerTag")}</span>
          ) : (
            <span className="cf-progress-counter">{progressNumerator}/5</span>
          )}
          {runLinks && (
            <Link className="cf-progress-run-link" to={`/executions/${encodeURIComponent(runId)}?trace=1`}>
              {t("chatFirst.viewRunDetails")} <ArrowUpRight size={13} aria-hidden="true" />
            </Link>
          )}
        </div>
      </div>

      {(active || failed) && <FiveStepProgressList steps={fiveStep.steps} />}
      {active && !partial && <div className="cf-progress-waiting-bar" aria-hidden="true" />}

      {failed && <ExecutionDiagnostic events={sourceEvents} admin={admin} configurationCode={failureCode ?? undefined}
        fallback={<p className="chat-turn-status" role="status"><CircleAlert size={16} aria-hidden="true" />{failureCode
          ? t(`chatInput.failure.${failureCode.toUpperCase()}`, { defaultValue: t("workspace.runFailed") }) : t("workspace.runFailed")}</p>} />}
      {failed && typeof retryAfterSeconds === "number" && retryAfterSeconds > 0 && (
        <p className="chat-turn-status" role="status">
          <Clock size={14} aria-hidden="true" /> {t("chatProgress.retryAfterHint", { seconds: retryAfterSeconds })}
        </p>
      )}

      <details className="chat-activity" onToggle={event => setOpen(event.currentTarget.open)}>
        <summary>
          <Activity size={14} aria-hidden="true" />
          {t("chatProgress.activity")}
          <ChevronDown className="chat-activity-chevron" size={14} aria-hidden="true" />
        </summary>
        {open && (
          <div className="chat-activity-panel" aria-live="off">
            {!active && !failed && <FiveStepProgressList steps={fiveStep.steps} />}
            <RoutingFacts events={sourceEvents} />
            {milestones.length > 0 && <ol className="chat-activity-list">
              {milestones.map(({ step, at, sequence, event }) => <li key={sequence} data-step={step}>
                <span className="chat-activity-marker" aria-hidden="true" />
                <div><span>{t(`chatProgress.milestone.${step}`)}</span>
                  {technical && <small>{[event.agent_name, ...["provider", "model", "operation", "operation_type", "strategy", "category", "stop_reason", "error_type", "reason_code"].map(key => operationInfo(event)[key])].filter((value): value is string => typeof value === "string" && Boolean(value)).join(" · ")}</small>}
                </div>
                {Number.isFinite(Date.parse(at)) && <time dateTime={at}>{formatTime.format(new Date(at))}</time>}
              </li>)}
            </ol>}
            {!milestones.length && <p className="chat-activity-note">{t(active || history ? "chatProgress.empty" : unavailable ? "chatProgress.unavailable" : "chatProgress.loading")}</p>}
            {unavailable && <button type="button" className="chat-activity-retry" onClick={() => {
              setUnavailable(false)
              setAttempt(value => value + 1)
            }}>{t("workspace.retry")}</button>}
            {!!milestones.length && <button className="chat-activity-retry" type="button" aria-pressed={technical} onClick={() => setTechnical(value => !value)}>{t("chat612.agentDetails")}</button>}
            {technical && calls.length > 0 && <ul className="chat-activity-calls" aria-label={t("chat612.modelRequests")}>
              {calls.map(event => {
                const data = operationInfo(event)
                const fields = [event.agent_name, data.model, data.provider, data.strategy ?? data.operation]
                  .filter((value): value is string => typeof value === "string" && Boolean(value))
                return fields.length > 0 && <li key={event.sequence}>{fields.join(" · ")}</li>
              })}
            </ul>}
          </div>
        )}
      </details>

      {active && partial && <div className="chat-stream-text" data-writing={state === "writing"} aria-live="off"><ChatMarkdown text={partial} /></div>}
    </div>
  )
}
