import { WinterLoader, type winterScene } from "@/components/christmas/winter-art"
import { Check } from "lucide-react"
import { useRef, type ReactNode } from "react"
import { CompletionBurst } from "./creative-signals"
import { useMotionVisibility } from "./visibility"

export function MotionCheck() {
  return <span className="motion-check" aria-hidden="true"><Check strokeWidth={2.4} /><CompletionBurst /></span>
}

export function MotionWaves() {
  const ref = useRef<HTMLSpanElement>(null)
  useMotionVisibility(ref)
  return <span ref={ref} className="motion-waves" aria-hidden="true"><i /><i /><i /><i /><i /></span>
}

export function MotionLoading({ label, scene = "home" }: { label: ReactNode; scene?: ReturnType<typeof winterScene> }) {
  return <div className="motion-loading" role="status"><WinterLoader scene={scene} /><MotionWaves />{label}</div>
}
