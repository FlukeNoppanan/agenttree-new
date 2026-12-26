import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n"
import {
  api,
  type ExperienceCase,
  type KnowledgeAudit,
  type KnowledgeWorkspace,
  type LearningReadiness,
  type RetrievalIndexing,
  type StudioUser,
} from "@/lib/api"
import { LearningPage } from "@/pages/learning"

const mockAdmin: StudioUser = {
  id: "admin-1",
  username: "fluke",
  display_name: "Fluke",
  is_admin: true,
  is_primary_admin: true,
  is_active: true,
  must_change_password: false,
  permissions: ["manage_trees_agents", "use_trees", "view_executions", "manage_providers_models", "manage_tools_mcp"],
  allowed_tree_ids: [],
  tree_access_mode: "all",
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
  last_login_at: null,
}

vi.mock("@/auth", () => ({
  useAuth: () => ({
    user: mockAdmin,
    loading: false,
    setUser: vi.fn(),
    refresh: vi.fn(),
    can: () => true,
  }),
  useIsAdmin: () => true,
}))

const readinessFixture: LearningReadiness = {
  memory_enabled: true,
  research_enabled: true,
  native_vector: true,
  search: "ready",
  embedding_model: "qwen3-embedding:0.6b",
  embedding_available: true,
  expected_native_dimensions: 1024,
  dimension_warning: null,
}

const indexingFixture: RetrievalIndexing = {
  profile: "native",
  projections: {
    learning_knowledge: { ready: 14, pending: 1 },
    learning_embeddings: { ready: 6 },
  },
  queue: { pending: 1 },
  traffic: {
    queries: 12,
    cache_ratio: 0.4,
    latency_ms: { "50": 18.4, "95": 42.7 },
  },
  expected_native_dimensions: 1024,
  dimension_warning: null,
}

const workspaceFixture: KnowledgeWorkspace = {
  items: [
    {
      id: "k-1",
      domain: "water_quality",
      topic: "heavy_metals",
      statement: "EPA action level for lead in drinking water is 15 ppb at the 90th percentile.",
      status: "active",
      conditions: [],
      verified_at: "2026-12-24T10:00:00Z",
      expires_at: "2027-01-23T10:00:00Z",
      usage_count: 3,
      fingerprint: "fp1234567890abcdef",
      has_embedding: true,
      embedding_model: "qwen3-embedding:0.6b",
      embedding_dimensions: 1024,
      sources: [
        {
          url: "https://www.epa.gov/ground-water-and-drinking-water/basic-information-about-lead-drinking-water",
          title: "Basic Information about Lead in Drinking Water",
          reliability: "primary",
          content_hash: "a1b2c3d4e5f60718293a4b5c",
          supporting_quote: "EPA action level for lead in drinking water is 15 ppb at the 90th percentile.",
          requirement_title: "Lead threshold compliance",
          has_embedding: true,
          embedding_status: "embedded",
          embedding_model: "qwen3-embedding:0.6b",
          verification: [
            {
              policy: "akaa-hybrid/4.1",
              verdict: "SUPPORTS",
              status: "accepted",
              source_digest: "a1b2c3d4e5f60718293a4b5c",
            },
          ],
        },
      ],
    },
    {
      id: "k-2",
      domain: "occupational_safety",
      topic: "ppe_rules",
      statement: "Employers must provide personal protective equipment when engineering controls cannot eliminate hazards.",
      status: "active",
      conditions: [],
      verified_at: "2026-12-23T08:00:00Z",
      expires_at: "2027-01-22T08:00:00Z",
      usage_count: 0,
      has_embedding: false,
      embedding_model: null,
      embedding_dimensions: null,
      sources: [
        {
          url: "https://101.safety.ac.th/ppe-guide",
          title: "Workplace PPE Guide",
          reliability: "public",
          content_hash: "99887766554433221100",
          requirement_title: "PPE compliance rule",
        },
      ],
    },
  ],
  patterns: [],
  readiness: [
    {
      domain: "water_quality",
      state: "not_evaluated",
      knowledge: 10,
      verified: 10,
      reuse_count: 6,
      experiences: 2,
      sources: 5,
      latest: "2026-12-24T10:00:00Z",
      topics: ["heavy_metals"],
      gaps: [],
    },
    {
      domain: "occupational_safety",
      state: "not_evaluated",
      knowledge: 4,
      verified: 4,
      reuse_count: 1,
      experiences: 1,
      sources: 2,
      latest: "2026-12-23T08:00:00Z",
      topics: ["ppe_rules"],
      gaps: ["Chemical spill response threshold"],
    },
  ],
  activity: [
    {
      id: "audit-1",
      created_at: "2026-12-25T09:00:00Z",
      domains: ["water_quality"],
      title: "Drinking water lead compliance",
      origin: "internal",
      coverage: 100,
      outcome: "ready",
      sufficient: true,
      termination: "sufficient",
      queries: 0,
      supported: 3,
      retained: 0,
      internal_reused: 3,
      external_used: 0,
      duration_ms: 820,
    },
    {
      id: "audit-2",
      created_at: "2026-12-24T14:00:00Z",
      domains: ["occupational_safety"],
      title: "High-voltage substation safety",
      origin: "none",
      coverage: 45,
      outcome: "blocked",
      sufficient: false,
      termination: "budget_exhausted",
      queries: 4,
      supported: 1,
      retained: 1,
      internal_reused: 0,
      external_used: 1,
      duration_ms: 14500,
    },
  ],
  overview: {
    experiences: 3,
    verified: 14,
    sources: 7,
    domains: 2,
    reused: 7,
    external_sessions: 1,
    pending: 0,
    patterns: 0,
    sample_limited: false,
    sessions: [{ date: "2026-12-25", count: 2 }],
    outcomes: { ready: 1, blocked: 1 },
    origin_distribution: { internal: 3, mixed: 1, external: 2, none: 1 },
  },
  has_more: { knowledge: false, patterns: false, activity: false },
}

