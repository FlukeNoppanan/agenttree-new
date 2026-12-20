import { fireEvent, render, screen, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { beforeEach, expect, it, vi } from "vitest"
import { AppTopbar } from "@/components/app-topbar"
import { AppLayout } from "@/components/app-layout"
import { Sidebar } from "@/components/sidebar"
import i18n from "@/i18n"

const auth = vi.hoisted(() => ({ user: { username: "reader", is_admin: false, is_primary_admin: false, permissions: ["use_trees"] }, setUser: vi.fn(), can: (_permission: string): boolean => false }))
vi.mock("@/auth", () => ({ useAuth: () => auth }))
function Location() { const { pathname, search } = useLocation(); return <output data-testid="location">{pathname}{search}</output> }
function mount(expanded = false) { return render(<MemoryRouter initialEntries={["/trees"]}><Sidebar expanded={expanded} /><AppTopbar /><Location /></MemoryRouter>) }
beforeEach(async () => { auth.user.is_admin = false; auth.can = () => false; await i18n.changeLanguage("en") })

it("keeps one global utility set and moves Getting Started out of operational navigation", () => {
  mount()
  expect(screen.getAllByRole("button", { name: "Account menu" })).toHaveLength(1)
  expect(screen.getAllByRole("combobox", { name: "Language" })).toHaveLength(1)
  for (const nav of screen.getAllByRole("navigation")) expect(within(nav).queryByRole("link", { name: "Getting Started" })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole("link", { name: "Getting Started" }))
  expect(screen.getByTestId("location")).toHaveTextContent("/getting-started")
})
it("keeps restricted resource/admin routes hidden while preserving account API Keys", () => {
  mount()
  expect(screen.queryByRole("link", { name: "Providers" })).not.toBeInTheDocument()
  expect(screen.queryByRole("link", { name: "Users" })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole("button", { name: "Account menu" }))
  expect(screen.getByRole("menuitem", { name: "API Keys" })).toBeInTheDocument()
  expect(screen.queryByRole("link", { name: "API Keys" })).not.toBeInTheDocument()
  fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" })
  expect(screen.queryByRole("menu")).not.toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Account menu" })).toHaveFocus()
})
it("uses a downward popup and keyboard menu navigation", () => {
  mount(); fireEvent.click(screen.getByRole("button", { name: "Account menu" }))
  expect(screen.getByRole("menu")).toHaveClass("top-full", "right-0")
  expect(screen.getByRole("menuitem", { name: "My Account" })).toHaveFocus()
  fireEvent.keyDown(screen.getByRole("menu"), { key: "ArrowDown" })
  expect(screen.getByRole("menuitem", { name: "API Keys" })).toHaveFocus()
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole("menu")).not.toBeInTheDocument()
})
it("keeps English navigation names with Thai descriptions and account roles", async () => {
  auth.user.is_admin = true; auth.can = () => true; mount(true)
  await i18n.changeLanguage("th")
  for (const label of ["Workspace", "Resources", "โครงสร้างพื้นฐาน", "Administration"]) expect(screen.getByText(label)).toBeInTheDocument()
  for (const label of ["Dashboard", "Apps", "Chat", "Settings", "Users", "Learning", "ทีม", "Security Events", "สถานะระบบ"]) expect(screen.getAllByRole("link", { name: new RegExp(`^${label}`) }).length).toBeGreaterThan(0)
  expect(screen.getByRole("link", { name: "Getting Started" })).toBeInTheDocument()
  expect(i18n.t("auth.admin")).toBe("ผู้ดูแล")
  expect(i18n.t("workspace.appsTitle")).toBe("แอปของคุณ")
})

it("keeps trace inside Runs and gives System Health its own entry", () => {
 auth.user.is_admin = true; auth.can = () => true; mount()
 for (const nav of screen.getAllByRole("navigation")) {
  expect(within(nav).getByRole("link", {name:"Runs"})).toHaveAttribute("href", "/executions")
  expect(within(nav).queryByRole("link", {name:"Execution Trace"})).not.toBeInTheDocument()
  expect(within(nav).getByRole("link", {name:"System Health"})).toHaveAttribute("href", "/system-health")
 }
 expect(screen.queryByRole("link", {name:"API Keys"})).not.toBeInTheDocument()
})

it("shows API Keys entry even when an account has no Tree permission", () => {
  const previous=auth.user.permissions
  auth.user.permissions=[]
  mount()
  fireEvent.click(screen.getByRole("button", { name: "Account menu" }))
  fireEvent.click(screen.getByRole("menuitem", { name: "API Keys" }))
  expect(screen.getByTestId("location")).toHaveTextContent("/account?section=api-keys")
  auth.user.permissions=previous
})
it.each([true, false])("keeps permitted sidebar routes in the same order in both widths when is_admin is %s", isAdmin => {
  auth.user.is_admin = isAdmin
  auth.can = permission => isAdmin || permission === "view_executions"
  const { rerender } = render(<MemoryRouter><Sidebar /></MemoryRouter>)
  const paths = () => within(screen.getByRole("navigation")).getAllByRole("link").map(link => link.getAttribute("href"))
  const compact = paths()
  expect(compact).toEqual(isAdmin
    ? ["/", "/", "/chat", "/trees", "/executions", "/apps", "/templates", "/learning", "/tools", "/secrets", "/providers", "/system-health", "/settings", "/users", "/security-events"]
    : ["/", "/", "/chat", "/executions", "/apps"])
  rerender(<MemoryRouter><Sidebar expanded /></MemoryRouter>)
  expect(paths()).toEqual(compact)
})

it("keeps the sidebar in the user's chosen mode when navigating between pages", () => {
  render(<MemoryRouter><Routes><Route element={<AppLayout />}>
    <Route index element={<p>Home content</p>} />
    <Route path="chat" element={<p>Chat content</p>} />
    <Route path="apps" element={<p>Apps content</p>} />
  </Route></Routes></MemoryRouter>)

  const sidebar = screen.getByRole("navigation")
  fireEvent.click(within(sidebar).getByRole("button", { name: "Expand sidebar" }))
  fireEvent.click(within(sidebar).getByRole("link", { name: "Chat" }))
  expect(screen.getByText("Chat content")).toBeInTheDocument()
  expect(sidebar).toHaveAttribute("data-expanded", "true")

  fireEvent.click(within(sidebar).getByRole("button", { name: "Collapse sidebar" }))
  fireEvent.click(within(sidebar).getByRole("link", { name: "Apps" }))
  expect(screen.getByText("Apps content")).toBeInTheDocument()
  expect(sidebar).toHaveAttribute("data-expanded", "false")
})

it("keeps the Chat breadcrumb in English when Thai is selected", async () => {
 await i18n.changeLanguage("th")
 render(<MemoryRouter initialEntries={["/chat"]}><AppTopbar /></MemoryRouter>)
 expect(screen.getByText("Chat")).toBeInTheDocument()
})
