import { afterEach, describe, expect, it, vi } from "vitest"
import { api, ApiError, type SignedArchitectProposal, type TreeDetail } from "./api"
import { destinationPath, saveArchitectTeam } from "./architect-save"

const agent = { id:"root", name:"Root", agent_type:"root", description:"Original description", parent_agent_id:null,
  provider_connection_id:"provider", model_id:"model", system_instruction:"Original instructions", capabilities:[], settings:{ max_final_revisions:2 } } as const
const signed = { proposal:{ id:"tree", draft:{ agents:[{...agent,capabilities:[]}] } },receipt:"fixture" } as unknown as SignedArchitectProposal
const draft = { id:"tree", name:"Reviewed", status:"draft", version_number:1, current_version_id:"version", updated_at:"initial",
  version:{ id:"version", status:"draft", architect_provenance:{proposal_id:"tree"}, agents:signed.proposal.draft.agents, tool_assignments:[] } } as unknown as TreeDetail
const ready: TreeDetail = {...draft,status:"ready",version:{...draft.version,status:"ready"}}
const valid = {valid:true,errors:[],validated_at:"checked"}
const missingModel = {valid:false,errors:[{code:"missing_model",step:"providers",message:"Model unavailable",agent_id:"root"}],validated_at:"checked"}
const run = (intent: "draft" | "ready", previous?: Awaited<ReturnType<typeof saveArchitectTeam>>) =>
  saveArchitectTeam(signed,"Reviewed",[],intent,() => {},previous)
afterEach(() => vi.restoreAllMocks())

describe("proposal save protocol", () => {
  it("reports a rejected create without attempting approval", async () => {
    vi.spyOn(api,"saveArchitectDraft").mockRejectedValue(new ApiError("Draft denied",403))
    const approve = vi.spyOn(api,"approveArchitectDraft")
    expect(await run("ready")).toEqual({stage:"error",error:"Draft denied"})
    expect(approve).not.toHaveBeenCalled()
  })
  it("reconciles a lost creation response using the signed identity", async () => {
    const save = vi.spyOn(api,"saveArchitectDraft").mockRejectedValue(new TypeError("network"))
    const get = vi.spyOn(api,"getTree").mockResolvedValue(draft)
    expect(await run("draft")).toEqual({stage:"draft",tree:draft})
    expect(get).toHaveBeenCalledWith(signed.proposal.id)
    expect(save).toHaveBeenCalledTimes(1)
  })
  it("rechecks an uncertain result before another mutation and reuses the found Draft", async () => {
    const save = vi.spyOn(api,"saveArchitectDraft").mockRejectedValue(new TypeError("network"))
    vi.spyOn(api,"getTree").mockRejectedValueOnce(new ApiError("Missing",404)).mockResolvedValue(draft)
    const first = await run("draft")
    expect(first.stage).toBe("uncertain")
    expect((await run("draft",first)).tree).toEqual(draft)
    expect(save).toHaveBeenCalledTimes(1)
  })
  it("keeps the Draft and model issues when validation blocks approval", async () => {
    vi.spyOn(api,"saveArchitectDraft").mockResolvedValue(draft)
    vi.spyOn(api,"reviewArchitectDraft").mockResolvedValue(missingModel)
    const approve = vi.spyOn(api,"approveArchitectDraft")
    expect(await run("ready")).toEqual({stage:"draft",tree:draft,validation:missingModel})
    expect(approve).not.toHaveBeenCalled()
  })
  it("retries failed approval against the same saved Draft and checks the backend Ready state", async () => {
    const save = vi.spyOn(api,"saveArchitectDraft").mockResolvedValue(draft)
    vi.spyOn(api,"reviewArchitectDraft").mockResolvedValue(valid)
    const approve = vi.spyOn(api,"approveArchitectDraft").mockRejectedValueOnce(new ApiError("Could not approve",422)).mockResolvedValue(valid)
    vi.spyOn(api,"getTree").mockResolvedValueOnce(draft).mockResolvedValue(ready)
    const first = await run("ready")
    expect(first).toEqual({stage:"draft",tree:draft,error:"Could not approve"})
    expect(await run("ready",first)).toEqual({stage:"ready",tree:ready})
    expect(save).toHaveBeenCalledTimes(1)
    expect(approve.mock.calls).toEqual([[draft],[draft]])
  })
  it("does not approve a revision edited elsewhere", async () => {
    vi.spyOn(api,"saveArchitectDraft").mockResolvedValue({...draft,version_number:2,current_version_id:"new-version"})
    const approve = vi.spyOn(api,"approveArchitectDraft")
    expect((await run("ready")).stage).toBe("changed")
    expect(approve).not.toHaveBeenCalled()
  })
  it("reuses the Ready result when an approval response was lost", async () => {
    vi.spyOn(api,"saveArchitectDraft").mockResolvedValue(draft)
    vi.spyOn(api,"reviewArchitectDraft").mockResolvedValue(valid)
    vi.spyOn(api,"approveArchitectDraft").mockRejectedValue(new TypeError("network"))
    vi.spyOn(api,"getTree").mockResolvedValue(ready)
    expect(await run("ready")).toEqual({stage:"ready",tree:ready})
  })
  it("routes to supported destinations without start parameters", () => {
    expect(destinationPath("teams","tree")).toBe("/trees")
    expect(destinationPath("builder","tree")).toBe("/trees/tree/build?from=team")
    expect(destinationPath("overview","tree")).toBe("/trees/tree")
    expect(destinationPath("chat","tree")).toBe("/chat?tree=tree")
    expect(destinationPath("playground","tree")).toBe("/trees/tree/playground")
  })
})
