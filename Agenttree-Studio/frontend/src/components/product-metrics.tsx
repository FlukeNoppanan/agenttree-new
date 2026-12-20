import type { ReactNode } from "react"

export function ProductMetrics({ entries, label }: {
  entries: readonly { label: string; value: ReactNode }[]
  label?: string
}) {
  return <dl className="product-metrics" aria-label={label}>
    {entries.map(entry => <div key={entry.label}><dt>{entry.label}</dt><dd>{entry.value}</dd></div>)}
  </dl>
}
