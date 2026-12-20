import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { ArchitectJobWorkspace } from "@/components/tree/architect-job-workspace"
import { ArchitectProposalReview } from "@/components/tree/architect-proposal-review"
import { RksaEvidence } from "@/components/tree/rksa-evidence"
import { TreeWizard } from "@/components/tree/tree-wizard"
import type { ArchitectJob, ArchitectProposal, KnowledgeAudit, TreeDetail, TreeValidation } from "@/lib/api"
import { api } from "@/lib/api"

vi.mock("@/auth", () => ({
  useIsAdmin: () => true,
  usePermission: () => () => true,
  useAuth: () => ({ user: { id: "u1", username: "admin", role: "admin" } }),
}))

const architectDraftTree: TreeDetail = {
  id: "tree-arch-1",
  name: "Enterprise Network Assurance Team",
  description: "300-350 user campus network architecture and security team",
  status: "draft",
  template: "custom",
  version_number: 1,
  managers_count: 1,
  specialists_count: 1,
  root: null,
  provider_usage: [],
  trigger_type: "manual_form",
  output_type: "text",
  current_version_id: "ver-1",
  created_at: "2026-12-09T01:00:00Z",
  updated_at: "2026-12-09T01:05:00Z",
  version: {
    id: "ver-1",
    tree_id: "tree-arch-1",
    version_number: 1,
    status: "draft",
    created_at: "2026-12-09T01:00:00Z",
    updated_at: "2026-12-09T01:05:00Z",
    architect_provenance: {
      proposal_id: "prop-1",
      model_id: "m-cerebras",
    },
    agents: [
      {
        id: "root-1",
        name: "Network Chief Architect",
        agent_type: "root",
        role_title: "Root Network Architect",
        description: "Leads enterprise network design review",
        system_prompt: "You are the Root Network Architect.",
        provider_id: "prov-1",
        model_id: "m-cerebras",
        parent_agent_id: null,
        capabilities: ["architecture_review"],
        max_steps: 6,
      } as never,
      {
        id: "mgr-1",
        name: "Infrastructure Manager",
        agent_type: "manager",
        role_title: "Network Infrastructure Manager",
        description: "Coordinates VLAN, IP, and Firewall specialists",
        system_prompt: "You coordinate network specialists.",
        provider_id: "prov-1",
        model_id: "m-cerebras",
        parent_agent_id: "root-1",
        capabilities: ["network_coordination"],
        max_steps: 6,
      } as never,
      {
        id: "spec-1",
        name: "VLAN & Routing Specialist",
        agent_type: "specialist",
        role_title: "VLAN & Routing Engineer",
        description: "Designs VLAN segmentation and L3 routing",
        system_prompt: "You design VLANs, IP addressing, DHCP, DNS.",
        provider_id: "prov-1",
        model_id: "m-cerebras",
        parent_agent_id: "mgr-1",
        capabilities: ["vlan_design", "routing"],
        max_steps: 6,
      } as never,
    ],
    tool_assignments: [],
    trigger: { trigger_type: "manual_form", config: {} },
    output: { output_type: "text", delivery_type: "show_in_web", config: {} },
  },
}

const validResult: TreeValidation = { valid: true, errors: [], validated_at: "2026-12-09T01:05:00Z" }

