import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import i18n from "@/i18n"
import { api, type ExperienceCase } from "@/lib/api"
import { LearningPage } from "@/pages/learning"

function mount() { return render(<MemoryRouter initialEntries={["/learning?view=experience"]}><LearningPage /></MemoryRouter>) }

const item: ExperienceCase = {
  id: "example", title: "Document Team", summary: "Review documents", category: "document", origin: "imported",
  revision: 1, archived: false, rating: null, feedback: null, created_at: "2026-01-01", updated_at: "2026-01-01",
  outcomes: { state: "executed", completed: 1, failed: 0, cancelled: 0, revisions: 2,
    latest_run: "run", mean_duration_ms: 120, usage: {total_tokens: 200} },
  blueprint: { agents: [{ key: "root", parent: null, role: "root", responsibilities: ["Review output"], capabilities: [] }] },
}

describe("Experience Memory", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    await i18n.changeLanguage("en")
  })

  it("shows localized empty state", async () => {
    vi.spyOn(api, "listExperience").mockResolvedValue([])
    await i18n.changeLanguage("th")
    mount()
    expect(await screen.findByText("ยังไม่มีประสบการณ์")).toBeInTheDocument()
    expect(screen.getByRole("heading", {name: "คลังประสบการณ์"})).toBeInTheDocument()
  })

  it("searches, inspects real outcomes, and saves versioned feedback", async () => {
    const list = vi.spyOn(api, "listExperience").mockResolvedValue([item])
    vi.spyOn(api, "getExperience").mockResolvedValue(item)
    const update = vi.spyOn(api, "updateExperience").mockResolvedValue({ ...item, rating: 5, revision: 2 })
    mount()
    fireEvent.change(screen.getByRole("textbox", {name: "Search experiences"}), {target: {value: "document"}})
    fireEvent.click(screen.getByRole("button", {name: "Search"}))
    expect(list).toHaveBeenLastCalledWith("document")
    fireEvent.click(await screen.findByRole("button", {name: /Document Team/}))
    expect(await screen.findByText(/Review revisions 2/)).toBeInTheDocument()
    fireEvent.click(screen.getByText("Manage experience"))
    fireEvent.change(screen.getByLabelText("Usefulness"), {target: {value: "5"}})
    fireEvent.click(screen.getByRole("button", {name: "Save feedback"}))
    expect(update).toHaveBeenCalledWith(item, {rating: 5, feedback: ""})
    expect(await screen.findByText("Feedback saved.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Back to Experience Memory" }))
    expect(await screen.findByRole("button", {name: /Document Team/})).toHaveFocus()
    expect(screen.getByRole("textbox", {name: "Search experiences"})).toHaveValue("document")
  })
})
