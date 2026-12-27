import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { useState } from "react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ChatFirstBridge, type ChatFirstBridgeValue } from "@/components/chat-first/context"
import { ChatRequirements } from "@/components/chat-requirements"
import { ChatTeamLifecycle } from "@/components/chat-team-lifecycle"
import {
  buildInitialToolDecisions,
  extractApprovalPayloads,
  ProposedToolsApprovalPanel,
  type ProposedToolDecision,
} from "@/components/tools/proposed-tools-approval-panel"
import { ToolForm } from "@/components/tools/tool-form"
import { ArchitectProposalReview } from "@/components/tree/architect-proposal-review"
import { ToolsPage } from "@/pages/tools"
import {
  api,
  type ArchitectCatalog,
  type ArchitectProposal,
  type ProposedToolCreation,
  type Secret,
  type TeamLifecycle,
  type ToolConnection,
} from "@/lib/api"

const existingProposed: ProposedToolCreation = {
  proposal_tool_id: "bind:tool-existing-1",
  action: "bind_existing",
  name: "Existing Inventory API",
  tool_type: "http_api",
  description: "Reads existing inventory",
  reason: "Already configured in your library",
  risk_level: "external_network",
  target_agent_ids: ["agent-spec-1"],
  existing_tool_id: "tool-existing-1",
  draft_config: {},
  requires_secret: false,
  needs_setup: false,
}

const createHttpProposed: ProposedToolCreation = {
  proposal_tool_id: "create:http_api:1",
  action: "create_http_api",
  name: "Partner Report Webhook",
  tool_type: "http_api",
  description: "POST verified summaries to partner endpoint",
  reason: "Required by brief to publish reports",
  risk_level: "write",
  target_agent_ids: ["agent-spec-1"],
  draft_config: {
    url: "https://api.partner.example.com/v1/reports",
    method: "POST",
    headers: { Authorization: "Bearer {{secret}}" },
  },
  requires_secret: true,
  secret_hint: "Partner Bearer token",
  needs_setup: true,
  source_url: "https://api.partner.example.com/docs",
}

const createBuiltinProposed: ProposedToolCreation = {
  proposal_tool_id: "create:builtin:calculator",
  action: "create_builtin",
  name: "Calculator",
  tool_type: "builtin",
  description: "Deterministic math evaluator",
  reason: "Required for revenue calculations",
  risk_level: "read_only",
  target_agent_ids: ["agent-spec-1"],
  draft_config: { builtin_kind: "calculator" },
  requires_secret: false,
  needs_setup: false,
}

const sampleSecret: Secret = {
  id: "sec-1",
  name: "Existing Partner Token",
  secret_type: "api_key",
  masked_value: "••••••••",
  created_at: "2026-12-27T00:00:00Z",
  updated_at: "2026-12-27T00:00:00Z",
}

afterEach(() => {
  vi.restoreAllMocks()
})

function Wrapper({ children, openSettings = vi.fn() }: { children: React.ReactNode; openSettings?: (tab?: string) => void }) {
  const noop = () => {}
  const value: ChatFirstBridgeValue = {
    hasTopBarHost: false,
    modelControl: null,
    setModelControl: noop,
    chatMenuControl: null,
    setChatMenuControl: noop,
    historyVersion: 0,
    bumpHistory: noop,
    topBarAction: null,
    setTopBarAction: noop,
    openSettings: openSettings as ChatFirstBridgeValue["openSettings"],
  }
  return (
    <MemoryRouter>
      <ChatFirstBridge.Provider value={value}>
        {children}
      </ChatFirstBridge.Provider>
    </MemoryRouter>
  )
}

