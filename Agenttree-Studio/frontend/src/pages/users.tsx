import { TechnologyArt } from "@/components/technology/technology-art"
import { ChevronRight, Search, ShieldCheck, UserRound, UserRoundPlus, UsersRound } from "lucide-react"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { useTranslation } from "react-i18next"
import { api, type AccessProfile, type AccessProfileOption, type Permission, type StudioUser, type TreeAccessMode, type TreeListItem } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { PageHeader } from "@/components/page-header"
import { Badge } from "@/components/ui/badge"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import "./users.css"

const permissionOptions: Permission[] = ["use_trees", "manage_trees_agents", "manage_secrets", "manage_providers_models", "manage_tools_mcp", "view_executions"]

export function UsersPage() {
  const { t } = useTranslation()
  const [users, setUsers] = useState<StudioUser[]>([])
  const [trees, setTrees] = useState<TreeListItem[]>([])
  const [editorOpen, setEditorOpen] = useState(false)
  const [userSearch, setUserSearch] = useState("")
  const [loadError, setLoadError] = useState("")
  const editorTrigger = useRef<HTMLButtonElement>(null)
  const createButton = useRef<HTMLButtonElement>(null)
  const [selected, setSelected] = useState<StudioUser | null>(null)
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [confirmation, setConfirmation] = useState("")
  const [admin, setAdmin] = useState(false)
  const [active, setActive] = useState(true)
  const [grants, setGrants] = useState<Permission[]>(["use_trees"])
  const [profiles, setProfiles] = useState<AccessProfileOption[]>([])
  const [profile, setProfile] = useState<AccessProfile | "custom">("chat")
  const [treeIds, setTreeIds] = useState<string[]>([])
  const [treeAccessMode, setTreeAccessMode] = useState<TreeAccessMode>("selected")
  const [treeSearch, setTreeSearch] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    void Promise.all([api.listUsers(), api.listTrees(), api.accessProfiles()])
      .then(([userRows, treeRows, profileRows]) => { setUsers(userRows); setTrees(treeRows); setProfiles(profileRows.profiles) })
      .catch(() => setLoadError(t("errors.generic")))
      .finally(() => setLoading(false))
  }, [t])

  function choose(user: StudioUser | null) {
    setSelected(user); setUsername(user?.username ?? ""); setPassword(""); setConfirmation("")
    setAdmin(user?.is_admin ?? false); setActive(user?.is_active ?? true)
    const nextGrants = user?.permissions ?? ["use_trees"]
    setGrants(nextGrants)
    setProfile(profiles.find(option => option.permissions.length === nextGrants.length && option.permissions.every(permission => nextGrants.includes(permission)))?.id ?? (user ? "custom" : "chat")); setTreeIds(user?.allowed_tree_ids ?? []); setTreeAccessMode(user?.tree_access_mode ?? "selected"); setTreeSearch(""); setError("")
  }

  function openEditor(user: StudioUser | null, trigger: HTMLButtonElement) {
    editorTrigger.current = trigger
    choose(user)
    setEditorOpen(true)
  }

  function closeEditor() {
    setEditorOpen(false)
    choose(null)
  }

  function toggle<T>(values: T[], item: T, setter: (next: T[]) => void) {
    setter(values.includes(item) ? values.filter(value => value !== item) : [...values, item])
  }

  function chooseProfile(next: AccessProfile | "custom") {
    setProfile(next)
    if (next !== "custom") setGrants(profiles.find(option => option.id === next)?.permissions ?? [])
  }
  function changePermission(permission: Permission) {
    setProfile("custom")
    toggle(grants, permission, setGrants)
  }
  function enableChat() {
    setProfile("custom")
    setGrants(current => current.includes("use_trees") ? current : [...current, "use_trees"])
  }

  async function save(event: FormEvent) {
    event.preventDefault(); if (busy || loading || !profiles.length) return; setError("")
    if (password && password !== confirmation) { setError(t("auth.passwordMismatch")); return }
    setBusy(true)
    try {
      const profilePayload = !admin && profile !== "custom" ? { access_profile: profile } : {}
      const canTogglePrimaryActive = !!selected?.is_primary_admin && users.some(u => u.id !== selected.id && u.is_admin && u.is_active)
      const result = selected
        ? await api.updateUser(selected.id, { is_admin: selected.is_primary_admin ? true : admin, is_active: selected.is_primary_admin && !canTogglePrimaryActive ? true : active, permissions: grants, allowed_tree_ids: treeIds, tree_access_mode: treeAccessMode, ...profilePayload })
        : await api.createUser({ username, password, is_admin: admin, permissions: grants, allowed_tree_ids: treeIds, tree_access_mode: treeAccessMode, ...profilePayload })
      if (selected && password) await api.resetUserPassword(selected.id, password)
      setUsers(current => [...current.filter(user => user.id !== result.id), result].sort((a, b) => a.username.localeCompare(b.username)))
      closeEditor()
    } catch { setError(t("auth.saveFailed")) }
    finally { setBusy(false) }
  }

  async function remove() {
    if (busy || !selected || selected.is_primary_admin || !window.confirm(t("auth.confirmDelete"))) return
    setBusy(true)
    try { await api.deleteUser(selected.id); setUsers(current => current.filter(item => item.id !== selected.id)); closeEditor() }
    catch { setError(t("auth.saveFailed")) }
    finally { setBusy(false) }
  }

  const role = (user: StudioUser) => user.is_primary_admin ? t("accountUx.primaryAdmin") : user.is_admin ? t("accountUx.administrator") : t("accountUx.user")
  const packageLabel = (user: StudioUser) => { const match = profiles.find(option => option.permissions.length === user.permissions.length && option.permissions.every(permission => user.permissions.includes(permission))); return t(match ? `userAccess.profiles.${match.id}.title` : "userAccess.custom") }
  const accessLabel = (user: StudioUser) => user.is_admin ? t("auth.allTrees") : user.tree_access_mode === "all" ? t("auth.allTrees") : t("auth.selectedCount", { count: user.allowed_tree_ids.length })
  const visibleTrees = trees.filter(tree => tree.name.toLocaleLowerCase().includes(treeSearch.trim().toLocaleLowerCase()))
  function selectAllVisible() {
    const ids = visibleTrees.map(tree => tree.id)
    setTreeIds(current => ids.every(id => current.includes(id)) ? current.filter(id => !ids.includes(id)) : [...new Set([...current, ...ids])])
  }
  const visibleUsers = users.filter(user => user.username.toLocaleLowerCase().includes(userSearch.trim().toLocaleLowerCase()))

  return <div className="users-workspace">
    <PageHeader title={t("auth.users")} description={t("usersV2.description")} action={
      <Button asChild>
        <button ref={createButton} type="button" onClick={event => openEditor(null, event.currentTarget)} aria-haspopup="dialog">
          <UserRoundPlus className="size-4" aria-hidden="true" />{t("auth.createUser")}
        </button>
      </Button>
    } />
    {loadError && <p role="alert" className="text-sm text-destructive">{loadError}</p>}
    <section className="users-directory" aria-label={t("auth.users")}>
      <div className="users-toolbar">
        <div className="users-count">
          <UsersRound className="size-[18px]" aria-hidden="true" />
          <span>{t("usersV3.accountCount", { count: visibleUsers.length })}</span>
        </div>
        <div className="users-search tech-search tech-interactive">
          <Search className="size-4" aria-hidden="true" />
          <Input type="search" aria-label={t("usersV3.search")} placeholder={t("usersV3.search")} value={userSearch} onChange={event => setUserSearch(event.target.value)} />
          <TechnologyArt kind="archive" location="users-search" />
        </div>
      </div>
      {loading && <p role="status" className="users-empty">{t("common.loading")}</p>}
      {!loading && !users.length && !loadError && <p className="users-empty">{t("usersV3.empty")}</p>}
      {users.length > 0 && !visibleUsers.length && <p role="status" className="users-empty">{t("usersV3.noMatches")}</p>}
      {visibleUsers.length > 0 && <ul className="users-directory-list">
        {visibleUsers.map(user => <li key={user.id}>
          <button type="button" className="users-row" aria-haspopup="dialog" onClick={event => openEditor(user, event.currentTarget)}>
            <span className="users-avatar" data-admin={user.is_admin} aria-hidden="true">
              {user.is_primary_admin ? <ShieldCheck className="size-[18px]" /> : Array.from(user.username)[0]?.toLocaleUpperCase()}
            </span>
            <span className="users-identity">
              <strong>{user.username}</strong>
              <small>{role(user)}{user.is_primary_admin ? ` · ${t("accountUx.fullAccess")}` : ` · ${packageLabel(user)}`}</small>
            </span>
            <span className="users-scope">
              <span>{t("auth.treeAccess")}: {accessLabel(user)}</span>
              <small>{t(user.is_admin || user.permissions.includes("use_trees") ? "userAccess.chatEnabled" : "userAccess.chatDisabled")}</small>
            </span>
            <span className="users-state"><Badge variant={user.is_active ? "success" : "secondary"}>{t(user.is_active ? "auth.active" : "auth.inactive")}</Badge></span>
            <ChevronRight className="users-row-arrow size-4" aria-hidden="true" />
          </button>
        </li>)}
      </ul>}
    </section>
    <Dialog open={editorOpen} onOpenChange={open => { if (!open && !busy) closeEditor() }}>
      <DialogContent className="users-editor" data-motion-panel="drawer" onCloseAutoFocus={event => {
        event.preventDefault()
        const trigger = editorTrigger.current
        if (trigger?.isConnected) trigger.focus()
        else createButton.current?.focus()
      }}>
        <DialogHeader className="users-editor-header">
          <span className="users-avatar" aria-hidden="true">{selected ? <UserRound className="size-[18px]" /> : <UserRoundPlus className="size-[18px]" />}</span>
          <DialogTitle>{t(selected ? "auth.editUser" : "auth.createUser")}</DialogTitle>
          <DialogDescription className="sr-only">{t("usersV2.description")}</DialogDescription>
        </DialogHeader>
        <form onSubmit={save} className="users-editor-form">
          <div className="users-editor-body space-y-4">
            <div className="users-account-fields">
              <label className="users-form-label users-account-name">{t("auth.username")}<Input required disabled={!!selected} value={username} onChange={event => setUsername(event.target.value)} /></label>
              <label className="users-form-label">{selected ? t("auth.resetPassword") : t("auth.password")}<Input type="password" minLength={12} required={!selected} value={password} onChange={event => setPassword(event.target.value)} /></label>
              <label className="users-form-label">{t("auth.confirmPassword")}<Input type="password" minLength={12} required={!selected || !!password} value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label>
            </div>
          <div className="flex gap-6"><label className="flex items-center gap-2"><input type="checkbox" disabled={selected?.is_primary_admin} checked={admin} onChange={event => setAdmin(event.target.checked)} />{t("accountUx.administrator")}</label>{selected && (!selected.is_primary_admin || users.some(u => u.id !== selected.id && u.is_admin && u.is_active)) && <label className="flex items-center gap-2"><input type="checkbox" checked={active} onChange={event => setActive(event.target.checked)} />{t("auth.active")}</label>}</div>
          <fieldset disabled={admin || loading} className="space-y-3"><legend className="font-semibold">{t("userAccess.profileTitle")}</legend>
            <p className="text-sm text-muted-foreground">{admin ? t("userAccess.adminHelp") : t("userAccess.profileHelp")}</p>
            {!admin && <>{profiles.map(option => <label key={option.id} className="users-profile-option"><input className="mt-1" type="radio" aria-label={t(`userAccess.profiles.${option.id}.title`)} name="access-profile" checked={profile === option.id} onChange={() => chooseProfile(option.id)} /><span><strong>{t(`userAccess.profiles.${option.id}.title`)}</strong><span className="mt-1 block text-muted-foreground">{t(`userAccess.profiles.${option.id}.help`)}</span></span></label>)}
              <label className="flex items-center gap-3 text-sm"><input type="radio" name="access-profile" checked={profile === "custom"} onChange={() => chooseProfile("custom")} />{t("userAccess.custom")}</label>
              <details className="motion-expand" open={profile === "custom"}><summary className="cursor-pointer text-sm font-medium">{t("userAccess.advanced")}</summary><div className="mt-3 space-y-3">{permissionOptions.map(permission => <label key={permission} className="flex items-start gap-3 text-sm"><input className="mt-1" type="checkbox" aria-label={t(permission === "use_trees" ? "usersV3.canUseTrees" : `auth.permission.${permission}`)} checked={grants.includes(permission)} onChange={() => changePermission(permission)} /><span><strong>{t(permission === "use_trees" ? "usersV3.canUseTrees" : `auth.permission.${permission}`)}</strong><span className="mt-1 block text-muted-foreground">{t(`userAccess.permissionHelp.${permission}`)}</span></span></label>)}</div></details>
            </>}
          </fieldset>
          <fieldset className="space-y-3 border-t border-border pt-4"><legend className="font-semibold">{t("auth.treeAccess")}</legend>
            {admin ? <p className="text-sm text-muted-foreground">{t("auth.allTrees")} — {t("accountUx.administrator")}</p> : <><p className="text-sm text-muted-foreground">{t("userAccess.scopeHelp")}</p>
              <div className="flex flex-wrap gap-4"><label className="flex items-center gap-2 text-sm"><input type="radio" name="tree-access-mode" checked={treeAccessMode === "selected"} onChange={() => setTreeAccessMode("selected")} />{t("auth.selectedTrees")}</label><label className="flex items-center gap-2 text-sm"><input type="radio" name="tree-access-mode" checked={treeAccessMode === "all"} onChange={() => setTreeAccessMode("all")} />{t("auth.allTrees")}</label></div>
              {treeAccessMode === "all" ? <p className="text-sm text-muted-foreground">{t("auth.allTreesHelp")}</p> : <div className="space-y-3"><p className="text-sm font-medium">{t("auth.availableTrees")}</p><Input aria-label={t("auth.searchTrees")} placeholder={t("auth.searchTrees")} value={treeSearch} onChange={event => setTreeSearch(event.target.value)} /><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={visibleTrees.length > 0 && visibleTrees.every(tree => treeIds.includes(tree.id))} onChange={selectAllVisible} />{t("auth.selectAllVisible")}</label><div className="max-h-64 space-y-2 overflow-y-auto">{visibleTrees.map(tree => <label key={tree.id} className="flex items-center gap-2 text-sm"><input type="checkbox" aria-label={tree.name} checked={treeIds.includes(tree.id)} onChange={() => toggle(treeIds, tree.id, setTreeIds)} /><span>{tree.name}<small className="ml-2 text-muted-foreground">{t(tree.status === "ready" ? "userAccess.treeReady" : "userAccess.treeNotReady")}</small></span></label>)}{!visibleTrees.length && <p className="text-sm text-muted-foreground">{t("auth.noTreesAvailable")}</p>}</div><p className="text-sm text-muted-foreground">{t("auth.selectedCount", { count: treeIds.length })}</p></div>}
            </>}
          </fieldset>
          <section aria-label={t("userAccess.summaryTitle")} className="space-y-2 rounded-md border border-border bg-secondary/30 p-3 text-sm"><strong>{t("userAccess.summaryTitle")}</strong>
            <p>{t("userAccess.scopeSummary", { scope: admin || treeAccessMode === "all" ? t("auth.allTrees") : t("auth.selectedCount", { count: treeIds.length }) })}</p>
            {admin ? <p>{t("userAccess.adminHelp")}</p> : <><ul className="space-y-1">{["use_trees", "manage_trees_agents", "view_executions"].map(permission => <li key={permission}>{t(`userAccess.effect.${permission}.${grants.includes(permission as Permission) ? "allowed" : "denied"}`)}</li>)}</ul><p className="text-muted-foreground">{t("userAccess.privateChats")}</p>
              {grants.some(permission => ["manage_providers_models", "manage_tools_mcp", "manage_secrets"].includes(permission)) && <p>{t("userAccess.sharedResources")}</p>}
              {(treeAccessMode === "all" || treeIds.length > 0) && !grants.includes("use_trees") && <div role="status" className="space-y-2"><p>{t("userAccess.chatBlocked")}</p><Button type="button" variant="outline" onClick={enableChat}>{t("userAccess.enableChat")}</Button></div>}
              {grants.some(permission => ["use_trees", "manage_trees_agents", "view_executions"].includes(permission)) && treeAccessMode === "selected" && !treeIds.length && <p role="status">{t("userAccess.noScope")}</p>}
              {grants.includes("use_trees") && treeAccessMode === "selected" && treeIds.length > 0 && !trees.some(tree => treeIds.includes(tree.id) && tree.status === "ready") && <p role="status">{t("userAccess.noReady")}</p>}
            </>}
          </section>
          </div>
          <div className="users-editor-footer">
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <div className="users-editor-actions">
              {selected && !selected.is_primary_admin && <Button type="button" variant="ghost" className="text-destructive hover:text-destructive" disabled={busy} onClick={() => void remove()}>{t("common.delete")}</Button>}
              <div>
                <Button type="button" variant="outline" disabled={busy} onClick={closeEditor}>{t("common.cancel")}</Button>
                <Button disabled={busy || loading || !profiles.length}>{t("common.save")}</Button>
              </div>
            </div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </div>
}
