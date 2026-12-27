import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ChatFirstLayout } from "@/components/chat-first/layout"
import { ChatTeamLifecycle, pickDefaultArchitectModel } from "@/components/chat-team-lifecycle"
import {
  buildInitialToolDecisions,
  filterAndDedupeMissingCapabilities,
  ProposedToolsApprovalPanel,
} from "@/components/tools/proposed-tools-approval-panel"
import { api, type ArchitectCatalog, type ProposedToolCreation } from "@/lib/api"
import i18n from "@/i18n"

vi.mock("@/auth", () => ({
  useAuth: () => ({
    user: {
      id: "u-1",
      username: "fluke",
      display_name: "Fluke",
      is_admin: true,
      permissions: ["manage_trees_agents", "manage_providers_models", "manage_tools_mcp", "use_trees", "view_executions"],
    },
    logout: vi.fn(),
    can: () => true,
  }),
}))

vi.mock("@/components/settings-hub-dialog", () => ({
  SettingsHubDialog: () => null,
}))

vi.mock("@/components/chat-history-dialog", () => ({
  ChatHistoryDialog: () => null,
}))

afterEach(async () => {
  vi.restoreAllMocks()
  await i18n.changeLanguage("en")
})

describe("Item #5: Sidebar Load More pagination does not duplicate or reset chat rows", () => {
  it("appends page 2 once with unique items when Load More is clicked", async () => {
    const page1 = Array.from({ length: 3 }, (_, idx) => ({
      id: `chat-${idx + 1}`,
      tree_id: null,
      title: `Session ${idx + 1}`,
      updated_at: new Date().toISOString(),
      has_active_run: false,
      available: true,
      read_only: false,
    }))
    const page2 = [
      { ...page1[2] }, // overlap item must be deduped
      {
        id: "chat-4",
        tree_id: null,
        title: "Session 4",
        updated_at: new Date().toISOString(),
        has_active_run: false,
        available: true,
        read_only: false,
      },
      {
        id: "chat-5",
        tree_id: null,
        title: "Session 5",
        updated_at: new Date().toISOString(),
        has_active_run: false,
        available: true,
        read_only: false,
      },
    ]

    const chatHistorySpy = vi.spyOn(api, "chatHistory").mockImplementation(async (offset = 0) => {
      if (offset === 0) return { items: page1, next_offset: 50 }
      return { items: page2, next_offset: null }
    })

    const { container } = render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route element={<ChatFirstLayout />}>
            <Route path="/" element={<div>Chat body</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    const rail = container.querySelector("aside.cf-rail") as HTMLElement
    expect(rail).toBeTruthy()

    await waitFor(() => {
      expect(within(rail).getByText("Session 1")).toBeTruthy()
    })
    const loadMoreBtn = within(rail).getByRole("button", { name: /load more/i })
    fireEvent.click(loadMoreBtn)

    await waitFor(() => {
      expect(within(rail).getByText("Session 5")).toBeTruthy()
    })

    // Must have called offset=0 once and offset=50 once (never re-triggered offset=0!)
    expect(chatHistorySpy).toHaveBeenCalledTimes(2)
    expect(chatHistorySpy).toHaveBeenNthCalledWith(1, 0, "")
    expect(chatHistorySpy).toHaveBeenNthCalledWith(2, 50, "")

    // Every session title appears exactly once in the sidebar rail (no duplicate rows)
    for (const label of ["Session 1", "Session 2", "Session 3", "Session 4", "Session 5"]) {
      expect(within(rail).getAllByText(label)).toHaveLength(1)
    }
    // Load More disappears when next_offset is null
    expect(within(rail).queryByRole("button", { name: /load more/i })).toBeNull()
  })
})

describe("Item #6: Human-Friendly Tool Proposal & Gap Card (TH & EN)", () => {
  const sampleTools: ProposedToolCreation[] = [
    {
      proposal_tool_id: "create:builtin:calculator",
      action: "create_builtin",
      name: "Calculator",
      tool_type: "builtin",
      description: "Safely evaluate a deterministic arithmetic expression.",
      reason: "Required for 'calculation': No registered Tool in Tool/MCP Registry matches 'calculation'.",
      risk_level: "read_only",
      target_agent_ids: ["spec-1"],
      draft_config: { builtin_kind: "calculator" },
      requires_secret: false,
      needs_setup: false,
    },
    {
      proposal_tool_id: "install:artifact-output",
      action: "install_catalog_package",
      name: "Artifact Output",
      tool_type: "artifact",
      description: "Create and update run-scoped artifacts.",
      reason: "Required for 'file_artifact': No registered Tool in Tool/MCP Registry matches 'file_artifact'.",
      risk_level: "read_only",
      target_agent_ids: ["spec-1"],
      catalog_package_id: "artifact-output",
      draft_config: {},
      requires_secret: false,
      needs_setup: false,
    },
  ]

  it("renders natural Thai copy, hides raw JSON inside nested technical details, and filters covered gaps", async () => {
    await i18n.changeLanguage("th")
    const decisions = buildInitialToolDecisions(sampleTools)
    const { container } = render(
      <MemoryRouter>
        <ProposedToolsApprovalPanel
          proposedTools={sampleTools}
          agents={[{ id: "spec-1", name: "นักคำนวณ" }]}
          decisions={decisions}
          onDecisionChange={vi.fn()}
          missingCapabilities={[
            {
              agent_id: "spec-1",
              requested_capability: "calculation",
              kind: "tool",
              reason: "No registered Tool in Tool/MCP Registry matches 'calculation'.",
            },
            {
              agent_id: "spec-1",
              requested_capability: "file_artifact",
              kind: "tool",
              reason: "No registered Tool in Tool/MCP Registry matches 'file_artifact'.",
            },
            {
              agent_id: "spec-1",
              requested_capability: "pdf_generation",
              kind: "tool",
              reason: "No registered Tool in Tool/MCP Registry matches 'pdf_generation'.",
            },
            {
              agent_id: "spec-2",
              requested_capability: "pdf_generation",
              kind: "tool",
              reason: "No registered Tool in Tool/MCP Registry matches 'pdf_generation'.",
            },
          ]}
        />
      </MemoryRouter>,
    )

    const text = container.textContent || ""
    // Never leaks raw backend debug strings
    expect(text).not.toContain("No registered Tool in Tool/MCP Registry")
    expect(text).not.toContain("Safely evaluate a deterministic arithmetic")
    // Uses human-friendly Thai rationale
    expect(text).toContain("ช่วยให้ทีมคำนวณตัวเลขได้แม่นยำ")
    expect(text).toContain("ช่วยให้ทีมสร้างไฟล์สรุปหรือรายงานเพื่อให้คุณดาวน์โหลดได้จริง")
    // Raw JSON is tucked inside nested technical config details
    const techDetails = container.querySelectorAll("details.ptap-tech-details")
    expect(techDetails.length).toBeGreaterThanOrEqual(1)
    expect(techDetails[0].hasAttribute("open")).toBe(false)
    expect(techDetails[0].querySelector("summary")?.textContent).toContain("ดูค่าตั้งค่าเชิงเทคนิค")

    // Covered gaps ('calculation', 'file_artifact') are filtered out, duplicate 'pdf_generation' deduped to 1
    const filtered = filterAndDedupeMissingCapabilities(
      [
        { requested_capability: "calculation", kind: "tool", reason: "x" },
        { requested_capability: "file_artifact", kind: "tool", reason: "x" },
        { requested_capability: "pdf_generation", kind: "tool", reason: "x" },
        { requested_capability: "pdf_generation", kind: "tool", reason: "x" },
      ],
      sampleTools,
    )
    expect(filtered).toHaveLength(1)
    expect(filtered[0].requested_capability).toBe("pdf_generation")
    expect(text).toContain("การสร้างไฟล์ PDF")
  })
})

describe("Item #7: Consent Modal defaults to Local Ollama model when external models are not allowed", () => {
  const mixedCatalog: ArchitectCatalog = {
    models: [
      {
        id: "cloud-1",
        provider_connection_id: "conn-cerebras",
        provider_name: "Cerebras",
        provider_type: "cerebras",
        local_endpoint: undefined,
        model_id: "gpt-oss-120b",
        label: "gpt-oss-120b",
        roles: ["root", "manager", "specialist"],
        qualification_status: "qualified",
        architect_eligible: true,
        learning_eligible: true,
        tools: "supported",
        streaming: "supported",
      },
      {
        id: "local-1",
        provider_connection_id: "conn-ollama",
        provider_name: "Local Ollama",
        provider_type: "ollama",
        local_endpoint: true,
        model_id: "qwen3-fast-32k:latest",
        label: "qwen3-fast-32k:latest",
        roles: ["root", "manager", "specialist"],
        qualification_status: "qualified",
        architect_eligible: true,
        learning_eligible: true,
        tools: "unknown",
        streaming: "unsupported",
      },
      {
        id: "local-2",
        provider_connection_id: "conn-ollama",
        provider_name: "Local Ollama",
        provider_type: "ollama",
        local_endpoint: true,
        model_id: "qwen3-fast-instruct:latest",
        label: "qwen3-fast-instruct:latest",
        roles: ["root", "manager", "specialist"],
        qualification_status: "qualified",
        architect_eligible: true,
        learning_eligible: true,
        tools: "unknown",
        streaming: "unsupported",
      },
    ],
    tools: [],
    can_view_models: true,
    can_view_tools: true,
  }

  it("prefers the user's selected local model over cloud models", () => {
    expect(pickDefaultArchitectModel(mixedCatalog.models, "local-2", false)).toBe("local-2")
    expect(pickDefaultArchitectModel(mixedCatalog.models, "cloud-1", false)).toBe("local-1")
    expect(pickDefaultArchitectModel(mixedCatalog.models, undefined, false)).toBe("local-1")
    expect(pickDefaultArchitectModel(mixedCatalog.models, "cloud-1", true)).toBe("cloud-1")
  })

  it("pre-selects active local model in ChatTeamLifecycle consent form", async () => {
    vi.spyOn(api, "architectCatalog").mockResolvedValue(mixedCatalog)

    render(
      <MemoryRouter>
        <ChatTeamLifecycle
          version={1}
          canCreate
          boundTeam={false}
          privateFiles={false}
          ready
          mode="fast"
          busy={false}
          lifecycle={null}
          preferredModelId="local-1"
          authorize={vi.fn(async () => {})}
          update={vi.fn(async () => {})}
        />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole("button", { name: /create a team/i }))

    await waitFor(() => {
      const select = screen.getByLabelText(/architect model/i) as HTMLSelectElement
      expect(select.value).toBe("local-1")
    })
  })
})
