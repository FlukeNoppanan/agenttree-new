import { useId, useRef, useState, type CSSProperties } from "react"
import { useTranslation } from "react-i18next"
import { useMotionVisibility } from "@/components/motion/visibility"
import { WinterCharacter } from "./winter-character"
import { isChristmas, useAppearance } from "./appearance"

type Scene = "home" | "chat" | "workshop" | "proposal" | "library" | "teams" | "builder" | "playground" | "providers" | "qualification" | "runs" | "health" | "settings" | "login" | "research" | "recovery"

export function winterScene(path: string): Scene {
  if (/^\/(dashboard|workspace)$/.test(path) || path === "/") return "home"
  if (path === "/chat") return "chat"
  if (path === "/login") return "login"
  if (path === "/trees/new/architect") return "workshop"
  if (path === "/learning") return "library"
  if (/\/playground$|\/live$/.test(path)) return "playground"
  if (/\/build$|\/visual$/.test(path)) return "builder"
  if (/^\/(trees|templates|my-trees)(\/|$)/.test(path)) return "teams"
  if (path.endsWith("/qualification")) return "qualification"
  if (path === "/providers") return "providers"
  if (path === "/system-health") return "health"
  if (/^\/(executions|execution-trace|runs)(\/|$)/.test(path)) return "runs"
  return "settings"
}

export function WinterLights() {
  const seasonal = isChristmas(useAppearance("theme"))
  if (!seasonal) return null
  return <div className="winter-lights" aria-hidden="true">{Array.from({ length: 20 }, (_, i) =>
    <i key={i} style={{ "--light-index": i, "--light-color": ["#ffdb83", "#8ce0ff", "#ffaab7", "#9bf1cd"][i % 4] } as CSSProperties} />
  )}</div>
}

export function SantaHat() {
  const seasonal = isChristmas(useAppearance("theme"))
  if (!seasonal) return null
  return <svg className="winter-hat" viewBox="0 0 34 29" fill="none" aria-hidden="true">
    <path d="M3 21C7 10 8 2 18 3c4 0 7 3 12 9l-5 3-5-3 3 10Z" fill="#ed5267" stroke="#ff8c92" />
    <path d="M8 19q9-1 16 2l-1 5q-10-3-20 0l-1-4Z" fill="#fff3e7"/>
    <circle cx="29" cy="13" r="4" fill="#fff3e7"/>
  </svg>
}

function Star({ x, y, size }: { x: number; y: number; size: number }) {
  return <path className="winter-vector-star" fill="currentColor" transform={`translate(${x} ${y}) scale(${size / 8})`}
    d="M0-8 1.7-1.7 8 0 1.7 1.7 0 8-1.7 1.7-8 0-1.7-1.7Z" />
}

