import { SignatureField } from "@/components/motion/signature-field"
import { TechnologyArt } from "@/components/technology/technology-art"
import { creationUrl } from "@/lib/creation-navigation"
import { useAuth } from "@/auth"
import { Activity, ArrowLeft, Boxes, Eye, Network, Pencil, Play, Save, Settings, Sparkles, Wrench } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { useNavigate, useParams, useSearchParams } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { OverflowActions } from "@/components/overflow-actions"
import { TeamGlyph } from "@/components/orbit-art"
import { Notice } from "@/components/notice"
import { RunStatusBadge } from "@/components/run-status-badge"
import { DeleteTreeDialog } from "@/components/tree/delete-tree-dialog"
import { TestRunDialog } from "@/components/test-run-dialog"
import { ConnectTab } from "@/components/tree/connect-tab"
import { AgentHierarchy } from "@/components/tree/agent-hierarchy"
import { ToolStatusBadge } from "@/components/tools/tool-status-badge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { CardDescription, CardTitle } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, type ProviderConnection, type ProviderModel, type Run, type ToolConnection, type TreeDetail } from "@/lib/api"

const tabs = {
  Overview: "trees.overview",
  Tools: "nav.tools",
  Connect: "trees.connect",
  Runs: "nav.runs",
  Versions: "trees.versions",
  Settings: "trees.settings",
} as const

type TeamTab = keyof typeof tabs

