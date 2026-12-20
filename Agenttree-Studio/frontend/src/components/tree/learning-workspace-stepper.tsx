import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react"
import {
  AlertCircle,
  Check,
  ChevronLeft,
  ChevronRight,
  Circle,
  LoaderCircle,
  PauseCircle,
  RotateCcw,
  ShieldAlert,
  X,
} from "lucide-react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import type { PipelineStageCheckpoint, StageStatus } from "@/lib/api"

export const STEPPER_STAGES: Array<{
  id: string
  shortEn: string
  shortTh: string
  labelEn: string
  labelTh: string
}> = [
  { id: "learning_retrieval", shortEn: "Discovery", shortTh: "ค้นคว้าความรู้", labelEn: "Understanding & Knowledge Discovery", labelTh: "เข้าใจโจทย์และค้นคว้าความรู้" },
  { id: "evidence_evaluation", shortEn: "Evidence", shortTh: "ตรวจหลักฐาน", labelEn: "Evidence Evaluation", labelTh: "ประเมินและตรวจสอบหลักฐาน" },
  { id: "knowledge_sufficiency", shortEn: "Sufficiency", shortTh: "เกณฑ์ความรู้", labelEn: "Knowledge Sufficiency (RKSA)", labelTh: "ตรวจสอบความเพียงพอของความรู้ (RKSA)" },
  { id: "team_blueprint", shortEn: "Blueprint", shortTh: "โครงสร้างทีม", labelEn: "Team Blueprint", labelTh: "ออกแบบโครงสร้างทีม" },
  { id: "agent_definition", shortEn: "Agents", shortTh: "นิยาม Agent", labelEn: "Agent Definition", labelTh: "นิยาม Agent รายตัว" },
  { id: "capability_assignment", shortEn: "Capabilities", shortTh: "ทักษะ & เครื่องมือ", labelEn: "Skills & Tools Assignment", labelTh: "มอบหมาย Skills & Tools" },
  { id: "dependency_mapping", shortEn: "Workflow", shortTh: "ลำดับงาน", labelEn: "Dependency & Workflow Mapping", labelTh: "วางลำดับการทำงาน (DAG)" },
  { id: "team_validation", shortEn: "Validation", shortTh: "ตรวจสอบทีม", labelEn: "Team Validation", labelTh: "ตรวจสอบความสมบูรณ์" },
  { id: "team_assembly", shortEn: "Assembly", shortTh: "ประกอบทีม", labelEn: "Team Assembly", labelTh: "ประกอบทีมพร้อมใช้งาน" },
]

const STATUS_LABEL: Record<StageStatus, { en: string; th: string }> = {
  pending: { en: "Pending", th: "รอดำเนินการ" },
  running: { en: "Running", th: "กำลังทำ" },
  completed: { en: "Done", th: "สำเร็จ" },
  completed_with_gaps: { en: "With gaps", th: "มีช่องว่าง" },
  blocked: { en: "Blocked", th: "ถูกระงับ" },
  paused: { en: "Paused", th: "พักไว้" },
  failed: { en: "Failed", th: "ล้มเหลว" },
  retrying: { en: "Retrying", th: "ลองใหม่" },
  waiting_for_provider: { en: "Waiting", th: "รอโมเดล" },
  skipped: { en: "Skipped", th: "ข้าม" },
}

function formatDuration(startedAt?: string | null, completedAt?: string | null): string | null {
  if (!startedAt) return null
  const s = Date.parse(startedAt)
  const e = completedAt ? Date.parse(completedAt) : Date.now()
  if (Number.isNaN(s) || Number.isNaN(e)) return null
  const secs = Math.max(0, (e - s) / 1000)
  return secs < 10 ? `${secs.toFixed(1)}s` : `${Math.round(secs)}s`
}

function formatClock(iso?: string | null, locale = "en"): string | null {
  if (!iso) return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return d.toLocaleTimeString(locale)
}

