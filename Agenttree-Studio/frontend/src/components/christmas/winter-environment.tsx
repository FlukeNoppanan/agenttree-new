import { useEffect, useRef } from "react"
import { isMotionReduced, subscribeToMotion } from "@/components/motion/preferences"
import { isChristmas, useAppearance } from "./appearance"
import { WinterVillage } from "./winter-village"

type Flake = { x: number; y: number; depth: number; phase: number; ornament: boolean }
const amounts = { off: 0, light: 26, normal: 52, heavy: 88 }
const profiles = {
  off: { factor: 0, fps: 0, density: 1 },
  eco: { factor: 0.46, fps: 18, density: 1 },
  balanced: { factor: 1, fps: 30, density: 1.2 },
  ultra: { factor: 1.45, fps: 36, density: 1.35 },
}

function drawCrystal(context: CanvasRenderingContext2D, x: number, y: number, radius: number, phase: number) {
  context.beginPath()
  for (let branch = 0; branch < 6; branch++) {
    const angle = branch * Math.PI / 3 + phase
    context.moveTo(x, y)
    context.lineTo(x + Math.cos(angle) * radius, y + Math.sin(angle) * radius)
  }
  context.stroke()
}

export function WinterEnvironment() {
  const theme = useAppearance("theme")
  const snow = useAppearance("snow")
  const quality = useAppearance("quality")
  const canvas = useRef<HTMLCanvasElement>(null)
  const seasonal = isChristmas(theme)

  useEffect(() => {
    const surface = canvas.current
    const context = surface?.getContext("2d")
    if (!surface || !context || !seasonal || snow === "off" || quality === "off") return
    const palette = ["#9dc4ee", "#d3ecff", "#fff7e4"]
    const profile = profiles[quality]
    const reduced = matchMedia("(prefers-reduced-motion: reduce)")
    const interval = 1000 / profile.fps
    const hardware = navigator as Navigator & { deviceMemory?: number }
    const constrained = (navigator.hardwareConcurrency || 8) <= 4 || (hardware.deviceMemory ?? 8) <= 4
    const flakes: Flake[] = []
    let width = 0
    let height = 0
    let frame = 0
    let last = 0
    let skippedFrames = 0
    let performanceLimit = 1
    let frames = 0

    function populate() {
      const mobileFactor = width < 680 ? 0.62 : 1
      const count = Math.round(amounts[snow] * profile.factor * mobileFactor * (constrained ? .72 : 1) * performanceLimit)
      while (flakes.length < count) {
        flakes.push({ x: Math.random() * width, y: Math.random() * height, depth: (flakes.length % 3 + Math.random()) / 3,
          phase: Math.random() * Math.PI * 2, ornament: flakes.length % 14 === 0 && quality !== "eco" })
      }
      flakes.length = count
      surface!.dataset.snowParticles = String(count)
    }

    function resize() {
      width = window.innerWidth
      height = window.innerHeight
      const scale = Math.min(window.devicePixelRatio || 1, constrained ? 1 : profile.density)
      surface!.width = Math.round(width * scale)
      surface!.height = Math.round(height * scale)
      context!.setTransform(scale, 0, 0, scale, 0, 0)
      populate()
    }

    function tick(now: number) {
      frame = requestAnimationFrame(tick)
      const delta = now - last
      if (last && delta < interval - 2) return
      const elapsed = last ? Math.min(delta, 100) / 1000 : 0
      last = now
      if (delta > interval * 2 && elapsed) skippedFrames++
      else skippedFrames = Math.max(0, skippedFrames - 1)
      if (skippedFrames >= 16 && performanceLimit > .55) {
        performanceLimit *= .8
        populate()
        skippedFrames = 0
      }
      context!.clearRect(0, 0, width, height)
      context!.strokeStyle = palette[1]
      const wind = 9 + 13 * Math.sin(now / 5800)
      for (const flake of flakes) {
        const depth = flake.depth
        flake.phase += elapsed * (0.55 + depth)
        flake.y += elapsed * (13 + 54 * depth)
        flake.x += elapsed * (wind + Math.sin(flake.phase) * (8 + depth * 13))
        if (flake.y > height + 12) { flake.y = -12; flake.x = Math.random() * width }
        if (flake.x > width + 12) flake.x = -12
        if (flake.x < -12) flake.x = width + 12
        const readingZone = flake.x / width > .27 && flake.x / width < .78 && flake.y / height > .25
        const alpha = (.24 + depth * .60) * (readingZone ? .49 : 1)
        context!.globalAlpha = alpha
        if (flake.ornament) {
          context!.lineWidth = .75
          drawCrystal(context!, flake.x, flake.y, 3 + depth * 4, flake.phase)
          continue
        }
        context!.fillStyle = palette[Math.floor(depth * palette.length)]
        const radius = .65 + depth * 2.15
        if (quality !== "eco" && !readingZone && depth > (quality === "ultra" ? .72 : .91)) {
          context!.globalAlpha = .1
          context!.beginPath()
          context!.arc(flake.x, flake.y, radius * 2, 0, Math.PI * 2)
          context!.fill()
          context!.globalAlpha = alpha
        }
        context!.beginPath()
        context!.arc(flake.x, flake.y, radius, 0, Math.PI * 2)
        context!.fill()
      }
      // Sampled infrequently to make the animation observable without DOM writes per frame.
      if (++frames % 15 === 0) surface!.dataset.snowFrames = String(frames)
    }

    function sync() {
      cancelAnimationFrame(frame)
      frame = 0
      last = 0
      if (document.hidden || isMotionReduced()) {
        surface!.dataset.snowState = "paused"
        context!.clearRect(0, 0, width, height)
        return
      }
      surface!.dataset.snowState = "falling"
      frame = requestAnimationFrame(tick)
    }

    resize()
    sync()
    const unsubscribe = subscribeToMotion(sync)
    reduced.addEventListener("change", sync)
    document.addEventListener("visibilitychange", sync)
    window.addEventListener("resize", resize)
    return () => {
      cancelAnimationFrame(frame)
      reduced.removeEventListener("change", sync)
      document.removeEventListener("visibilitychange", sync)
      window.removeEventListener("resize", resize)
      unsubscribe()
      delete surface.dataset.snowFrames
      delete surface.dataset.snowState
      delete surface.dataset.snowParticles
    }
  }, [seasonal, snow, quality])

  if (!seasonal) return null
  return <>
    <WinterVillage />
    {snow !== "off" && quality !== "off" && <canvas ref={canvas} className="winter-snow" aria-hidden="true" />}
  </>
}
