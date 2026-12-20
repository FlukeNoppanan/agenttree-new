import { ArrowUpRight, Box, Cable, CircleDot, Cpu, Orbit, Sparkles, Zap } from "lucide-react"
import { useTranslation } from "react-i18next"

import { AgentRoleIcon } from "@/components/agent-role-icon"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import type { AgentDraft, AgentType, ProviderConnection, ProviderModel, ToolConnection, TreeDetail } from "@/lib/api"

export function AgentAvatar({ role }: { role: AgentType }) {
  return <span className="team-agent-avatar" data-role={role} aria-hidden="true">
    <span className="team-avatar-orbit" /><AgentRoleIcon role={role} />
  </span>
}


export function agentModelName(agent: AgentDraft, models: ProviderModel[]) {
  return models.find(model => model.provider_connection_id === agent.provider_connection_id && model.model_id === agent.model_id)?.display_name || agent.model_id
}

const providerIcons = {
  openai: Orbit, gemini: Sparkles, groq: Zap, openrouter: ArrowUpRight,
  cerebras: Cpu, openai_compatible: Cable, ollama: Box,
}

interface Props {
  selected: AgentDraft | null
  tree: TreeDetail
  providers: ProviderConnection[]
  models: ProviderModel[]
  tools: ToolConnection[]
  onClose: () => void
  returnFocus: () => void
  editAction?: { label: string; onClick: () => void }
}

export function AgentDetailDrawer({ selected, tree, providers, models, tools, onClose, returnFocus, editAction }: Props) {
  const { t } = useTranslation()
  const { agents, tool_assignments } = tree.version
  const assignments = tool_assignments.filter(item => item.agent_config_id === selected?.id)
  const provider = providers.find(item => item.id === selected?.provider_connection_id)
  const ProviderIcon = provider ? providerIcons[provider.provider_type] ?? CircleDot : CircleDot
  const parent = agents.find(agent => agent.id === selected?.parent_agent_id)
  const peers = selected?.settings?.allowed_manager_peer_ids
  return <Dialog open={Boolean(selected)} onOpenChange={open => { if (!open) onClose() }}>
      <DialogContent className="team-agent-drawer" data-motion-panel="drawer" data-testid="agent-detail-drawer" onCloseAutoFocus={event => {
        event.preventDefault()
        returnFocus()
      }}>
        {selected && <>
          <DialogHeader className="team-drawer-heading">
            <AgentAvatar role={selected.agent_type} />
            <div className="min-w-0">
              <DialogTitle className="break-words">{selected.name}</DialogTitle>
              <DialogDescription>{t(`agents.${selected.agent_type}`)}</DialogDescription>
            </div>
          </DialogHeader>
          <section className="team-drawer-section">
            <h3>{t("refinement.responsibilities")}</h3>
            <p className="whitespace-pre-wrap break-words">{selected.description || t("refinement.noResponsibilities")}</p>
            {selected.parent_agent_id && <dl className="team-drawer-parent"><dt>{t("designV3.parent")}</dt><dd>{parent?.name ?? "—"}</dd></dl>}
            {selected.capabilities.length > 0 && <ul className="team-capabilities" aria-label={t("agents.capabilities")}>
              {selected.capabilities.map(capability => <li key={capability}>{capability}</li>)}
            </ul>}
          </section>
          <section className="team-drawer-section team-drawer-model">
            <h3>{t("agents.model")}</h3>
            <p>{agentModelName(selected, models) || t("refinement.modelUnassigned")}</p>
            {selected.provider_connection_id && <p className="team-drawer-provider">
              <ProviderIcon aria-hidden="true" className="size-4 shrink-0" />
              {provider?.name ?? selected.provider_reference?.name ?? t("refinement.providerUnavailable")}
              {selected.provider_reference?.deleted && <span className="ml-2 text-destructive">{t("refinement.resourceRemoved")}</span>}
            </p>}
          </section>
          <details className="motion-expand team-drawer-section">
            <summary>{t("agents.systemInstruction")}</summary>
            <p className="whitespace-pre-wrap break-words">{selected.system_instruction || t("refinement.noInstructions")}</p>
          </details>
          <details className="team-drawer-section">
            <summary>{t("agents.assignedTools")} ({assignments.length})</summary>
            {assignments.length ? <ul className="team-tool-list">
              {assignments.map(item => <li key={item.tool_connection_id}>
                {tools.find(tool => tool.id === item.tool_connection_id)?.name ?? item.tool_reference?.name ?? t("refinement.toolUnavailable")}
                {item.tool_reference?.deleted && <span className="ml-2 text-destructive">{t("refinement.resourceRemoved")}</span>}
              </li>)}
            </ul> : <p>{t("common.none")}</p>}
          </details>
          {selected.settings && Object.keys(selected.settings).length > 0 && <details className="team-drawer-section">
            <summary>{t("refinement.advanced")}</summary>
            {Array.isArray(peers) && peers.length > 0 && <p>{t("treeParity.allowedPeers")} · {peers.map(id => agents.find(agent => agent.id === id)?.name ?? id).join(", ")}</p>}
            <pre className="whitespace-pre-wrap break-words">{JSON.stringify(selected.settings, null, 2)}</pre>
          </details>}
          {editAction && <div className="team-drawer-footer"><Button variant="outline" onClick={editAction.onClick}>{editAction.label}</Button></div>}
        </>}
      </DialogContent>
    </Dialog>
}
