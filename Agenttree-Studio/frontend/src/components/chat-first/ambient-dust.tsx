import type { CSSProperties } from "react"

const PARTICLES: ReadonlyArray<{
  left: string
  bottom: string
  size: number
  delay: string
  duration: string
  drift: string
  opacity: number
}> = [
  { left: "4%", bottom: "18%", size: 2, delay: "0s", duration: "7.8s", drift: "-6px", opacity: 0.34 },
  { left: "9%", bottom: "62%", size: 2.5, delay: "-2.1s", duration: "9.4s", drift: "7px", opacity: 0.28 },
  { left: "15%", bottom: "34%", size: 1.8, delay: "-4.5s", duration: "8.2s", drift: "-4px", opacity: 0.38 },
  { left: "22%", bottom: "76%", size: 2.2, delay: "-1.3s", duration: "10.2s", drift: "8px", opacity: 0.24 },
  { left: "29%", bottom: "26%", size: 3, delay: "-5.7s", duration: "9.1s", drift: "-7px", opacity: 0.26 },
  { left: "36%", bottom: "68%", size: 1.6, delay: "-3.4s", duration: "7.5s", drift: "5px", opacity: 0.4 },
  { left: "43%", bottom: "40%", size: 2.4, delay: "-6.2s", duration: "10.8s", drift: "-5px", opacity: 0.25 },
  { left: "50%", bottom: "80%", size: 2, delay: "-0.8s", duration: "8.6s", drift: "6px", opacity: 0.35 },
  { left: "57%", bottom: "22%", size: 2.6, delay: "-4.1s", duration: "9.8s", drift: "-8px", opacity: 0.28 },
  { left: "64%", bottom: "64%", size: 1.8, delay: "-2.6s", duration: "7.9s", drift: "4px", opacity: 0.38 },
  { left: "71%", bottom: "32%", size: 2.8, delay: "-5.0s", duration: "10.4s", drift: "-6px", opacity: 0.24 },
  { left: "78%", bottom: "72%", size: 2, delay: "-1.7s", duration: "8.4s", drift: "7px", opacity: 0.36 },
  { left: "84%", bottom: "24%", size: 2.4, delay: "-3.9s", duration: "9.2s", drift: "-5px", opacity: 0.3 },
  { left: "90%", bottom: "58%", size: 1.7, delay: "-6.6s", duration: "7.6s", drift: "6px", opacity: 0.38 },
  { left: "95%", bottom: "30%", size: 2.2, delay: "-2.9s", duration: "8.9s", drift: "-4px", opacity: 0.3 },
  { left: "12%", bottom: "88%", size: 1.6, delay: "-4.8s", duration: "11.2s", drift: "5px", opacity: 0.22 },
  { left: "48%", bottom: "92%", size: 2.2, delay: "-3.1s", duration: "11.5s", drift: "-6px", opacity: 0.22 },
  { left: "82%", bottom: "86%", size: 1.8, delay: "-5.4s", duration: "10.6s", drift: "5px", opacity: 0.24 },
]

export function AmbientDust({ energized = false }: { energized?: boolean }) {
  return (
    <div
      className="cf-ambient-dust"
      data-testid="cf-ambient-dust"
      data-energized={energized}
      aria-hidden="true"
    >
      {PARTICLES.map((particle, index) => (
        <span
          key={index}
          className="cf-dust-speck"
          style={{
            left: particle.left,
            bottom: particle.bottom,
            width: `${particle.size}px`,
            height: `${particle.size}px`,
            animationDelay: particle.delay,
            animationDuration: particle.duration,
            "--cf-dust-drift": particle.drift,
            "--cf-dust-opacity": particle.opacity,
          } as CSSProperties}
        />
      ))}
    </div>
  )
}
