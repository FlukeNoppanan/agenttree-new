import { render, screen } from "@testing-library/react"
import { beforeEach, expect, it } from "vitest"
import i18n from "@/i18n"
import type { LiveEvent } from "@/lib/api"
import { ExecutionDiagnostic } from "./execution-diagnostic"

beforeEach(async () => { await i18n.changeLanguage("en") })

it("links qualification validation to Providers only for an administrator", () => {
  const { rerender } = render(<ExecutionDiagnostic configurationCode="MODEL_ROLE_NOT_QUALIFIED" />)
  expect(screen.getByText(/not ready for this operation/)).toBeInTheDocument()
  expect(screen.queryByRole("link")).not.toBeInTheDocument()
  rerender(<ExecutionDiagnostic configurationCode="MODEL_ROLE_NOT_QUALIFIED" admin />)
  expect(screen.getByRole("link", { name: "Go to Providers" })).toHaveAttribute("href", "/providers")
})

it("does not suggest local context settings for an upstream token quota", () => {
  const failure: LiveEvent = { sequence: 1, type: "execution.failed", agent_id: null, agent_name: null,
    payload: { metadata: { stop_reason: "token_budget", limiting_factor: "quota", category: "quota_reservation" } }, created_at: "2026-12-05T00:00:00Z" }
  render(<ExecutionDiagnostic events={[failure]} admin />)
  expect(screen.getByText(/provider or account limit/)).toBeInTheDocument()
  expect(screen.queryByRole("link")).not.toBeInTheDocument()
})