export function TreeDetailPage() {
  const { t, i18n } = useTranslation()
  const { can } = useAuth()
  const { treeId } = useParams()
  const navigate = useNavigate()
  const [tree, setTree] = useState<TreeDetail | null>(null)
  const [tools, setTools] = useState<ToolConnection[]>([])
  const [runs, setRuns] = useState<Run[]>([])
  const [runsLoading, setRunsLoading] = useState(false)
  const [runsError, setRunsError] = useState<string | null>(null)
  const [providers, setProviders] = useState<ProviderConnection[]>([])
  const [models, setModels] = useState<ProviderModel[]>([])
  const [testOpen, setTestOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [params, setParams] = useSearchParams()
  const requestedTab = params.get("tab") // The legacy agents view resolves to the merged overview.
  const mayViewRuns = can("view_executions")
  const mayViewTools = can("manage_tools_mcp")
  const mayViewModels = can("manage_providers_models")
  const visibleTabs = (Object.keys(tabs) as TeamTab[]).filter(item => item !== "Runs" || mayViewRuns)
  const tab = visibleTabs.find(item => item.toLowerCase() === requestedTab) ?? "Overview"
  const setTab = (item: TeamTab) => setParams(current => {
    const next = new URLSearchParams(current)
    if (item === "Overview") next.delete("tab")
    else next.set("tab", item.toLowerCase())
    return next
  })
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null)
  const [templateDialogOpen, setTemplateDialogOpen] = useState(false)
  const [templateSaving, setTemplateSaving] = useState(false)
  const [templateFields, setTemplateFields] = useState({ name: "", description: "", category: "general" })

  useEffect(() => {
    if (!treeId) return
    let active = true
    setLoading(true)
    setNotice(null)
    setTools([])
    setProviders([])
    setModels([])
    api.getTree(treeId)
      .then(item => {
        if (!active) return
        setTree(item)
        setLoading(false)
        if (mayViewTools) void api.listTools().then(items => {
          if (active) setTools(items)
        }).catch(() => {
          // The current version retains saved names for assigned tools.
        })
        if (mayViewModels) void api.listProviders().then(async items => {
          if (!active) return
          setProviders(items)
          const uniqueProviderIds = [...new Set(item.version.agents.map(agent => agent.provider_connection_id))]
          const results = await Promise.allSettled(items.filter(provider => uniqueProviderIds.includes(provider.id))
            .map(provider => api.listModels(provider.id, true)))
          if (active) setModels(results.flatMap(result => result.status === "fulfilled" ? result.value : []))
        }).catch(() => {
          // Nodes can render with saved model identifiers when the catalog is unavailable.
        })
      })
      .catch((error: unknown) => {
        if (!active) return
        setTree(null)
        setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to load Tree" })
        setLoading(false)
      })
    return () => { active = false }
  }, [treeId, mayViewTools, mayViewModels])

  useEffect(() => {
    if (tab !== "Runs" || !treeId || !mayViewRuns) return
    let active = true
    setRunsLoading(true)
    setRunsError(null)
    api.listTreeRuns(treeId).then(items => {
      if (active) setRuns(items)
    }).catch((error: unknown) => {
      if (active) setRunsError(error instanceof Error ? error.message : t("phase4.runsUnavailable"))
    }).finally(() => {
      if (active) setRunsLoading(false)
    })
    return () => { active = false }
  }, [tab, treeId, mayViewRuns, t])

  const toolsById = useMemo(() => new Map(tools.map(tool => [tool.id, tool])), [tools])

  async function remove() {
    if (!tree) return
    try { await api.deleteTree(tree.id); navigate("/trees") }
    catch (error) { setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to delete Tree" }) }
  }

  async function saveAsTemplate() {
    if (!treeId || !templateFields.name.trim() || !templateFields.category.trim()) return
    setTemplateSaving(true)
    try {
      await api.saveTreeAsTemplate(treeId, templateFields)
      setTemplateDialogOpen(false)
      setNotice({ tone: "success", message: t("templatesV3.savedFromTree") })
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : t("templatesV3.saveError") })
    } finally { setTemplateSaving(false) }
  }

  if (loading) return <div className="space-y-4"><Skeleton className="h-10 w-72" /><Skeleton className="h-96 w-full" /></div>
  if (!tree) return <div className="space-y-4">{notice ? <Notice {...notice} onDismiss={() => setNotice(null)} /> : null}<Button variant="outline" onClick={() => navigate("/trees")}><ArrowLeft className="size-4" />{t("uiCopy.backToTrees")}</Button></div>

  const mayEdit = can("manage_trees_agents") && (tree.status === "draft" || tree.status === "ready")
  const builder = () => navigate(`/trees/${tree.id}/build`)
  const secondary = visibleTabs.filter(item => item === "Connect" || item === "Runs" || item === "Settings")

  return (
    <div className="team-detail space-y-4" data-team-view={tab.toLowerCase()}>
      <header className="team-detail-header tech-section">
        <TechnologyArt kind="neural" location="team-overview-heading" seed={tree.id} className="tech-corner" ambient /><SignatureField scene="organization" />
        <button type="button" className="team-back" onClick={() => navigate("/trees")}>
          <ArrowLeft className="size-4" />{t("phase41.teamLibrary")}
        </button>
        <div className="team-heading">
          <div className="team-identity">
            <div className="team-heading-glyph"><TeamGlyph managers={tree.managers_count} specialists={tree.specialists_count} /></div>
            <div className="min-w-0">
              <h1>{tree.name}</h1>
              {tree.description && <p>{tree.description}</p>}
              <div className="team-heading-meta">
                <Badge variant={tree.status === "ready" || tree.status === "published" ? "success" : "secondary"}>{t(`status.${tree.status}`)}</Badge>
                <button type="button" className="team-version-link" onClick={() => setTab("Versions")} aria-current={tab === "Versions" ? "page" : undefined}>
                  {t("designV3.version")} {tree.version.version_number}
                </button>
              </div>
            </div>
          </div>
          <div className="team-actions">
            <Button onClick={() => setTestOpen(true)}><Play className="size-4" />{t("refinement.runTeam")}</Button>
            {mayEdit && <Button variant="outline" onClick={() => navigate(`/trees/${tree.id}/edit`)}><Pencil className="size-4" />{t("refinement.editTeam")}</Button>}
            <OverflowActions>
              {mayEdit && <Button variant="ghost" onClick={builder}><Network className="size-4" />{t("refinement.visualBuilder")}</Button>}
              {mayViewRuns && <Button variant="ghost" onClick={() => navigate(`/trees/${tree.id}/playground`)}><Play className="size-4" />{t("refinement.playground")}</Button>}
              {mayViewRuns && <Button variant="ghost" onClick={() => navigate(`/trees/${tree.id}/live`)}><Activity className="size-4" />{t("live.title")}</Button>}
              {mayEdit && tree.status === "draft" && tree.version.architect_provenance && <Button variant="ghost" onClick={() => navigate(creationUrl("/trees/new/architect", "team", { draft: tree.id }))}><Sparkles className="size-4" />{t("architect.reviewDraft")}</Button>}
              {can("manage_trees_agents") && <Button variant="ghost" onClick={() => {
                void api.duplicateTree(tree.id)
                  .then(copy => navigate(`/trees/${copy.id}/edit`))
                  .catch(error => setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to duplicate team" }))
              }}><Save className="size-4" />Duplicate Team</Button>}
              {can("manage_trees_agents") && <Button variant="ghost" onClick={() => {
                setTemplateFields({ name: tree.name, description: tree.description, category: "general" })
                setTemplateDialogOpen(true)
              }}><Save className="size-4" />{t("templatesV3.saveAsTemplate")}</Button>}
              <div className="team-menu-divider" aria-hidden="true" />
              {secondary.map(item => <Button key={item} variant="ghost" aria-current={tab === item ? "page" : undefined} onClick={() => setTab(item)}>{t(tabs[item])}</Button>)}
            </OverflowActions>
          </div>
        </div>
      </header>
      {notice && <Notice {...notice} onDismiss={() => setNotice(null)} />}
      {tab !== "Overview" && <button className="team-back" type="button" onClick={() => setTab("Overview")}>
        <ArrowLeft className="size-4" />{t("refinement.overviewLink")}
      </button>}
      {tab === "Overview" && <AgentHierarchy key={tree.id} tree={tree} providers={providers} models={models} tools={tools}
        onAssignments={() => setTab("Tools")} canEdit={can("manage_trees_agents")} />}
      {tab === "Tools" && <section className="min-w-0" aria-labelledby="team-assignment-heading">
        <div className="pb-4">
          <CardTitle id="team-assignment-heading" className="flex items-center gap-2"><Wrench className="size-5" />{t("designV3.toolAssignments")}</CardTitle>
          <CardDescription>{t("designV3.toolsHelp")}</CardDescription>
        </div>
        {tree.version.tool_assignments.length ? <ul className="team-assignment-list">
          {tree.version.tool_assignments.map(item => {
            const tool = toolsById.get(item.tool_connection_id)
            const agent = tree.version.agents.find(candidate => candidate.id === item.agent_config_id)
            return <li key={`${item.agent_config_id}:${item.tool_connection_id}`}>
              <div className="min-w-0 break-words">
                <strong>{tool?.name ?? item.tool_reference?.name ?? t("refinement.toolUnavailable")}</strong>
                {item.tool_reference?.deleted && <span className="ml-2 text-destructive">{t("refinement.resourceRemoved")}</span>}
                {agent && <p className="text-muted-foreground">{agent.name}</p>}
              </div>
              {tool && <ToolStatusBadge status={tool.status} />}
            </li>
          })}
        </ul> : <p className="text-sm text-muted-foreground">{t("designV3.noTools")}</p>}
      </section>}
      {tab === "Connect" ? <ConnectTab tree={tree} /> : null}
      {tab === "Runs" && (runsLoading ? <Skeleton className="h-28 w-full" /> : runsError
        ? <Notice tone="error" message={runsError} onDismiss={() => setRunsError(null)} />
        : <RunsTab runs={runs} onView={run => navigate(`/executions/${run.id}`)} />)}
      {tab === "Versions" ? <section className="min-w-0"><div className="py-4"><CardTitle className="flex items-center gap-2"><Boxes className="size-5" />{t("trees.versions")}</CardTitle><CardDescription>{t("designV3.versionsHelp")}</CardDescription></div><div><div className="flex items-center justify-between rounded-lg border border-border p-4"><div><p className="font-medium">{t("designV3.version")} {tree.version.version_number}</p><p className="mt-1 text-xs text-muted-foreground">{t("treeV3.created")} {new Date(tree.version.created_at).toLocaleString(i18n.language)}</p></div><Badge variant="secondary">{t(`status.${tree.version.status}`)}</Badge></div></div></section> : null}
      {tab === "Settings" ? <section className="min-w-0"><div className="py-4"><CardTitle className="flex items-center gap-2"><Settings className="size-5" />{t("trees.settings")}</CardTitle><CardDescription>{t("designV3.settingsHelp")}</CardDescription></div><div><Button variant="outline" className="border-destructive/30 text-destructive hover:bg-danger-subtle" onClick={() => { setNotice(null); setDeleteOpen(true) }}>{t("designV3.deleteTree")}</Button></div></section> : null}
      <DeleteTreeDialog error={notice?.tone === "error" ? notice.message : undefined} name={tree.name} open={deleteOpen} onOpenChange={setDeleteOpen} onConfirm={remove} />
      <TestRunDialog tree={tree} open={testOpen} onOpenChange={setTestOpen} onFinished={(run) => setRuns((current) => [run, ...current.filter((item) => item.id !== run.id)])} />
      <Dialog open={templateDialogOpen} onOpenChange={setTemplateDialogOpen}><DialogContent><DialogHeader><DialogTitle>{t("templatesV3.saveAsTemplate")}</DialogTitle><DialogDescription>{t("templatesV3.saveHelp")}</DialogDescription></DialogHeader><div className="space-y-4"><div className="space-y-2"><Label htmlFor="saved-template-name">{t("templatesV3.name")}</Label><Input id="saved-template-name" value={templateFields.name} onChange={event => setTemplateFields(value => ({ ...value, name: event.target.value }))} /></div><div className="space-y-2"><Label htmlFor="saved-template-category">{t("templatesV3.category")}</Label><Input id="saved-template-category" value={templateFields.category} onChange={event => setTemplateFields(value => ({ ...value, category: event.target.value }))} /></div><div className="space-y-2"><Label htmlFor="saved-template-description">{t("templatesV3.descriptionField")}</Label><Textarea id="saved-template-description" value={templateFields.description} onChange={event => setTemplateFields(value => ({ ...value, description: event.target.value }))} /></div></div><DialogFooter><Button variant="outline" onClick={() => setTemplateDialogOpen(false)}>{t("common.cancel")}</Button><Button disabled={templateSaving || !templateFields.name.trim() || !templateFields.category.trim()} onClick={() => void saveAsTemplate()}>{templateSaving ? t("templatesV3.saving") : t("templatesV3.saveTemplate")}</Button></DialogFooter></DialogContent></Dialog>
    </div>
  )
}