function StatefulPanel({
  proposedTools,
  onExtract,
}: {
  proposedTools: ProposedToolCreation[]
  onExtract?: (payload: ReturnType<typeof extractApprovalPayloads>) => void
}) {
  const [decisions, setDecisions] = useState<Record<string, ProposedToolDecision>>(() =>
    buildInitialToolDecisions(proposedTools),
  )
  return (
    <>
      <ProposedToolsApprovalPanel
        proposedTools={proposedTools}
        agents={[{ id: "agent-spec-1", name: "Data Specialist", role: "specialist" }]}
        decisions={decisions}
        onDecisionChange={(id, patch) => {
          setDecisions(prev => {
            const next = { ...prev, [id]: { ...(prev[id] ?? { enabled: true, secret_id: null }), ...patch } }
            onExtract?.(extractApprovalPayloads(proposedTools, next))
            return next
          })
        }}
        provisioningSummary={{
          resolved_bindings: { "agent-spec-1": ["tool-1"] },
          created_tool_ids: ["tool-1"],
          reused_tool_ids: ["tool-existing-1"],
          needs_setup_tool_ids: ["tool-2"],
          failed_items: [],
          warnings: ["Saved Partner Report Webhook as not_configured."],
        }}
      />
    </>
  )
}

describe("Phase 2 Auto-Create & Bind Tool UI", () => {
  it("ProposedToolsApprovalPanel groups existing vs new, shows risk badges, previews config, and creates inline secret", async () => {
    vi.spyOn(api, "listSecrets").mockResolvedValue([sampleSecret])
    const createSecretSpy = vi.spyOn(api, "createSecret").mockResolvedValue({
      ...sampleSecret,
      id: "sec-inline-99",
      name: "Inline Partner Key",
    })
    const openSettings = vi.fn()
    const latest: { value: ReturnType<typeof extractApprovalPayloads> | null } = { value: null }

    render(
      <Wrapper openSettings={openSettings}>
        <StatefulPanel
          proposedTools={[existingProposed, createHttpProposed, createBuiltinProposed]}
          onExtract={payload => { latest.value = payload }}
        />
      </Wrapper>,
    )

    expect(await screen.findByText("Existing Inventory API")).toBeInTheDocument()
    expect(screen.getByText("Partner Report Webhook")).toBeInTheDocument()
    expect(screen.getByText("Calculator")).toBeInTheDocument()
    expect(screen.getAllByText(/Data Specialist/).length).toBeGreaterThanOrEqual(3)

    // Shows deferred setup hint before secret selected
    expect(screen.getByText(/Not Configured|รอตั้งค่า/i)).toBeInTheDocument()

    // Expand config preview shows URL & method
    expect(screen.getByText(/https:\/\/api\.partner\.example\.com\/v1\/reports/)).toBeInTheDocument()

    // Inline secret creation auto-selects new secret without leaking plaintext
    fireEvent.click(screen.getByRole("button", { name: /Create Secret|สร้าง Secret ใหม่/i }))
    const nameInput = screen.getByLabelText(/Secret name|ชื่อ Secret/i)
    const valInput = screen.getByLabelText(/Secret value|ค่า Secret/i)
    fireEvent.change(nameInput, { target: { value: "Inline Partner Key" } })
    fireEvent.change(valInput, { target: { value: "dummy-inline-token-xyz" } })
    fireEvent.click(screen.getByRole("button", { name: /Save & select|บันทึกและเลือกใช้/i }))

    await waitFor(() => {
      expect(createSecretSpy).toHaveBeenCalledWith({
        name: "Inline Partner Key",
        secret_type: "api_key",
        value: "dummy-inline-token-xyz",
      })
    })
    await waitFor(() => {
      expect(latest.value?.approved_tool_creations.find(i => i.proposal_tool_id === "create:http_api:1")?.secret_id).toBe("sec-inline-99")
    })
    expect(document.body.textContent).not.toContain("dummy-inline-token-xyz")

    // Unchecking Calculator removes it from approved_tool_creations
    const calcCheckbox = screen.getByRole("checkbox", { name: /Calculator/i })
    fireEvent.click(calcCheckbox)
    expect(latest.value?.approved_tool_creations.some(i => i.proposal_tool_id === "create:builtin:calculator")).toBe(false)

    // Summary openToolsSettings button triggers Settings modal
    fireEvent.click(screen.getByRole("button", { name: /Open Tools & MCP|เปิดเมนูเครื่องมือและ MCP/i }))
    expect(openSettings).toHaveBeenCalledWith("tools")
  })

  it("ChatRequirements renders specification.capabilities and specification.tools chips", () => {
    render(
      <Wrapper>
        <ChatRequirements
          busy={false}
          submit={vi.fn()}
          state={{
            state: "REQUIREMENTS_READY",
            requirements: {
              version: 1,
              status: "ready",
              reason: "multiple_capabilities",
              specification: {
                objective: "Analyze retail CSV and send webhook",
                deliverables: ["Summary report"],
                constraints: null,
                capabilities: ["analyze-sales", "detect-anomalies"],
                output_format: "markdown",
                language: "th",
                tools: ["calculator", "partner-webhook"],
                verification: [],
                preferences: [],
                missing_information: [],
                unresolved_assumptions: [],
                conflicts: [],
              },
            },
          }}
        />
      </Wrapper>,
    )
    expect(screen.getByText("analyze-sales")).toBeInTheDocument()
    expect(screen.getByText("detect-anomalies")).toBeInTheDocument()
    expect(screen.getByText("calculator")).toBeInTheDocument()
    expect(screen.getByText("partner-webhook")).toBeInTheDocument()
  })

  it("ChatTeamLifecycle shows proposed_tools on AWAITING_APPROVAL, sends approval payloads, and unlocks all tool types in authorization form", async () => {
    vi.spyOn(api, "listSecrets").mockResolvedValue([sampleSecret])
    const updateSpy = vi.fn().mockResolvedValue(undefined)
    const lifecycle: TeamLifecycle = {
      id: "lc-1",
      requirement_version: 1,
      state: "AWAITING_APPROVAL",
      phase: "AWAITING_APPROVAL",
      architect_job_id: "job-1",
      architect_stage: "team_assembly",
      team_id: "prop-1",
      team_version_id: null,
      run_id: null,
      knowledge_status: "NOT_REQUIRED",
      gate_reason: null,
      preview: {
        id: "prop-1",
        name: "Analytics Team",
        agents: [
          {
            id: "agent-spec-1",
            name: "Data Specialist",
            role: "specialist",
            model: "qwen",
            tools: [{ tool_id: "tool-existing-1", name: "Existing Inventory API" }],
          },
        ],
        proposed_tools: [existingProposed, createBuiltinProposed],
        missing_capabilities: [],
      },
      error_code: null,
      missing_requirements: [],
      can_retry: false,
      can_continue_research: false,
      cancel_requested: false,
    }

    render(
      <Wrapper>
        <ChatTeamLifecycle
          version={1}
          canCreate
          boundTeam={false}
          privateFiles={false}
          ready
          mode="fast"
          busy={false}
          lifecycle={lifecycle}
          authorize={vi.fn()}
          update={updateSpy}
        />
      </Wrapper>,
    )

    expect(screen.getByText("Calculator")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /^Approve and bind$|^อนุมัติและผูกทีม$/i }))

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("approve", {
        proposal_id: "prop-1",
        execute: false,
        approved_tool_creations: [
          { proposal_tool_id: "bind:tool-existing-1", enabled: true },
          { proposal_tool_id: "create:builtin:calculator", secret_id: null, enabled: true },
        ],
        approved_tool_bindings: ["tool-existing-1"],
      })
    })
  })

  it("ChatTeamLifecycle authorization form displays http_api, mcp, artifact, and builtin tools", async () => {
    const mockCatalog: ArchitectCatalog = {
      can_view_models: true,
      can_view_tools: true,
      models: [
        {
          id: "m1",
          provider_connection_id: "p1",
          provider_name: "Local",
          provider_type: "ollama",
          model_id: "qwen",
          label: "Qwen Local",
          qualification_status: "qualified",
          roles: ["root", "manager", "specialist"],
          architect_eligible: true,
          tools: "supported",
          streaming: "supported",
        },
      ],
      tools: [
        { id: "t-http", name: "Sales HTTP API", type: "http_api", capabilities: ["http_api"] },
        { id: "t-mcp", name: "Workspace MCP", type: "mcp", capabilities: ["mcp", "read_file"] },
        { id: "t-art", name: "Artifact Output", type: "artifact", capabilities: ["artifact"] },
        { id: "t-bi", name: "Calculator Builtin", type: "builtin", capabilities: ["builtin", "calculator"] },
      ],
    }
    vi.spyOn(api, "architectCatalog").mockResolvedValue(mockCatalog)

    render(
      <Wrapper>
        <ChatTeamLifecycle
          version={1}
          canCreate
          boundTeam={false}
          privateFiles={false}
          ready
          mode="fast"
          busy={false}
          lifecycle={null}
          authorize={vi.fn()}
          update={vi.fn()}
        />
      </Wrapper>,
    )

    fireEvent.click(screen.getByRole("button", { name: /Create a team|Create Team|สร้างทีม/i }))
    expect(await screen.findByText("Sales HTTP API")).toBeInTheDocument()
    expect(screen.getByText("Workspace MCP")).toBeInTheDocument()
    expect(screen.getByText("Artifact Output")).toBeInTheDocument()
    expect(screen.getByText("Calculator Builtin")).toBeInTheDocument()
  })

  it("ArchitectProposalReview renders ProposedToolsApprovalPanel and forwards tool creation decisions", async () => {
    vi.spyOn(api, "listSecrets").mockResolvedValue([sampleSecret])
    const onDecisionChange = vi.fn()
    const proposal: ArchitectProposal = {
      id: "prop-standalone-1",
      requirements: "Build a team with a calculator",
      objectives: ["Calculate totals"],
      assumptions: [],
      clarifications: [],
      draft: {
        name: "Standalone Team",
        description: "Team with auto-created tool",
        template: "custom",
        trigger: null,
        output: null,
        agents: [
          {
            id: "a-root",
            agent_type: "root",
            parent_agent_id: null,
            name: "Root",
            description: "Lead",
            system_instruction: "Lead team",
            capabilities: ["coordination"],
            provider_connection_id: "p1",
            model_id: "qwen",
            settings: null,
          },
          {
            id: "a-mgr",
            agent_type: "manager",
            parent_agent_id: "a-root",
            name: "Manager",
            description: "Review",
            system_instruction: "Review output",
            capabilities: ["review"],
            provider_connection_id: "p1",
            model_id: "qwen",
            settings: null,
          },
          {
            id: "agent-spec-1",
            agent_type: "specialist",
            parent_agent_id: "a-mgr",
            name: "Data Specialist",
            description: "Analyze",
            system_instruction: "Run calculations",
            capabilities: ["calculate"],
            provider_connection_id: "p1",
            model_id: "qwen",
            settings: null,
          },
        ],
        tool_assignments: [],
      },
      validation: { valid: true, errors: [], validated_at: "2026-12-27T00:00:00Z" },
      agents: [
        { agent_id: "a-root", responsibilities: ["Lead"], review: "Check", model_requirement: "Root", model: null, requires_tools: false, requires_streaming: false, tools: [] },
        { agent_id: "a-mgr", responsibilities: ["Review"], review: "Check", model_requirement: "Manager", model: null, requires_tools: false, requires_streaming: false, tools: [] },
        { agent_id: "agent-spec-1", responsibilities: ["Calc"], review: "Check", model_requirement: "Spec", model: null, requires_tools: true, requires_streaming: false, tools: [] },
      ],
      execution: { max_manager_revisions: 1, max_final_revisions: 1, constraints: [] },
      provenance: {
        schema_version: 1,
        provider_connection_id: "p1",
        provider_type: "ollama",
        model_id: "qwen",
        generated_at: "2026-12-27T00:00:00Z",
        attempts: 1,
        format: "native_json",
      },
      proposed_tools: [createBuiltinProposed],
    }

    render(
      <Wrapper>
        <ArchitectProposalReview
          proposal={proposal}
          approvals={[]}
          name="Standalone Team"
          busy={false}
          toolCreationDecisions={{ "create:builtin:calculator": { enabled: true, secret_id: null } }}
          onToolCreationDecisionChange={onDecisionChange}
          onNameChange={vi.fn()}
          onToolChange={vi.fn()}
          onSave={vi.fn()}
          onRegenerate={vi.fn()}
        />
      </Wrapper>,
    )

    expect(screen.getByText("Calculator")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("checkbox", { name: /Calculator/i }))
    expect(onDecisionChange).toHaveBeenCalledWith("create:builtin:calculator", { enabled: false })
  })

  it("ToolsPage filters http_api correctly and shows Auto-Created + Risk Level badges", async () => {
    const httpTool: ToolConnection = {
      id: "tool-http-1",
      name: "Auto Webhook API",
      tool_type: "http_api",
      description: "Created by architect",
      enabled: true,
      secret_id: null,
      transport_type: null,
      status: "connected",
      configuration: { url: "https://api.example.com/hook", method: "POST", auto_created: true },
      discovered_tools: [],
      assigned_agents_count: 1,
      last_checked_at: "2026-12-27T00:00:00Z",
      last_error: null,
      created_at: "2026-12-27T00:00:00Z",
      updated_at: "2026-12-27T00:00:00Z",
      risk_level: "write",
      auto_created: true,
      created_by_architect_job_id: "job-99",
    }
    const builtinTool: ToolConnection = {
      id: "tool-bi-1",
      name: "Built-in Calc",
      tool_type: "builtin",
      description: "Math",
      enabled: true,
      secret_id: null,
      transport_type: null,
      status: "connected",
      configuration: { builtin_kind: "calculator" },
      discovered_tools: [],
      assigned_agents_count: 0,
      last_checked_at: "2026-12-27T00:00:00Z",
      last_error: null,
      created_at: "2026-12-27T00:00:00Z",
      updated_at: "2026-12-27T00:00:00Z",
      risk_level: "read_only",
      auto_created: false,
    }
    vi.spyOn(api, "listTools").mockResolvedValue([httpTool, builtinTool])
    vi.spyOn(api, "listSecrets").mockResolvedValue([])
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    vi.spyOn(api, "listToolCatalog").mockResolvedValue([])

    render(
      <Wrapper>
        <ToolsPage />
      </Wrapper>,
    )

    fireEvent.click(await screen.findByRole("button", { name: /My Tools|เครื่องมือของฉัน/i }))
    expect(await screen.findByText("Auto Webhook API")).toBeInTheDocument()
    expect(screen.getByText("Built-in Calc")).toBeInTheDocument()
    expect(screen.getByText(/Auto-Created|AI สร้างอัตโนมัติ/i)).toBeInTheDocument()

    // Select http_api filter — must keep Auto Webhook API and hide Built-in Calc!
    const typeSelect = screen.getByLabelText(/^Type$|^ประเภท$/i)
    fireEvent.change(typeSelect, { target: { value: "http_api" } })
    expect(screen.getByText("Auto Webhook API")).toBeInTheDocument()
    expect(screen.queryByText("Built-in Calc")).not.toBeInTheDocument()
  })

  it("ToolForm edits a builtin tool without falling through to MCP configuration", async () => {
    const builtinTool: ToolConnection = {
      id: "tool-bi-edit",
      name: "My Calculator",
      tool_type: "builtin",
      description: "Pure math",
      enabled: true,
      secret_id: null,
      transport_type: null,
      status: "connected",
      configuration: { builtin_kind: "calculator" },
      discovered_tools: [],
      assigned_agents_count: 0,
      last_checked_at: null,
      last_error: null,
      created_at: "2026-12-27T00:00:00Z",
      updated_at: "2026-12-27T00:00:00Z",
      risk_level: "read_only",
    }
    vi.spyOn(api, "getToolAssignments").mockResolvedValue({ assignments: [] })
    const updateSpy = vi.spyOn(api, "updateTool").mockResolvedValue(builtinTool)

    render(
      <Wrapper>
        <ToolForm
          open
          onOpenChange={vi.fn()}
          tool={builtinTool}
          secrets={[]}
          specialists={[]}
          onComplete={vi.fn()}
        />
      </Wrapper>,
    )

    // Step 0 -> Step 1
    fireEvent.click(screen.getByRole("button", { name: /Next|ถัดไป/i }))
    const kindSelect = await screen.findByLabelText(/Built-in function|ฟังก์ชันในตัว/i)
    expect((kindSelect as HTMLSelectElement).value).toBe("calculator")
    // Must NOT show MCP transport or command fields
    expect(screen.queryByText(/Streamable HTTP/i)).not.toBeInTheDocument()

    // Change kind to data_formatter and advance Step 1 -> Step 2 (persists)
    fireEvent.change(kindSelect, { target: { value: "data_formatter" } })
    fireEvent.click(screen.getByRole("button", { name: /Next|ถัดไป/i }))

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("tool-bi-edit", expect.objectContaining({
        tool_type: "builtin",
        secret_id: null,
        transport_type: null,
        configuration: { builtin_kind: "data_formatter" },
      }))
    })
  })
})
