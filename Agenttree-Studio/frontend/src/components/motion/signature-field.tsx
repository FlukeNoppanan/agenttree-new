import { useRef, type CSSProperties } from "react"
import { useMotionVisibility } from "./visibility"

const nodes = [[20,62],[56,42],[89,21],[124,43],[158,23],[192,51],[228,33],[260,67]] as const
const paths = ["M20 62Q39 39 56 42T89 21T124 43T158 23T192 51T228 33T260 67","M56 42Q93 72 124 43Q151 13 192 51"]
const animatedHomes = new Set<string>()

export function SignatureField({ scene, repeat = false }: { scene: "awakening" | "assembly" | "organization" | "verification" | "runtime" | "guidance"; repeat?: boolean }) {
  const svg = useRef<SVGSVGElement>(null)
  useMotionVisibility(svg,repeat)
  return <svg ref={svg} viewBox="0 0 282 83" data-signature={scene} data-repeat={repeat}
    className="signature-field" aria-hidden="true" focusable="false" onAnimationStart={() => {
      if (scene === "awakening") animatedHomes.add(scene)
    }} data-play={scene !== "awakening" || !animatedHomes.has(scene)}>
    <g>{paths.map((path,index) => <path key={path} className="signature-filament" data-index={index} pathLength="1" d={path} />)}</g>
    <g>{nodes.map(([x,y],i) => <g key={x} transform={`translate(${x} ${y})`}>
      <g className="signature-piece" style={{"--piece-delay":`${i*44}ms`, "--piece-x":`${(i%2 ? 1 : -1)*(12+i%3*5)}px`, "--piece-y":`${i%3 ? 12 : -9}px`} as CSSProperties}>
        {i%3 ? <circle r={i%2 ? "3" : "2"} /> : <path d="M0-5 6 0 0 5-6 0Z" />}
      </g>
    </g>)}</g>
    <path className="signature-lamp" pathLength="100" d={paths[0]} />
  </svg>
}
