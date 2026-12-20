import { useRef, type CSSProperties } from "react"
import { useMotionVisibility } from "@/components/motion/visibility"

export type Technology = "neural" | "circuit" | "layers" | "signal" | "telemetry" | "archive"

interface Design {
  traces: string[]
  nodes: [number, number][]
  plates?: string[]
}
const designs: Record<Technology, Design> = {
  neural: {
    traces: ["M8 49Q35 48 53 24T106 29", "M26 66Q43 68 53 51T82 43Q101 44 119 18", "M53 24Q63 25 82 43T108 65"],
    nodes: [[8,49],[26,66],[53,24],[53,51],[82,43],[106,29],[119,18],[108,65]],
  },
  circuit: {
    traces: ["M8 26h26l14 13h36l18-15h18", "M8 57h28l16-13h40l16 12h16", "M52 65v-9m25-32v12"],
    nodes: [[8,26],[120,24],[8,57],[124,56],[52,65],[77,24]],
    plates: ["M53 28h27l10 10v9l-9 9H53l-10-9V38Z"],
  },
  layers: {
    traces: ["M26 53 65 73l39-20M26 45 65 65l39-20", "M11 27h17m76-1h15M34 14l10 5m45-1 10-5"],
    nodes: [[11,27],[119,26],[34,14],[99,13]],
    plates: ["M28 38 65 20l38 18-38 19Z","M44 35 65 25l21 10-21 11Z"],
  },
  signal: {
    traces: ["M7 39h25l13-12h35l16 15h28", "M7 54h38l10-10h23l15 12h31", "M26 20v8m74 29v12"],
    nodes: [[7,39],[7,54],[124,42],[124,56],[26,20],[100,69]],
    plates: ["M56 29h21l10 10-10 11H56L45 39Z"],
  },
  telemetry: {
    traces: ["M8 49h22l10-15 12 24 16-37 13 21 10-10h33", "M8 62h116M17 20v26m92-1v17"],
    nodes: [[8,49],[68,21],[124,32],[17,20],[109,62]],
    plates: ["M39 44h15v16H39ZM60 31h15v29H60ZM81 48h15v12H81Z"],
  },
  archive: {
    traces: ["M10 25h23v-8h53l12 12h21", "M10 61h30l9-10h39l11 10h20", "M54 29h31m-31 9h22"],
    nodes: [[10,25],[10,61],[119,29],[119,61],[98,29]],
    plates: ["M43 21h37l12 12v18H43Z","M49 50v8h49V39"],
  },
}

function motif(seed: string) {
  let value = 0
  for (const character of seed) value = (value * 33 + character.charCodeAt(0)) >>> 0
  return value
}

export function TechnologyArt({ kind, location, seed = "", ambient = false, className = "" }: {
  kind: Technology
  location: string
  seed?: string
  ambient?: boolean
  className?: string
}) {
  const { traces, nodes, plates } = designs[kind]
  const ref = useRef<SVGSVGElement>(null)
  useMotionVisibility(ref, ambient)
  const hash = motif(seed)
  return <svg ref={ref} className={`technology-art ${className}`} data-tech-art={location} data-tech-kind={kind}
    data-tech-ambient={ambient || undefined} data-motif={hash % 4}
    viewBox="0 0 132 80" width="132" height="80" aria-hidden="true" focusable="false"
    style={{ "--tech-phase": `${-(hash % 2900)}ms` } as CSSProperties}>
    <g className="tech-foundation">
      {plates?.map(plate => <path key={plate} d={plate} className="tech-plate" />)}
      {traces.map(trace => <path key={trace} d={trace} className="tech-trace" />)}
      {nodes.map(([x,y], index) => <circle key={x + ':' + y} cx={x} cy={y}
        r={index === hash % nodes.length ? 3.4 : 1.9} className="tech-junction" />)}
    </g>
    <path d={traces[0]} pathLength="100" className="tech-packet" />
    <path d="M112 45h8m-4-4v8M17 12h6m-3-3v6" className="tech-spark" />
  </svg>
}

export function technologyForPath(pathname: string): Technology {
  const page = pathname.split("/")[1]
  if (page === "chat" || page === "providers") return "signal"
  if (page === "executions" || page === "runs" || page === "system-health") return "telemetry"
  if (page === "tools" || page === "settings" || page === "secrets" || pathname.endsWith("/build") || pathname.endsWith("/visual")) return "circuit"
  if (page === "templates" || page === "learning" || page === "apps") return "layers"
  if (page === "users" || page === "account" || page === "security-events" || page === "getting-started") return "archive"
  return "neural"
}
