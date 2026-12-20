import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { LearningWorkspaceStepper } from "./learning-workspace-stepper"
import { LearningResearchWorkspace } from "./learning-research-workspace"
import type { ArchitectJob, LearningGateDiagnostics } from "../../lib/api"

const SAMPLE_GATE_DIAG: LearningGateDiagnostics = {
  sufficiency_status: "BLOCKED",
  sufficiency_detail_status: "BLOCKED",
  gate_block_reason: "Critical Mangrove bioacoustic monitoring evidence is still missing.",
  classification_version: 2,
  coverage: 50.0,
  threshold: 90.0,
  domain_requirements_count: 2,
  completed_requirements_count: 1,
  remaining_requirements_count: 1,
  non_domain_requirements_count: 2,
  contradictions_detected: 0,
  intent_analysis: {
    user_goal: "Design an AI team for mangrove ecosystem health monitoring",
    task_type: "team_design",
    primary_domain: {
      domain_name: "environmental_ecology",
      display_name: "Environmental & Ecosystem Science",
      subdomains: ["mangrove_ecology", "bioacoustics"],
      relevant_concepts: ["mangrove health", "passive acoustic monitoring", "salinity"],
      excluded_contexts: ["network_infrastructure", "azure_networking"],
      search_concepts: ["mangrove ecosystem health indicators", "passive acoustic monitoring mangrove"],
      confidence: 0.92,
      status: "classified",
    },
    secondary_domains: [
      {
        domain_name: "bioacoustics",
        display_name: "Bioacoustics & Passive Acoustic Monitoring",
        subdomains: ["soundscapes"],
        relevant_concepts: ["birdsong", "acoustic biodiversity"],
        excluded_contexts: ["voip_telephony"],
        search_concepts: ["passive acoustic monitoring biodiversity"],
        confidence: 0.88,
        status: "classified",
      },
    ],
    classification_version: 2,
  },
  evidence_counts: {
    retrieved: 3,
    evaluated: 2,
    accepted: 1,
    rejected: 1,
    pending: 1,
    insufficient: 0,
    expired: 0,
    ineligible: 0,
    unmapped: 0,
    evaluation_error: 0,
    missing_requirements: 1,
  },
  critical_missing_ids: ["req-bio-1"],
  missing_requirements: [
    {
      requirement_id: "req-bio-1",
      category: "DOMAIN_KNOWLEDGE",
      domain: "bioacoustics",
      topic: "passive_acoustic",
      priority: "critical",
      description: "Passive acoustic biodiversity monitoring protocols in mangrove habitats",
      critical_reason: "Acoustic biodiversity indices are essential to separate fauna loss from noise.",
    },
  ],
  requirement_sufficiency: [
    {
      requirement_id: "req-eco-1",
      category: "DOMAIN_KNOWLEDGE",
      domain: "environmental_ecology",
      topic: "mangrove_health",
      title: "Mangrove Ecosystem Health Indicators",
      subdomain: "mangrove_health",
      priority: "critical",
      description: "Canopy cover and salinity indicators for mangrove degradation.",
      is_critical: true,
      critical_reason: "Core ecological assessment framework.",
      reason: "Both criteria are verified.",
      pending_evidence_ids: [],
      score: 1.0,
      coverage_pct: 100,
      status: "MET",
      accepted_evidence_ids: ["source:fao-1"],
      rejected_evidence: [],
      acceptance_criteria: ["Define ecological indicators", "Define degradation vs seasonal criteria"],
      supported_criteria: ["Define ecological indicators", "Define degradation vs seasonal criteria"],
      missing_information: [],
      search_history: ["mangrove ecosystem health ecological indicators official guidelines"],
    },
    {
      requirement_id: "req-bio-1",
      category: "DOMAIN_KNOWLEDGE",
      domain: "bioacoustics",
      topic: "passive_acoustic",
      title: "Bioacoustic Biodiversity Monitoring",
      subdomain: "passive_acoustic",
      priority: "critical",
      description: "Passive acoustic biodiversity monitoring protocols in mangrove habitats",
      is_critical: true,
      critical_reason: "Acoustic biodiversity indices are essential to separate fauna loss from noise.",
      reason: "No evidence for the required acoustic criteria.",
      pending_evidence_ids: [],
      score: 0.0,
      coverage_pct: 0,
      status: "MISSING",
      accepted_evidence_ids: [],
      rejected_evidence: [
        { evidence_id: "source:azure-1", title: "Azure Network Monitoring", reasons: ["off_domain_it_network_source"] },
      ],
      acceptance_criteria: ["Identify passive acoustic biodiversity indices"],
      supported_criteria: [],
      missing_information: ["Identify passive acoustic biodiversity indices"],
      search_history: ["passive acoustic monitoring mangrove biodiversity official guidelines"],
    },
  ],
  non_domain_requirements: [
    { id: "nd-1", category: "TEAM_STRUCTURE", domain: "environmental_ecology", topic: "team_structure", description: "Root, Manager, Specialist up to 6 agents" },
    { id: "nd-2", category: "OUTPUT_CONTRACT", domain: "environmental_ecology", topic: "output_contract", description: "Risk maps and restoration guidance" },
  ],
  discovered_evidence: [],
  evidence_library: [
    {
      evidence_id: "source:fao-1",
      title: "FAO Global Mangrove Ecological Indicators",
      kind: "source",
      domain: "environmental_ecology",
      status: "accepted",
      source_url: "https://www.fao.org/forestry/mangroves/en/",
      reasons: ["verified_primary_ecological_source"],
      requirement_mappings: [{ requirement_id: "req-eco-1", status: "accepted", reasons: [] }],
      source_quality: 0.9,
      domain_compatibility: 0.95,
      excerpt: "FAO mangrove health assessment combines canopy cover, hydrology, and salinity.",
    },
    {
      evidence_id: "source:azure-1",
      title: "Azure Network Observability Guide",
      kind: "source",
      domain: "network",
      status: "rejected",
      source_url: "https://learn.microsoft.com/en-us/azure/networking",
      reasons: ["off_domain_it_network_source"],
      requirement_mappings: [{ requirement_id: "req-bio-1", status: "rejected", reasons: [] }],
      source_quality: 0.9,
      domain_compatibility: 0.0,
      excerpt: "Azure Monitor Network Insights for virtual networks.",
    },
  ],
  research: {
    mode: "extended",
    iterations_count: 2,
    queries: [
      "mangrove ecosystem health ecological indicators official guidelines",
      "passive acoustic monitoring mangrove biodiversity official guidelines",
    ],
    sources_found: 3,
    termination: "research_budget",
    stop_reason: "Research budget reached before bioacoustics evidence met threshold.",
    limits_reached: ["iterations"],
    provider: "SearXNG",
    continue_research_rounds: 0,
    max_continue_research_rounds: 5,
    can_continue_research: true,
    budget: {
      mode: "extended",
      max_iterations: 6,
      max_queries: 10,
      max_documents: 14,
      max_duration_seconds: 120,
      iterations_used: 2,
      queries_used: 2,
      documents_used: 3,
      remaining_iterations: 4,
      remaining_queries: 8,
      remaining_documents: 11,
    },
    strategy_changes: [
      {
        requirement_id: "req-bio-1",
        round: 2,
        next_strategy_index: 1,
        reason: "Previous round did not cover soundscape indices; switching to passive acoustic biodiversity terminology.",
      },
    ],
  },
  learning_events: [
    { event_type: "learning.domain.discovered", at: "2026-12-09T10:00:00Z", message: "Primary domain: environmental_ecology" },
    { event_type: "learning.research.query_validated", at: "2026-12-09T10:00:00Z", message: "passive acoustic monitoring mangrove biodiversity" },
  ],
}

