import { readFileSync } from "node:fs"
import { resolve } from "node:path"
import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { AuthProvider } from "@/auth"
import { ChatFirstBridge, type ChatFirstBridgeValue } from "@/components/chat-first/context"
import {
  buildInitialToolDecisions,
  ProposedToolsApprovalPanel,
} from "@/components/tools/proposed-tools-approval-panel"
import { LearningResearchWorkspace } from "@/components/tree/learning-research-workspace"
import i18n from "@/i18n"
import { api, type ArchitectJob, type LearningGateDiagnostics, type ProposedToolCreation } from "@/lib/api"
import { LoginPage } from "@/pages/auth-pages"

const singleTool: ProposedToolCreation = {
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

const secondTool: ProposedToolCreation = {
  proposal_tool_id: "install:artifact-output",
  action: "install_catalog_package",
  name: "Artifact Output",
  tool_type: "artifact",
  description: "Create run artifacts",
  reason: "Required for markdown report",
  risk_level: "read_only",
  target_agent_ids: ["agent-spec-1"],
  catalog_package_id: "artifact-output",
  draft_config: {},
  requires_secret: false,
  needs_setup: false,
}

function BridgeWrapper({ children }: { children: React.ReactNode }) {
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
    openSettings: noop,
  }
  return (
    <MemoryRouter>
      <ChatFirstBridge.Provider value={value}>{children}</ChatFirstBridge.Provider>
    </MemoryRouter>
  )
}

