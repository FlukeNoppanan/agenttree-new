import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { api, type ChatSession, type LiveRun, type StudioUser, type TreeListItem } from "@/lib/api"
import { PlaygroundResult } from "@/components/playground-result"
import { ChatTeamPicker } from "@/components/chat-team-picker"
import { RunTimeline } from "@/components/live/run-timeline"
import { RunDetailPage } from "@/pages/runs/run-detail"
import { TreeListPage } from "@/pages/trees/tree-list"
import { UserChatPage } from "@/pages/user-chat"
import { ChatFirstLayout } from "@/components/chat-first/layout"
import en from "@/locales/en/translation.json"
import th from "@/locales/th/translation.json"

const mockUser: { current: StudioUser } = {
  current: {
    id: "user-1",
    username: "fluke",
    display_name: "Fluke",
    is_admin: true,
    is_primary_admin: false,
    is_active: true,
    must_change_password: false,
    permissions: ["manage_trees_agents", "use_trees", "view_executions", "manage_providers_models"],
    allowed_tree_ids: [],
    tree_access_mode: "selected",
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    last_login_at: null,
  },
}

vi.mock("@/auth", () => ({
  useAuth: () => ({
    user: mockUser.current,
    loading: false,
    setUser: vi.fn(),
    refresh: vi.fn(),
    can: (perm: string) => Boolean(mockUser.current.is_admin || mockUser.current.permissions.includes(perm as never)),
  }),
  useIsAdmin: () => Boolean(mockUser.current.is_admin),
}))

vi.mock("@/lib/run-live", async importOriginal => {
  const actual = await importOriginal<typeof import("@/lib/run-live")>()
  return { ...actual, openRunStream: vi.fn(() => vi.fn()) }
})

