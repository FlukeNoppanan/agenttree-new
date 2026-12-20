import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AuthProvider } from "@/auth"
import i18n from "@/i18n"
import { api, type StudioUser } from "@/lib/api"
import { AccountPage } from "@/pages/account-page"
import { MyTreesRedirect } from "@/pages/legacy-my-trees-redirect"

const member: StudioUser = { id: "u1", username: "member", is_admin: false, is_primary_admin: false, is_active: true,
  must_change_password: false, permissions: ["use_trees"], allowed_tree_ids: ["tree-1"], tree_access_mode: "selected",
  created_at: "2026-01-01", updated_at: "2026-01-01", last_login_at: null }

function mount(user: StudioUser, start = "/account") {
  vi.spyOn(api, "me").mockResolvedValue(user)
  vi.spyOn(api, "account").mockResolvedValue({ user, session_expires_at: null,
    allowed_trees: user.is_admin || user.permissions.includes("use_trees") || user.permissions.includes("manage_trees_agents") ? [{ id: "tree-1", name: "Coding Assistant" }] : [], active_token_count: 0 })
  return render(<AuthProvider><MemoryRouter initialEntries={[start]}><Routes>
    <Route path="/my-trees" element={<MyTreesRedirect />} />
    <Route path="/account" element={<AccountPage />} />
  </Routes></MemoryRouter></AuthProvider>)
}

describe("Account sections and legacy route", () => {
  beforeEach(async () => { vi.restoreAllMocks(); await i18n.changeLanguage("en") })

  it("redirects a bookmarked My Trees route to read-only Tree Access", async () => {
    mount(member, "/my-trees")
    expect(await screen.findByText("Coding Assistant")).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "Access" })).toHaveAttribute("aria-selected", "true")
    expect(screen.queryByRole("button", { name: /grant|all trees/i })).not.toBeInTheDocument()
  })

  it("shows Admin access and supports keyboard tab navigation", async () => {
    mount({ ...member, is_admin: true, permissions: [] })
    const profile = await screen.findByRole("tab", { name: "Profile" })
    fireEvent.keyDown(profile, { key: "ArrowLeft" })
    expect(screen.getByRole("tab", { name: "API Keys" })).toHaveAttribute("aria-selected", "true")
    fireEvent.click(screen.getByRole("tab", { name: "Access" }))
    expect(await screen.findByText("Administrator access · All Trees")).toBeInTheDocument()
  })

  it("shows selected Tree access for a manager without execution permission", async () => {
    mount({ ...member, permissions: ["manage_trees_agents"] }, "/account?section=tree-access")
    expect(await screen.findByText("Coding Assistant")).toBeInTheDocument()
    expect(screen.getByText(/Permissions determine what you can do/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "API Keys" }))
    expect(screen.getByText(/API keys are unavailable/)).toBeInTheDocument()
  })

  it("saves only the display name in the self-service form", async () => {
    const save = vi.spyOn(api, "updateProfile").mockResolvedValue({ ...member, display_name: "QA name" })
    mount(member)
    fireEvent.change(await screen.findByRole("textbox", { name: "Display name" }), { target: { value: "QA name" } })
    fireEvent.click(screen.getByRole("button", { name: "Save profile" }))
    expect(await screen.findByText("Profile saved.")).toBeInTheDocument()
    expect(save).toHaveBeenCalledWith("QA name")
  })

  it("does not offer API key creation or self-grant to a user without Tree permission", async () => {
    mount({ ...member, permissions: [], allowed_tree_ids: [] }, "/account?section=tree-access")
    expect(await screen.findByText(/Your account has no Tree action permissions/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "API Keys" }))
    expect(screen.getByText(/API keys are unavailable/)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Create API Key" })).not.toBeInTheDocument()
  })
})
