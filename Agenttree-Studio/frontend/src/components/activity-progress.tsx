import { useRef, type CSSProperties } from "react"
import { useMotionVisibility } from "@/components/motion/visibility"

export function ActivityProgress({ label, value, total }: { label: string; value?: number; total?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const knownTotal = Boolean(total && total > 0)
  const count = knownTotal && value != null ? Math.min(Math.max(0, value), total!) : undefined
  useMotionVisibility(ref, count === undefined)
  return <div className="motion-progress-track" ref={ref} data-indeterminate={count === undefined}>
    <progress className="sr-only" aria-label={label} max={knownTotal ? total : undefined} value={count} />
    <span className="motion-progress-fill" aria-hidden="true" style={{ "--motion-progress": count === undefined ? 1 : count / total! } as CSSProperties} />
  </div>
}
