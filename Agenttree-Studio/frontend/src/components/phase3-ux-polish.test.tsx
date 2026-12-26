import { readFileSync } from "node:fs"
import { resolve } from "node:path"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { createMemoryRouter, MemoryRouter, Navigate, Route, RouterProvider, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { api, type LiveEvent, type StudioUser, type TemplateSetupRead } from "@/lib/api"
import { ChatRunActivity } from "@/components/chat-run-activity"
import { ChatFirstLayout } from "@/components/chat-first/layout"
import { TemplateSetupPage } from "@/pages/trees/template-setup"
import en from "@/locales/en/translation.json"
import th from "@/locales/th/translation.json"

const tokensCss = readFileSync(resolve(__dirname, "chat-first/tokens.css"), "utf-8")

const mockUser: StudioUser = {
  id: "user-1",
  username: "fluke",
  display_name: "Fluke",
  is_admin: true,
  is_primary_admin: false,
  is_active: true,
  must_change_password: false,
  permissions: ["manage_trees_agents", "use_trees", "view_executions", "manage_providers_models", "manage_tools_mcp"],
  allowed_tree_ids: [],
  tree_access_mode: "selected",
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
  last_login_at: null,
}

vi.mock("@/auth", () => ({
  useAuth: () => ({
    user: mockUser,
    loading: false,
    setUser: vi.fn(),
    refresh: vi.fn(),
    can: () => true,
  }),
  useIsAdmin: () => true,
}))

const stamp = "2026-12-25T10:00:00Z"

describe("Phase 3 UX Polish & Route Cleanup (v1)", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  // Group 1: Active agent + step, waiting_for_provider cooldown, preserve last step on failure
  it("shows live active agent name, provider cooldown seconds, and preserves reached step on failure", async () => {
    const activeEvents: LiveEvent[] = [
      { sequence: 1, type: "execution.started", agent_id: "root", agent_name: "Director", payload: {}, created_at: stamp },
      { sequence: 2, type: "orchestration.manager_delegation_started", agent_id: "mgr", agent_name: "Analytics Manager", payload: {}, created_at: stamp },
      { sequence: 3, type: "orchestration.specialist_execution_started", agent_id: "spec", agent_name: "Sales Analyst", payload: {}, created_at: stamp },
    ]
    const { rerender } = render(
      <MemoryRouter>
        <ChatRunActivity runId="run-1" active events={activeEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText(/Sales Analyst · The team is working on your request/)).toBeVisible()

    // Provider cooldown event shows explicit wait seconds
    const waitingEvents: LiveEvent[] = [
      ...activeEvents,
      {
        sequence: 4,
        type: "provider.waiting_for_provider",
        agent_id: "spec",
        agent_name: "Sales Analyst",
        payload: { metadata: { wait_seconds: 54, retry_after: 54, reason: "rate_limit" } },
        created_at: stamp,
      },
    ]
    rerender(
      <MemoryRouter>
        <ChatRunActivity runId="run-1" active events={waitingEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText(/Waiting for provider quota \(~54s\)/)).toBeVisible()

    // Verify Thai translation of cooldown message
    await i18n.changeLanguage("th")
    rerender(
      <MemoryRouter>
        <ChatRunActivity runId="run-1" active events={waitingEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText(/กำลังรอโควตา Provider \(~54 วินาที\)/)).toBeVisible()

    // On failure after reaching stage 3 (work), do NOT reset to 0/5; keep 3/5 and show retryAfterSeconds hint
    await i18n.changeLanguage("en")
    vi.spyOn(api, "chatRunEvents").mockResolvedValue({ events: activeEvents, next_after: 3, has_more: false })
    rerender(
      <MemoryRouter>
        <ChatRunActivity
          runId="run-1"
          active={false}
          failed
          events={activeEvents}
          failureCode="PROVIDER_RATE_LIMIT"
          retryAfterSeconds={42}
        />
      </MemoryRouter>,
    )
    expect(screen.getByText("3/5")).toBeVisible()
    expect(screen.queryByText("0/5")).not.toBeInTheDocument()
    expect(screen.getByText(/try again in ~42s/)).toBeVisible()
  })

  // Group 2: Fast Direct Root Answer badge instead of Completed 5/5
  it("labels direct Root answers cleanly instead of showing Completed 5/5", async () => {
    const directEvents: LiveEvent[] = [
      { sequence: 1, type: "execution.started", agent_id: "root", agent_name: "Root", payload: {}, created_at: stamp },
      { sequence: 2, type: "root.direct_response", agent_id: "root", agent_name: "Root", payload: {}, created_at: stamp },
      { sequence: 3, type: "execution.completed", agent_id: "root", agent_name: "Root", payload: {}, created_at: stamp },
    ]
    const { rerender } = render(
      <MemoryRouter>
        <ChatRunActivity runId="run-fast" active={false} events={directEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText("Fast mode — answered directly")).toBeVisible()
    expect(screen.getByText("Direct answer")).toBeVisible()
    expect(screen.queryByText("5/5")).not.toBeInTheDocument()

    await i18n.changeLanguage("th")
    rerender(
      <MemoryRouter>
        <ChatRunActivity runId="run-fast" active={false} events={directEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText("โหมดเร็ว — ตอบโดยตรงจาก Root")).toBeVisible()
    expect(screen.getByText("ตอบตรง")).toBeVisible()

    // Full multi-agent team run still displays Completed 5/5
    await i18n.changeLanguage("en")
    const fullTeamEvents: LiveEvent[] = [
      { sequence: 1, type: "execution.started", agent_id: "root", agent_name: "Root", payload: {}, created_at: stamp },
      { sequence: 2, type: "orchestration.manager_delegation_started", agent_id: "mgr", agent_name: "Manager", payload: {}, created_at: stamp },
      { sequence: 3, type: "orchestration.specialist_execution_started", agent_id: "spec", agent_name: "Specialist", payload: {}, created_at: stamp },
      { sequence: 4, type: "execution.completed", agent_id: "root", agent_name: "Root", payload: {}, created_at: stamp },
    ]
    rerender(
      <MemoryRouter>
        <ChatRunActivity runId="run-team" active={false} events={fullTeamEvents} />
      </MemoryRouter>,
    )
    expect(screen.getByText("Completed")).toBeVisible()
    expect(screen.getByText("5/5")).toBeVisible()
  })

  // Group 3: Template setup pre-selects default model and exposes Apply model to all agents in agent drawer
  it("streamlines template setup with pre-selected default model and drawer Apply model to all agents", async () => {
    const provider = {
      id: "prov-1",
      name: "Ollama Local",
      provider_type: "ollama" as const,
      models: [
        {
          id: "m1",
          provider_connection_id: "prov-1",
          model_id: "qwen3:8b",
          display_name: "qwen3:8b",
          metadata: null,
          is_available: true,
          generation_candidate: true,
          qualification_status: "qualified" as const,
          qualification_checked_at: null,
          qualification_error_code: null,
          qualification_message: null,
          discovered_at: stamp,
        },
      ],
    }
    const agents = [
      { id: "r1", agent_type: "root" as const, name: "Lead", description: "", parent_agent_id: null, provider_connection_id: null, model_id: null, system_instruction: "Lead", capabilities: ["plan"], settings: {}, created_at: stamp, updated_at: stamp },
      { id: "m1", agent_type: "manager" as const, name: "Mgr", description: "", parent_agent_id: "r1", provider_connection_id: null, model_id: null, system_instruction: "Manage", capabilities: ["manage"], settings: {}, created_at: stamp, updated_at: stamp },
      { id: "s1", agent_type: "specialist" as const, name: "Worker", description: "", parent_agent_id: "m1", provider_connection_id: null, model_id: null, system_instruction: "Work", capabilities: ["work"], settings: {}, created_at: stamp, updated_at: stamp },
    ]
    const setupData: TemplateSetupRead = {
      tree: {
        id: "tree-1",
        name: "Template Team",
        description: "Desc",
        status: "draft",
        version_number: 1,
        managers_count: 1,
        specialists_count: 1,
        updated_at: stamp,
        template: "tpl-1",
        current_version_id: "v1",
        root: agents[0],
        provider_usage: [],
        trigger_type: "manual_form",
        output_type: "text",
        version: { id: "v1", tree_id: "tree-1", version_number: 1, status: "draft", agents, tool_assignments: [], trigger: null, output: null, created_at: stamp, updated_at: stamp },
        created_at: stamp,
      },
      definition: {
        schema_version: 2,
        suggested_tools: [],
        tool_requirements: [],
        agents: [
          { key: "root", agent_type: "root", role: "Lead", name: "Lead", description: "", parent_key: null, system_instruction: "Lead", capabilities: ["plan"], settings: {} },
          { key: "mgr", agent_type: "manager", role: "Mgr", name: "Mgr", description: "", parent_key: "root", system_instruction: "Manage", capabilities: ["manage"], settings: {} },
          { key: "spec", agent_type: "specialist", role: "Worker", name: "Worker", description: "", parent_key: "mgr", system_instruction: "Work", capabilities: ["work"], settings: {} },
        ],
        trigger: null,
        output: null,
        metadata: {},
      },
      agents: agents.map((agent, i) => ({ agent_ref: ["root", "mgr", "spec"][i], role: agent.name, agent, requirement_ids: [] })),
      providers: [provider],
      tool_requirements: [],
      readiness: { ready: false, ready_agent_count: 0, total_agent_count: 3, agents_missing_models: ["Lead", "Mgr", "Worker"], agents_missing_instructions: [], required_tools_ready: 0, required_tools_total: 0, required_tools_unresolved: [], validation_issues: [] },
      warnings: [],
    }
    vi.spyOn(api, "getTemplateSetup").mockResolvedValue(setupData)
    vi.spyOn(api, "listToolCatalog").mockResolvedValue([])
    vi.spyOn(api, "listTools").mockResolvedValue([])
    const applySpy = vi.spyOn(api, "applyTemplateDefault").mockResolvedValue(setupData)

    render(
      <MemoryRouter initialEntries={["/trees/tree-1/setup"]}>
        <Routes>
          <Route path="/trees/:treeId/setup" element={<TemplateSetupPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByText(/Template Team/)
    // Smart pre-selection fills provider and model locally without auto-calling API
    expect((document.querySelector("#default-provider") as HTMLSelectElement).value).toBe("prov-1")
    expect((document.querySelector("#default-model") as HTMLSelectElement).value).toBe("qwen3:8b")
    expect(applySpy).not.toHaveBeenCalled()

    // Clicking an agent node and picking provider/model exposes inline Apply model to all agents
    fireEvent.click(screen.getByRole("button", { name: "Specialist: Worker" }))
    fireEvent.change(await screen.findByLabelText("Provider"), { target: { value: "prov-1" } })
    fireEvent.change(screen.getByLabelText("Model"), { target: { value: "qwen3:8b" } })
    fireEvent.click(screen.getByRole("button", { name: "Apply model to all agents" }))
    await waitFor(() =>
      expect(applySpy).toHaveBeenCalledWith("tree-1", { provider_connection_id: "prov-1", model_id: "qwen3:8b" }),
    )
  })

  // Group 4: /teams redirect, duplicate chat timestamp disambiguation, single focus ring CSS, TH/EN keys
  it("redirects /teams to /trees, distinguishes duplicate chat titles by time, and keeps single composer focus ring", async () => {
    const testRouter = createMemoryRouter(
      [
        { path: "/teams", element: <Navigate replace to="/trees" /> },
        { path: "/trees", element: <div>Teams Destination</div> },
      ],
      { initialEntries: ["/teams"] },
    )
    render(<RouterProvider router={testRouter} />)
    expect(await screen.findByText("Teams Destination")).toBeVisible()

    // Duplicate-named chats in sidebar display distinct short timestamps
    vi.spyOn(api, "chatHistory").mockResolvedValue({
      items: [
        { id: "c1", tree_id: null, title: "Docker Volume vs Bind Mount", updated_at: "2026-12-21T08:15:00Z", available: true },
        { id: "c2", tree_id: null, title: "Docker Volume vs Bind Mount", updated_at: "2026-12-23T14:40:00Z", available: true },
      ],
      next_offset: null,
    })
    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Routes>
          <Route element={<ChatFirstLayout />}>
            <Route path="/chat" element={<div>Chat Body</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )
    const dupButtons = await screen.findAllByRole("button", { name: /^Docker Volume vs Bind Mount/ })
    expect(dupButtons).toHaveLength(2)
    expect(dupButtons[0].textContent).not.toBe(dupButtons[1].textContent)
    expect(screen.getByRole("link", { name: "Conversations" })).toHaveAttribute("href", "/chat?panel=history")

    // Single focus ring rule suppresses inner textarea outline
    expect(tokensCss).toContain(".cf-chat .chat-composer textarea:focus-visible { outline: none; box-shadow: none; }")
    expect(en.templateSetupV1.applyModelToAll).toBe("Apply model to all agents")
    expect(th.templateSetupV1.applyModelToAll).toBe("ใช้ Model นี้กับทุก Agent")
  })
})
