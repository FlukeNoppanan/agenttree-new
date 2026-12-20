import { useMemo, useState } from "react"
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Database,
  ExternalLink,
  Globe2,
  ShieldAlert,
  Sparkles,
} from "lucide-react"
import { useTranslation } from "react-i18next"
import type { ArchitectProposal } from "@/lib/api"

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function safeHref(url?: string | null): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href
  } catch {
    return null
  }
  return null
}

function safeHost(url?: string | null): string {
  if (!url) return ""
  try {
    return new URL(url).hostname.replace(/^www\./, "")
  } catch {
    return ""
  }
}

function formatDateLabel(raw?: string | null, locale = "en"): string | null {
  if (!raw) return null
  const t = Date.parse(raw)
  if (Number.isNaN(t)) return null
  return new Date(t).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" })
}

function cleanDocumentTitle(rawTitle?: string | null, url?: string | null, fallbackDomain?: string): string {
  const trimmed = (rawTitle || "").trim()
  if (trimmed && !UUID_PATTERN.test(trimmed) && !/^https?:\/\//i.test(trimmed)) {
    return trimmed
  }
  const host = safeHost(url)
  if (host) return host
  if (fallbackDomain && !UUID_PATTERN.test(fallbackDomain)) {
    return fallbackDomain.replace(/_/g, " ")
  }
  return "Verified Reference"
}

function researchSummary(rounds: number, includesMemory: boolean, isThai: boolean): string {
  if (rounds === 0) return ""
  if (isThai) return includesMemory ? "มีทั้งความรู้เดิมและหลักฐานจากการค้นใหม่" : "ดูหัวข้อและแหล่งข้อมูลที่ผ่านการประเมินด้านล่าง"
  return includesMemory ? "The review includes evidence from memory and web research." : "See the assessed topics and references below."
}

type TopicItem = {
  id: string
  title: string
  description: string
  met: boolean
  isCritical: boolean
  summaries: string[]
  sourceCount: number
  queries: string[]
}

type DeduplicatedSource = {
  key: string
  title: string
  publisher: string
  href: string | null
  dateLabel: string | null
  excerpt: string
  topics: string[]
  origin: "external" | "memory" | "experience"
}

