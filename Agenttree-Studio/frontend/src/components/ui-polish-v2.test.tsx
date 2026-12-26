import { useState } from "react"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import { api, type KnowledgeWorkspace, type LiveRun, type TreeTemplate } from "@/lib/api"
import { SettingsHubDialog } from "@/components/chat-first/settings-hub-dialog"
import type { SettingsTab } from "@/components/chat-first/context"
import { ChatTeamPicker } from "@/components/chat-team-picker"
import { KnowledgeIntelligence } from "@/components/knowledge-intelligence"
import { RunListPage } from "@/pages/runs/run-list"
import { RunDetailPage } from "@/pages/runs/run-detail"
import { TemplatesPage } from "@/pages/templates"
import { UserChatPage } from "@/pages/user-chat"

const auth = vi.hoisted(() => ({
  user: {
    id: "admin-1",
    username: "fluke",
    display_name: "Fluke",
    is_admin: true,
    is_primary_admin: true,
    is_active: true,
    must_change_password: false,
    permissions: [
      "use_trees",
      "manage_trees_agents",
      "view_executions",
      "manage_providers_models",
      "manage_tools_mcp",
      "manage_secrets",
    ],
  },
  loading: false,
  setUser: vi.fn(),
  refresh: vi.fn(),
  can: (_permission: string) => true,
}))

vi.mock("@/auth", () => ({
  useAuth: () => auth,
  useIsAdmin: () => auth.user.is_admin,
}))

function LocationProbe() {
  const { pathname, search } = useLocation()
  return <output data-testid="loc">{`${pathname}${search}`}</output>
}

const sampleTemplate: TreeTemplate = {
  id: "tpl-retail-analytics",
  name: "Retail Sales Analyst Team",
  description: "Analyzes retail CSVs and flags anomalies.",
  category: "analytics",
  template_type: "builtin",
  agent_count: 3,
  manager_count: 1,
  specialist_count: 1,
  created_by: null,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
  definition: {
    schema_version: 1,
    metadata: { difficulty: "beginner" },
    suggested_tools: [],
    trigger: null,
    output: null,
    agents: [
      {
        key: "root",
        parent_key: null,
        agent_type: "root",
        role: "root",
        name: "Root",
        description: "Lead",
        system_instruction: "Lead",
        capabilities: ["orchestration"],
        settings: {},
      },
    ],
    tool_requirements: [],
  },
}