describe("Phase 2 UI & Frontend Bugfixes (v1)", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  // Bug 1: Read-only historical chats when original Tree is unavailable
  it("allows opening unavailable-tree chats from sidebar in read-only mode", async () => {
    const unavailableChat: ChatSession = {
      id: "old-chat-1",
      tree_id: null,
      available: false,
      read_only: true,
      title: "Historical Migration Plan",
      messages: [
        { id: "u1", role: "user", run_id: "old-run-1", text: "Plan zero-downtime Postgres migration", status: "completed" },
        { id: "a1", role: "assistant", run_id: "old-run-1", text: "Step 1: Expand schema first.", status: "completed" },
      ],
      active_run_id: null,
      created_at: "2026-12-21T10:00:00Z",
      updated_at: "2026-12-21T10:01:00Z",
    }

    vi.spyOn(api, "chatHistory").mockResolvedValue({
      items: [
        {
          id: "old-chat-1",
          tree_id: null,
          title: "Historical Migration Plan",
          updated_at: "2026-12-21T10:01:00Z",
          available: false,
          read_only: true,
        },
      ],
      next_offset: null,
    })
    vi.spyOn(api, "getChatSession").mockResolvedValue(unavailableChat)
    vi.spyOn(api, "workspaceCatalog").mockResolvedValue({
      access_status: "ready",
      trees: [{ id: "t-1", name: "Active Team", description: "Ready", ready: true }],
      visible_teams: [{ id: "t-1", name: "Active Team", description: "Ready", ready: true, status: "ready", can_manage: true, agent_count: 3 }],
      cli_download: null,
      cli_version: "0.1.0",
    })
    vi.spyOn(api, "assistantModels").mockResolvedValue({ models: [], default_model_id: null })

    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Routes>
          <Route element={<ChatFirstLayout />}>
            <Route path="/chat" element={<UserChatPage />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    const historyBtn = await screen.findByRole("button", { name: /^Historical Migration Plan/ })
    expect(historyBtn).not.toBeDisabled()
    fireEvent.click(historyBtn)

    expect(await screen.findByText("Plan zero-downtime Postgres migration")).toBeVisible()
    expect(screen.getByText("Step 1: Expand schema first.")).toBeVisible()
    expect(screen.getByText("Original Team is no longer available")).toBeVisible()
    expect(screen.getByRole("textbox", { name: /message/i })).toBeDisabled()
    expect(screen.getByRole("button", { name: /send/i })).toBeDisabled()
  })

  // Bug 2: GFM Markdown tables, horizontal rules, and code blocks in Results & Artifacts (Formatted mode)
  it("renders GFM markdown tables, horizontal rules, and fenced code blocks in PlaygroundResult Formatted mode", () => {
    const md = [
      "## Comparison Summary",
      "",
      "| Option | Cost | Risk |",
      "| :--- | :---: | ---: |",
      "| **Paper** | `Low` | High |",
      "| **Online** | Free | Low |",
      "",
      "---",
      "",
      "```sql",
      "SELECT count(*) FROM trees;",
      "```",
    ].join("\n")

    const { container, rerender } = render(<PlaygroundResult value={md} raw={false} />)
    const table = container.querySelector("table")
    expect(table).not.toBeNull()
    expect(container.querySelectorAll("thead th")).toHaveLength(3)
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2)
    expect(screen.getByText("Paper").tagName).toBe("STRONG")
    expect(container.querySelector("td code")?.textContent).toBe("Low")
    expect(container.querySelector("hr")).not.toBeNull()
    expect(container.querySelector("pre code")?.textContent).toBe("SELECT count(*) FROM trees;")

    rerender(<PlaygroundResult value={md} raw />)
    expect(container.querySelector("table")).toBeNull()
    expect(container.querySelector("pre")?.textContent).toBe(JSON.stringify(md, null, 2))
  })

  // Bug 3: nav.teams and other missing i18n keys translated in both EN and TH
  it("renders translated Teams heading instead of raw nav.teams key in EN and TH", async () => {
    const teams = [
      { id: "team-1", name: "Retail Analytics Team", description: "Sales analysis", ready: true, status: "ready", can_manage: true, agent_count: 3 },
    ]
    const { rerender } = render(
      <MemoryRouter>
        <ChatTeamPicker teams={teams} teamId="" busy={false} hasConversation={false} recentIds={[]} onSelect={vi.fn()} />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole("button", { name: "Choose Tree" }))
    expect(await screen.findByRole("heading", { name: "Teams" })).toBeVisible()
    expect(screen.queryByText("nav.teams")).not.toBeInTheDocument()

    await i18n.changeLanguage("th")
    rerender(
      <MemoryRouter>
        <ChatTeamPicker teams={teams} teamId="" busy={false} hasConversation={false} recentIds={[]} onSelect={vi.fn()} />
      </MemoryRouter>,
    )
    expect(await screen.findByRole("heading", { name: "ทีม" })).toBeVisible()
    expect(screen.queryByText("nav.teams")).not.toBeInTheDocument()

    expect(en.nav.teams).toBe("Teams")
    expect(th.nav.teams).toBe("ทีม")
    expect(en.common.error).toBeTruthy()
    expect(th.common.error).toBeTruthy()
    expect(en.toolCatalogV1.manageSecrets).toBeTruthy()
    expect(th.toolCatalogV1.manageSecrets).toBeTruthy()
  })

  // Bug 4: Run Timeline counter never shows 30 / 0 or 93 / 78
  it("displays accurate shown / total timeline counts when cursor is 0 or behind stored trace count", async () => {
    const stamp = "2026-12-25T10:00:00Z"
    const thirtyEvents = Array.from({ length: 30 }, (_, i) => ({
      sequence: i + 1,
      type: "agent.step",
      agent_id: "root",
      agent_name: "Root",
      payload: {},
      created_at: stamp,
    }))
    const { rerender } = render(
      <RunTimeline
        model={{ events: thirtyEvents, cursor: 0, text: {}, dropped: 0 }}
        tree={null}
        versionId="v1"
      />,
    )
    expect(screen.getByText("30 / 30")).toBeVisible()

    const ninetyThreeEvents = Array.from({ length: 93 }, (_, i) => ({
      sequence: i + 1,
      type: "agent.step",
      agent_id: "root",
      agent_name: "Root",
      payload: {},
      created_at: stamp,
    }))
    rerender(
      <RunTimeline
        model={{ events: ninetyThreeEvents, cursor: 78, text: {}, dropped: 0 }}
        tree={null}
        versionId="v1"
      />,
    )
    expect(screen.getByText("93 / 93")).toBeVisible()

    // Verify RunDetailPage also updates cursor from stored.trace on terminal runs
    const doneRun: LiveRun = {
      run_id: "run-done",
      tree_id: "tree-1",
      tree_version_id: "v1",
      status: "completed",
      final_status: "completed",
      created_at: stamp,
      started_at: stamp,
      finished_at: stamp,
      cancellation_requested: false,
      error: null,
      artifact_count: 0,
      latest_event_sequence: 30,
      final_output: "Done",
    }
    vi.spyOn(api, "getLiveRun").mockResolvedValue(doneRun)
    vi.spyOn(api, "getLiveArtifacts").mockResolvedValue({ artifacts: [] })
    vi.spyOn(api, "getTree").mockResolvedValue(null as never)
    vi.spyOn(api, "getRun").mockResolvedValue({
      id: "run-done",
      tree_id: "tree-1",
      tree_version_id: "v1",
      status: "completed",
      input: {},
      trace: thirtyEvents.map(e => ({
        id: String(e.sequence),
        run_id: "run-done",
        sequence: e.sequence,
        event_type: e.type,
        agent_id: e.agent_id,
        agent_name: e.agent_name,
        payload: e.payload,
        created_at: e.created_at,
      })),
    } as never)

    render(
      <MemoryRouter initialEntries={["/executions/run-done"]}>
        <Routes>
          <Route path="/executions/:runId" element={<RunDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText("30 / 30")).toBeVisible()
    expect(screen.queryByText("30 / 0")).not.toBeInTheDocument()
  })

  // Bug 5: TreeListPage renders all user teams across statuses without dropping any
  it("lists all teams returned by api.listTrees across ready and draft statuses", async () => {
    const items: TreeListItem[] = [
      {
        id: "t-ready",
        name: "Retail Analytics Team",
        description: "Production team",
        status: "ready",
        version_number: 1,
        managers_count: 1,
        specialists_count: 2,
        model_ids: ["gpt-oss-120b"],
        updated_at: "2026-12-25T10:00:00Z",
      },
      {
        id: "t-draft",
        name: "Draft Experiment Team",
        description: null as unknown as string,
        status: "draft",
        version_number: 1,
        managers_count: 1,
        specialists_count: 1,
        model_ids: ["qwen-3.8-27b"],
        updated_at: "2026-12-24T10:00:00Z",
      },
    ]
    vi.spyOn(api, "listTrees").mockResolvedValue(items)
    render(
      <MemoryRouter>
        <TreeListPage />
      </MemoryRouter>,
    )
    expect(await screen.findByText("Retail Analytics Team")).toBeVisible()
    expect(screen.getByText("Draft Experiment Team")).toBeVisible()
    await waitFor(() => expect(api.listTrees).toHaveBeenCalledTimes(1))
  })
})
