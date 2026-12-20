import { useState } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { api, ApiError, type ChatHistoryItem } from "@/lib/api"

export type HistoryAction = { kind: "rename" | "delete"; items: ChatHistoryItem[] }

export function ChatHistoryDialog({ action, close, updated, openConversation }: {
  action: HistoryAction
  close: () => void
  updated: (action: HistoryAction, title?: string) => void
  openConversation: (id: string) => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(action.items[0]?.title ?? "")
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string>()
  const [conflict, setConflict] = useState(false)
  const rename = action.kind === "rename"
  const first = action.items[0]
  const active = rename ? undefined : action.items.find(item => item.has_active_run)
  const heading = rename ? t("conversation.rename") : t("conversation.deleteCount", { count: action.items.length })

  async function submit() {
    if (saving || active || (rename && !name.trim())) return
    setSaving(true)
    setError(undefined)
    try {
      if (rename) {
        const result = await api.renameChatSession(first.id, name.trim())
        updated(action, result.title)
      } else {
        const ids = action.items.map(item => item.id)
        if (ids.length === 1) await api.deleteChatSession(ids[0])
        else await api.deleteChatSessions(ids)
        updated(action)
      }
    } catch (cause) {
      const pendingRun = cause instanceof ApiError && cause.code === "CHAT_ACTIVE_RUN"
      setConflict(pendingRun)
      setError(t(pendingRun ? "conversation.active" : "conversation.changeError"))
    } finally {
      setSaving(false)
    }
  }

  return <Dialog open onOpenChange={value => { if (!value && !saving) close() }}>
    <DialogContent>
      <DialogHeader><DialogTitle>{heading}</DialogTitle><DialogDescription>
        {rename ? first.title : t("conversation.deleteScope")}
      </DialogDescription></DialogHeader>
      <form onSubmit={event => { event.preventDefault(); void submit() }} className="space-y-4">
        {rename ? <label className="grid gap-2 text-sm">{t("conversation.name")}
          <Input autoFocus value={name} maxLength={160} onChange={event => setName(event.target.value)} />
        </label> : <ul className="chat-delete-items">{action.items.map(item => <li key={item.id}>{item.title}</li>)}</ul>}
        {active && <p role="status">{t("conversation.active")}</p>}
        {error && <p role="alert">{error}</p>}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={close} disabled={saving}>{t("common.cancel")}</Button>
          {(active?.available || (conflict && action.items.length === 1 && first.available)) && <Button type="button" onClick={() => { close(); openConversation(active ? active.id : first.id) }}>
            {t("conversation.openToStop")}
          </Button>}
          <Button type="submit" variant={rename ? "default" : "destructive"} disabled={saving || Boolean(active) || (rename && !name.trim())}>
            {rename ? t("common.save") : t("conversation.delete")}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}
