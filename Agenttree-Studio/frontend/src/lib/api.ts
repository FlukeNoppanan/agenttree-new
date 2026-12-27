export type ExecutionMode = "fast" | "deep"
export type ProviderType = "openai" | "gemini" | "groq" | "openrouter" | "cerebras" | "openai_compatible" | "ollama"
export type AccessProfile = "chat" | "developer" | "auditor"
export interface AccessProfileOption { id: AccessProfile; permissions: Permission[] }
export type Permission = "manage_trees_agents" | "manage_secrets" | "manage_providers_models" | "manage_tools_mcp" | "view_executions" | "use_trees"
export type TreeAccessMode = "selected" | "all"
export interface StudioUser {
  id: string; username: string; display_name?: string | null; is_admin: boolean; is_primary_admin: boolean; is_active: boolean; must_change_password: boolean
  permissions: Permission[]; allowed_tree_ids: string[]; tree_access_mode: TreeAccessMode; created_at: string; updated_at: string; last_login_at: string | null
}
export interface ApiToken { id: string; name: string; created_at: string; last_used_at?: string | null }
export interface SecurityEvent { id: string; event_type: string; actor_username: string | null; subject_user_id: string | null; created_at: string }
export interface SecurityEventPage { items: SecurityEvent[]; total: number; page: number; page_size: number; event_types: string[] }
export interface SecurityEventFilters { page?: number; page_size?: number; event_type?: string; actor?: string; search?: string; after?: string; before?: string }
export interface AccountInfo {
  user: StudioUser
  session_expires_at: string | null
  allowed_trees: Array<{ id: string; name: string }>
  active_token_count: number
}
export interface MyDashboard {
  onboarding?: GettingStartedState
  trees_count: number | null
  available_trees: Array<{ id: string; name: string; status: TreeStatus }>
  providers_count: number | null
  ready_models_count: number | null
  tools_count: number | null
  runs_count: number | null
  recent_runs: DashboardSummary["recent_runs"]
  secrets_count: number | null
}
export interface GettingStartedState {
  provider_ready: boolean | null
  trees: Array<{ id: string; name: string; template: string; ready: boolean }>
  runnable_tree_id: string | null
  successful_run_id: string | null
  has_successful_run: boolean | null
}
export type ProviderStatus = "not_configured" | "testing" | "connected" | "error" | "disabled"

export interface Secret {
  id: string
  name: string
  secret_type: string
  masked_value: string
  created_at: string
  updated_at: string
}

export interface ResourceDependency {
  type: "provider" | "tool" | "destination" | "agent"
  id: string
  name: string
  relation: string
  tree_id: string | null
  tree_name: string | null
  tree_version: number | null
  agent_id: string | null
  agent_name: string | null
  agent_type: string | null
  model_id: string | null
  capabilities: string[]
}

export interface ResourceDependencies {
  can_delete: boolean
  resource: { type: "secret" | "provider" | "tool"; id: string; name: string }
  dependencies: ResourceDependency[]
}

export interface ProviderConnection {
  id: string
  name: string
  provider_type: ProviderType
  secret_id: string | null
  base_url: string | null
  status: ProviderStatus
  last_checked_at: string | null
  last_error: string | null
  models_count: number
  discovered_models_count: number
  unavailable_models_count: number
  transient_models_count: number
  limited_models_count?: number
  pending_models_count?: number
  checked_models_count?: number
  candidate_models_count?: number
  pending_rechecks_count?: number
  qualification_pause_code?: string | null
  qualification_retry_at?: string | null
  created_at: string
  updated_at: string
}

export interface ProviderModel {
  model_preset?: ModelPreset | null
  availability?: "unknown" | "unavailable" | "open" | "half_open" | "degraded" | "available"
  id: string
  provider_connection_id: string
  model_id: string
  display_name: string | null
  metadata: Record<string, unknown> | null
  is_available: boolean
  generation_candidate: boolean
  qualification_status: "unknown" | "verifying" | "qualified" | "limited" | "unavailable" | "transient_error"
  qualification_checked_at: string | null
  qualification_error_code: string | null
  qualification_message: string | null
  discovered_at: string
}

export interface ProviderPayload {
  name: string
  provider_type: ProviderType
  secret_id: string | null
  base_url: string | null
}

export interface DiscoveryResponse {
  provider: ProviderConnection
  models: ProviderModel[]
  summary: {
    discovered_count: number
    candidate_count: number
    usable_count: number
    unavailable_count: number
    transient_error_count: number
  }
}

export interface ProviderModelVerificationResponse {
  batch?: { job: QualificationJob; models: ProviderModel[] }
  provider: ProviderConnection
  model: ProviderModel
}

export interface DashboardSummary {
  metrics: {
    trees: { total: number; ready: number; draft: number }
    runs: { total: number; today: number; running: number; completed: number; failed: number; success_rate: number | null }
    providers: { total: number; connected: number; usable_models: number }
    tools: { total: number; connected: number; enabled: number }
    users: number
  }
  recent_runs: Array<{ id: string; tree_id: string; tree_name: string; status: RunStatus; started_at: string; duration_ms: number | null; result_state: string | null }>
  trees: Array<{ id: string; name: string; description: string; status: TreeStatus; agent_count: number; run_count: number; last_run_at: string | null; provider_summary: string[] }>
  providers: Array<{ id: string; name: string; provider_type: ProviderType; status: ProviderStatus; usable_models: number; unavailable_models: number; last_checked_at: string | null }>
  needs_attention: Array<{ id: string; kind: string; severity: string; title: string; message: string; resource_name: string; related_names: string[]; action_label: string; action_href: string }>
}

export type Percentiles = {p50: number | null; p95: number | null; p99: number | null}
export type ProviderTraffic = {family: string; requests: number; completed: number; failed: number; rate_limits: number;
  retries: number; reported_tokens: number | null; last_success: string | null; duration_sample: number; duration_ms: Percentiles}
export interface OperationalSnapshot {
  infrastructure: SystemHealth
  monitor: null | {
    observed_at: string
    runtime: Record<string, number>
    worker: null | {accepting:boolean; workers:number; busy:number; available:number; queued:number; admission_remaining:number}
    event_streams: number
    provider_queue: null | {active:number; queued:number; cooldown_scopes:number; next_cooldown_expiry:string|null}
    model_circuits?: {open:number; half_open:number}
    heartbeats: {id:string; state:string; at:string; stale:boolean; can_open:boolean}[]
    learning?: {active_cases: number; archived_cases: number; in_progress: number; stages: Record<string, number>}
    qualification_jobs: {id:string; provider_id:string; state:string; completed:number; total:number}[]
    providers: {id:string; name:string; family:string; status:string; checked_at:string|null; models:Record<string,number>;
      local_limits: Record<string,number>[]
      model_sample: {name:string; qualification:string; available:boolean; checked_at:string|null; overrides:Record<string,number>}[]}[]
    providers_truncated: boolean
    usage: {provider:string; model:string|null; requests:number; retries:number; reported_tokens:number|null; estimated_tokens:number|null}[]
    usage_truncated: boolean
    jobs?: {id: string; kind: "run" | "research" | "architect"; started_at: string;
      title?: string; provider?: string; model?: string; state: string; can_open: boolean}[]
    history?: {hours: number; bucket_seconds: number; limited: boolean;
      totals?: {completed: number; failed: number; cancelled: number}; duration_sample?: number; duration_ms?: Percentiles
      buckets: {at: string; completed: number; failed: number; cancelled: number}[]}
    provider_history?: {hours: number; limited: boolean; families: ProviderTraffic[]}
    components?: {
      api: Percentiles & {window_seconds: number; started_at: string; active: number; responses: number; errors: number; sample_limited: boolean}
      database: {probe_ms: number; pool: {checked_out: number; pool_size: number} | null; records: Record<string, number>}
      streams: {events: number; last_activity: string | null}
      tools: {connections: number; mcp: number; connected: number; errors: number; invocations?: number; invocation_errors?: number}
      architect: {completed: number; failed: number}
      learning: {audits: number}
    }
    events: {id:string; kind:string; at:string; run_id?:string; job_id?:string; provider_id?:string;
      provider?:string; model?:string; code?:string; checkpoints?:number}[]
  }
}

export interface SystemHealth {
  status: "ok" | "degraded"
  studio_api: { available: boolean; version: string | null; detail: string | null }
  agenttree: { available: boolean; version: string | null; error: string | null }
  database: { available: boolean; version: string | null; detail: string | null }
  migrations: { current: string | null; head: string | null; up_to_date: boolean }
  backend_version: string
  frontend_version: string
  runtime: { python_version: string; platform: string }
}

export type TreeStatus = "draft" | "ready" | "published" | "paused" | "archived"
export type AgentType = "root" | "manager" | "specialist"

export interface AgentDraft {
  id: string
  agent_type: AgentType
  name: string
  description: string
  parent_agent_id: string | null
  provider_connection_id: string | null
  model_id: string | null
  system_instruction: string | null
  capabilities: string[]
  settings: Record<string, unknown> | null
  created_at?: string
  updated_at?: string
  provider_reference?: { id: string; name: string; resource_type: string; deleted: boolean } | null
}

export interface TriggerDraft {
  trigger_type: "manual_form" | "webhook"
  config: Record<string, unknown>
}

export interface OutputDraft {
  output_type: "text" | "structured_json"
  delivery_type: "show_in_web" | "api_response"
  config: Record<string, unknown>
}

export interface ToolAssignment {
  agent_config_id: string
  tool_connection_id: string
  tool_reference?: { id: string; name: string; resource_type: string; deleted: boolean } | null
}

export interface TreeDraftPayload {
  expected_version_id?: string
  expected_updated_at?: string
  name: string
  description: string
  template: string
  agents: AgentDraft[]
  tool_assignments: ToolAssignment[]
  trigger: TriggerDraft | null
  output: OutputDraft | null
}

export interface TreeVersion {
  architect_provenance?: {
    proposal_id: string
    model_id: string
    approved_at?: string
    approved_by?: string
    approved_version_id?: string
    review_state?: string
    draft_revision?: number
    agent_requirements?: Record<string, { tools?: boolean; streaming?: boolean; tool_need?: { kind: string; operation: string } }>
  } | null
  id: string
  tree_id: string
  version_number: number
  status: string
  agents: AgentDraft[]
  tool_assignments: ToolAssignment[]
  trigger: TriggerDraft | null
  output: OutputDraft | null
  created_at: string
  updated_at: string
}

export interface ArchitectModel {
  default_team?: number
  team_limit?: number
  id: string
  provider_connection_id: string
  provider_name: string
  provider_type: string
  local_endpoint?: boolean
  label: string
  model_id: string
  qualification_status: string
  roles: AgentType[]
  architect_eligible: boolean
  learning_eligible?: boolean
  architect_status?: "unverified" | "verified" | "failed"
  tools: "supported" | "unsupported" | "unknown"
  streaming: "supported" | "unsupported" | "unknown"
}

