import type { CSSProperties } from "react"

const stars = [[12,9],[19,20],[28,10],[35,15],[42,7],[53,20],[58,9],[64,26],[74,8],[80,10],[86,17],[94,12],[8,26],[34,26],[56,30],[96,26]]
// Window centers and chimney tips are tied to points on the landscape plate.
const lamps = [[10.5,62.0],[21.8,53.1],[22.2,64.8],[33.7,56.5],[47.2,62.1],[69.2,65.6],[79.1,55.1],[80.2,63.7],[86.9,63.3],[92.2,75.1]]
const chimneys = [[15.1,32.0],[72.3,46.3],[81.3,41.1]]

function placement(point: number[], index: number): CSSProperties {
  return { left:`${point[0]}%`, top:`${point[1]}%`, "--village-index":index } as CSSProperties
}

export function WinterVillage() {
  return <div className="winter-world" aria-hidden="true">
    <div className="winter-village">
      <picture className="winter-village-plate">
        <source media="(max-width: 650px)" srcSet="/christmas/midnight-village-small.webp" />
        <img src="/christmas/midnight-village.webp" alt="" decoding="async" fetchPriority="high"/>
      </picture>
      <div className="winter-world-aurora" />
      <div className="winter-world-mist" />
      <div className="winter-world-stars">
        {stars.map((point,index) => <i key={index} style={placement(point,index)} />)}
      </div>
      <div className="winter-world-lamps">
        {lamps.map((point,index) => <i key={index} style={placement(point,index)} />)}
      </div>
      <div className="winter-world-smoke">
        {chimneys.map((point,index) => <i key={index} style={placement(point,index)} />)}
      </div>
      <div className="winter-world-rooftop-drift" />
      <div className="winter-world-sleigh"><img src="/christmas/sleigh.svg" alt=""/><i /></div>
    </div>
    <div className="winter-world-vignette"/>
    <div className="winter-world-foreground"/>
  </div>
}
