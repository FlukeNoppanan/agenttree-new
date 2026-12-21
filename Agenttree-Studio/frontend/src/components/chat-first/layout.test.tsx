import { readFileSync } from "node:fs"
import { resolve } from "node:path"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Navigate, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { api, type LiveEvent } from "@/lib/api"
import { summarizeFiveStepProgress } from "@/lib/chat-activity"
import { ChatRunActivity } from "@/components/chat-run-activity"
import { ChatTeamLifecycle } from "@/components/chat-team-lifecycle"
import { PolicyScopePicker } from "@/components/policy-scope-picker"
import { UserChatPage } from "@/pages/user-chat"
import { ProductExperience, useChatFirst } from "./experience"

const auth = vi.hoisted(() => ({
  user: {
    id: "user-cf",
    username: "owner",
    is_admin: true,
    is_primary_admin: true,
    permissions: [
      "use_trees",
      "manage_trees_agents",
      "view_executions",
      "manage_providers_models",
      "manage_tools_mcp",
      "manage_secrets",
    ],
  },
  setUser: vi.fn(),
  can: (_permission: string) => true,
}))

vi.mock("@/auth", () => ({ useAuth: () => auth }))

function HomeGate() {
  return useChatFirst() ? <UserChatPage /> : <div data-testid="legacy-home">Legacy Workspace</div>
}

function PathTracker() {
  const { pathname } = useLocation()
  return <output data-testid="current-path">{pathname}</output>
}

const todayIso = new Date().toISOString()
const earlierIso = new Date(Date.now() - 5 * 86_400_000).toISOString()

beforeEach(async () => {
  vi.restoreAllMocks()
  localStorage.clear()
  auth.user.is_admin = true
  auth.can = () => true
  await i18n.changeLanguage("en")
  vi.spyOn(api, "workspaceCatalog").mockResolvedValue({
    trees: [],
    cli_download: null,
    cli_version: "0.1.0",
  })
  vi.spyOn(api, "chatHistory").mockResolvedValue({
    items: [
      { id: "room-today", tree_id: null, title: "Retail sales analysis", updated_at: todayIso, available: true },
      { id: "room-old", tree_id: null, title: "Quarterly roadmap", updated_at: earlierIso, available: true },
    ],
    next_offset: null,
  })
  vi.spyOn(api, "assistantModels").mockResolvedValue({
    models: [
      { id: "ollama-qwen", label: "Qwen3 Local", provider_type: "ollama", local: true },
      { id: "cloud-gpt", label: "Cloud Model", provider_type: "openai", local: false },
    ],
    default_model_id: null,
  })
})

afterEach(() => {
  localStorage.clear()
})

