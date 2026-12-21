import { TechnologyArt } from "@/components/technology/technology-art"
import { CreateTreeMenu } from "@/components/create-tree-menu"
import { ArrowUpRight, Copy, Ellipsis, FileCode2, LayoutGrid, List, Network, Pencil, Play, Plug, Search, Trash2 } from "lucide-react"
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { useAuth } from "@/auth"
import { useChatFirst } from "@/components/chat-first/experience"
import { EmptyState } from "@/components/empty-state"
import { DeleteTreeDialog } from "@/components/tree/delete-tree-dialog"
import { TeamGlyph } from "@/components/orbit-art"
import { Notice } from "@/components/notice"
import { PageHeader } from "@/components/page-header"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import { api, type TreeListItem, type TreeStatus } from "@/lib/api"

const treeStatuses: TreeStatus[] = ["draft", "ready", "published", "paused", "archived"]

function statusVariant(status: TreeListItem["status"]): "success" | "secondary" | "warning" | "default" {
  if (status === "ready" || status === "published") return "success"
  if (status === "paused") return "warning"
  if (status === "draft" || status === "archived") return "secondary"
  return "default"
}

function TeamCardFooter({ tree, onDelete, onDuplicate }: { tree: TreeListItem; onDelete: () => void; onDuplicate: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { can } = useAuth()
  const preview = useChatFirst()
  const editable = can("manage_trees_agents")
  const [expanded, setExpanded] = useState(false)
  const footer = useRef<HTMLElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const actionsId = useId()
  const ready = tree.status === "ready" || tree.status === "published"

  useEffect(() => {
    if (!expanded) return
    function closeOnOutsideClick(event: MouseEvent) {
      if (event.target instanceof Node && !footer.current?.contains(event.target)) setExpanded(false)
    }
    document.addEventListener("click", closeOnOutsideClick)
    return () => document.removeEventListener("click", closeOnOutsideClick)
  }, [expanded])

  return (
    <footer
      ref={footer}
      className="team-card-footer"
      onKeyDown={event => {
        if (event.key !== "Escape" || !expanded) return
        event.stopPropagation()
        setExpanded(false)
        trigger.current?.focus()
      }}
    >
      <div className="team-card-counts">
        {ready && <strong>{t("refinement.agentCount", { count: 1 + tree.managers_count + tree.specialists_count })}</strong>}
        <span>{t("refinement.managerCount", { count: tree.managers_count })}</span>
        <span>{t("refinement.specialistCount", { count: tree.specialists_count })}</span>
      </div>
      <div className="team-actions">
        <Button size="sm" variant="outline" onClick={() => navigate(`/trees/${tree.id}`)}>{t("common.open")}<ArrowUpRight className="size-3.5" /></Button>
        <Button
          asChild
          className="team-card-action-toggle"
          size="icon"
          variant="ghost"
        >
          <button
            ref={trigger}
            type="button"
            aria-label={t("refinement.moreActions")}
            aria-expanded={expanded}
            aria-controls={actionsId}
            onClick={() => setExpanded(open => !open)}
          >
            <Ellipsis aria-hidden="true" className="size-5" />
          </button>
        </Button>
      </div>
      <div id={actionsId} className="team-card-extra-actions" hidden={!expanded}>
        {editable && (tree.status === "draft" || tree.status === "ready") && (
          <Button size="sm" variant="ghost" onClick={() => navigate(`/trees/${tree.id}?mode=edit`)}><Pencil className="size-4" />{t("common.edit")}</Button>
        )}
        {ready && can("use_trees") && can("view_executions") && <Button size="sm" variant="ghost" onClick={() => navigate(`/trees/${tree.id}/playground`)}><Play size={15} />{t("refinement.playground")}</Button>}
        {preview && ready && can("use_trees") && <Button size="sm" variant="ghost" onClick={() => navigate(`/chat?tree=${encodeURIComponent(tree.id)}`)}>{t("chatFirst.useTeam")}</Button>}
        {preview && <Button size="sm" variant="ghost" onClick={() => navigate(`/chat?panel=history&teamHistory=${encodeURIComponent(tree.id)}`)}>{t("chatFirst.conversationLinks")}</Button>}
        {preview && can("view_executions") && <Button size="sm" variant="ghost" onClick={() => navigate(`/executions?tree_id=${encodeURIComponent(tree.id)}`)}>{t("chatFirst.runLinks")}</Button>}
        <Button size="sm" variant="ghost" onClick={() => navigate(`/trees/${tree.id}?tab=connect`)}><Plug size={15} />{t("teamWorkspace.connect")}</Button>
        {editable && <Button size="sm" variant="ghost" onClick={onDuplicate}><Copy size={15} />{t("teamWorkspace.duplicate")}</Button>}
        {editable && <Button size="sm" variant="ghost" className="text-destructive" onClick={() => {
          trigger.current?.focus()
          setExpanded(false)
          onDelete()
        }}><Trash2 className="size-4" />{t("common.delete")}</Button>}
      </div>
    </footer>
  )
}

export function TreeListPage() {
  const { t, i18n } = useTranslation()
  const preview = useChatFirst()
  const [view, setView] = useState<"grid" | "list">("grid")
  const [sort, setSort] = useState("recent")
  const [trees, setTrees] = useState<TreeListItem[]>([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState("")
  const [status, setStatus] = useState("")
  const [deleting, setDeleting] = useState<TreeListItem | null>(null)
  const [notice, setNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null)
  const visibleTrees = useMemo(() => {
    const query = search.trim().toLocaleLowerCase(i18n.language)
    const visible = trees.filter(tree => (!status || tree.status === status)
      && `${tree.name} ${tree.description}`.toLocaleLowerCase(i18n.language).includes(query))
    const names = new Intl.Collator(i18n.language)
    return visible.sort((a, b) => sort === "name"
      ? names.compare(a.name, b.name)
      : Date.parse(b.updated_at) - Date.parse(a.updated_at))
  }, [trees, search, status, sort, i18n.language])

  async function duplicate(tree: TreeListItem) {
    try {
      const result = await api.duplicateTree(tree.id)
      setTrees(items => [result, ...items])
      setNotice({ tone: "success", message: t("teamWorkspace.duplicated", { name: result.name }) })
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("common.error") })
    }
  }

  const load = useCallback(async () => {
    setLoading(true)
    try { setTrees(await api.listTrees()) }
    catch (error) { setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to load Trees" }) }
    finally { setLoading(false) }
  }, [])
  useEffect(() => { void load() }, [load])

  async function remove(tree: TreeListItem) {
    try {
      await api.deleteTree(tree.id)
      setTrees((items) => items.filter((item) => item.id !== tree.id))
      setDeleting(null)
      setNotice({ tone: "success", message: t("integrationPolish.treeDeleted") })
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to delete Tree" })
    }
  }

  return (
    <div className={`team-library space-y-4${preview ? " cf-page cf-teams" : ""}`}>
      <DeleteTreeDialog error={notice?.tone === "error" ? notice.message : undefined} name={deleting?.name ?? ""} open={Boolean(deleting)} onOpenChange={open => { if (!open) setDeleting(null) }} onConfirm={async () => { if (deleting) await remove(deleting) }} />
      <PageHeader
        title={t(preview ? "chatFirst.multiAgent" : "phase41.teamLibrary")}
        description={t("phase41.libraryHelp")}
        action={
          <>
            {preview && (
              <Button asChild variant="outline">
                <Link to="/templates"><FileCode2 className="size-4" aria-hidden="true" />{t("nav.templates")}</Link>
              </Button>
            )}
            <CreateTreeMenu />
          </>
        }
      />
      {notice ? <Notice {...notice} onDismiss={() => setNotice(null)} /> : null}
      {!loading && trees.length > 0 && <div className="studio-index-filters">
        <div className="studio-search tech-search tech-interactive"><Search aria-hidden="true" /><Input type="search" aria-label={t("treeListUx.search")} placeholder={t("treeListUx.search")} value={search} onChange={event => setSearch(event.target.value)} />{!preview && <TechnologyArt kind="neural" location="team-search" />}</div>
        <Select aria-label={t("common.status")} value={status} onChange={event => setStatus(event.target.value)}>
          <option value="">{t("runs.all")}</option>
          {treeStatuses.map(option => <option key={option} value={option}>{t(`status.${option}`)}</option>)}
        </Select>
        <Select aria-label={t("teamWorkspace.sort")} value={sort} onChange={event => setSort(event.target.value)}>
          <option value="recent">{t("teamWorkspace.recent")}</option>
          <option value="name">{t("teamWorkspace.nameOrder")}</option>
        </Select>
        <div className="team-library-views" role="group" aria-label={t("teamWorkspace.view")}>
          <Button type="button" size="icon" variant={view === "grid" ? "outline" : "ghost"} aria-label={t("teamWorkspace.grid")} aria-pressed={view === "grid"} onClick={() => setView("grid")}><LayoutGrid size={17} /></Button>
          <Button type="button" size="icon" variant={view === "list" ? "outline" : "ghost"} aria-label={t("teamWorkspace.list")} aria-pressed={view === "list"} onClick={() => setView("list")}><List size={17} /></Button>
        </div>
        <span role="status">{t("phase4.treeCount", { count: visibleTrees.length })}</span>
      </div>}
      {loading ? <div className="space-y-3 rounded-xl border border-border bg-card p-5">{[0, 1, 2].map((item) => <Skeleton key={item} className="h-14 w-full" />)}</div> : trees.length === 0 ? <EmptyState title={t("trees.empty")} description={t("trees.emptyHelp")} icon={Network} /> : visibleTrees.length === 0 ? <p className="rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted-foreground">{t("treeListUx.noMatches")}</p> : (
        <ul className="team-library-grid" data-view={view}>
          {visibleTrees.map(tree => (
            <li key={tree.id}>
              <article className="team-library-card tech-section tech-interactive">
                {!preview && <TechnologyArt kind="neural" location="team-library-card" seed={tree.id} className="tech-corner" />}
                <div className="team-card-identity">
                  <div className="team-card-glyph"><TeamGlyph managers={tree.managers_count} specialists={tree.specialists_count} /></div>
                  <div className="min-w-0">
                    <div className="team-card-title">
                      <h2>{tree.name}</h2>
                      <Badge variant={statusVariant(tree.status)}>{t(`status.${tree.status}`)}</Badge>
                    </div>
                    <p>{tree.description || t("trees.noDescription")}</p>
                    {preview && <div className="cf-team-meta">
                      {tree.version_number > 0 && <span>{t("chatFirst.teamVersion", {version:tree.version_number})}</span>}
                      {tree.model_ids?.length ? <span>{tree.model_ids.join(", ")}</span> : null}
                    </div>}
                  </div>
                </div>
                <TeamCardFooter tree={tree} onDuplicate={() => void duplicate(tree)} onDelete={() => { setNotice(null); setDeleting(tree) }} />
              </article>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
