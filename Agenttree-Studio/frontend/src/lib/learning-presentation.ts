import type { TFunction } from "i18next"

export function domainLabel(t: TFunction, domain: string) {
  const words = domain.replace(/[_-]+/g, " ").trim()
  const label = words.replace(/^\p{Ll}/u, letter => letter.toLocaleUpperCase())
  return t(`productPolish.domains.${domain}`, {
    defaultValue: t(`learningUx.domain.${domain}`, { defaultValue: label }),
  })
}

export function localizedDate(value: string, language: string, withTime = false) {
  const date = new Date(value.length === 10 ? `${value}T00:00:00Z` : value)
  if (!Number.isFinite(date.getTime())) return "—"
  return new Intl.DateTimeFormat(language, {
    dateStyle: "medium", ...(withTime ? { timeStyle: "short" } : {}),
    ...(value.length === 10 ? { timeZone: "UTC" } : {}),
  }).format(date)
}

export function evidenceLink(value?: string) {
  try {
    const url = new URL(value ?? "")
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : undefined
  } catch {
    return undefined
  }
}
