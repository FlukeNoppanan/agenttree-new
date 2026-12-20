import { useEffect, type RefObject } from "react"

let observer: IntersectionObserver | undefined

/** One observer for ambient illustrations and activity surfaces; no render on scroll. */
export function useMotionVisibility<T extends Element>(ref: RefObject<T | null>, enabled = true) {
  useEffect(() => {
    const element = ref.current
    if (!element || !enabled || typeof IntersectionObserver === "undefined") return
    observer ??= new IntersectionObserver(entries => {
      for (const entry of entries) {
        entry.target.setAttribute("data-motion-visible", String(entry.isIntersecting))
      }
    })
    observer.observe(element)
    return () => {
      observer?.unobserve(element)
      element.removeAttribute("data-motion-visible")
    }
  }, [ref, enabled])
}
