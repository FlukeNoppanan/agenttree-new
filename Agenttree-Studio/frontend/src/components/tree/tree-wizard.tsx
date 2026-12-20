import { SignatureField } from "@/components/motion/signature-field"
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Plus,
  Play,
  Save,
  Sparkles,
  Trash2,
  Wrench,
} from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { useNavigate, useParams, useSearchParams } from "react-router-dom"
import { useTranslation } from "react-i18next"

import { AgentEditorDialog } from "@/components/tree/agent-editor-dialog"
import { TestRunDialog } from "@/components/test-run-dialog"
import { AgentForm } from "@/components/tree/agent-form"
import { ManagerCard } from "@/components/tree/manager-card"
import { SpecialistCard } from "@/components/tree/specialist-card"
import { TreeSummary } from "@/components/tree/tree-summary"
import { TreeStructurePreview } from "@/components/tree/tree-structure-preview"
import {
  emptyAgent,
  emptyWizard,
  type WizardAgent,
  type WizardState,
  wizardFromTree,
  wizardPayload,
} from "@/components/tree/types"
import { ValidationPanel } from "@/components/tree/validation-panel"
import { WizardStepper } from "@/components/tree/wizard-stepper"
import { creationBack, creationUrl, readCreationOrigin } from "@/lib/creation-navigation"
import { Notice } from "@/components/notice"
import { ToolStatusBadge } from "@/components/tools/tool-status-badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import {
  api,
  type ProviderConnection,
  type ToolConnection,
  type TreeDetail,
  type TreeValidation,
} from "@/lib/api"

const steps = ["General", "Root Agent", "Managers", "Specialists", "Tools", "Review & Validate"]

type Editor =
  | { kind: "manager"; managerIndex: number | null; value: WizardAgent }
  | { kind: "specialist"; managerIndex: number; specialistIndex: number | null; value: WizardAgent }
  | null

