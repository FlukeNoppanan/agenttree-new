import { useRef, type CSSProperties } from "react"
import { useMotionVisibility } from "@/components/motion/visibility"

export function ActivityProgress({
  label,
  value,
  total,
  tone = "default",
}: {
  label: string
  value?: number
  total?: number
  tone?: "default" | "warning" | "danger" | "success"
}) {
  const ref = useRef<HTMLDivElement>(null)
  const knownTotal = Boolean(total && total > 0)
  const count = knownTotal && value != null ? Math.min(Math.max(0, value), total!) : undefined
  const progress = count === undefined ? 1 : count / total!
  useMotionVisibility(ref, count === undefined || progress === 0)
  return <div
    className="motion-progress-track"
    ref={ref}
    data-indeterminate={count === undefined}
    data-zero={count === 0}
    data-tone={tone}
  >
    <progress className="sr-only" aria-label={label} max={knownTotal ? total : undefined} value={count} />
    <span className="motion-progress-fill" aria-hidden="true" style={{ "--motion-progress": progress } as CSSProperties} />
  </div>
}