export function WinterGlyph({ scene, className = "" }: { scene: Scene; className?: string }) {
  const uid = useId()
  const routes = [[48,104],[75,40],[119,88],[145,28],[181,62],[222,31],[242,103],[184,133],[98,139],[49,145]]
  const chip = scene === "providers" || scene === "qualification" || scene === "settings"
  const gift = scene === "library" || scene === "workshop" || scene === "teams"
  const litAgents = scene === "home" || scene === "chat" || scene === "builder"
  const traveled = scene === "research" || scene === "recovery"
  const monitor = scene === "health" || scene === "runs" || scene === "playground"
  const color = `url(#${uid}-ice)`
  return <svg aria-hidden="true" viewBox="0 0 294 180" className={`winter-glyph ${className}`} fill="none" data-glyph={scene}>
    <defs>
      <linearGradient id={`${uid}-ice`} x1="30" y1="160" x2="259" y2="26" gradientUnits="userSpaceOnUse">
        <stop stopColor="#bda5ff" stopOpacity=".55"/><stop offset=".54" stopColor="#8ef4ef"/><stop offset="1" stopColor="#a1beff" stopOpacity=".54"/>
      </linearGradient>
      <radialGradient id={`${uid}-halo`}>
        <stop stopColor="#746be9" stopOpacity=".44"/><stop offset="1" stopColor="#655fec" stopOpacity="0"/>
      </radialGradient>
    </defs>
    <ellipse cx="146" cy="88" rx="135" ry="83" fill={`url(#${uid}-halo)`}/>
    <g stroke={color} strokeWidth=".8" opacity=".46">
      <ellipse cx="146" cy="90" rx="102" ry="55" transform="rotate(-15 146 90)"/>
      <ellipse cx="146" cy="90" rx="115" ry="66" transform="rotate(10 146 90)" strokeDasharray="3 6"/>
      <path d="m12 100 29-19h31m148 52h39l22-16M30 57h25l22-19m143 5h36l16 15"/>
    </g>
    {chip ? <g className="winter-glyph-core" stroke={color} strokeWidth="1.6">
      <rect x="110" y="50" width="72" height="72" rx="14" fill="#112344" />
      <rect x="118" y="58" width="56" height="56" rx="10" fill="#191c4e" strokeOpacity=".55" />
      <path d="M125 50V36h-15L99 25m47 25V32m19 18V32l12-12m5 47h17l16-11m-33 31h33l22-14m-55 29h10l19 20m-86 0v14l-14 12m34-26v26m21-26v14l10 12m-66-81H91L77 53m33 35H84L72 76m38 28H91l-18 15"/>
      <path d="m146 70 13 8v16l-13 8-13-8V78Z" fill="#448eb8" fillOpacity=".45"/>
      <path d="M146 75v22m-9-17 18 13m0-13-18 13m6-16 3 3 3-3m-11 8 4 1-1-4m13 3-4 1 1-4"/>
      <path d="M155 54q12-24 22-21 8 2 10 12l-5 1-4-3 3 12Z" fill="#e14e6b" stroke="#ffa5af"/>
      <path d="M154 52q13-3 27 2l-1 5q-14-3-28-2Z" fill="#fff5e5" stroke="none"/>
      <circle cx="187" cy="45" r="4" fill="#fff5e5" stroke="none"/>
    </g> : gift ? <g className="winter-glyph-core" stroke={color} strokeWidth="1.6" strokeLinejoin="round">
      <path d="m145 52 37 15v51l-37 20-35-19V68Z" fill="#19264c"/>
      <path d="m110 68 35 18 37-19m-37 19v52m-27-61v42l11 6V81l38-19m6 13v46"/>
      <path d="M145 67c-18-2-36-29-17-27 10 1 13 12 17 27 3-13 12-25 21-25 15 2 4 20-21 25Z" stroke="#ffdc97"/>
      <path d="m145 66 20 10m-20-10-16 13" stroke="#ffdc97"/>
      <path d="M106 98 87 91l-24 11v28l24 13 24-13m-48-28 24 12 18-10m-18 10v29M184 87l23-11 22 10v29l-22 12-21-12m21 12V97l22-11m-22 11-22-9" fill="#352a62" fillOpacity=".75"/>
    </g> : monitor ? <g className="winter-glyph-core" stroke={color} strokeWidth="1.5">
      <path d="M91 56h106l12 13v46l-13 13H94l-12-12V67Z" fill="#132846" />
      <path d="M93 81h105m-105 16h105m-105 16h105m-88-42v48m35-48v48m35-48v48" opacity=".43"/>
      <path d="M93 107h18l8-13 8 7 13-24 11 28 12-17 9 8 9-6h17" stroke="#a2f8df"/>
      <path d="M100 52V40h12m75 12V40h-12m-75 91v12h12m75-12v12h-12" stroke="#ffcf83"/>
    </g> : <g className="winter-glyph-core" stroke={color} strokeWidth="1.55">
      <path d="m49 104 26-64 44 48 26-60 36 34 41-31 20 72-58 30-65-45-21 51-49 6m26-105 70-12m36 34 61 41m-61-41-62 26-71 16m71-16 29 9 36 36m-36-36 33-35"/>
      <path d="M148 73 169 86v23l-21 13-21-13V86Z" fill="#4f439a" fillOpacity=".65"/>
      <path d="m148 81 14 8v16l-14 8-14-8V89Z" fill="#9c92ef" fillOpacity=".49"/>
      {traveled && <path className="winter-signal-trail" pathLength="1" stroke="#ffdda6" strokeWidth="2.8" strokeLinecap="round" d="M48 104 75 40 119 88 145 28 181 62 242 103 184 133 119 88 98 139"/>}
      <Star x={148} y={97} size={11}/>
    </g>}
    {routes.map(([x,y],i) => <g key={x} className="winter-glyph-node" style={{ "--node-index": i } as CSSProperties}>
      <circle cx={x} cy={y} r={i % 3 === 0 ? 9 : 5} fill={i % 3 === 0 ? "#8b82fa" : "#3acdd3"} opacity=".21"/>
      {litAgents && [1, 4, 6, 7].includes(i) ? <g transform={`translate(${x} ${y})`} stroke={i % 2 ? "#d5c2ff" : "#a6fff0"} strokeWidth="1.35">
        <path d="M-7-9V-11Q0-16 7-11V-9M0-14V-17" />
        <rect x="-12" y="-8" width="24" height="17" rx="6" fill={i % 2 ? "#3c2b77" : "#164d68"}/>
        <path d="M-5-1h.4m8.5 0h.4m-6.2 5q2.5 2 5 0" strokeLinecap="round"/>
      </g> : <circle cx={x} cy={y} r={i % 3 === 0 ? 3.5 : 2.4} fill={i % 3 === 0 ? "#e5dcff" : "#9ff8e5"}/>}
    </g>)}
    <g className="winter-vector-stars"><Star x={29} y={69} size={7}/><Star x={258} y={65} size={9}/><Star x={232} y={140} size={5}/><Star x={60} y={21} size={5}/><Star x={193} y={24} size={4}/></g>
  </svg>
}