export type ToolRiskLevel = "read_only" | "write" | "external_network"
export type ProposedToolAction =
  | "bind_existing"
  | "install_catalog_package"
  | "create_builtin"
  | "create_artifact"
  | "create_http_api"
  | "create_streamable_http_mcp"

export interface ArchitectCatalogPackage {
  id: string
  name: string
  description: string
  tool_type: string
  transport_type: string | null
  status: string
  one_click: boolean
  operations: string[]
  required_secrets: string[]
  risk_level: ToolRiskLevel
}

export interface ProposedToolCreation {
  proposal_tool_id: string
  action: ProposedToolAction
  name: string
  tool_type: "http_api" | "mcp" | "artifact" | "builtin"
  description: string
  reason: string
  risk_level: ToolRiskLevel
  target_agent_ids: string[]
  existing_tool_id?: string | null
  catalog_package_id?: string | null
  draft_config: Record<string, unknown>
  requires_secret: boolean
  secret_hint?: string | null
  needs_setup: boolean
  source_url?: string | null
}

export interface ApprovedToolCreation {
  proposal_tool_id: string
  secret_id?: string | null
  config_overrides?: Record<string, unknown> | null
  enabled?: boolean
}

export interface ProvisioningSummary {
  resolved_bindings: Record<string, string[]>
  created_tool_ids: string[]
  reused_tool_ids: string[]
  needs_setup_tool_ids: string[]
  failed_items: Array<{ proposal_tool_id: string; name: string; reason: string }>
  warnings: string[]
}

export interface ArchitectCatalog {
  models: ArchitectModel[]
  tools: {
    id: string
    name: string
    type: string
    capabilities: string[]
    description?: string
    input_schema_summary?: string
    catalog_package_id?: string | null
    risk_level?: ToolRiskLevel
  }[]
  can_view_models: boolean
  can_view_tools: boolean
  installable_packages?: ArchitectCatalogPackage[]
}

export type SearchProviderKind = "searxng" | "brave"
export type LearningSource = { title: string; url: string; query: string; reliability: "primary" | "public"; excerpt: string; retrieved_at: string; content_hash: string }
export type LearningReadiness = {
  memory_enabled: boolean; research_enabled: boolean; native_vector: boolean
  search: "disabled" | "unconfigured" | "ready" | "unavailable"; embedding_model: string | null; embedding_available: boolean
  search_provider?: SearchProviderKind
  search_fallback_enabled?: boolean
  search_fallback_available?: boolean
  brave_api_key_configured?: boolean
  expected_native_dimensions?: number; dimension_warning?: string | null
}
export type RetrievalIndexing = {
  profile: string
  projections: Record<string, Record<string, number>>
  queue: Record<string, number>
  traffic: { queries: number; cache_ratio: number | null; latency_ms: Record<string, number | null> }
  expected_native_dimensions?: number
  dimension_warning?: string | null
}
export type LearningCaseMatch = { id: string; title: string; score: number; evidence: string; reasons: string[]
  score_kind?: "hybrid_relevance" | "preliminary_relevance" | "semantic_similarity" | "lexical_overlap" | null
  domain?: string | null; matched_facets?: string[] | null }
export type LearningResearchTrace = {
  provider: string | null; discovered: number; extracted: number; limits_reached: ("time" | "pages" | "queries")[]
  service_error: "busy" | "search_failed" | "unreachable" | null
  queries: { query: string; outcome: "attempting" | "completed" | "failed"; discoveries: number | null;
    results?: { title: string; domain: string }[] }[]
  pages: { title: string; domain: string; query: string; outcome: string; source_hash: string | null }[]
}
export type KnowledgeVerificationRecord = {
  policy?: string; verdict?: string; status?: string; model?: string
  source_digest?: string; evidence_digest?: string; contradiction?: boolean
}
export type KnowledgeSource = {
  url?: string; title?: string; license?: string; reliability?: string; content_hash?: string
  supporting_quote?: string; requirement_title?: string; verified_license?: string
  has_embedding?: boolean; embedding_status?: string; embedding_model?: string
  verification?: KnowledgeVerificationRecord[]
  audit_history?: {reason: string; action: string; at: string}[]
}
export type KnowledgeAudit = {
  audit_id: string
  research_attempts?: {queries_attempted: number; search_succeeded: number; documents_attempted: number;
    unique_sources: number; page_outcomes: Record<string, number>}
  integrity_review?: {reason: string; at: string; excluded_evidence_ids: string[]; quarantined_knowledge_ids: string[]}
  specification: {
    domains: string[]
    requirements: {
      id: string; domain: string; topic: string; description: string; category?: string
      priority: "critical" | "required" | "optional"; criteria: { id: string; kind: string }[]
      source_text?: string; source_span?: [number, number] | null; related_ids?: string[]
    }[]
    non_domain_requirements?: {
      id: string; domain: string; topic: string; description: string; category?: string
      priority: "critical" | "required" | "optional"; source_text?: string
    }[]
  }
  decision: { sufficient: boolean; coverage: number; threshold: number; critical_met: number; critical_total: number;
    contradiction_gate: boolean; requirements: { requirement_id: string; score: number; supported: string[]; unsupported: string[]; contradictions: string[] }[] }
  requirement_diagnostics?: Record<string, string[]>
  learning_sequence?: Array<{ step: number; id: string; status: string; detail: string }>
  evidence_summary?: {
    retrieved: number
    evaluated?: number
    eligible: number
    accepted?: number
    rejected?: number
    pending?: number
    insufficient?: number
    expired?: number
    ineligible?: number
    unmapped?: number
    evaluation_error?: number
    missing_evidence?: number
    missing_requirements?: number
    duplicates_removed?: number
  }
  sufficiency_status?: "READY" | "READY_WITH_GAPS" | "NOT_REQUIRED" | "BLOCKED"
  sufficiency_detail_status?: "SUFFICIENT" | "INSUFFICIENT" | "NOT_REQUIRED" | "BLOCKED" | "NEEDS_REVIEW" | "OVERRIDDEN_WITH_GAPS"
  used_evidence_ids?: string[]
  retrieval_diagnostics?: { profile: string; queries: Array<{ kind?: string; dense?: string; lexical?: string; fused_count?: number; result_cache_hit?: boolean; degraded?: string[] }> }
  knowledge_package?: {
    knowledge_requirements?: Array<{ id: string; description: string; category?: string; domain: string; topic: string; priority: string; critical_reason?: string }>
    non_domain_requirements?: Array<{ id: string; description: string; category?: string; domain: string; topic: string; priority: string }>
    requirement_sufficiency?: Array<{
      requirement_id: string; description: string; category?: string; domain: string; topic: string; priority: string
      score: number; status: string; reason: string; accepted_evidence_ids: string[]; pending_evidence_ids: string[]
      rejected_evidence: Array<{ evidence_id: string; reasons: string[] }>; recommended_search?: string | null
    }>
    evidence_evaluation?: Array<{
      evidence_id: string; kind: string; source_id: string; title?: string; domain?: string; requirement_id: string
      status: string; evaluation_label?: "ACCEPTED" | "REJECTED" | "PENDING"
      scores: { relevance: number; reliability: number; coverage: number; recency: number; corroboration: number }
      freshness?: number; confidence?: number; reasons: string[]; source_url?: string | null; excerpt?: string
    }>
    missing_requirements?: Array<{ requirement_id: string; category?: string; description: string; domain?: string; topic?: string; priority: string; critical_reason?: string; recommended_search?: string }>
  }
  evidence: { id: string; kind: string; domain?: string; topic?: string; provenance: KnowledgeSource | KnowledgeSource[] | null }[]
  mappings: { requirement_id: string; criterion_id?: string; evidence_id: string; reason: string; disposition: string; quote: string }[]
  iterations: { iteration: number; query: string; coverage: number }[]
  termination: string
  retained_ids: string[]
}
export type KnowledgeWorkspace = {
  items: { id: string; domain: string; topic: string; statement: string; status: string; conditions: string[];
    verified_at: string; expires_at: string; usage_count: number; fingerprint?: string;
    has_embedding?: boolean; embedding_model?: string | null; embedding_dimensions?: number | null;
    sources: KnowledgeSource[] }[]
  patterns: { id: string; domain: string; status: string; version: number; observations: number;
    roles: [string, string[]][]; experience_ids: string[] }[]
  readiness: KnowledgeDomain[]
  activity: { id: string; created_at: string; domains: string[]; title?: string | null
    origin?: "internal" | "mixed" | "external" | "none"
    coverage: number | null; outcome: "ready" | "blocked" | "not_required" | "not_evaluated" | "review"
    sufficient?: boolean | null; termination?: string | null
    queries: number; supported: number; retained: number; duration_ms: number | null; internal_reused?: number; external_used?: number }[]
  overview: {experiences: number; verified: number; sources: number; domains: number; reused: number;
    external_sessions: number; pending: number; sample_limited: boolean; sessions: {date: string; count: number}[];
    outcomes: Record<string, number>; patterns?: number; experience_sample_limited?: boolean
    origin_distribution?: Record<string, number>; average_external_session_ms?: number; external_duration_samples?: number
    growth?: {date: string; experience: number; knowledge: number; reuse: number; search: number;
      accumulated_knowledge: number; accumulated_experiences: number}[]}
  has_more: Partial<Record<"knowledge" | "patterns" | "activity", boolean>>
}
export type KnowledgeDomain = {domain: string; state: string; knowledge: number; verified: number; reuse_count: number;
  experiences: number; sources?: number; latest: string | null; topics: string[]; gaps: string[]}
