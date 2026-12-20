import { useId, useRef, type CSSProperties, type PointerEvent } from "react"

import type { CoreState } from "@/components/intelligence-core"
import { isMotionReduced } from "./preferences"
import { useMotionVisibility } from "./visibility"

const fragments = [
  [-102, -55, 58, 45, 0], [98, -63, -41, 55, 120], [-104, 42, 49, -28, 250],
  [114, 29, -53, -18, 380], [2, 75, 9, -41, 520], [1, -74, -16, 34, 690],
]
const specks = [[50,44],[255,45],[278,117],[29,153],[111,175],[210,169],[69,101],[233,85]] as const
const varied = (delay: number, x = 0, y = 0) =>
  ({ "--art-delay": `${delay}ms`, "--art-x": `${x}px`, "--art-y": `${y}px` }) as CSSProperties

function trackHero(event: PointerEvent<SVGSVGElement>) {
  if (event.pointerType !== "mouse" || isMotionReduced()) return
  const scene = event.currentTarget
  const box = scene.getBoundingClientRect()
  scene.style.setProperty("--hero-x", `${(event.clientX - box.left - box.width / 2) * .075}px`)
  scene.style.setProperty("--hero-y", `${(event.clientY - box.top - box.height / 2) * .075}px`)
}

export function HomeBloom() {
  const id = useId()
  const ref = useRef<SVGSVGElement>(null)
  useMotionVisibility(ref)
  return <svg ref={ref} className="creative-scene home-bloom" data-motion-scene="bloom" viewBox="0 0 320 212"
    width="320" height="212" aria-hidden="true" onPointerMove={trackHero} onPointerLeave={event => {
      event.currentTarget.style.removeProperty("--hero-x")
      event.currentTarget.style.removeProperty("--hero-y")
    }}>
    <defs>
      <linearGradient id={id} x2="88%" y2="82%"><stop stopColor="#7872f5" /><stop offset=".58" stopColor="#595ade" /><stop offset="1" stopColor="#14b8a6" /></linearGradient>
      <linearGradient id={`${id}-light`} x2="95%" y2="82%"><stop stopColor="#14b8a6" stopOpacity=".52" /><stop offset="1" stopColor="#786cf9" stopOpacity=".06" /></linearGradient>
    </defs>
    <g className="home-bloom-parallax">
      <path className="home-bloom-fluid creative-loop" d="M58 105C62 62 106 39 159 43S263 54 270 106 213 168 163 170 50 157 58 105Z" fill={`url(#${id}-light)`} />
      <path className="home-bloom-field creative-loop" d="M48 117Q100 40 176 83T280 94M54 142Q118 64 180 116T273 117" fill="none" stroke="currentColor" strokeWidth="1" strokeOpacity=".34" />
      <g className="home-bloom-shape creative-loop" transform="translate(161 108)">
        <path d="M-4-48C18-55 39-29 42-9S56 27 33 42 4 45-14 41-52 34-49 13-25-39-4-48Z" fill={`url(#${id})`} fillOpacity=".79" />
        <path d="M-13-30Q25-41 30-6T5 30-31 6-13-30Z" fill="none" stroke="#a8fff0" strokeOpacity=".72" />
        <circle cx="0" cy="0" r="7" fill="#effefb" fillOpacity=".88" />
      </g>
      {fragments.slice(0,4).map(([x,y], i) => <g className="home-float creative-loop" key={i} style={varied(-i*870, i%2 ? -12 : 11, i%2 ? 12 : -13)}>
        <path d={`M${160+x} ${108+y-8}l8 8-8 8-8-8Z`} fill={i%2 ? "#30cabb" : "#8679ff"} fillOpacity=".76" />
      </g>)}
      {specks.map(([x,y], i) => <path key={x} className="home-spark creative-loop creative-extra" style={varied(-i*440)}
        d={`M${x-4} ${y}h8m-4-4v8`} fill="none" stroke={i%3 ? "#aaa0ff" : "#50ddca"} strokeWidth="1.5" strokeLinecap="round" />)}
    </g>
  </svg>
}

export function ChatRibbon({ state = "idle" }: { state?: CoreState }) {
  const ref = useRef<SVGSVGElement>(null)
  const id = useId()
  useMotionVisibility(ref)
  return <svg ref={ref} className="creative-scene chat-ribbon" data-motion-scene="ribbon" data-scene-state={state}
    width="176" height="130" viewBox="0 0 176 130" aria-hidden="true">
    <defs><linearGradient id={id}><stop stopColor="#7970f5" /><stop offset="1" stopColor="#16b9a8" /></linearGradient></defs>
    <path className="chat-ribbon-back creative-loop" d="M14 70C40 26 57 115 86 77S116 23 163 63" fill="none" stroke={`url(#${id})`} strokeOpacity=".23" strokeWidth="17" strokeLinecap="round" />
    <path className="chat-ribbon-wave creative-loop" d="M14 70C40 26 57 115 86 77S116 23 163 63" fill="none" stroke={`url(#${id})`} strokeWidth="6" strokeLinecap="round" />
    {[48,84,122].map((x,i) => <circle key={x} className="chat-ribbon-dot creative-loop" style={varied(-i*230)}
      cx={x} cy={i === 1 ? 44 : 60} r={i === 1 ? 7 : 4} fill={i === 2 ? "#16b9a8" : "#8278f7"} />)}
    <path className="chat-ribbon-tail creative-extra" d="M109 104q18-3 27-14" fill="none" stroke="currentColor" strokeOpacity=".35" strokeWidth="2" strokeLinecap="round" />
  </svg>
}