export function WinterPageAccent({ scene }: { scene: Scene }) {
  const seasonal = isChristmas(useAppearance("theme"))
  const ref = useRef<HTMLDivElement>(null)
  const show = seasonal && !["home", "login", "chat", "workshop"].includes(scene)
  useMotionVisibility(ref, show)
  if (!show) return null
  return <div ref={ref} className="winter-page-accent" data-scene={scene} aria-hidden="true"><WinterGlyph scene={scene} /></div>
}

function Gift() {
  return <svg viewBox="0 0 46 43" fill="none" aria-hidden="true">
    <path d="M7 18h32v21a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2Z" fill="#653aa4" stroke="#c2abff"/>
    <path d="M5 15h36v8H5z" fill="#9164d5" stroke="#e2c8ff"/>
    <path d="M20 15h6v26h-6z" fill="#ffd07a"/>
    <path d="M23 15C5 7 14-3 20 6l3 9Zm0 0C41 7 32-3 26 6l-3 9Z" stroke="#ffda91" strokeWidth="2.4" strokeLinejoin="round"/>
    <path d="m12 31 1-2 1 2 2 1-2 1-1 2-1-2-2-1Zm19-2 1-2 1 2 2 1-2 1-1 2-1-2-2-1Z" fill="#ffdc9c"/>
  </svg>
}

export function WinterStage({ scene }: { scene: "home" | "login" | "chat" | "workshop" }) {
  const seasonal = isChristmas(useAppearance("theme"))
  const { t } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  const [wave, setWave] = useState(0)
  const [greet, setGreet] = useState(0)
  const [gift, setGift] = useState(false)
  useMotionVisibility(ref, seasonal)
  if (!seasonal) return null
  const grand = scene === "home" || scene === "login"
  return <div className="winter-stage" data-scene={scene} ref={ref} aria-hidden={scene === "home" ? undefined : true}>
    <div className="winter-stage-sky" />
    {grand && <img className="winter-garland" src="/christmas/garland.svg" alt="" />}
    {scene === "home" && <span className="winter-square-drift" aria-hidden="true" />}
    <WinterGlyph scene={scene} className="winter-stage-network" />
    {scene !== "chat" && <div className="winter-tree">
      <img src="/christmas/tree.webp" alt="" loading={grand ? "eager" : "lazy"} decoding="async"/>
      <span className="winter-tree-sparkles" aria-hidden="true"><i/><i/><i/><i/><i/><i/><i/></span>
      <svg className="winter-tree-trail" viewBox="0 0 240 367" aria-hidden="true">
        <path pathLength="1" d="M124 36C193 64 175 99 93 122C6 150 14 171 111 181C237 200 253 227 119 257C33 275 15 301 106 315C156 325 188 319 221 310"/>
      </svg>
    </div>}
    {scene === "home" ? <button className="winter-snowman winter-mascot-button" type="button" aria-label={t("christmas.greetSnowman")} onClick={() => setGreet(value => value + 1)}>
      <WinterCharacter key={greet} kind="snowman" reaction={greet > 0} />
    </button> : (grand || scene === "chat") && <div className="winter-snowman"><WinterCharacter kind="snowman" /></div>}
    {scene === "home" ? <>
      <button className="winter-santa winter-mascot-button" type="button" aria-label={t("christmas.wave")} onClick={() => setWave(value => value + 1)}>
        <WinterCharacter key={wave} kind="santa" reaction={wave > 0} />
      </button>
      <button className="winter-gift winter-mascot-button" type="button" aria-label={t("christmas.openGift")} aria-expanded={gift} onClick={() => setGift(value => !value)}><Gift /></button>
      {gift && <span className="winter-greeting" role="status">{t("christmas.greeting")}</span>}
    </> : scene === "login" && <div className="winter-santa"><WinterCharacter kind="santa" /></div>}
  </div>
}

export function WinterLoader({ scene }: { scene: Scene }) {
  const seasonal = isChristmas(useAppearance("theme"))
  if (!seasonal) return null
  return <span className="winter-loader" aria-hidden="true" data-scene={scene}><WinterGlyph scene={scene} /></span>
}
