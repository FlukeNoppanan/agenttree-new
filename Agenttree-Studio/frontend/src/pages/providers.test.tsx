import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { ProductExperience } from "@/components/chat-first/experience"
import i18n from "@/i18n"
import { api, type ProviderConnection, type ProviderModel, type QualificationJob } from "@/lib/api"
import { ProvidersPage } from "@/pages/providers"
import { QualificationPage } from "@/pages/qualification"

vi.mock("@/auth", () => ({ useAuth: () => ({ user: { id: "provider-admin", is_admin: true }, can: () => true }) }))

function provider(id: string, name: string, provider_type: ProviderConnection["provider_type"] = "gemini"): ProviderConnection {
  return { id, name, provider_type, secret_id: null, base_url: null, status: "connected",
    last_checked_at: null, last_error: null, models_count: 1, discovered_models_count: 3,
    unavailable_models_count: 1, transient_models_count: 1, created_at: "2026-09-24T00:00:00Z", updated_at: "2026-09-24T00:00:00Z" }
}
function model(id: string, qualification_status: ProviderModel["qualification_status"], providerId = "gemini"): ProviderModel {
  return { id, provider_connection_id: providerId, model_id: id.toLowerCase().replaceAll(" ", "-"), display_name: id,
    metadata: null, is_available: true, generation_candidate: true,
    qualification_status, qualification_checked_at: null, qualification_error_code: null,
    qualification_message: null, discovered_at: "2026-09-24T00:00:00Z" }
}
const providers = [provider("gemini", "Gemini Main"), provider("openai", "OpenAI Main", "openai")]
const allModels = [model("Ready Alpha", "qualified"),
  { ...model("Unavailable Beta", "unavailable"), qualification_message: "No final response was returned" },
  model("Transient Gamma", "transient_error")]
const row = (id: string) => document.getElementById(`provider-${id}`) as HTMLElement
const discovery = (providerItem: ProviderConnection, models: ProviderModel[]) => ({
  provider: providerItem,
  models,
  summary: {
    discovered_count: models.length,
    candidate_count: models.filter((item) => item.is_available && item.generation_candidate).length,
    usable_count: models.filter((item) => item.qualification_status === "qualified").length,
    unavailable_count: models.filter((item) => item.qualification_status === "unavailable").length,
    transient_error_count: models.filter((item) => item.qualification_status === "transient_error").length,
  },
})