describe("Phase 6.3.1 Consolidated Master UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it("TreeWizard detects Architect Draft and approves directly without dead-end 409", async () => {
    vi.spyOn(api, "listProviders").mockResolvedValue([
      {
        id: "prov-1",
        name: "Cerebras Cloud",
        provider_type: "cerebras",
        status: "healthy",
        enabled: true,
        models: [{ id: "m-cerebras", model_name: "qwen-3.8-27b", label: "Qwen 3.8 27B", status: "available", enabled: true }],
      } as never,
    ])
    vi.spyOn(api, "listTools").mockResolvedValue([])
    vi.spyOn(api, "getTree").mockResolvedValue(architectDraftTree)
    const saveDraftSpy = vi.spyOn(api, "saveTreeDraft").mockResolvedValue(architectDraftTree)
    const approveSpy = vi.spyOn(api, "approveArchitectDraft").mockResolvedValue(validResult)
    const validateSpy = vi.spyOn(api, "validateTree").mockResolvedValue(validResult)

    render(
      <MemoryRouter initialEntries={["/trees/tree-arch-1/edit"]}>
        <Routes>
          <Route path="/trees/:treeId/edit" element={<TreeWizard />} />
          <Route path="/trees/:treeId" element={<div>Tree Ready Detail</div>} />
        </Routes>
      </MemoryRouter>,
    )

    // Wait for tree to finish loading into wizard
    await waitFor(() => {
      expect(screen.getByDisplayValue("Enterprise Network Assurance Team")).toBeInTheDocument()
    })

    // Jump to Review & Validate step
    const reviewStepBtn = await screen.findByRole("button", { name: /Review/i })
    fireEvent.click(reviewStepBtn)

    expect(await screen.findByText(/I have reviewed the current version's team hierarchy/i)).toBeInTheDocument()
    const approveBtn = screen.getByRole("button", { name: /Approve & Mark Ready/i })
    expect(approveBtn).toBeDisabled()

    // Confirm review checkbox enables Approve & Mark Ready
    const checkbox = screen.getByRole("checkbox")
    fireEvent.click(checkbox)
    expect(approveBtn).not.toBeDisabled()

    fireEvent.click(approveBtn)
    await waitFor(() => {
      expect(saveDraftSpy).toHaveBeenCalledTimes(1)
      expect(approveSpy).toHaveBeenCalledTimes(1)
      expect(validateSpy).not.toHaveBeenCalled()
    })
  })

  it("ArchitectJobWorkspace rejects placeholder override reasons and displays rich failure diagnostics", () => {
    const onOverrideGate = vi.fn()
    const blockedJob: ArchitectJob = {
      id: "job-blocked-1",
      state: "blocked",
      provider: "Cerebras Cloud",
      model: "qwen-3.8-27b",
      created_at: "2026-12-09T01:00:00Z",
      deadline: "2026-12-09T01:10:00Z",
      attempt: 1,
      result: null,
      error: null,
      finished_at: "2026-12-09T01:00:25Z",
      history: [],
      knowledge_sufficiency: "BLOCKED",
      sufficiency_detail_status: "BLOCKED",
      missing_requirements: [{ requirement_id: "req-vlan", priority: "critical", description: "VLAN segmentation policy" }],
      critical_missing_ids: ["req-vlan"],
    }

    const { rerender } = render(
      <MemoryRouter>
        <ArchitectJobWorkspace
          job={blockedJob}
          clock={Date.parse("2026-12-09T01:00:30Z")}
          error=""
          onEdit={vi.fn()}
          onCancel={vi.fn()}
          onRefresh={vi.fn()}
          onOverrideGate={onOverrideGate}
        >
          <div />
        </ArchitectJobWorkspace>
      </MemoryRouter>,
    )

    const confirmBox = screen.getByRole("checkbox")
    fireEvent.click(confirmBox)
    const reasonInput = screen.getByLabelText(/Override reason/i)
    const submitBtn = screen.getByRole("button", { name: /Proceed With Unresolved Gaps/i })

    // Meaningless placeholder like "sssss" must remain blocked
    fireEvent.change(reasonInput, { target: { value: "sssss" } })
    expect(submitBtn).toBeDisabled()

    fireEvent.change(reasonInput, { target: { value: "1234567890" } })
    expect(submitBtn).toBeDisabled()

    // Genuine architectural justification enables override
    fireEvent.change(reasonInput, {
      target: { value: "Proceeding with internal VLAN baseline documented in offline network runbook" },
    })
    expect(submitBtn).not.toBeDisabled()
    fireEvent.click(submitBtn)
    expect(onOverrideGate).toHaveBeenCalledWith(
      "Proceeding with internal VLAN baseline documented in offline network runbook",
    )

    // Rerender failed job with structured PART 11.6 diagnostics
    const onRetryStage = vi.fn()
    const failedJob: ArchitectJob = {
      id: "job-failed-1",
      state: "failed",
      provider: "Cerebras Cloud",
      model: "qwen-3.8-27b",
      created_at: "2026-12-09T01:00:00Z",
      deadline: "2026-12-09T01:10:00Z",
      attempt: 1,
      result: null,
      error: "EMPTY_RESPONSE",
      finished_at: "2026-12-09T01:00:15Z",
      history: [],
      failed_stage: "team_blueprint",
      can_resume: true,
      failure: {
        code: "EMPTY_RESPONSE",
        message: "Cerebras returned reasoning tokens without final content.",
        provider: "Cerebras Cloud",
        model: "qwen-3.8-27b",
        stage: "team_blueprint",
        http_status: 200,
        finish_reason: "length",
        reasoning_tokens: 1024,
        remediation: "Retry stage or disable reasoning on structured JSON.",
      },
    }

    rerender(
      <MemoryRouter>
        <ArchitectJobWorkspace
          job={failedJob}
          clock={Date.parse("2026-12-09T01:00:20Z")}
          error="EMPTY_RESPONSE"
          onEdit={vi.fn()}
          onCancel={vi.fn()}
          onRefresh={vi.fn()}
          onRetryStage={onRetryStage}
        >
          <div />
        </ArchitectJobWorkspace>
      </MemoryRouter>,
    )

    expect(screen.getAllByText(/EMPTY_RESPONSE/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/1,024/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /Retry Failed Stage/i }))
    expect(onRetryStage).toHaveBeenCalledWith("team_blueprint")
  })

  it("RksaEvidence separates Requirements and Evaluated Evidence tabs and deduplicates experiences", () => {
    const audit: KnowledgeAudit = {
      audit_id: "audit-1",
      sufficiency_status: "READY_WITH_GAPS",
      sufficiency_detail_status: "INSUFFICIENT",
      evidence_summary: { retrieved: 2, eligible: 1, accepted: 1, rejected: 1, pending: 0 },
      specification: {
        domains: ["network"],
        requirements: [
          {
            id: "req-vlan",
            category: "DOMAIN_KNOWLEDGE",
            description: "VLAN segmentation for 300-350 users",
            domain: "network",
            topic: "vlan_architecture",
            priority: "critical",
            criteria: [{ id: "c1", kind: "concept" }],
          },
        ],
        non_domain_requirements: [
          {
            id: "req-team",
            category: "TEAM_STRUCTURE",
            description: "Team must have Root, Manager, and Specialists",
            domain: "network",
            topic: "team_structure",
            priority: "required",
          },
        ],
      },
      evidence: [],
      mappings: [],
      decision: {
        sufficient: false,
        coverage: 72.5,
        threshold: 90,
        critical_met: 1,
        critical_total: 1,
        contradiction_gate: true,
        requirements: [{ requirement_id: "req-vlan", score: 0.725, supported: ["c1"], unsupported: [], contradictions: [] }],
      },
      iterations: [],
      termination: "sufficient_or_exhausted",
      retained_ids: ["kn-1"],
      knowledge_package: {
        non_domain_requirements: [
          {
            id: "req-team",
            category: "TEAM_STRUCTURE",
            description: "Team must have Root, Manager, and Specialists",
            domain: "network",
            topic: "team_structure",
            priority: "required",
          },
        ],
        evidence_evaluation: [
          {
            evidence_id: "experience:case-1:part-a",
            source_id: "case-1",
            kind: "experience",
            title: "Campus Network Reference",
            domain: "network",
            requirement_id: "req-vlan",
            status: "accepted",
            evaluation_label: "ACCEPTED",
            scores: { relevance: 0.9, reliability: 0.85, coverage: 0.88, recency: 0.9, corroboration: 0.8 },
            freshness: 0.9,
            confidence: 0.88,
            reasons: ["domain_matched", "vlan_supported"],
          },
          {
            evidence_id: "experience:case-1:part-b",
            source_id: "case-1",
            kind: "experience",
            title: "Campus Network Reference",
            domain: "network",
            requirement_id: "req-vlan",
            status: "accepted",
            evaluation_label: "ACCEPTED",
            scores: { relevance: 0.9, reliability: 0.85, coverage: 0.88, recency: 0.9, corroboration: 0.8 },
            freshness: 0.9,
            confidence: 0.88,
            reasons: ["domain_matched"],
          },
        ],
      },
    }

    render(
      <MemoryRouter>
        <RksaEvidence audit={audit} />
      </MemoryRouter>,
    )

    expect(screen.getByText(/VLAN segmentation for 300-350 users/)).toBeInTheDocument()
    expect(screen.getByText(/Non-Domain Requirements \(1/i)).toBeInTheDocument()

    // Switch to Evaluated Evidence tab and confirm deduplication of case-1
    fireEvent.click(screen.getByRole("button", { name: /Evaluated Evidence/i }))
    expect(screen.getAllByText(/Campus Network Reference/)).toHaveLength(1)
    expect(screen.getByText(/Relevance: 90%/)).toBeInTheDocument()
  })

  it("ArchitectProposalReview renders the tabbed result with agent details, diagnostics, and save actions", () => {
    const onSave = vi.fn()
    const proposal: ArchitectProposal = {
      id: "prop-1",
      requirements: "Enterprise network architecture team with Root, Manager, and Specialist.",
      objectives: ["Design VLAN and IP subnet plan for 300-350 users"],
      assumptions: ["Campus has redundant core switches"],
      clarifications: [],
      draft_status: "validated",
      knowledge_sufficiency: "READY",
      provenance: {
        schema_version: 1,
        provider_connection_id: "prov-1",
        provider_type: "cerebras",
        model_id: "qwen-3.8-27b",
        generated_at: "2026-12-09T01:00:00Z",
        attempts: 1,
        format: "native_json",
      },
      execution: {
        max_manager_revisions: 2,
        max_final_revisions: 2,
        constraints: ["No overlapping VLAN CIDRs"],
      },
      draft: {
        name: "Enterprise Network Assurance Team",
        description: "Network design & security assurance",
        template: "custom",
        agents: architectDraftTree.version.agents,
        tool_assignments: [],
        trigger: architectDraftTree.version.trigger,
        output: architectDraftTree.version.output,
      },
      agents: [
        {
          agent_id: "root-1",
          responsibilities: ["Approve final network topology and security boundaries"],
          review: "Reviews all manager outputs",
          model_requirement: "Reasoning model",
          model: null,
          requires_tools: false,
          requires_streaming: false,
          tools: [],
        },
        {
          agent_id: "mgr-1",
          responsibilities: ["Coordinate VLAN, IP, DHCP, DNS, and Firewall specialists"],
          review: "Cross-checks subnet overlap and ACL rules",
          model_requirement: "Balanced model",
          model: null,
          requires_tools: false,
          requires_streaming: false,
          tools: [],
        },
        {
          agent_id: "spec-1",
          responsibilities: ["Produce VLAN matrix, CIDR table, DHCP/DNS design"],
          review: "Self-checks subnet masks",
          model_requirement: "Specialist model",
          model: null,
          requires_tools: false,
          requires_streaming: false,
          tools: [],
        },
      ],
      validation: validResult,
      backend_confirmed: true,
      resource_assignments: {
        "spec-1": {
          agent_id: "spec-1",
          agent_name: "VLAN & Routing Specialist",
          role: "specialist",
          skills_assigned: [{ id: "skill:vlan-design", name: "VLAN & Subnet Design", reason: "Matches VLAN & CIDR duties" }],
          tools_required: false,
          tools_assigned: [],
          tool_decision_reason: "Pure architecture specification; no live external tool required.",
          missing_capabilities: [],
        },
      },
      dependency_dag: {
        has_cycle: false,
        parallel_groups: [["T1"], ["T2"]],
        nodes: [
          { task_id: "T1", owner_agent_id: "spec-1", reviewer_agent_id: "mgr-1", description: "VLAN & CIDR Plan", depends_on: [] },
          { task_id: "T2", owner_agent_id: "root-1", reviewer_agent_id: null, description: "Final Architecture Review", depends_on: ["T1"] },
        ],
      },
      pipeline_trace: [
        {
          job_id: "job-1",
          stage_id: "capability_assignment",
          status: "completed",
          retry_count: 0,
          retry_history: [],
          items_processed: 3,
          summary: "Assigned 1 real skill and verified 0 external tools required.",
        },
      ],
    }

    render(
      <MemoryRouter>
        <ArchitectProposalReview
          proposal={proposal}
          approvals={[]}
          name="Enterprise Network Assurance Team"
          busy={false}
          validation={validResult}
          onNameChange={vi.fn()}
          onToolChange={vi.fn()}
          onSave={onSave}
          onRegenerate={vi.fn()}
        />
      </MemoryRouter>,
    )

    // Part 7/10 — Result Page has 3 tabs and NO duplicate 10-step timeline on the default Team Overview
    expect(screen.getByRole("tab", { name: /Team Overview/i })).toHaveAttribute("aria-selected", "true")
    expect(screen.getByRole("tab", { name: /Research & Knowledge/i })).toBeInTheDocument()
    expect(screen.queryByText(/1\. Requirement Analysis/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/10\. Draft Review/i)).not.toBeInTheDocument()
    // Advanced Details is lazy: stage trace not rendered until the tab is opened
    expect(screen.queryByText(/Assigned 1 real skill/i)).not.toBeInTheDocument()

    // Inspect specialist node to verify Skills, Tools decision, and DAG task
    fireEvent.click(within(screen.getByRole("region", { name: /Team hierarchy/i })).getByRole("button", { name: /VLAN & Routing Specialist/i }))
    expect(screen.getByText(/VLAN & Subnet Design/)).toBeInTheDocument()
    expect(screen.getByText(/VLAN & CIDR Plan/)).toBeInTheDocument()

    // Save Draft & Save & Mark Ready (Ready only shown because backend validation is valid)
    fireEvent.click(screen.getByRole("button", { name: /^Save Draft$/i }))
    expect(onSave).toHaveBeenCalledWith("draft")

    fireEvent.click(screen.getByRole("button", { name: /Save & Mark Ready/i }))
    expect(onSave).toHaveBeenCalledWith("ready")

    // Advanced Details → Generation Diagnostics exposes the real backend stage trace
    fireEvent.click(screen.getByRole("tab", { name: /Advanced Details/i }))
    fireEvent.click(screen.getByRole("tab", { name: /Generation Diagnostics/i }))
    expect(screen.getAllByText(/Assigned 1 real skill/i).length).toBeGreaterThanOrEqual(1)
  })

  it("ArchitectJobWorkspace BLOCKED panel displays reconciled evidence counts, critical_reason, search trace, and triggers Continue Research", () => {
    const onContinueResearch = vi.fn()
    const blockedJob: ArchitectJob = {
      id: "job-sec7-blocked",
      state: "blocked",
      provider: "cerebras",
      model: "qwen-3.8-27b",
      created_at: "2026-12-09T08:00:00Z",
      deadline: "2026-12-09T08:10:00Z",
      attempt: 1,
      history: [],
      result: null,
      error: "Knowledge Sufficiency is BLOCKED",
      can_resume: true,
      can_override_gate: true,
      can_continue_research: true,
      knowledge_sufficiency: "BLOCKED",
      sufficiency_detail_status: "BLOCKED",
      missing_requirements: [
        {
          requirement_id: "req-sec-1",
          category: "DOMAIN_KNOWLEDGE",
          domain: "network",
          topic: "network_security",
          priority: "critical",
          description: "Design enterprise firewall and ACL policy boundaries",
          critical_reason: "Mandatory specialized design facet 'network_security' requires verified evidence before team design.",
        },
      ],
      critical_missing_ids: ["req-sec-1"],
      learning_gate_diagnostics: {
        sufficiency_status: "BLOCKED",
        sufficiency_detail_status: "BLOCKED",
        coverage: 0,
        threshold: 90,
        evidence_counts: {
          retrieved: 4,
          evaluated: 4,
          accepted: 0,
          rejected: 1,
          pending: 0,
          insufficient: 0,
          expired: 0,
          ineligible: 3,
          unmapped: 0,
          evaluation_error: 0,
          missing_requirements: 1,
        },
        missing_requirements: [
          {
            requirement_id: "req-sec-1",
            category: "DOMAIN_KNOWLEDGE",
            domain: "network",
            topic: "network_security",
            title: "Network security",
            priority: "critical",
            description: "Design enterprise firewall and ACL policy boundaries",
            critical_reason: "Mandatory specialized design facet 'network_security' requires verified evidence before team design.",
          },
        ],
        critical_missing_ids: ["req-sec-1"],
        discovered_evidence: [
          {
            evidence_id: "source:offtopic-1",
            title: "Unrelated Press Release",
            kind: "source",
            domain: "general",
            status: "INELIGIBLE",
            reasons: ["off_topic_or_unrelated_domain"],
            source_url: "https://example.org/unrelated",
          },
        ],
        research: {
          iterations_count: 1,
          queries: ["enterprise network security firewall official guidelines"],
          sources_found: 4,
          termination: "research_budget",
          stop_reason: "Stopped after reaching the configured research iteration/query/page budget.",
          limits_reached: ["pages"],
          provider: "SearXNG",
          continue_research_rounds: 0,
          max_continue_research_rounds: 2,
          can_continue_research: true,
        },
      },
      stages: [],
    }

    render(
      <MemoryRouter>
        <ArchitectJobWorkspace
          job={blockedJob}
          clock={Date.parse("2026-12-09T08:01:00Z")}
          error=""
          onEdit={vi.fn()}
          onCancel={vi.fn()}
          onRefresh={vi.fn()}
          onContinueResearch={onContinueResearch}
          onOverrideGate={vi.fn()}
        >
          <div />
        </ArchitectJobWorkspace>
      </MemoryRouter>,
    )

    // Evidence disposition accounting & critical reason & search trace visible
    expect(screen.getByText(/Ineligible:/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /^Knowledge topics$/ }))
    fireEvent.click(screen.getByRole("button", { name: /network security/i }))
    expect(screen.getByText(/Mandatory specialized design facet 'network_security'/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /^AI activity$/ }))
    expect(screen.getAllByText(/enterprise network security firewall official guidelines/i).length).toBeGreaterThan(0)

    // Click "Continue Research from Checkpoint" button (NOT limited to Override or Restart!)
    const contBtn = screen.getByRole("button", { name: "Resume Research" })
    fireEvent.click(contBtn)
    expect(onContinueResearch).toHaveBeenCalledTimes(1)
  })

  it("RksaEvidence renders NOT_REQUIRED cleanly without blocking or error styling", () => {
    const audit: KnowledgeAudit = {
      audit_id: "audit-not-req",
      specification: {
        domains: ["data"],
        requirements: [],
        non_domain_requirements: [
          { id: "nd-1", category: "CAPABILITY", domain: "data", topic: "capability", priority: "required", description: "Analyze CSV sales files" },
          { id: "nd-2", category: "OUTPUT_CONTRACT", domain: "data", topic: "output_contract", priority: "required", description: "Produce executive report and charts" },
        ],
      },
      decision: { sufficient: true, coverage: 100, threshold: 90, critical_met: 0, critical_total: 0, contradiction_gate: true, requirements: [] },
      evidence_summary: { retrieved: 0, eligible: 0, accepted: 0, rejected: 0, pending: 0, missing_requirements: 0 },
      sufficiency_status: "NOT_REQUIRED",
      sufficiency_detail_status: "NOT_REQUIRED",
      evidence: [],
      mappings: [],
      iterations: [],
      termination: "not_required",
      retained_ids: [],
    }

    render(
      <MemoryRouter>
        <RksaEvidence audit={audit} />
      </MemoryRouter>,
    )

    expect(screen.getByText(/NOT_REQUIRED · NOT_REQUIRED/)).toBeInTheDocument()
    expect(screen.getByText(/No external domain knowledge required for team design/i)).toBeInTheDocument()
    expect(screen.getByText(/Non-Domain Requirements \(2/i)).toBeInTheDocument()
  })
})

