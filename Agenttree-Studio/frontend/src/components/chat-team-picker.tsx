import { ChevronDown, Network, Search } from "lucide-react"
import { useState } from "react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import type { WorkspaceTeam } from "@/lib/workspace"

export function ChatTeamPicker({ teams, teamId, busy, hasConversation, recentIds, onSelect, accessStatus, retryCatalog, sameConversation }: {
  teams: WorkspaceTeam[]; teamId: string; busy: boolean; hasConversation: boolean
  recentIds: string[]; onSelect: (id: string) => void
  sameConversation?: boolean; accessStatus?: string; retryCatalog?: () => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState("")
  const [pending, setPending] = useState<WorkspaceTeam>()
  const selected = teams.find(team => team.id === teamId)
  const matching = teams.filter(team => `${team.name} ${team.description ?? ""}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
  const recent = matching.filter(team => recentIds.includes(team.id)).sort((a, b) => recentIds.indexOf(a.id) - recentIds.indexOf(b.id))
  const others = matching.filter(team => !recentIds.includes(team.id))

  function choose(team: WorkspaceTeam) {
    if (busy || !team.ready) return
    onSelect(team.id)
    setOpen(false)
    setPending(undefined)
  }

  return <>
    <Button type="button" variant="outline" className="chat-picker-trigger min-w-0 max-w-full overflow-hidden" disabled={busy} aria-label={t("workspace.chooseTree")}
      title={selected?.name ?? t("workspace.chooseTree")}
      onClick={() => { setQuery(""); setPending(undefined); setOpen(true) }}>
      <Network size={16} className="shrink-0" aria-hidden="true" />
      <span className="min-w-0 flex-1 truncate text-start">{selected?.name ?? t("workspace.chooseTree")}</span>
      <ChevronDown size={15} className="shrink-0" aria-hidden="true" />
    </Button>
    <Dialog open={open} onOpenChange={setOpen}><DialogContent className="chat-picker-dialog">
      <DialogHeader><DialogTitle>{t("workspace.chooseTree")}</DialogTitle><DialogDescription>{t("globalProduct.pickerHelp")}</DialogDescription></DialogHeader>
      {pending ? <>
        <p>{t(sameConversation?"teamLifecycle.switchDetails":"globalProduct.switchTeam", { name: pending.name })}</p>
        <DialogFooter>
          <Button variant="outline" onClick={() => setPending(undefined)}>{t("common.cancel")}</Button>
          <Button disabled={busy} onClick={() => choose(pending)}>{t(sameConversation?"teamLifecycle.switch":"workspace.newChat")}</Button>
        </DialogFooter>
      </> : <>
        <div className="product-toolbar"><Search size={18} aria-hidden="true" /><Input type="search" aria-label={t("globalProduct.findTeam")}
          value={query} onChange={event => setQuery(event.target.value)} placeholder={t("globalProduct.findTeam")} /></div>
        {accessStatus && accessStatus !== "ready" && <p className="product-muted">
          {t(`userAccess.empty.${accessStatus}`)}{" "}<button className="underline" type="button" onClick={retryCatalog}>{t("workspace.retry")}</button>
        </p>}
        {!matching.length && <p className="product-muted">{t("globalProduct.noMatchingTeams")}</p>}
        {[{ label: t("globalProduct.recentTeams"), rows: recent }, { label: t("nav.teams"), rows: others }].filter(group => group.rows.length > 0).map(group =>
          <section key={group.label} className="mt-4"><h3 className="product-section-title">{group.label}</h3><ul className="product-result-list">
            {group.rows.map(team => <li key={team.id} className="chat-picker-row">
              <div><strong>{team.name}</strong>{team.description && <p className="product-muted">{team.description}</p>}
                <p className="product-muted">{team.agent_count == null ? "" : `${t("productPolish.agentCount", { count: team.agent_count })} · `}
                  {t(team.ready ? "globalProduct.canChat" : team.status === "ready" ? "globalProduct.needsSetup" : "globalProduct.notReady")}</p>
              </div>
              {team.ready ? <Button size="sm" disabled={busy || team.id === teamId} onClick={() => hasConversation ? setPending(team) : choose(team)}>
                {team.id === teamId ? t("globalProduct.currentTeam") : t("globalProduct.useTeam")}
              </Button> : team.can_manage ? <Button size="sm" variant="outline" asChild><Link to={`/trees/${encodeURIComponent(team.id)}`}>{t("globalProduct.reviewTeam")}</Link></Button> : null}
            </li>)}
          </ul></section>)}
      </>}
    </DialogContent></Dialog>
  </>
}
