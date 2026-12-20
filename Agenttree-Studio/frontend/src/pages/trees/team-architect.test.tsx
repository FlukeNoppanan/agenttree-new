import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { createMemoryRouter, RouterProvider } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import i18n from "@/i18n"
import { api, ApiError, type AgentDraft, type ArchitectModel, type SignedArchitectProposal, type TreeDetail } from "@/lib/api"
import { TeamArchitectPage } from "./team-architect"

vi.mock("@/auth", () => ({ useAuth: () => ({ can: () => true }) }))

const date = "2026-11-25T00:00:00Z"
const architectModel: ArchitectModel = {
  id: "architect", provider_connection_id: "provider", provider_name: "Local", provider_type: "ollama", local_endpoint: true,
  label: "Architect Fixture", model_id: "architect-model", qualification_status: "limited",
  roles: ["specialist"], architect_eligible: true, tools: "unsupported", streaming: "unsupported",
}
const teamModel: ArchitectModel = {
  ...architectModel, id: "team", label: "Team Fixture", model_id: "team-model",
  qualification_status: "qualified", architect_eligible: false, roles: ["root", "manager", "specialist"], tools: "supported",
}
const validation = { valid: true, errors: [], validated_at: date }
const brief = "Design a team to organize and review evidence."
const agents: AgentDraft[] = [
  { id: "root", agent_type: "root", name: "Evidence Lead", parent_agent_id: null },
  { id: "manager", agent_type: "manager", name: "Quality Manager", parent_agent_id: "root" },
  { id: "specialist", agent_type: "specialist", name: "Document Specialist", parent_agent_id: "manager" },
].map((agent): AgentDraft => ({
  ...agent, agent_type: agent.agent_type as AgentDraft["agent_type"], description: "Gather auditable evidence",
  provider_connection_id: "provider", model_id: teamModel.model_id, system_instruction: "Cite the source material.",
  capabilities: ["documents"], settings: null,
}))
const signed: SignedArchitectProposal = {
  receipt: "signed-fixture",
  proposal: {
    id: "tree", requirements: brief, objectives: ["Organize evidence"], assumptions: ["Documents are available"],
    clarifications: ["Confirm the output format"], validation,
    draft: { name: "Evidence Team", description: "Review evidence", template: "blank", agents,
      tool_assignments: [], trigger: null, output: null },
    agents: agents.map(agent => ({
      agent_id: agent.id, responsibilities: ["Gather evidence"], review: "Check every reference",
      model_requirement: "Verified role coverage", model: teamModel, requires_tools: false, requires_streaming: false,
      tools: agent.id === "specialist" ? [
        { tool_id: "tool", name: "Reference reader", reason: "Read verified sources", can_bind: true },
        { tool_id: "unknown", name: "Catalog reader", reason: "Review evidence", can_bind: false },
      ] : [],
    })),
    execution: { max_manager_revisions: 1, max_final_revisions: 1, constraints: ["Keep review bounded"] },
    provenance: { schema_version: 1, provider_connection_id: "provider", provider_type: "ollama",
      model_id: architectModel.model_id, generated_at: date, attempts: 1, format: "prompt_json" },
  },
}
const draft: TreeDetail = {
  ...signed.proposal.draft, id: "tree", name: "Reviewed Evidence Team", status: "draft", version_number: 1,
  managers_count: 1, specialists_count: 1, updated_at: date, current_version_id: "version", root: agents[0],
  provider_usage: ["Local"], trigger_type: null, output_type: null, created_at: date,
  version: { id: "version", tree_id: "tree", version_number: 1, status: "draft", agents,
    tool_assignments: [{ agent_config_id: "specialist", tool_connection_id: "tool" }], trigger: null, output: null,
    architect_provenance: { proposal_id: "tree", model_id: architectModel.model_id }, created_at: date, updated_at: date },
}

function mount(path = "/trees/new/architect") {
  const router = createMemoryRouter([{ path: "/trees/new/architect", element: <TeamArchitectPage /> }, {path:"/trees/*",element:<p>Team destination</p>}, {path:"/chat",element:<p>Chat destination</p>}],
    { initialEntries: [path] })
  render(<RouterProvider router={router} />)
  return router
}

