import { Waves } from "lucide-react"
import { useTranslation } from "react-i18next"
import { MonitorPanel } from "@/components/monitor/monitor-visuals"
import type { OperationalSnapshot } from "@/lib/api"

export function ProviderStability({ sample, stale }: {
  sample: NonNullable<OperationalSnapshot["monitor"]>["provider_history"]; stale: boolean
}) {
  const { t, i18n } = useTranslation()
  const number = new Intl.NumberFormat(i18n.language)
  const percent = new Intl.NumberFormat(i18n.language, { style: "percent", maximumFractionDigits: 1 })
  const top = Math.max(1, ...(sample?.families ?? []).map(item => Math.max(item.requests, item.completed + item.failed)))
  return <MonitorPanel id="provider-stability" title={t("globalProduct.stability")} icon={<Waves size={19} aria-hidden />}>
    <p className="monitor-note">{t("globalProduct.providerDefinition", { hours: sample?.hours ?? "—" })}</p>
    {stale && <p className="monitor-note">{t("monitor44.stale")}</p>}
    {!sample?.families.length ? <p className="monitor-note">{t(sample ? "globalProduct.noTraffic" : "systemMonitor.unknown")}</p> :
      <ul className="provider-stability-list">
        {sample.families.map(item => {
          const observed = item.completed + item.failed
          return <li key={item.family}>
            <div className="flex flex-wrap items-baseline justify-between gap-2"><h3>{item.family}</h3>
              <strong>{observed ? percent.format(item.completed / observed) : t("globalProduct.noOutcomes")}</strong></div>
            <div className="monitor-history-track" aria-hidden>
              <span data-history-state="completed" style={{ width: `${100 * item.completed / top}%` }} />
              <span data-history-state="failed" style={{ width: `${100 * item.failed / top}%` }} />
            </div>
            <p className="monitor-note">{t("globalProduct.providerCounts", {
              requests: number.format(item.requests), ok: number.format(item.completed),
              failed: number.format(item.failed), limit: number.format(item.rate_limits),
            })}</p>
            <p className="monitor-note">{t("globalProduct.providerTiming", {
              latency: item.duration_ms.p95 == null ? "—" : number.format(item.duration_ms.p95),
              samples: number.format(item.duration_sample), retries: number.format(item.retries),
            })}</p>
            {item.last_success && <p className="monitor-note">{t("globalProduct.lastSuccess")} · {new Date(item.last_success).toLocaleString(i18n.language)}</p>}
          </li>
        })}
      </ul>}
    {sample?.limited && <p className="monitor-note">{t("systemMonitor.truncated")}</p>}
  </MonitorPanel>
}
