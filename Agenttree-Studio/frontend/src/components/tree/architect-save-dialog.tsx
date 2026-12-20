import { Check, FilePenLine, Network } from "lucide-react"
import type { RefObject } from "react"
import { Link } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { ActivityProgress } from "@/components/activity-progress"
import { ConnectionSignal } from "@/components/motion/creative-signals"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Select } from "@/components/ui/select"
import { busySaveStages, type SaveIntent, type SaveState, type TeamDestination } from "@/lib/architect-save"

interface Props {
  open: boolean
  name: string
  intent: SaveIntent
  destination: TeamDestination
  state?: SaveState
  canApprove?: boolean
  canChat: boolean
  canPlayground: boolean
  trigger: RefObject<HTMLButtonElement | null>
  onOpenChange: (open: boolean) => void
  onIntent: (intent: SaveIntent) => void
  onDestination: (value: TeamDestination) => void
  onConfirm: () => void
}
export function ArchitectSaveDialog(props: Props) {
  const { t } = useTranslation()
  const { state, intent, canApprove = true } = props
  const pending = Boolean(state && busySaveStages.has(state.stage))
  const blocked = state?.stage === "changed"
  const destinations: TeamDestination[] = ["teams","overview","builder"]
  if (intent === "ready") {
    if (canApprove && props.canPlayground) destinations.push("playground")
    if (canApprove && props.canChat) destinations.push("chat")
  }
  return <Dialog open={props.open} onOpenChange={open => { if (!pending) props.onOpenChange(open) }}>
    <DialogContent className="architect-save-dialog" onCloseAutoFocus={event => {
      event.preventDefault()
      props.trigger.current?.focus()
    }} onEscapeKeyDown={event => { if (pending) event.preventDefault() }}
      onInteractOutside={event => { if (pending) event.preventDefault() }}>
      <DialogHeader>
        <DialogTitle>{t("teamSave.title")}</DialogTitle>
        <DialogDescription>{props.name}</DialogDescription>
      </DialogHeader>
      <div className="team-save-station">
        <ConnectionSignal state={pending ? "active" : state?.validation?.valid === false || state?.error ? "error" : "idle"} />
        <form onSubmit={event => { event.preventDefault(); props.onConfirm() }} className="space-y-4">
          <fieldset className="team-save-choices" disabled={pending || blocked}>
            <legend className="sr-only">{t("teamSave.lifecycle")}</legend>
            {(["draft","ready"] as const).filter(choice => choice === "draft" || canApprove).map(choice => {
              const Icon = choice === "draft" ? FilePenLine : Network
              return <label key={choice} data-selected={intent === choice}>
                <input type="radio" name="architect-lifecycle" checked={intent === choice} onChange={() => props.onIntent(choice)} />
                <Icon size={19} aria-hidden="true" />
                <span><strong>{t(`teamSave.${choice}`)}</strong><small>{t(`teamSave.${choice}Help`)}</small></span>
              </label>
            })}
          </fieldset>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>{t("teamSave.destination")}</span>
            <Select value={props.destination} disabled={pending || blocked} onChange={event => props.onDestination(event.target.value as TeamDestination)}>
              {destinations.map(value => <option value={value} key={value}>{t(`teamSave.destinations.${value}`)}</option>)}
            </Select>
          </label>
          {pending && <div className="team-save-feedback"><p role="status">{t(`teamSave.stage.${state?.stage}`)}</p><ActivityProgress label={t("teamSave.title")} /></div>}
          {state && !pending && <div className="team-save-feedback" role="alert">
            {state.tree?.status === "draft" && <p className="font-semibold">{t("teamSave.draftPreserved")}</p>}
            <p>{t(`teamSave.stage.${state.stage}`)}</p>
            {state.error && <p>{state.error}</p>}
            {!!state.validation?.errors.length && <details open className="mt-2"><summary>{t("architect.validationIssues")}</summary>
              <ul className="list-disc ps-5">{state.validation.errors.map((issue,index) => <li key={index}>{issue.message}</li>)}</ul>
            </details>}
            {state.tree?.status === "draft" && <div className="mt-2 flex flex-wrap gap-3">
              <Link className="underline" to={`/trees/${encodeURIComponent(state.tree.id)}/build?from=team`}>{t("architect.editBuilder")}</Link>
              <Link className="underline" to={`/trees/new/architect?draft=${encodeURIComponent(state.tree.id)}&from=team`}>{t("teamSave.openReview")}</Link>
            </div>}
            {blocked && state.tree && <Link className="underline" to={`/trees/${encodeURIComponent(state.tree.id)}`}>{t("architect.openTree")}</Link>}
          </div>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={pending} onClick={() => props.onOpenChange(false)}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={pending || blocked || (intent === "ready" && !canApprove)}><Check size={16} aria-hidden="true" />{t(`teamSave.${intent}`)}</Button>
          </DialogFooter>
        </form>
      </div>
    </DialogContent>
  </Dialog>
}
