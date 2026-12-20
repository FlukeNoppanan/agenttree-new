import { useId } from "react"

type OrbitVariant = "constellation" | "generation" | "scan" | "emblem"

/** Decorative brand geometry. Job state and run facts are provided separately by the caller. */
export function OrbitArt({ variant = "constellation", active = false, className }: {
  variant?: OrbitVariant
  active?: boolean
  className?: string
}) {
  const id = useId()
  const nodes = [[62, 112], [119, 54], [222, 44], [284, 106], [259, 184], [105, 195]] as const
  return (
    <svg className={`orbit-art ${className ?? ""}`} data-variant={variant} data-active={active || undefined}
      viewBox="0 0 344 240" aria-hidden="true" focusable="false">
      <defs>
        <pattern id={id} width="13" height="13" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="1" fill="currentColor" opacity=".24" />
        </pattern>
      </defs>
      {variant !== "emblem" && <rect x="10" y="8" width="324" height="224" rx="40" fill={`url(#${id})`} />}
      <g className="orbit-tracks" fill="none" stroke="currentColor">
        <ellipse cx="172" cy="120" rx="152" ry="59" transform="rotate(-20 172 120)" />
        <ellipse cx="172" cy="120" rx="151" ry="62" transform="rotate(23 172 120)" />
        <circle cx="172" cy="120" r="98" strokeDasharray="2 6" />
      </g>
      <g className="orbit-core">
        <path d="M172 54c9 47 19 58 65 66-46 9-56 19-65 66-8-47-18-57-65-66 47-8 57-19 65-66Z" fill="var(--orbit-core, #D6F76B)" />
        <circle cx="172" cy="120" r="15" fill="var(--orbit-ink, #242232)" />
        <path d="M162 120h20m-10-10v20" stroke="var(--orbit-core, #D6F76B)" strokeWidth="2" strokeLinecap="round" />
      </g>
      <g className="orbit-satellites">
        {nodes.map(([x,y], index) => <g key={x}>
          <circle cx={x} cy={y} r={index % 2 ? 12 : 9} fill={index % 3 === 0 ? "var(--orbit-secondary, #FFAD99)" : "var(--orbit-node, #F4E8FF)"} />
          {index % 2 === 1 && <path d={`M${x-4} ${y}h8m-4-4v8`} stroke="var(--orbit-ink, #242232)" strokeWidth="1.5" />}
        </g>)}
      </g>
      {variant === "scan" && <path className="orbit-sweep" d="M43 120H301" stroke="var(--orbit-core, #D6F76B)" strokeWidth="2" strokeLinecap="round" />}
    </svg>
  )
}

export function TeamGlyph({ managers = 0, specialists = 0 }: { managers?: number; specialists?: number }) {
  const managerTotal = Math.min(5, managers)
  const specialistTotal = Math.min(9, specialists)
  return (
    <svg className="team-glyph approved-team-glyph" viewBox="0 0 220 83" aria-hidden="true">
      <circle className="team-glyph-root" cx="110" cy="15" r="6.5" fill="#6366f1" />
      <circle cx="110" cy="15" r="2.5" fill="white" />
      {Array.from({ length: managerTotal }, (_, index) => {
        const x = 110 + (index - (managerTotal - 1) / 2) * 24
        return <g key={x} className="team-glyph-manager"><path pathLength="1" d={`M110 21C110 28 ${x} 28 ${x} 38`} fill="none" /><rect x={x - 4.5} y="37" rx="2.5" width="9" height="9" fill="#14b8a6" /></g>
      })}
      {Array.from({ length: specialistTotal }, (_, index) => {
        const x = 110 + (index - (specialistTotal - 1) / 2) * 18
        return <circle key={x} className="team-glyph-specialist" cx={x} cy="67" r="4" fill={index % 2 ? "#6366f1" : "#e15b48"} />
      })}
    </svg>
  )
}
