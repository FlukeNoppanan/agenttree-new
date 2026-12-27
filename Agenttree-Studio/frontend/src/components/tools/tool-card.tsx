import { TechnologyArt } from "@/components/technology/technology-art"
import { FlaskConical, LoaderCircle, Pencil, RefreshCw, Search, Sparkles, Trash2 } from "lucide-react"
import { useTranslation } from "react-i18next"

import { ToolMotion } from "@/components/motion/creative-signals"
import { MotionCheck } from "@/components/motion/motion-feedback"
import { riskBadgeVariant } from "@/components/tools/proposed-tools-approval-panel"
import { ToolStatusBadge } from "@/components/tools/tool-status-badge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { CardDescription, CardTitle } from "@/components/ui/card"
import type { ToolConnection, ToolRiskLevel } from "@/lib/api"

export type ToolCardOperation = "test" | "discover" | "delete" | null
export interface ToolCardFeedback { tone: "success" | "error"; message: string }

function inferredRiskLevel(tool: ToolConnection): ToolRiskLevel {
  if (tool.risk_level) return tool.risk_level
  if (tool.tool_type === "builtin" || tool.tool_type === "artifact") return "read_only"
  if (tool.tool_type === "http_api") {
    const method = String(tool.configuration?.method ?? "GET").toUpperCase()
    return method === "GET" || method === "HEAD" ? "external_network" : "write"
  }
  return "external_network"
}

export function ToolCard({ tool, operation, feedback, onTest, onDiscover, onExecute, onEdit, onDelete, onDetails }: { tool: ToolConnection; operation: ToolCardOperation; feedback?: ToolCardFeedback; onTest: () => void; onDiscover: () => void; onExecute: () => void; onEdit: () => void; onDelete: () => void; onDetails?: () => void }) {
  const { t, i18n } = useTranslation()
  const busy = operation !== null
  const kind = tool.tool_type === "mcp" || tool.tool_type === "artifact" ? tool.tool_type : "http"
  const checked = tool.last_checked_at ? new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(new Date(tool.last_checked_at)) : t("common.never")
  const typeLabel = tool.tool_type === "mcp" ? "MCP" : tool.tool_type === "builtin" ? "Built-in" : tool.tool_type === "artifact" ? "Artifact" : "HTTP API"
  const risk = inferredRiskLevel(tool)
  const isAutoCreated = Boolean(tool.auto_created || tool.configuration?.auto_created)
  return <article aria-label={tool.name} className="product-panel motion-card tech-section tech-interactive h-full"><TechnologyArt kind={kind === "artifact" ? "archive" : kind === "mcp" ? "signal" : "circuit"} location="configured-tool" seed={tool.id} className="tech-corner" /><div><div className="flex items-start justify-between gap-3"><div className="flex min-w-0 items-start gap-3"><span className="motion-card-icon grid size-10 shrink-0 place-items-center rounded-xl bg-info/10 text-info"><ToolMotion kind={kind} active={operation === "discover" || operation === "test"} /></span><div className="min-w-0"><CardTitle className="break-words">{tool.name}</CardTitle><CardDescription className="mt-1 break-words">{tool.description || (tool.tool_type === "mcp" ? t("toolUx.mcpConnection") : t("toolUx.httpTool"))}</CardDescription><div className="mt-1.5 flex flex-wrap items-center gap-1.5"><Badge variant={riskBadgeVariant(risk)} data-risk-level={risk}>{t(`proposedTools.risk.${risk}`)}</Badge>{isAutoCreated && <Badge variant="info" data-auto-created="true" className="inline-flex items-center gap-1"><Sparkles className="size-3" aria-hidden="true" />{t("proposedTools.autoCreatedBadge")}</Badge>}</div></div></div><ToolStatusBadge status={tool.status} /></div></div><div className="mt-3"><div className="flex flex-wrap gap-x-8 gap-y-3 text-sm"><div><p className="text-xs text-muted-foreground">{t("toolUx.type")}</p><p className="mt-1 font-medium">{typeLabel}</p></div>{tool.tool_type === "mcp" ? <div><p className="text-xs text-muted-foreground">{t("toolUx.transport")}</p><p className="mt-1 text-xs">{tool.transport_type === "streamable_http" ? "Streamable HTTP" : tool.transport_type || "—"}</p></div> : null}{tool.tool_type === "mcp" ? <div><p className="text-xs text-muted-foreground">{t("nav.tools")}</p><p className="mt-1 font-medium">{tool.discovered_tools.length}</p></div> : null}<div><p className="text-xs text-muted-foreground">{t("toolUx.assigned")}</p><p className="mt-1 font-medium">{t("toolUx.agentsCount", { count: tool.assigned_agents_count })}</p></div><div><p className="text-xs text-muted-foreground">{t("toolUx.lastChecked")}</p><p className="mt-1 text-xs">{checked}</p></div></div>{feedback ? <div className={`motion-result mt-3 rounded-lg border px-3 py-2 text-sm ${feedback.tone === "success" ? "border-success/25 bg-success/8 text-success" : "border-destructive/25 bg-destructive/8 text-destructive"}`}>{feedback.tone === "success" && <MotionCheck />}{feedback.message}</div> : tool.last_error ? <p className="mt-3 text-xs text-destructive">{tool.last_error}</p> : null}<div className="mt-3 flex flex-wrap gap-2">{onDetails && <Button onClick={onDetails}>{t("globalProduct.toolDetails")}</Button>}<Button variant="outline" disabled={busy || !tool.enabled} onClick={onTest}>{operation === "test" ? <ToolMotion kind={kind} active /> : <RefreshCw className="size-4" />}{operation === "test" ? t("toolUx.testing") : t("toolUx.testConnection")}</Button>{tool.tool_type === "mcp" ? <Button variant="outline" disabled={busy || !tool.enabled} onClick={onDiscover}>{operation === "discover" ? <ToolMotion kind="mcp" active /> : <Search className="size-4" />}{operation === "discover" ? t("toolUx.discovering") : t("toolUx.discoverTools")}</Button> : null}<Button variant="ghost" disabled={busy || tool.status !== "connected"} onClick={onExecute}><FlaskConical className="size-4" />{t("toolUx.testExecute")}</Button><Button variant="ghost" disabled={busy} onClick={onEdit}><Pencil className="size-4" />{t("common.edit")}</Button><Button variant="ghost" disabled={busy} className="text-destructive" onClick={onDelete}>{operation === "delete" ? <LoaderCircle className="size-4 animate-spin" /> : <Trash2 className="size-4" />}{t("common.delete")}</Button></div></div></article>
}