describe("UX/UI Polish v2", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
  })

  afterEach(async () => {
    await i18n.changeLanguage("en")
  })

  it("embeds Templates tab inside SettingsHubDialog and navigates smoothly on Use template", async () => {
    vi.spyOn(api, "listTemplates").mockResolvedValue([sampleTemplate])

    function Harness() {
      const [open, setOpen] = useState(true)
      const [tab, setTab] = useState<SettingsTab>("general")
      return (
        <>
          <SettingsHubDialog open={open} tab={tab} onTabChange={setTab} onOpenChange={setOpen} />
          <LocationProbe />
        </>
      )
    }

    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Routes>
          <Route path="*" element={<Harness />} />
        </Routes>
      </MemoryRouter>,
    )

    const dialog = screen.getByRole("dialog")
    const templatesTab = within(dialog).getByRole("tab", { name: "Templates" })
    expect(templatesTab).toBeVisible()

    fireEvent.click(templatesTab)
    expect(templatesTab).toHaveAttribute("aria-selected", "true")

    const panel = within(dialog).getByRole("tabpanel", { name: "templates" })
    expect(await within(panel).findByText("Retail Sales Analyst Team")).toBeVisible()
    const embeddedRoot = panel.querySelector(".templates-workspace")
    expect(embeddedRoot).toHaveClass("templates-workspace-embedded")
    expect(embeddedRoot).not.toHaveClass("cf-page")
    expect(embeddedRoot).toHaveAttribute("data-embedded", "true")

    // Clicking "Use template" closes modal and routes to Visual Builder with template query param
    fireEvent.click(within(panel).getByRole("button", { name: /Use/i }))
    await waitFor(() => {
      const loc = screen.getByTestId("loc").textContent ?? ""
      expect(loc).toContain("/trees/new/visual?")
      expect(loc).toContain("template=tpl-retail-analytics")
      expect(loc).toContain("from=templates")
    })
  })

  it("truncates long team names cleanly inside ChatTeamPicker trigger", () => {
    const longName = "Self-learning benchmark backend_api A — Extended Enterprise Edition With Very Long Title"
    render(
      <MemoryRouter>
        <ChatTeamPicker
          teams={[{ id: "t-1", name: longName, description: "Enterprise team", ready: true, status: "ready", agent_count: 4 }]}
          teamId="t-1"
          busy={false}
          hasConversation={false}
          recentIds={[]}
          onSelect={vi.fn()}
        />
      </MemoryRouter>,
    )
    const trigger = screen.getByRole("button", { name: /Choose Tree/i })
    expect(trigger).toHaveClass("overflow-hidden", "min-w-0", "max-w-full")
    expect(trigger).toHaveAttribute("title", longName)
    const labelSpan = within(trigger).getByText(longName)
    expect(labelSpan).toHaveClass("truncate", "min-w-0", "flex-1")
  })

  it("renders separate filename and status badge in chat attachment card plus polished external provider consent bar", async () => {
    vi.spyOn(api, "workspaceCatalog").mockResolvedValue({
      trees: [],
      visible_teams: [],
      cli_download: null,
      cli_version: "0.1.0",
    })
    vi.spyOn(api, "assistantModels").mockResolvedValue({
      default_model_id: "m-1",
      models: [{ id: "m-1", label: "Cerebras · qwen-3.8-27b", provider_type: "cerebras", local: false }],
    })
    vi.spyOn(api, "chatHistory").mockResolvedValue({ items: [], has_more: false } as never)
    vi.spyOn(api, "createChatSession").mockResolvedValue({
      id: "sess-up-1",
      title: "New chat",
      tree_id: null,
      tree_name: null,
      tree_available: true,
      active_run_id: null,
      messages: [],
      created_at: "2026-12-26T06:00:00Z",
      updated_at: "2026-12-26T06:00:00Z",
      conversation: { local_only: false, active_turn: null },
    } as never)
    vi.spyOn(api, "uploadChatFileWithProgress").mockResolvedValue({
      id: "up-1",
      name: "quarterly-retail-sales-report-2026-final.pdf",
      media_type: "application/pdf",
      size_bytes: 245760,
      extraction_status: "unreadable",
      excerpt_truncated: false,
    })

    const { container } = render(
      <MemoryRouter initialEntries={["/chat"]}>
        <UserChatPage />
      </MemoryRouter>,
    )

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement
    expect(fileInput).toBeTruthy()
    const file = new File(["%PDF-1.4"], "quarterly-retail-sales-report-2026-final.pdf", { type: "application/pdf" })
    fireEvent.change(fileInput, { target: { files: [file] } })

    const cardName = await screen.findByText("quarterly-retail-sales-report-2026-final.pdf")
    expect(cardName).toHaveClass("chat-upload-name")
    const card = cardName.closest("li")
    expect(card).toHaveClass("chat-upload-card")
    const badge = card?.querySelector(".chat-upload-badge")
    expect(badge).toBeTruthy()
    expect(badge).toHaveAttribute("data-tone", "warning")
    expect(badge?.textContent).not.toContain("quarterly-retail-sales-report-2026-final.pdf")

    // External provider consent bar wraps checkbox cleanly
    const consentCheckbox = screen.getByRole("checkbox")
    const consentBar = consentCheckbox.closest("label")
    expect(consentBar).toHaveClass("chat-attachment-consent")
    expect(consentBar).toHaveAttribute("data-checked", "false")
    fireEvent.click(consentCheckbox)
    expect(consentBar).toHaveAttribute("data-checked", "true")
  })

  it("renders BLOCKED gate explanation tooltip and subtext in Self-Learning Overview & Activity (EN & TH)", async () => {
    const workspace: KnowledgeWorkspace = {
      items: [],
      overview: {
        verified: 10,
        sources: 14,
        domains: 2,
        reused: 3,
        experiences: 4,
        external_sessions: 1,
        pending: 0,
        sample_limited: false,
        sessions: [],
        outcomes: { ready: 1, blocked: 1 },
        origin_distribution: { internal: 1, mixed: 0, external: 1, none: 0 },
      },
      readiness: [],
      patterns: [],
      activity: [
        {
          id: "aud-blocked-1",
          created_at: "2026-12-26T06:00:00Z",
          domains: ["cleanroom"],
          title: "Cleanroom Air Classification (ISO 14644)",
          origin: "external",
          coverage: 73,
          outcome: "blocked",
          supported: 1,
          sufficient: false,
          termination: "budget_exhausted",
          queries: 8,
          retained: 1,
          internal_reused: 0,
          duration_ms: 68000,
        },
      ],
      has_more: { knowledge: false, patterns: false, activity: false },
    }
    vi.spyOn(api, "knowledgeWorkspace").mockResolvedValue(workspace)
    vi.spyOn(api, "learningReadiness").mockResolvedValue({
      memory_enabled: true,
      research_enabled: true,
      native_vector: true,
      search: "ready",
      search_provider: "brave",
      search_fallback_enabled: true,
      search_fallback_available: true,
      brave_api_key_configured: true,
      embedding_model: "qwen3-embedding:0.6b",
      embedding_available: true,
    })
    vi.spyOn(api, "retrievalIndexing").mockResolvedValue({
      profile: "native",
      projections: {},
      queue: {},
      traffic: { queries: 0, cache_ratio: null, latency_ms: {} },
    })
    vi.spyOn(api, "listExperience").mockResolvedValue([])

    const { rerender } = render(
      <MemoryRouter>
        <KnowledgeIntelligence view="overview" />
      </MemoryRouter>,
    )

    const blockedBadge = await screen.findByText("BLOCKED")
    expect(blockedBadge).toHaveAttribute(
      "title",
      "Current gate requires 100% coverage across all critical sub-requirements with zero conflicts.",
    )
    expect(
      screen.getByText("Current gate requires 100% coverage across all critical sub-requirements with zero conflicts."),
    ).toBeVisible()

    // Switch to Thai and verify Activity view shows Thai gate hint
    await i18n.changeLanguage("th")
    rerender(
      <MemoryRouter>
        <KnowledgeIntelligence view="activity" />
      </MemoryRouter>,
    )
    expect(
      await screen.findByText("เกณฑ์ปัจจุบันต้องครอบคลุมครบ 100% ทุกหัวข้อย่อยสำคัญและไม่มีข้อขัดแย้ง"),
    ).toBeVisible()
  })

  it("renders sticky Runs filter panel and sticky Execution Detail header + section nav", async () => {
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    vi.spyOn(api, "listRunPage").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 })

    const { container: listContainer } = render(
      <MemoryRouter initialEntries={["/executions"]}>
        <RunListPage />
      </MemoryRouter>,
    )
    expect(listContainer.querySelector(".orbit-run-ledger-body .orbit-run-filters")).toBeTruthy()
    expect(listContainer.querySelectorAll('.orbit-run-filters input[type="datetime-local"]').length).toBe(2)

    const liveRun: LiveRun = {
      run_id: "run-sticky-1",
      tree_id: "tree-1",
      tree_version_id: "ver-1",
      status: "completed",
      final_status: "completed",
      cancellation_requested: false,
      artifact_count: 0,
      execution_mode: "deep",
      created_at: "2026-12-26T06:00:00Z",
      started_at: "2026-12-26T06:00:01Z",
      finished_at: "2026-12-26T06:00:10Z",
      latest_event_sequence: 0,
      final_output: "Done",
      partial_output: null,
      partial_delivery: null,
      usage: null,
      metrics: null,
      error: null,
    }
    vi.spyOn(api, "getLiveRun").mockResolvedValue(liveRun)
    vi.spyOn(api, "getRun").mockResolvedValue({
      id: "run-sticky-1",
      tree_id: "tree-1",
      tree_version_id: "ver-1",
      status: "completed",
      execution_mode: "deep",
      input: { input: "Test prompt" },
      created_at: "2026-12-26T06:00:00Z",
      started_at: "2026-12-26T06:00:01Z",
      finished_at: "2026-12-26T06:00:10Z",
      trace: [],
      artifacts: [],
      state: {},
    } as never)
    vi.spyOn(api, "getLiveArtifacts").mockResolvedValue({ artifacts: [] })
    vi.spyOn(api, "getTree").mockResolvedValue(null as never)

    const { container: detailContainer } = render(
      <MemoryRouter initialEntries={["/executions/run-sticky-1"]}>
        <Routes>
          <Route path="/executions/:runId" element={<RunDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(detailContainer.querySelector(".studio-run-sticky-head #run-overview")).toBeTruthy()
    })
    expect(detailContainer.querySelector(".orbit-inspector-workspace .studio-run-links")).toBeTruthy()
  })

  it("uses standard standalone workspace container (.cf-page) on /templates route", async () => {
    vi.spyOn(api, "listTemplates").mockResolvedValue([sampleTemplate])

    const { container } = render(
      <MemoryRouter initialEntries={["/templates"]}>
        <TemplatesPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText("Retail Sales Analyst Team")).toBeVisible()
    const root = container.querySelector(".templates-workspace")
    expect(root).toHaveClass("cf-page")
    expect(root).not.toHaveClass("templates-workspace-embedded")
    expect(root).toHaveAttribute("data-embedded", "false")
    expect(container.querySelector(".templates-filter-bar")).toBeTruthy()
    expect(container.querySelector(".templates-grid .templates-card")).toBeTruthy()
  })
})