async function enterBrief() {
  await within(screen.getByLabelText("Architect model")).findByRole("option", { name: /Architect Fixture/ })
  fireEvent.change(screen.getByLabelText("What should the team do?"), { target: { value: brief } })
  const generate = screen.getByRole("button", { name: "Generate team" })
  expect(screen.getByLabelText("Architect model")).toHaveValue(architectModel.id)
  expect(generate).toBeEnabled()
  return generate
}

const queued = {id:"job-1", state:"queued", attempt:0, provider:"Fixture", model:"Fixture", created_at:new Date().toISOString(),
  deadline:new Date(Date.now()+900000).toISOString(), history:[], error:null, result:null}
beforeEach(async () => {
  vi.restoreAllMocks()
  sessionStorage.clear()
  vi.spyOn(api,"architectJob").mockResolvedValue({...queued, state:"completed", result:signed})
  await i18n.changeLanguage("en")
  vi.spyOn(api, "architectCatalog").mockResolvedValue({
    models: [architectModel, teamModel], tools: [], can_view_models: true, can_view_tools: true,
  })
  vi.spyOn(api, "reviewArchitectDraft").mockResolvedValue(validation)
})

describe("Team Architect", () => {
  it("exposes the automatic settings and sends research opt-in independently of memory", async () => {
    const submit = vi.spyOn(api, "submitArchitectJob").mockResolvedValue(queued)
    mount()
    const generate = await enterBrief()
    expect(screen.getByLabelText("Member model selection")).toHaveValue("automatic")
    expect(screen.getByLabelText("Team size")).toHaveValue("automatic")
    expect(screen.getByLabelText("Design strategy")).toHaveValue("automatic")
    expect(screen.queryByLabelText("Maximum agents")).not.toBeInTheDocument()
    const reuse = screen.getByRole("checkbox", {name: "Look up previous team designs"})
    const retain = screen.getByRole("checkbox", {name: "Keep this design in my experience memory"})
    const search = screen.getByRole("checkbox", {name: "Allow public research when relevant experience is insufficient"})
    const researchMode = screen.getByLabelText("Research mode")
    expect(reuse).toBeChecked()
    expect(retain).toBeChecked()
    expect(search).not.toBeChecked()
    expect(researchMode).toBeDisabled()
    fireEvent.click(reuse)
    fireEvent.click(search)
    fireEvent.change(researchMode, {target: {value: "extended"}})
    fireEvent.change(screen.getByLabelText("Requirement analysis model"), {target: {value: "builtin"}})
    fireEvent.click(generate)
    await waitFor(() => expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      configuration: {model_mode: "automatic", count_mode: "automatic", strategy: "automatic"},
      learning: {external_research: true, retain: true, model_id: null, knowledge_mode: "akaa",
        research_mode: "extended", use_memory: false, analysis_mode: "deterministic"},
    }), expect.any(String)))
    expect(submit.mock.calls[0][0]).not.toHaveProperty("max_agents")
  })

  it("inspects the signed graph and retains tool selections before saving and explicitly approving", async () => {
    const generate = vi.spyOn(api, "submitArchitectJob").mockResolvedValue(queued)
    const save = vi.spyOn(api, "saveArchitectDraft").mockResolvedValue(draft)
    const approve = vi.spyOn(api, "approveArchitectDraft").mockResolvedValue(validation)
    vi.spyOn(api, "getTree").mockResolvedValue({...draft,status:"ready",version:{...draft.version,status:"ready"}})
    const router = mount("/trees/new/architect?from=home")
    const button = await enterBrief()
    expect(within(screen.getByLabelText("Architect model")).queryByRole("option", { name: /Team Fixture/ })).toBeNull()
    fireEvent.change(screen.getByLabelText("Member model selection"), { target: { value: "manual" } })
    fireEvent.change(screen.getByLabelText("Preferred team model"), { target: { value: teamModel.id } })
    fireEvent.change(screen.getByLabelText("Team size"), { target: { value: "manual" } })
    fireEvent.change(screen.getByLabelText("Maximum agents"), { target: { value: "4" } })
    fireEvent.click(button)
    expect(await screen.findByRole("heading", { name: "Evidence Team" })).toBeVisible()
    expect(generate).toHaveBeenCalledWith({
      requirements: brief, architect_model_id: architectModel.id, preferred_model_id: teamModel.id,
      max_agents: 4, budget: "balanced",
      configuration: {model_mode: "manual", count_mode: "manual", strategy: "automatic", role_model_ids: {}},
      learning: { external_research: false, retain: true, model_id: null, knowledge_mode: "akaa" },
    }, expect.any(String))
    const hierarchy = screen.getByRole("region", { name: "Team hierarchy" })
    expect(hierarchy.querySelector('path[data-from="manager"][data-to="specialist"]')).toHaveAttribute("d", expect.stringContaining(" C "))
    expect(screen.getByRole("heading", { name: "Design rationale" })).toBeVisible()
    expect(screen.getByText("Organize evidence")).toBeVisible()
    const clarification = screen.getByText("Confirm the output format").closest("details")!
    expect(clarification).not.toHaveAttribute("open")
    clarification.open = true
    expect(screen.getByText("Confirm the output format")).toBeVisible()
    fireEvent.click(screen.getByRole("tab", { name: "Advanced Details" }))
    fireEvent.click(screen.getByRole("tab", { name: "Runtime Configuration" }))
    expect(screen.getByText(/Requested limit · 4 Agents/)).toBeVisible()
    expect(screen.getByText("Keep review bounded")).toBeVisible()
    fireEvent.click(screen.getByRole("tab", { name: "Team Overview" }))
    const overviewRoot = within(screen.getByRole("region", { name: "Team hierarchy" })).getByRole("button", { name: /Evidence Lead/ })
    const overviewManager = within(screen.getByRole("region", { name: "Team hierarchy" })).getByRole("button", { name: /Quality Manager/ })
    const overviewSpecialist = within(screen.getByRole("region", { name: "Team hierarchy" })).getByRole("button", { name: /Document Specialist/ })
    fireEvent.click(overviewRoot)
    expect(overviewRoot).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("heading", { name: "Evidence Lead" })).toBeVisible()
    const instructions = screen.getByText("System instructions").closest("details")!
    instructions.open = true
    expect(within(instructions).getByText("Cite the source material.")).toBeVisible()
    fireEvent.click(overviewSpecialist)
    expect(overviewRoot).toHaveAttribute("aria-pressed", "false")
    expect(overviewSpecialist).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByText("Check every reference")).toBeVisible()
    expect(screen.getByText("Verified role coverage")).toBeVisible()
    const tool = screen.getByRole("checkbox", { name: /Reference reader/ })
    expect(tool).not.toBeChecked()
    expect(screen.getByRole("checkbox", { name: /Catalog reader/ })).toBeDisabled()
    fireEvent.click(tool)
    fireEvent.click(overviewManager)
    fireEvent.click(overviewSpecialist)
    expect(screen.getByRole("checkbox", { name: /Reference reader/ })).toBeChecked()
    fireEvent.click(screen.getByRole("button", { name: "Design rationale" }))
    expect(screen.getByRole("heading", { name: "Design rationale" })).toBeVisible()
    expect(overviewSpecialist).toHaveFocus()
    fireEvent.change(screen.getByLabelText("Draft name"), { target: { value: draft.name } })
    fireEvent.click(screen.getByRole("button", { name: "Save Team" }))
    let dialog = screen.getByRole("dialog")
    expect(within(dialog).queryByRole("option",{name:"Playground"})).toBeNull()
    fireEvent.click(within(dialog).getByRole("button",{name:"Cancel"}))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(screen.getByRole("heading",{name:"Evidence Team"})).toBeVisible()
    expect(router.state.location.search).toBe("?job=job-1&from=home")
    fireEvent.click(screen.getByRole("button",{name:"Save Team"}))
    dialog = screen.getByRole("dialog")
    fireEvent.click(within(dialog).getByRole("radio",{name:/Save & Activate/}))
    fireEvent.change(within(dialog).getByLabelText("Open after saving"),{target:{value:"playground"}})
    fireEvent.click(within(dialog).getByRole("button",{name:"Save & Activate"}))
    await waitFor(() => expect(router.state.location.pathname).toBe("/trees/tree/playground"))
    expect(save).toHaveBeenCalledWith(signed, draft.name, [{ agent_id: "specialist", tool_id: "tool" }])
    expect(approve).toHaveBeenCalledWith(draft)
    expect(router.state.location.state.teamSaved.status).toBe("ready")
  })

  it("reattaches a proposal without inventing a requested limit and returns to the existing generation form", async () => {
    const router = mount("/trees/new/architect?job=job-1")
    expect(await screen.findByRole("heading", { name: "Evidence Team" })).toBeVisible()
    expect(screen.queryByText(/Requested limit/)).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Approve and mark Ready" })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "New generation" }))
    expect(await screen.findByRole("button", { name: "Generate team" })).toBeVisible()
    expect(router.state.location.search).toBe("")
    expect(screen.getByRole("link", { name: "Back to Teams" })).toHaveAttribute("href", "/trees")
  })

  it("aborts an in-flight proposal and ignores its late response", async () => {
    vi.spyOn(api, "submitArchitectJob").mockResolvedValue(queued)
    vi.mocked(api.architectJob).mockResolvedValue({...queued,state:"provider_processing"})
    const cancel = vi.spyOn(api, "cancelArchitectJob").mockResolvedValue({...queued,state:"cancelled"})
    mount()
    fireEvent.click(await enterBrief())
    fireEvent.click(await screen.findByRole("button", { name: "Cancel generation" }))
    expect(cancel).toHaveBeenCalledWith("job-1")
    expect(await screen.findByText("Generation cancelled.")).toBeVisible()
    expect(screen.queryByText("Evidence Team")).toBeNull()
    expect(screen.getByRole("button", { name: "Generate team" })).toBeEnabled()
  })

  it.each([["teams","/trees"],["builder","/trees/tree/build"]])("saves a Draft directly to %s", async (destination,path) => {
    const save = vi.spyOn(api,"saveArchitectDraft").mockResolvedValue({...draft,name:signed.proposal.draft.name,
      version:{...draft.version,tool_assignments:[]}})
    const approve = vi.spyOn(api,"approveArchitectDraft")
    const router=mount("/trees/new/architect?job=job-1")
    fireEvent.click(await screen.findByRole("button",{name:"Save Team"}))
    const dialog=screen.getByRole("dialog")
    fireEvent.change(within(dialog).getByLabelText("Open after saving"),{target:{value:destination}})
    fireEvent.click(within(dialog).getByRole("button",{name:"Save as Draft"}))
    await waitFor(() => expect(router.state.location.pathname).toBe(path))
    expect(save).toHaveBeenCalledTimes(1)
    expect(approve).not.toHaveBeenCalled()
    expect(router.state.location.state.teamSaved.status).toBe("draft")
  })

  it("locks repeated confirmation and offers backend validation details without leaving the diagram", async () => {
    const saved = {...draft,name:signed.proposal.draft.name,version:{...draft.version,tool_assignments:[]}}
    let complete!: (value: TreeDetail) => void
    const save = vi.spyOn(api,"saveArchitectDraft").mockImplementation(() => new Promise(resolve => { complete = resolve }))
    vi.spyOn(api,"reviewArchitectDraft").mockResolvedValue({valid:false, validated_at:date,errors:[
      {agent_id:"root",step:"model",code:"missing_model",message:"Choose an available Model"},
    ]})
    const approve=vi.spyOn(api,"approveArchitectDraft")
    const router=mount("/trees/new/architect?job=job-1")
    fireEvent.click(await screen.findByRole("button",{name:"Save Team"}))
    const dialog=screen.getByRole("dialog")
    fireEvent.click(within(dialog).getByRole("radio",{name:/Save & Activate/}))
    const confirm=within(dialog).getByRole("button",{name:"Save & Activate"})
    fireEvent.click(confirm)
    fireEvent.click(confirm)
    await waitFor(() => expect(confirm).toBeDisabled())
    expect(save).toHaveBeenCalledTimes(1)
    await act(async()=>complete(saved))
    const alert=await within(dialog).findByRole("alert")
    expect(alert).toHaveTextContent("Your Draft was saved")
    expect(alert).toHaveTextContent("Choose an available Model")
    expect(router.state.location.search).toContain("job=job-1")
    expect(approve).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole("button",{name:"Cancel"}))
    await waitFor(()=>expect(screen.queryByRole("dialog")).toBeNull())
    expect(screen.getByRole("button",{name:/Evidence Lead.*Items to resolve/i})).toHaveAttribute("data-validation-issue","true")
  })

  it("shows an actionable error and keeps generation disabled without a qualified model", async () => {
    vi.mocked(api.architectCatalog).mockResolvedValue({
      models: [teamModel], tools: [], can_view_models: true, can_view_tools: false,
    })
    mount()
    expect(await screen.findByRole("link", { name: "Open providers" })).toHaveAttribute("href", "/providers")
    expect(screen.getByLabelText("Architect model")).toBeDisabled()
    expect(screen.getByRole("button", { name: "Generate team" })).toBeDisabled()
  })

  it("shows safe errors and keeps the review open when Ready validation fails", async () => {
    const generate = vi.spyOn(api, "submitArchitectJob").mockRejectedValue(new Error("Check the selected provider credentials."))
    const first = mount()
    fireEvent.click(await enterBrief())
    expect(await screen.findByRole("alert")).toHaveTextContent("Check the selected provider credentials.")
    expect(generate).toHaveBeenCalledTimes(1)
    vi.spyOn(api, "getTree").mockResolvedValue(draft)
    const approve = vi.spyOn(api, "approveArchitectDraft")
    vi.mocked(api.reviewArchitectDraft).mockResolvedValue({ ...validation, valid: false, errors: [
      { step: "architect", code: "architect_model_incompatible", message: "Choose a currently qualified model.", agent_id: "root" },
    ] })
    await act(async () => { await first.navigate("?draft=tree") })
    expect(await screen.findByText("Choose a currently qualified model.")).toBeVisible()
    expect(screen.getByRole("button", { name: "Approve and mark Ready" })).toBeDisabled()
    expect(approve).not.toHaveBeenCalled()
    expect(screen.queryByRole("link", { name: "Open Playground" })).toBeNull()
  })

  it.each([
    [400, "update the Draft"], [403, "administrator"], [409, "latest Draft"],
    [422, "update the Draft"], [503, "try again"],
  ])("shows an actionable approval response for HTTP %s", async (status, hint) => {
    vi.spyOn(api, "getTree").mockResolvedValue(draft)
    const approve = vi.spyOn(api, "approveArchitectDraft").mockRejectedValue(new ApiError("Approval failed.", status))
    mount("/trees/new/architect?draft=tree")
    const confirmation = await screen.findByRole("checkbox", { name: /I reviewed/ })
    await waitFor(() => expect(confirmation).toBeEnabled())
    fireEvent.click(confirmation)
    fireEvent.click(screen.getByRole("button", { name: "Approve and mark Ready" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(hint)
    expect(approve).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole("link", { name: "Open Playground" })).toBeNull()
  })

  it("accepts one approval while it is pending", async () => {
    vi.spyOn(api, "getTree").mockResolvedValueOnce(draft)
      .mockResolvedValue({ ...draft, status: "ready", version: { ...draft.version, status: "ready" } })
    let done!: (result: typeof validation) => void
    const approve = vi.spyOn(api, "approveArchitectDraft").mockImplementation(() => new Promise(resolve => { done = resolve }))
    mount("/trees/new/architect?draft=tree")
    const confirm = await screen.findByRole("checkbox", { name: /I reviewed/ })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    const button = screen.getByRole("button", { name: "Approve and mark Ready" })
    fireEvent.click(button)
    expect(screen.getByRole("button", { name: "Approving team…" })).toBeDisabled()
    fireEvent.click(button)
    expect(approve).toHaveBeenCalledTimes(1)
    await act(async () => done(validation))
    expect(screen.getByRole("link", { name: "Open Tree" })).toHaveAttribute("href", "/trees/tree")
  })
})
