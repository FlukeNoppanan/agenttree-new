import { useId, type ReactNode } from "react"

type Part = { name: string; path: string; pivot: [number, number] }
type Rig = { asset: string; width: number; height: number; parts: Part[] }

const santa: Rig = {
  asset: "santa", width: 350, height: 420,
  // Contours follow the photographed seams so moving parts overlap instead of exposing rectangular crops.
  parts: [
    { name:"left-leg", pivot:[108,305], path:"M78 284H163L169 371 146 385 150 418H56V382Z" },
    { name:"right-leg", pivot:[213,306], path:"M169 291H257L240 354 281 402 251 420H159V369Z" },
    { name:"wave-arm", pivot:[107,125], path:"M0 17 71 17 89 59 129 91 131 118 112 157 81 158 43 133 25 107 6 83Z" },
    { name:"coat", pivot:[168,269], path:"M118 98 154 113 216 112 247 99 266 138 266 202 297 255 314 288 290 321 232 322 190 300 169 312 120 328 63 318 47 286 61 252 93 182 95 141Z" },
    { name:"head", pivot:[169,118], path:"M108 0H291V94L249 109 230 130 206 170 154 175 122 150 114 120 110 76Z" },
    { name:"gift-arm", pivot:[261,133], path:"M219 84H263L283 112 317 132 324 171 311 215 271 227 230 215 206 180 201 148Z" },
  ],
}
const snowman: Rig = {
  asset:"snowman", width:345, height:400,
  parts:[
    { name:"twig-left", pivot:[103,222], path:"M0 126 43 131 71 169 112 201 112 241 84 230 37 207 0 185Z" },
    { name:"twig-right", pivot:[214,179], path:"M198 163 237 136 245 111 265 99 307 98 313 145 278 153 258 181 220 203 198 192Z" },
    { name:"snow-body", pivot:[154,376], path:"M106 179 216 165 224 210 233 254 265 311 273 371 241 399H54L44 356 50 298 76 252 88 210Z" },
    { name:"scarf", pivot:[208,179], path:"M203 156 231 181 259 187 296 159 336 151 345 169V275L298 290 265 270 235 250 214 222 195 193Z" },
    { name:"snow-head", pivot:[155,166], path:"M34 0H216V80L219 129 220 156 196 178 173 190 105 200 90 185 75 161 47 147 25 112Z" },
  ],
}

function Blink({ kind }: { kind:"santa" | "snowman" }) {
  return kind==="santa" ? <g className="winter-rig-blink">
    <path d="M153 43q6-4 12 0v8q-6-2-12 0Zm26 3q7-4 13 0l-1 8q-6-2-12 0Z" fill="#f1ae83"/>
    <path d="M154 48q5 4 10 0m16 3q6 4 11-1" fill="none" stroke="#82504c" strokeWidth="1.25" strokeLinecap="round"/>
  </g> : <g className="winter-rig-blink">
    <path d="M136 104q11-10 21 0l-1 11-14 4-8-5Zm42-13q9-6 15 0l-1 12-13 4Z" fill="#ddc6d1"/>
    <path d="M139 110q7 5 15-2m26-10q6 3 12-2" fill="none" stroke="#745859" strokeWidth="1.6" strokeLinecap="round"/>
  </g>
}

export function WinterCharacter({ kind, reaction = false }: { kind:"santa"|"snowman"; reaction?: boolean }) {
  const id = useId()
  const data = kind==="santa" ? santa : snowman
  function layer(part: Part): ReactNode {
    return <g key={part.name} data-part={part.name} className="winter-rig-part" style={{ transformOrigin:`${part.pivot[0]}px ${part.pivot[1]}px` }}>
      <use href={`#${id}-source`} clipPath={`url(#${id}-${part.name})`}/>
      {(part.name==="head" || part.name==="snow-head") && <Blink kind={kind} />}
    </g>
  }
  return <svg viewBox={`-12 -12 ${data.width+24} ${data.height+24}`} className="winter-character" data-character={kind} data-reaction={reaction} aria-hidden="true">
    <defs>
      <image id={`${id}-source`} href={`/christmas/${data.asset}.webp`} width={data.width} height={data.height}/>
      {data.parts.map(({name,path}) => <clipPath key={name} id={`${id}-${name}`}><path d={path}/></clipPath>)}
    </defs>
    <g className="winter-rig">{data.parts.map(layer)}</g>
  </svg>
}
