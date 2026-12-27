import { AlertTriangle, CheckCircle2, ExternalLink, KeyRound, Plus, Settings, Sparkles, Wrench } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"

import { useChatFirstBridge } from "@/components/chat-first/context"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select } from "@/components/ui/select"
import {
  api,
  type ApprovedToolCreation,
  type ProposedToolCreation,
  type ProvisioningSummary,
  type Secret,
  type ToolRiskLevel,
} from "@/lib/api"
import "./proposed-tools-approval-panel.css"

export interface ProposedToolDecision {
  enabled: boolean
  secret_id: string | null
}

export interface MissingCapabilityItem {
  agent_id?: string
  requested_capability: string
  kind: string
  reason: string
  recommended_action?: string
}

export function buildInitialToolDecisions(
  proposedTools: ProposedToolCreation[] | undefined,
): Record<string, ProposedToolDecision> {
  const result: Record<string, ProposedToolDecision> = {}
  for (const item of proposedTools ?? []) {
    result[item.proposal_tool_id] = { enabled: true, secret_id: null }
  }
  return result
}

export function extractApprovalPayloads(
  proposedTools: ProposedToolCreation[] | undefined,
  decisions: Record<string, ProposedToolDecision>,
): {
  approved_tool_creations: ApprovedToolCreation[]
  approved_tool_bindings: string[]
} {
  const creations: ApprovedToolCreation[] = []
  const bindings: string[] = []
  const seenBindings = new Set<string>()
  for (const item of proposedTools ?? []) {
    const decision = decisions[item.proposal_tool_id] ?? { enabled: true, secret_id: null }
    if (!decision.enabled) continue
    if (item.action === "bind_existing") {
      if (item.existing_tool_id && !seenBindings.has(item.existing_tool_id)) {
        seenBindings.add(item.existing_tool_id)
        bindings.push(item.existing_tool_id)
      }
      creations.push({
        proposal_tool_id: item.proposal_tool_id,
        enabled: true,
      })
    } else {
      creations.push({
        proposal_tool_id: item.proposal_tool_id,
        secret_id: decision.secret_id || null,
        enabled: true,
      })
    }
  }
  return {
    approved_tool_creations: creations,
    approved_tool_bindings: bindings,
  }
}

export function riskBadgeVariant(risk: ToolRiskLevel | undefined): "secondary" | "info" | "warning" {
  if (risk === "write") return "warning"
  if (risk === "read_only") return "secondary"
  return "info"
}

const DEBUG_REASON_PATTERN =
  /No registered Tool in Tool\/MCP Registry|Required for ['"][^'"]+['"]|Matched verified |Brief\/specification explicitly requests|Required (?:builtin|artifact|mcp|http_api) tool for:|Safely evaluate a deterministic arithmetic|Create and update run-scoped artifacts|Performs exact arithmetic and numeric calculations|Formats results into clean structured tables|Computes word, character, and text statistics|Creates downloadable report and summary files|Stores and retrieves structured entities|Supports structured step-by-step multi-stage|Reads and writes project files inside|Looks up structured reference records/i

export function resolveToolProfileKey(item: ProposedToolCreation): string | null {
  const builtinKind = typeof item.draft_config?.builtin_kind === "string"
    ? item.draft_config.builtin_kind.trim().toLowerCase()
    : ""
  if (builtinKind && ["calculator", "data_formatter", "text_stats", "local_data_lookup"].includes(builtinKind)) {
    return builtinKind
  }
  const pkgId = (item.catalog_package_id ?? "").trim().toLowerCase()
  if (
    pkgId
    && [
      "artifact-output",
      "mcp-memory",
      "mcp-sequential-thinking",
      "filesystem-workspace",
      "web-api-request",
      "github-account-api",
      "generic-mcp-http",
    ].includes(pkgId)
  ) {
    return pkgId
  }
  const lowerName = (item.name ?? "").toLowerCase()
  if (item.tool_type === "artifact" || lowerName.includes("artifact")) return "artifact-output"
  if (lowerName.includes("calculator") || lowerName.includes("เครื่องคิดเลข")) return "calculator"
  if (lowerName.includes("formatter")) return "data_formatter"
  if (lowerName.includes("text stats") || lowerName.includes("text_stats")) return "text_stats"
  if (lowerName.includes("local data lookup") || lowerName.includes("local_data_lookup")) return "local_data_lookup"
  if (item.tool_type === "http_api") return "http_api"
  if (item.tool_type === "mcp") return "mcp_server"
  return null
}