export function ArchitectAssembly({ state }: { state: CoreState }) {
  const ref = useRef<SVGSVGElement>(null)
  const id = useId()
  useMotionVisibility(ref)
  return <svg ref={ref} className="creative-scene architect-assembly" data-motion-scene="assembly" data-scene-state={state}
    width="240" height="240" viewBox="0 0 300 257" aria-hidden="true">
    <defs>
      <linearGradient id={id} x2="100%" y2="100%"><stop stopColor="#8d80fc" /><stop offset="1" stopColor="#18b7a5" /></linearGradient>
      <pattern id={`${id}-grid`} width="17" height="17" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="currentColor" opacity=".22" /></pattern>
    </defs>
    <rect x="17" y="15" width="266" height="227" rx="20" fill={`url(#${id}-grid)`} />
    <path className="assembly-lens creative-loop" d="M78 129 150 72l73 57-73 56Z" fill={`url(#${id})`} fillOpacity=".21" stroke={`url(#${id})`} strokeOpacity=".84" />
    <path className="assembly-layer creative-loop" d="M78 129 150 72l73 57-73 56Z" fill="none" stroke={`url(#${id})`} strokeWidth="1" strokeOpacity=".45" />
    <g transform="translate(150 128)">
      {fragments.map(([x,y,dx,dy,delay],i) => <g key={delay}>
        <path className="assembly-seam creative-loop" style={varied(delay)} d={`M${x} ${y}Q${x*.34} ${y*.7} 0 0`}
          pathLength="1" fill="none" stroke={`url(#${id})`} strokeWidth="1.5" />
        <g className="assembly-fragment creative-loop" style={varied(delay,dx,dy)}>
          <path d={`M${x} ${y-12}l12 6v12l-12 6-12-6v-12Z`} fill="#8076ef" fillOpacity={i%2 ? ".31" : ".56"}
            stroke={i%2 ? "#2fc7b6" : "#a89dff"} strokeWidth="1.3" />
          <circle cx={x} cy={y} r="2.6" fill={i%2 ? "#45d3bc" : "#b0a6ff"} />
        </g>
      </g>)}
      <path className="assembly-kernel creative-loop" d="M0-22 23 0 0 22-23 0Z" fill={`url(#${id})`} strokeWidth="2" stroke="#b5ffee" />
    </g>
    {specks.slice(0,6).map(([x,y],i) => <circle key={x} className="assembly-dust creative-loop creative-extra" style={varied(i*95, (150-x)*.6, (130-y)*.6)}
      cx={x} cy={y + (i%2 ? 20 : 4)} r={i%2 ? 2 : 3} fill={i%2 ? "#3ed9bd" : "#a299ff"} />)}
    {(state === "completed" || state === "failed") && <path className="scene-verdict" data-outcome={state} transform="translate(150 128)"
      d={state === "completed" ? "M-9 0-3 6 10-7" : "M-7-7 7 7M7-7-7 7"} />}
  </svg>
}

export function DiscoveryScanner({ state, running, fraction }: { state: CoreState; running: boolean; fraction?: number }) {
  const ref = useRef<SVGSVGElement>(null)
  const id = useId()
  useMotionVisibility(ref, running)
  const outcome = state === "completed" || state === "failed"
  return <svg ref={ref} className="creative-scene discovery-scanner" data-motion-scene="scanner" data-scene-state={state}
    data-scanning={running} width="230" height="230" viewBox="0 0 250 250" aria-hidden="true">
    <defs>
      <clipPath id={id}><rect x="37" y="35" width="176" height="177" rx="17" /></clipPath>
      <pattern id={`${id}-grid`} width="16" height="16" patternUnits="userSpaceOnUse">
        <path d="M0 16V0H16" fill="none" stroke="currentColor" strokeOpacity=".2" />
      </pattern>
      <linearGradient id={`${id}-beam`} x2="0%" y2="100%"><stop stopColor="#19c5b4" stopOpacity="0"/><stop offset="1" stopColor="#19c5b4" stopOpacity=".52"/></linearGradient>
    </defs>
    <rect x="37" y="35" width="176" height="177" rx="17" fill={`url(#${id}-grid)`} stroke="currentColor" strokeOpacity=".5"/>
    <g clipPath={`url(#${id})`}>
      <g className="scanner-carriage creative-loop">
        <path className="scanner-layer creative-loop creative-extra" d="M76 145l49-25 49 25-49 25Z" fill="#8175f6" fillOpacity=".24" stroke="#9185ff" />
        <path d="M76 126l49-27 49 27-49 28Z" fill="#18b7a5" fillOpacity=".2" stroke="#18b7a5" />
        <path d="M76 106l49-27 49 27-49 28Z" fill="#8175f6" fillOpacity=".4" stroke="#a398ff" />
      </g>
      <g className="scanner-beam creative-loop">
        <path d="M39 65h172v37H39Z" fill={`url(#${id}-beam)`} />
        <path d="M39 103h172" stroke="#33d7c3" strokeWidth="2" />
      </g>
    </g>
    <path className="scanner-corners creative-loop" d="M55 65V53h14m112 0h14v12M55 184v12h14m112 0h14v-12" fill="none" stroke="currentColor" strokeWidth="2" />
    {fraction !== undefined && <><path d="M49 224h152" className="scanner-rail" pathLength="1" />
      <path d="M49 224h152" className="scanner-measure" pathLength="1" strokeDasharray="1" strokeDashoffset={1 - Math.min(1, Math.max(0, fraction))} /></>}
    {outcome && <g className="scanner-outcome"><circle cx="125" cy="112" r="24" fill="var(--card)" />
      <path className="scene-verdict" data-outcome={state} transform="translate(125 112)"
        d={state === "completed" ? "M-9 0-3 6 10-7" : "M-7-7 7 7M7-7-7 7"} /></g>}
  </svg>
}