describe("Provider onboarding and model visibility", () => {
  beforeEach(async () => {
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
    vi.spyOn(api, "startProviderQualification").mockResolvedValue(undefined)
    vi.spyOn(api, "stopProviderQualification").mockResolvedValue(undefined)
    vi.spyOn(api, "listProviders").mockResolvedValue(providers)
    vi.spyOn(api, "listSecrets").mockResolvedValue([])
    vi.spyOn(api, "listModels").mockResolvedValue(allModels)
    vi.spyOn(api, "qualificationJob").mockResolvedValue(null)
    vi.spyOn(api, "discoverModelCatalog").mockResolvedValue(discovery(providers[0], allModels))
    vi.spyOn(api, "verifyProviderModel").mockImplementation(async (_providerId, modelId) => ({
      provider: { ...providers[0], models_count: 1 },
      model: allModels.find((item) => item.model_id === modelId) ?? model(modelId, "qualified"),
    }))
  })

  it("offers every supported provider type in the create form", async () => {
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole("button", { name: "Add Provider" }))
    fireEvent.click(screen.getByRole("button", { name: "More providers" }))
    const types = [...(document.getElementById("provider-type") as HTMLSelectElement).options].map((item) => item.value)
    expect(types).toEqual(["openai", "gemini", "groq", "openrouter", "cerebras", "openai_compatible", "ollama"])
  })

  it("keeps provider controls and limits inside the Chat-first workspace", async () => {
    const update = vi.spyOn(api, "updateProvider").mockResolvedValue({ ...providers[0], status: "disabled" })
    render(<MemoryRouter initialEntries={["/providers?layout=chat-first"]}><Routes>
      <Route element={<ProductExperience loading={null} />}><Route path="/providers" element={<ProvidersPage />} /></Route>
    </Routes></MemoryRouter>)
    await screen.findByRole("heading", { name: "Providers & models" })
    const card = within(row("gemini"))
    expect(card.getByRole("button", { name: "Edit" })).toBeVisible()
    expect(card.getByRole("button", { name: "Test Connection" })).toBeVisible()
    const navigation = within(screen.getByRole("complementary", { name: "Product navigation" }))
    expect(navigation.getByRole("link", { name: "Conversations" })).toHaveAttribute("href", "/chat?panel=history")
    expect(navigation.queryByRole("link", { name: /Search chats/ })).not.toBeInTheDocument()
    expect(card.getByRole("link", { name: "Provider limits and fallback policy" })).toHaveAttribute("href", "/settings?scope=provider%2Fgemini&control=provider_rpm")
    fireEvent.click(card.getByRole("button", { name: "View Models" }))
    const ready = await screen.findByText("Ready Alpha")
    expect(within(ready.closest("article")!).getByRole("link", { name: "Model context and token limits" }))
      .toHaveAttribute("href", "/settings?scope=model%2FReady+Alpha&control=context_ceiling_tokens")
    fireEvent.click(card.getByLabelText("More actions"))
    fireEvent.click(card.getByRole("button", { name: "Disable provider" }))
    await waitFor(() => expect(update).toHaveBeenCalledWith("gemini", { enabled: false }))
    expect(card.getByRole("button", { name: "Discover & Verify Models" })).toBeDisabled()
    fireEvent.click(card.getByLabelText("More actions"))
    expect(card.getByRole("button", { name: "Enable provider" })).toBeEnabled()
  })

  it("shows only usable models while retaining diagnostic data", async () => {
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    expect(await screen.findByText("Gemini Main")).toBeInTheDocument()
    expect(screen.queryByText("Ready Alpha")).not.toBeInTheDocument()
    expect(api.listModels).not.toHaveBeenCalled()
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "View Models" }))
    expect(await screen.findByText("Model compatibility (1)")).toBeInTheDocument()
    expect(screen.getByText("Ready Alpha")).toBeInTheDocument()
    expect(screen.queryByText("Unavailable Beta")).not.toBeInTheDocument()
    expect(screen.queryByText("Unavailable — No final response was returned")).not.toBeInTheDocument()
    expect(screen.queryByText("Transient Gamma")).not.toBeVisible()
    expect(within(row("gemini")).getByRole("button", { name: "Hide Models" })).toHaveAttribute("aria-expanded", "true")
    expect(within(row("openai")).getByRole("button", { name: "View Models" })).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "Hide Models" }))
    expect(screen.queryByText("Ready Alpha")).not.toBeInTheDocument()
    expect(api.listModels).toHaveBeenCalledWith("gemini", true)
  })

  it("maintains independent expansion for multiple Providers", async () => {
    vi.mocked(api.listModels).mockImplementation(async (id) => id === "openai"
      ? [{ ...model("OpenAI Ready", "qualified", "openai"), provider_connection_id: "openai" }]
      : allModels)
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "View Models" }))
    await screen.findByText("Ready Alpha")
    fireEvent.click(within(row("openai")).getByRole("button", { name: "View Models" }))
    expect(await screen.findByText("OpenAI Ready")).toBeInTheDocument()
    expect(screen.getByText("Ready Alpha")).toBeInTheDocument()
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "Hide Models" }))
    expect(screen.queryByText("Ready Alpha")).not.toBeInTheDocument()
    expect(screen.getByText("OpenAI Ready")).toBeInTheDocument()
  })

  it("keeps the manual discovery control and verifies models one by one", async () => {
    const catalogModels = [model("Ready Alpha", "unknown"), model("Ready Delta", "unknown"), ...allModels.slice(1)]
    vi.mocked(api.discoverModelCatalog).mockResolvedValueOnce(discovery({ ...providers[0], status: "connected" }, catalogModels))
    vi.mocked(api.verifyProviderModel).mockImplementation(async (id, modelId) => ({
      provider: { ...providers[0], models_count: modelId === "ready-alpha" ? 1 : 2 },
      model: { ...catalogModels.find((item) => item.model_id === modelId)!, qualification_status: "qualified", qualification_message: "Ready to use" },
    }))
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "Discover & Verify Models" }))
    expect(await screen.findByText("Model compatibility (4)")).toBeInTheDocument()
    expect(await screen.findByText("Ready Alpha")).toBeInTheDocument()
    expect(screen.getByText("Ready Delta")).toBeInTheDocument()
    expect(screen.getByText("Unavailable Beta")).toBeInTheDocument()
    await waitFor(() => expect(api.verifyProviderModel).toHaveBeenCalledTimes(4))
    expect(within(row("gemini")).getByText("2 models ready")).toBeInTheDocument()
    expect(screen.getByText(/Progress saved: 4 \/ 4/)).toBeInTheDocument()
  })

  function renderOnboarding() {
    render(<MemoryRouter initialEntries={["/providers"]}><Routes>
      <Route path="/providers" element={<ProvidersPage />} />
      <Route path="/providers/:providerId/qualification" element={<QualificationPage />} />
    </Routes></MemoryRouter>)
  }
  async function submitOllama() {
    fireEvent.click(await screen.findByRole("button", { name: "Add Provider" }))
    const dialog = screen.getByRole("dialog")
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Local Ollama" } })
    fireEvent.click(within(dialog).getByRole("button", { name: /Ollama/ }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Add provider" }))
  }
  const queued: QualificationJob = {
    id:"job", state:"queued", current:null, phase:"connecting", completed:0, total:0,
    started:new Date().toISOString(), finished:null, probe:null, passed:[], retry_at:null, reason:null,
  }

  it("shows active qualification on a collapsed Chat-first provider card", async () => {
    vi.mocked(api.qualificationJob).mockImplementation(async id => id === "gemini" ? {
      ...queued, state:"running", phase:"qualifying", current:"model-with-a-long-name", completed:1, total:3,
    } : null)
    render(<MemoryRouter initialEntries={["/providers?layout=chat-first"]}><Routes>
      <Route element={<ProductExperience loading={null} />}><Route path="/providers" element={<ProvidersPage />} /></Route>
    </Routes></MemoryRouter>)
    await screen.findByRole("heading", { name: "Providers & models" })
    const card = within(row("gemini"))
    expect(await card.findByRole("progressbar")).toHaveAttribute("value", "1")
    expect(card.getByText(/model-with-a-long-name/)).toBeVisible()
    expect(card.getByRole("button", { name: "View Models" })).toHaveAttribute("aria-expanded", "false")
    expect(api.listModels).not.toHaveBeenCalled()
  })

  it("starts one persistent onboarding job after saving the provider and opens progress", async () => {
    const callOrder: string[] = []
    const saved = { ...provider("ollama", "Local Ollama", "ollama"), status: "not_configured" as const }
    vi.spyOn(api,"createProvider").mockImplementation(async () => { callOrder.push("save"); return saved })
    vi.spyOn(api,"onboardProvider").mockImplementation(async () => { callOrder.push("onboard"); return queued })
    vi.spyOn(api,"getProvider").mockResolvedValue(saved)
    vi.spyOn(api,"qualificationJob").mockResolvedValue(queued)
    renderOnboarding()
    await submitOllama()
    expect(await screen.findByRole("progressbar")).not.toHaveAttribute("value")
    expect(screen.getByText("Local Ollama")).toBeInTheDocument()
    expect(callOrder).toEqual(["save","onboard"])
    expect(api.onboardProvider).toHaveBeenCalledWith("ollama")
    expect(api.verifyProviderModel).not.toHaveBeenCalled()
  })

  it("shows the active model, probe and measured progress on the qualification route", async () => {
    const saved = provider("ollama", "Local Ollama", "ollama")
    vi.spyOn(api,"createProvider").mockResolvedValue(saved)
    vi.spyOn(api,"onboardProvider").mockResolvedValue(queued)
    vi.spyOn(api,"getProvider").mockResolvedValue(saved)
    vi.spyOn(api,"qualificationJob").mockResolvedValue({...queued, state:"running", phase:"qualifying",
      current:"qwen3:1.7b", probe:"manager_review", completed:1, total:3})
    renderOnboarding()
    await submitOllama()
    expect(await screen.findByText(/qwen3:1.7b.*Manager Review/i)).toBeInTheDocument()
    const indicator = await screen.findByRole("progressbar")
    expect(indicator).toHaveAttribute("max","3")
    expect(indicator).toHaveAttribute("value","1")
    expect(screen.getByRole("link",{name:"Continue in background"})).toBeInTheDocument()
  })

  it("shows credential guidance when connection testing fails without client-side probes", async () => {
    const saved = provider("ollama", "Local Ollama", "ollama")
    vi.spyOn(api,"createProvider").mockResolvedValue(saved)
    vi.spyOn(api,"onboardProvider").mockResolvedValue(queued)
    vi.spyOn(api,"getProvider").mockResolvedValue({...saved,status:"error"})
    vi.spyOn(api,"qualificationJob").mockResolvedValue({...queued,state:"failed",reason:"connection_failed"})
    renderOnboarding()
    await submitOllama()
    expect(await screen.findByText("Check the endpoint and credentials in Providers.")).toBeInTheDocument()
    expect(api.discoverModelCatalog).not.toHaveBeenCalled()
    expect(api.verifyProviderModel).not.toHaveBeenCalled()
  })

  it("keeps connectivity healthy when model discovery fails and allows manual retry", async () => {
    const ollama = { ...provider("ollama", "Local Ollama", "ollama"), base_url: "http://host.docker.internal:11434" }
    vi.mocked(api.listProviders).mockResolvedValue([ollama])
    vi.spyOn(api, "testProvider").mockResolvedValue(ollama)
    vi.mocked(api.discoverModelCatalog).mockRejectedValueOnce(new Error("Ollama model discovery failed (server returned HTTP 503)"))

    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Local Ollama")
    fireEvent.click(within(row("ollama")).getByRole("button", { name: "Discover & Verify Models" }))
    expect(await screen.findByText(/Model discovery failed — Ollama model discovery failed/)).toBeInTheDocument()
    expect(within(row("ollama")).getByText("Connected")).toBeInTheDocument()
    expect(api.verifyProviderModel).not.toHaveBeenCalled()

    fireEvent.click(within(row("ollama")).getByLabelText("More actions"))
    fireEvent.click(within(row("ollama")).getByRole("button", { name: "Test Connection" }))
    expect(await within(row("ollama")).findByText("Connected")).toBeInTheDocument()
    expect(api.testProvider).toHaveBeenCalledWith("ollama")
  })

  it("does not reverify when editing only the provider display name", async () => {
    const ollama = { ...provider("ollama", "Ollama Main", "ollama"), base_url: "http://localhost:11434" }
    vi.mocked(api.listProviders).mockResolvedValue([ollama])
    vi.spyOn(api, "updateProvider").mockResolvedValue({ ...ollama, name: "Ollama Renamed" })
    vi.spyOn(api, "testProvider").mockResolvedValue(ollama)
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Ollama Main")
    fireEvent.click(within(row("ollama")).getByRole("button", { name: "Edit" }))
    const dialog = screen.getByRole("dialog")
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Ollama Renamed" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }))
    expect(await screen.findByText("Provider updated.")).toBeInTheDocument()
    expect(api.updateProvider).toHaveBeenCalledWith("ollama", expect.objectContaining({ name: "Ollama Renamed" }))
    expect(api.testProvider).not.toHaveBeenCalled()
    expect(api.discoverModelCatalog).not.toHaveBeenCalled()
  })

  it("revalidates after changing the provider Base URL", async () => {
    const ollama = { ...provider("ollama", "Ollama Main", "ollama"), base_url: "http://localhost:11434" }
    const updated = { ...ollama, base_url: "http://host.docker.internal:11434", status: "not_configured" as const }
    vi.mocked(api.listProviders).mockResolvedValue([ollama])
    vi.spyOn(api, "updateProvider").mockResolvedValue(updated)
    vi.spyOn(api,"onboardProvider").mockResolvedValue(queued)
    vi.spyOn(api,"getProvider").mockResolvedValue(updated)
    vi.spyOn(api,"qualificationJob").mockResolvedValue(queued)
    renderOnboarding()
    await screen.findByText("Ollama Main")
    fireEvent.click(within(row("ollama")).getByRole("button", { name: "Edit" }))
    const dialog = screen.getByRole("dialog")
    fireEvent.change(within(dialog).getByLabelText("Base URL"), { target: { value: updated.base_url } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }))

    await waitFor(() => expect(api.onboardProvider).toHaveBeenCalledWith("ollama"))
    expect(await screen.findByRole("progressbar")).toBeInTheDocument()
    expect(api.updateProvider).toHaveBeenCalledWith("ollama", expect.objectContaining({ base_url: updated.base_url }))
  })

  it("ignores duplicate manual discovery clicks while a catalog request is running", async () => {
    let finishDiscovery!: (result: ReturnType<typeof discovery>) => void
    vi.mocked(api.discoverModelCatalog).mockImplementationOnce(() => new Promise((resolve) => { finishDiscovery = resolve }))
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    const button = within(row("gemini")).getByRole("button", { name: "Discover & Verify Models" })
    fireEvent.click(button)
    fireEvent.click(button)
    await waitFor(() => expect(api.discoverModelCatalog).toHaveBeenCalledTimes(1))
    finishDiscovery(discovery(providers[0], []))
    expect(await within(row("gemini")).findByText("Ready")).toBeInTheDocument()
    expect(api.discoverModelCatalog).toHaveBeenCalledTimes(1)
  })

  it("excludes non-generation and missing catalog entries even if previously qualified", async () => {
    vi.mocked(api.listModels).mockResolvedValue([
      ...allModels,
      { ...model("Embedding", "qualified"), generation_candidate: false },
      { ...model("Removed model", "qualified"), is_available: false },
    ])
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "View Models" }))
    await screen.findByText("Model compatibility (1)")
    expect(screen.queryByText("Embedding")).not.toBeInTheDocument()
    expect(screen.queryByText("Removed model")).not.toBeInTheDocument()
  })

  it("pauses on a provider rate limit without probing more models", async () => {
    const candidates = [model("First", "unknown"), model("Second", "unknown")]
    vi.mocked(api.discoverModelCatalog).mockResolvedValue(discovery(providers[0], candidates))
    vi.mocked(api.verifyProviderModel).mockResolvedValue({ provider: providers[0], model: {
      ...candidates[0], qualification_status: "transient_error", qualification_error_code: "provider_rate_limited",
    } })
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "Discover & Verify Models" }))
    await screen.findByText(/Qualification paused · progress saved/)
    expect(api.verifyProviderModel).toHaveBeenCalledTimes(1)
    expect(screen.queryByText("First", { exact: true })).not.toBeVisible()
    expect(screen.queryByText("Second", { exact: true })).not.toBeVisible()
  })

  it("does not misclassify a verification transport error as permanent incompatibility", async () => {
    vi.mocked(api.verifyProviderModel).mockRejectedValue(new Error("Connection interrupted"))
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "Discover & Verify Models" }))
    await screen.findByText(/Qualification paused · progress saved/)
    expect(api.verifyProviderModel).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole("button",{name:/Other Models/}))
    expect(screen.getByText("Ready Alpha")).toBeVisible()
  })

  it("uses Thai labels for both toggle states", async () => {
    await i18n.changeLanguage("th")
    render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
    await screen.findByText("Gemini Main")
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "ดู Model" }))
    expect(await screen.findByText("ความเข้ากันได้ของ Model (1)")).toBeInTheDocument()
    expect(within(row("gemini")).getByRole("button", { name: "ซ่อน Model" })).toBeInTheDocument()
    fireEvent.click(within(row("gemini")).getByRole("button", { name: "ซ่อน Model" }))
    expect(screen.queryByText("Ready Alpha")).not.toBeInTheDocument()
  })

  it("streamlines Chat-first provider setup to Ollama/Gemini/Cerebras with inline API key creation and Secrets shortcut", async () => {
    const createdSecret = { id: "sec-new", name: "Cerebras API Key", secret_type: "api_key" as const, masked_value: "csk-••••", created_at: "2026-12-21T00:00:00Z", updated_at: "2026-12-21T00:00:00Z" }
    const savedProvider = { ...provider("cer-new", "My Cerebras", "cerebras"), secret_id: "sec-new", base_url: "https://api.cerebras.ai/v1" }
    const createSecret = vi.spyOn(api, "createSecret").mockResolvedValue(createdSecret)
    const createProvider = vi.spyOn(api, "createProvider").mockResolvedValue(savedProvider)
    vi.spyOn(api, "onboardProvider").mockResolvedValue(queued)
    vi.spyOn(api, "getProvider").mockResolvedValue(savedProvider)
    vi.spyOn(api, "chatHistory").mockResolvedValue({ items: [], next_offset: null })

    render(
      <MemoryRouter initialEntries={["/providers?layout=chat-first"]}>
        <Routes>
          <Route element={<ProductExperience loading={null} />}>
            <Route path="/providers" element={<ProvidersPage />} />
            <Route path="/providers/:providerId/qualification" element={<QualificationPage />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole("heading", { name: "Providers & models" })

    // Manage API Keys (Secrets) shortcut opens Settings Hub directly on Secrets tab
    fireEvent.click(screen.getByRole("button", { name: "Manage API Keys (Secrets)" }))
    const settingsDialog = await screen.findByRole("dialog", { name: "Settings" })
    expect(within(settingsDialog).getByRole("tab", { name: "Secrets" })).toHaveAttribute("aria-selected", "true")
    fireEvent.keyDown(settingsDialog, { key: "Escape" })
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Settings" })).not.toBeInTheDocument())

    // Open Add Provider modal: shows 3 primary choices (Ollama, Gemini, Cerebras), hides others behind toggle
    fireEvent.click(screen.getByRole("button", { name: "Add Provider" }))
    const dialog = screen.getByRole("dialog", { name: /Add provider/i })
    expect(within(dialog).getByRole("button", { name: /Ollama/ })).toBeInTheDocument()
    expect(within(dialog).getByRole("button", { name: /Gemini/ })).toBeInTheDocument()
    expect(within(dialog).getByRole("button", { name: /Cerebras/ })).toBeInTheDocument()
    expect(within(dialog).queryByRole("button", { name: /Claude/ })).not.toBeInTheDocument()
    expect(dialog.querySelector("#provider-type")).not.toBeInTheDocument()

    // Toggle More providers reveals full dropdown + Claude option
    fireEvent.click(within(dialog).getByRole("button", { name: "More providers" }))
    expect(dialog.querySelector("#provider-type")).toBeInTheDocument()
    expect(within(dialog).getByRole("button", { name: /Claude \(Anthropic\)/ })).toBeInTheDocument()

    // Selecting Ollama hides API key fields and sets default localhost URL
    fireEvent.click(within(dialog).getByRole("button", { name: /Ollama/ }))
    expect(within(dialog).queryByLabelText("Provider API key")).not.toBeInTheDocument()
    expect(within(dialog).getByLabelText("Base URL")).toHaveValue("http://localhost:11434")

    // Selecting Cerebras pre-fills Cerebras Cloud endpoint & defaults to inline API key mode
    fireEvent.click(within(dialog).getByRole("button", { name: /Cerebras/ }))
    expect(within(dialog).getByRole("button", { name: "Enter new API Key" })).toHaveAttribute("aria-pressed", "true")
    expect(within(dialog).getByLabelText(/Base URL/)).toHaveValue("https://api.cerebras.ai/v1")
    fireEvent.click(within(dialog).getByRole("button", { name: "Select saved Secret" }))
    expect(dialog.querySelector("#provider-secret")).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole("button", { name: "Enter new API Key" }))

    // One-click submit creates secret first then binds secret_id to createProvider
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "My Cerebras" } })
    fireEvent.change(within(dialog).getByLabelText("Provider API key"), { target: { value: "csk-test-key" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Add provider" }))

    await waitFor(() => expect(createSecret).toHaveBeenCalledWith({ name: "Cerebras API Key", secret_type: "api_key", value: "csk-test-key" }))
    await waitFor(() => expect(createProvider).toHaveBeenCalledWith(expect.objectContaining({
      name: "My Cerebras",
      provider_type: "cerebras",
      base_url: "https://api.cerebras.ai/v1",
      secret_id: "sec-new",
    })))
  })

  it("renders symmetric 4-card KPI grid and collapsible breakdown on Chat-first Qualification page", async () => {
    const saved = provider("ollama-q", "Local Ollama", "ollama")
    vi.spyOn(api, "getProvider").mockResolvedValue(saved)
    vi.spyOn(api, "chatHistory").mockResolvedValue({ items: [], next_offset: null })
    vi.spyOn(api, "qualificationJob").mockResolvedValue({
      ...queued,
      state: "running",
      phase: "qualifying",
      current: "qwen3-fast-32k:latest",
      probe: "manager_review",
      completed: 1,
      total: 3,
      inventory: 5,
      eligible: 3,
      skipped: 2,
      deferred: 0,
      remaining: 2,
      outcomes: { qualified: 1, limited: 0, unavailable: 0, unresolved: 0 },
    })

    const { container } = render(
      <MemoryRouter initialEntries={["/providers/ollama-q/qualification?layout=chat-first"]}>
        <Routes>
          <Route element={<ProductExperience loading={null} />}>
            <Route path="/providers/:providerId/qualification" element={<QualificationPage />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText(/qwen3-fast-32k:latest/)).toBeInTheDocument()
    expect(screen.getByText("33%")).toBeInTheDocument()
    const kpiCards = container.querySelectorAll(".cf-qual-kpi-grid > .cf-qual-kpi")
    expect(kpiCards).toHaveLength(4)
    expect(screen.getByText("Detailed breakdown")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Continue in background" })).toBeInTheDocument()
  })
})

it('Continue resumes Pending without discovery or retesting fresh results',async()=>{
 vi.spyOn(api,'startProviderQualification').mockResolvedValue(undefined)
 await i18n.changeLanguage('en')
 const fresh={...model('Finished','qualified'),qualification_checked_at:new Date().toISOString()}
 const pending=model('Pending New','unknown')
 vi.spyOn(api,'listProviders').mockResolvedValue(providers)
 vi.spyOn(api,'listSecrets').mockResolvedValue([])
 vi.spyOn(api,'listModels').mockResolvedValue([fresh,pending])
 vi.spyOn(api,'discoverModelCatalog')
 vi.spyOn(api,'verifyProviderModel').mockResolvedValue({provider:providers[0],model:{...pending,qualification_status:'limited'}})
 render(<MemoryRouter><ProvidersPage/></MemoryRouter>)
 await screen.findByText('Gemini Main')
 fireEvent.click(within(row('gemini')).getByLabelText("More actions"))
 fireEvent.click(within(row('gemini')).getByRole('button',{name:'Continue qualification'}))
 await waitFor(()=>expect(api.verifyProviderModel).toHaveBeenCalledWith('gemini',pending.model_id,false))
 expect(api.verifyProviderModel).toHaveBeenCalledTimes(1)
 expect(api.discoverModelCatalog).not.toHaveBeenCalled()
 expect(await screen.findByText('Finished')).toBeVisible()
})

it.each(['en','th'])('Connected Provider shows persisted paused progress in %s',async lang=>{
 await i18n.changeLanguage(lang)
 vi.spyOn(api,'listProviders').mockResolvedValue([{...providers[0],models_count:0,checked_models_count:3,candidate_models_count:44,limited_models_count:0,pending_models_count:41,qualification_pause_code:'provider_rate_limited'}])
 vi.spyOn(api,'listSecrets').mockResolvedValue([])
 render(<MemoryRouter><ProvidersPage/></MemoryRouter>)
 await screen.findByText('Gemini Main')
 expect(within(row('gemini')).getByText(i18n.t('status.connected'))).toBeVisible()
 expect(within(row('gemini')).getByText(i18n.t('qualificationFlow.progress',{checked:3,total:44}))).toBeVisible()
 expect(within(row('gemini')).getByText(new RegExp(i18n.t('qualificationFlow.paused')))).toBeVisible()
 expect(within(row('gemini')).getByRole('button',{name:i18n.t('qualificationFlow.continue')})).toBeEnabled()
})

it("shows a persisted Provider cooldown and does not dispatch an early Continue", async () => {
  await i18n.changeLanguage("en")
  const provider = { ...providers[0], qualification_pause_code: "provider_rate_limited",
    qualification_retry_at: new Date(Date.now() + 120_000).toISOString() }
  const start = vi.spyOn(api, "startProviderQualification")
  const verify = vi.spyOn(api, "verifyProviderModel")
  vi.spyOn(api, "listProviders").mockResolvedValue([provider])
  vi.spyOn(api, "listSecrets").mockResolvedValue([])
  render(<MemoryRouter><ProvidersPage /></MemoryRouter>)
  await screen.findByText("Gemini Main")
  const panel = within(row("gemini"))
  expect(panel.getByText(/Qualification is rate limited. Retry after/)).toBeVisible()
  fireEvent.click(panel.getByRole("button", { name: "Continue qualification" }))
  expect(start).not.toHaveBeenCalled()
  expect(verify).not.toHaveBeenCalled()
})

it('can stop qualification while its current real request is pending',async()=>{
 await i18n.changeLanguage('en')
 const pending=model('Stop Probe','unknown')
 vi.spyOn(api,'listProviders').mockResolvedValue(providers)
 vi.spyOn(api,'listSecrets').mockResolvedValue([])
 vi.spyOn(api,'listModels').mockResolvedValue([pending])
 vi.spyOn(api,'startProviderQualification').mockResolvedValue(undefined)
 vi.spyOn(api,'stopProviderQualification').mockResolvedValue(undefined)
 let complete!: (value: Awaited<ReturnType<typeof api.verifyProviderModel>>) => void
 vi.spyOn(api,'verifyProviderModel').mockReturnValue(new Promise(resolve=>{complete=resolve}))
 render(<MemoryRouter><ProvidersPage/></MemoryRouter>)
 await screen.findByText('Gemini Main')
 fireEvent.click(within(row('gemini')).getByLabelText("More actions"))
 fireEvent.click(within(row('gemini')).getByRole('button',{name:'Continue qualification'}))
 fireEvent.click(await screen.findByRole('button',{name:'Stop qualification'}))
 expect(api.stopProviderQualification).toHaveBeenCalledWith('gemini')
 complete({provider:providers[0],model:{...pending,qualification_status:'transient_error',qualification_error_code:'verification_stopped',metadata:{qualification_attempt:{status:'pending',scope:'provider',reason_code:'verification_stopped'}}}})
 expect((await screen.findAllByText(/Qualification stopped/)).length).toBeGreaterThan(0)
 expect(within(row('gemini')).getByText('Connected')).toBeInTheDocument()
})
