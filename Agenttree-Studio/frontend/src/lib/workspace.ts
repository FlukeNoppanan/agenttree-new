import { useCallback, useEffect, useState } from "react"
import { api } from "@/lib/api"
export interface WorkspaceTeam {
 id: string
 name: string
 description: string | null
 ready: boolean
 status?: string
 can_manage?: boolean
 agent_count?: number | null
}

export interface WorkspaceCatalog { access_status?: "ready" | "use_permission_required" | "no_tree_grants" | "trees_not_ready"; trees: WorkspaceTeam[]; visible_teams?: WorkspaceTeam[]; cli_download: string | null; cli_version: string }
export function useWorkspaceCatalog() {
 const [catalog, setCatalog] = useState<WorkspaceCatalog | null>(null)
 const [error, setError] = useState(false)
 const load = useCallback(async () => { setError(false); try { setCatalog(await api.workspaceCatalog()) } catch { setError(true) } }, [])
 useEffect(() => {
  void load()
  const onFocus = () => { void load() }
  window.addEventListener("focus", onFocus)
  return () => window.removeEventListener("focus", onFocus)
 }, [load])
 return {catalog, error, reload: load}
}
export function chatInput(messages: Array<{role: "user" | "assistant"; text: string}>, input: string) {
 if (!messages.length) return input
 return JSON.stringify({conversation: messages.map(m => ({role: m.role, content: m.text})), current_request: input})
}