function shortValue(value: unknown) {
  const rendered = typeof value === "string" ? value : JSON.stringify(value)
  return rendered.length > 70 ? `${rendered.slice(0, 67)}…` : rendered
}

function RunsTab({ runs, onView }: { runs: Run[]; onView: (run: Run) => void }) {
  const { t, i18n } = useTranslation()
  return <section className="min-w-0"><div className="py-4"><CardTitle>{t("designV3.history")}</CardTitle><CardDescription>{t("designV3.historyHelp")}</CardDescription></div><div className="p-0">{runs.length ? <Table><TableHeader><TableRow><TableHead>Run ID</TableHead><TableHead>{t("common.status")}</TableHead><TableHead>{t("designV3.source")}</TableHead><TableHead>{t("runs.started")}</TableHead><TableHead>{t("runs.duration")}</TableHead><TableHead>{t("live.input")}</TableHead><TableHead>{t("designV3.output")}</TableHead><TableHead /></TableRow></TableHeader><TableBody>{runs.map((run) => <TableRow key={run.id}><TableCell className="font-mono text-xs">{run.id.slice(0, 8)}</TableCell><TableCell><RunStatusBadge status={run.status} /></TableCell><TableCell className="text-xs text-muted-foreground">{run.invocation_source}</TableCell><TableCell>{new Date(run.started_at).toLocaleString(i18n.language)}</TableCell><TableCell>{run.duration_ms == null ? "—" : `${run.duration_ms} ms`}</TableCell><TableCell className="max-w-40 truncate text-xs text-muted-foreground">{shortValue(run.input)}</TableCell><TableCell className="max-w-40 truncate text-xs text-muted-foreground">{run.output ? shortValue(run.output.value) : run.error_code ?? "—"}</TableCell><TableCell><Button variant="ghost" onClick={() => onView(run)}><Eye className="size-4" />{t("runs.view")}</Button></TableCell></TableRow>)}</TableBody></Table> : <p className="p-8 text-center text-sm text-muted-foreground">{t("designV3.emptyExecutionsHelp")}</p>}</div></section>
}
