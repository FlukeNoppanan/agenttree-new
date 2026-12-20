import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { ProductMetrics } from "@/components/product-metrics"
import { ToolStatusBadge } from "@/components/tools/tool-status-badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { api, type ToolAssignmentInfo, type ToolConnection } from "@/lib/api"

export function ToolDetails({ tool, onClose, onEdit, onTest }: {
  tool: ToolConnection | null
  onClose: () => void
  onEdit: (tool: ToolConnection) => void
  onTest: (tool: ToolConnection) => void
}) {
  const { t } = useTranslation()
  const [assigned, setAssigned] = useState<ToolAssignmentInfo[]>()
  const [failed, setFailed] = useState(false)
  const identity = tool?.id
  useEffect(() => {
    if (!identity) return
    let active = true
    setAssigned(undefined)
    setFailed(false)
    void api.getToolAssignments(identity).then(result => { if (active) setAssigned(result.assignments) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [identity])
  return <Dialog open={Boolean(tool)} onOpenChange={open => { if (!open) onClose() }}>
    {tool && <DialogContent><DialogHeader><DialogTitle>{tool.name}</DialogTitle>
      <DialogDescription>{tool.description || t("globalProduct.toolDetailHelp")}</DialogDescription></DialogHeader>
      <ProductMetrics entries={[
        {label: t("uiCopy.type"), value: t(`globalProduct.toolTypes.${tool.tool_type}`, {defaultValue: t("systemMonitor.unknown")})},
        {label: t("learningUx.statusFilter"), value: <ToolStatusBadge status={tool.status} />},
        {label: t("globalProduct.toolAssignments"), value: tool.assigned_agents_count},
      ]} />
      <h3 className="product-section-title">{t("toolUx.assigned")}</h3>
      {failed ? <p role="alert">{t("errors.network")}</p> : !assigned ? <p role="status">{t("common.loading")}</p> :
        assigned.length ? <ul className="product-result-list">{assigned.map(item => <li key={item.agent_id}>{item.agent_name} · {item.tree_name}</li>)}</ul> :
          <p className="product-muted">{t("globalProduct.noAssignments")}</p>}
      {tool.discovered_tools.length > 0 && <details className="learning-disclosure">
        <summary>{t("globalProduct.operations")}</summary>
        <ul className="product-result-list">{tool.discovered_tools.map(item => <li key={item.name}>{item.name}</li>)}</ul>
      </details>}
      <p className="product-muted">{t("globalProduct.toolPermission")}</p>
      <DialogFooter><Button variant="outline" disabled={!tool.enabled} onClick={() => onTest(tool)}>{t("toolUx.testConnection")}</Button>
        <Button onClick={() => onEdit(tool)}>{t("toolCatalog.configure")}</Button></DialogFooter>
    </DialogContent>}
  </Dialog>
}
