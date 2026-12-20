import { render, screen, within } from "@testing-library/react"
import { beforeEach, expect, it } from "vitest"
import i18n from "@/i18n"
import type { ArchitectLearningEvidence } from "@/lib/api"
import { LearningEvidence, relevancePercent } from "./learning-evidence"

beforeEach(async () => { await i18n.changeLanguage("en") })

it("formats only bounded scores without changing stored precision", () => {
  expect(relevancePercent(.7579, "en", 2)).toBe("75.79%")
  expect(relevancePercent(.7579, "en")).toBe("75.8%")
  expect(relevancePercent(0, "en")).toBe("0.0%")
  expect(relevancePercent(1, "en")).toBe("100.0%")
  for (const value of [-.01, 1.01, NaN, Infinity, null, undefined]) expect(relevancePercent(value, "en")).toBeUndefined()
})

const evidence: ArchitectLearningEvidence = {
  schema_version: 3, analysis: "deterministic", retrieval: "semantic_hybrid", decision: "partial", research: "completed",
  candidate_count: 2, rejected_count: 1, selected_case_ids: ["a"], matches: [],
  selected_cases: [{ id: "a", title: "Selected network plan", score: .7579, score_kind: "hybrid_relevance", evidence: "approved", reasons: ["category_match"] }],
  rejected: [{ id: "b", title: "Ineligible candidate", score: .97, score_kind: "semantic_similarity", evidence: "rejected", reasons: ["domain_mismatch"] }],
  thresholds: { sufficient: .66, partial: .33, partial_with_facets: .29, candidate_limit: 240 },
  queries_attempted: 1, documents_attempted: 2, included_source_hashes: ["sent"],
  research_trace: { provider: "SearXNG", queries: [{ query: "network capacity review", outcome: "completed", discoveries: 3 }],
    pages: [{ title: "Unreadable result", query: "network capacity review", domain: "example.org", outcome: "fetch_failed", source_hash: null }],
    discovered: 3, extracted: 1, limits_reached: ["pages"], service_error: null },
  sources: [{title:"Capacity source", url:"https://example.org/capacity", query:"network capacity review", content_hash:"sent", retrieved_at:"2026-12-05T09:00:00Z", reliability:"public", excerpt:"Measure peak demand."},
    {title:"Saved reference", url:"https://example.org/saved", query:"earlier query", content_hash:"stored", retrieved_at:"2026-12-01T09:00:00Z", reliability:"public", excerpt:"Review traffic forecasts."}],
  adaptation: [], limitations: [], elapsed_ms: 1200,
}

it("separates relevance, explicit rejection, partial research, and sources sent", () => {
  render(<LearningEvidence evidence={evidence} />)
  expect(screen.getByRole("heading", { name: "Self-Learning Intelligence" })).toBeVisible()
  expect(screen.getAllByText("Score details", { exact: true, selector: "summary" })).toHaveLength(2)
  expect(screen.getByText(/domain differs from this brief/)).toBeInTheDocument()
  expect(screen.getByText(/Semantic similarity/i, { selector: ".learning-score-label" })).toBeInTheDocument()
  const research = within(screen.getByRole("region", { name: "External research" }))
  expect(research.getByText(/Some sources were found/)).toBeVisible()
  expect(research.getByText("network capacity review", {selector: "strong"})).toBeVisible()
  expect(research.getByRole("link", { name: "Capacity source" })).toHaveAttribute("href", "https://example.org/capacity")
  expect(research.getByText("Extracted · Not sent")).toBeVisible()
  expect(research.queryByRole("link", { name: "Open Learning Settings" })).toBeNull()
})

it("explains missing historical metadata and does not relabel an untyped score", () => {
  const legacy: ArchitectLearningEvidence = { ...evidence, schema_version: 1, research_trace: null,
    selected_cases: null, selected_case_ids: undefined, thresholds: null,
    matches: [{id:"legacy",title:"Legacy match",score:.7579,evidence:"approved",reasons:[]}] }
  render(<LearningEvidence evidence={legacy} />)
  expect(screen.getByText(/older record only preserves queries/)).toBeInTheDocument()
  expect(screen.getByText(/score method or a valid percentage was not recorded/)).toBeInTheDocument()
  expect(screen.queryByText("75.8%")).toBeNull()
  expect(screen.getAllByLabelText("Not recorded").length).toBeGreaterThan(0)
})

it.each([
  ["not_needed", null, "Internal experience provided sufficient evidence."],
  ["user_disabled", null, "Public research was not authorized for this request"],
  ["admin_disabled", null, "Public research is disabled in Studio settings"],
  ["budget_exhausted", null, "Research reached its time or page limit"],
  ["unavailable", "unreachable", "The configured search service did not respond."],
  ["unavailable", "search_failed", "A search request failed."],
  ["completed", null, "Research returned sources that could be used."],
] as const)("shows the research outcome for %s and %s", (research, service_error, message) => {
  const trace = evidence.research_trace!
  render(<LearningEvidence evidence={{ ...evidence, research, sources: research === "completed" ? evidence.sources : [],
    research_trace: { ...trace, limits_reached: [], service_error } }} />)
  expect(within(screen.getByRole("region", { name: "External research" })).getByText(content => content.includes(message))).toBeVisible()
})
