import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AuthProvider } from "@/auth"
import { ProductExperience } from "@/components/chat-first/experience"
import i18n from "@/i18n"
import { api, type AccountInfo, type OperationalSnapshot, type StudioUser } from "@/lib/api"
import { LoginPage } from "@/pages/auth-pages"
import { AccountPage } from "@/pages/account-page"
import { DashboardPage } from "@/pages/dashboard"
import { SystemHealthPage } from "@/pages/system-health"
import { UsersPage } from "@/pages/users"

const base: StudioUser = { id: "user-1", username: "user01", is_admin: false, is_primary_admin: false,
  is_active: true, must_change_password: false, permissions: ["use_trees"], allowed_tree_ids: ["tree-1"], tree_access_mode: "selected",
  created_at: "2026-09-25T00:00:00Z", updated_at: "2026-09-25T00:00:00Z", last_login_at: "2026-09-25T01:00:00Z" }
const primary = { ...base, id: "admin-1", username: "admin", is_admin: true, is_primary_admin: true, permissions: [] }
const snapshot: OperationalSnapshot = {
  infrastructure: {status:"degraded",studio_api:{available:true, version:null, detail:null},agenttree:{available:true,version:null,error:null},
    database:{available:false,version:null,detail:null},migrations:{current:null,head:"0019",up_to_date:false},
    backend_version:"0.1.0",frontend_version:"0.1.0",runtime:{platform:"Linux",python_version:"3.12"}},
  monitor:null,
}

function mount(page: "dashboard" | "account" | "users" | "system-health", user: StudioUser) {
  vi.spyOn(api, "me").mockResolvedValue(user)
  vi.spyOn(api, "chatHistory").mockResolvedValue({ items: [], next_offset: null })
  return render(<AuthProvider><MemoryRouter initialEntries={[`/${page}`]}><Routes>
    <Route element={<ProductExperience loading={null} />}>
      <Route path="dashboard" element={<DashboardPage />} />
      <Route path="system-health" element={<SystemHealthPage />} />
      <Route path="account" element={<AccountPage />} />
      <Route path="users" element={<UsersPage />} />
    </Route>
    <Route path="login" element={<LoginPage />} />
    <Route path="change-password" element={<p>Change Password page</p>} />
  </Routes></MemoryRouter></AuthProvider>)
}