describe("Dot Overnight UX Polish Fixes (4 items)", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en")
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("Fix 1: renders spaced singular/plural tool count in EN and Thai in ProposedToolsApprovalPanel", async () => {
    const { rerender } = render(
      <BridgeWrapper>
        <ProposedToolsApprovalPanel
          proposedTools={[singleTool]}
          decisions={buildInitialToolDecisions([singleTool])}
          onDecisionChange={() => {}}
        />
      </BridgeWrapper>,
    )
    expect(screen.getByTestId("proposed-tools-count-badge")).toHaveTextContent(/^1 tool$/)

    rerender(
      <BridgeWrapper>
        <ProposedToolsApprovalPanel
          proposedTools={[singleTool, secondTool]}
          decisions={buildInitialToolDecisions([singleTool, secondTool])}
          onDecisionChange={() => {}}
        />
      </BridgeWrapper>,
    )
    expect(screen.getByTestId("proposed-tools-count-badge")).toHaveTextContent(/^2 tools$/)

    await i18n.changeLanguage("th")
    rerender(
      <BridgeWrapper>
        <ProposedToolsApprovalPanel
          proposedTools={[singleTool]}
          decisions={buildInitialToolDecisions([singleTool])}
          onDecisionChange={() => {}}
        />
      </BridgeWrapper>,
    )
    expect(screen.getByTestId("proposed-tools-count-badge")).toHaveTextContent(/^1 เครื่องมือ$/)

    rerender(
      <BridgeWrapper>
        <ProposedToolsApprovalPanel
          proposedTools={[singleTool, secondTool]}
          decisions={buildInitialToolDecisions([singleTool, secondTool])}
          onDecisionChange={() => {}}
        />
      </BridgeWrapper>,
    )
    expect(screen.getByTestId("proposed-tools-count-badge")).toHaveTextContent(/^2 เครื่องมือ$/)
  })

  it("Fix 2: renders localized Thai evidence disposition badges on LearningResearchWorkspace (no English Retrieved/Accepted/Rejected/Pending/Insufficient)", async () => {
    await i18n.changeLanguage("th")
    const gateDiag: LearningGateDiagnostics = {
      sufficiency_status: "BLOCKED",
      coverage: 0,
      threshold: 90,
      evidence_counts: {
        retrieved: 8,
        evaluated: 6,
        accepted: 1,
        rejected: 4,
        pending: 2,
        insufficient: 1,
        expired: 0,
        ineligible: 0,
        unmapped: 0,
        evaluation_error: 0,
        missing_requirements: 2,
      },
      requirement_sufficiency: [],
      missing_requirements: [],
      critical_missing_ids: [],
      discovered_evidence: [],
      research: {
        mode: "standard",
        iterations_count: 2,
        queries: [],
        sources_found: 8,
        stop_reason: "no_progress",
        limits_reached: [],
        continue_research_rounds: 0,
        max_continue_research_rounds: 3,
        can_continue_research: true,
      },
    }
    const blockedJob: ArchitectJob = {
      id: "job-th-1",
      state: "blocked",
      attempt: 1,
      model: "qwen3-fast-32k:latest",
      provider: "ollama",
      created_at: "2026-12-27T00:00:00Z",
      deadline: "2026-12-27T00:10:00Z",
      history: [],
      result: null,
      error: null,
      learning_gate_diagnostics: gateDiag,
    }
    const { container } = render(
      <LearningResearchWorkspace
        job={blockedJob}
        gateDiag={gateDiag}
        isRunning={false}
      />,
    )
    const breakdown = screen.getByLabelText("รายละเอียดการจำแนกหลักฐาน")
    expect(breakdown).toHaveTextContent("ดึงมาแล้ว: 8")
    expect(breakdown).toHaveTextContent("ผ่านเกณฑ์: 1")
    expect(breakdown).toHaveTextContent("ไม่ผ่านเกณฑ์: 4")
    expect(breakdown).toHaveTextContent("รอตรวจ: 2")
    expect(breakdown).toHaveTextContent("หลักฐานไม่พอ: 1")
    expect(container.textContent).not.toMatch(/\b(Retrieved|Accepted|Rejected|Pending|Insufficient)\b/)
  })

  it("Fix 3: keeps chat sidebar history title and date separated via flex gap and non-shrinking date styles", () => {
    const css = readFileSync(resolve(process.cwd(), "src/components/chat-first/tokens.css"), "utf8")
    const layoutTsx = readFileSync(resolve(process.cwd(), "src/components/chat-first/layout.tsx"), "utf8")
    expect(css).toMatch(/\.cf-history-item\s*\{[^}]*display:\s*flex;[^}]*justify-content:\s*space-between;[^}]*gap:\s*\.?5rem/)
    expect(css).toMatch(/\.cf-history-item-title\s*\{[^}]*min-width:\s*0;[^}]*overflow:\s*hidden;[^}]*text-overflow:\s*ellipsis/)
    expect(css).toMatch(/\.cf-history-item-date\s*\{[^}]*flex-shrink:\s*0;[^}]*white-space:\s*nowrap/)
    expect(layoutTsx).toContain('className="cf-history-item-title"')
    expect(layoutTsx).toContain('className="cf-history-item-date"')
  })

  it("Fix 4: displays Thai empty-field validation alert on LoginPage without native English popup", async () => {
    await i18n.changeLanguage("th")
    vi.spyOn(api, "me").mockRejectedValue(new Error("401"))
    const loginSpy = vi.spyOn(api, "login")

    const { container } = render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/login"]}>
          <Routes>
            <Route path="login" element={<LoginPage />} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>,
    )

    const submitBtn = await screen.findByRole("button", { name: "เข้าสู่ระบบ" })
    const form = container.querySelector("form")
    expect(form).toHaveAttribute("novalidate")

    fireEvent.click(submitBtn)
    expect(await screen.findByRole("alert")).toHaveTextContent("กรุณากรอกชื่อผู้ใช้และรหัสผ่าน")
    expect(loginSpy).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText("ชื่อผู้ใช้"), { target: { value: "fluke" } })
    fireEvent.click(submitBtn)
    expect(await screen.findByRole("alert")).toHaveTextContent("กรุณากรอกรหัสผ่าน")
    expect(loginSpy).not.toHaveBeenCalled()
  })
})
