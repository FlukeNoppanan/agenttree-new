import { ChartNoAxesCombined, ListTodo } from "lucide-react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { MonitorPanel } from "@/components/monitor/monitor-visuals"
import { STEPPER_STAGES } from "@/components/tree/learning-workspace-stepper"
import type { OperationalSnapshot } from "@/lib/api"

type Monitor = NonNullable<OperationalSnapshot["monitor"]>
const runStates = ["completed", "failed", "cancelled"] as const

export function ObservedRunHistory({ sample, hours, loading, stale }: {
  sample?: Monitor["history"]; hours: string; loading: boolean; stale: boolean
}) {
  const { t, i18n } = useTranslation()
  const points = sample?.hours === Number(hours) ? sample.buckets : undefined
  const maximum = Math.max(1, ...(points ?? []).map(point => runStates.reduce((sum, key) => sum + point[key], 0)))
  const date = new Intl.DateTimeFormat(i18n.language, Number(hours) < 168
    ? { dateStyle: "short", timeStyle: "short" } : { dateStyle: "medium", timeZone: "UTC" })
  return <MonitorPanel id="run-history" title={t("observatory.history")} icon={<ChartNoAxesCombined size={19} />}>
    {sample?.duration_sample ? <p className="monitor-note">{t("globalProduct.executionTiming", {
      latency: sample.duration_ms?.p95, samples: sample.duration_sample,
    })}</p> : null}
    {points && points.length > 0 ? <>
      <ul className="monitor-history-legend">{runStates.map(key => <li key={key} data-history-state={key}>{t(`observatory.states.${key}`)}</li>)}</ul>
      <ol className="monitor-history-bars">{points.map(point => <li key={point.at}>
        <time dateTime={point.at}>{date.format(new Date(point.at))}</time>
        <div className="monitor-history-track" aria-hidden>
          {runStates.map(key => <span key={key} data-history-state={key} style={{ width: `${100 * point[key] / maximum}%` }} />)}
        </div>
        <span className="tabular-nums">{runStates.map(key => point[key].toLocaleString(i18n.language)).join(" / ")}</span>
      </li>)}</ol>
      {sample?.limited && <p className="monitor-note">{t("observatory.historyLimited")}</p>}
    </> : <p className="monitor-note">{t(loading && !points ? "common.loading" : points ? "observatory.noHistory" : "systemMonitor.unknown")}</p>}
    {stale && <p className="monitor-note">{t("monitor44.stale")}</p>}
  </MonitorPanel>
}

export function ObservedJobs({ monitor, stale, jobUrl, date }: {
  monitor?: Monitor | null; stale: boolean; jobUrl: (id: string) => string; date: (value: string) => string
}) {
  const { t, i18n } = useTranslation()
  const jobs = monitor?.jobs
  return <MonitorPanel id="observed-jobs" title={t("observatory.jobs")} icon={<ListTodo size={19} />}>
    {stale || !jobs ? <p className="monitor-note">{t(stale ? "monitor44.stale" : "systemMonitor.unknown")}</p> :
      jobs.length ? <ul className="monitor-job-list">{jobs.map(job => {
        const title = job.title || t(`observatory.kinds.${job.kind}`)
        const stage = STEPPER_STAGES.find(stage => stage.id === job.state)
        const status = stage ? (i18n.language.startsWith("th") ? stage.labelTh : stage.labelEn)
          : t(`observatory.states.${job.state}`, {defaultValue: t(`generation.${job.state}`, {defaultValue: t("observatory.states.running")})})
        return <li key={job.id}>
          <div><strong>{job.can_open ?
            <Link to={job.kind === "run" ? `/executions/${encodeURIComponent(job.id)}` : jobUrl(job.id)}>{title}</Link> : title}</strong>
          <p>{[job.provider, job.model].filter(Boolean).join(" · ")}</p></div>
          <span>{status}</span><time dateTime={job.started_at}>{date(job.started_at)}</time>
        </li>
      })}</ul> : <p className="monitor-note">{t("observatory.noJobs")}</p>}
  </MonitorPanel>
}
