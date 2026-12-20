import { useState } from "react"
import { useTranslation } from "react-i18next"
import { Link } from "react-router-dom"
import type { KnowledgeAudit } from "@/lib/api"

export function RksaEvidence({ audit }: { audit: KnowledgeAudit }) {
  const { t, i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const [view, setView] = useState<"requirements" | "evidence">("requirements")
  if (audit.integrity_review) return <section className="space-y-3">
    <h3 className="font-semibold text-warning">{t("productPolish.outcomes.review")}</h3>
    <p>{t("productPolish.rpgIntegrity")}</p>
    <Link className="underline" to="/trees/new/architect?from=learning">{t("productPolish.reevaluate")}</Link>
    <details className="learning-disclosure">
      <summary>{t("productPolish.historicalAudit")}</summary>
      <RksaEvidence audit={{ ...audit, integrity_review: undefined }} />
    </details>
  </section>
  const number = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 1 })
  const decision = audit.decision
  const reqs = new Map(audit.specification.requirements.map(item => [item.id, item]))
  const nonDomainReqs = audit.specification.non_domain_requirements ?? audit.knowledge_package?.non_domain_requirements ?? []
  const reqSuffById = new Map(
    (audit.knowledge_package?.requirement_sufficiency ?? []).map(item => [item.requirement_id, item]),
  )
  const summary = audit.evidence_summary
  const gateStatus = audit.sufficiency_status ?? (
    decision.requirements.length === 0 ? "NOT_REQUIRED"
      : decision.sufficient ? "READY"
        : decision.critical_met < decision.critical_total || !decision.contradiction_gate ? "BLOCKED" : "READY_WITH_GAPS"
  )
  const detailStatus = audit.sufficiency_detail_status ?? (
    gateStatus === "NOT_REQUIRED" ? "NOT_REQUIRED" : gateStatus === "READY" ? "SUFFICIENT" : gateStatus === "BLOCKED" ? "BLOCKED" : "INSUFFICIENT"
  )
  const otherEvCount = (summary?.insufficient ?? 0) + (summary?.expired ?? 0) + (summary?.ineligible ?? 0) + (summary?.unmapped ?? 0) + (summary?.evaluation_error ?? 0)

  // Deduplicated unique evidence evaluation records (PART 11.3: never spam repeated experiences)
  const rawEvals = audit.knowledge_package?.evidence_evaluation ?? []
  const uniqueEvals = Array.from(
    new Map(
      rawEvals.map(ev => {
        const canonicalKey = ev.evidence_id.startsWith("experience:")
          ? ev.evidence_id.split(":").slice(0, 2).join(":")
          : ev.evidence_id
        return [`${canonicalKey}::${ev.requirement_id}`, ev]
      }),
    ).values(),
  )

  return <section className="learning-retrieval space-y-3" aria-label={t("akaa.coverage")}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h3 className="font-semibold">AKAA · RKSA {isThai ? "ความเพียงพอของความรู้" : "Knowledge Sufficiency"}</h3>
        <p className="text-xs text-muted-foreground">
          {gateStatus === "NOT_REQUIRED"
            ? (isThai ? "ไม่จำเป็นต้องค้นความรู้โดเมนเพิ่มเติมสำหรับการออกแบบทีม" : "No external domain knowledge required for team design")
            : <>{t("akaa.coverage")} {number.format(decision.coverage)}% · {t("akaa.critical")} {decision.critical_met}/{decision.critical_total} · {t("akaa.conflicts")}: {t(decision.contradiction_gate ? "akaa.none" : "akaa.unresolved")}</>}
        </p>
      </div>
      <strong className={gateStatus === "READY" || gateStatus === "NOT_REQUIRED" ? "text-success" : gateStatus === "READY_WITH_GAPS" ? "text-warning" : "text-destructive"}>
        {detailStatus} · {gateStatus}
      </strong>
    </div>

    {audit.research_attempts && audit.research_attempts.queries_attempted > 0 && <p className="text-sm text-muted-foreground">
      {t("chatFirst.researchAttempts", {queries: audit.research_attempts.queries_attempted,
        checked: audit.research_attempts.documents_attempted, sources: audit.research_attempts.unique_sources})}
    </p>}

    <div className="flex flex-wrap items-center gap-2 border-b border-border/60 pb-2 text-xs">
      <button
        type="button"
        className={`rounded-full px-3 py-1 font-medium border ${view === "requirements" ? "border-primary bg-primary/15 text-foreground" : "border-border text-muted-foreground"}`}
        onClick={() => setView("requirements")}
      >
        {isThai ? `ข้อกำหนด (${decision.requirements.length} โดเมน · ${nonDomainReqs.length} โครงสร้าง/งาน)` : `Requirements (${decision.requirements.length} domain · ${nonDomainReqs.length} non-domain)`}
      </button>
      <button
        type="button"
        className={`rounded-full px-3 py-1 font-medium border ${view === "evidence" ? "border-primary bg-primary/15 text-foreground" : "border-border text-muted-foreground"}`}
        onClick={() => setView("evidence")}
      >
        {isThai
          ? `หลักฐานที่ประเมิน (${summary?.accepted ?? 0} ผ่าน · ${summary?.rejected ?? 0} ไม่ผ่าน · ${summary?.pending ?? 0} รอตรวจ${otherEvCount > 0 ? ` · ${otherEvCount} อื่นๆ` : ""})`
          : `Evaluated Evidence (${summary?.accepted ?? 0} accepted · ${summary?.rejected ?? 0} rejected · ${summary?.pending ?? 0} pending${otherEvCount > 0 ? ` · ${otherEvCount} other` : ""})`}
      </button>
    </div>

    {view === "requirements" ? (
      <div className="space-y-3">
        {decision.requirements.length === 0 && gateStatus === "NOT_REQUIRED" && (
          <p className="text-xs text-muted-foreground">
            {isThai
              ? "ข้อกำหนดทั้งหมดจัดอยู่ในกลุ่มโครงสร้างทีม เวิร์กโฟลว์ ความสามารถ และรูปแบบผลลัพธ์ (Output Contract) จึงไม่ต้องบล็อกการสร้างทีมด้วยเกณฑ์ความรู้โดเมน"
              : "All requirements are team structure, workflow, capability, or output contracts — no external domain knowledge lookup is needed for team design."}
          </p>
        )}
        <ol className="space-y-2">
          {decision.requirements.map(item => {
            const requirement = reqs.get(item.requirement_id)
            if (!requirement) return null
            const suffInfo = reqSuffById.get(item.requirement_id)
            const rawClaims = audit.mappings.filter(claim => claim.requirement_id === item.requirement_id)
            const seenClaimKeys = new Set<string>()
            const claims = rawClaims.filter(claim => {
              if (claim.disposition === "rejected" && claim.quote) return false
              const canonicalId = claim.evidence_id.startsWith("experience:")
                ? claim.evidence_id.split(":").slice(0, 2).join(":")
                : claim.evidence_id
              const key = `${canonicalId}::${claim.disposition}::${claim.reason}::${claim.quote}`
              if (seenClaimKeys.has(key)) return false
              seenClaimKeys.add(key)
              return true
            })
            return <li key={item.requirement_id}>
              <details className="learning-disclosure">
                <summary>
                  [{requirement.category ?? "DOMAIN_KNOWLEDGE"}] {requirement.description} · {number.format(item.score * 100)}% · {suffInfo?.status ?? t(`akaa.priority.${requirement.priority}`)}
                </summary>
                <p className="text-xs text-muted-foreground">
                  {requirement.domain} · {requirement.topic} · {t(`akaa.priority.${requirement.priority}`)}
                  {suffInfo?.reason ? ` — ${suffInfo.reason}` : ""}
                </p>
                <ul className="learning-reasons">
                  {requirement.criteria.map(criterion => <li key={criterion.id}>
                    {t(`akaa.criterion.${criterion.kind}`)} · {t(item.supported.includes(criterion.id) ? "akaa.supported" : "akaa.missing")}
                  </li>)}
                </ul>
                {item.unsupported.length > 0 && <p className="text-xs text-muted-foreground">
                  {(audit.requirement_diagnostics?.[item.requirement_id] ?? ["no_related_evidence"]).map(reason =>
                    t(`akaa.reason.${reason}`, { defaultValue: t("architectFlow.noEvidence") })).join(" · ")}
                  {suffInfo?.recommended_search ? ` · Next search: ${suffInfo.recommended_search}` : ""}
                </p>}
                {claims.length > 0 && <ul className="mt-1 space-y-1 break-words text-xs">
                  {claims.slice(0, 8).map((claim, i) => {
                    const source = audit.evidence.find(entry => entry.id === claim.evidence_id)
                    const provenance = Array.isArray(source?.provenance) ? source.provenance[0] : source?.provenance
                    const badge = claim.reason === "provisional_experience" ? "PENDING" : claim.disposition === "supported" ? "ACCEPTED" : "REJECTED"
                    return <li key={`${claim.evidence_id}-${i}`}>
                      <strong>{source?.kind ?? claim.evidence_id}</strong> ({badge}) · {t(`akaa.reason.${claim.reason}`, { defaultValue: claim.reason })}
                      {provenance?.url && /^https?:\/\//.test(provenance.url) && <> · <a className="underline" href={provenance.url} rel="noreferrer" target="_blank">{provenance.title ?? provenance.url}</a></>}
                      {claim.quote && <blockquote className="border-s border-border ps-2 mt-0.5">{claim.quote}</blockquote>}
                    </li>
                  })}
                </ul>}
              </details>
            </li>
          })}
        </ol>

        {nonDomainReqs.length > 0 && (
          <details className="learning-disclosure">
            <summary>
              {isThai
                ? `ข้อกำหนดโครงสร้างทีม เวิร์กโฟลว์ และความสามารถ (${nonDomainReqs.length} รายการ — ส่งตรงสู่ AI Architect โดยไม่บล็อก Learning)`
                : `Non-Domain Requirements (${nonDomainReqs.length} — routed to AI Architect, excluded from Domain Memory gate)`}
            </summary>
            <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
              {nonDomainReqs.map(req => (
                <li key={req.id}>
                  <strong>[{req.category ?? "SPEC"}]</strong> {req.description}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    ) : (
      <div className="space-y-2">
        {uniqueEvals.length > 0 ? uniqueEvals.slice(0, 20).map((ev, idx) => (
          <details key={`${ev.evidence_id}-${ev.requirement_id}-${idx}`} className="learning-disclosure">
            <summary>
              [{ev.evaluation_label ?? ev.status.toUpperCase()}] {ev.title || ev.source_id} ({ev.kind} · {ev.domain ?? "general"})
            </summary>
            <div className="mt-1 space-y-1 text-xs text-muted-foreground">
              <p>
                Relevance: {Math.round(ev.scores.relevance * 100)}% · Reliability: {Math.round(ev.scores.reliability * 100)}% ·
                Freshness: {Math.round((ev.freshness ?? ev.scores.recency) * 100)}% ·
                Confidence: {Math.round((ev.confidence ?? ev.scores.coverage) * 100)}%
              </p>
              <p>{isThai ? "เหตุผลการประเมิน:" : "Evaluation reasons:"} {ev.reasons.join(", ")}</p>
              {ev.source_url && /^https?:\/\//.test(ev.source_url) && (
                <p><a className="underline" href={ev.source_url} rel="noreferrer" target="_blank">{ev.source_url}</a></p>
              )}
            </div>
          </details>
        )) : (
          <p className="text-xs text-muted-foreground">
            {isThai ? "ยังไม่มีรายการหลักฐานที่ประเมินสำหรับโจทย์นี้" : "No evaluated evidence records for this brief."}
          </p>
        )}
      </div>
    )}

    {audit.iterations.length > 0 && <details className="learning-disclosure">
      <summary>{t("akaa.iterations", { count: audit.iterations.length })}</summary>
      <ol className="learning-reasons">{audit.iterations.map(row => <li key={row.iteration}>{row.query} · {number.format(row.coverage)}%</li>)}</ol>
    </details>}
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground pt-1">
      <span>{t("akaa.endReason")} · {t(`akaa.reason.${audit.termination}`, { defaultValue: audit.termination })} · {t("akaa.retained", { count: audit.retained_ids.length })}</span>
      <Link className="font-medium text-primary underline" to={`/learning?view=activity&audit=${encodeURIComponent(audit.audit_id)}`}>{t("akaa.activity")}</Link>
    </div>
  </section>
}
