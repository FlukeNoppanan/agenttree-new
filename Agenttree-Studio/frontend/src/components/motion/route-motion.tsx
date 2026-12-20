import { useLayoutEffect, type RefObject } from "react"
import { useTranslation } from "react-i18next"
import type { winterScene } from "@/components/christmas/winter-art"
import { MotionLoading } from "./motion-feedback"
import { isMotionReduced, subscribeToMotion } from "./preferences"

export function RouteLoading({ scene }: { scene?: ReturnType<typeof winterScene> }) {
  const { t } = useTranslation()
  return <MotionLoading scene={scene} label={t("motion.loading")} />
}

/** Animate after Suspense resolves, leaving Router state and the route subtree intact. */
export function RouteMotion({ pathname, content }: { pathname: string; content: RefObject<HTMLElement | null> }) {
  useLayoutEffect(() => {
    const animations: Animation[] = []
    const cancel = () => animations.forEach(animation => animation.cancel())
    // React attaches the parent ref after descendant layout effects on first paint.
    const frame = requestAnimationFrame(() => {
      const main = content.current
      if (!main?.animate || isMotionReduced()) return
      const styles = getComputedStyle(main)
      const token = styles.getPropertyValue("--motion-page").trim()
      const amount = Number.parseFloat(token)
      const duration = Number.isFinite(amount) ? amount * (token.endsWith("ms") ? 1 : 1000) : 340
      const easing = styles.getPropertyValue("--motion-out").trim() || "ease-out"
      animations.push(main.animate([{ opacity: .8 }, { opacity: 1 }], { duration, easing }))
      const title = main.querySelector("h1")?.animate?.(
        [{ translate: "0 8px" }, { translate: "0 0" }], { duration, easing },
      )
      if (title) animations.push(title)
    })
    const media = window.matchMedia?.("(prefers-reduced-motion: reduce)")
    const cancelIfReduced = () => { if (isMotionReduced()) cancel() }
    const unsubscribe = subscribeToMotion(cancelIfReduced)
    media?.addEventListener?.("change", cancelIfReduced)
    return () => {
      cancelAnimationFrame(frame)
      cancel()
      media?.removeEventListener?.("change", cancelIfReduced)
      unsubscribe()
    }
  }, [pathname, content])
  return null
}