export function TreeWizard() {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const { treeId } = useParams()
  const [searchParams] = useSearchParams()
  const targetAgentId = searchParams.get("agent")
  const origin = readCreationOrigin(searchParams, treeId)
  const back = creationBack(origin, treeId)
  const navigate = useNavigate()
  const [state, setState] = useState<WizardState>(emptyWizard)
  const [step, setStep] = useState(0)
  const [managerCursor, setManagerCursor] = useState(0)
  const [providers, setProviders] = useState<ProviderConnection[]>([])
  const [tools, setTools] = useState<ToolConnection[]>([])
  const [savePrecondition, setSavePrecondition] = useState<{ expected_version_id?: string; expected_updated_at?: string }>({})
  const [currentTreeId, setCurrentTreeId] = useState<string | null>(treeId ?? null)
  const [loadedTree, setLoadedTree] = useState<TreeDetail | null>(null)
  const [architectReviewed, setArchitectReviewed] = useState(false)
  const [loading, setLoading] = useState(Boolean(treeId))
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [editingReady, setEditingReady] = useState(false)
  const [editor, setEditor] = useState<Editor>(null)
  const [validation, setValidation] = useState<TreeValidation | null>(null)
  const [runnableTree, setRunnableTree] = useState<TreeDetail | null>(null)
  const [testOpen, setTestOpen] = useState(false)
  const [notice, setNotice] = useState<{ tone: "success" | "error"; message: string } | null>(null)

  const isArchitectDraft = Boolean(
    loadedTree && loadedTree.status === "draft" && loadedTree.version?.architect_provenance,
  )

  useEffect(() => {
    let active = true
    Promise.all([
      api.listProviders(),
      api.listTools(),
      treeId ? api.getTree(treeId) : Promise.resolve(null),
    ]).then(([providerItems, toolItems, tree]) => {
      if (!active) return
      setProviders(providerItems)
      setTools(toolItems)
      if (tree) {
        const loaded = wizardFromTree(tree)
        setLoadedTree(tree)
        setState(loaded)
        setCurrentTreeId(tree.id)
        setSavePrecondition({ expected_version_id: tree.current_version_id, expected_updated_at: tree.updated_at })
        setEditingReady(tree.status === "ready")
        if (tree.status === "ready") setRunnableTree(tree)
        if (targetAgentId === loaded.root.id) setStep(1)
        loaded.managers.forEach((manager, managerIndex) => {
          if (targetAgentId === manager.agent.id) {
            setStep(2)
            setEditor({ kind: "manager", managerIndex, value: { ...manager.agent } })
          }
          manager.specialists.forEach((specialist, specialistIndex) => {
            if (targetAgentId === specialist.id) {
              setStep(3)
              setManagerCursor(managerIndex)
              setEditor({ kind: "specialist", managerIndex, specialistIndex, value: { ...specialist } })
            }
          })
        })
      }
    }).catch((error) => {
      if (active) setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to load tree draft" })
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [treeId, targetAgentId])

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = "" }
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  function update(mutator: (current: WizardState) => WizardState) {
    setState(mutator)
    setDirty(true)
    setValidation(null)
    setArchitectReviewed(false)
  }

  async function saveDraft(showFeedback = true) {
    if (!state.name.trim()) {
      setStep(0)
      setNotice({ tone: "error", message: "Enter a Tree name before saving the draft." })
      return null
    }
    setSaving(true)
    try {
      const payload = { ...wizardPayload(state), ...savePrecondition }
      const saved = currentTreeId
        ? editingReady ? await api.replaceReadyTree(currentTreeId, payload) : await api.saveTreeDraft(currentTreeId, payload)
        : await api.createTree(payload)
      setCurrentTreeId(saved.id)
      setLoadedTree(saved)
      setEditingReady(saved.status === "ready")
      setSavePrecondition({ expected_version_id: saved.current_version_id, expected_updated_at: saved.updated_at })
      if (editingReady || saved.status === "ready") {
        setState(wizardFromTree(saved))
        setRunnableTree(saved)
      }
      setDirty(false)
      if (!currentTreeId) navigate(creationUrl(`/trees/${saved.id}/edit`, origin ?? "teams"), { replace: true })
      if (showFeedback) {
        setNotice({
          tone: "success",
          message: editingReady
            ? (isThai ? "บันทึกและตรวจสอบการแก้ไขทีม Ready เรียบร้อยแล้ว" : "Ready Tree updated and validated.")
            : (isThai ? "บันทึกฉบับร่างลงฐานข้อมูลเรียบร้อยแล้ว (สถานะยังเป็น Draft จนกว่าจะอนุมัติ Ready)" : "Draft saved to database (status remains Draft until approved Ready)."),
        })
      }
      return saved
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Unable to save draft" })
      return null
    } finally {
      setSaving(false)
    }
  }

  async function validate(markReady: boolean) {
    const saved = await saveDraft(false)
    if (!saved) return
    const savedIsArchitectDraft = saved.status === "draft" && Boolean(saved.version?.architect_provenance)
    setSaving(true)
    try {
      let result: TreeValidation
      if (savedIsArchitectDraft) {
        if (markReady) {
          // Approve the exact freshly-saved Architect Draft revision directly (avoids dead-end 409)
          result = await api.approveArchitectDraft(saved)
        } else {
          result = await api.reviewArchitectDraft(saved.id)
        }
      } else {
        result = await api.validateTree(saved.id, markReady && !editingReady)
      }
      setValidation(result)
      if (result.valid && markReady) {
        const refreshed = await api.getTree(saved.id)
        setLoadedTree(refreshed)
        setEditingReady(refreshed.status === "ready")
        setSavePrecondition({ expected_version_id: refreshed.current_version_id, expected_updated_at: refreshed.updated_at })
        setRunnableTree(refreshed)
        setNotice({ tone: "success", message: t("playground.ready") })
        navigate(`/trees/${refreshed.id}`)
      } else if (result.valid) {
        setRunnableTree(saved)
        setNotice({
          tone: "success",
          message: savedIsArchitectDraft
            ? (isThai ? "ตรวจสอบฉบับร่างผ่านแล้ว — ยืนยันการตรวจสอบด้านล่างเพื่ออนุมัติและตั้งเป็น Ready" : "Draft validation passed — confirm review below to approve and mark Ready.")
            : t("integrationPolish.configurationValid"),
        })
      } else {
        setNotice({
          tone: "error",
          message: isThai
            ? `พบรายการที่ต้องแก้ไขก่อนตั้ง Ready (${result.errors.length} รายการ)`
            : `Fix ${result.errors.length} validation issue(s) before marking Ready.`,
        })
      }
    } catch (error) {
      setNotice({ tone: "error", message: error instanceof Error ? error.message : "Validation failed" })
    } finally {
      setSaving(false)
    }
  }

  async function openFullArchitectReview() {
    const target = dirty ? await saveDraft(false) : loadedTree
    if (!target) return
    navigate(creationUrl("/trees/new/architect", origin ?? "team", { draft: target.id }))
  }

  function cancel() {
    if (!dirty || window.confirm(t("phase4.leaveWizard"))) navigate(back.path, { replace: true })
  }

  function saveEditor() {
    if (!editor) return
    if (editor.kind === "manager") {
      update((current) => {
        const managers = [...current.managers]
        if (editor.managerIndex === null) managers.push({ agent: editor.value, specialists: [] })
        else managers[editor.managerIndex] = { ...managers[editor.managerIndex], agent: editor.value }
        return { ...current, managers }
      })
    } else {
      update((current) => {
        const managers = [...current.managers]
        const manager = { ...managers[editor.managerIndex], specialists: [...managers[editor.managerIndex].specialists] }
        if (editor.specialistIndex === null) manager.specialists.push(editor.value)
        else manager.specialists[editor.specialistIndex] = editor.value
        managers[editor.managerIndex] = manager
        return { ...current, managers }
      })
    }
    setEditor(null)
  }

  useEffect(() => {
    if (managerCursor >= state.managers.length) setManagerCursor(Math.max(0, state.managers.length - 1))
  }, [managerCursor, state.managers.length])

  const allAssignableAgents = useMemo(() => [state.root, ...state.managers.flatMap((manager) => [manager.agent, ...manager.specialists])], [state.root, state.managers])

  if (loading) return <div className="space-y-4"><Skeleton className="h-10 w-64" /><Skeleton className="h-96 w-full" /></div>

  return (
    <div className="studio-wizard space-y-7">
      <div className="studio-wizard-header">
        <div className="relative"><p className="text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">{t("wizard.builder")} · {t("wizardV2.stepCount", { current: step + 1, total: steps.length })}</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">{t(currentTreeId ? "wizard.edit" : "wizard.create")}</h1><p className="mt-2 max-w-xl text-sm text-muted-foreground">{t("wizard.description")}</p></div>
        <div className="relative flex gap-2"><Button variant="outline" onClick={cancel}><ArrowLeft className="size-4" />{t(back.label)}</Button><Button onClick={() => void saveDraft()} disabled={saving}><Save className="size-4" />{saving ? t("wizard.saving") : editingReady ? t("treeV3.saveChanges") : t("wizard.saveDraft")}</Button></div>
      </div>
      {!currentTreeId && <div className="rounded-lg border border-border bg-card p-4"><p className="text-sm text-muted-foreground">{t("onboarding.templatesHelp")}</p><Button variant="outline" className="mt-3" onClick={() => { if (!dirty || window.confirm(t("phase4.leaveWizard"))) navigate("/templates") }}>{t("onboarding.fromTemplate")}</Button></div>}
      {notice ? <Notice {...notice} onDismiss={() => setNotice(null)} /> : null}
      <div className="orbit-wizard-workspace tech-section"><SignatureField scene="guidance" /><aside aria-label={t("wizard.builder")}>
      <WizardStepper steps={(t("wizard.steps", { returnObjects: true }) as string[])} current={step} onSelect={setStep} />
      </aside><div className="orbit-wizard-content"><Card className="min-w-0 overflow-hidden">
        <CardHeader className="border-b border-border/70 bg-muted/25"><CardTitle>{(t("wizard.steps", { returnObjects: true }) as string[])[step]}</CardTitle><CardDescription>{(t("designV3.steps", { returnObjects: true }) as string[])[step]}</CardDescription></CardHeader>
        <CardContent>
          {step === 0 ? <GeneralStep state={state} update={update} /> : null}
          {step === 1 ? <AgentForm value={state.root} onChange={(root) => update((current) => ({ ...current, root }))} providers={providers} agentType="root" reviewLabel="Final Review enabled" /> : null}
          {step === 2 ? <ManagersStep state={state} update={update} openEditor={setEditor} /> : null}
          {step === 3 ? <SpecialistsStep state={state} update={update} managerCursor={managerCursor} setManagerCursor={setManagerCursor} openEditor={setEditor} /> : null}
          {step === 4 ? <ToolsStep agents={allAssignableAgents} tools={tools} updateAgent={(agent) => update((current) => ({ ...current, root: current.root.id === agent.id ? agent : current.root, managers: current.managers.map((manager) => manager.agent.id === agent.id ? { ...manager, agent } : { ...manager, specialists: manager.specialists.map((specialist) => specialist.id === agent.id ? agent : specialist) }) }))} /> : null}
          {step === 5 ? <div className="space-y-6">
            <TreeSummary state={state} providers={providers} tools={tools} />
            <div className="rounded-lg border border-border bg-muted/25 p-4 text-sm space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>
                  {editingReady
                    ? (isThai ? "สถานะปัจจุบัน: Ready (พร้อมเรียกใช้งานจริง)" : "Current State: Ready (Executable)")
                    : isArchitectDraft
                      ? (isThai ? "สถานะปัจจุบัน: Draft — ต้องอนุมัติ Architect Draft ก่อนตั้ง Ready" : "Current State: Draft — Architect Review & Approval Required")
                      : (isThai ? "สถานะปัจจุบัน: Draft (ฉบับร่าง)" : "Current State: Draft")}
                </strong>
                {loadedTree && <span className="text-xs text-muted-foreground">v{loadedTree.version_number}{dirty ? (isThai ? " · มีการแก้ไขที่ยังไม่บันทึก" : " · unsaved changes") : ""}</span>}
              </div>
              <p className="text-xs text-muted-foreground">
                {isArchitectDraft
                  ? (isThai
                    ? "ปุ่ม 'บันทึกฉบับร่าง' จะบันทึกการแก้ไขลงฐานข้อมูลโดยยังไม่เปิดใช้งานจริง ส่วน 'อนุมัติและตั้งเป็น Ready' จะบันทึก ตรวจสอบ และอนุมัติเวอร์ชันปัจจุบันให้พร้อม Run ทันที"
                    : "'Save Draft' persists edits without activating the team. 'Approve & Mark Ready' saves, validates, and approves the current revision for live Runtime execution.")
                  : (isThai
                    ? "ปุ่ม 'บันทึกฉบับร่าง' จะบันทึกการแก้ไขลงฐานข้อมูลโดยไม่เปลี่ยนสถานะเป็น Ready ส่วน 'ตั้งเป็น Ready' จะตรวจสอบความพร้อมทุกข้อและเปิดให้เรียกใช้งานจริง"
                    : "'Save Draft' saves your work to the database without marking Ready. 'Mark Ready' runs full readiness validation and activates the team for execution.")}
              </p>
              {isArchitectDraft && (
                <label className="mt-2 flex items-start gap-2 pt-2 border-t border-border/60 text-sm cursor-pointer">
                  <input
                    type="checkbox"
                    className="mt-1 accent-[var(--primary)]"
                    checked={architectReviewed}
                    disabled={saving}
                    onChange={(e) => setArchitectReviewed(e.target.checked)}
                  />
                  <span>
                    {isThai
                      ? "ฉันได้ตรวจสอบโครงสร้างทีม, โมเดล, และรายการ Tools ของเวอร์ชันปัจจุบันแล้ว และยืนยันการอนุมัติให้เป็น Ready"
                      : "I have reviewed the current version's team hierarchy, models, and tool assignments and approve marking it Ready."}
                  </span>
                </label>
              )}
            </div>
            <ValidationPanel validation={validation} />
            <div className="flex flex-wrap justify-end gap-3">
              {validation?.valid && runnableTree && runnableTree.status === "ready" ? <Button variant="outline" onClick={() => setTestOpen(true)}><Play className="size-4" />{t("uiCopy.testRun")}</Button> : null}
              {!editingReady ? <Button variant="outline" onClick={() => void validate(false)} disabled={saving}>{t("uiCopy.validateDraft")}</Button> : null}
              {isArchitectDraft ? (
                <>
                  <Button variant="outline" onClick={() => void openFullArchitectReview()} disabled={saving}>
                    <Sparkles className="size-4" />
                    {isThai ? "เปิดหน้า Architect Draft Review" : t("architect.reviewDraft")}
                  </Button>
                  <Button onClick={() => void validate(true)} disabled={saving || !architectReviewed}>
                    <Check className="size-4" />
                    {isThai ? "อนุมัติและตั้งเป็น Ready" : "Approve & Mark Ready"}
                  </Button>
                </>
              ) : (
                <Button onClick={() => void validate(true)} disabled={saving}>{editingReady ? t("treeV3.validateSave") : t("integrationPolish.markReady")}</Button>
              )}
            </div>
          </div> : null}
        </CardContent>
      </Card><aside className="orbit-wizard-preview"><TreeStructurePreview state={state} /></aside></div></div>

      <div className="flex justify-between border-t border-border pt-5"><Button variant="outline" disabled={step === 0} onClick={() => setStep((current) => Math.max(0, current - 1))}><ArrowLeft className="size-4" />{t("wizard.back")}</Button><Button disabled={step === steps.length - 1} onClick={() => setStep((current) => Math.min(steps.length - 1, current + 1))}>{t("wizard.next")}<ArrowRight className="size-4" /></Button></div>

      <AgentEditorDialog
        open={editor !== null}
        title={editor?.kind === "manager" ? "Manager" : "Specialist"}
        description={editor?.kind === "manager" ? "Configure a capability-focused routing and review layer." : "Configure a worker assigned to this Manager."}
        value={editor?.value ?? null}
        providers={providers}
        tools={tools}
        agentType={editor?.kind === "manager" ? "manager" : "specialist"}
        reviewLabel={editor?.kind === "manager" ? t("uiCopy.managerReviewEnabled") : undefined}
        onChange={(value) => setEditor((current) => current ? { ...current, value } : null)}
        onSave={saveEditor}
        onOpenChange={(open) => { if (!open) setEditor(null) }}
      />
      {runnableTree ? <TestRunDialog tree={runnableTree} open={testOpen} onOpenChange={setTestOpen} /> : null}
    </div>
  )
}

function GeneralStep({ state, update }: { state: WizardState; update: (fn: (state: WizardState) => WizardState) => void }) {
  const { t } = useTranslation()
  const sourceTemplate = state.template === "blank"
    ? t("templatesV3.builtins.builtin-blank.name", { defaultValue: t("templatesV3.blank") })
    : t(`templatesV3.builtins.${state.template}.name`, { defaultValue: t("templatesV3.sourceTemplate") })
  return <div className="space-y-5"><div className="space-y-2"><Label>{t("uiCopy.treeName")}</Label><Input value={state.name} onChange={(event) => update((current) => ({ ...current, name: event.target.value }))} placeholder="Network Operations Tree" /></div><div className="space-y-2"><Label>{t("uiCopy.description")}</Label><Textarea value={state.description} onChange={(event) => update((current) => ({ ...current, description: event.target.value }))} /></div><div className="space-y-2"><Label>{t("templatesV3.sourceTemplateLabel")}</Label><p className="rounded-md border border-border bg-muted/30 px-3 py-2.5 text-sm">{sourceTemplate}</p><p className="text-xs text-muted-foreground">{t("templatesV3.sourceTemplateHelp")}</p></div></div>
}

function ManagersStep({ state, update, openEditor }: { state: WizardState; update: (fn: (state: WizardState) => WizardState) => void; openEditor: (editor: Editor) => void }) {
  const { t } = useTranslation()
  return <div className="space-y-4"><div className="flex justify-end"><Button type="button" onClick={() => openEditor({ kind: "manager", managerIndex: null, value: emptyAgent("New Manager") })}><Plus className="size-4" />{t("uiCopy.addManager")}</Button></div>{state.managers.length ? <div className="grid gap-4 lg:grid-cols-2">{state.managers.map((manager, index) => <ManagerCard key={manager.agent.id} manager={manager} onEdit={() => openEditor({ kind: "manager", managerIndex: index, value: { ...manager.agent } })} onDelete={() => { if (window.confirm(t("uiCopy.deleteManagerConfirm", { name: manager.agent.name }))) update((current) => ({ ...current, managers: current.managers.filter((_, itemIndex) => itemIndex !== index).map((item) => ({ ...item, agent: { ...item.agent, allowed_manager_peer_ids: item.agent.allowed_manager_peer_ids.filter((id) => id !== manager.agent.id) } })) })) }} />)}</div> : <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">{t("uiCopy.noManagersYetAtLeastOneIsRequiredForReadiness")}</p>}{state.managers.length > 1 ? <section className="rounded-lg border border-border p-4"><h3 className="font-semibold">{t("treeParity.directionalPeers")}</h3><p className="mt-1 text-sm text-muted-foreground">{t("treeParity.directionalHelp")}</p><div className="mt-4 space-y-4">{state.managers.map((manager, index) => <div key={manager.agent.id}><p className="text-sm font-medium">{manager.agent.name} →</p><div className="mt-2 flex flex-wrap gap-4">{state.managers.filter((peer) => peer.agent.id !== manager.agent.id).map((peer) => <label key={peer.agent.id} className="flex items-center gap-2 text-sm"><input type="checkbox" aria-label={t("treeParity.mayContact", { source: manager.agent.name, target: peer.agent.name })} checked={manager.agent.allowed_manager_peer_ids.includes(peer.agent.id)} onChange={(event) => update((current) => ({ ...current, managers: current.managers.map((item, itemIndex) => itemIndex === index ? { ...item, agent: { ...item.agent, allowed_manager_peer_ids: event.target.checked ? [...item.agent.allowed_manager_peer_ids, peer.agent.id] : item.agent.allowed_manager_peer_ids.filter((id) => id !== peer.agent.id) } } : item) }))} />{peer.agent.name}</label>)}</div></div>)}</div></section> : null}</div>
}

function SpecialistsStep({ state, update, managerCursor, setManagerCursor, openEditor }: { state: WizardState; update: (fn: (state: WizardState) => WizardState) => void; managerCursor: number; setManagerCursor: (index: number) => void; openEditor: (editor: Editor) => void }) {
  const { t } = useTranslation()

  const manager = state.managers[managerCursor]
  if (!manager) return <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">{t("uiCopy.addAManagerBeforeConfiguringSpecialists")}</p>
  return <div className="space-y-5"><div className="flex items-center justify-between rounded-lg bg-muted/40 p-4"><div><p className="text-xs text-muted-foreground">Manager {managerCursor + 1} / {state.managers.length}</p><p className="mt-1 font-semibold">{manager.agent.name}</p></div><div className="flex gap-2"><Button type="button" variant="outline" size="icon" disabled={managerCursor === 0} onClick={() => setManagerCursor(managerCursor - 1)}><ArrowLeft className="size-4" /></Button><Button type="button" variant="outline" size="icon" disabled={managerCursor === state.managers.length - 1} onClick={() => setManagerCursor(managerCursor + 1)}><ArrowRight className="size-4" /></Button></div></div><div className="flex justify-end"><Button type="button" onClick={() => openEditor({ kind: "specialist", managerIndex: managerCursor, specialistIndex: null, value: emptyAgent("New Specialist") })}><Plus className="size-4" />{t("uiCopy.addSpecialist")}</Button></div><div className="space-y-3">{manager.specialists.map((specialist, specialistIndex) => <SpecialistCard key={specialist.id} specialist={specialist} onEdit={() => openEditor({ kind: "specialist", managerIndex: managerCursor, specialistIndex, value: { ...specialist } })} onDelete={() => update((current) => ({ ...current, managers: current.managers.map((item, index) => index === managerCursor ? { ...item, specialists: item.specialists.filter((_, targetIndex) => targetIndex !== specialistIndex) } : item) }))} />)}{manager.specialists.length === 0 ? <p className="rounded-lg border border-dashed border-border p-8 text-center text-sm text-muted-foreground">{t("uiCopy.thisManagerNeedsAtLeastOneSpecialist")}</p> : null}</div></div>
}

function ToolsStep({ agents, tools, updateAgent }: { agents: WizardAgent[]; tools: ToolConnection[]; updateAgent: (agent: WizardAgent) => void }) {
  const { t } = useTranslation()

  if (!tools.length) return <div className="rounded-lg border border-dashed border-border p-8 text-center"><Wrench className="mx-auto size-6 text-muted-foreground" /><p className="mt-3 font-medium">{t("uiCopy.noToolConnectionsAvailable")}</p><p className="mt-1 text-sm text-muted-foreground">{t("uiCopy.optionalToolsHelp")}</p></div>
  return <div className="space-y-5">{agents.map((agent) => <div key={agent.id} className="rounded-lg border border-border p-4"><p className="font-medium">{agent.name}</p><div className="mt-3 grid gap-2 sm:grid-cols-2">{tools.map((tool) => {
    const usable = tool.enabled && tool.status === "connected" && (tool.tool_type !== "mcp" || tool.discovered_tools.some((item) => item.selected))
    const assigned = agent.tool_connection_ids.includes(tool.id)
    return <label key={tool.id} className={`flex items-center justify-between gap-3 rounded-md px-3 py-2 text-sm ${usable ? "bg-muted/30" : "bg-muted/15 text-muted-foreground"}`}><span className="flex min-w-0 items-center gap-2"><input type="checkbox" className="accent-primary" disabled={!usable && !assigned} checked={assigned} onChange={(event) => {
      const tool_connection_ids = event.target.checked ? [...agent.tool_connection_ids, tool.id] : agent.tool_connection_ids.filter((id) => id !== tool.id)
      updateAgent({ ...agent, tool_connection_ids })
    }} /><span className="truncate">{tool.name}</span></span><ToolStatusBadge status={tool.status} /></label>
  })}</div></div>)}</div>
}
