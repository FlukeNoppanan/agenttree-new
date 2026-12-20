import { KeyRound, LockKeyhole, Plus, Trash2 } from "lucide-react"
import { type FormEvent, useCallback, useEffect, useState } from "react"
import { useTranslation } from "react-i18next"

import { EmptyState } from "@/components/empty-state"
import { Notice } from "@/components/notice"
import { PageHeader } from "@/components/page-header"
import { ResourceDependencyDialog } from "@/components/resource-dependency-dialog"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, type ResourceDependencies, type Secret } from "@/lib/api"

function formatDate(value: string, language: string) {
  return new Intl.DateTimeFormat(language, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value))
}

export function SecretsPage() {
  const { t, i18n } = useTranslation()
  const [secrets, setSecrets] = useState<Secret[]>([])
  const [loading, setLoading] = useState(true)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [name, setName] = useState("")
  const [secretType, setSecretType] = useState("api_key")
  const [value, setValue] = useState("")
  const [notice, setNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null)
  const [inspected, setInspected] = useState<Secret | null>(null)
  const [references, setReferences] = useState<ResourceDependencies | null>(null)
  const [detailError, setDetailError] = useState(false)
  const [editValue, setEditValue] = useState(false)
  const [query, setQuery] = useState("")
  const [deletingSecret, setDeletingSecret] = useState<Secret | null>(null)

  const loadSecrets = useCallback(async () => {
    setLoading(true)
    try {
      setSecrets(await api.listSecrets())
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("adminPolish.secretsLoadError") })
    } finally {
      setLoading(false)
    }
  }, [t])

  useEffect(() => { void loadSecrets() }, [loadSecrets])

  useEffect(() => {
    if (!inspected) return
    let active = true
    setReferences(null)
    setDetailError(false)
    void api.getSecretDependencies(inspected.id).then(result => { if (active) setReferences(result) })
      .catch(() => { if (active) setDetailError(true) })
    return () => { active = false }
  }, [inspected])

  async function replaceValue(event: FormEvent) {
    event.preventDefault()
    if (!inspected || !references || saving || !value.trim()) return
    setSaving(true)
    try {
      const updated = await api.replaceSecret(inspected.id, value, inspected.updated_at)
      setSecrets(items => items.map(item => item.id === updated.id ? updated : item))
      setEditValue(false)
      setInspected(updated)
      setNotice({ tone: "success", message: t("globalProduct.secretUpdated") })
    } catch {
      setNotice({ tone: "error", message: t("adminPolish.secretSaveError") })
    } finally {
      setValue("")
      setSaving(false)
    }
  }

  function resetForm() {
    setName("")
    setSecretType("api_key")
    setValue("")
  }

  function changeDialog(open: boolean) {
    setDialogOpen(open)
    if (!open) resetForm()
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setSaving(true)
    try {
      await api.createSecret({ name, secret_type: secretType, value })
      setValue("")
      await loadSecrets()
      setDialogOpen(false)
      resetForm()
      setNotice({ tone: "success", message: t("adminPolish.secretSaved") })
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("adminPolish.secretSaveError") })
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="operational-page space-y-5">
      <PageHeader
        title={t("globalProduct.vault")}
        description={t("secrets.description")}
        action={<Button onClick={() => setDialogOpen(true)}><Plus className="size-4" />{t("secrets.add")}</Button>}
      />

      <div className="flex items-start gap-2 border-l-2 border-border-strong pl-3 text-sm text-muted-foreground"><LockKeyhole className="mt-0.5 size-4 shrink-0" /><p>{t("adminPolish.secretSafety")}</p></div>

      {!loading && secrets.length > 0 && <div className="product-toolbar">
        <Input type="search" value={query} onChange={event => setQuery(event.target.value)}
          placeholder={t("globalProduct.findSecret")} aria-label={t("globalProduct.findSecret")} />
      </div>}
      {notice ? <Notice {...notice} onDismiss={() => setNotice(null)} /> : null}

      {loading ? (
        <div className="space-y-3 rounded-md border border-border bg-card p-4">
          {[0, 1, 2].map((item) => <Skeleton key={item} className="h-12 w-full" />)}
        </div>
      ) : secrets.length === 0 ? (
        <EmptyState
          title={t("secrets.empty")}
          description={t("secrets.emptyHelp")}
          icon={KeyRound}
        />
      ) : (
        <div className="overflow-hidden border-y border-border bg-card">
          <Table aria-label={t("secrets.title")}>
            <TableHeader><TableRow>
              <TableHead>{t("uiCopy.name")}</TableHead><TableHead>{t("uiCopy.type")}</TableHead><TableHead>{t("uiCopy.maskedValue")}</TableHead>
              <TableHead>{t("uiCopy.created")}</TableHead><TableHead>{t("globalProduct.updated")}</TableHead><TableHead className="text-right">{t("uiCopy.actions")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {secrets.filter(secret => `${secret.name} ${secret.secret_type}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).map((secret) => (
                <TableRow key={secret.id}>
                  <TableCell className="font-medium"><button type="button" className="flex items-center gap-2 text-start hover:underline" onClick={() => {setEditValue(false); setValue(""); setInspected(secret)}}>
                    <KeyRound className="size-3.5 shrink-0 text-muted-foreground" />{secret.name}</button></TableCell>
                  <TableCell className="text-muted-foreground">{secret.secret_type}</TableCell>
                  <TableCell><code className="rounded bg-muted px-2 py-1 text-xs">{secret.masked_value}</code></TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">{formatDate(secret.created_at, i18n.language)}</TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">{formatDate(secret.updated_at, i18n.language)}</TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="icon" onClick={() => setDeletingSecret(secret)} title={t("adminPolish.deleteSecret")} className="text-destructive hover:text-destructive">
                      <Trash2 className="size-4" /><span className="sr-only">{t("uiCopy.delete")}</span>
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <Dialog open={Boolean(inspected)} onOpenChange={open => { if (!open && !saving) { setInspected(null); setEditValue(false); setValue("") } }}>
        {inspected && <DialogContent><DialogHeader>
          <DialogTitle>{inspected.name}</DialogTitle><DialogDescription>{t("globalProduct.vaultHelp")}</DialogDescription>
        </DialogHeader>
        <dl className="product-metrics">
          <div><dt>{t("uiCopy.type")}</dt><dd>{inspected.secret_type}</dd></div>
          <div><dt>{t("globalProduct.updated")}</dt><dd>{formatDate(inspected.updated_at, i18n.language)}</dd></div>
        </dl>
        <h3 className="product-section-title mt-3">{t("globalProduct.references")}</h3>
        {detailError ? <p role="alert">{t("errors.network")}</p> : !references ? <p role="status">{t("common.loading")}</p> :
          references.dependencies.length ? <ul className="product-result-list">{references.dependencies.map((item, index) =>
            <li key={index}>{item.name}</li>)}</ul> : <p>{t("globalProduct.noReferences")}</p>}
        {editValue ? <form onSubmit={replaceValue} className="space-y-3">
          <p className="product-muted">{t("globalProduct.rotationImpact")}</p>
          <Label htmlFor="secret-new-value">{t("uiCopy.value")}</Label><Input id="secret-new-value" type="password" required
            autoComplete="new-password" value={value} onChange={event => setValue(event.target.value)} />
          <DialogFooter><Button type="button" variant="outline" onClick={() => { setEditValue(false); setValue("") }}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving || !value.trim()}>{t("globalProduct.replaceSecret")}</Button></DialogFooter>
        </form> : <DialogFooter><Button variant="outline" disabled={!references} onClick={() => setEditValue(true)}>{t("globalProduct.replaceSecret")}</Button></DialogFooter>}
        </DialogContent>}
      </Dialog>
      <Dialog open={dialogOpen} onOpenChange={changeDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("uiCopy.addSecret")}</DialogTitle>
            <DialogDescription>{t("uiCopy.secretStorageHelp")}</DialogDescription>
          </DialogHeader>
          <form onSubmit={submit}>
            <div className="space-y-4">
              <div className="space-y-2"><Label htmlFor="secret-name">{t("uiCopy.name")}</Label><Input id="secret-name" value={name} onChange={(e) => setName(e.target.value)} placeholder={t("adminPolish.secretNamePlaceholder")} required autoFocus /></div>
              <div className="space-y-2"><Label htmlFor="secret-type">{t("uiCopy.type")}</Label><Input id="secret-type" value={secretType} onChange={(e) => setSecretType(e.target.value)} required /></div>
              <div className="space-y-2"><Label htmlFor="secret-value">{t("uiCopy.value")}</Label><Input id="secret-value" type="password" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="new-password" required /><p className="text-xs text-muted-foreground">{t("uiCopy.thisPlaintextIsClearedFromTheFormImmediatelyAfterSaving")}</p></div>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => changeDialog(false)}>{t("uiCopy.cancel")}</Button>
              <Button type="submit" disabled={saving}>{saving ? t("uiCopy.saving") : t("adminPolish.saveSecret")}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <ResourceDependencyDialog resource={deletingSecret && { id: deletingSecret.id, name: deletingSecret.name, type: "secret" }} inspect={api.getSecretDependencies} remove={api.deleteSecret} onClose={() => setDeletingSecret(null)} onDeleted={async () => { await loadSecrets(); setNotice({ tone: "success", message: t("resourceDeletion.deleted", { type: t("resourceDeletion.types.secret") }) }) }} />
    </div>
  )
}
