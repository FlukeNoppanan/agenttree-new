import { useState, type ReactNode } from "react"
import {
  AlertCircle,
  Clock3,
  PauseCircle,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
} from "lucide-react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"
import { ActivityProgress } from "@/components/activity-progress"
import { useChatFirstBridge } from "@/components/chat-first/context"
import { useChatFirst } from "@/components/chat-first/experience"
import { ArchitectActivityStream } from "@/components/tree/architect-activity"
import { LearningResearchWorkspace } from "@/components/tree/learning-research-workspace"
import { LearningWorkspaceStepper, STEPPER_STAGES } from "@/components/tree/learning-workspace-stepper"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import type { ArchitectJob, PipelineStageCheckpoint, ResearchMode } from "@/lib/api"

const terminalStates = ["failed", "timed_out", "interrupted", "cancelled", "blocked", "paused", "stopped"]
const resumableStates = ["failed", "timed_out", "interrupted", "paused", "stopped"]

export function ArchitectJobWorkspace({
  job,
  clock,
  error,
  onEdit,
  onCancel,
  onRefresh,
  onResumeJob,
  onRetryStage,
  onContinueResearch,
  onPauseResearch,
  onStopResearch,
  onExtendBudget,
  onReclassifyDomain,
  onOverrideGate,
  onProceedWithoutKnowledge,
  actionBusy,
  children,
}: {
  job: ArchitectJob | null
  clock: number
  error: string
  onEdit: (resume: boolean) => void
  onCancel: () => void
  onRefresh: () => void
  onResumeJob?: () => void
  onRetryStage?: (stageId: string) => void
  onContinueResearch?: () => void
  onPauseResearch?: () => void
  onStopResearch?: () => void
  onExtendBudget?: (opts: {
    extra_iterations: number
    extra_queries: number
    extra_documents: number
    extra_seconds: number
    research_mode?: ResearchMode | null
  }) => void
  onReclassifyDomain?: (payload: {
    primary_domain: string
    display_name?: string
    search_concepts?: string[]
    reason: string
    resume_research: boolean
  }) => void
  onOverrideGate?: (reason: string) => void
  onProceedWithoutKnowledge?: () => void
  actionBusy?: boolean
  children: ReactNode
}) {
  const { t, i18n } = useTranslation()
  const preview = useChatFirst()
  const { openSettings } = useChatFirstBridge()
  const isThai = i18n.language.startsWith("th")
  const [overrideChecked, setOverrideChecked] = useState(false)
  const [overrideReason, setOverrideReason] = useState("")

  const state = job?.state ?? "loading"
  const isBlocked = state === "blocked"
  const isPausedOrStopped = state === "paused" || state === "stopped"
  const terminal = terminalStates.includes(state)
  const resumable = Boolean(job?.can_resume && resumableStates.includes(state))
  const history = job?.history ?? []
  const last = history.at(-1)
  const failure = job?.failure
  const elapsed = job
    ? Math.max(
        0,
        Math.floor(
          (terminal && job.finished_at ? Date.parse(job.finished_at) : clock) / 1000 - Date.parse(job.created_at) / 1000,
        ),
      )
    : undefined
  const format = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })

  const describe = (key: string) => {
    const match = STEPPER_STAGES.find(s => s.id === key)
    if (match) return isThai ? match.labelTh : match.labelEn
    return t(`architectFlow.stages.${key}`, { defaultValue: t(`generation.${key}`, { defaultValue: key }) })
  }

  const stageMap = new Map<string, PipelineStageCheckpoint>()
  for (const st of job?.stages ?? []) {
    stageMap.set(st.stage_id, st)
  }
  const orderedStages: PipelineStageCheckpoint[] = STEPPER_STAGES.map(
    meta =>
      stageMap.get(meta.id) ?? {
        job_id: job?.id ?? "",
        stage_id: meta.id,
        status: "pending",
        retry_count: 0,
        retry_history: [],
        items_processed: 0,
        summary: "",
      },
  )

  const activeStage = orderedStages.find(s => s.stage_id === job?.current_stage)
  const isGeneratingTeam = STEPPER_STAGES.slice(3).some(s => s.id === job?.current_stage)
  const activeStageTitle = activeStage ? describe(activeStage.stage_id) : describe(state)
  const gateDiag = job?.learning_gate_diagnostics ?? null
  const livePhase = gateDiag?.is_live ? gateDiag.active_phase : undefined
  const liveMessages: Record<string, string> = {
    requirements_ready: isThai ? "วิเคราะห์โจทย์แล้ว กำลังตรวจความรู้ที่มีอยู่" : "Brief analyzed. Checking existing knowledge.",
    internal_evaluated: isThai ? "ตรวจความรู้ที่มีอยู่แล้ว" : "Existing knowledge checked.",
    researching: isThai ? "กำลังค้นหาแหล่งข้อมูล" : "Searching for sources.",
    verifying: isThai ? "กำลังตรวจสอบแหล่งข้อมูลที่พบ" : "Verifying newly found sources.",
    round_completed: isThai ? "ประเมินหลักฐานจากการค้นรอบล่าสุดแล้ว" : "Evidence from the latest search round evaluated.",
  }
  const liveActivity = livePhase ? liveMessages[livePhase] : undefined

  const title = isBlocked
    ? isThai
      ? "ยังไม่สามารถสร้างทีมได้: หลักฐานความรู้สำคัญยังไม่เพียงพอ"
      : "Paused Before Team Design: Required Knowledge Still Missing"
    : state === "paused"
      ? isThai
        ? "พักการค้นคว้าชั่วคราว (บันทึกความคืบหน้าแล้ว)"
        : "Research Paused (Checkpoint Saved)"
      : state === "stopped"
        ? isThai
          ? "หยุดการค้นคว้าตามคำขอ"
          : "Research Stopped by User"
        : state === "waiting_for_provider"
          ? t("generation.waiting_for_provider")
          : liveActivity || activeStageTitle

  const waiting =
    state === "waiting_for_provider" && last?.wait_seconds
      ? Math.max(0, Math.ceil(Date.parse(last.at) / 1000 + last.wait_seconds - clock / 1000))
      : undefined
  const attempt = [...history].reverse().find(row => row.diagnostics?.stage || row.diagnostics?.failure_code)
  const setting =
    typeof attempt?.diagnostics?.settings_control === "string" && failure?.code === "ARCHITECT_TOKEN_BUDGET"
      ? attempt.diagnostics.settings_control
      : undefined

  const budget = job?.context_budget
  const chunking = job?.brief_consolidation
  const failovers = job?.provider_failovers ?? []
  const failedStageId = job?.failed_stage ?? orderedStages.find(s => s.status === "failed")?.stage_id ?? null
  const researchInfo = gateDiag?.research ?? null
  const canContinueResearch = Boolean((job?.can_continue_research ?? researchInfo?.can_continue_research) && onContinueResearch)
  const learningEvents = gateDiag?.learning_events ?? []
  const researchWorkspace = job && gateDiag && (
    <LearningResearchWorkspace
      job={job}
      gateDiag={gateDiag}
      isRunning={!terminal && !isGeneratingTeam}
      elapsedSeconds={elapsed}
      actionBusy={actionBusy}
      onPause={onPauseResearch}
      onResume={canContinueResearch || isPausedOrStopped ? onContinueResearch ?? onResumeJob : onResumeJob}
      onStop={onStopResearch}
      onExtendBudget={onExtendBudget}
      onReclassify={onReclassifyDomain}
      activity={<ArchitectActivityStream job={job} knowledge={gateDiag} />}
      onCancel={!terminal ? onCancel : undefined}
    />
  )
  const hasAdvancedData = Boolean(
    budget || chunking?.was_chunked || failovers.length > 0 || history.length > 0 || learningEvents.length > 0 || children,
  )

  const trimmedReason = overrideReason.trim()
  const reasonLetters = trimmedReason.match(/[A-Za-zก-๙]/g) ?? []
  const uniqueReasonLetters = new Set(reasonLetters.map(ch => ch.toLowerCase()))
  const reasonWords = (trimmedReason.match(/[A-Za-z0-9ก-๙]+/g) ?? []).filter(w => w.length >= 2)
  const hasThaiPhrase = (trimmedReason.match(/[ก-๙]/g) ?? []).length >= 12 && uniqueReasonLetters.size >= 6
  const hasRepeatSpam = /(.)\1{4,}/.test(trimmedReason.toLowerCase())
  const overrideReasonValid =
    trimmedReason.length >= 10 &&
    reasonLetters.length >= 6 &&
    uniqueReasonLetters.size >= 4 &&
    !hasRepeatSpam &&
    (reasonWords.length >= 2 || hasThaiPhrase)
  const canSubmitOverride = overrideChecked && overrideReasonValid && !actionBusy

  const effectiveSettingControl = failure?.settings_control ?? setting
  const effectiveSettingScope =
    failure?.settings_scope ??
    (typeof attempt?.diagnostics?.settings_scope === "string" ? attempt.diagnostics.settings_scope : "")

  return (
    <section
      className="architect-job architect-job-wide"
      data-state={isBlocked ? "blocked" : isPausedOrStopped ? "paused" : terminal ? "recovery" : "active"}
    >
      {/* Part 2 — Single Primary Horizontal Interactive Stepper (zero duplicate vertical timeline!) */}
      <LearningWorkspaceStepper
        stages={orderedStages}
        currentStage={terminal ? null : job?.current_stage}
        resumable={resumable}
        actionBusy={actionBusy}
        onRetryStage={onRetryStage}
      />

      {/* Level 1 — Clean Essential Header */}
      <header className="architect-job-heading">
        {isBlocked ? (
          <span className="architect-recovery-icon"><ShieldAlert aria-hidden="true" /></span>
        ) : isPausedOrStopped ? (
          <span className="architect-recovery-icon"><PauseCircle aria-hidden="true" /></span>
        ) : terminal ? (
          <span className="architect-recovery-icon"><AlertCircle aria-hidden="true" /></span>
        ) : null}
        <h1>{gateDiag?.intent_analysis?.user_goal ? (
          gateDiag.intent_analysis.user_goal.length > 100 ? gateDiag.intent_analysis.user_goal.slice(0, 97).trimEnd() + "…" : gateDiag.intent_analysis.user_goal
        ) : (isBlocked
          ? (isThai ? "จำเป็นต้องมีข้อมูลเพิ่มเติมก่อนออกแบบทีม" : "Additional Knowledge Required Before Designing Team")
          : t(terminal && !isPausedOrStopped ? "architectFlow.recovery" : "architectFlow.generating"))}</h1>
        <p role={terminal && !isBlocked && !isPausedOrStopped ? "alert" : "status"}>{
          terminal && !isBlocked && !isPausedOrStopped ? error || title
            : job ? title : (isThai ? "กำลังเตรียมงานออกแบบทีม" : "Preparing the team design job")
        }</p>
        {waiting != null && waiting > 0 && (
          <p className="architect-job-note"><Clock3 size={15} />{t("architectFlow.waiting", { seconds: waiting })}</p>
        )}
        {error && !terminal && <p role="alert" className="text-destructive">{error}</p>}
      </header>

      {researchWorkspace || (job && <ArchitectActivityStream job={job} knowledge={gateDiag} />)}

      {!terminal && !gateDiag && !isGeneratingTeam && job?.learning_enabled !== false && (
        <div className="lrw-skeleton-board" aria-busy="true" aria-label={isThai ? "กำลังวิเคราะห์โจทย์และสร้างรายการความรู้" : "Analyzing brief and preparing knowledge topics"}>
          <div className="lrw-skeleton-head">
            <ActivityProgress label={t("generation.workspace")} />
            <p className="mt-2 text-sm text-muted-foreground">
              {isThai
                ? "กำลังวิเคราะห์โจทย์และกำหนดหัวข้อความรู้ที่จำเป็นสำหรับการออกแบบทีม..."
                : "Analyzing your request and identifying required knowledge topics..."}
            </p>
          </div>
          {job && <div aria-hidden="true">
              <div className="lrw-skeleton-line lrw-skeleton-title" />
                </div>
          }
        </div>
      )}

      {/* Clean Next Steps & Guarded Override Box when BLOCKED (no duplicate evidence/requirement tables!) */}
      {isBlocked && (
        <div className="architect-gate-blocked mt-4" role="region" aria-label={isThai ? "วิธีดำเนินการต่อเมื่อความรู้ยังไม่ครบ" : "Knowledge Gate Next Steps"}>
          <div className="architect-gate-next-steps">
            <h2 className="architect-gate-subheading">
              {isThai ? "คุณต้องการดำเนินการต่ออย่างไร?" : "How would you like to proceed?"}
            </h2>
            <div className="architect-recovery-actions">
              {canContinueResearch && !researchWorkspace && (
                <Button disabled={actionBusy} onClick={onContinueResearch}>
                  <Search size={15} />
                  {isThai ? "ค้นคว้าความรู้เพิ่มเติมจากจุดเดิม" : "Continue Research from Checkpoint"}
                </Button>
              )}
              {onProceedWithoutKnowledge && (
                <Button variant="default" disabled={actionBusy} onClick={onProceedWithoutKnowledge}>
                  {t("teamLifecycle.proceedWithoutKnowledge")}
                </Button>
              )}
              {preview ? (
                <Button type="button" variant="outline" disabled={actionBusy} onClick={() => openSettings("learning")}>
                  {t("teamLifecycle.openLearningSettings")}
                </Button>
              ) : (
                <Button asChild variant="outline">
                  <Link to="/settings?tab=learning">{t("teamLifecycle.openLearningSettings")}</Link>
                </Button>
              )}
              <Button variant="outline" disabled={actionBusy} onClick={() => onEdit(false)}>
                {t("architectFlow.editBrief")}
              </Button>
            </div>
            {!canContinueResearch &&
              researchInfo?.continue_research_blocked_reason &&
              researchInfo.continue_research_blocked_reason !== "not_blocked" && (
                <p className="mt-1.5 text-xs text-muted-foreground">
                  {researchInfo.continue_research_blocked_reason}
                </p>
              )}
          </div>

          {onOverrideGate && (
            <div className="architect-override-box">
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={overrideChecked}
                  disabled={actionBusy}
                  onChange={e => setOverrideChecked(e.target.checked)}
                />
                <span>
                  {isThai
                    ? "ฉันรับทราบว่าหลักฐานความรู้ยังไม่ครบตามเกณฑ์ และยืนยันสร้างทีมในสถานะ Draft With Unresolved Gaps"
                    : "I acknowledge required knowledge is incomplete and approve generating a Draft With Unresolved Gaps."}
                </span>
              </label>
              <Input
                aria-label={isThai ? "เหตุผลการยืนยันสร้างแบบมีช่องว่าง" : "Override reason"}
                placeholder={
                  isThai
                    ? "ระบุเหตุผลอย่างน้อย 10 ตัวอักษร (เช่น อนุมัติสร้างฉบับร่างเพื่อตรวจสอบโครงสร้างเบื้องต้น)..."
                    : "Enter a genuine justification (min 10 chars, >=2 words)..."
                }
                value={overrideReason}
                disabled={actionBusy}
                onChange={e => setOverrideReason(e.target.value)}
              />
              {trimmedReason.length > 0 && !overrideReasonValid && (
                <p className="text-xs text-destructive">
                  {isThai
                    ? "กรุณาระบุเหตุผลที่มีความหมายจริงอย่างน้อย 10 ตัวอักษรและไม่ใช้ตัวอักษรซ้ำ"
                    : "Please provide a genuine justification (>=10 chars, >=2 words, no repeated placeholder characters)."}
                </p>
              )}
              <div className="architect-recovery-actions">
                <Button variant="destructive" disabled={!canSubmitOverride} onClick={() => onOverrideGate(trimmedReason)}>
                  <ShieldAlert size={15} />
                  {isThai ? "ยืนยันสร้าง Draft With Unresolved Gaps" : "Proceed with Unresolved Gaps (Override)"}
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Standard Error / Recovery Panel (non-blocked failures & paused/stopped resume) */}
      {!isBlocked && terminal && (
        <div className="architect-recovery-body">
          {!isPausedOrStopped && (
            <>
              <dl className="architect-job-metrics">
                {failedStageId && (
                  <div>
                    <dt>{isThai ? "ขั้นตอนที่หยุด" : "Failed stage"}</dt>
                    <dd>{describe(failedStageId)}</dd>
                  </div>
                )}
                {(failure?.error_code || failure?.code) && (
                  <div>
                    <dt>{isThai ? "รหัสข้อผิดพลาด" : "Error Code"}</dt>
                    <dd>{failure.error_code ?? failure.code}</dd>
                  </div>
                )}
                {(failure?.provider || job?.provider) && (
                  <div>
                    <dt>Provider</dt>
                    <dd>{failure?.provider ?? job?.provider}</dd>
                  </div>
                )}
                {(failure?.model || job?.model) && (
                  <div>
                    <dt>Model</dt>
                    <dd>{failure?.model ?? job?.model}</dd>
                  </div>
                )}
                {failure?.http_status != null && (
                  <div>
                    <dt>{t("architectFlow.httpStatus")}</dt>
                    <dd>{failure.http_status}</dd>
                  </div>
                )}
                {failure?.finish_reason && (
                  <div>
                    <dt>Finish Reason</dt>
                    <dd>{failure.finish_reason}</dd>
                  </div>
                )}
                {failure?.reasoning_tokens != null && (
                  <div>
                    <dt>Reasoning Tokens</dt>
                    <dd>{format.format(failure.reasoning_tokens)}</dd>
                  </div>
                )}
                {elapsed != null && (
                  <div>
                    <dt>{t("architectFlow.elapsed")}</dt>
                    <dd>{t("learningUx.seconds", { value: elapsed })}</dd>
                  </div>
                )}
              </dl>
              {failure?.message && (
                <p className="architect-job-note">
                  <strong>{isThai ? "สาเหตุ:" : "Cause:"}</strong> {failure.message}
                </p>
              )}
              <p className="architect-job-note">
                <strong>{isThai ? "แนวทางแก้ไข:" : "Recommended Fix:"}</strong>{" "}
                {failure?.remediation ??
                  (failure?.code
                    ? t(`architectFlow.actions.${failure.code}`, { defaultValue: t("architectFlow.checkModel") })
                    : t("architectFlow.checkModel"))}
              </p>
              {effectiveSettingControl && (
                <Link
                  className="text-sm font-medium text-primary underline"
                  to={`/settings?tab=policy&scope=${encodeURIComponent(String(effectiveSettingScope))}&control=${encodeURIComponent(effectiveSettingControl)}`}
                >
                  {t("architectFlow.openSetting", { setting: effectiveSettingControl })}
                </Link>
              )}
            </>
          )}
          <div className="architect-recovery-actions">
            {resumable && onResumeJob && (
              <Button disabled={actionBusy} onClick={onResumeJob}>
                <RefreshCw size={15} />{isThai ? "ทำต่อจาก Checkpoint ล่าสุด" : "Resume from Checkpoint"}
              </Button>
            )}
            {resumable && failedStageId && onRetryStage && (
              <Button variant="outline" disabled={actionBusy} onClick={() => onRetryStage(failedStageId)}>
                <RotateCcw size={15} />{isThai ? "ลองเฉพาะขั้นที่ล้มเหลว" : "Retry Failed Stage"}
              </Button>
            )}
            <Button variant={resumable ? "outline" : "default"} onClick={() => onEdit(Boolean(job?.can_resume))}>
              {t("architectFlow.editBrief")}
            </Button>
          </div>
        </div>
      )}

      {/* Running Footer Controls (avoid duplicating Pause/Stop when LearningResearchWorkspace already renders them) */}
      {!terminal && (!researchWorkspace || error) && (
        <div className="architect-recovery-actions">
          {!gateDiag && !isGeneratingTeam && onPauseResearch && job?.can_pause && (
            <Button variant="outline" disabled={actionBusy} onClick={onPauseResearch}>
              <PauseCircle size={15} />{isThai ? "พัก" : "Pause"}
            </Button>
          )}
          {!gateDiag && !isGeneratingTeam && onStopResearch && job?.learning_enabled && job.can_stop && (
            <Button variant="outline" disabled={actionBusy} onClick={onStopResearch}>
              {isThai ? "หยุดการค้นคว้า" : "Stop Research"}
            </Button>
          )}
          {!researchWorkspace && <Button variant="outline" onClick={onCancel}>{t("architect.cancel")}</Button>}
          {error && <Button onClick={onRefresh}>{t("architect.reload")}</Button>}
        </div>
      )}

      {/* Level 3 — Single Consolidated Advanced Technical Details (collapsed by default; NO duplicate 9-stage trace!) */}
      {hasAdvancedData && (
        <details className="architect-disclosure mt-4">
          <summary>
            <SlidersHorizontal size={14} aria-hidden="true" />
            {isThai
              ? "รายละเอียดเชิงเทคนิค (Context Budget, Raw Events & Diagnostics)"
              : "Advanced Technical Details (Context Budget, Raw Events & Diagnostics)"}
          </summary>

          <div className="mt-3 space-y-3">
            {(budget || chunking?.was_chunked || failovers.length > 0 || (job?.knowledge_sufficiency && job.knowledge_sufficiency !== "DISABLED")) && (
              <div className="architect-pipeline-telemetry" aria-label="Technical telemetry">
                {job?.knowledge_sufficiency && job.knowledge_sufficiency !== "DISABLED" && (
                  <span className="architect-telemetry-pill">
                    Learning Gate: {job.sufficiency_detail_status ?? job.knowledge_sufficiency}
                    {job.learning_gate_override?.approved ? " (User Override)" : ""}
                  </span>
                )}
                {budget && typeof budget.effective_context_limit === "number" && (
                  <span className="architect-telemetry-pill">
                    Context: {format.format(Number(budget.effective_context_limit))} tok
                    {typeof budget.available_input_budget === "number"
                      ? ` · Input: ${format.format(Number(budget.available_input_budget))}`
                      : ""}
                    {typeof budget.reserved_output_tokens === "number"
                      ? ` · Output: ${format.format(Number(budget.reserved_output_tokens))}`
                      : ""}
                  </span>
                )}
                {chunking && Boolean(chunking.was_chunked) && (
                  <span className="architect-telemetry-pill">
                    Chunked Brief: {String(chunking.chunk_count ?? 0)} chunks ({format.format(Number(chunking.original_tokens ?? 0))} → {format.format(Number(chunking.consolidated_tokens ?? 0))} tok)
                  </span>
                )}
                {failovers.length > 0 && (
                  <span className="architect-telemetry-pill architect-telemetry-warn">
                    Provider Failover ({failovers.length}×): {failovers.map(f => `${f.from_model_id} → ${f.to_model_id}`).join(", ")}
                  </span>
                )}
              </div>
            )}

            {learningEvents.length > 0 && (
              <div>
                <p className="lrw-detail-label">
                  {isThai ? `Learning Events (${learningEvents.length})` : `Learning Events (${learningEvents.length})`}
                </p>
                <ol className="lrw-event-list">
                  {learningEvents.map((evt, ei) => (
                    <li key={ei}>
                      <code>{evt.event_type}</code>
                      <span>{evt.message}</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}

            {history.length > 0 && (
              <div>
                <p className="lrw-detail-label">{t("architectFlow.activity")}</p>
                <ol className="architect-activity-list">
                  {history.map((row, index) => {
                    const d = row.diagnostics
                    const outcome = d?.operation_outcome
                    const eventText =
                      d?.provider_event === "retry.scheduled"
                        ? describe("repairing")
                        : ["request.failed", "rate_limited", "retry.stopped"].includes(String(d?.provider_event))
                          ? t("architectFlow.providerEnd")
                          : undefined
                    const text =
                      eventText ??
                      (d?.completed_operation
                        ? describe(String(d.completed_operation)) + " · " + t(`architectFlow.status.${outcome}`)
                        : row.state === "waiting_for_provider"
                          ? t("generation.waiting_for_provider")
                          : describe(row.state))
                    return (
                      <li key={index}>
                        <time dateTime={row.at}>{new Date(row.at).toLocaleTimeString(i18n.language)}</time>
                        <div>
                          {text}
                          {row.wait_seconds ? " " + t("generation.wait", { seconds: Math.ceil(row.wait_seconds) }) : ""}
                          {typeof d?.learning_missing === "number" && <> · {t("architectFlow.missing", { count: d.learning_missing })}</>}
                          {d?.learning_research && <> · {t(`experience.research.${d.learning_research}`)}</>}
                          {typeof d?.learning_eligible === "number" && <> · {t("architectFlow.eligible", { count: d.learning_eligible })}</>}
                          {d && (
                            <details className="mt-1">
                              <summary className="cursor-pointer text-muted-foreground">{isThai ? "ข้อมูลเหตุการณ์ JSON" : "Event JSON"}</summary>
                              <pre className="mt-1 whitespace-pre-wrap break-all rounded-md bg-muted p-2">{JSON.stringify(row, null, 2)}</pre>
                            </details>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ol>
              </div>
            )}

            {children}
          </div>
        </details>
      )}
    </section>
  )
}
