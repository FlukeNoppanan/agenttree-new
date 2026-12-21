import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { AuthProvider } from "@/auth"
import i18n from "@/i18n"
import { ChatTeamLifecycle } from "@/components/chat-team-lifecycle"
import { ChatFirstBridge } from "@/components/chat-first/context"
import { KnowledgeIntelligence } from "@/components/knowledge-intelligence"
import { LoginPage } from "@/pages/auth-pages"
import { api, ApiError } from "@/lib/api"

function wrapChatFirst(ui: React.ReactNode, openSettings = vi.fn()) {
  return (
    <MemoryRouter>
      <ChatFirstBridge.Provider
        value={{
          hasTopBarHost: true,
          modelControl: null,
          setModelControl: vi.fn(),
          chatMenuControl: null,
          setChatMenuControl: vi.fn(),
          topBarAction: null,
          setTopBarAction: vi.fn(),
          bumpHistory: vi.fn(),
          historyVersion: 0,
          openSettings,
        }}
      >
        {ui}
      </ChatFirstBridge.Provider>
    </MemoryRouter>
  )
}

describe("E2E Bugfix Sprint frontend regressions (H2, H6, M3, L1)", () => {
  beforeEach(async () => { await i18n.changeLanguage("en") })
  afterEach(() => vi.restoreAllMocks())
  it("H2: shows 1-click Proceed without external knowledge and Open Learning Settings when knowledge gate blocks", async () => {
    const update = vi.fn().mockResolvedValue(undefined)
    const openSettings = vi.fn()
    render(
      wrapChatFirst(
        <ChatTeamLifecycle
          version={1}
          canCreate
          boundTeam={false}
          privateFiles={false}
          ready
          mode="fast"
          busy={false}
          lifecycle={{
            id: "lc-1",
            requirement_version: 1,
            state: "BLOCKED",
            phase: "BLOCKED",
            error_code: "LIFECYCLE_KNOWLEDGE_GATE",
            cancel_requested: false,
            can_retry: false,
            can_continue_research: false,
            team_id: null,
            team_version_id: null,
            run_id: null,
            architect_job_id: null,
            architect_stage: "knowledge_sufficiency",
            details: null,
            preview: null,
            knowledge_status: null,
            gate_reason: null,
            missing_requirements: [],
          }}
          authorize={vi.fn()}
          update={update}
        />,
        openSettings,
      ),
    )

    const proceedBtn = screen.getByRole("button", { name: /Proceed without external knowledge/i })
    const learningBtn = screen.getByRole("button", { name: /Open Learning Settings/i })
    fireEvent.click(proceedBtn)
    await waitFor(() => expect(update).toHaveBeenCalledWith("retry", undefined, false, true))
    fireEvent.click(learningBtn)
    expect(openSettings).toHaveBeenCalledWith("learning")
  })

  it("H6: surfaces Configure Provider Quota CTA opening Runtime Settings on 409 LIFECYCLE_BILLING_LIMIT", async () => {
    const openSettings = vi.fn()
    const authorize = vi.fn().mockRejectedValue(
      new ApiError("Configure a Provider token quota before authorizing billable Models.", 409, "LIFECYCLE_BILLING_LIMIT"),
    )
    render(
      wrapChatFirst(
        <ChatTeamLifecycle
          version={1}
          canCreate={false}
          boundTeam
          privateFiles={false}
          ready
          mode="fast"
          busy={false}
          lifecycle={null}
          authorize={authorize}
          update={vi.fn()}
        />,
        openSettings,
      ),
    )

    fireEvent.click(screen.getByRole("button", { name: /Use the bound team/i }))
    fireEvent.click(screen.getByRole("button", { name: /Authorize|Approve|Confirm|Start/i }))
    const quotaBtn = await screen.findByRole("button", { name: /Configure Provider Quota/i })
    fireEvent.click(quotaBtn)
    expect(openSettings).toHaveBeenCalledWith("runtime")
  })

  it("M3: shows concise setup hint in Knowledge Base empty state when research/embedding is disabled", async () => {
    const openSettings = vi.fn()
    vi.spyOn(api, "knowledgeWorkspace").mockResolvedValue({
      items: [],
      patterns: [],
      readiness: [],
      activity: [],
      overview: {
        experiences: 7,
        patterns: 0,
        verified: 0,
        sources: 0,
        domains: 0,
        reused: 0,
        external_sessions: 0,
        pending: 0,
        sample_limited: false,
        origin_distribution: {},
        growth: [],
        sessions: [],
        outcomes: {},
      },
      has_more: { knowledge: false, patterns: false, activity: false },
    })
    vi.spyOn(api, "learningReadiness").mockResolvedValue({
      memory_enabled: true,
      research_enabled: false,
      native_vector: true,
      search: "unconfigured",
      embedding_model: null,
      embedding_available: false,
    })

    render(wrapChatFirst(<KnowledgeIntelligence view="knowledge" />, openSettings))
    const btn = await screen.findByRole("button", { name: /Open Learning Settings/i })
    fireEvent.click(btn)
    expect(openSettings).toHaveBeenCalledWith("learning")
  })

  it("L1: Login submit button has explicit type='submit' attribute", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new ApiError("Unauthorized", 401))
    render(
      <AuthProvider>
        <MemoryRouter>
          <LoginPage />
        </MemoryRouter>
      </AuthProvider>,
    )
    const submitBtn = await screen.findByRole("button", { name: /Sign in/i })
    expect(submitBtn).toHaveAttribute("type", "submit")
  })
})
