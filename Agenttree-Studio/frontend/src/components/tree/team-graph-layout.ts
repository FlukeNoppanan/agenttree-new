import type { AgentDraft } from "@/lib/api"

type Node = { agent: AgentDraft; x: number; y: number; width: number; depth: number }

export function layoutTeamGraph(agents: AgentDraft[], viewportWidth: number, density: "overview" | "proposal" = "overview") {
  const proposal = density === "proposal"
  const compact = viewportWidth < (proposal ? 470 : 620)
  const children = new Map<string, AgentDraft[]>()
  const ids = new Set(agents.map(agent => agent.id))
  for (const agent of agents) {
    if (!agent.parent_agent_id || !ids.has(agent.parent_agent_id)) continue
    const siblings = children.get(agent.parent_agent_id) ?? []
    siblings.push(agent)
    children.set(agent.parent_agent_id, siblings)
  }

  const nodes = new Map<string, Node>()
  const padding = compact || proposal ? 18 : 26
  const nodeHeight = compact ? 74 : proposal ? 78 : 88
  const nodeWidth = proposal ? 184 : 186
  const column = proposal ? 208 : 224
  const row = nodeHeight + (compact ? 15 : proposal ? 36 : 39)
  let leaf = 0
  let depthCount = 0

  function place(agent: AgentDraft, depth: number): Node | undefined {
    if (nodes.has(agent.id)) return
    const indent = Math.min(depth, 3) * 23
    const node: Node = {
      agent, depth,
      x: compact ? padding + indent : 0,
      y: padding + (compact ? nodes.size : depth) * row,
      width: compact ? viewportWidth - padding * 2 - indent : nodeWidth,
    }
    nodes.set(agent.id, node)
    depthCount = Math.max(depthCount, depth + 1)
    const descendants = (children.get(agent.id) ?? []).flatMap(child => place(child, depth + 1) ?? [])
    if (!compact) {
      const first = descendants[0]
      const last = descendants.at(-1)
      node.x = first && last ? (first.x + last.x) / 2 : padding + column * leaf++
    }
    return node
  }

  // Start from real roots and unattached drafts, then include any remaining nodes in a malformed cycle.
  for (const agent of agents) {
    if (!agent.parent_agent_id || !ids.has(agent.parent_agent_id)) place(agent, 0)
  }
  for (const agent of agents) place(agent, 0)

  const width = compact ? viewportWidth : padding * 2 + nodeWidth + Math.max(0, leaf - 1) * column
  const height = padding * 2 + nodeHeight + Math.max(0, (compact ? nodes.size : depthCount) - 1) * row
  const edges = [...nodes.values()].flatMap(child => {
    const parent = child.agent.parent_agent_id ? nodes.get(child.agent.parent_agent_id) : undefined
    return parent ? [{ parent, child, path: teamConnector(parent, child, compact, nodeHeight) }] : []
  })
  return { compact, width, height, nodeHeight, nodes: [...nodes.values()], edges }
}

function teamConnector(parent: Node, child: Node, compact: boolean, nodeHeight: number) {
  if (parent === child) {
    const x = parent.x + parent.width
    const y = parent.y + nodeHeight / 2
    return `M ${x} ${y - 12} C ${x + 17} ${y - 12}, ${x + 17} ${y + 12}, ${x} ${y + 12}`
  }

  if (compact || child.y <= parent.y) {
    const descending = parent.y < child.y
    const x = parent.x + 12
    const y = descending ? parent.y + nodeHeight : parent.y
    const end = child.y + nodeHeight / 2
    const bend = Math.min(parent.x, child.x) - 10
    const lead = descending ? 15 : -15
    return `M ${x} ${y} C ${x} ${y + lead}, ${bend} ${y + lead}, ${bend} ${(y + end) / 2} S ${bend} ${end}, ${child.x} ${end}`
  }

  const x = parent.x + parent.width / 2
  const y = parent.y + nodeHeight
  const endX = child.x + child.width / 2
  const bend = (y + child.y) / 2
  return `M ${x} ${y} C ${x} ${bend}, ${endX} ${bend}, ${endX} ${child.y}`
}
