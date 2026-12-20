import { useRef, type CSSProperties } from "react"
import { useMotionVisibility } from "./visibility"

type SignalState = "idle" | "active" | "success" | "error" | "waiting"

export function ConnectionSignal({ state = "idle", small = false }: { state?: SignalState; small?: boolean }) {
  const ref = useRef<SVGSVGElement>(null)
  useMotionVisibility(ref, state === "active" || state === "idle")
  return <svg ref={ref} className="creative-scene connection-signal" data-motion-scene="signal" data-scene-state={state}
    data-small={small} width={small ? 30 : 170} height={small ? 20 : 130} viewBox="0 0 180 110" aria-hidden="true">
    <path className="signal-circuit" d="M35 54h21l16-16h35l16 16h23M36 66h29l11 11h30l12-11h28M90 38V22m0 55v14" />
    <path className="signal-message creative-loop" d="M34 54h22l16-16h35l16 16h23" />
    <path className="signal-message signal-reply creative-loop creative-extra" d="M147 66h-29l-12 11H76L65 66H34" />
    <path className="signal-left creative-loop" d="M34 39l15 16-15 16-15-16Z" />
    <path className="signal-right creative-loop" d="M146 39l15 16-15 16-15-16Z" />
    <path className="signal-echo creative-loop creative-extra" d="M34 31l23 24-23 24-23-24Z" />
    <path className="signal-echo signal-echo-right creative-loop creative-extra" d="M146 31l23 24-23 24-23-24Z" />
    {state === "success" && <path className="scene-verdict" data-outcome="completed" d="M82 58l6 6 11-12" />}
    {state === "error" && <path className="scene-verdict" data-outcome="failed" d="M84 54l12 12m0-12-12 12" />}
  </svg>
}

export function ChatProcessing({ waiting, streaming }: { waiting: boolean; streaming: boolean }) {
  const ref = useRef<HTMLSpanElement>(null)
  useMotionVisibility(ref, !waiting)
  return <span className="creative-chat-beat" ref={ref} data-scene-state={waiting ? "waiting" : streaming ? "processing" : "thinking"} aria-hidden="true">
    {[0,1,2].map(i => <i key={i} className="creative-loop" style={{ "--art-delay": `${-i*155}ms` } as CSSProperties} />)}
  </span>
}

export function ToolMotion({ kind, active = false }: { kind: "mcp" | "http" | "artifact"; active?: boolean }) {
  const ref = useRef<SVGSVGElement>(null)
  useMotionVisibility(ref, active)
  return <svg ref={ref} className="tool-motion" data-tool-motion={kind} data-active={active} width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
    {kind === "mcp" ? <>
      <path className="tool-link" d="M6 5 12 12l6-7m-6 7v7" />
      <circle className="tool-radar creative-loop" cx="12" cy="12" r="5.5" />
      <circle className="tool-port" cx="6" cy="5" r="2" /><circle className="tool-port" cx="18" cy="5" r="2" />
      <circle className="tool-port" cx="12" cy="19" r="2" /><circle cx="12" cy="12" r="2" />
    </> : kind === "artifact" ? <>
      <path className="tool-link tool-paper" d="M6 4h10l3 3v13H6Zm9 0v5h4M9 13h7m-7 3h5" />
      <path className="tool-link tool-paper-back" d="M4 17H2V2h12" />
    </> : <>
      <path className="tool-link" d="m7 6-5 6 5 6m10-12 5 6-5 6m-4-14-2 16" />
      <path className="tool-cursor creative-loop" d="M9 12h6" />
    </>}
  </svg>
}

export function CompletionBurst() {
  return <svg className="creative-celebration creative-extra" aria-hidden="true" viewBox="0 0 32 32">
    {[[8,5],[17,3],[26,7],[29,16],[24,25],[13,29],[4,22],[3,12]].map(([x,y],i) =>
      <circle key={x} cx="16" cy="16" r={i%2 ? "1" : "1.5"} style={{ "--art-x": `${x-16}px`, "--art-y": `${y-16}px`, "--art-delay": `${(i%3)*25}ms` } as CSSProperties} />)}
  </svg>
}

export function HealthSignal({ available }: { available: boolean }) {
  return <svg className="health-signal" data-available={available} width="52" height="18" viewBox="0 0 52 18" aria-hidden="true">
    <path pathLength="1" d={available ? "M0 11h12l4-4 5 6 6-11 5 12 4-5h16" : "M0 11h18m5 0h9m6 0h14"} />
  </svg>
}