const SAMPLE_JOB: ArchitectJob = {
  id: "job-mangrove-1",
  state: "blocked",
  attempt: 1,
  provider: "cerebras",
  model: "qwen-3.8-27b",
  created_at: "2026-12-09T10:00:00Z",
  deadline: "2026-12-09T10:01:00Z",
  history: [],
  result: null,
  error: null,
  learning_gate_diagnostics: SAMPLE_GATE_DIAG,
  stages: [
    { job_id: "job-mangrove-1", stage_id: "learning_retrieval", status: "completed", retry_count: 0, retry_history: [], items_processed: 4, summary: "Discovered 4 mangrove requirements" },
    { job_id: "job-mangrove-1", stage_id: "evidence_evaluation", status: "completed", retry_count: 0, retry_history: [], items_processed: 3, summary: "Evaluated 3 sources" },
    { job_id: "job-mangrove-1", stage_id: "knowledge_sufficiency", status: "blocked", retry_count: 0, retry_history: [], items_processed: 2, summary: "Missing critical bioacoustics evidence", output_snapshot: { coverage: 50 } },
  ],
}

describe("Phase 6.3.1 Adaptive Learning Research Workspace UI", () => {
  it("LearningWorkspaceStepper renders horizontal steps with accurate states and opens detail drawer", () => {
    render(<LearningWorkspaceStepper stages={SAMPLE_JOB.stages ?? []} />)
    expect(screen.getByLabelText(/AI Architect Pipeline Stepper/i)).toBeInTheDocument()
    const gateBtn = screen.getByRole("button", { name: /Sufficiency/i })
    expect(screen.getAllByRole("listitem")).toHaveLength(9)
    fireEvent.click(gateBtn)
    expect(screen.getAllByText(/Missing critical bioacoustics evidence/i).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText("Stage output")).toBeVisible()
  })

  it("LearningResearchWorkspace separates required topics from supplementary topics and supports evidence filters and research controls", () => {
    const onResume = vi.fn()
    const onExtendBudget = vi.fn()
    const onReclassify = vi.fn()

    render(
      <LearningResearchWorkspace
        job={SAMPLE_JOB}
        gateDiag={SAMPLE_GATE_DIAG}
        isRunning={false}
        onResume={onResume}
        onExtendBudget={onExtendBudget}
        onReclassify={onReclassify}
      />,
    )

    // Strict separation: 1 / 2 requirements met vs 50% RKSA coverage
    expect(screen.getByText("1 / 2")).toBeInTheDocument()

    // User Intent & Domain Overview displays discovered open domains
    expect(screen.getByText(/Environmental & Ecosystem Science/i)).toBeInTheDocument()
    expect(screen.getByText(/Bioacoustics & Passive Acoustic Monitoring/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /^Knowledge topics$/ }))
    // Requirement Board expands to show acceptance criteria & rejected off-domain reason
    const bioCardBtn = screen.getByRole("button", { name: /Bioacoustic Biodiversity Monitoring/i })
    fireEvent.click(bioCardBtn)
    expect(screen.getAllByText(/Identify passive acoustic biodiversity indices/i).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/Azure Network Monitoring/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /^AI activity$/ }))
    // Strategy adaptation reason is visible in Live Research Activity
    expect(screen.getByText(/switching to passive acoustic biodiversity terminology/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /^Sources$/ }))
    // Evidence Library filtering works cleanly
    expect(screen.getByText("FAO Global Mangrove Ecological Indicators")).toBeInTheDocument()
    expect(screen.queryByText("Azure Network Observability Guide")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /^All$/i }))
    expect(screen.getByText("Azure Network Observability Guide")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /^Accepted$/i }))
    expect(screen.getByText("FAO Global Mangrove Ecological Indicators")).toBeInTheDocument()
    expect(screen.queryByText("Azure Network Observability Guide")).not.toBeInTheDocument()

    // Controls: Resume, Extend Budget, Review/Reclassify Domain
    fireEvent.click(screen.getByRole("button", { name: /Resume Research/i }))
    expect(onResume).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole("button", { name: /Extend Budget/i }))
    fireEvent.click(screen.getByRole("button", { name: /Apply & Continue Research/i }))
    expect(onExtendBudget).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole("button", { name: /Edit Domain/i }))
    fireEvent.click(screen.getByRole("button", { name: /Save & Restart Research/i }))
    expect(onReclassify).toHaveBeenCalledTimes(1)
  })

  it.each([0, 10, 50, 100])("paginates %i source records only when the Sources view is open", count => {
    const records = Array.from({ length: count }, (_, index) => ({
      evidence_id: String(index), title: `Fixture source ${index + 1}`, kind: "source",
      domain: "fixture", status: "accepted", reasons: [],
    }))
    render(<LearningResearchWorkspace job={SAMPLE_JOB} gateDiag={{
      ...SAMPLE_GATE_DIAG, evidence_library: records, discovered_evidence: [],
    }} isRunning={false} />)
    expect(screen.queryAllByText(/^Fixture source /)).toHaveLength(0)
    fireEvent.click(screen.getByRole("button", { name: /^Sources$/ }))
    expect(screen.queryAllByText(/^Fixture source /)).toHaveLength(Math.min(count, 10))
    if (count > 10) {
      fireEvent.click(screen.getByRole("button", { name: /Show more sources/ }))
      expect(screen.queryAllByText(/^Fixture source /)).toHaveLength(20)
    }
  })
})