it("locks Chat-First as the sole experience, ignores ?layout=legacy, and redirects /workspace to /", async () => {
  render(
    <MemoryRouter initialEntries={["/workspace?layout=legacy"]}>
      <PathTracker />
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<HomeGate />} />
          <Route path="chat" element={<UserChatPage />} />
          <Route path="workspace" element={<Navigate replace to="/" />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  expect(await screen.findByRole("heading", { name: "What would you like to work on?" }, { timeout: 3000 })).toBeInTheDocument()
  expect(screen.queryByTestId("legacy-home")).not.toBeInTheDocument()
  expect(screen.getByTestId("current-path")).toHaveTextContent("/")

  // Ambient dust layer renders non-interactively around the docked composer and energizes on focus
  const dust = screen.getByTestId("cf-ambient-dust")
  expect(dust).toHaveAttribute("aria-hidden", "true")
  expect(dust).toHaveAttribute("data-energized", "false")
  const textbox = screen.getByRole("textbox", { name: "Your message" })
  fireEvent.focus(textbox)
  expect(dust).toHaveAttribute("data-energized", "true")
})

it("renders minimal sidebar with 3 core links and embeds Secrets/Account inside the 2-column Settings Hub modal without navigating away", async () => {
  vi.spyOn(api, "listSecrets").mockResolvedValue([])

  const { container } = render(
    <MemoryRouter initialEntries={["/"]}>
      <PathTracker />
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
          <Route path="chat" element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const sidebar = await screen.findByRole("complementary", { name: "Product navigation" })
  expect(within(sidebar).getByRole("link", { name: "New chat" })).toHaveAttribute("href", "/chat")
  expect(await within(sidebar).findByRole("button", { name: "Retail sales analysis" })).toBeInTheDocument()
  expect(within(sidebar).getByRole("button", { name: "Quarterly roadmap" })).toBeInTheDocument()

  // Only 3 essential core navigation items
  expect(within(sidebar).getByRole("link", { name: "Multi-Agent Teams" })).toHaveAttribute("href", "/trees")
  expect(within(sidebar).getByRole("link", { name: "Runs" })).toHaveAttribute("href", "/executions")
  expect(within(sidebar).getByRole("link", { name: "Providers" })).toHaveAttribute("href", "/providers")

  // Clutter removed from sidebar
  expect(within(sidebar).queryByText("More / Admin")).not.toBeInTheDocument()
  expect(sidebar.querySelector("details")).not.toBeInTheDocument()
  expect(within(sidebar).queryByRole("link", { name: "Tools" })).not.toBeInTheDocument()
  expect(within(sidebar).queryByRole("link", { name: "Settings" })).not.toBeInTheDocument()

  // Bottom-left Profile button next to Gear button opens Settings Modal on Account tab
  const profileButton = within(sidebar).getByRole("button", { name: "Account" })
  expect(profileButton).toHaveTextContent("owner")
  fireEvent.click(profileButton)
  const accountDialog = await screen.findByRole("dialog", { name: "Settings" })
  expect(within(accountDialog).getByRole("tab", { name: "Account" })).toHaveAttribute("aria-selected", "true")
  expect(screen.getByTestId("current-path")).toHaveTextContent("/")
  fireEvent.keyDown(accountDialog, { key: "Escape" })
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Settings" })).not.toBeInTheDocument())

  // Top Bar has NO Profile link or Language select; instead shows 3-dot Chat actions menu on the right
  const topHeader = screen.getByRole("banner")
  expect(within(topHeader).queryByRole("link", { name: "Account" })).not.toBeInTheDocument()
  expect(within(topHeader).queryByRole("combobox", { name: "Language" })).not.toBeInTheDocument()
  const chatMenuButton = within(topHeader).getByRole("button", { name: "Chat actions" })
  fireEvent.click(chatMenuButton)
  const chatMenu = await within(topHeader).findByRole("menu", { name: "Chat actions" })
  expect(within(chatMenu).getByRole("menuitem", { name: "New chat" })).toBeInTheDocument()
  fireEvent.keyDown(document, { key: "Escape" })

  // Single Gear button opens 2-column Settings Hub Dialog on clean General tab
  const gearButton = within(sidebar).getByRole("button", { name: "Settings" })
  fireEvent.click(gearButton)

  const dialog = await screen.findByRole("dialog", { name: "Settings" })
  const tablist = within(dialog).getByRole("tablist")
  expect(within(tablist).getByRole("tab", { name: "General" })).toHaveAttribute("aria-selected", "true")
  expect(within(tablist).getByRole("tab", { name: "Account" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Secrets" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Tools & MCP" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Learning" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Runtime Settings" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Users" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "System Health" })).toBeInTheDocument()
  expect(within(tablist).getByRole("tab", { name: "Security Events" })).toBeInTheDocument()
  expect(within(dialog).getByRole("button", { name: /Sign out/i })).toBeInTheDocument()
  expect(within(dialog).queryByRole("link", { name: "Classic workspace" })).not.toBeInTheDocument()

  // General tab contains direct Language/Appearance/Motion controls and NO nested links jumping out of modal
  const generalPane = within(dialog).getByRole("tabpanel", { name: "general" })
  expect(within(generalPane).getByRole("combobox", { name: "Language" })).toBeInTheDocument()
  expect(within(generalPane).queryByRole("link", { name: "Preferences" })).not.toBeInTheDocument()
  expect(within(generalPane).queryByRole("link", { name: "Apps" })).not.toBeInTheDocument()
  expect(within(generalPane).queryByRole("link", { name: "Templates" })).not.toBeInTheDocument()

  // Switch to Secrets tab in-place without changing URL
  fireEvent.click(within(tablist).getByRole("tab", { name: "Secrets" }))
  expect(within(tablist).getByRole("tab", { name: "Secrets" })).toHaveAttribute("aria-selected", "true")
  expect(await within(dialog).findByRole("button", { name: /Add Secret/i })).toBeInTheDocument()
  expect(screen.getByTestId("current-path")).toHaveTextContent("/")

  // Switch to Account tab in-place without changing URL
  fireEvent.click(within(tablist).getByRole("tab", { name: "Account" }))
  expect(within(tablist).getByRole("tab", { name: "Account" })).toHaveAttribute("aria-selected", "true")
  expect(screen.getByTestId("current-path")).toHaveTextContent("/")

  // Switch to Runtime Settings tab in-place inside the modal pane without changing URL
  fireEvent.click(within(tablist).getByRole("tab", { name: "Runtime Settings" }))
  expect(within(tablist).getByRole("tab", { name: "Runtime Settings" })).toHaveAttribute("aria-selected", "true")
  expect(within(dialog).getByRole("tabpanel", { name: "runtime" })).toHaveClass("cf-settings-modal-pane")
  expect(screen.getByTestId("current-path")).toHaveTextContent("/")

  // Close modal via Escape key
  fireEvent.keyDown(dialog, { key: "Escape" })
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Settings" })).not.toBeInTheDocument())

  // Sidebar collapse button toggles data-compact and exposes Profile + Gear icons cleanly in top bar
  const shell = container.querySelector(".cf-shell")!
  expect(shell).toHaveAttribute("data-compact", "false")
  fireEvent.click(screen.getByRole("button", { name: "Product navigation" }))
  expect(shell).toHaveAttribute("data-compact", "true")
  const header = screen.getByRole("banner")
  expect(within(header).getByRole("button", { name: "Account" })).toBeInTheDocument()
  expect(within(header).getByRole("button", { name: "Settings" })).toBeInTheDocument()
})

it("places Model Selector in the Top Bar, switches models, and saves default without composer clutter", async () => {
  const saveDefault = vi.spyOn(api, "saveAssistantPreference").mockResolvedValue({ default_model_id: "ollama-qwen" })

  const { container } = render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const header = await screen.findByRole("banner")
  const pill = await within(header).findByRole("button", { name: "Primary Assistant model" })
  await waitFor(() => expect(pill).toHaveTextContent("Automatic model"))
  expect(container.querySelector(".chat-assistant-settings")).not.toBeInTheDocument()

  fireEvent.click(pill)
  const listbox = await within(header).findByRole("listbox", { name: "Primary Assistant model" })
  fireEvent.click(within(listbox).getByRole("option", { name: /Qwen3 Local/ }))
  expect(pill).toHaveTextContent("Qwen3 Local")
  expect(pill).toHaveTextContent("Local")

  fireEvent.click(pill)
  const reopened = await within(header).findByRole("listbox", { name: "Primary Assistant model" })
  fireEvent.click(within(reopened).getByRole("button", { name: "Use as default" }))
  await waitFor(() => expect(saveDefault).toHaveBeenCalledWith("ollama-qwen"))
})

it("shows centered Provider Empty State when no models are connected and supports Retry", async () => {
  const modelsSpy = vi.spyOn(api, "assistantModels").mockResolvedValue({ models: [], default_model_id: null })

  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  expect(await screen.findByRole("heading", { name: "Connect an AI provider to start chatting" })).toBeInTheDocument()
  expect(screen.getByRole("link", { name: /Connect AI Provider/ })).toHaveAttribute("href", "/providers")
  expect(screen.getByRole("textbox", { name: "Your message" })).toBeDisabled()

  fireEvent.click(screen.getByRole("button", { name: "Check again" }))
  await waitFor(() => expect(modelsSpy).toHaveBeenCalledTimes(2))
})

it("renders 5-step Codex-style Progress Bubble for active runs, provider waits, and team lifecycle", async () => {
  const mkEvent = (sequence: number, type: string, metadata = {}): LiveEvent => ({
    sequence,
    type,
    agent_id: "agent-1",
    agent_name: "Analyst",
    payload: { metadata },
    created_at: "2026-12-21T07:00:00Z",
  })

  const events: LiveEvent[] = [
    mkEvent(1, "execution.started"),
    mkEvent(2, "orchestration.manager_delegation_started"),
    mkEvent(3, "orchestration.tool_execution_started"),
  ]

  const summary = summarizeFiveStepProgress(events, { active: true })
  expect(summary.completedCount).toBe(2)
  expect(summary.steps.map(step => `${step.id}:${step.status}`)).toEqual([
    "understand:completed",
    "organize:completed",
    "work:active",
    "review:pending",
    "answer:pending",
  ])

  const waitingSummary = summarizeFiveStepProgress(
    [...events, mkEvent(4, "provider.wait.started", { traffic_request_id: "req-1" })],
    { active: true },
  )
  expect(waitingSummary.steps[2].status).toBe("waiting")

  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route
            index
            element={
              <>
                <ChatRunActivity runId="run-42" active events={events} runLinks />
                <ChatTeamLifecycle
                  version={1}
                  canCreate
                  boundTeam={false}
                  privateFiles={false}
                  ready
                  mode="fast"
                  busy={false}
                  authorize={vi.fn()}
                  update={vi.fn()}
                  lifecycle={{
                    id: "lc-1",
                    requirement_version: 1,
                    state: "AWAITING_APPROVAL",
                    phase: "AWAITING_APPROVAL",
                    architect_job_id: "job-1",
                    architect_stage: "team_assembly",
                    team_id: null,
                    team_version_id: null,
                    run_id: null,
                    knowledge_status: "DISABLED",
                    gate_reason: null,
                    preview: { id: "prop-1", name: "Sales Team", agents: [] },
                    error_code: null,
                    missing_requirements: [],
                    can_retry: false,
                    can_continue_research: false,
                    cancel_requested: false,
                  }}
                />
              </>
            }
          />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const progressLists = await screen.findAllByRole("list", { name: "Execution progress" })
  expect(progressLists).toHaveLength(2)
  expect(within(progressLists[0]).getByText("Understanding & Planning")).toBeInTheDocument()
  expect(within(progressLists[0]).getByText("Team / Task Organization")).toBeInTheDocument()
  expect(within(progressLists[0]).getByText("Agents Working & Tools")).toBeInTheDocument()
  expect(within(progressLists[0]).getByText("Reviewing & Refining")).toBeInTheDocument()
  expect(within(progressLists[0]).getByText("Synthesizing Final Answer")).toBeInTheDocument()
  expect(screen.getByText("2/5")).toBeInTheDocument()
  expect(screen.getByRole("link", { name: /View run details/ })).toHaveAttribute("href", "/executions/run-42?trace=1")
})

it("keeps Learning header and sub-tab bar identical when switching between Overview and Experiences in Settings Modal", async () => {
  vi.spyOn(api, "listExperience").mockResolvedValue([])
  vi.spyOn(api, "knowledgeWorkspace").mockResolvedValue({
    overview: {
      experiences: 0,
      verified: 0,
      sources: 0,
      domains: 0,
      reused: 0,
      external_sessions: 0,
      pending: 0,
      patterns: 0,
      sessions: [],
      outcomes: {},
      sample_limited: false,
    },
    items: [],
    total: 0,
    patterns: [],
    readiness: [],
    activity: [],
    timeline: [],
  } as never)

  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const sidebar = await screen.findByRole("complementary", { name: "Product navigation" })
  expect(document.documentElement.dataset.experience).toBe("chat-first")

  fireEvent.click(within(sidebar).getByRole("button", { name: "Settings" }))
  const dialog = await screen.findByRole("dialog", { name: "Settings" })
  const tablist = within(dialog).getByRole("tablist")

  fireEvent.click(within(tablist).getByRole("tab", { name: "Learning" }))
  const learningPane = within(dialog).getByRole("tabpanel", { name: "learning" })

  const navOnOverview = await within(learningPane).findByRole("navigation", { name: "AgentTree Learning Center" })
  const headerOnOverview = learningPane.querySelector(".studio-page-header")
  expect(headerOnOverview).not.toBeNull()
  expect(navOnOverview).toHaveClass("product-navigation")
  expect(within(navOnOverview).getByRole("button", { name: "Overview" })).toHaveAttribute("aria-pressed", "true")
  expect(learningPane.querySelector(".memory-overview-head")).toBeNull()

  fireEvent.click(within(navOnOverview).getByRole("button", { name: "Experiences" }))
  await within(learningPane).findByText("No experiences yet")

  const navOnExperiences = within(learningPane).getByRole("navigation", { name: "AgentTree Learning Center" })
  const headerOnExperiences = learningPane.querySelector(".studio-page-header")
  expect(navOnExperiences).toBe(navOnOverview)
  expect(headerOnExperiences).toBe(headerOnOverview)
  expect(within(navOnExperiences).getByRole("button", { name: "Experiences" })).toHaveAttribute("aria-pressed", "true")
  expect(within(headerOnExperiences as HTMLElement).getByRole("button", { name: /Import/i })).toBeInTheDocument()
  expect(learningPane.querySelector(".memory-overview-head")).toBeNull()
})

it("isolates Chat-First CSS tokens from legacy purple/navy theme leaks and unifies sub-tab bars", () => {
  const tokensCss = readFileSync(resolve(__dirname, "tokens.css"), "utf8")
  const requiredOverrides = [
    "--orbit-paper: var(--cf-bg)",
    "--orbit-white: var(--cf-panel)",
    "--orbit-purple: var(--cf-wash)",
    "--orbit-soft: var(--cf-wash)",
    "--orbit-line: var(--cf-line)",
    "--surface-secondary: var(--cf-rail)",
    "--product-panel: var(--cf-panel)",
    "--learning-line: var(--cf-line)",
    "--learning-soft: var(--cf-rail)",
    "--learning-accent: var(--cf-accent)",
    "--color-primary: var(--cf-primary)",
    "--color-card: var(--cf-panel)",
    "--color-border: var(--cf-line)",
    "--cf-primary: #2c5c3f",
    ":root[data-experience=\"chat-first\"]:is(.dark,",
    ".product-navigation,",
    ".studio-tabs,",
    ".orbit-policy-categories,",
    ".orbit-settings-switch",
  ]
  for (const rule of requiredOverrides) {
    expect(tokensCss).toContain(rule)
  }

  const forbiddenLegacyHex = [
    "#513ac5",
    "#4f39f6",
    "#37265a",
    "#403164",
    "#443451",
    "#1e1c29",
    "#282534",
    "#101427",
    "#181d34",
    "#beaeff",
    "#7d6cf1",
  ]
  const lower = tokensCss.toLowerCase()
  for (const hex of forbiddenLegacyHex) {
    expect(lower).not.toContain(hex)
  }
})

it("toggles Settings Modal expanded state and resets cleanly when closed", async () => {
  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const sidebar = await screen.findByRole("complementary", { name: "Product navigation" })
  fireEvent.click(within(sidebar).getByRole("button", { name: "Settings" }))

  const dialog = await screen.findByRole("dialog", { name: "Settings" })
  expect(dialog).toHaveAttribute("data-expanded", "false")

  const expandBtn = within(dialog).getByRole("button", { name: "Expand settings" })
  expect(expandBtn).toHaveAttribute("aria-pressed", "false")

  fireEvent.click(expandBtn)
  expect(dialog).toHaveAttribute("data-expanded", "true")
  const restoreBtn = within(dialog).getByRole("button", { name: "Restore size" })
  expect(restoreBtn).toHaveAttribute("aria-pressed", "true")

  fireEvent.click(restoreBtn)
  expect(dialog).toHaveAttribute("data-expanded", "false")
  expect(within(dialog).getByRole("button", { name: "Expand settings" })).toHaveAttribute("aria-pressed", "false")

  // Expanding and closing resets back to default size on reopen
  fireEvent.click(within(dialog).getByRole("button", { name: "Expand settings" }))
  expect(dialog).toHaveAttribute("data-expanded", "true")
  fireEvent.keyDown(dialog, { key: "Escape" })
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Settings" })).not.toBeInTheDocument())

  fireEvent.click(within(sidebar).getByRole("button", { name: "Settings" }))
  const reopened = await screen.findByRole("dialog", { name: "Settings" })
  expect(reopened).toHaveAttribute("data-expanded", "false")
})

it("cascades connected providers and models in PolicyScopePicker while hiding unconnected provider families", () => {
  const onChange = vi.fn()
  const scopes = [
    { id: "system", name: "System" },
    { id: "family/ollama", name: "ollama" },
    { id: "family/openai", name: "openai" },
    { id: "family/groq", name: "groq" },
    { id: "family/cerebras", name: "cerebras" },
    { id: "provider/prov-ollama", name: "local-ollama" },
    { id: "provider/prov-cerebras", name: "cerebras-main" },
    { id: "model/m-1", name: "local-ollama · qwen3-fast-32k:latest" },
    { id: "model/m-2", name: "local-ollama · qwen3-embedding:0.6b" },
    { id: "model/m-3", name: "cerebras-main · llama3.3-70b" },
  ]
  const providers = [
    { id: "prov-ollama", name: "local-ollama", provider_type: "ollama" },
    { id: "prov-cerebras", name: "cerebras-main", provider_type: "cerebras" },
  ] as never

  render(
    <PolicyScopePicker
      label="Policy scope"
      value="system"
      scopes={scopes}
      providers={providers}
      onChange={onChange}
    />,
  )

  const trigger = screen.getByRole("button", { name: "Policy scope" })
  expect(trigger).toHaveTextContent("System")

  fireEvent.click(trigger)
  const primaryMenu = screen.getByRole("menu", { name: "Policy scope" })
  expect(within(primaryMenu).getByRole("menuitemradio", { name: /System/ })).toBeInTheDocument()
  expect(within(primaryMenu).getByRole("menuitem", { name: /local-ollama/ })).toBeInTheDocument()
  expect(within(primaryMenu).getByRole("menuitem", { name: /cerebras-main/ })).toBeInTheDocument()
  // Unconnected provider families (openai, groq) are hidden
  expect(within(primaryMenu).queryByText(/openai/i)).not.toBeInTheDocument()
  expect(within(primaryMenu).queryByText(/groq/i)).not.toBeInTheDocument()

  // Hovering/selecting local-ollama exposes its right-hand submenu with provider-wide option + models
  fireEvent.mouseEnter(within(primaryMenu).getByRole("menuitem", { name: /local-ollama/ }))
  const ollamaSubmenu = screen.getByRole("menu", { name: "local-ollama" })
  expect(within(ollamaSubmenu).getByRole("menuitemradio", { name: /All models in local-ollama/ })).toBeInTheDocument()
  expect(within(ollamaSubmenu).getByText("Embedding Models")).toBeInTheDocument()

  fireEvent.click(within(ollamaSubmenu).getByRole("menuitemradio", { name: /qwen3-fast-32k:latest/ }))
  expect(onChange).toHaveBeenCalledWith("model/m-1")

  // Reopen and switch to cerebras-main provider-wide scope
  fireEvent.click(trigger)
  fireEvent.mouseEnter(screen.getByRole("menuitem", { name: /cerebras-main/ }))
  const cerebrasSubmenu = screen.getByRole("menu", { name: "cerebras-main" })
  fireEvent.click(within(cerebrasSubmenu).getByRole("menuitemradio", { name: /All models in cerebras-main/ }))
  expect(onChange).toHaveBeenCalledWith("provider/prov-cerebras")
})

it("renders redesigned Chat & Team Options popover with segmented controls and active indicator", async () => {
  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route element={<ProductExperience loading={null} />}>
          <Route index element={<UserChatPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

  const trigger = await screen.findByLabelText("Team and execution options")
  expect(trigger).toHaveAttribute("data-customized", "false")

  const details = trigger.closest("details")!
  details.open = true

  expect(within(details).getByText("Chat & Team Options")).toBeInTheDocument()
  expect(within(details).getByRole("button", { name: "Choose Tree" })).toBeInTheDocument()

  const modeGroup = within(details).getByRole("group", { name: "Working mode" })
  const fastBtn = within(modeGroup).getByRole("button", { name: "Fast" })
  const deepBtn = within(modeGroup).getByRole("button", { name: "Deep" })
  expect(fastBtn).toHaveAttribute("aria-pressed", "true")
  expect(deepBtn).toHaveAttribute("aria-pressed", "false")

  fireEvent.click(deepBtn)
  expect(deepBtn).toHaveAttribute("aria-pressed", "true")
  expect(trigger).toHaveAttribute("data-customized", "true")

  const approvalGroup = within(details).getByRole("group", { name: "Approval mode" })
  const autoBtn = within(approvalGroup).getByRole("button", { name: "Auto-start" })
  fireEvent.click(autoBtn)
  expect(autoBtn).toHaveAttribute("aria-pressed", "true")

  const knowledgeGroup = within(details).getByRole("group", { name: "Architect knowledge settings" })
  const researchBtn = within(knowledgeGroup).getByRole("button", { name: "Research" })
  fireEvent.click(researchBtn)
  expect(researchBtn).toHaveAttribute("aria-pressed", "true")
})