export type ArchitectLearningEvidence = {
  akaa?: KnowledgeAudit
  analysis: "structured_model" | "deterministic"
  retrieval: "semantic_hybrid" | "lexical_metadata" | "native_rrf"
  decision: "sufficient" | "partial" | "insufficient"
  research: "not_needed" | "not_authorized" | "unconfigured" | "cache_hit" | "completed" | "unavailable" | "no_safe_topic" | "admin_disabled" | "user_disabled" | "dns_failure" | "budget_exhausted" | "no_useful_sources"
  schema_version?: 1 | 2 | 3
  recommendation_id?: string | null
  candidate_count?: number
  rejected_count?: number
  selected_case_ids?: string[]
  included_source_hashes?: string[]
  gaps?: string[]
  rejected?: LearningCaseMatch[]
  queries_attempted?: number
  documents_attempted?: number
  retained?: boolean
  retention_outcome?: "saved" | "not_requested" | "not_saved" | null
  thresholds?: { sufficient: number; partial: number; partial_with_facets: number; candidate_limit: number } | null
  selected_cases?: LearningCaseMatch[] | null
  research_trace?: LearningResearchTrace | null
  matches: LearningCaseMatch[]
  sources: LearningSource[]
  adaptation: string[]
  limitations: string[]
  elapsed_ms: number
}
export type ExperienceCase = {
  id: string; title: string; summary: string; category: string; origin: string
  revision: number; archived: boolean; rating: number | null; feedback: string | null
  presentation_domain?: string; agent_count?: number; approved?: boolean
  created_at: string; updated_at: string
  outcomes: { state: string; completed: number; failed: number; cancelled: number; revisions: number
    latest_run: string | null; last_run_at?: string | null; sampled_runs?: number
    mean_duration_ms: number | null; usage: Record<string, number> }
  requirements?: { objective: string }
  blueprint?: { objectives?: string[]; agents: { key: string; parent: string | null; role: string; name?: string; responsibilities: string[]; capabilities: string[]; review?: string }[] }
  provenance?: ArchitectLearningEvidence
  indexes?: { model: string; digest: string; dimensions: number }[]
  eligibility?: "excluded" | "needs_review" | "archived" | "validated" | "provisional"
  reuse_history?: { id: string; title: string; created_at: string }[]
}
export type ResearchMode = "standard" | "extended" | "continuous"
export type ExperiencePolicy = {
  native_ivf_probes?: number; native_search_ms?: number
  native_rank_mode?: "adaptive" | "rrf" | "weighted_rrf" | "dense" | "lexical"
  native_ann_enabled?: boolean; native_model?: string; native_digest?: string
  retrieval_profile?: "legacy" | "native"; native_candidates?: number; native_exact_limit?: number
  native_ef_search?: number; evidence_items?: number; active_knowledge_quota?: number
  memory_enabled: boolean; research_enabled: boolean; reuse_threshold: number; candidate_limit: number
  search_provider?: SearchProviderKind
  search_fallback_enabled?: boolean
  search_queries: number; fetched_documents: number; research_seconds: number; request_seconds: number
  response_bytes: number; freshness_days: number
  sufficiency_threshold?: number; research_iterations?: number; knowledge_retention?: boolean
  research_mode?: ResearchMode
  max_token_budget?: number
  max_cost_budget_usd?: number
  per_requirement_budget?: number
  max_concurrent_research_tasks?: number
  stagnation_threshold?: number
  auto_query_reformulation?: boolean
  auto_checkpoint?: boolean
  auto_resume?: boolean
  max_budget_extensions?: number
}
export type VersionedExperiencePolicy = { revision: number; values: ExperiencePolicy; defaults?: ExperiencePolicy }

export interface ArchitectProposal {
  id: string
  requirements: string
  objectives: string[]
  assumptions: string[]
  clarifications: string[]
  draft: TreeDraftPayload
  validation: TreeValidation
  learning?: ArchitectLearningEvidence | null
  agents: {
    agent_id: string
    responsibilities: string[]
    review: string
    model_requirement: string
    model: ArchitectModel | null
    requires_tools: boolean
    requires_streaming: boolean
    tool_need?: { kind: string; operation: string; brief_excerpt: string } | null
    tools: { tool_id: string; name: string; reason: string; can_bind: boolean }[]
  }[]
  execution: { max_manager_revisions: number; max_final_revisions: number; constraints: string[] }
  provenance: {
    schema_version: 1
    provider_connection_id: string
    provider_type: string
    model_id: string
    generated_at: string
    attempts: number
    format: "native_json" | "prompt_json"
  }
  draft_status?: "validated" | "draft_with_gaps" | "draft_with_unresolved_gaps"
  knowledge_sufficiency?: "READY" | "READY_WITH_GAPS" | "NOT_REQUIRED" | "BLOCKED" | "DISABLED"
  learning_gate_override?: { approved: boolean; reason: string; override_by?: string; override_at?: string } | null
  backend_confirmed?: boolean
  pipeline_trace?: PipelineStageCheckpoint[] | null
  dependency_dag?: Record<string, unknown> | null
  resource_assignments?: Record<string, unknown> | null
  proposed_tools?: ProposedToolCreation[]
  effective_configuration?: EffectiveArchitectConfiguration | null
}

export interface SignedArchitectProposal { proposal: ArchitectProposal; receipt: string }
export interface ArchitectToolApproval { agent_id: string; tool_id: string }
export interface SaveArchitectDraft extends SignedArchitectProposal {
  name?: string
  approved_tools?: ArchitectToolApproval[]
  approved_tool_creations?: ApprovedToolCreation[]
}

export interface TreeListItem {
  id: string
  name: string
  description: string
  status: TreeStatus
  version_number: number
  model_ids?: string[]
  managers_count: number
  specialists_count: number
  updated_at: string
}

export interface TreeDetail extends TreeListItem {
  template: string
  current_version_id: string
  root: AgentDraft | null
  provider_usage: string[]
  trigger_type: string | null
  output_type: string | null
  version: TreeVersion
  created_at: string
}

export interface ValidationIssue {
  step: string
  code: string
  message: string
  agent_id: string | null
}

export interface TreeValidation {
  valid: boolean
  errors: ValidationIssue[]
  validated_at: string
}

export interface ToolConnection {
  id: string
  name: string
  tool_type: "http_api" | "mcp" | "artifact" | "builtin"
  description: string
  enabled: boolean
  secret_id: string | null
  transport_type: "stdio" | "streamable_http" | null
  status: "not_configured" | "connected" | "error" | "disabled"
  configuration: Record<string, unknown>
  discovered_tools: DiscoveredTool[]
  assigned_agents_count: number
  last_checked_at: string | null
  last_error: string | null
  created_at: string
  updated_at: string
  risk_level?: ToolRiskLevel
  auto_created?: boolean
  created_by_architect_job_id?: string | null
  source_url?: string | null
}

export interface DiscoveredTool {
  name: string
  description: string
  input_schema: Record<string, unknown>
  metadata: Record<string, unknown>
  selected: boolean
}

export interface ToolPayload {
  name: string
  description: string
  tool_type: "http_api" | "mcp" | "artifact" | "builtin"
  enabled: boolean
  secret_id: string | null
  transport_type: "stdio" | "streamable_http" | null
  configuration: Record<string, unknown>
}

export interface ToolAssignmentInfo {
  agent_id: string
  agent_name: string
  tree_id: string
  tree_name: string
}

export type TemplateKind = "builtin" | "user" | "learned"
export interface TemplateAgentDefinition {
  key: string; agent_type: AgentType; name: string; role: string; description: string; parent_key: string | null
  system_instruction: string | null; capabilities: string[]; settings: Record<string, unknown>
}
export interface TemplateToolRequirement {
  id: string; catalog_key: string; requirement: "required" | "recommended"; agent_ref: string | null; reason: string
}
export interface TemplateDefinition {
  schema_version: number; agents: TemplateAgentDefinition[]
  suggested_tools: Array<{ name: string; description: string; tool_type: string }>
  tool_requirements: TemplateToolRequirement[]
  trigger: TriggerDraft | null; output: OutputDraft | null; metadata: Record<string, unknown>
}
export interface TreeTemplate {
  id: string; name: string; description: string; category: string; template_type: TemplateKind
  definition: TemplateDefinition; agent_count: number; manager_count: number; specialist_count: number
  created_by: string | null; created_at: string | null; updated_at: string | null
}
export interface TemplateDraft { configuration: TreeDraftPayload; agent_ids: Record<string, string> }
export interface TemplateMetadataPayload { name: string; description: string; category: string }
export interface ChatAttachment { id:string; name:string; media_type:string; size_bytes:number; body_available:boolean }
export interface ChatUpload {id:string;name:string;size_bytes:number;media_type:string;extraction_status:string;excerpt_truncated:boolean;excerpt_characters?:number}
export interface PartialDelivery { limitations?: string; stop_reason?: string }
export interface AssistantModel { id:string; label:string; provider_type:string; local:boolean }
export interface AssistantModels { models:AssistantModel[]; default_model_id:string|null }
export interface AssistantTurn { id:string; phase:"queued"|"running"; model_id:string|null; preview:string; sequence:number }
export interface ClarificationQuestion { field:string; prompt:string; kind:"single_choice"|"multiple_choice"|"free_text"; options:string[]; optional:boolean }
export interface ClarificationAnswer { field:string; value?:string; choices?:string[]; delegate?:boolean }
export type ArchitectKnowledge = "off" | "reuse" | "research"
export interface ConversationRequirements { version:number; status:"ready"|"needs_input"; reason:string; specification:{
  objective:string|null; deliverables:string[]; constraints:string[]|null; capabilities:string[]; output_format:string|null;
  language:string|null; tools:string[]; verification:string[]; preferences:string[]; missing_information:string[];
  unresolved_assumptions:string[]; conflicts:string[];
}}
export interface ConversationState {
  state:string; model_id?:string|null; bound_version_id?:string|null; active_turn?:AssistantTurn|null; requirements?:ConversationRequirements|null;
  questions?:ClarificationQuestion[]; rounds_remaining?:number; local_only?:boolean;
}
export interface ChatMessage { id:string; role:"user"|"assistant"; text:string; status:string; run_id:string|null; mode?:ExecutionMode; share?:boolean; in_reply_to?:string; model_id?:string|null; input_coverage?:Array<ChatUpload & {coverage:string; provided_characters:number}>; attachments?:ChatAttachment[];uploads?:ChatUpload[];failure_code?:string|null;retry_after_seconds?:number|null;review_status?:string|null;delivery_warning?:{message?:string;review_feedback?:string;reason?:string}|null;partial_delivery?:PartialDelivery }
export interface LifecycleApproval {
  proposal_id: string
  execute: boolean
  approved_tool_creations?: ApprovedToolCreation[]
  approved_tool_bindings?: string[]
}