export function ArchitectKnowledgeSummary({
  proposal,
  onOpenAdvanced,
}: {
  proposal: ArchitectProposal
  onOpenAdvanced?: () => void
}) {
  const { i18n } = useTranslation()
  const isThai = i18n.language.startsWith("th")
  const [expandedTopics, setExpandedTopics] = useState<Record<string, boolean>>({})

  const learning = proposal.learning ?? null
  const akaa = learning?.akaa ?? null
  const pkg = akaa?.knowledge_package ?? null

  const {
    isNotRequired,
    usedExternal,
    usedInternal,
    sourceBannerText,
    sourceBannerSub,
    topics,
    usedSources,
    searchQueries,
    missingGaps,
  } = useMemo(() => {
    const specReqs = akaa?.specification?.requirements ?? []
    const pkgReqSuff = pkg?.requirement_sufficiency ?? []
    const decisionReqs = akaa?.decision?.requirements ?? []
    const mappings = akaa?.mappings ?? []
    const rawEvidence = akaa?.evidence ?? []
    const evalRecords = pkg?.evidence_evaluation ?? []
    const iterations = akaa?.iterations ?? []
    const learningSources = learning?.sources ?? []

    const notReq =
      proposal.knowledge_sufficiency === "NOT_REQUIRED" ||
      akaa?.sufficiency_status === "NOT_REQUIRED" ||
      akaa?.termination === "not_required"

    // Map requirement_id -> human readable title & description
    const reqTitleById = new Map<string, string>()
    const reqDescById = new Map<string, string>()
    const reqCritById = new Map<string, boolean>()
    for (const r of specReqs) {
      const candidate = ((r as { title?: string }).title || "").trim()
      const label =
        candidate && !UUID_PATTERN.test(candidate)
          ? candidate
          : (r.topic || r.domain || r.description).replace(/_/g, " ")
      reqTitleById.set(r.id, label)
      reqDescById.set(r.id, r.description)
      reqCritById.set(r.id, r.priority === "critical")
    }
    for (const r of pkgReqSuff) {
      const candidate = ((r as { title?: string }).title || "").trim()
      if (candidate && !UUID_PATTERN.test(candidate)) reqTitleById.set(r.requirement_id, candidate)
      else if (!reqTitleById.has(r.requirement_id)) {
        reqTitleById.set(r.requirement_id, (r.topic || r.description).replace(/_/g, " "))
      }
      if (r.description) reqDescById.set(r.requirement_id, r.description)
      if (r.priority === "critical") reqCritById.set(r.requirement_id, true)
    }

    const evidenceForDesign = akaa?.used_evidence_ids ? new Set(akaa.used_evidence_ids) : null
    const acceptedPairs = new Set<string>()
    for (const r of pkgReqSuff) {
      for (const eid of r.accepted_evidence_ids ?? []) acceptedPairs.add(JSON.stringify([r.requirement_id, eid]))
    }
    for (const ev of evalRecords) {
      if (ev.status.toLowerCase() === "accepted") acceptedPairs.add(JSON.stringify([ev.requirement_id, ev.evidence_id]))
    }
    const supportedMappings = mappings.filter(m => m.disposition === "supported" && (
      evidenceForDesign ? evidenceForDesign.has(m.evidence_id)
      : acceptedPairs.has(JSON.stringify([m.requirement_id, m.evidence_id]))
    ))
    const acceptedEvidenceIds = new Set(supportedMappings.map(m => m.evidence_id))
    if (!evidenceForDesign) {
      for (const ev of evalRecords) {
        if (ev.status.toLowerCase() === "accepted") acceptedEvidenceIds.add(ev.evidence_id)
      }
    }

    // Group supported quotes & accepted evidence ids per requirement
    const quotesByReq = new Map<string, string[]>()
    const evIdsByReq = new Map<string, Set<string>>()
    for (const m of supportedMappings) {
      if (m.quote && m.quote.trim()) {
        const list = quotesByReq.get(m.requirement_id) ?? []
        if (!list.includes(m.quote.trim())) list.push(m.quote.trim())
        quotesByReq.set(m.requirement_id, list)
      }
      const set = evIdsByReq.get(m.requirement_id) ?? new Set<string>()
      set.add(m.evidence_id)
      evIdsByReq.set(m.requirement_id, set)
    }

    // Build clean Knowledge Topics list
    const scoreByReq = new Map<string, number>()
    for (const dr of decisionReqs) scoreByReq.set(dr.requirement_id, dr.score)

    const builtTopics: TopicItem[] = []
    const seenTopicIds = new Set<string>()
    const allReqIds = [
      ...pkgReqSuff.map(r => r.requirement_id),
      ...specReqs.map(r => r.id),
    ]
    for (const rid of allReqIds) {
      if (seenTopicIds.has(rid)) continue
      seenTopicIds.add(rid)
      const suffRow = pkgReqSuff.find(r => r.requirement_id === rid)
      const score = suffRow?.score ?? scoreByReq.get(rid) ?? 0
      const accIds = new Set<string>([
        ...(suffRow?.accepted_evidence_ids ?? []),
        ...(evIdsByReq.get(rid) ?? []),
      ])
      const reqQueries = ((suffRow as { search_history?: string[] } | undefined)?.search_history ?? [])
      builtTopics.push({
        id: rid,
        title: reqTitleById.get(rid) || (isThai ? "หัวข้อความรู้" : "Knowledge topic"),
        description: reqDescById.get(rid) ?? "",
        met: score >= 1 && !(decisionReqs.find(r => r.requirement_id === rid)?.contradictions?.length) && suffRow?.status !== "BLOCKED",
        isCritical: reqCritById.get(rid) ?? false,
        summaries: (quotesByReq.get(rid) ?? []).slice(0, 4),
        sourceCount: accIds.size,
        queries: reqQueries,
      })
    }

    // Build deduplicated Accepted-Only Used Sources (Part 9.2 & 9.4)
    const rawEvById = new Map(rawEvidence.map(e => [e.id, e]))
    const learningSrcByUrl = new Map(learningSources.map(s => [s.url, s]))
    const sourceGroups = new Map<string, DeduplicatedSource>()

    const addUsedSource = (params: {
      url?: string | null
      title?: string | null
      publisher?: string | null
      date?: string | null
      excerpt?: string | null
      topicTitle?: string | null
      domain?: string
      origin: "external" | "memory" | "experience"
      fallbackKey: string
    }) => {
      const href = safeHref(params.url)
      const cleanTitle = cleanDocumentTitle(params.title, href, params.domain)
      const publisher = (params.publisher || safeHost(href) || (params.origin === "memory" ? (isThai ? "คลังความรู้ในระบบ" : "Internal Knowledge Memory") : "")).trim()
      const key = href ? href.split("#")[0] : `${cleanTitle.toLowerCase()}::${publisher.toLowerCase()}::${params.fallbackKey}`
      const existing = sourceGroups.get(key)
      if (existing) {
        if (params.topicTitle && !existing.topics.includes(params.topicTitle)) {
          existing.topics.push(params.topicTitle)
        }
        if (!existing.excerpt && params.excerpt) existing.excerpt = params.excerpt.trim()
        if (!existing.dateLabel && params.date) existing.dateLabel = formatDateLabel(params.date, i18n.language)
        return
      }
      sourceGroups.set(key, {
        key,
        title: cleanTitle,
        publisher,
        href,
        dateLabel: formatDateLabel(params.date, i18n.language),
        excerpt: (params.excerpt || "").trim(),
        topics: params.topicTitle ? [params.topicTitle] : [],
        origin: params.origin,
      })
    }

    // Populate strictly from accepted/used evidence items
    for (const eid of acceptedEvidenceIds) {
      const evObj = rawEvById.get(eid)
      const matchingEvals = evalRecords.filter(e => e.evidence_id === eid && (e.status || "").toLowerCase() === "accepted")
      const matchingMaps = supportedMappings.filter(m => m.evidence_id === eid)
      const mappedTopicTitles = Array.from(
        new Set(
          [...matchingEvals.map(e => e.requirement_id), ...matchingMaps.map(m => m.requirement_id)]
            .map(rid => reqTitleById.get(rid))
            .filter((v): v is string => Boolean(v)),
        ),
      )
      const quote = matchingMaps.find(m => m.quote)?.quote ?? ""
      const kind = evObj?.kind ?? matchingEvals[0]?.kind ?? "source"
      const origin: "external" | "memory" = kind === "source" ? "external" : "memory"

      if (evObj?.provenance) {
        const provList = Array.isArray(evObj.provenance) ? evObj.provenance : [evObj.provenance]
        for (const p of provList) {
          if (!p || typeof p !== "object") continue
          const srcObj = p as { url?: string; title?: string; publisher?: string; retrieved_at?: string; published_at?: string; quote?: string }
          const ls = srcObj.url ? learningSrcByUrl.get(srcObj.url) : undefined
          for (const topicTitle of mappedTopicTitles.length ? mappedTopicTitles : [null]) {
            addUsedSource({
              url: srcObj.url,
              title: ls?.title || srcObj.title || matchingEvals[0]?.title,
              publisher: srcObj.publisher,
              date: srcObj.published_at,
              excerpt: quote || srcObj.quote || ls?.excerpt,
              topicTitle,
              domain: evObj.domain,
              origin,
              fallbackKey: eid,
            })
          }
        }
      } else if (matchingEvals.length > 0) {
        const first = matchingEvals[0]
        const ls = first.source_url ? learningSrcByUrl.get(first.source_url) : undefined
        for (const topicTitle of mappedTopicTitles.length ? mappedTopicTitles : [null]) {
          addUsedSource({
            url: first.source_url,
            title: ls?.title || first.title,
            publisher: safeHost(first.source_url),
            excerpt: quote || first.excerpt || ls?.excerpt,
            topicTitle,
            domain: first.domain,
            origin,
            fallbackKey: eid,
          })
        }
      }
    }

    const dedupSources = Array.from(sourceGroups.values())
    const extUsed = iterations.length > 0 || (learning?.queries_attempted ?? 0) > 0
    const intUsed = dedupSources.some(s => s.origin !== "external") || akaa?.termination === "internal_sufficient"

    let banner = ""
    let bannerSub = ""
    if (!learning) {
      banner = isThai ? "ไม่ได้เปิดใช้งานระบบเรียนรู้สำหรับทีมนี้" : "Knowledge learning was disabled for this team"
      bannerSub = isThai
        ? "ระบบออกแบบทีมโดยตรงจากโจทย์ที่คุณระบุ"
        : "This team was designed directly from your brief."
    } else if (notReq) {
      banner = isThai
        ? "งานนี้สามารถออกแบบทีมได้จากข้อมูลที่มีอยู่ โดยไม่จำเป็นต้องค้นความรู้เพิ่มเติม"
        : "Designed from existing capabilities — no external research was required"
      bannerSub = isThai
        ? "ระบบตรวจสอบแล้วว่าข้อกำหนดเป็นด้านโครงสร้างทีม ขั้นตอนการทำงาน หรือเครื่องมือ จึงไม่จำเป็นต้องค้นหาข้อมูลจากอินเทอร์เน็ต"
        : "The brief relied on team structure, workflow, and tool capabilities rather than specialized domain research."
    } else if (extUsed) {
      banner = isThai ? "มีการค้นคว้าจากแหล่งข้อมูลภายนอก" : "External research was performed"
      bannerSub = researchSummary(iterations.length, intUsed, isThai)
    } else if (akaa?.termination === "internal_sufficient") {
      banner = isThai ? "ความรู้ที่มีอยู่ผ่านเกณฑ์" : "Existing knowledge met the requirements"
      bannerSub = isThai ? "ผลประเมินระบุว่าความรู้ในระบบเพียงพอสำหรับโจทย์นี้" : "The assessment found sufficient knowledge in Studio’s memory."
    } else {
      banner = isThai ? "ผลการตรวจความรู้สำหรับทีมนี้" : "Knowledge review for this team"
      bannerSub = akaa?.termination ? ({
        user_disabled: isThai ? "ปิดการค้นเว็บไว้ในคำขอนี้" : "External search was disabled for this request.",
        admin_disabled: isThai ? "การตั้งค่าของ Studio ปิดการค้นเว็บ" : "External search was disabled in Studio settings.",
        unconfigured: isThai ? "Studio ยังไม่ได้ตั้งค่าบริการค้นเว็บ" : "Studio has no external search provider configured.",
        not_authorized: isThai ? "บัญชีนี้ไม่มีสิทธิ์ค้นเว็บจาก Studio" : "This account could not run external research.",
        no_safe_topic: isThai ? "ระบบไม่พบคำค้นที่เหมาะกับหัวข้อความรู้" : "No eligible query was found for the remaining topics.",
        research_unavailable: isThai ? "บริการค้นเว็บไม่พร้อมใช้งาน" : "The external search service was unavailable.",
      } as Record<string, string>)[akaa.termination] || "" : ""
    }

    const gaps = (pkg?.missing_requirements ?? []).map(m => ({
      id: m.requirement_id,
      title: reqTitleById.get(m.requirement_id) || m.topic || m.description.slice(0, 80),
      description: m.description,
      isCritical: m.priority === "critical",
      reason: m.critical_reason,
    }))

    return {
      isNotRequired: notReq,
      usedExternal: extUsed,
      usedInternal: intUsed,
      sourceBannerText: banner,
      sourceBannerSub: bannerSub,
      topics: builtTopics,
      usedSources: dedupSources,
      searchQueries: [...new Set(iterations.map(row => row.query).filter(Boolean))],
      missingGaps: gaps,
    }
  }, [proposal, learning, akaa, pkg, isThai, i18n.language])

  return (
    <div className="apr-knowledge-root">
      {/* Part 9.3 — Internal vs External Knowledge Origin Banner */}
      <section className="apr-knowledge-banner" data-origin={isNotRequired ? "none" : usedExternal ? "external" : "internal"}>
        <div className="apr-knowledge-banner-icon" aria-hidden="true">
          {isNotRequired ? (
            <Sparkles size={18} />
          ) : usedExternal ? (
            <Globe2 size={18} />
          ) : (
            <Database size={18} />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <h3>{sourceBannerText}</h3>
          <p>{sourceBannerSub}</p>
        </div>
        {usedExternal && usedInternal && (
          <span className="apr-soft-pill">{isThai ? "ความรู้เดิม + ค้นคว้าใหม่" : "Memory + Web Research"}</span>
        )}
      </section>

      {/* Part 9.5 — Prominent Plain-Language Knowledge Gaps / Override Warning */}
      {(proposal.draft_status === "draft_with_unresolved_gaps" || missingGaps.length > 0) && (
        <section className="apr-gap-callout" role="alert" data-severity={proposal.draft_status === "draft_with_unresolved_gaps" ? "danger" : "warn"}>
          <div className="flex items-start gap-2.5">
            {proposal.draft_status === "draft_with_unresolved_gaps" ? (
              <ShieldAlert size={18} className="mt-0.5 shrink-0 text-destructive" aria-hidden="true" />
            ) : (
              <AlertTriangle size={18} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
            )}
            <div className="min-w-0 flex-1">
              <h4 className="text-sm font-semibold">
                {proposal.draft_status === "draft_with_unresolved_gaps"
                  ? isThai
                    ? "ข้อควรระวัง: ทีมนี้สร้างขึ้นโดยยังมีช่องว่างความรู้สำคัญ (Override)"
                    : "Important: Built with Unresolved Critical Knowledge Gaps (Override)"
                  : isThai
                    ? `ยังมีหัวข้อความรู้ที่ข้อมูลยังไม่สมบูรณ์ ${missingGaps.length} หัวข้อ`
                    : `${missingGaps.length} Knowledge Topic(s) Still Have Open Gaps`}
              </h4>
              {proposal.learning_gate_override?.reason && (
                <p className="mt-1 text-xs">
                  <strong>{isThai ? "เหตุผลที่อนุญาตให้สร้างต่อ:" : "Override reason:"}</strong>{" "}
                  {proposal.learning_gate_override.reason}
                </p>
              )}
              {missingGaps.length > 0 && (
                <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                  {missingGaps.map(g => (
                    <li key={g.id}>
                      <strong>{g.title}</strong>
                      {g.isCritical ? (isThai ? " (สำคัญมาก)" : " (Critical)") : ""}
                      {g.description ? ` — ${g.description}` : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Part 9.1 — Questions 1 & 2: What was researched & what knowledge was gained? */}
      {!isNotRequired && topics.length > 0 && (
        <section className="apr-section" aria-label={isThai ? "หัวข้อความรู้ที่นำมาใช้ออกแบบทีม" : "Knowledge Topics Applied"}>
          <div className="apr-section-head">
            <div>
              <h3>
                <BookOpen size={16} aria-hidden="true" className="text-primary" />
                {isThai ? "1. ระบบค้นคว้าเรื่องอะไร และได้ความรู้อะไรมา?" : "1. What Was Researched & Learned"}
              </h3>
              <p className="apr-section-sub">
                {isThai
                  ? "สรุปหัวข้อความรู้ที่ระบบตรวจสอบแล้วนำมาใช้ออกแบบบทบาทและขั้นตอนของทีมนี้"
                  : "Verified knowledge topics that directly shaped this team's roles and workflow."}
              </p>
            </div>
            <span className="apr-soft-pill">
              {isThai
                ? `ผ่านเกณฑ์ ${topics.filter(t => t.met).length} จาก ${topics.length} หัวข้อ`
                : `${topics.filter(t => t.met).length} / ${topics.length} verified`}
            </span>
          </div>

          <div className="apr-topic-grid">
            {topics.map(topic => {
              const isLong = topic.summaries.length > 1 || (topic.summaries[0]?.length ?? 0) > 220
              const expanded = Boolean(expandedTopics[topic.id])
              return (
                <article key={topic.id} className="apr-topic-card" data-met={topic.met || undefined}>
                  <div className="apr-topic-head">
                    <span className="inline-flex items-center gap-1.5">
                      {topic.met ? (
                        <CheckCircle2 size={15} className="shrink-0 text-success" aria-hidden="true" />
                      ) : (
                        <AlertTriangle size={15} className="shrink-0 text-warning" aria-hidden="true" />
                      )}
                      <h4>{topic.title}</h4>
                    </span>
                    <span className="apr-soft-pill">
                      {isThai ? `${topic.sourceCount} แหล่งอ้างอิง` : `${topic.sourceCount} source(s)`}
                    </span>
                  </div>

                  {topic.description && (
                    <p className="apr-topic-role">
                      <strong>{isThai ? "สิ่งที่ต้องการยืนยัน" : "What the research checked"}</strong>{" "}
                      {topic.description}
                    </p>
                  )}

                  {topic.summaries.length > 0 ? (
                    <div className="apr-topic-findings">
                      <p className="apr-topic-findings-label">
                        {isThai ? "สรุปสาระสำคัญที่ได้รับ:" : "Key verified takeaways:"}
                      </p>
                      <ul className="apr-topic-list">
                        {(expanded ? topic.summaries : topic.summaries.slice(0, 1)).map((text, idx) => (
                          <li key={idx}>
                            {!expanded && text.length > 220 ? `${text.slice(0, 217)}…` : text}
                          </li>
                        ))}
                      </ul>
                      {isLong && (
                        <button
                          type="button"
                          className="apr-expand-link"
                          onClick={() => setExpandedTopics(prev => ({ ...prev, [topic.id]: !expanded }))}
                        >
                          {expanded ? (
                            <>
                              <ChevronUp size={13} aria-hidden="true" />
                              {isThai ? "ย่อข้อความ" : "Show less"}
                            </>
                          ) : (
                            <>
                              <ChevronDown size={13} aria-hidden="true" />
                              {isThai ? "อ่านเพิ่มเติม" : "Read more"}
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  ) : (
                    <p className="mt-2 text-xs text-muted-foreground">
                      {topic.met
                        ? isThai
                          ? "ผ่านการยืนยันจากหลักฐานที่รองรับเกณฑ์ครบถ้วน"
                          : "Verified against all required criteria."
                        : isThai
                          ? "ยังไม่มีหลักฐานที่ยืนยันครบถ้วนสำหรับหัวข้อนี้"
                          : "No fully verified takeaway available for this topic yet."}
                    </p>
                  )}
                </article>
              )
            })}
          </div>
        </section>
      )}

      {searchQueries.length > 0 && (
        <details className="apr-section">
          <summary>{isThai ? "คำค้นที่ใช้" : "Search queries"}</summary>
          <ul className="apr-topic-list">{searchQueries.map(query => <li key={query}>{query}</li>)}</ul>
        </details>
      )}

      {/* Part 9.2 & 9.4 — Question 3: Verified Source References Actually Used (Accepted-Only, Deduplicated) */}
      {!isNotRequired && usedSources.length > 0 && (
        <section className="apr-section" aria-label={isThai ? "แหล่งข้อมูลที่ผ่านการตรวจสอบ" : "Verified source references"}>
          <div className="apr-section-head">
            <div>
              <h3>
                <Globe2 size={16} aria-hidden="true" className="text-primary" />
                {isThai ? "แหล่งข้อมูลที่ผ่านการตรวจสอบ" : "Verified source references"}
              </h3>
              <p className="apr-section-sub">
                {isThai
                  ? "หลักฐานที่ผ่านการประเมินสำหรับให้ Architect พิจารณา"
                  : "Verified evidence selected for the Architect to consider."}
              </p>
            </div>
            <span className="apr-soft-pill">
              {isThai ? `${usedSources.length} แหล่งที่ยืนยันแล้ว` : `${usedSources.length} verified source(s)`}
            </span>
          </div>

          <ul className="apr-source-list">
            {usedSources.map(src => (
              <li key={src.key} className="apr-source-card">
                <div className="apr-source-head">
                  <div className="min-w-0 flex-1">
                    {src.href ? (
                      <a href={src.href} target="_blank" rel="noreferrer" className="apr-source-title">
                        <span>{src.title}</span>
                        <ExternalLink size={13} aria-hidden="true" className="shrink-0" />
                      </a>
                    ) : (
                      <strong className="apr-source-title-plain">{src.title}</strong>
                    )}
                    <div className="apr-source-meta">
                      {src.publisher && <span>{src.publisher}</span>}
                      {src.dateLabel && <span>· {src.dateLabel}</span>}
                      <span>· {src.origin === "external" ? (isThai ? "แหล่งข้อมูลภายนอก" : "External Reference") : src.origin === "experience" ? (isThai ? "ประสบการณ์เดิม" : "Prior experience") : (isThai ? "คลังความรู้ในระบบ" : "Knowledge memory")}</span>
                    </div>
                  </div>
                </div>

                {src.excerpt && <p className="apr-source-excerpt">“{src.excerpt.slice(0, 300)}{src.excerpt.length > 300 ? "…" : ""}”</p>}

                {src.topics.length > 0 && (
                  <div className="apr-source-topics">
                    <span className="text-[11px] text-muted-foreground">
                      {isThai ? "สนับสนุนหัวข้อ:" : "Supports:"}
                    </span>
                    {src.topics.map(t => (
                      <span key={t} className="apr-soft-pill">{t}</span>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Clean link to Advanced Technical Details for power users */}
      {onOpenAdvanced && (
        <div className="apr-knowledge-footer">
          <p className="text-xs text-muted-foreground">
            {isThai
              ? "ต้องการตรวจสอบคะแนนประเมินหลักฐาน แหล่งข้อมูลที่ถูกปฏิเสธ หรือกลยุทธ์คำค้นเชิงลึก?"
              : "Want to inspect full evidence scoring, excluded sources, or search diagnostics?"}
          </p>
          <button type="button" className="text-xs font-semibold text-primary hover:underline" onClick={onOpenAdvanced}>
            {isThai ? "เปิดรายละเอียดขั้นสูง →" : "Open Advanced Details →"}
          </button>
        </div>
      )}
    </div>
  )
}
