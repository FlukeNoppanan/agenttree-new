import { TechnologyArt } from "@/components/technology/technology-art"
import { Maximize, Minus, Network, Plus } from "lucide-react"
import { useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from "react"
import { useTranslation } from "react-i18next"

import { AgentAvatar } from "@/components/tree/agent-detail-drawer"
import { layoutTeamGraph } from "@/components/tree/team-graph-layout"
import type { AgentDraft, ArchitectProposal } from "@/lib/api"

interface BlueprintProps {
  agents: AgentDraft[]
  details: ReadonlyMap<string, ArchitectProposal["agents"][number]>
  selectedId: string | null
  issuesByAgent?: ReadonlyMap<string, string[]>
  inspectorId: string
  inspectorToggle?: ReactNode
  onSelect: (agent: AgentDraft, trigger: HTMLButtonElement) => void
}

export function ArchitectBlueprint({ agents, details, selectedId, inspectorId, issuesByAgent, inspectorToggle, onSelect }: BlueprintProps) {
  const { t } = useTranslation()
  const [width, setWidth] = useState(640)
  const [height, setHeight] = useState(420)
  const [zoom, setZoom] = useState<number | "fit">()
  const viewport = useRef<HTMLDivElement>(null)
  const nodes = useRef(new Map<string, HTMLButtonElement>())
  const drag = useRef<{ pointer: number; x: number; y: number; left: number; top: number }>(null)
  const graph = useMemo(() => layoutTeamGraph(agents, width, "proposal"), [agents, width])
  const fit = Math.min(1, width / graph.width, height / graph.height)
  const scale = graph.compact ? 1 : zoom === "fit" ? fit : zoom ?? Math.max(0.85, fit)
  const fitState = !graph.compact && Math.abs(scale - fit) < 0.01

  useLayoutEffect(() => {
    const element = viewport.current
    if (!element) return
    const measure = () => {
      if (element.clientWidth) setWidth(element.clientWidth)
      if (element.clientHeight) setHeight(element.clientHeight)
    }
    measure()
    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useLayoutEffect(() => {
    const element = viewport.current
    if (!element) return
    const root = graph.nodes.find(node => node.agent.agent_type === "root") ?? graph.nodes[0]
    if (root && !graph.compact) element.scrollLeft = (root.x + root.width / 2) * scale - width / 2
  }, [graph, scale, width])

  function startPan(event: PointerEvent<HTMLDivElement>) {
    const element = event.currentTarget
    if (event.pointerType !== "mouse" || event.button !== 0 || (event.target as HTMLElement).closest("button")) return
    if (element.scrollWidth <= element.clientWidth && element.scrollHeight <= element.clientHeight) return
    drag.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, left: element.scrollLeft, top: element.scrollTop }
    element.setPointerCapture(event.pointerId)
    element.dataset.panning = "true"
  }

  function pan(event: PointerEvent<HTMLDivElement>) {
    const start = drag.current
    if (start?.pointer !== event.pointerId) return
    event.currentTarget.scrollLeft = start.left + start.x - event.clientX
    event.currentTarget.scrollTop = start.top + start.y - event.clientY
  }

  function endPan(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.pointer !== event.pointerId) return
    drag.current = null
    delete event.currentTarget.dataset.panning
  }

  function move(event: KeyboardEvent<HTMLButtonElement>, agent: AgentDraft) {
    const index = graph.nodes.findIndex(node => node.agent.id === agent.id)
    let next: string | null | undefined
    switch (event.key) {
      case "ArrowUp": next = agent.parent_agent_id; break
      case "ArrowDown": next = graph.nodes.find(node => node.agent.parent_agent_id === agent.id)?.agent.id; break
      case "ArrowLeft": next = graph.nodes[index - 1]?.agent.id; break
      case "ArrowRight": next = graph.nodes[index + 1]?.agent.id; break
      case "Home": next = graph.nodes[0]?.agent.id; break
      case "End": next = graph.nodes.at(-1)?.agent.id; break
    }
    const target = next ? nodes.current.get(next) : undefined
    if (target) {
      event.preventDefault()
      target.focus()
    }
  }

  const roleDelay = { root: 0, manager: 75, specialist: 145 }
  const large = graph.nodes.length > 24
  const minimumZoom = Math.min(0.7, fit)
  return <section className="team-graph architect-blueprint" data-large={large} aria-label={t("architect.hierarchy")}>
    <header className="team-graph-heading">
      <h3><Network aria-hidden="true" />{t("proposal.blueprint")}</h3>
      <div className="architect-canvas-controls">
      {!graph.compact && <div className="architect-zoom" role="group" aria-label={t("proposal.zoom")}>
        <button type="button" onClick={() => setZoom(Math.max(minimumZoom, scale - 0.15))} disabled={scale <= minimumZoom}
          title={t("proposal.zoomOut")} aria-label={t("proposal.zoomOut")}><Minus aria-hidden="true" /></button>
        <button type="button" onClick={() => setZoom("fit")} disabled={fitState}
          title={t("proposal.fitWidth")} aria-label={t("proposal.fitWidth")}><Maximize aria-hidden="true" /></button>
        <button type="button" onClick={() => setZoom(Math.min(1, scale + 0.15))} disabled={scale >= 1}
          title={t("proposal.zoomIn")} aria-label={t("proposal.zoomIn")}><Plus aria-hidden="true" /></button>
      </div>}
      {inspectorToggle}
      </div>
    </header>
    <div ref={viewport} tabIndex={0} aria-label={t("proposal.blueprint")} className="team-graph-viewport tech-graph-decor architect-blueprint-viewport overflow-x-auto" data-layout={graph.compact ? "compact" : "wide"}
      onPointerDown={startPan} onPointerMove={pan} onLostPointerCapture={endPan}>
      <TechnologyArt kind="circuit" location="proposal-blueprint-corner" className="tech-canvas-mark" ambient />
      <div className="architect-blueprint-frame" style={{ width: graph.width * scale, height: graph.height * scale }}>
        <div className="team-graph-content" style={{ width: graph.width, height: graph.height, transform: `scale(${scale})` }}>
          <svg className="team-graph-wires" width={graph.width} height={graph.height} aria-hidden="true">
            {graph.edges.map(({ parent, child, path }) => <path key={child.agent.id} d={path} pathLength={1} style={{ "--node-delay": `${45 + roleDelay[child.agent.agent_type]}ms` } as CSSProperties}
              data-from={parent.agent.id} data-to={child.agent.id} data-role={child.agent.agent_type}
              data-selected={selectedId === parent.agent.id || selectedId === child.agent.id} />)}
            {!large && <g className="blueprint-reveal-particles creative-extra">
              {graph.edges.slice(0,12).map(({child,path}) => <circle key={child.agent.id} cx="0" cy="0" r="3"
                style={{ "--node-delay": `${110 + roleDelay[child.agent.agent_type]}ms`, offsetPath: `path("${path}")` } as CSSProperties} />)}
            </g>}
          </svg>
          {graph.nodes.map(({ agent, x, y, width: nodeWidth }) => {
            const role = t(`architect.roles.${agent.agent_type}`)
            const model = details.get(agent.id)?.model?.model_id ?? agent.model_id
            return <button key={agent.id} type="button" className="team-graph-node"
              ref={element => { if (element) nodes.current.set(agent.id, element); else nodes.current.delete(agent.id) }}
              style={{ left: x, top: y, width: nodeWidth, height: graph.nodeHeight, "--node-delay": `${roleDelay[agent.agent_type]}ms` } as CSSProperties}
              aria-label={[agent.name, role, model, issuesByAgent?.has(agent.id) ? t("architect.validationIssues") : null].filter(Boolean).join(", ")}
              aria-controls={inspectorId} aria-pressed={selectedId === agent.id}
              data-agent-id={agent.id} data-validation-issue={issuesByAgent?.has(agent.id) || undefined} data-role={agent.agent_type}
              onKeyDown={event => move(event, agent)} onClick={event => onSelect(agent, event.currentTarget)}>
              {!large && <span className="blueprint-fragments creative-extra" aria-hidden="true"><i /><i /></span>}
              <span className="tech-node-emblem" aria-hidden="true" />
              <AgentAvatar role={agent.agent_type} />
              <span className="team-graph-copy">
                <small>{role}</small><strong title={agent.name}>{agent.name}</strong>
                {model && <span className="team-model-chip" title={model}>{model}</span>}
              </span>
            </button>
          })}
        </div>
      </div>
    </div>
    {graph.width * scale > width && <p className="team-graph-scroll-hint">{t("refinement.graphScroll")}</p>}
  </section>
}