export interface TeamLifecycle {
  id:string; requirement_version:number; state:string; phase:string; architect_job_id:string|null; architect_stage:string|null;
  team_id:string|null; team_version_id:string|null; run_id:string|null; knowledge_status:string|null; gate_reason:string|null;
  team_version_number?:number|null; team_validated?:boolean; objective?:string|null;
  preview:{
    id:string|null
    name:string
    agents:Array<{
      id?:string
      name:string
      role:string
      model:string|null
      tools?:Array<{ tool_id?:string; name?:string; tool_type?:string; reason?:string; can_bind?:boolean }>
    }>
    proposed_tools?:ProposedToolCreation[]
    missing_capabilities?:Array<{
      agent_id?:string
      requested_capability:string
      kind:string
      reason:string
      recommended_action?:string
    }>
    provisioning_summary?:ProvisioningSummary|null
  }|null;
  error_code:string|null; details?:{issues?:string[]}|null;
  missing_requirements:Array<{ id?:string; label?:string; requirement?:string; summary?:string; title?:string }>;
  can_retry:boolean; can_continue_research:boolean; cancel_requested:boolean
}
export interface TeamLifecycleScope {
  request_id:string; requirement_version:number; action:"create_team"|"use_bound_team"; mode:"manual"|"automatic";
  execute:boolean; architect_model_id:string|null; knowledge:ArchitectKnowledge; retain_knowledge:boolean;
  allow_external_models:boolean; allow_external_files:boolean; execution_mode:ExecutionMode;
  approved_tool_ids:string[];
}
export interface ChatSession { id:string; tree_id:string|null; available?:boolean; read_only?:boolean; conversation?:ConversationState; conversation_version?:number; lifecycle?:TeamLifecycle|null; title:string; messages:ChatMessage[]; pending_uploads?:ChatUpload[]; active_run_id:string|null; created_at:string; updated_at:string }
export interface ChatHistoryItem { id:string; tree_id:string|null; title:string; updated_at:string; available:boolean; read_only?:boolean; has_active_run?:boolean }
export interface ChatHistory { items:ChatHistoryItem[]; next_offset:number|null }
export interface ToolPackage {
  id: string; name: string; description: string; category: string; version: string; icon: string
  status: "ready" | "setup_required" | "catalog_addable" | "experimental" | "coming_soon"; tool_type: ToolPayload["tool_type"] | null
  transport_type: ToolPayload["transport_type"]; config_fields: Array<{ key: string; kind: string; required: boolean; options: string[] }>
  required_secrets: string[]; operations: string[]; setup_instructions: string[]
  source_url?: string | null; access_scope?: string[]; one_click?: boolean
}
export interface ToolPackageSetup {
  name?: string; description?: string; secret_id?: string | null; url?: string
  method?: string; auth_mode?: string; request_schema?: Record<string, unknown>
  test_arguments?: Record<string, unknown>; timeout?: number
}
export type TemplateRequirementState = "ready" | "available_to_add" | "needs_configuration" | "missing" | "coming_soon"
export interface TemplateToolRequirementStatus extends TemplateToolRequirement {
  agent_id: string | null; package_name: string | null; package_status: ToolPackage["status"] | null
  state: TemplateRequirementState; tool_id: string | null; action: "none" | "assign" | "add" | "configure"
  discovered_tools: Array<{ name: string; description: string; input_schema: Record<string, unknown>; selected: boolean }>
}
export interface TemplateAgentSetup {
  agent_ref: string | null; role: string; agent: AgentDraft; requirement_ids: string[]
}
export interface TemplateSetupReadiness {
  ready: boolean; ready_agent_count: number; total_agent_count: number
  agents_missing_models: string[]; agents_missing_instructions: string[]
  required_tools_ready: number; required_tools_total: number; required_tools_unresolved: string[]
  validation_issues: ValidationIssue[]
}
export interface TemplateSetupRead {
  tree: TreeDetail; definition: TemplateDefinition; agents: TemplateAgentSetup[]
  providers: Array<{ id: string; name: string; provider_type: ProviderType; models: ProviderModel[] }>
  tool_requirements: TemplateToolRequirementStatus[]; readiness: TemplateSetupReadiness; warnings: string[]
}

export interface ToolExecution {
  tool_id: string
  success: boolean
  output: unknown
  error: string | null
  metadata: Record<string, unknown>
  trace: Array<{ event_type: string; actor_id: string | null; message: string; metadata: Record<string, unknown>; timestamp: string }>
}

export interface CapabilityCatalogItem {
  id: string
  label: string
  usage_count: number
}

export interface CapabilitySuggestion {
  id: string
  label: string
  reason: string
}

export interface CapabilitySuggestionPayload {
  agent_type: AgentType
  name: string
  description: string
  system_instruction: string | null
  provider_connection_id: string
  model_id: string
}

export type RunStatus = "pending" | "running" | "cancellation_requested" | "completed" | "failed" | "cancelled"

export type LiveRunStatus = "queued" | "running" | "cancellation_requested" | "completed" | "failed" | "cancelled"
export interface LiveRun {
  execution_mode?: ExecutionMode
  run_id: string; tree_id: string; tree_version_id: string; status: LiveRunStatus
  final_status: string | null; created_at: string; started_at: string | null; finished_at: string | null
  cancellation_requested: boolean; error: { code: string; message: string } | null
  artifact_count: number; latest_event_sequence: number; final_output: unknown | null
  partial_output?: string | null; partial_delivery?: PartialDelivery | null
  usage?: Record<string, unknown> | null; metrics?: Record<string, unknown> | null
}
export interface LiveEvent {
  sequence: number; type: string; agent_id: string | null; agent_name: string | null
  payload: Record<string, unknown>; created_at: string
}
export interface LiveArtifact {
  artifact_id: string; type: string; name: string; path: string | null; operation: string
  media_type: string; size_bytes: number; sha256: string; producer_role: string
  producer_agent_id: string | null; is_final: boolean; body_available: boolean; created_at: string
  supersedes_artifact_id?: string | null
}
export interface LiveEventPage { events: LiveEvent[]; next_after: number; has_more: boolean }

export interface TraceEvent {
  core_sequence?: number | null
  id: string
  run_id: string
  sequence: number
  event_type: string
  agent_id: string | null
  agent_name: string | null
  payload: Record<string, unknown>
  created_at: string
}

export interface Run {
  execution_mode?: ExecutionMode
  final_status?: string | null
  id: string
  tree_id: string
  tree_name: string
  tree_version_id: string
  tree_version_number: number
  status: RunStatus
  input: Record<string, unknown>
  metadata: Record<string, unknown>
  invocation_source: string
  output: { type: string; delivery_type: string; value: unknown; success: boolean; core_status: string | null } | null
  error_code: string | null
  error_message: string | null
  started_at: string
  finished_at: string | null
  duration_ms: number | null
  created_at: string
}

export interface WebhookIntegration {
  id: string; tree_id: string; name: string; enabled: boolean
  created_at: string; last_received_at: string | null
}

export type DestinationType = "store_in_studio" | "api_response" | "webhook"

export interface ResultDestination {
  id: string
  tree_id: string
  name: string
  destination_type: DestinationType
  enabled: boolean
  configuration: Record<string, unknown>
  secret_id: string | null
  created_at: string
  updated_at: string
}

export interface DeliveryResult {
  id: string
  run_id: string
  destination_id: string | null
  destination_name: string
  destination_type: DestinationType
  status: "pending" | "success" | "failed"
  attempted_at: string
  completed_at: string | null
  sanitized_error: string | null
}

export interface RunDetail extends Run {
  state: Record<string, unknown> | null
  trace: TraceEvent[]
  delivery_results: DeliveryResult[]
}

export interface TreeLive {
  tree_id: string
  tree_name: string
  runtime_status: "unavailable" | "starting" | "running" | "stopping" | "stopped" | "error"
  runtime_started_at: string | null
  active_count: number
  queued_count: number
  completed_count: number
  failed_count: number
  executions: Array<{ run: Run; current_agent: string | null; current_stage: string | null; current_tool: string | null }>
  recent_activity: TraceEvent[]
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message)
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...options?.headers,
    },
  })
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/auth/login") window.dispatchEvent(new Event("studio-auth-expired"))
    let message = `Request failed with status ${response.status}`
    let code: string | undefined
    try {
      const payload = (await response.json()) as { detail?: string | Array<{ msg?: string }> | { code?: string; message?: string }; error?: { code?: string } }
      code = payload.error?.code
      if (typeof payload.detail === "string") message = payload.detail
      else if (Array.isArray(payload.detail)) {
        message = payload.detail.map((item) => item.msg).filter(Boolean).join(". ") || message
      }
      else if (payload.detail?.code) { code = payload.detail.code; message = payload.detail.message ?? message }
    } catch {
      // Keep the status-based fallback; provider response bodies are never surfaced.
    }
    throw new ApiError(message, response.status, code)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export type QualificationJob = {id:string; state:string; current:string|null; completed:number; total:number;
  started:string; finished:string|null; probe:string|null; passed:string[]; retry_at:string|null; reason:string|null;
  phase?:string; retry_attempt?:number; deadline?:string|null; inventory?:number; eligible?:number; skipped?:number;
  deferred?:number; remaining?:number; outcomes?:Record<string,number>; recent?:Array<{model:string; outcome:string}>}

async function verifyInBackground(id:string, model_id:string, force=true): Promise<ProviderModelVerificationResponse> {
  const base = `/api/providers/${encodeURIComponent(id)}`
  const readResult = async () => {
    const [provider,models] = await Promise.all([request<ProviderConnection>(base), request<ProviderModel[]>(base+"/models?include_unusable=true")])
    const model = models.find(item => item.model_id===model_id)
    if (!model) throw new Error("The model is no longer in this catalogue.")
    return {provider,model,models}
  }
  if (!force) {
    const result = await readResult()
    if (!(await import("./provider-models")).needsQualification(result.model)) return result
  }
  let job = await request<QualificationJob>(base+"/qualification/jobs?batch="+String(!force), {method:"POST",body:JSON.stringify({model_id})})
  const idempotentJob = job.id
  while (job.id === idempotentJob && ["queued","connecting","discovering","running","waiting","pausing","stopping"].includes(job.state)) {
    await new Promise(resolve => setTimeout(resolve,1000))
    job = await request<QualificationJob>(base+"/qualification/job")
  }
  const {provider,model,models} = await readResult()
  return {provider,model,...(!force ? {batch:{job,models}} : {})}
}