const experiencesFixture: ExperienceCase[] = [
  {
    id: "exp-1",
    title: "Water Quality Audit Team",
    summary: "Analyzes water samples against EPA standards",
    category: "water_quality",
    origin: "architect",
    revision: 1,
    archived: false,
    rating: 5,
    feedback: null,
    agent_count: 4,
    eligibility: "validated",
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z",
    outcomes: {
      state: "executed",
      completed: 3,
      failed: 0,
      cancelled: 0,
      revisions: 1,
      latest_run: "run-1",
      last_run_at: "2026-12-24T00:00:00Z",
      mean_duration_ms: 6200,
      usage: { total_tokens: 4120 },
    },
  },
  {
    id: "exp-2",
    title: "Unstable Draft Team",
    summary: "Failed repeated executions",
    category: "occupational_safety",
    origin: "architect",
    revision: 1,
    archived: false,
    rating: 1,
    feedback: null,
    agent_count: 3,
    eligibility: "needs_review",
    created_at: "2026-12-21T00:00:00Z",
    updated_at: "2026-12-22T00:00:00Z",
    outcomes: {
      state: "poor",
      completed: 0,
      failed: 2,
      cancelled: 0,
      revisions: 0,
      latest_run: "run-2",
      mean_duration_ms: 3400,
      usage: { total_tokens: 900 },
    },
  },
  {
    id: "exp-3",
    title: "Fresh Generated Team",
    summary: "Awaiting first execution",
    category: "water_quality",
    origin: "architect",
    revision: 1,
    archived: false,
    rating: null,
    feedback: null,
    agent_count: 3,
    eligibility: "provisional",
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
    outcomes: {
      state: "generated",
      completed: 0,
      failed: 0,
      cancelled: 0,
      revisions: 0,
      latest_run: null,
      mean_duration_ms: null,
      usage: {},
    },
  },
]

const auditDetailFixture: KnowledgeAudit = {
  audit_id: "audit-1",
  specification: {
    domains: ["water_quality"],
    requirements: [
      { id: "r1", domain: "water_quality", topic: "heavy_metals", description: "Verify lead thresholds", priority: "critical", criteria: [] },
    ],
  },
  decision: {
    sufficient: true,
    coverage: 100,
    threshold: 90,
    critical_met: 1,
    critical_total: 1,
    contradiction_gate: false,
    requirements: [{ requirement_id: "r1", score: 1, supported: ["k-1"], unsupported: [], contradictions: [] }],
  },
  evidence: [],
  mappings: [],
  iterations: [],
  termination: "sufficient",
  retained_ids: [],
}

