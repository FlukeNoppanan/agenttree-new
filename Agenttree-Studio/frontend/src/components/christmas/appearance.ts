import { useSyncExternalStore } from "react"

export const themes = ["light", "dark", "christmas-wonderland"] as const
export const snowLevels = ["off", "light", "normal", "heavy"] as const
export const qualityLevels = ["off", "eco", "balanced", "ultra"] as const
type Theme = typeof themes[number]
type SnowLevel = typeof snowLevels[number]
type QualityLevel = typeof qualityLevels[number]

type Appearance = { theme: Theme; snow: SnowLevel; quality: QualityLevel }
const keys = { theme: "agenttree-appearance", snow: "agenttree-christmas-snow", quality: "agenttree-christmas-quality" } as const
const eventName = "agenttree-appearance-change"
const session: Partial<Appearance> = {}

function read(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

function isChoice<T extends string>(value: string | null, options: readonly T[]): value is T {
  return options.some(option => option === value)
}

function readChoice<K extends keyof Appearance>(key: K, options: readonly Appearance[K][], fallback: Appearance[K]) {
  const saved = read(keys[key])
  return session[key] ?? (isChoice(saved, options) ? saved : fallback)
}

export function getAppearance(): Appearance {
  const savedTheme = read(keys.theme)
  const legacy = read("agenttree-theme")
  const standardFallback = legacy === "light" || legacy === "dark" ? legacy : "christmas-wonderland"
  const seasonalMigration = savedTheme === "christmas-light" || savedTheme === "christmas-night"
  return {
    theme: readChoice("theme", themes, seasonalMigration ? "christmas-wonderland" : standardFallback),
    snow: readChoice("snow", snowLevels, "normal"),
    quality: readChoice("quality", qualityLevels, "balanced"),
  }
}

export const isChristmas = (theme: Theme) => theme === "christmas-wonderland"
export const isDark = (theme: Theme) => theme !== "light"

export function applyInitialTheme() {
  const { theme, snow, quality } = getAppearance()
  const savedTheme = read(keys.theme)
  if (savedTheme === "christmas-light" || savedTheme === "christmas-night") {
    try { localStorage.setItem(keys.theme, theme) } catch { /* The legacy value still resolves correctly. */ }
  }
  const root = document.documentElement
  root.classList.toggle("dark", isDark(theme))
  root.dataset.appearance = theme
  if (isChristmas(theme)) {
    root.dataset.season = "christmas"
    root.dataset.christmasQuality = quality
    root.dataset.christmasSnow = snow
  } else {
    delete root.dataset.season
    delete root.dataset.christmasQuality
    delete root.dataset.christmasSnow
  }
}

export function setAppearance<K extends keyof Appearance>(key: K, value: Appearance[K]) {
  try {
    localStorage.setItem(keys[key], value)
    delete session[key]
    if (key === "theme") localStorage.setItem("agenttree-theme", isDark(value as Theme) ? "dark" : "light")
  } catch { session[key] = value }
  applyInitialTheme()
  window.dispatchEvent(new Event(eventName))
}

function subscribe(listener: () => void) {
  const onStorage = (event: StorageEvent) => {
    if (event.key && !Object.values(keys).some(key => key === event.key) && event.key !== "agenttree-theme") return
    applyInitialTheme()
    listener()
  }
  window.addEventListener(eventName, listener)
  window.addEventListener("storage", onStorage)
  return () => {
    window.removeEventListener(eventName, listener)
    window.removeEventListener("storage", onStorage)
  }
}

export function useAppearance<K extends keyof Appearance>(key: K): Appearance[K] {
  return useSyncExternalStore(subscribe, () => getAppearance()[key])
}