export type StageStatus = "pending" | "running" | "completed" | "completed_with_gaps" | "blocked" | "paused" | "failed" | "retrying" | "waiting_for_provider" | "skipped"
export type LearningGateOverride = { approved: true; reason: string }
export type MissingRequirementItem = {
  requirement_id?: string
  title?: string
  category?: string
  description?: string
  domain?: string
  subdomain?: string
  topic?: string
  priority?: string
  critical_reason?: string
  reason?: string
  coverage_pct?: number
  recommended_search?: string
  [k: string]: unknown
}
export type DomainDescriptorRead = {
  domain_name: string
  display_name?: string
  subdomains?: string[]
  semantic_description?: string
  relevant_concepts?: string[]
  related_disciplines?: string[]
  excluded_contexts?: string[]
  search_concepts?: string[]
  confidence?: number
  status?: "classified" | "unknown" | "needs_classification"
  supporting_text?: string
  classification_version?: number
  classification_reason?: string
}
export type UserIntentAnalysisRead = {
  user_goal: string
  task_type?: string
  team_responsibilities?: string[]
  primary_domain: DomainDescriptorRead
  secondary_domains?: DomainDescriptorRead[]
  design_knowledge_needed?: string[]
  runtime_knowledge_needed?: string[]
  expected_outputs?: string[]
  key_constraints?: string[]
  required_capabilities?: string[]
  domain_knowledge_required?: boolean
  classification_version?: number
  classification_source?: string
  classification_history?: Array<Record<string, unknown>>
}
export type RequirementSufficiencyItem = {
  requirement_id: string
  title?: string
  description: string
  category?: string
  domain: string
  subdomain?: string
  topic: string
  importance?: string
  priority: string
  is_critical?: boolean
  critical_reason?: string
  priority_rationale?: string | null
  required_knowledge?: string[]
  acceptance_criteria?: string[]
  supported_criteria?: string[]
  missing_criteria?: string[]
  score: number
  coverage_pct?: number
  coverage_computed?: boolean
  reliability_assessment?: string
  status: string
  reason: string
  accepted_evidence_ids: string[]
  rejected_evidence: Array<{ evidence_id: string; title?: string; source_url?: string | null; reasons: string[] }>
  pending_evidence_ids: string[]
  unsupported_criteria?: string[]
  contradictions?: string[]
  search_history?: string[]
  missing_information?: string[]
  recommended_search?: string | null
}
export type EvidenceLibraryItem = {
  evidence_id: string
  source_id?: string
  requirement_id?: string
  title: string
  kind: string
  domain: string
  status: string
  evaluation_label?: string
  reasons: string[]
  source_url?: string | null
  confidence?: number
  source_quality?: number
  domain_compatibility?: number
  requirement_relevance?: number
  requirement_support?: number
  excerpt?: string
  requirement_mappings?: Array<{
    requirement_id: string
    requirement_title?: string
    status: string
    reasons: string[]
    requirement_relevance?: number
    requirement_support?: number
  }>
}
export type LearningGateDiagnostics = {
  is_live?: boolean
  active_phase?: string
  active_message?: string
  current_query?: string | null
  current_requirement_id?: string | null
  current_requirement_title?: string | null
  current_round?: number
  elapsed_seconds?: number
  coverage_computed?: boolean
  sufficiency_status: "READY" | "READY_WITH_GAPS" | "NOT_REQUIRED" | "BLOCKED" | "DISABLED" | "IN_PROGRESS"
  sufficiency_detail_status?: "SUFFICIENT" | "INSUFFICIENT" | "NOT_REQUIRED" | "BLOCKED" | "NEEDS_REVIEW" | "OVERRIDDEN_WITH_GAPS" | "DISABLED" | "IN_PROGRESS" | null
  gate_block_reason?: string
  coverage?: number
  threshold?: number
  domain_requirements_count?: number
  completed_requirements_count?: number
  remaining_requirements_count?: number
  non_domain_requirements_count?: number
  contradictions_detected?: number
  intent_analysis?: UserIntentAnalysisRead | null
  domain_descriptors?: DomainDescriptorRead[]
  classification_version?: number
  requirement_sufficiency?: RequirementSufficiencyItem[]
  non_domain_requirements?: Array<{ id: string; title?: string; description: string; category: string; domain?: string; topic?: string }>
  evidence_counts: {
    retrieved: number
    evaluated: number
    accepted: number
    rejected: number
    pending: number
    insufficient: number
    expired: number
    ineligible: number
    unmapped: number
    evaluation_error: number
    missing_requirements: number
  }
  missing_requirements: MissingRequirementItem[]
  critical_missing_ids: string[]
  discovered_evidence: EvidenceLibraryItem[]
  evidence_library?: EvidenceLibraryItem[]
  research: {
    mode?: ResearchMode | string
    iterations_count: number
    iterations?: Array<{
      iteration: number
      query: string
      requirement_ids?: string[]
      strategy?: string
      strategy_reason?: string
      source_ids?: string[]
      sources_found?: number
      coverage_before?: number
      coverage: number
      progress?: boolean
      elapsed_ms?: number
    }>
    queries: string[]
    rejected_queries?: Array<{ requirement_id?: string; query: string; rejection_code?: string; reason?: string }>
    strategy_changes?: Array<{ round: number; requirement_id?: string; previous_query?: string; next_strategy_index?: number; reason: string }>
    coverage_history?: Array<{ round: number; coverage: number }>
    stagnation?: { stagnant?: boolean; stagnant_rounds?: number; threshold?: number; causes?: string[]; recommended_action?: string } | null
    budget?: {
      mode?: string
      batch?: { number: number; iterations: number; queries: number; documents: number; seconds: number }
      elapsed_seconds?: number
      remaining_seconds?: number
      effective_attempt_seconds?: number
      max_iterations?: number
      max_queries?: number
      max_documents?: number
      max_duration_seconds?: number
      iterations_used?: number
      queries_used?: number
      documents_used?: number
      remaining_iterations?: number
      remaining_queries?: number
      remaining_documents?: number
      extensions_used?: number
      max_budget_extensions?: number
    } | null
    sources_found: number
    termination?: string | null
    stop_reason: string
    limits_reached: string[]
    provider?: string | null
    continue_research_rounds: number
    max_continue_research_rounds: number
    can_continue_research: boolean
    continue_research_blocked_reason?: string | null
  }
  learning_events?: Array<{ event_type: string; job_id?: string | null; requirement_id?: string | null; at: string; message: string; metadata?: Record<string, unknown> }>
  verifier_diagnostics?: {
    invoked: number
    claims_returned: number
    claims_accepted?: number
    claims_rejected_invalid_quote?: number
    errors: string[]
  } | null
  limitations?: string[]
}
export type StageRetryRecord = {
  attempt: number; at: string; reason: string; provider?: string | null; model?: string | null
  failover_from?: string | null; truncated?: boolean
}
export type PipelineStageCheckpoint = {
  job_id: string; stage_id: string; status: StageStatus
  input_snapshot?: Record<string, unknown>; output_snapshot?: Record<string, unknown>
  validation_result?: Record<string, unknown>; retry_count: number
  retry_history: StageRetryRecord[]; provider?: string | null; model?: string | null
  token_usage?: Record<string, unknown>; items_processed: number; summary: string
  error_details?: Record<string, unknown> | null; started_at?: string | null; completed_at?: string | null
}
export type ProviderFailoverRecord = {
  at: string; stage_id: string; from_model_id: string; from_provider: string
  to_model_id: string; to_provider: string; error_category: string; reason: string; new_effective_context: number
}
export type ArchitectDesignStrategy = "automatic" | "economy" | "balanced" | "quality"
export type ArchitectConfiguration = {
  model_mode: "automatic" | "manual"
  count_mode: "automatic" | "manual"
  strategy: ArchitectDesignStrategy
  team_provider_id?: string | null
  role_model_ids?: Partial<Record<"root" | "manager" | "specialist", string>>
}
export type EffectiveArchitectConfiguration = Pick<ArchitectConfiguration, "model_mode" | "count_mode"> & {
  requested_strategy: ArchitectDesignStrategy
  strategy: Exclude<ArchitectDesignStrategy, "automatic">
  agent_limit: number
  suggested_agents: number | null
  scope_topics: number
  team_provider_id: string
  selected_agents: number
  model_decisions: Record<string, "manual_role" | "preferred" | "qualified_fit" | "missing">
}
export type ArchitectInput = {
  requirements: string; architect_model_id: string; preferred_model_id: string | null; max_agents?: number; budget: "balanced" | "low_cost"
  configuration?: ArchitectConfiguration
  learning?: { external_research: boolean; retain: boolean; use_memory?: boolean; analysis_mode?: "automatic" | "deterministic"; model_id: string | null; knowledge_mode?: "legacy" | "akaa"; research_mode?: ResearchMode | null; continuous_limits?: { duration_seconds?: number; iterations?: number; queries?: number; documents?: number } }
  learning_gate_override?: LearningGateOverride | null
}
export type GenerationDiagnostic = {stage?: string; repair_count?: number; budget_increased?: boolean; [field: string]: string | number | boolean | null | undefined}
export type ArchitectJob = {
  id: string; state: string; provider: string; model: string; created_at: string; deadline: string
  refresh_ms?: number; attempt: number; history: Array<{state: string; at: string; attempt: number; wait_seconds?: number; diagnostics?: GenerationDiagnostic}>
  result: SignedArchitectProposal | null; error: string | null; can_resume?: boolean; can_pause?: boolean; can_stop?: boolean; can_extend_budget?: boolean; can_override_gate?: boolean; can_continue_research?: boolean
  learning_enabled?: boolean; finished_at?: string | null
  failure?: {
    code: string; error_code?: string; operation?: string; category?: string; stage?: string
    provider?: string; model?: string; http_status?: number; retryable?: boolean
    finish_reason?: string; reasoning_present?: boolean; reasoning_tokens?: number; output_tokens?: number
    remediation?: string; settings_control?: string; settings_scope?: string; message?: string
  } | null
  stages?: PipelineStageCheckpoint[]; current_stage?: string | null; failed_stage?: string | null
  context_budget?: Record<string, unknown> | null; brief_consolidation?: Record<string, unknown> | null
  provider_failovers?: ProviderFailoverRecord[]; backend_confirmed?: boolean
  knowledge_sufficiency?: "READY" | "READY_WITH_GAPS" | "NOT_REQUIRED" | "BLOCKED" | "DISABLED"
  sufficiency_detail_status?: "SUFFICIENT" | "INSUFFICIENT" | "NOT_REQUIRED" | "BLOCKED" | "NEEDS_REVIEW" | "OVERRIDDEN_WITH_GAPS" | "DISABLED"
  gate_block_reason?: string
  missing_requirements?: MissingRequirementItem[]; critical_missing_ids?: string[]
  learning_gate_override?: { approved: boolean; reason: string; override_by?: string; override_at?: string } | null
  learning_gate_diagnostics?: LearningGateDiagnostics | null
  draft_status?: "validated" | "draft_with_gaps" | "draft_with_unresolved_gaps"
}
export type RuntimeControl = { section: string; default: number; low: number; high: number; unit: string
  en: string; th: string; help_en: string; help_th: string; value: number; source: string; restart_required?: boolean; layered_limit?: boolean; quota_ceilings?: Array<{scope:string; value:number}> }
export type ModelPreset = {
  schema_version: number; verified_at: string | null; bundled_stale: boolean; discovery_stale: boolean; discovered_at: string | null
  effective: {context?: number; input_limit?: number; completion?: number}
  bundled: {source: string; model: string; lifecycle: string; published_tiers: Array<[string, string, string, number]>; context_by_tier?: Array<[string,string]>} | null
  recommended: {provider_rpm: number; provider_concurrency: number; output_tokens: number; unknown_context_tokens: number}
  effective_sources?: Record<string,string>
  account_quota?: Record<string,number> | null
}
export type PolicyView = { scope: string; revision: number; overrides: Record<string, number>; controls: Record<string, RuntimeControl>; model_metadata?: ModelPreset | null; context_ceiling?: number | null }