function coveredCapabilitiesForTool(item: ProposedToolCreation): string[] {
  const key = resolveToolProfileKey(item)
  switch (key) {
    case "calculator":
      return ["calculation"]
    case "artifact-output":
      return ["file_artifact"]
    case "data_formatter":
      return ["data_formatting"]
    case "text_stats":
      return ["text_stats"]
    case "local_data_lookup":
    case "http_api":
    case "web-api-request":
    case "github-account-api":
      return ["data_lookup"]
    case "mcp-memory":
      return ["knowledge_graph"]
    case "mcp-sequential-thinking":
      return ["sequential_thinking"]
    case "filesystem-workspace":
      return ["filesystem_workspace"]
    default:
      return []
  }
}

export function filterAndDedupeMissingCapabilities(
  missingCapabilities: MissingCapabilityItem[],
  proposedTools: ProposedToolCreation[],
): MissingCapabilityItem[] {
  const covered = new Set<string>()
  for (const tool of proposedTools) {
    for (const cap of coveredCapabilitiesForTool(tool)) {
      covered.add(cap)
    }
  }
  const seen = new Set<string>()
  const result: MissingCapabilityItem[] = []
  for (const item of missingCapabilities) {
    const capKey = (item.requested_capability || "").trim().toLowerCase()
    if (item.kind === "tool" && covered.has(capKey)) continue
    const dedupeKey = `${capKey}::${item.kind}`
    if (seen.has(dedupeKey)) continue
    seen.add(dedupeKey)
    result.push(item)
  }
  return result
}

