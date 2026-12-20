import { useId, useRef } from "react"
import { useMotionVisibility } from "@/components/motion/visibility"

export type CoreState = "idle" | "thinking" | "generating" | "processing" | "waiting" | "retrying" | "recovering" | "completed" | "failed"

interface IntelligenceCoreProps {
  variant?: 'hero' | 'login' | 'chat' | 'architect' | 'qualification' | 'execution' | 'completion';
  size?: number;
  active?: boolean;
  state?: CoreState;
  className?: string;
}

export function IntelligenceCore({
  variant = 'hero',
  size = 240,
  active = true,
  state = "idle",
  className = '',
}: IntelligenceCoreProps) {
  const id = useId()
  const ref = useRef<SVGSVGElement>(null)
  const terminal = state === "completed" || state === "failed"
  const moving = active && !terminal
  useMotionVisibility(ref, moving)
  const showOuterOrbit = variant !== 'chat' || size > 120;
  const showBranching = variant === 'architect' || variant === 'hero' || variant === 'execution';

  return (
    <svg
      ref={ref}
      data-core-state={state}
      data-core-active={moving}
      width={size}
      height={size}
      viewBox="0 0 280 280"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={`approved-core ${className}`}
    >
      <defs>
        <radialGradient id={`coreGlow-${id}`} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#6366F1" stopOpacity="0.28" />
          <stop offset="55%" stopColor="#14B8A6" stopOpacity="0.12" />
          <stop offset="100%" stopColor="#E15B48" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`coreRing-${id}`} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#6366F1" />
          <stop offset="52%" stopColor="#14B8A6" />
          <stop offset="100%" stopColor="#E15B48" />
        </linearGradient>
      </defs>

      {/* Ambient field */}
      <circle cx="140" cy="140" r="126" fill={`url(#coreGlow-${id})`} />

      {/* Outer constellation orbit */}
      {showOuterOrbit && (
        <g className="core-ring core-ring-outer">
          <circle
            cx="140"
            cy="140"
            r="112"
            stroke="currentColor"
            strokeOpacity="0.14"
            strokeWidth="1"
            strokeDasharray="4 7"
          />
          <circle cx="140" cy="28" r="5" fill="#6366F1" />
          <circle cx="242" cy="186" r="4.5" fill="#14B8A6" />
          <circle cx="38" cy="186" r="4.5" fill="#E15B48" />
        </g>
      )}

      {/* Counter-rotating coordination ring */}
      <g className="core-ring core-ring-inner">
        <circle
          cx="140"
          cy="140"
          r="82"
          stroke={`url(#coreRing-${id})`}
          strokeOpacity="0.48"
          strokeWidth="1.5"
          strokeDasharray={variant === 'qualification' ? '14 8' : '40 12'}
        />
        <circle cx="222" cy="140" r="3.5" fill="#14B8A6" />
        <circle cx="58" cy="140" r="3.5" fill="#6366F1" />
      </g>

      {moving && size >= 100 && <g>
        <circle className="core-wave" cx="140" cy="140" r="76" strokeWidth="1.5" />
        <circle className="core-wave" cx="140" cy="140" r="76" strokeWidth="1" />
      </g>}
      {/* Organic branching intelligence geometry */}
      {showBranching && (
        <g stroke="currentColor" strokeOpacity="0.22" strokeWidth="1.4" strokeLinecap="round">
          <path d="M140 140 C140 98, 104 88, 86 64" />
          <path d="M140 140 C140 98, 176 88, 194 64" />
          <path d="M140 140 C102 152, 86 184, 72 206" />
          <path d="M140 140 C178 152, 194 184, 208 206" />
          <path d="M140 140 L140 222" />
          <circle className="core-spark" cx="86" cy="64" r="5" fill="#6366F1" stroke="none" />
          <circle cx="194" cy="64" r="5" fill="#14B8A6" stroke="none" />
          <circle cx="72" cy="206" r="4.5" fill="#E15B48" stroke="none" />
          <circle className="core-spark" cx="208" cy="206" r="4.5" fill="#6366F1" stroke="none" />
          <circle cx="140" cy="222" r="4.5" fill="#14B8A6" stroke="none" />
        </g>
      )}

      {/* Hexagonal core frame */}
      <g className="core-nucleus">
        <polygon
          points="140,88 185,114 185,166 140,192 95,166 95,114"
          stroke={`url(#coreRing-${id})`}
          strokeWidth="2.2"
          fill="currentColor"
          fillOpacity="0.04"
        />
        <polygon
          points="140,106 169,123 169,157 140,174 111,157 111,123"
          stroke="#14B8A6"
          strokeOpacity="0.65"
          strokeWidth="1.4"
          fill="none"
        />
        {/* Inner nucleus */}
        <circle cx="140" cy="140" r="14" fill={`url(#coreRing-${id})`} />
        {terminal ? <>
          <circle className="core-terminal-halo" key={state} cx="140" cy="140" r="23" strokeWidth="2" />
          <circle cx="140" cy="140" r="21" fill="var(--card)" />
          <path className="core-terminal" key={state + "-symbol"} d={state === "completed" ? "M131 140l6 6 12-13" : "M134 134l12 12m0-12-12 12"}
            strokeWidth="3.3" strokeLinecap="round" strokeLinejoin="round" />
        </> : <circle className="core-signal" cx="140" cy="140" r="5" fillOpacity="0.92" />}
      </g>
    </svg>
  );
}