export const api = {
  policyScopes: () => request<Array<{id: string; name: string}>>("/api/runtime-settings/scopes"),
  readPolicy: (scope: string) => request<PolicyView>(`/api/runtime-settings?scope=${encodeURIComponent(scope)}`),
  previewPolicy: (scope: string, revision: number, values: Record<string,number>) => request<PolicyView>(
    `/api/runtime-settings/preview?scope=${encodeURIComponent(scope)}`, {method:"POST", body:JSON.stringify({revision,values})}),
  savePolicy: (scope: string, revision: number, values: Record<string,number>) => request<PolicyView>(
    `/api/runtime-settings?scope=${encodeURIComponent(scope)}`, {method: "PUT", body: JSON.stringify({revision, values})}),
  submitArchitectJob: (payload: ArchitectInput, key: string, resumeFrom?: string): Promise<ArchitectJob> =>
    request<ArchitectJob>(`/api/architect/jobs?${new URLSearchParams({ submission: key, ...(resumeFrom ? { resume_from: resumeFrom } : {}) })}`,
      {method:"POST", body:JSON.stringify(payload)}),
  learningReadiness: () => request<LearningReadiness>("/api/architect/experience/readiness"),
  listExperience: (query = "") => request<ExperienceCase[]>(`/api/architect/experience?${new URLSearchParams({ query })}`),
  getExperience: (id: string) => request<ExperienceCase>(`/api/architect/experience/${encodeURIComponent(id)}`),
  importExperience: (treeId: string) => request<{ imported: number }>("/api/architect/experience/import", { method: "POST", body: JSON.stringify({ tree_ids: [treeId] }) }),
  updateExperience: (item: ExperienceCase, values: Partial<Pick<ExperienceCase, "rating" | "feedback" | "archived">>) =>
    request<ExperienceCase>(`/api/architect/experience/${encodeURIComponent(item.id)}`,
      { method: "PATCH", body: JSON.stringify({ expected_revision: item.revision, ...values }) }),
  reindexExperience: (id: string) => request<{ dimensions: number }>(`/api/architect/experience/${encodeURIComponent(id)}/reindex`, { method: "POST" }),
  deleteExperience: (id: string) => request<void>(`/api/architect/experience/${encodeURIComponent(id)}`, { method: "DELETE" }),
  knowledgeWorkspace: (query: string, offset: number, filters: Record<string, string> = {}) =>
    request<KnowledgeWorkspace>(`/api/architect/knowledge?${new URLSearchParams({ ...filters, query, offset: String(offset) })}`),
  knowledgeAudit: (id: string) => request<KnowledgeAudit>(`/api/architect/knowledge/audit/${encodeURIComponent(id)}`),
  archiveKnowledge: (id: string) => request<{ id: string; status: string }>(`/api/architect/knowledge/${encodeURIComponent(id)}`, { method: "PATCH" }),
  retrievalIndexing: () => request<RetrievalIndexing>("/api/runtime-settings/learning/indexing"),
  getExperiencePolicy: () => request<VersionedExperiencePolicy>("/api/runtime-settings/learning"),
  saveExperiencePolicy: (value: VersionedExperiencePolicy) => request<VersionedExperiencePolicy>("/api/runtime-settings/learning",
    { method: "PUT", body: JSON.stringify(value) }),
  saveLearningSearchKey: (braveApiKey: string) => request<{ brave_api_key_configured: boolean }>(
    "/api/runtime-settings/learning/search-credentials",
    { method: "PUT", body: JSON.stringify({ brave_api_key: braveApiKey }) },
  ),
  clearLearningSearchKey: () => request<{ brave_api_key_configured: boolean }>(
    "/api/runtime-settings/learning/search-credentials",
    { method: "DELETE" },
  ),
  architectJob: (id: string) => request<ArchitectJob>(`/api/architect/jobs/${encodeURIComponent(id)}`),
  architectJobStages: (id: string) => request<{ job_id: string; state: string; current_stage: string; failed_stage: string | null; backend_confirmed: boolean; knowledge_sufficiency?: string; missing_requirements?: MissingRequirementItem[]; critical_missing_ids?: string[]; stages: PipelineStageCheckpoint[] }>(`/api/architect/jobs/${encodeURIComponent(id)}/stages`),
  architectStageDetail: (id: string, stageId: string) => request<{ job_id: string; job_state: string; stage: PipelineStageCheckpoint; provider_failovers: ProviderFailoverRecord[] }>(`/api/architect/jobs/${encodeURIComponent(id)}/stages/${encodeURIComponent(stageId)}`),
  retryArchitectStage: (id: string, stageId: string, architectModelId?: string) => request<ArchitectJob>(
    `/api/architect/jobs/${encodeURIComponent(id)}/stages/${encodeURIComponent(stageId)}/retry`,
    { method: "POST", body: JSON.stringify(architectModelId ? { architect_model_id: architectModelId } : {}) }),
  resumeArchitectJob: (id: string, options?: { architect_model_id?: string | null; preferred_model_id?: string | null; learning_gate_override?: LearningGateOverride | null; continue_research?: boolean }) => request<ArchitectJob>(
    `/api/architect/jobs/${encodeURIComponent(id)}/resume`,
    { method: "POST", body: JSON.stringify(options ?? {}) }),
  pauseArchitectJob: (id: string) => request<ArchitectJob>(`/api/architect/jobs/${encodeURIComponent(id)}/pause`, { method: "POST" }),
  stopArchitectJob: (id: string) => request<ArchitectJob>(`/api/architect/jobs/${encodeURIComponent(id)}/stop`, { method: "POST" }),
  extendArchitectBudget: (id: string, options?: { extra_iterations?: number; extra_queries?: number; extra_documents?: number; extra_seconds?: number; research_mode?: ResearchMode | null; resume_now?: boolean }) => request<ArchitectJob>(
    `/api/architect/jobs/${encodeURIComponent(id)}/extend-budget`,
    { method: "POST", body: JSON.stringify(options ?? {}) }),
  reclassifyArchitectDomain: (id: string, payload: { primary_domain: string; display_name?: string; subdomains?: string[]; search_concepts?: string[]; excluded_contexts?: string[]; reason?: string; resume_research?: boolean }) => request<ArchitectJob>(
    `/api/architect/jobs/${encodeURIComponent(id)}/reclassify`,
    { method: "POST", body: JSON.stringify(payload) }),
  architectJobProposal: (id: string) => request<SignedArchitectProposal>(`/api/architect/jobs/${encodeURIComponent(id)}/proposal`),
  cancelArchitectJob: (id: string) => request<ArchitectJob>(`/api/architect/jobs/${encodeURIComponent(id)}/cancel`, {method:"POST"}),
  architectCatalog: () => request<ArchitectCatalog>("/api/architect/catalog"),
  generateTeam: (payload: ArchitectInput, signal: AbortSignal) =>
    request<SignedArchitectProposal>("/api/architect/proposals", { method: "POST", body: JSON.stringify(payload), signal }),
  saveArchitectDraft: (
    signed: SignedArchitectProposal,
    name: string,
    approved_tools: ArchitectToolApproval[],
    approved_tool_creations?: ApprovedToolCreation[],
  ) =>
    request<TreeDetail>("/api/architect/drafts", {
      method: "POST",
      body: JSON.stringify({
        ...signed,
        name,
        approved_tools,
        ...(approved_tool_creations?.length ? { approved_tool_creations } : {}),
      }),
    }),
  approveArchitectDraft: (tree: TreeDetail) =>
    request<TreeValidation>(`/api/architect/drafts/${encodeURIComponent(tree.id)}/approve`, {
      method: "POST", body: JSON.stringify({ expected_version_id: tree.current_version_id, expected_updated_at: tree.updated_at, reviewed: true }),
    }),
  reviewArchitectDraft: (id: string) => request<TreeValidation>(`/api/architect/drafts/${encodeURIComponent(id)}/review`),
  repairArchitectDraft: (tree: TreeDetail, choices: { waive_tool_requirements: string[]; waive_streaming_requirements: string[] }) =>
    request<TreeDetail>(`/api/architect/drafts/${encodeURIComponent(tree.id)}`, {
      method: "PATCH", body: JSON.stringify({ ...choices, expected_version_id: tree.current_version_id,
        expected_updated_at: tree.updated_at, resolve_missing_models: true }),
    }),
  chatHistory: (offset=0, query="", archived=false, treeId?:string) => request<ChatHistory>(`/api/workspace/chats?${new URLSearchParams({offset:String(offset), ...(query ? {query} : {}), ...(archived ? {archived:"true"} : {}), ...(treeId ? {tree_id:treeId} : {})})}`),
  createChatSession: (tree_id:string|null, assistant_model_id?:string|null) => request<ChatSession>("/api/workspace/chats",{method:"POST",body:JSON.stringify({tree_id,assistant_model_id})}),
  assistantModels: () => request<AssistantModels>("/api/workspace/chats/assistant-models"),
  saveAssistantPreference: (model_id:string|null) => request<{default_model_id:string|null}>("/api/workspace/chats/assistant-preference",{method:"PUT",body:JSON.stringify({model_id})}),
  updateAssistantModel: (id:string,model_id:string|null) => request<ChatSession>(`/api/workspace/chats/${id}/assistant-model`,{method:"PUT",body:JSON.stringify({model_id})}),
  cancelAssistant: (id:string,turn_id:string) => request<ChatSession>(`/api/workspace/chats/${id}/assistant-cancel`,{method:"POST",body:JSON.stringify({turn_id})}),
  submitClarifications: (id:string,requirement_version:number,answers:ClarificationAnswer[],request_id:string,language:string) =>
    request<ChatSession>(`/api/workspace/chats/${id}/clarifications`,{method:"POST",headers:{"Accept-Language":language},body:JSON.stringify({requirement_version,answers,request_id})}),
  handoffConversation: (id:string,requirement_version:number,architect_model_id:string,request_id:string,knowledge:ArchitectKnowledge) =>
    request<ArchitectJob>(`/api/workspace/chats/${id}/architect-handoff`,{method:"POST",body:JSON.stringify({requirement_version,architect_model_id,request_id,knowledge})}),
  authorizeTeamLifecycle: (session:string,scope:TeamLifecycleScope) =>
    request<TeamLifecycle>(`/api/workspace/chats/${session}/lifecycle`,{method:"POST",body:JSON.stringify(scope)}),
  getTeamLifecycle: (session:string,id:string) =>
    request<TeamLifecycle>(`/api/workspace/chats/${session}/lifecycle/${id}`),
  changeTeamLifecycle: (session:string,id:string,action:"approve"|"execute"|"cancel"|"retry",body?:LifecycleApproval,research=false,retryId?:string,disableKnowledge=false) =>
    request<TeamLifecycle>(`/api/workspace/chats/${session}/lifecycle/${id}/${action}?${new URLSearchParams({
      ...(research ? {continue_research:"true"} : {}),
      ...(disableKnowledge ? {disable_knowledge:"true"} : {}),
      ...(retryId ? {request_id:retryId} : {}),
    })}`,
      {method:"POST",...(body ? {body:JSON.stringify(body)} : {})}),
  switchConversationTeam: (id:string,tree_id:string|null,conversation_version:number) =>
    request<ChatSession>(`/api/workspace/chats/${id}/bound-team`,{method:"PUT",body:JSON.stringify({tree_id,conversation_version})}),
  getChatSession: (id:string) => request<ChatSession>(`/api/workspace/chats/${id}`),
  renameChatSession: (id:string, title:string) => request<{id:string;title:string}>(`/api/workspace/chats/${encodeURIComponent(id)}`, { method:"PATCH", body:JSON.stringify({title}) }),
  archiveChatSession: (id:string, archived:boolean) => request<{archived:boolean}>(`/api/workspace/chats/${encodeURIComponent(id)}/archive`, { method:"PUT", body:JSON.stringify({archived}) }),
  deleteChatSession: (id:string) => request<void>(`/api/workspace/chats/${encodeURIComponent(id)}`, { method:"DELETE" }),
  deleteChatSessions: (ids:string[]) => request<void>("/api/workspace/chats/manage/delete", { method:"POST", body:JSON.stringify({ids}) }),
  uploadChatFile: (id:string,file:File) => request<ChatUpload>(`/api/workspace/chats/${id}/uploads?filename=${encodeURIComponent(file.name)}`,{method:"POST",body:file,headers:{"Content-Type":"application/octet-stream"}}),
  uploadChatFileWithProgress: (id: string, file: File, progress: (percent: number) => void) => new Promise<ChatUpload>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open("POST", `/api/workspace/chats/${encodeURIComponent(id)}/uploads?filename=${encodeURIComponent(file.name)}`)
    xhr.responseType = "json"
    xhr.setRequestHeader("Content-Type", "application/octet-stream")
    xhr.upload.onprogress = event => { if (event.lengthComputable) progress(Math.floor(event.loaded / event.total * 100)) }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response?.id) resolve(xhr.response as ChatUpload)
      else {
        if (xhr.status === 401) window.dispatchEvent(new Event("studio-auth-expired"))
        reject(new ApiError("Attachment upload failed", xhr.status))
      }
    }
    xhr.onerror = xhr.onabort = () => reject(new ApiError("Attachment upload interrupted", 0))
    xhr.send(file)
  }),
  removeChatUpload: (id:string,file:string) => request<void>(`/api/workspace/chats/${id}/uploads/${file}`,{method:"DELETE"}),
  fetchChatUpload: async (id:string,file:string) => {const response=await fetch(`/api/workspace/chats/${id}/uploads/${file}`,{credentials:"same-origin"});if(!response.ok)throw new ApiError("Attachment download failed",response.status);return response.blob()},
  sendChatMessage: (id:string,text:string,execution_mode:ExecutionMode,request_id:string,upload_ids:string[]=[],retry_of_run_id?:string, assistant?:{retry_of_assistant_id?:string;share_attachments_with_cloud?:boolean}) => request<ChatSession>(`/api/workspace/chats/${id}/messages`,{method:"POST",body:JSON.stringify({text,execution_mode,request_id,upload_ids,retry_of_run_id,...assistant})}),
  studioHelp: (question:string,language:string) => request<{answer:string;topic:string|null;link:string|null}>("/api/studio-help",{method:"POST",body:JSON.stringify({question,language})}),
  workspaceCatalog: () => request<import("./workspace").WorkspaceCatalog>("/api/workspace/catalog"),
  submitChat: (treeId: string, input: string, mode: ExecutionMode) => request<{run_id: string}>("/api/workspace/studio/runs", {method:"POST", body:JSON.stringify({tree_id:treeId,input,execution_mode:mode})}),
  chatRun: (runId: string) => request<LiveRun>(`/api/workspace/studio/runs/${runId}`),
  chatRunEvents: (runId: string, after: number, signal: AbortSignal) => request<LiveEventPage>(
    `/api/workspace/studio/runs/${encodeURIComponent(runId)}/events?after=${after}&limit=200`, {signal}),
  chatResult: (runId: string) => request<{final_output:unknown;final_status:string|null}>(`/api/workspace/studio/runs/${runId}/result`),
  fetchChatAttachment: async (runId:string, artifactId:string) => {
    const response=await fetch(`/api/workspace/studio/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(artifactId)}`,{credentials:"same-origin"})
    if(!response.ok) throw new ApiError("File is unavailable",response.status)
    return response.blob()
  },
  cancelChat: (runId: string) => request<{status:LiveRunStatus}>(`/api/workspace/studio/runs/${runId}/cancel`, {method:"POST"}),
  integrationConfig: () => request<{ public_origin: string | null }>("/api/auth/integration-config"),
  listWebhooks: (treeId: string) => request<WebhookIntegration[]>(`/api/trees/${treeId}/webhooks`),
  createWebhook: (treeId: string, name: string) => request<WebhookIntegration & { secret: string }>(`/api/trees/${treeId}/webhooks`, { method: "POST", body: JSON.stringify({ name }) }),
  updateWebhook: (treeId: string, id: string, enabled: boolean) => request<WebhookIntegration>(`/api/trees/${treeId}/webhooks/${id}`, { method: "PATCH", body: JSON.stringify({ enabled }) }),
  rotateWebhook: (treeId: string, id: string) => request<WebhookIntegration & { secret: string }>(`/api/trees/${treeId}/webhooks/${id}/rotate`, { method: "POST" }),
  deleteWebhook: (treeId: string, id: string) => request<void>(`/api/trees/${treeId}/webhooks/${id}`, { method: "DELETE" }),
  login: (username: string, password: string) => request<StudioUser>("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  me: () => request<StudioUser>("/api/auth/me"),
  account: () => request<AccountInfo>("/api/auth/account"),
  updateProfile: (display_name: string | null) => request<StudioUser>("/api/auth/account", {
    method: "PATCH", body: JSON.stringify({ display_name }),
  }),
  myDashboard: () => request<MyDashboard>("/api/dashboard/me"),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) => request<StudioUser>("/api/auth/change-password", { method: "POST", body: JSON.stringify({ current_password, new_password }) }),
  listUsers: () => request<StudioUser[]>("/api/users"),
  listSecurityEvents: (filters: SecurityEventFilters = {}) => {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== "") params.set(key, String(value))
    return request<SecurityEventPage>(`/api/security-events${params.size ? `?${params}` : ""}`)
  },
  accessProfiles: () => request<{ profiles: AccessProfileOption[] }>("/api/users/access-profiles"),
  createUser: (payload: { username: string; password: string; is_admin: boolean; permissions: Permission[]; allowed_tree_ids: string[]; tree_access_mode: TreeAccessMode; access_profile?: AccessProfile }) => request<StudioUser>("/api/users", { method: "POST", body: JSON.stringify(payload) }),
  updateUser: (id: string, payload: { is_admin?: boolean; is_active?: boolean; permissions?: Permission[]; allowed_tree_ids?: string[]; tree_access_mode?: TreeAccessMode; access_profile?: AccessProfile }) => request<StudioUser>(`/api/users/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
  resetUserPassword: (id: string, password: string) => request<void>(`/api/users/${id}/reset-password`, { method: "POST", body: JSON.stringify({ password }) }),
  deleteUser: (id: string) => request<void>(`/api/users/${id}`, { method: "DELETE" }),
  myTrees: () => request<TreeListItem[]>("/api/me/trees"),
  listTokens: () => request<ApiToken[]>("/api/auth/tokens"),
  createToken: (name: string) => request<ApiToken & { token: string }>("/api/auth/tokens", { method: "POST", body: JSON.stringify({ name }) }),
  revokeToken: (id: string) => request<void>(`/api/auth/tokens/${id}`, { method: "DELETE" }),
  listSecrets: () => request<Secret[]>("/api/secrets"),
  replaceSecret: (id: string, value: string, expected_updated_at: string) =>
    request<Secret>(`/api/secrets/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ value, expected_updated_at }) }),
  createSecret: (payload: { name: string; secret_type: string; value: string }) =>
    request<Secret>("/api/secrets", { method: "POST", body: JSON.stringify(payload) }),
  deleteSecret: (id: string) => request<void>(`/api/secrets/${id}`, { method: "DELETE" }),
  getSecretDependencies: (id: string) => request<ResourceDependencies>(`/api/secrets/${id}/dependencies`),

  listProviders: () => request<ProviderConnection[]>("/api/providers"),
  createProvider: (payload: ProviderPayload) =>
    request<ProviderConnection>("/api/providers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProvider: (id: string, payload: Partial<ProviderPayload> & { enabled?: boolean }) =>
    request<ProviderConnection>(`/api/providers/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteProvider: (id: string) =>
    request<void>(`/api/providers/${id}`, { method: "DELETE" }),
  getProviderDependencies: (id: string) => request<ResourceDependencies>(`/api/providers/${id}/dependencies`),
  getProvider: (id: string) => request<ProviderConnection>(`/api/providers/${id}`),
  testProvider: (id: string) =>
    request<ProviderConnection>(`/api/providers/${id}/test`, { method: "POST" }),
  discoverModels: (id: string) =>
    request<DiscoveryResponse>(`/api/providers/${id}/discover-models`, { method: "POST" }),
  discoverModelCatalog: (id: string) =>
    request<DiscoveryResponse>(`/api/providers/${id}/discover-catalog`, { method: "POST" }),
  startProviderQualification: (id: string) => request<void>(`/api/providers/${id}/qualification/start`, { method: "POST" }),
  stopProviderQualification: (id: string) => request<void>(`/api/providers/${id}/qualification/stop`, { method: "POST" }),
  verifyProviderModel: verifyInBackground,
  qualificationJob: (id:string) => request<QualificationJob|null>(`/api/providers/${id}/qualification/job`),
  onboardProvider: (id:string, validate=true) => request<QualificationJob>(`/api/providers/${id}/qualification/onboard?validate_connection=${validate}`, {method:"POST"}),
  pauseProviderQualification: (id:string) => request<void>(`/api/providers/${id}/qualification/pause`, {method:"POST"}),
  resumeProviderQualification: (id:string) => request<QualificationJob>(`/api/providers/${id}/qualification/resume`, {method:"POST"}),
  listModels: (id: string, includeUnusable = false) => request<ProviderModel[]>(`/api/providers/${id}/models${includeUnusable ? "?include_unusable=true" : ""}`),
  getDashboardSummary: () => request<DashboardSummary>("/api/dashboard/summary"),
  getOperationalSnapshot: (signal?: AbortSignal, hours = "24") => request<OperationalSnapshot>(`/api/system-health/monitor?${new URLSearchParams({ hours })}`, { signal }),
  getSystemHealth: () => request<SystemHealth>("/api/system-health"),

  listTrees: () => request<TreeListItem[]>("/api/trees"),
  getTree: (id: string, signal?: AbortSignal) => request<TreeDetail>(`/api/trees/${id}`, { signal }),
  previewTreeDraft: (payload: TreeDraftPayload, treeId?: string) =>
    request<TreeValidation>(`/api/trees/validate-draft${treeId ? `?tree_id=${encodeURIComponent(treeId)}` : ""}`, {
      method: "POST", body: JSON.stringify(payload),
    }),
  createTree: (payload: TreeDraftPayload) =>
    request<TreeDetail>("/api/trees", { method: "POST", body: JSON.stringify(payload) }),
  saveTreeDraft: (id: string, payload: TreeDraftPayload) =>
    request<TreeDetail>(`/api/trees/${id}/version`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  replaceReadyTree: (id: string, payload: TreeDraftPayload, asDraft = false) =>
    request<TreeDetail>(`/api/trees/${id}/configuration${asDraft ? "?as_draft=true" : ""}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteTree: (id: string) => request<void>(`/api/trees/${id}`, { method: "DELETE" }),
  duplicateTree: (id: string, name?: string) =>
    request<TreeDetail>(`/api/trees/${encodeURIComponent(id)}/duplicate${name ? `?name=${encodeURIComponent(name)}` : ""}`, {
      method: "POST",
    }),
  listTemplates: () => request<TreeTemplate[]>("/api/templates"),
  getTemplate: (id: string) => request<TreeTemplate>(`/api/templates/${id}`),
  updateTemplate: (id: string, payload: Partial<TemplateMetadataPayload>) => request<TreeTemplate>(`/api/templates/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteTemplate: (id: string) => request<void>(`/api/templates/${id}`, { method: "DELETE" }),
  getTemplateDraft: (id: string) => request<TemplateDraft>(`/api/templates/${id}/draft`),
  previewTemplateDraft: (id: string, draft: TemplateDraft) => request<TreeValidation>(`/api/templates/${id}/validate-draft`, { method: "POST", body: JSON.stringify(draft) }),
  instantiateTemplate: (id: string, name?: string, draft?: TemplateDraft) => request<TreeDetail>(`/api/templates/${id}/instantiate`, { method: "POST", body: JSON.stringify({ ...(name ? { name } : {}), ...draft }) }),
  saveTreeAsTemplate: (id: string, payload: TemplateMetadataPayload) => request<TreeTemplate>(`/api/trees/${id}/save-as-template`, { method: "POST", body: JSON.stringify(payload) }),
  getTemplateSetup: (id: string) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup`),
  createTemplateAgent: (id: string, payload: { agent_type: "manager" | "specialist"; parent_agent_id: string; name: string }) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup/agents`, { method: "POST", body: JSON.stringify(payload) }),
  updateTemplateAgent: (id: string, agentId: string, payload: { name: string; description: string; capabilities: string[]; system_instruction: string | null; provider_connection_id: string | null; model_id: string | null }) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup/agents/${agentId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  updateTemplateAgentTools: (id: string, agentId: string, toolIds: string[]) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup/agents/${agentId}/tools`, { method: "PUT", body: JSON.stringify({ tool_ids: toolIds }) }),
  bindTemplateAgentModel: (id: string, agentId: string, payload: { provider_connection_id: string | null; model_id: string | null }) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup/agents/${agentId}/model`, { method: "PATCH", body: JSON.stringify(payload) }),
  applyTemplateDefault: (id: string, payload: { provider_connection_id: string | null; model_id: string | null }) => request<TemplateSetupRead>(`/api/trees/${id}/template-setup/apply-default`, { method: "POST", body: JSON.stringify(payload) }),
  resolveTemplateRequirement: (packageId: string, payload: { tree_id: string; requirement_id: string; agent_id?: string; setup?: ToolPackageSetup; selected_tools?: string[] }) => request<TemplateSetupRead>(`/api/tool-catalog/${packageId}/resolve-requirement`, { method: "POST", body: JSON.stringify(payload) }),
  resolveAllRequiredTemplateTools: (treeId: string) => request<TemplateSetupRead>("/api/tool-catalog/resolve-required", { method: "POST", body: JSON.stringify({ tree_id: treeId }) }),
  validateTree: (id: string, markReady = false) =>
    request<TreeValidation>(`/api/trees/${id}/validate?mark_ready=${markReady}`, { method: "POST" }),
  listTools: () => request<ToolConnection[]>("/api/tools"),
  listToolCatalog: () => request<ToolPackage[]>("/api/tool-catalog"),
  testToolPackage: (id: string, payload: ToolPackageSetup) => request<{ success: boolean; message: string }>(`/api/tool-catalog/${id}/test`, { method: "POST", body: JSON.stringify(payload) }),
  createToolFromPackage: (id: string, payload: ToolPackageSetup) => request<{ tool: ToolConnection; message: string }>(`/api/tool-catalog/${id}/create`, { method: "POST", body: JSON.stringify(payload) }),
  getTool: (id: string) => request<ToolConnection>(`/api/tools/${id}`),
  createTool: (payload: ToolPayload) => request<ToolConnection>("/api/tools", {
    method: "POST", body: JSON.stringify(payload),
  }),
  updateTool: (id: string, payload: Partial<ToolPayload> & { selected_tools?: string[] }) =>
    request<ToolConnection>(`/api/tools/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteTool: (id: string) => request<void>(`/api/tools/${id}`, { method: "DELETE" }),
  getToolDependencies: (id: string) => request<ResourceDependencies>(`/api/tools/${id}/dependencies`),
  testTool: (id: string) => request<{ tool: ToolConnection; message: string }>(`/api/tools/${id}/test`, { method: "POST" }),
  discoverTool: (id: string) => request<{ tool: ToolConnection; tools: DiscoveredTool[] }>(`/api/tools/${id}/discover`, { method: "POST" }),
  executeTool: (id: string, payload: { arguments: Record<string, unknown>; tool_name?: string }) =>
    request<ToolExecution>(`/api/tools/${id}/test-execute`, { method: "POST", body: JSON.stringify(payload) }),
  getToolAssignments: (id: string) => request<{ assignments: ToolAssignmentInfo[] }>(`/api/tools/${id}/assignments`),
  updateToolAssignments: (id: string, agentIds: string[]) => request<{ assignments: ToolAssignmentInfo[] }>(`/api/tools/${id}/assignments`, {
    method: "PUT", body: JSON.stringify({ agent_ids: agentIds }),
  }),
  listCapabilities: (query = "") =>
    request<CapabilityCatalogItem[]>(`/api/capabilities${query ? `?q=${encodeURIComponent(query)}` : ""}`),
  suggestCapabilities: (payload: CapabilitySuggestionPayload) =>
    request<{ suggestions: CapabilitySuggestion[] }>("/api/capabilities/suggest", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  testRun: (treeId: string, input: Record<string, unknown>) =>
    request<RunDetail>(`/api/trees/${treeId}/test-run`, {
      method: "POST",
      body: JSON.stringify({ input }),
    }),
  invokeTree: (treeId: string, input: Record<string, unknown>, metadata: Record<string, unknown> = {}) =>
    request<RunDetail>(`/api/runtime/trees/${treeId}/invoke`, {
      method: "POST",
      body: JSON.stringify({ input, metadata }),
    }),
  listDestinations: (treeId: string) => request<ResultDestination[]>(`/api/trees/${treeId}/destinations`),
  createDestination: (treeId: string, payload: Omit<ResultDestination, "id" | "tree_id" | "created_at" | "updated_at">) =>
    request<ResultDestination>(`/api/trees/${treeId}/destinations`, { method: "POST", body: JSON.stringify(payload) }),
  updateDestination: (treeId: string, destinationId: string, payload: Omit<ResultDestination, "id" | "tree_id" | "created_at" | "updated_at">) =>
    request<ResultDestination>(`/api/trees/${treeId}/destinations/${destinationId}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteDestination: (treeId: string, destinationId: string) =>
    request<void>(`/api/trees/${treeId}/destinations/${destinationId}`, { method: "DELETE" }),
  testDestination: (treeId: string, destinationId: string) =>
    request<{ success: boolean; message: string }>(`/api/trees/${treeId}/destinations/${destinationId}/test`, { method: "POST" }),
  listRuns: (filters: { status?: RunStatus; treeId?: string } = {}) => {
    const query = new URLSearchParams()
    if (filters.status) query.set("status", filters.status)
    if (filters.treeId) query.set("tree_id", filters.treeId)
    return request<Run[]>(`/api/runs${query.size ? `?${query}` : ""}`)
  },
  listRunPage: (query: URLSearchParams, signal?: AbortSignal) => request<{ items: Run[]; total: number; page: number; page_size: number }>(`/api/runs?${query}`, { signal }),
  getTreeVersion: (treeId: string, versionId: string, signal?: AbortSignal) => request<TreeVersion>(`/api/trees/${treeId}/version?version_id=${encodeURIComponent(versionId)}`, { signal }),
  listTreeRuns: (treeId: string) => request<Run[]>(`/api/trees/${treeId}/runs`),
  getTreeLive: (treeId: string) => request<TreeLive>(`/api/trees/${treeId}/live`),
  getRun: (runId: string) => request<RunDetail>(`/api/runs/${runId}`),
  getRunTrace: (runId: string) => request<TraceEvent[]>(`/api/runs/${runId}/trace`),
  submitLiveRun: (treeId: string, input: string, executionMode: ExecutionMode = "fast") => request<{ run_id: string }>("/api/studio/runs", {
    method: "POST", body: JSON.stringify({ tree_id: treeId, input, execution_mode: executionMode }),
  }),
  getLiveRun: (runId: string, signal?: AbortSignal) => request<LiveRun>(`/api/studio/runs/${runId}`, { signal }),
  getLiveEvents: (runId: string, after: number, signal?: AbortSignal) => request<LiveEventPage>(`/api/studio/runs/${runId}/events?after=${after}&limit=500`, { signal }),
  getLiveArtifacts: (runId: string) => request<{ artifacts: LiveArtifact[] }>(`/api/studio/runs/${runId}/artifacts`),
  getLiveResult: (runId: string) => request<{ final_output: unknown; final_status: string | null }>(`/api/studio/runs/${runId}/result`),
  cancelLiveRun: (runId: string) => request<{ status: LiveRunStatus }>(`/api/studio/runs/${runId}/cancel`, { method: "POST" }),
  fetchLiveArtifact: async (runId: string, artifactId: string) => {
    const response = await fetch(`/api/studio/runs/${runId}/artifacts/${artifactId}`, { credentials: "same-origin" })
    if (!response.ok) throw new ApiError(`Artifact unavailable (${response.status})`, response.status)
    return response.blob()
  },
}