export function LearningWorkspaceStepper({
  stages,
  currentStage,
  resumable,
  actionBusy,
  onRetryStage,
}: {
  stages: PipelineStageCheckpoint[]
  currentStage?: string | null
  resumable?: boolean
  actionBusy?: boolean
  onRetryStage?: (stageId: string) => void
}) {
  const { i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const [selectedStageId, setSelectedStageId] = useState<string | null>(null)
  const [canScrollLeft, setCanScrollLeft] = useState(false)
  const [canScrollRight, setCanScrollRight] = useState(false)

  const scrollRef = useRef<HTMLDivElement | null>(null)
  const stepRefs = useRef<Array<HTMLButtonElement | null>>([])
  const detailTrigger = useRef<HTMLButtonElement | null>(null)

  const stageById = new Map(stages.map(s => [s.stage_id, s]))
  const ordered = STEPPER_STAGES.map(meta => ({
    meta,
    stage: stageById.get(meta.id) ?? {
      job_id: "",
      stage_id: meta.id,
      status: "pending" as StageStatus,
      retry_count: 0,
      retry_history: [],
      items_processed: 0,
      summary: "",
    },
  }))

  const isInProgress = (status: StageStatus) =>
    status === "running" || status === "retrying" || status === "waiting_for_provider"
  const activeIndex = currentStage === null ? -1 : ordered.findIndex(({ meta, stage }) =>
    (!currentStage || meta.id === currentStage) && isInProgress(stage.status),
  )
  const reachedIndex = ordered.reduce((last, { stage }, index) => stage.status === "pending" ? last : index, 0)
  const trackProgressPct = Math.max(0, reachedIndex) / (ordered.length - 1) * 100

  const updateScrollState = useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    const overflow = el.scrollWidth - el.clientWidth
    if (overflow <= 2) {
      setCanScrollLeft(false)
      setCanScrollRight(false)
      return
    }
    setCanScrollLeft(el.scrollLeft > 4)
    setCanScrollRight(el.scrollLeft < overflow - 4)
  }, [])

  useEffect(() => {
    updateScrollState()
    const el = scrollRef.current
    if (!el) return
    el.addEventListener("scroll", updateScrollState, { passive: true })
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(updateScrollState) : null
    ro?.observe(el)
    window.addEventListener("resize", updateScrollState)
    return () => {
      el.removeEventListener("scroll", updateScrollState)
      ro?.disconnect()
      window.removeEventListener("resize", updateScrollState)
    }
  }, [updateScrollState])

  const revealStep = useCallback((index: number, center = false) => {
    const button = stepRefs.current[index]
    const container = scrollRef.current
    if (!button || !container || container.scrollWidth <= container.clientWidth + 2) return
    const bounds = button.getBoundingClientRect()
    const viewport = container.getBoundingClientRect()
    if (bounds.left >= viewport.left + 8 && bounds.right <= viewport.right - 8) return
    const left = center
      ? (bounds.left + bounds.right - viewport.left - viewport.right) / 2
      : bounds.left < viewport.left + 8 ? bounds.left - viewport.left - 8 : bounds.right - viewport.right + 8
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
    container.scrollBy?.({ left, behavior: reduced ? "auto" : "smooth" })
  }, [])

  useEffect(() => {
    if (activeIndex >= 0 && selectedStageId === null && !scrollRef.current?.contains(document.activeElement)) {
      revealStep(activeIndex, true)
    }
  }, [activeIndex, selectedStageId, revealStep])

  const scrollByStep = (direction: -1 | 1) => {
    const el = scrollRef.current
    if (!el) return
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
    el.scrollBy?.({ left: direction * el.clientWidth * 0.6, behavior: reduced ? "auto" : "smooth" })
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % ordered.length
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + ordered.length) % ordered.length
    else if (e.key === "Home") nextIdx = 0
    else if (e.key === "End") nextIdx = ordered.length - 1
    if (nextIdx !== null) {
      e.preventDefault()
      const target = stepRefs.current[nextIdx]
      target?.focus({ preventScroll: true })
      revealStep(nextIdx)
    }
  }

  const selectedEntry = selectedStageId ? ordered.find(o => o.meta.id === selectedStageId) ?? null : null
  const format = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })

  return (
    <section
      className="lrw-stepper-shell"
      aria-label={isThai ? "ขั้นตอนการทำงานของ AI Architect" : "AI Architect Pipeline Stepper"}
    >
      <div className="lrw-stepper-viewport">
        {canScrollLeft && (
          <button
            type="button"
            className="lrw-stepper-nav lrw-stepper-nav-prev"
            aria-label={isThai ? "เลื่อนดูขั้นตอนก่อนหน้า" : "Scroll to previous stages"}
            onClick={() => scrollByStep(-1)}
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
        )}

        <div ref={scrollRef} className="lrw-stepper-scroll" tabIndex={-1}>
          <div className="lrw-stepper-track-wrap">
            {/* Single unified continuous track connecting node centers */}
            <div className="lrw-stepper-track" aria-hidden="true">
              <div
                className="lrw-stepper-track-fill"
                data-active={activeIndex >= 0 || undefined}
                style={{ width: `${trackProgressPct}%` }}
              />
            </div>

            <ol className="lrw-stepper" role="list">
              {ordered.map(({ meta, stage }, idx) => {
                const isActive = idx === activeIndex
                const isSelected = selectedStageId === meta.id
                const Icon =
                  stage.status === "completed" ? Check
                    : isInProgress(stage.status) ? LoaderCircle
                      : stage.status === "paused" ? PauseCircle
                        : stage.status === "blocked" ? ShieldAlert
                          : stage.status === "failed" || stage.status === "completed_with_gaps" ? AlertCircle
                            : Circle
                return (
                  <li key={meta.id} className="lrw-step-item" data-status={stage.status} data-selected={isSelected || undefined}>
                    <button
                      ref={el => { stepRefs.current[idx] = el }}
                      type="button"
                      className="lrw-step-btn"
                      aria-expanded={isSelected}
                      aria-current={isActive ? "step" : undefined}
                      onKeyDown={e => handleKeyDown(e, idx)}
                      onClick={event => {
                        detailTrigger.current = event.currentTarget
                        setSelectedStageId(prev => prev === meta.id ? null : meta.id)
                      }}
                    >
                      <span className="lrw-step-node" data-status={stage.status} data-active={isActive || undefined}>
                        <Icon
                          size={14}
                          aria-hidden="true"
                          className={
                            isActive ? "lrw-spin"
                              : stage.status === "completed" ? "lrw-check-pop"
                                : undefined
                          }
                        />
                      </span>
                      <span className="lrw-step-label">{isThai ? meta.shortTh : meta.shortEn}</span>
                      <span className="lrw-step-sub">{STATUS_LABEL[stage.status]?.[isThai ? "th" : "en"] ?? stage.status}</span>
                    </button>
                  </li>
                )
              })}
            </ol>
          </div>
        </div>

        {canScrollRight && (
          <button
            type="button"
            className="lrw-stepper-nav lrw-stepper-nav-next"
            aria-label={isThai ? "เลื่อนดูขั้นตอนถัดไป" : "Scroll to next stages"}
            onClick={() => scrollByStep(1)}
          >
            <ChevronRight size={16} aria-hidden="true" />
          </button>
        )}
      </div>

      {selectedEntry && (
        <div className="lrw-stage-drawer" role="region" aria-label={isThai ? selectedEntry.meta.labelTh : selectedEntry.meta.labelEn}>
          <div className="lrw-stage-drawer-head">
            <div className="flex flex-wrap items-center gap-2">
              <strong>{isThai ? selectedEntry.meta.labelTh : selectedEntry.meta.labelEn}</strong>
              <span className="lrw-badge" data-status={selectedEntry.stage.status}>
                {STATUS_LABEL[selectedEntry.stage.status]?.[isThai ? "th" : "en"] ?? selectedEntry.stage.status}
              </span>
            </div>
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted/60 hover:text-foreground"
              onClick={() => { setSelectedStageId(null); detailTrigger.current?.focus() }}
            >
              <X size={13} aria-hidden="true" />
              {isThai ? "ปิด" : "Close"}
            </button>
          </div>
          {selectedEntry.stage.summary ? (
            <p className="mt-1.5 text-sm leading-relaxed">{selectedEntry.stage.summary}</p>
          ) : (
            <p className="mt-1.5 text-xs text-muted-foreground">
              {isThai ? "ขั้นตอนนี้ยังไม่ได้เริ่มทำงานหรือยังไม่มีผลลัพธ์" : "This stage has not produced output yet."}
            </p>
          )}
          <div className="lrw-stage-drawer-meta">
            {(selectedEntry.stage.provider || selectedEntry.stage.model) && (
              <span>{[selectedEntry.stage.provider, selectedEntry.stage.model].filter(Boolean).join(" / ")}</span>
            )}
            {formatDuration(selectedEntry.stage.started_at, selectedEntry.stage.completed_at) && (
              <span>{formatDuration(selectedEntry.stage.started_at, selectedEntry.stage.completed_at)}</span>
            )}
            {typeof selectedEntry.stage.token_usage?.input_tokens === "number" && (
              <span>
                Tokens: {format.format(Number(selectedEntry.stage.token_usage.input_tokens))} in /{" "}
                {format.format(Number(selectedEntry.stage.token_usage.output_tokens ?? 0))} out
              </span>
            )}
            {selectedEntry.stage.items_processed > 0 && (
              <span>{isThai ? `ประมวลผล ${selectedEntry.stage.items_processed} รายการ` : `${selectedEntry.stage.items_processed} item(s)`}</span>
            )}
            {selectedEntry.stage.retry_count > 0 && (
              <span>{isThai ? `ลองใหม่ ${selectedEntry.stage.retry_count} ครั้ง` : `${selectedEntry.stage.retry_count} retry(s)`}</span>
            )}
          </div>
          {selectedEntry.stage.output_snapshot && Object.keys(selectedEntry.stage.output_snapshot).length > 0 && (
            <details className="mt-2 text-xs">
              <summary className="cursor-pointer font-medium">{isThai ? "ผลของขั้นตอน" : "Stage output"}</summary>
              <pre className="mt-1 whitespace-pre-wrap break-all rounded-md bg-muted p-2">{JSON.stringify(selectedEntry.stage.output_snapshot, null, 2)}</pre>
            </details>
          )}
          {selectedEntry.stage.retry_history.length > 0 && (
            <div className="mt-2 rounded-lg border border-border bg-muted/25 px-3 py-2 text-xs">
              <p className="font-semibold text-muted-foreground">
                {isThai ? "ประวัติการลองใหม่และกู้คืน (Retry History)" : "Retry & Recovery History"}
              </p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {selectedEntry.stage.retry_history.map((r, i) => (
                  <li key={i}>
                    Attempt #{r.attempt}{formatClock(r.at, i18n.language) ? ` (${formatClock(r.at, i18n.language)})` : ""}: {r.reason}
                    {r.truncated ? " [Truncation Recovery]" : ""}
                    {r.failover_from ? ` [Failover: ${r.failover_from} → ${r.model}]` : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {selectedEntry.stage.error_details && (
            <p role="alert" className="mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {String(selectedEntry.stage.error_details.message ?? selectedEntry.stage.error_details.code ?? "Stage halted")}
            </p>
          )}
          {selectedEntry.stage.status === "failed" && resumable && onRetryStage && (
            <div className="mt-2.5">
              <Button size="sm" variant="outline" disabled={actionBusy} onClick={() => onRetryStage(selectedEntry.meta.id)}>
                <RotateCcw size={13} />{isThai ? "ลองขั้นนี้ใหม่" : "Retry this stage"}
              </Button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
