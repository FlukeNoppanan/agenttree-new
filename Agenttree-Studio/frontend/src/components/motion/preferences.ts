export const motionLevels = ["reduced", "standard", "expressive"] as const
export type MotionLevel = typeof motionLevels[number]

const storageKey = "agenttree-motion"
const reducedQuery = "(prefers-reduced-motion: reduce)"
const changeEvent = "agenttree-motion-changed"

export function readMotionPreference(): MotionLevel {
  try {
    const saved = localStorage.getItem(storageKey)
    return motionLevels.find(level => level === saved) ?? "expressive"
  } catch {
    return "expressive"
  }
}

export function setMotionPreference(level: MotionLevel) {
  document.documentElement.dataset.motion = level
  try { localStorage.setItem(storageKey, level) } catch { /* Keep the preference for this session. */ }
  window.dispatchEvent(new Event(changeEvent))
}

export function subscribeToMotion(callback: () => void) {
  function sync(event: StorageEvent) {
    if (event.key !== null && event.key !== storageKey) return
    document.documentElement.dataset.motion = readMotionPreference()
    callback()
  }
  window.addEventListener(changeEvent, callback)
  window.addEventListener("storage", sync)
  return () => {
    window.removeEventListener(changeEvent, callback)
    window.removeEventListener("storage", sync)
  }
}

export function isMotionReduced() {
  return document.documentElement.dataset.motion === "reduced" ||
    window.matchMedia?.(reducedQuery)?.matches === true
}

export function initMotion() {
  const root = document.documentElement
  root.dataset.motion = readMotionPreference()
  subscribeToMotion(() => {})
  const updateVisibility = () => { root.dataset.motionHidden = String(document.hidden) }
  updateVisibility()
  document.addEventListener("visibilitychange", updateVisibility)
}
