/** Bounded resizable sidebar constants & pure clamp/snap/persistence utilities. */

export const SIDEBAR_STORAGE_KEY = "agenttree:sidebar-width"
export const SIDEBAR_MIN_WIDTH = 220
export const SIDEBAR_DEFAULT_WIDTH = 256
export const SIDEBAR_MAX_WIDTH = 360
export const SIDEBAR_MAX_VW_RATIO = 0.32
export const SIDEBAR_SNAP_POINTS = [220, 256, 340] as const
export const SIDEBAR_SNAP_THRESHOLD = 14

export function effectiveSidebarMax(viewportWidth?: number): number {
  if (typeof viewportWidth === "number" && Number.isFinite(viewportWidth) && viewportWidth > 0) {
    const vwCap = Math.floor(viewportWidth * SIDEBAR_MAX_VW_RATIO)
    return Math.max(SIDEBAR_MIN_WIDTH, Math.min(SIDEBAR_MAX_WIDTH, vwCap))
  }
  return SIDEBAR_MAX_WIDTH
}

export function clampSidebarWidth(value: number, viewportWidth?: number): number {
  if (!Number.isFinite(value)) return SIDEBAR_DEFAULT_WIDTH
  const max = effectiveSidebarMax(viewportWidth)
  return Math.max(SIDEBAR_MIN_WIDTH, Math.min(max, Math.round(value)))
}

export function snapSidebarWidth(value: number, viewportWidth?: number): number {
  const clamped = clampSidebarWidth(value, viewportWidth)
  const max = effectiveSidebarMax(viewportWidth)
  let best = clamped
  let bestDist = SIDEBAR_SNAP_THRESHOLD + 1
  for (const point of SIDEBAR_SNAP_POINTS) {
    if (point > max) continue
    const dist = Math.abs(clamped - point)
    if (dist <= SIDEBAR_SNAP_THRESHOLD && dist < bestDist) {
      best = point
      bestDist = dist
    }
  }
  return best
}

export function stepSidebarSnap(current: number, direction: -1 | 1, viewportWidth?: number): number {
  const max = effectiveSidebarMax(viewportWidth)
  const clamped = clampSidebarWidth(current, viewportWidth)
  const stops = SIDEBAR_SNAP_POINTS.filter(point => point <= max)
  if (stops.length === 0) return SIDEBAR_MIN_WIDTH
  if (direction > 0) {
    const next = stops.find(point => point > clamped)
    return next ?? stops[stops.length - 1]
  }
  for (let i = stops.length - 1; i >= 0; i -= 1) {
    if (stops[i] < clamped) return stops[i]
  }
  return stops[0]
}

export function readStoredSidebarWidth(viewportWidth?: number): number {
  try {
    const raw = window.localStorage.getItem(SIDEBAR_STORAGE_KEY)
    if (!raw) return clampSidebarWidth(SIDEBAR_DEFAULT_WIDTH, viewportWidth)
    const parsed = Number(raw)
    return clampSidebarWidth(parsed, viewportWidth)
  } catch {
    return clampSidebarWidth(SIDEBAR_DEFAULT_WIDTH, viewportWidth)
  }
}

export function writeStoredSidebarWidth(width: number, viewportWidth?: number): void {
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(clampSidebarWidth(width, viewportWidth)))
  } catch {
    // Ignore storage unavailability (private mode / quota).
  }
}
