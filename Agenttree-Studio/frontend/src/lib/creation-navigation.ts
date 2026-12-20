const destinations = {
  home: { path: "/", label: "creationNavigation.home" },
  dashboard: { path: "/dashboard", label: "creationNavigation.home" },
  workspace: { path: "/workspace", label: "creationNavigation.home" },
  teams: { path: "/trees", label: "creationNavigation.teams" },
  templates: { path: "/templates", label: "creationNavigation.templates" },
  guide: { path: "/getting-started", label: "creationNavigation.guide" },
  health: { path: "/system-health", label: "creationNavigation.health" },
} as const

type PageOrigin = keyof typeof destinations
type CreationOrigin = PageOrigin | "team"

export function originOfPage(pathname: string): PageOrigin {
  const path = pathname.replace(/\/+$/, "") || "/"
  return (Object.keys(destinations) as PageOrigin[]).find(key => destinations[key].path === path) ?? "teams"
}

function canReturnToTeam(teamId?: string | null): teamId is string {
  return Boolean(teamId && teamId.toLowerCase() !== "new" && /^[\w-]{1,80}$/.test(teamId))
}

export function readCreationOrigin(params: URLSearchParams, teamId?: string | null): CreationOrigin | undefined {
  const values = params.getAll("from")
  if (values.length !== 1) return
  const value = values[0]
  if (value === "team" && canReturnToTeam(teamId)) return value
  if (Object.hasOwn(destinations, value)) return value as PageOrigin
}

export function creationBack(origin: CreationOrigin | undefined, teamId?: string) {
  if (origin === "team" && canReturnToTeam(teamId)) {
    return { path: `/trees/${encodeURIComponent(teamId)}`, label: "creationNavigation.team" }
  }
  return destinations[origin && origin !== "team" ? origin : "teams"]
}

export function creationParams(origin: CreationOrigin | undefined, params: Record<string, string> = {}) {
  const query = new URLSearchParams(params)
  if (origin) query.set("from", origin)
  return query
}

export function creationUrl(path: string, origin: CreationOrigin | undefined, params?: Record<string, string>) {
  const search = creationParams(origin, params).toString()
  return search ? `${path}?${search}` : path
}
