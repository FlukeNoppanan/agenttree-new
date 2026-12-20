import { useLayoutEffect, useRef } from "react"

export function SlidingIndicator({ selected }: { selected: string }) {
  const marker = useRef<HTMLSpanElement>(null)
  useLayoutEffect(() => {
    const indicator = marker.current
    const group = indicator?.parentElement
    if (!indicator || !group) return
    const align = () => {
      const button = group.querySelector<HTMLButtonElement>('button[aria-selected="true"],button[aria-pressed="true"]')
      if (!button) return
      indicator.style.setProperty("--tab-x", `${button.offsetLeft + 8}px`)
      indicator.style.setProperty("--tab-y", `${button.offsetTop + button.offsetHeight - 5}px`)
      indicator.style.setProperty("--tab-width", `${Math.max(0, button.offsetWidth - 16)}px`)
    }
    align()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(align)
    observer.observe(group)
    for (const button of group.querySelectorAll("button")) observer.observe(button)
    return () => observer.disconnect()
  }, [selected])
  return <span ref={marker} aria-hidden="true" className="creative-tab-indicator" />
}