export function ProposedToolsApprovalPanel({
  proposedTools,
  agents = [],
  decisions,
  onDecisionChange,
  missingCapabilities = [],
  provisioningSummary = null,
  disabled = false,
  compact = false,
}: {
  proposedTools: ProposedToolCreation[]
  agents?: Array<{ id?: string; name: string; role?: string }>
  decisions: Record<string, ProposedToolDecision>
  onDecisionChange: (proposalToolId: string, patch: Partial<ProposedToolDecision>) => void
  missingCapabilities?: MissingCapabilityItem[]
  provisioningSummary?: ProvisioningSummary | null
  disabled?: boolean
  compact?: boolean
}) {
  const { t } = useTranslation()
  const { openSettings } = useChatFirstBridge()
  const [secrets, setSecrets] = useState<Secret[]>([])
  const [secretsLoaded, setSecretsLoaded] = useState(false)
  const [creatingForId, setCreatingForId] = useState<string | null>(null)
  const [secretName, setSecretName] = useState("")
  const [secretValue, setSecretValue] = useState("")
  const [secretSaving, setSecretSaving] = useState(false)
  const [secretError, setSecretError] = useState("")

  const hasSecretNeed = useMemo(
    () => proposedTools.some(item => item.requires_secret),
    [proposedTools],
  )

  useEffect(() => {
    if (!hasSecretNeed || secretsLoaded) return
    let active = true
    api.listSecrets()
      .then(items => {
        if (!active) return
        setSecrets(items)
        setSecretsLoaded(true)
      })
      .catch(() => {
        if (active) setSecretsLoaded(true)
      })
    return () => { active = false }
  }, [hasSecretNeed, secretsLoaded])

  const agentNameById = useMemo(() => {
    const map = new Map<string, string>()
    for (const agent of agents) {
      if (agent.id) map.set(agent.id, agent.name)
    }
    return map
  }, [agents])

  const existingTools = useMemo(
    () => proposedTools.filter(item => item.action === "bind_existing"),
    [proposedTools],
  )
  const newTools = useMemo(
    () => proposedTools.filter(item => item.action !== "bind_existing"),
    [proposedTools],
  )
  const unresolvedGaps = useMemo(
    () => filterAndDedupeMissingCapabilities(missingCapabilities, proposedTools),
    [missingCapabilities, proposedTools],
  )

  const formatTargets = (ids: string[]) =>
    ids.map(id => agentNameById.get(id) ?? id).join(", ")

  function humanToolCopy(item: ProposedToolCreation): { reason: string; description: string } {
    const profileKey = resolveToolProfileKey(item)
    const rawReason = (item.reason || "").trim()
    const rawDesc = (item.description || "").trim()
    const profileReason = profileKey
      ? t(`proposedTools.human.profiles.${profileKey}.reason`, { defaultValue: "" })
      : ""
    const profileDesc = profileKey
      ? t(`proposedTools.human.profiles.${profileKey}.description`, { defaultValue: "" })
      : ""
    const reason = item.action === "bind_existing"
      ? t("proposedTools.human.bindExistingReason", { name: item.name })
      : profileReason || (!rawReason || DEBUG_REASON_PATTERN.test(rawReason)
        ? t("proposedTools.human.genericReason", { name: item.name })
        : rawReason)
    const description = profileDesc || (!rawDesc || DEBUG_REASON_PATTERN.test(rawDesc)
      ? ""
      : rawDesc)
    return { reason, description }
  }

  function humanGapCopy(item: MissingCapabilityItem): { label: string; reason: string } {
    const capKey = (item.requested_capability || "").trim().toLowerCase()
    const label = t(`proposedTools.human.gaps.${capKey}.label`, {
      defaultValue: item.requested_capability.replace(/_/g, " "),
    })
    const mappedReason = t(`proposedTools.human.gaps.${capKey}.reason`, { defaultValue: "" })
    const rawReason = (item.reason || "").trim()
    const reason = mappedReason || (!rawReason || DEBUG_REASON_PATTERN.test(rawReason)
      ? t("proposedTools.human.gaps.genericReason", { capability: label })
      : rawReason)
    return { label, reason }
  }

  async function createInlineSecret(proposalToolId: string) {
    const trimmedName = secretName.trim()
    const trimmedVal = secretValue.trim()
    if (!trimmedName || !trimmedVal || secretSaving) return
    setSecretSaving(true)
    setSecretError("")
    try {
      const created = await api.createSecret({
        name: trimmedName,
        secret_type: "api_key",
        value: trimmedVal,
      })
      setSecretValue("")
      setSecretName("")
      setCreatingForId(null)
      setSecrets(prev => [created, ...prev.filter(item => item.id !== created.id)])
      onDecisionChange(proposalToolId, { secret_id: created.id })
    } catch (error) {
      setSecretError(error instanceof Error ? error.message : t("proposedTools.secretCreateFailed"))
    } finally {
      setSecretSaving(false)
    }
  }

  function renderItem(item: ProposedToolCreation) {
    const decision = decisions[item.proposal_tool_id] ?? { enabled: true, secret_id: null }
    const isChecked = decision.enabled
    const isNew = item.action !== "bind_existing"
    const isInlineOpen = creatingForId === item.proposal_tool_id
    const draftSummary: Record<string, unknown> = {}
    if (item.catalog_package_id) draftSummary.catalog_package_id = item.catalog_package_id
    if (item.existing_tool_id) draftSummary.existing_tool_id = item.existing_tool_id
    if (item.draft_config && Object.keys(item.draft_config).length > 0) {
      Object.assign(draftSummary, item.draft_config)
    }

    const copy = humanToolCopy(item)

    return (
      <div key={item.proposal_tool_id} className="ptap-item" data-tool-action={item.action}>
        <div className="ptap-item-top">
          <input
            type="checkbox"
            className="ptap-item-check"
            aria-label={t(isNew ? "proposedTools.approveCreateAria" : "proposedTools.approveBindAria", { name: item.name })}
            checked={isChecked}
            disabled={disabled}
            onChange={event => onDecisionChange(item.proposal_tool_id, { enabled: event.target.checked })}
          />
          <div className="ptap-item-body">
            <div className="ptap-item-head">
              <span className="ptap-item-name">{item.name}</span>
              <Badge variant={isNew ? "info" : "secondary"}>
                {t(`proposedTools.actions.${item.action}`, { defaultValue: item.action })}
              </Badge>
              <Badge variant={riskBadgeVariant(item.risk_level)}>
                {t(`proposedTools.risk.${item.risk_level}`, { defaultValue: item.risk_level })}
              </Badge>
              <Badge variant="secondary">
                {t(`globalProduct.toolTypes.${item.tool_type}`, { defaultValue: item.tool_type })}
              </Badge>
            </div>
            {item.target_agent_ids.length > 0 && (
              <p className="ptap-item-meta">
                {t("proposedTools.targetAgents")}: {formatTargets(item.target_agent_ids)}
              </p>
            )}
            <details className="ptap-details">
              <summary>{t("proposedTools.previewDetails")}</summary>
              <div className="ptap-details-body">
                <p className="ptap-item-meta">
                  <strong>{t("proposedTools.reason")}:</strong> {copy.reason}
                </p>
                {copy.description && (
                  <p className="ptap-item-meta">{copy.description}</p>
                )}
                {item.source_url && (
                  <p className="ptap-item-meta">
                    <strong>{t("proposedTools.sourceUrl")}:</strong>{" "}
                    <a
                      href={item.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-primary underline"
                    >
                      {item.source_url}
                      <ExternalLink className="size-3" aria-hidden="true" />
                    </a>
                  </p>
                )}
                {Object.keys(draftSummary).length > 0 && (
                  <details className="ptap-tech-details">
                    <summary>{t("proposedTools.technicalConfig")}</summary>
                    <pre className="ptap-config-pre">{JSON.stringify(draftSummary, null, 2)}</pre>
                  </details>
                )}
              </div>
            </details>
          </div>
        </div>

        {isNew && item.requires_secret && isChecked && (
          <div className="ptap-secret-box">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                <KeyRound className="size-3.5 text-primary" aria-hidden="true" />
                {t("proposedTools.secretRequired")}
              </span>
              {item.secret_hint && (
                <span className="text-xs text-muted-foreground">{item.secret_hint}</span>
              )}
            </div>
            <div className="ptap-secret-row">
              <Select
                aria-label={t("proposedTools.selectSecretAria", { name: item.name })}
                value={decision.secret_id ?? ""}
                disabled={disabled}
                onChange={event => onDecisionChange(item.proposal_tool_id, { secret_id: event.target.value || null })}
              >
                <option value="">{t("proposedTools.noSecretYet")}</option>
                {secrets.map(sec => (
                  <option key={sec.id} value={sec.id}>{sec.name}</option>
                ))}
              </Select>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={disabled}
                onClick={() => {
                  setSecretError("")
                  setCreatingForId(current => current === item.proposal_tool_id ? null : item.proposal_tool_id)
                  setSecretName(`${item.name} Key`.slice(0, 120))
                  setSecretValue("")
                }}
              >
                <Plus className="size-3.5" aria-hidden="true" />
                {t("proposedTools.createSecretInline")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => openSettings("secrets")}
              >
                <Settings className="size-3.5" aria-hidden="true" />
                {t("proposedTools.manageSecrets")}
              </Button>
            </div>

            {isInlineOpen && (
              <div className="ptap-inline-secret" role="group" aria-label={t("proposedTools.createSecretInline")}>
                <div className="ptap-inline-secret-fields">
                  <div className="space-y-1">
                    <Label htmlFor={`inline-secret-name-${item.proposal_tool_id}`} className="text-xs">
                      {t("proposedTools.secretNameLabel")}
                    </Label>
                    <Input
                      id={`inline-secret-name-${item.proposal_tool_id}`}
                      value={secretName}
                      placeholder={t("proposedTools.secretNamePlaceholder")}
                      onChange={event => setSecretName(event.target.value)}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor={`inline-secret-val-${item.proposal_tool_id}`} className="text-xs">
                      {t("proposedTools.secretValueLabel")}
                    </Label>
                    <Input
                      id={`inline-secret-val-${item.proposal_tool_id}`}
                      type="password"
                      autoComplete="off"
                      value={secretValue}
                      placeholder={t("proposedTools.secretValuePlaceholder")}
                      onChange={event => setSecretValue(event.target.value)}
                    />
                  </div>
                </div>
                {secretError && <p role="alert" className="text-xs text-destructive">{secretError}</p>}
                <div className="flex items-center gap-2 justify-end">
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={secretSaving}
                    onClick={() => {
                      setCreatingForId(null)
                      setSecretValue("")
                      setSecretError("")
                    }}
                  >
                    {t("common.cancel")}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={secretSaving || !secretName.trim() || !secretValue.trim()}
                    onClick={() => void createInlineSecret(item.proposal_tool_id)}
                  >
                    {secretSaving ? t("proposedTools.savingSecret") : t("proposedTools.saveSecretAndSelect")}
                  </Button>
                </div>
              </div>
            )}

            {!decision.secret_id && (
              <p className="ptap-hint-warn" role="status">
                {t("proposedTools.needsSetupHint")}
              </p>
            )}
          </div>
        )}
      </div>
    )
  }

  const hasSummary = Boolean(
    provisioningSummary
    && (
      provisioningSummary.created_tool_ids.length > 0
      || provisioningSummary.reused_tool_ids.length > 0
      || provisioningSummary.needs_setup_tool_ids.length > 0
      || provisioningSummary.warnings.length > 0
      || provisioningSummary.failed_items.length > 0
    ),
  )

  if (!proposedTools.length && !unresolvedGaps.length && !hasSummary) {
    return null
  }

  return (
    <section
      className="ptap-panel"
      data-compact={compact ? "true" : undefined}
      aria-label={t("proposedTools.title")}
    >
      <div className="ptap-header">
        <h3 className="ptap-title">
          <Wrench className="size-4 text-primary" aria-hidden="true" />
          {t("proposedTools.title")}
        </h3>
        {proposedTools.length > 0 && (
          <Badge variant="secondary" data-testid="proposed-tools-count-badge">
            {t("proposedTools.countBadge", { count: proposedTools.length })}
          </Badge>
        )}
      </div>

      {existingTools.length > 0 && (
        <div className="ptap-group" data-group="existing">
          <p className="ptap-group-label">{t("proposedTools.groupExisting")}</p>
          {existingTools.map(renderItem)}
        </div>
      )}

      {newTools.length > 0 && (
        <div className="ptap-group" data-group="create">
          <p className="ptap-group-label flex items-center gap-1.5">
            <Sparkles className="size-3.5 text-primary" aria-hidden="true" />
            {t("proposedTools.groupCreate")}
          </p>
          {newTools.map(renderItem)}
        </div>
      )}

      {unresolvedGaps.length > 0 && (
        <details className="ptap-missing">
          <summary>
            <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
            {t("proposedTools.missingCapabilitiesTitle", { count: unresolvedGaps.length })}
          </summary>
          <ul>
            {unresolvedGaps.map((item, idx) => {
              const gapCopy = humanGapCopy(item)
              return (
                <li key={`${item.requested_capability}-${idx}`}>
                  <strong>{gapCopy.label}</strong>: {gapCopy.reason}
                </li>
              )
            })}
          </ul>
        </details>
      )}

      {hasSummary && provisioningSummary && (
        <div className="ptap-summary" role="status" aria-label={t("proposedTools.summaryTitle")}>
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="flex items-center gap-1.5 font-medium text-foreground">
              <CheckCircle2 className="size-4 text-success" aria-hidden="true" />
              {t("proposedTools.summaryTitle")}
            </span>
            {provisioningSummary.needs_setup_tool_ids.length > 0 && (
              <div className="flex items-center gap-2">
                <Button type="button" size="sm" variant="outline" onClick={() => openSettings("tools")}>
                  {t("proposedTools.openToolsSettings")}
                </Button>
                <Link to="/tools" className="text-xs text-primary underline">
                  {t("proposedTools.viewToolsPage")}
                </Link>
              </div>
            )}
          </div>
          <div className="ptap-summary-counts">
            {provisioningSummary.created_tool_ids.length > 0 && (
              <Badge variant="success">
                {t("proposedTools.summaryCreated", { count: provisioningSummary.created_tool_ids.length })}
              </Badge>
            )}
            {provisioningSummary.reused_tool_ids.length > 0 && (
              <Badge variant="secondary">
                {t("proposedTools.summaryReused", { count: provisioningSummary.reused_tool_ids.length })}
              </Badge>
            )}
            {provisioningSummary.needs_setup_tool_ids.length > 0 && (
              <Badge variant="warning">
                {t("proposedTools.summaryNeedsSetup", { count: provisioningSummary.needs_setup_tool_ids.length })}
              </Badge>
            )}
          </div>
          {provisioningSummary.warnings.length > 0 && (
            <ul className="m-0 list-disc pl-4 text-xs text-muted-foreground space-y-0.5">
              {provisioningSummary.warnings.map((warn, idx) => (
                <li key={idx}>{warn}</li>
              ))}
            </ul>
          )}
          {provisioningSummary.failed_items.length > 0 && (
            <ul className="m-0 list-disc pl-4 text-xs text-destructive space-y-0.5">
              {provisioningSummary.failed_items.map((fail, idx) => (
                <li key={idx}>{fail.name}: {fail.reason}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
