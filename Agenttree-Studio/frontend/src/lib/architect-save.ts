import { api, ApiError, type AgentDraft, type ApprovedToolCreation, type ArchitectToolApproval, type SignedArchitectProposal, type TreeDetail, type TreeValidation } from "@/lib/api"

export type TeamDestination = "teams" | "overview" | "builder" | "playground" | "chat"
export type SaveIntent = "draft" | "ready"
export type SaveStage = "checking" | "saving" | "validating" | "approving" | "draft" | "ready" | "error" | "uncertain" | "changed"
export interface SaveState {
  stage: SaveStage
  tree?: TreeDetail
  validation?: TreeValidation
  error?: string
}
export const busySaveStages: ReadonlySet<SaveStage> = new Set(["checking", "saving", "validating", "approving"])

export function destinationPath(destination: TeamDestination, treeId: string) {
  const id = encodeURIComponent(treeId)
  switch (destination) {
    case "teams": return "/trees"
    case "overview": return `/trees/${id}`
    case "builder": return `/trees/${id}/build?from=team`
    case "playground": return `/trees/${id}/playground`
    case "chat": return `/chat?tree=${id}`
  }
}

const failureText = (error: unknown) => error instanceof Error ? error.message : undefined
const uncertain = (error: unknown) => !(error instanceof ApiError) || error.status >= 500 || error.status === 408
export const isReady = (tree: TreeDetail) => tree.status === "ready" && tree.version.status === "ready"

async function findTree(id: string) {
  try { return await api.getTree(id) }
  catch (error) {
    if (error instanceof ApiError && error.status === 404) return undefined
    throw error
  }
}

function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical)
  if (!value || typeof value !== "object") return value
  return Object.fromEntries(Object.entries(value).sort(([a],[b]) => a.localeCompare(b)).map(([key,item]) => [key,canonical(item)]))
}

function graph(agents: AgentDraft[]) {
  return JSON.stringify(canonical([...agents].sort((a,b) => a.id.localeCompare(b.id)).map(agent => ({
    id: agent.id, name: agent.name, description: agent.description, role: agent.agent_type,
    parent: agent.parent_agent_id, provider: agent.provider_connection_id, model: agent.model_id,
    instruction: agent.system_instruction, capabilities: [...agent.capabilities].sort(), settings: agent.settings ?? {},
  }))))
}
const bindings = (items: ArchitectToolApproval[]) => items.map(item => JSON.stringify([item.agent_id,item.tool_id])).sort().join("\n")

function matchesProposal(
  tree: TreeDetail,
  signed: SignedArchitectProposal,
  name: string,
  approvals: ArchitectToolApproval[],
  approvedToolCreations?: ApprovedToolCreation[],
) {
  const baseMatch = tree.id === signed.proposal.id && tree.version_number === 1 &&
    tree.version.architect_provenance?.proposal_id === signed.proposal.id &&
    tree.name === name
  if (!baseMatch) return false
  if (approvedToolCreations && approvedToolCreations.length > 0) {
    const actualPairs = new Set(
      tree.version.tool_assignments.map(item => JSON.stringify([item.agent_config_id, item.tool_connection_id])),
    )
    return approvals.every(item => actualPairs.has(JSON.stringify([item.agent_id, item.tool_id])))
  }
  return graph(tree.version.agents) === graph(signed.proposal.draft.agents) &&
    bindings(tree.version.tool_assignments.map(item => ({agent_id: item.agent_config_id, tool_id: item.tool_connection_id}))) === bindings(approvals)
}

/** The save API already deduplicates by the signed proposal UUID. Reads reconcile
 * lost responses; only a matching revision reviewed in this workspace may be activated. */
export async function saveArchitectTeam(
  signed: SignedArchitectProposal, name: string, approvals: ArchitectToolApproval[], intent: SaveIntent,
  publish: (state: SaveState) => void, previous?: SaveState,
  approvedToolCreations?: ApprovedToolCreation[],
): Promise<SaveState> {
  let tree: TreeDetail | undefined
  try {
    if (previous?.tree || previous?.stage === "uncertain") {
      publish({ stage: "checking", tree: previous.tree })
      tree = await findTree(signed.proposal.id)
      if (!tree && previous.tree) return { stage: "uncertain", tree: previous.tree }
    }
    if (!tree) {
      publish({ stage: "saving" })
      try {
        tree = approvedToolCreations?.length
          ? await api.saveArchitectDraft(signed, name, approvals, approvedToolCreations)
          : await api.saveArchitectDraft(signed, name, approvals)
      }
      catch (error) {
        if (!uncertain(error) && !(error instanceof ApiError && error.status === 409)) return { stage: "error", error: failureText(error) }
        tree = await findTree(signed.proposal.id)
        if (!tree) return { stage: uncertain(error) ? "uncertain" : "error", error: failureText(error) }
      }
    }
    if (isReady(tree)) return matchesProposal(tree,signed,name,approvals,approvedToolCreations) ? { stage: "ready", tree } : { stage: "changed", tree }
    if (tree.status !== "draft" || tree.version.status !== "draft" || !matchesProposal(tree,signed,name,approvals,approvedToolCreations)) return { stage: "changed", tree }
    if (intent === "draft") return { stage: "draft", tree }
    publish({ stage: "validating", tree })
    const validation = await api.reviewArchitectDraft(tree.id)
    if (!validation.valid) return { stage: "draft", tree, validation }
    publish({ stage: "approving", tree })
    try {
      const approved = await api.approveArchitectDraft(tree)
      if (!approved.valid) return { stage: "draft", tree, validation: approved }
    } catch (error) {
      if (!uncertain(error) && !(error instanceof ApiError && error.status === 409)) return { stage: "draft", tree, error: failureText(error) }
      const current = await findTree(tree.id)
      if (current && isReady(current) && current.current_version_id === tree.current_version_id) return { stage: "ready", tree: current }
      if (current?.current_version_id !== tree.current_version_id || current?.updated_at !== tree.updated_at) return { stage: "changed", tree: current ?? tree }
      return { stage: uncertain(error) ? "uncertain" : "draft", tree, error: failureText(error) }
    }
    const confirmed = await findTree(tree.id)
    if (confirmed && isReady(confirmed) && confirmed.current_version_id === tree.current_version_id) return { stage: "ready", tree: confirmed }
    return { stage: "uncertain", tree }
  } catch (error) {
    return { stage: uncertain(error) ? "uncertain" : tree ? "draft" : "error", tree, error: failureText(error) }
  }
}


export function readSaveSelection(id: string): { name: string; approvals: ArchitectToolApproval[] } | undefined {
  try {
    const text = sessionStorage.getItem(`architect-save-${id}`)
    if (text) return JSON.parse(text)
  } catch { /* The server still owns the draft identity. */ }
}

export function rememberSaveSelection(id: string, name: string, approvals: ArchitectToolApproval[]) {
  try { sessionStorage.setItem(`architect-save-${id}`, JSON.stringify({ name, approvals })) }
  catch { /* Save works with unavailable browser storage. */ }
}
