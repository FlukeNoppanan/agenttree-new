import { TechnologyArt } from "@/components/technology/technology-art"
import { ChevronRight, Network, Wrench } from "lucide-react"
import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { AgentAvatar, AgentDetailDrawer, agentModelName } from "@/components/tree/agent-detail-drawer"
import { layoutTeamGraph } from "@/components/tree/team-graph-layout"
import type { AgentDraft, ProviderConnection, ProviderModel, ToolConnection, TreeDetail } from "@/lib/api"

interface Props {
  canEdit?: boolean
  tree: TreeDetail
  providers: ProviderConnection[]
  models: ProviderModel[]
  tools: ToolConnection[]
  onAssignments?: () => void
}

export function AgentHierarchy({ tree, providers, models, tools, canEdit = false, onAssignments }: Props) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const heading = useId()
  const [selected, setSelected] = useState<AgentDraft | null>(null)
  const [viewportWidth, setViewportWidth] = useState(900)
  const viewport = useRef<HTMLDivElement>(null)
  const origin = useRef<HTMLButtonElement | null>(null)
  const buttons = useRef(new Map<string, HTMLButtonElement>())
  const agents = tree.version.agents
  const toolCount = new Set(tree.version.tool_assignments.map(item => item.tool_connection_id)).size
  const graph = useMemo(() => layoutTeamGraph(agents, viewportWidth), [agents, viewportWidth])

  useLayoutEffect(() => {
    const element = viewport.current
    if (!element) return
    function measure() {
      if (element?.clientWidth) setViewportWidth(element.clientWidth)
    }
    measure()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [tree.id, agents.length])

  useLayoutEffect(() => {
    const element = viewport.current
    if (!element || graph.compact || graph.width <= viewportWidth) return
    const root = graph.nodes.find(node => node.agent.agent_type === "root") ?? graph.nodes[0]
    if (root) element.scrollLeft = root.x + root.width / 2 - viewportWidth / 2
  }, [graph, viewportWidth])

  function moveFocus(event: KeyboardEvent<HTMLButtonElement>, agent: AgentDraft) {
    const index = graph.nodes.findIndex(node => node.agent.id === agent.id)
    let id: string | null | undefined
    switch (event.key) {
      case "ArrowDown": id = graph.nodes.find(node => node.agent.parent_agent_id === agent.id && node.agent.id !== agent.id)?.agent.id; break
      case "ArrowUp": id = agent.parent_agent_id; break
      case "ArrowRight": id = graph.nodes[index + 1]?.agent.id; break
      case "ArrowLeft": id = graph.nodes[index - 1]?.agent.id; break
      case "Home": id = graph.nodes[0]?.agent.id; break
      case "End": id = graph.nodes.at(-1)?.agent.id; break
    }
    const target = id && buttons.current.get(id)
    if (target) {
      event.preventDefault()
      target.focus()
    }
  }

  return <>
    <section className="team-graph" aria-labelledby={heading}>
      <header className="team-graph-heading">
        <h2 id={heading}><Network aria-hidden="true" />{t("refinement.structure")}</h2>
        <div className="team-graph-summary">
          <span>{t("refinement.agentCount", { count: agents.length })}</span>
          {onAssignments && <button type="button" onClick={onAssignments}><Wrench aria-hidden="true" />{t("refinement.toolCount", { count: toolCount })}<ChevronRight aria-hidden="true" /></button>}
        </div>
      </header>
      {agents.length ? <>
        <div ref={viewport} className="team-graph-viewport tech-graph-decor overflow-x-auto" data-testid="tree-canvas" data-layout={graph.compact ? "compact" : "wide"}>
          <TechnologyArt kind="neural" location="team-overview-frame" className="tech-canvas-mark" ambient />
          <div className="team-graph-content" style={{ width: graph.width, height: graph.height }} data-long={agents.length > 9}>
            <svg className="team-graph-wires" width={graph.width} height={graph.height} aria-hidden="true">
              {graph.edges.map(({ parent, child, path }) => <path key={child.agent.id} d={path} data-from={parent.agent.id} data-to={child.agent.id}
                data-role={child.agent.agent_type} data-selected={selected?.id === parent.agent.id || selected?.id === child.agent.id} />)}
            </svg>
            {graph.nodes.map(({ agent, x, y, width }) => {
              const role = t(`agents.${agent.agent_type}`)
              const model = agentModelName(agent, models) || t("refinement.modelUnassigned")
              return <button key={agent.id} type="button" className="team-graph-node"
                ref={element => { if (element) buttons.current.set(agent.id, element); else buttons.current.delete(agent.id) }}
                style={{ left: x, top: y, width, height: graph.nodeHeight }}
                aria-label={`${agent.name}, ${role}, ${model}`} aria-haspopup="dialog"
                aria-expanded={selected?.id === agent.id}
                data-agent-id={agent.id} data-parent-id={agent.parent_agent_id ?? undefined} data-role={agent.agent_type}
                onKeyDown={event => moveFocus(event, agent)}
                onClick={event => { origin.current = event.currentTarget; setSelected(agent) }}>
                <AgentAvatar role={agent.agent_type} />
                <span className="team-graph-copy">
                  <small>{role}</small><strong title={agent.name}>{agent.name}</strong>
                  {agent.model_id && <span className="team-model-chip" title={model}>{model}</span>}
                </span>
              </button>
            })}
          </div>
        </div>
        {!graph.compact && graph.width > viewportWidth && <p className="team-graph-scroll-hint">{t("refinement.graphScroll")}</p>}
      </> : <p className="team-empty">{t("refinement.noMembers")}</p>}
    </section>
    <AgentDetailDrawer selected={selected} tree={tree} providers={providers} models={models} tools={tools}
      onClose={() => setSelected(null)} returnFocus={() => origin.current?.focus()}
      editAction={canEdit && selected ? {
        label: t("treeV3.editAgent"),
        onClick: () => navigate(`/trees/${tree.id}/edit?agent=${encodeURIComponent(selected.id)}`),
      } : undefined} />
  </>
}