describe("Primary Admin and account-aware UI", () => {
  beforeEach(async () => { vi.restoreAllMocks(); await i18n.changeLanguage("en") })

  it("keeps forbidden routes out of navigation and marks the active route", async () => {
    vi.spyOn(api, "workspaceCatalog").mockResolvedValue({trees:[{id:"tree-1",name:"Coding Assistant",description:"",ready:true}],cli_download:null,cli_version:"0.1.0"})
    mount("dashboard", base)
    await screen.findByText("Coding Assistant")
    expect(screen.queryByRole("link", { name: "Users" })).not.toBeInTheDocument()
    expect(screen.queryByRole("link", { name: "Secrets" })).not.toBeInTheDocument()
    expect(screen.queryByRole("link", { name: "My Trees" })).not.toBeInTheDocument()
    expect(screen.queryByRole("link", { name: "My Account" })).not.toBeInTheDocument()
  })

  it("exposes admin user management inside the Chat-First Settings Hub", async () => {
    vi.spyOn(api, "accessProfiles").mockResolvedValue({profiles:[{id:"chat",permissions:["use_trees"]},{id:"developer",permissions:["manage_trees_agents","use_trees","view_executions","manage_providers_models","manage_tools_mcp"]},{id:"auditor",permissions:["view_executions"]}]})
    vi.spyOn(api, "listUsers").mockResolvedValue([primary])
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    mount("users", primary)
    await screen.findByText("Primary Administrator · Full system access")
    const sidebar = await screen.findByRole("complementary", { name: "Product navigation" })
    fireEvent.click(within(sidebar).getByRole("button", { name: "Settings" }))
    const dialog = await screen.findByRole("dialog", { name: "Settings" })
    expect(within(dialog).getByRole("tab", { name: "Users" })).toBeInTheDocument()
  })

  it("labels Primary Admin and hides delete/deactivate controls", async () => {
    vi.spyOn(api, "accessProfiles").mockResolvedValue({profiles:[{id:"chat",permissions:["use_trees"]},{id:"developer",permissions:["manage_trees_agents","use_trees","view_executions","manage_providers_models","manage_tools_mcp"]},{id:"auditor",permissions:["view_executions"]}]})
    vi.spyOn(api, "listUsers").mockResolvedValue([primary])
    vi.spyOn(api, "listTrees").mockResolvedValue([])
    mount("users", primary)
    const label = await screen.findByText("Primary Administrator · Full system access")
    expect(label).toBeInTheDocument()
    fireEvent.click(label.closest("button")!)
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Active")).not.toBeInTheDocument()
    expect(screen.getByLabelText("Administrator")).toBeDisabled()
  })

  it("opens the global account settings modal and signs out from the shell", async () => {
    vi.spyOn(api, "account").mockResolvedValue({ user: base, session_expires_at: "2026-09-25T12:00:00Z", allowed_trees: [{ id: "tree-1", name: "Coding Assistant" }], active_token_count: 0 })
    vi.spyOn(api, "logout").mockResolvedValue()
    mount("account", base)
    await screen.findByRole("heading", { name: "My Account" })
    const sidebar = await screen.findByRole("complementary", { name: "Product navigation" })
    fireEvent.click(within(sidebar).getByRole("button", { name: "Account" }))
    const dialog = await screen.findByRole("dialog", { name: "Settings" })
    expect(within(dialog).getByRole("tab", { name: "Account" })).toHaveAttribute("aria-selected", "true")
    fireEvent.click(within(dialog).getByRole("button", { name: /Sign out/i }))
    await waitFor(() => expect(api.logout).toHaveBeenCalled())
    expect(await screen.findByRole("button", { name: "Sign In" })).toBeInTheDocument()
  })

  it("shows profile, security, scoped grants and token metadata without raw values", async () => {
    const account: AccountInfo = { user: base, session_expires_at: "2026-09-25T12:00:00Z", allowed_trees: [{ id: "tree-1", name: "Coding Assistant" }], active_token_count: 2 }
    vi.spyOn(api, "account").mockResolvedValue(account)
    vi.spyOn(api, "listTokens").mockResolvedValue([{ id: "key-1", name: "Coding IDE", created_at: "2026-09-25T00:00:00Z" }])
    mount("account", base)
    expect(await screen.findByText("Last Login")).toBeInTheDocument()
    for (const label of ["Profile", "Security", "Access", "API Keys"]) expect(screen.getByRole("tab", { name: label })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "Security" }))
    expect(screen.getByText("Session Expires")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "Access" }))
    expect(screen.getByText("Coding Assistant")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "API Keys" }))
    expect(await screen.findByText("Coding IDE")).toBeInTheDocument()
    expect(screen.queryByText("ats_previous_token")).not.toBeInTheDocument()
  })

  it("builds a nonempty use_trees dashboard from granted Trees only", async () => {
    vi.spyOn(api, "workspaceCatalog").mockResolvedValue({trees:[{id:"tree-1",name:"Coding Assistant",description:"",ready:true}],cli_download:null,cli_version:"0.1.0"})
    const globalSpy = vi.spyOn(api, "getDashboardSummary")
    mount("dashboard", base)
    expect(await screen.findByText("Coding Assistant")).toBeInTheDocument()
    expect(screen.getByText("Hello, user01")).toBeInTheDocument()
    expect(screen.queryByText("Hidden Tree")).not.toBeInTheDocument()
    expect(screen.queryByText("Create Tree")).not.toBeInTheDocument()
    expect(screen.queryByText("Add Provider")).not.toBeInTheDocument()
    expect(screen.queryByText("My Trees")).not.toBeInTheDocument()
    expect(globalSpy).not.toHaveBeenCalled()
  })

  it("shows a useful no-access state and localized Thai text", async () => {
    await i18n.changeLanguage("th")
    vi.spyOn(api, "workspaceCatalog").mockResolvedValue({trees:[],cli_download:null,cli_version:"0.1.0"})
    mount("dashboard", { ...base, permissions: [], allowed_tree_ids: [] })
    expect(await screen.findByText("ยังไม่มี Tree ที่พร้อมใช้งานสำหรับบัญชีนี้ ติดต่อผู้ดูแลเพื่อเปิดสิทธิ์ให้คุณ เมนูแอปยังใช้งานได้ตามปกติ")).toBeInTheDocument()
    expect(screen.getByText("สวัสดี user01")).toBeInTheDocument()
  })

  it("shows connection failure and unavailable telemetry without fetching the dashboard", async () => {
    const monitor = vi.spyOn(api, "getOperationalSnapshot").mockResolvedValue(snapshot)
    const dashboard = vi.spyOn(api, "getDashboardSummary")
    mount("system-health", primary)
    expect(await screen.findByRole("heading", {name:"System at a glance"})).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", {name:/^Infrastructure$/}))
    expect(await screen.findByRole("heading", {name:"Infrastructure health"})).toBeInTheDocument()
    expect(document.querySelector(".monitor-hero")).toHaveAttribute("data-system", "degraded")
    expect(screen.getByRole("button", {name: /Database.*Unavailable/})).toBeVisible()
    expect(screen.getAllByText(/Unavailable/).length).toBeGreaterThan(1)
    expect(monitor).toHaveBeenCalled()
    expect(dashboard).not.toHaveBeenCalled()
  })

  it("distinguishes observed zero counts from unavailable tokens and links a saved event", async () => {
    vi.spyOn(api, "getOperationalSnapshot").mockResolvedValue({ ...snapshot, monitor: {
      observed_at: new Date().toISOString(), runtime: {
        runs_active: 0, runs_pending: 1, architect_active: 0, architect_queued: 0, qualification_active: 0,
      }, worker: null,
      event_streams: 0, provider_queue: null, heartbeats: [], qualification_jobs: [], providers: [],
      providers_truncated: false, usage_truncated: false, usage: [{provider:"cerebras",model:"fixture",
        requests:1,retries:0,reported_tokens:null,estimated_tokens:30}],
      events:[{id:"event",kind:"provider.rate_limited",at:"2026-11-26T00:00:00Z",run_id:"run-1"}],
    } })
    mount("system-health", primary)
    expect(await screen.findByText("Provider rate limited")).toBeInTheDocument()
    fireEvent.click(screen.getByText("Provider rate limited").closest("li")!.querySelector("summary")!)
    expect(screen.getByRole("link", { name: "Open Run" })).toHaveAttribute("href", "/executions/run-1#execution-trace")
    expect(screen.getAllByText("0").length).toBeGreaterThan(0)
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0)
  })
})
it("uses the app dashboard for admins and exposes core Chat-First navigation",async()=>{
 await i18n.changeLanguage("en");vi.spyOn(api,"workspaceCatalog").mockResolvedValue({trees:[{id:"tree-1",name:"My assistant",description:"",ready:true}],cli_download:null,cli_version:"0.1.0"});const monitoring=vi.spyOn(api,"getDashboardSummary")
 mount("dashboard",primary);await screen.findByText("My assistant");expect(monitoring).not.toHaveBeenCalled()
 const sidebar=await screen.findByRole("complementary",{name:"Product navigation"})
 expect(within(sidebar).getByRole("link",{name:"New chat"})).toHaveAttribute("href","/chat")
 expect(within(sidebar).getByRole("link",{name:"Multi-Agent Teams"})).toHaveAttribute("href","/trees")
 expect(within(sidebar).getByRole("link",{name:"Runs"})).toHaveAttribute("href","/executions")
 expect(within(sidebar).getByRole("link",{name:"Providers"})).toHaveAttribute("href","/providers")
 fireEvent.click(within(sidebar).getByRole("button",{name:"Settings"}))
 const dialog=await screen.findByRole("dialog",{name:"Settings"})
 expect(within(dialog).getByRole("tab",{name:"System Health"})).toBeInTheDocument()
})