function mount(initialEntry = "/learning") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/learning" element={<LearningPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe("Self-Learning Center UX/UI Dashboard (v1)", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
    vi.spyOn(api, "learningReadiness").mockResolvedValue(readinessFixture)
    vi.spyOn(api, "retrievalIndexing").mockResolvedValue(indexingFixture)
    vi.spyOn(api, "knowledgeWorkspace").mockResolvedValue(workspaceFixture)
    vi.spyOn(api, "listExperience").mockResolvedValue(experiencesFixture)
    vi.spyOn(api, "knowledgeAudit").mockResolvedValue(auditDetailFixture)
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    vi.spyOn(api, "getExperiencePolicy").mockResolvedValue({
      revision: 1,
      values: {
        memory_enabled: true,
        research_enabled: true,
        reuse_threshold: 0.72,
        candidate_limit: 240,
        search_queries: 4,
        fetched_documents: 6,
        research_seconds: 45,
        request_seconds: 7,
        response_bytes: 262144,
        freshness_days: 30,
      },
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("renders 4 core tabs, Live Engine Health Strip, clickable KPIs, Origin breakdown, Recent sessions, and Domain click-to-filter", async () => {
    mount()

    const nav = await screen.findByRole("navigation", { name: "AgentTree Learning Center" })
    const tabButtons = within(nav).getAllByRole("button")
    expect(tabButtons.map(btn => btn.textContent)).toEqual([
      "Overview",
      "Knowledge Base",
      "Team Memory",
      "Activity & Audit Log",
    ])

    // Top-right Learning Settings button opens modal with ExperienceSettings
    const settingsBtn = screen.getByRole("button", { name: "Learning Settings" })
    expect(settingsBtn).toBeVisible()

    // Live Engine Health Strip shows real values from /readiness and /indexing
    const healthStrip = await screen.findByLabelText("Live learning engine health")
    expect(within(healthStrip).getByText("SearXNG · Ready")).toBeVisible()
    expect(within(healthStrip).getByText("qwen3-embedding:0.6b · 1024d")).toBeVisible()
    expect(within(healthStrip).getByText("20/21 Indexed · Queue 1")).toBeVisible()
    expect(within(healthStrip).getByText("p50 18.4 / p95 42.7 ms")).toBeVisible()

    // 4 KPI cards with live experience breakdown
    const kpiSection = screen.getByLabelText("Learning key metrics")
    expect(within(kpiSection).getByText("14")).toBeVisible()
    expect(within(kpiSection).getByText("7 verified sources")).toBeVisible()
    expect(within(kpiSection).getByText("Executed 1")).toBeVisible()
    expect(within(kpiSection).getByText("Needs Review 1")).toBeVisible()
    expect(within(kpiSection).getByText("Generated 1")).toBeVisible()

    // Origin Breakdown & Recent Verified Sessions
    expect(screen.getByText("Internal Reuse Only")).toBeVisible()
    expect(screen.getByText("Drinking water lead compliance")).toBeVisible()
    expect(screen.getByText("Internal Reuse · 0 Queries")).toBeVisible()
    expect(screen.getByText("READY")).toBeVisible()
    expect(screen.getByText("BLOCKED")).toBeVisible()

    // Clicking a domain card jumps to Knowledge Base filtered by that domain
    const domainSection = screen.getByLabelText("Domain Readiness Grid")
    fireEvent.click(within(domainSection).getByRole("button", { name: /Water quality/i }))

    await waitFor(() => {
      expect(within(nav).getByRole("button", { name: "Knowledge Base" })).toHaveAttribute("aria-pressed", "true")
    })
    expect(await screen.findByText(/Filtered by domain: Water quality/i)).toBeVisible()
  })

  it("displays Evidence Cards with Primary Source, Vector Ready (1024d), Verification Proof, and Reused > 0 filter", async () => {
    mount("/learning?view=knowledge")

    expect(await screen.findByText("Lead threshold compliance")).toBeVisible()
    expect(screen.getByText("Primary Source")).toBeVisible()
    expect(screen.getByText("Vector Ready (1024d)")).toBeVisible()
    expect(screen.getByText("Queued")).toBeVisible()
    expect(screen.getByText("Reused 3×")).toBeVisible()

    // External hostname link opens in new tab
    const epaLink = screen.getByRole("link", { name: /www\.epa\.gov/i })
    expect(epaLink).toHaveAttribute("target", "_blank")
    expect(epaLink).toHaveAttribute("href", expect.stringContaining("www.epa.gov"))

    // Expand Verification Proof
    const proofs = screen.getAllByText("Verification Proof")
    fireEvent.click(proofs[0])
    expect(screen.getByText("akaa-hybrid/4.1")).toBeVisible()
    expect(screen.getByText("SUPPORTS")).toBeVisible()
    expect(screen.getByText("qwen3-embedding:0.6b")).toBeVisible()
    expect(screen.getByText("a1b2c3d4e5f6…")).toBeVisible()

    // Toggle "Reused > 0 only" hides zero-reuse items
    const reusedToggle = screen.getByRole("button", { name: "Reused > 0 only" })
    fireEvent.click(reusedToggle)
    expect(await screen.findByText("Lead threshold compliance")).toBeVisible()
    expect(screen.queryByText("PPE compliance rule")).not.toBeInTheDocument()
  })

  it("merges Team Experiences and Learned Team Patterns empty state with real progress counters", async () => {
    mount("/learning?view=experience")

    expect(await screen.findByText("Water Quality Audit Team")).toBeVisible()
    expect(screen.getByText(/Teams marked Needs Review \(Poor\) or Excluded are automatically filtered out/i)).toBeVisible()
    expect(screen.getByText(/4,120 tok/)).toBeVisible()

    // Learned Team Patterns section below with meaningful empty state + live progress
    expect(screen.getByRole("heading", { name: "Learned Team Patterns" })).toBeVisible()
    expect(await screen.findByText("No crystallized Team Patterns yet")).toBeVisible()
    expect(screen.getByText("1 Executed teams")).toBeVisible()
    expect(screen.getByText("1 Validated teams")).toBeVisible()
    expect(screen.getByText("2 Active domains")).toBeVisible()
  })

  it("filters Activity & Audit Log sessions and opens detail drawer on row click", async () => {
    mount("/learning?view=activity")

    expect(await screen.findByText("Drinking water lead compliance")).toBeVisible()
    expect(screen.getByText("High-voltage substation safety")).toBeVisible()

    // Filter to Blocked only
    fireEvent.click(screen.getByRole("button", { name: /Blocked \(BLOCKED\)/i }))
    expect(screen.queryByText("Drinking water lead compliance")).not.toBeInTheDocument()
    expect(screen.getByText("High-voltage substation safety")).toBeVisible()

    // Switch back to All and click session row to open detail drawer
    fireEvent.click(screen.getByRole("button", { name: /All/i }))
    fireEvent.click(screen.getByRole("button", { name: "Drinking water lead compliance" }))

    const drawer = await screen.findByLabelText("Session details")
    expect(within(drawer).getByText("sufficient")).toBeVisible()
    await waitFor(() => expect(api.knowledgeAudit).toHaveBeenCalledWith("audit-1"))
  })

  it("renders clean Thai localization without raw keys and opens Learning Settings dialog", async () => {
    await i18n.changeLanguage("th")
    mount()

    const nav = await screen.findByRole("navigation", { name: "ศูนย์การเรียนรู้ของ AgentTree" })
    expect(within(nav).getByRole("button", { name: "ภาพรวม" })).toBeVisible()
    expect(within(nav).getByRole("button", { name: "คลังความรู้" })).toBeVisible()
    expect(within(nav).getByRole("button", { name: "ความทรงจำทีม" })).toBeVisible()
    expect(within(nav).getByRole("button", { name: "ประวัติการเรียนรู้" })).toBeVisible()

    fireEvent.click(screen.getByRole("button", { name: "ตั้งค่าการเรียนรู้" }))
    const dialog = await screen.findByRole("dialog", { name: "ตั้งค่าการเรียนรู้" })
    expect(dialog).toBeVisible()
  })

  it("displays active Brave Search provider and Fallback Ready badge in Health Strip and allows BYOK key save/clear in Settings", async () => {
    vi.mocked(api.learningReadiness).mockResolvedValue({
      ...readinessFixture,
      search_provider: "brave",
      search_fallback_enabled: true,
      search_fallback_available: true,
      brave_api_key_configured: true,
    })
    const saveKeySpy = vi.spyOn(api, "saveLearningSearchKey").mockResolvedValue({ brave_api_key_configured: true })
    const clearKeySpy = vi.spyOn(api, "clearLearningSearchKey").mockResolvedValue({ brave_api_key_configured: false })

    mount()

    expect(await screen.findByText("Brave Search · Ready")).toBeVisible()
    expect(screen.getByText("Fallback Ready")).toBeVisible()

    // Open Learning Settings dialog and verify Search Provider & BYOK key controls
    fireEvent.click(screen.getByRole("button", { name: "Learning Settings" }))
    const dialog = await screen.findByRole("dialog", { name: "Learning Settings" })
    expect(await within(dialog).findByLabelText("External Search Provider")).toBeVisible()
    expect(within(dialog).getByText("Configured")).toBeVisible()

    const keyInput = within(dialog).getByLabelText(/Brave Search API Key/i) as HTMLInputElement
    expect(keyInput.type).toBe("password")
    expect(keyInput.value).toBe("")

    fireEvent.change(keyInput, { target: { value: "BSA-unit-test-token" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Save Key" }))
    await waitFor(() => expect(saveKeySpy).toHaveBeenCalledWith("BSA-unit-test-token"))

    fireEvent.click(within(dialog).getByRole("button", { name: "Clear Key" }))
    await waitFor(() => expect(clearKeySpy).toHaveBeenCalledTimes(1))
  })

  it("saves search_provider=brave in ExperienceSettings even when collapsed advanced response_bytes is 2097152", async () => {
    const initialPolicy = {
      revision: 4,
      values: {
        memory_enabled: true,
        research_enabled: true,
        search_provider: "searxng" as const,
        search_fallback_enabled: true,
        reuse_threshold: 0.66,
        sufficiency_threshold: 90,
        candidate_limit: 240,
        search_queries: 8,
        fetched_documents: 16,
        research_seconds: 120,
        request_seconds: 12,
        response_bytes: 2097152,
        freshness_days: 30,
      },
    }
    vi.mocked(api.getExperiencePolicy).mockResolvedValue(initialPolicy)
    const savePolicySpy = vi.spyOn(api, "saveExperiencePolicy").mockImplementation(async payload => ({
      revision: payload.revision + 1,
      values: payload.values,
    }))
    vi.mocked(api.learningReadiness)
      .mockResolvedValueOnce({
        ...readinessFixture,
        search_provider: "searxng",
        search_fallback_enabled: true,
        search_fallback_available: true,
        brave_api_key_configured: true,
      })
      .mockResolvedValue({
        ...readinessFixture,
        search_provider: "brave",
        search_fallback_enabled: true,
        search_fallback_available: true,
        brave_api_key_configured: true,
      })

    mount()
    expect(await screen.findByText("SearXNG · Ready")).toBeVisible()

    fireEvent.click(screen.getByRole("button", { name: "Learning Settings" }))
    const dialog = await screen.findByRole("dialog", { name: "Learning Settings" })
    const providerSelect = (await within(dialog).findByLabelText("External Search Provider")) as HTMLSelectElement
    expect(providerSelect.value).toBe("searxng")

    fireEvent.change(providerSelect, { target: { value: "brave" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Save learning settings" }))

    await waitFor(() => expect(savePolicySpy).toHaveBeenCalledTimes(1))
    expect(savePolicySpy).toHaveBeenCalledWith({
      revision: 4,
      values: expect.objectContaining({
        search_provider: "brave",
        search_fallback_enabled: true,
        response_bytes: 2097152,
      }),
    })
    expect((await within(dialog).findAllByText("Learning settings saved.")).length).toBeGreaterThanOrEqual(1)
    expect(await screen.findByText("Brave Search · Ready")).toBeVisible()
  })
})
