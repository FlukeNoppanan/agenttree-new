import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"

import { Notice } from "@/components/notice"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select } from "@/components/ui/select"
import {
  api,
  type ExperiencePolicy,
  type LearningReadiness,
  type ResearchMode,
  type SearchProviderKind,
  type VersionedExperiencePolicy,
} from "@/lib/api"

const numbers: Record<string, { min: number; max: number; step: number | "any"; fallback: number; en: string; th: string; helpEn: string; helpTh: string }> = {
  native_ivf_probes: { min: 1, max: 96, step: 1, fallback: 16, en: "IVFFlat probes", th: "จำนวนกลุ่มที่ IVFFlat สำรวจ", helpEn: "Initial breadth for a valid IVFFlat index.", helpTh: "จำนวนกลุ่มเริ่มต้นเมื่อดัชนี IVFFlat พร้อมใช้" },
  native_search_ms: { min: 100, max: 3000, step: 1, fallback: 800, en: "Retrieval budget (ms)", th: "งบเวลาค้นต่อคำค้น (ms)", helpEn: "Shared dense and keyword deadline.", helpTh: "เวลารวมสำหรับค้นเวกเตอร์และคำสำคัญ" },
  native_candidates: { min: 20, max: 100, step: 1, fallback: 50, en: "Native candidates", th: "ผู้สมัครต่อคำค้น", helpEn: "Maximum results from each dense or lexical query.", helpTh: "จำนวนผลต่อการค้นเวกเตอร์หรือคำสำคัญ" },
  native_exact_limit: { min: 100, max: 10000, step: 1, fallback: 5000, en: "Exact search limit", th: "ขนาดชุดค้นแบบ exact", helpEn: "Use exact distance ordering up to this eligible count.", helpTh: "จำนวนรายการสูงสุดที่ใช้การเรียงตามระยะแบบ exact" },
  native_ef_search: { min: 40, max: 320, step: 1, fallback: 80, en: "HNSW ef_search", th: "ค่า ef_search ของ HNSW", helpEn: "Search breadth for approximate vector queries.", helpTh: "ความกว้างการสำรวจดัชนีเวกเตอร์" },
  active_knowledge_quota: { min: 1, max: 1000000, step: 1, fallback: 1000, en: "Active knowledge per owner", th: "เพดานความรู้ active ต่อผู้ใช้", helpEn: "Admission limit for new verified knowledge.", helpTh: "จำนวนความรู้ที่อนุญาตให้เก็บต่อเจ้าของ" },
  research_iterations: { min: 1, max: 30, step: 1, fallback: 3, en: "Max Research Iterations", th: "จำนวนรอบการค้นคว้าสูงสุด (Iterations)", helpEn: "Maximum adaptive search-verify rounds per job.", helpTh: "จำนวนรอบค้นคว้าและประเมินหลักฐานสูงสุดต่อ 1 งาน" },
  search_queries: { min: 1, max: 40, step: 1, fallback: 2, en: "Max Search Queries", th: "จำนวนคำค้นหาสูงสุด (Search Queries)", helpEn: "Total external web search queries allowed per job.", helpTh: "จำนวนคำค้นเว็บภายนอกสูงสุดต่อ 1 งาน" },
  fetched_documents: { min: 1, max: 60, step: 1, fallback: 4, en: "Max Fetched Documents", th: "จำนวนเอกสารที่ดึงมาวิเคราะห์สูงสุด", helpEn: "Maximum public web pages fetched and extracted.", helpTh: "จำนวนหน้าเว็บสูงสุดที่ระบบดึงเนื้อหามาประเมิน" },
  research_seconds: { min: 3, max: 600, step: 1, fallback: 25, en: "Max Research Duration (s)", th: "ระยะเวลาค้นคว้าสูงสุด (วินาที)", helpEn: "Hard time budget for external research.", helpTh: "ขีดจำกัดเวลาสูงสุดสำหรับการค้นคว้าภายนอก" },
  continuous_batch_iterations: { min: 1, max: 12, step: 1, fallback: 2, en: "Rounds per batch", th: "รอบต่อชุด", helpEn: "Starts a new batch automatically when the batch reaches its limit.", helpTh: "เริ่มชุดถัดไปอัตโนมัติเมื่อใช้รอบของชุดนี้ครบ" },
  continuous_batch_queries: { min: 1, max: 16, step: 1, fallback: 2, en: "Queries per batch", th: "คำค้นต่อชุด", helpEn: "Each query also counts against the total job budget.", helpTh: "ทุกคำค้นนับรวมในงบของงานด้วย" },
  continuous_batch_documents: { min: 1, max: 24, step: 1, fallback: 8, en: "Document attempts per batch", th: "จำนวนครั้งเปิดเอกสารต่อชุด", helpEn: "Each attempted download counts, even if it returns no usable evidence.", helpTh: "นับเมื่อพยายามโหลดเอกสาร แม้เอกสารจะไม่มีหลักฐานที่ใช้ได้" },
  continuous_batch_seconds: { min: 3, max: 240, step: 1, fallback: 45, en: "Seconds per batch", th: "เวลาต่อชุด (วินาที)", helpEn: "A shorter batch can renew while the total budget still has time.", helpTh: "เมื่อครบเวลาต่อชุด ระบบเริ่มชุดใหม่ได้หากยังมีเวลารวมเหลือ" },
  per_requirement_budget: { min: 1, max: 12, step: 1, fallback: 3, en: "Per-Requirement Query Budget", th: "งบคำค้นต่อ 1 Requirement", helpEn: "Max queries allocated to a single missing requirement.", helpTh: "จำนวนคำค้นสูงสุดที่จัดสรรให้แต่ละ Requirement" },
  stagnation_threshold: { min: 1, max: 10, step: 1, fallback: 3, en: "Stagnation Threshold (rounds)", th: "เกณฑ์ตรวจจับการหยุดนิ่ง (รอบ)", helpEn: "Consecutive zero-gain rounds before switching strategy or pausing.", helpTh: "จำนวนรอบที่ Coverage ไม่เพิ่มติดต่อกันก่อนเปลี่ยนกลยุทธ์หรือพัก" },
  max_budget_extensions: { min: 1, max: 20, step: 1, fallback: 5, en: "Max Checkpoint Extensions", th: "จำนวนครั้งขยายงบจาก Checkpoint สูงสุด", helpEn: "Safety ceiling for user budget extensions per job.", helpTh: "เพดานความปลอดภัยสำหรับการขยายงบประมาณค้นคว้าต่อ 1 งาน" },
  max_token_budget: { min: 2000, max: 500000, step: 1, fallback: 32000, en: "Max Token Budget", th: "งบ Token สูงสุดสำหรับการเรียนรู้", helpEn: "Upper token ceiling across verification calls.", helpTh: "ขีดจำกัด Token สูงสุดสำหรับการประเมินหลักฐาน" },
  max_cost_budget_usd: { min: 0, max: 50, step: "any", fallback: 0.5, en: "Max Cost Budget (USD)", th: "งบค่าใช้จ่ายสูงสุด (USD)", helpEn: "Optional cost guardrail when model pricing is available.", helpTh: "เพดานค่าใช้จ่ายสูงสุดหากระบบมีข้อมูลราคาโมเดล" },
  max_concurrent_research_tasks: { min: 1, max: 6, step: 1, fallback: 2, en: "Max Concurrent Research Tasks", th: "จำนวนงานค้นคว้าพร้อมกันสูงสุด", helpEn: "Bounded concurrency for external search I/O.", helpTh: "จำนวนการเชื่อมต่อค้นคว้าพร้อมกันสูงสุด" },
  candidate_limit: { min: 20, max: 1000, step: 1, fallback: 240, en: "Memory Candidate Limit", th: "จำนวน Experience Candidate สูงสุด", helpEn: "Max historical experiences scanned during retrieval.", helpTh: "จำนวนประสบการณ์เดิมสูงสุดที่ดึงมาประเมิน" },
  request_seconds: { min: 1, max: 30, step: 1, fallback: 7, en: "Per-Request Timeout (s)", th: "Timeout ต่อ 1 คำขอ (วินาที)", helpEn: "HTTP timeout for individual search/page fetches.", helpTh: "เวลาสูงสุดต่อการดึงเว็บ 1 ครั้ง" },
  response_bytes: { min: 16384, max: 2097152, step: 1, fallback: 262144, en: "Max Page Bytes", th: "ขนาดหน้าเว็บสูงสุด (Bytes)", helpEn: "Safety byte cap per fetched document (16 KiB–2 MiB).", helpTh: "ขีดจำกัดขนาดเนื้อหาต่อเอกสารเพื่อความปลอดภัย (16 KiB–2 MiB)" },
  freshness_days: { min: 1, max: 90, step: 1, fallback: 30, en: "Knowledge Freshness (days)", th: "อายุความรู้ที่ยอมรับได้ (วัน)", helpEn: "TTL before verified knowledge requires re-verification.", helpTh: "จำนวนวันก่อนความรู้ที่เก็บไว้หมดอายุและต้องทบทวนใหม่" },
}

const MODE_PRESETS: Record<ResearchMode, { en: string; th: string; descEn: string; descTh: string; patch: Partial<ExperiencePolicy> }> = {
  standard: {
    en: "Standard — Balanced budget for typical teams",
    th: "Standard — งบประมาณระดับปกติสำหรับทีมทั่วไป",
    descEn: "Recommended default (3 iterations, 4 queries, 6 docs, 45s).",
    descTh: "ค่าแนะนำเริ่มต้น (3 รอบ, 4 คำค้น, 6 เอกสาร, 45 วินาที)",
    patch: { research_mode: "standard", research_iterations: 3, search_queries: 4, fetched_documents: 6, research_seconds: 45, per_requirement_budget: 2, stagnation_threshold: 2 },
  },
  extended: {
    en: "Extended — Deeper multi-round search for specialized domains",
    th: "Extended — ค้นคว้าหลายรอบสำหรับโดเมนเฉพาะทางที่ซับซ้อน",
    descEn: "Higher budget (6 iterations, 10 queries, 14 docs, 120s).",
    descTh: "ขยายงบสำหรับการค้นหลายหัวข้อ (6 รอบ, 10 คำค้น, 14 เอกสาร, 120 วินาที)",
    patch: { research_mode: "extended", research_iterations: 6, search_queries: 10, fetched_documents: 14, research_seconds: 120, per_requirement_budget: 4, stagnation_threshold: 3 },
  },
  continuous: {
    en: "Continuous Research — Automatic multi-round until sufficient or budget/stop",
    th: "Continuous Research — ค้นคว้าต่อเนื่องอัตโนมัติจนกว่าจะเพียงพอหรือถึงเพดานปลอดภัย",
    descEn: "Auto-continues up to 12 iterations, 20 queries, 28 docs, 300s (bounded, pauseable).",
    descTh: "ค้นคว้าต่อเนื่องอัตโนมัติสูงสุด 12 รอบ, 20 คำค้น, 28 เอกสาร, 300 วินาที (มีเพดานความปลอดภัยและกดพักได้)",
    patch: { research_mode: "continuous", research_iterations: 12, search_queries: 20, fetched_documents: 28, research_seconds: 300, per_requirement_budget: 6, stagnation_threshold: 4 },
  },
}

export function ExperienceSettings({ targetControl = "" }: { targetControl?: string }) {
  const { t, i18n } = useTranslation()
  const [indexing, setIndexing] = useState<Awaited<ReturnType<typeof api.retrievalIndexing>>>()
  const isThai = i18n.language.startsWith("th")
  const [policy, setPolicy] = useState<VersionedExperiencePolicy>()
  const [readiness, setReadiness] = useState<LearningReadiness>()
  const [error, setError] = useState("")
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)
  const [braveKeyInput, setBraveKeyInput] = useState("")
  const [keyBusy, setKeyBusy] = useState(false)
  const [keyNotice, setKeyNotice] = useState("")
  const [advanced, setAdvanced] = useState(Boolean(targetControl && Object.hasOwn(numbers, targetControl)))
  useEffect(() => {
    let active = true
    api.learningReadiness().then(value => { if (active) setReadiness(value) }).catch(() => {})
    api.getExperiencePolicy().then(value => { if (active) setPolicy(value) })
      .catch(() => { if (active) setError(t("errors.network")) })
    return () => { active = false }
  }, [t])
  const ready = Boolean(policy)
  useEffect(() => {
    if (!ready || !targetControl) return
    const control = document.getElementById(`learning-${targetControl}`)
    control?.scrollIntoView?.({ block: "center" })
    control?.focus({ preventScroll: true })
  }, [ready, targetControl])

  const currentMode: ResearchMode = (policy?.values.research_mode as ResearchMode) || "standard"
  const currentSearchProvider: SearchProviderKind = policy?.values.search_provider === "brave" ? "brave" : "searxng"
  const braveConfigured = Boolean(readiness?.brave_api_key_configured)

  const notifyLearningUpdated = () => {
    window.dispatchEvent(new CustomEvent("agenttree:learning-policy-updated"))
  }

  const refreshReadiness = () => {
    api.learningReadiness().then(value => setReadiness(value)).catch(() => {})
  }

  const validatePolicyValues = (values: ExperiencePolicy): { field?: string; message?: string; inAdvanced?: boolean } => {
    const suff = values.sufficiency_threshold ?? 90
    if (!Number.isFinite(suff) || suff <= 0 || suff > 100) {
      return {
        field: "sufficiency_threshold",
        message: isThai ? "เกณฑ์ความเพียงพอ (RKSA) ต้องอยู่ระหว่าง 0.01–100%" : "RKSA sufficiency threshold must be between 0.01% and 100%.",
      }
    }
    if (!Number.isFinite(values.reuse_threshold) || values.reuse_threshold < 0.25 || values.reuse_threshold > 0.95) {
      return {
        field: "reuse_threshold",
        message: isThai ? "เกณฑ์การนำประสบการณ์เดิมมาใช้ต้องอยู่ระหว่าง 25–95%" : "Reuse threshold must be between 25% and 95%.",
      }
    }
    for (const [key, cfg] of Object.entries(numbers)) {
      const raw = (values as Record<string, unknown>)[key]
      if (raw === undefined) continue
      if (typeof raw !== "number" || !Number.isFinite(raw) || raw < cfg.min || raw > cfg.max) {
        const label = isThai ? cfg.th : cfg.en
        return {
          field: key,
          inAdvanced: true,
          message: isThai
            ? `ค่า "${label}" ต้องอยู่ระหว่าง ${cfg.min}–${cfg.max}`
            : `"${label}" must be between ${cfg.min} and ${cfg.max}.`,
        }
      }
    }
    return {}
  }

  const handleSaveBraveKey = () => {
    const trimmed = braveKeyInput.trim()
    if (!trimmed) return
    setError("")
    setKeyNotice("")
    setKeyBusy(true)
    void api.saveLearningSearchKey(trimmed)
      .then(() => {
        setBraveKeyInput("")
        setKeyNotice(t("experience.searchProvider.keySaved"))
        refreshReadiness()
        notifyLearningUpdated()
      })
      .catch(err => setError(err instanceof Error ? err.message : t("errors.network")))
      .finally(() => setKeyBusy(false))
  }

  const handleClearBraveKey = () => {
    setError("")
    setKeyNotice("")
    setKeyBusy(true)
    void api.clearLearningSearchKey()
      .then(() => {
        setBraveKeyInput("")
        setKeyNotice(t("experience.searchProvider.keyCleared"))
        refreshReadiness()
        notifyLearningUpdated()
      })
      .catch(err => setError(err instanceof Error ? err.message : t("errors.network")))
      .finally(() => setKeyBusy(false))
  }

  return <section className="space-y-4 rounded-xl border border-border bg-card p-4">
    <div><h2 className="font-semibold">{t("experience.title")}</h2>
      <p className="mt-1 text-sm text-muted-foreground">{t("experience.policyHelp")}</p></div>
    {readiness && <p className="text-sm text-muted-foreground">
      {t(`experience.readiness.${readiness.search}`)}
      {readiness.embedding_model && ` · ${readiness.embedding_model}${readiness.native_vector ? " · pgvector" : ""}`}
    </p>}
    {error && <Notice tone="error" message={error} onDismiss={() => setError("")} />}
    {saved && <p role="status" className="text-sm text-primary">{t("experience.savedPolicy")}</p>}
    {policy && <form noValidate className="space-y-4" onSubmit={event => {
      event.preventDefault()
      setError("")
      setSaved(false)
      const invalid = validatePolicyValues(policy.values)
      if (invalid.message) {
        if (invalid.inAdvanced) setAdvanced(true)
        setError(invalid.message)
        if (invalid.field) {
          requestAnimationFrame(() => {
            const el = document.getElementById(`learning-${invalid.field}`)
            el?.scrollIntoView?.({ block: "center" })
            el?.focus({ preventScroll: true })
          })
        }
        return
      }
      setSaving(true)
      void api.saveExperiencePolicy({ revision: policy.revision, values: policy.values }).then(value => {
        setPolicy(value)
        setSaved(true)
        refreshReadiness()
        notifyLearningUpdated()
      })
        .catch(err => setError(err instanceof Error ? err.message : t("errors.network"))).finally(() => setSaving(false))
    }}>
      {(["memory_enabled", "research_enabled"] as const).map(key =>
        <label key={key} className="flex items-center gap-2 text-sm"><input id={`learning-${key}`} type="checkbox" checked={policy.values[key]}
          onChange={event => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, [key]: event.target.checked } }) }} />
          {t(`experience.policy.${key}`)}
        </label>)}
      <label className="flex items-center gap-2 text-sm"><input id="learning-knowledge_retention" type="checkbox"
        checked={policy.values.knowledge_retention ?? true} onChange={event => {
          setSaved(false); setPolicy({ ...policy, values: { ...policy.values, knowledge_retention: event.target.checked } })
        }} />{t("akaa.retainKnowledge")}</label>

      <label className="block space-y-1 text-sm" htmlFor="learning-retrieval-profile">
        {isThai ? "วิธีค้นคืนความรู้" : "Memory retrieval profile"}
        <Select id="learning-retrieval-profile" value={policy.values.retrieval_profile ?? "legacy"}
          onChange={e => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values,
            retrieval_profile: e.target.value === "native" ? "native" : "legacy" } }) }}>
          <option value="legacy">{isThai ? "วิธีเดิม" : "Legacy"}</option>
          <option value="native">PostgreSQL vector + FTS (RRF)</option>
        </Select>
      </label>

      {/* Search Provider (SearXNG Default + Brave Search API BYOK + Auto-Fallback) */}
      <div className="space-y-3 max-w-xl rounded-lg border border-border bg-background/50 p-3">
        <div className="space-y-1">
          <label htmlFor="learning-search_provider" className="text-sm font-medium">
            {t("experience.searchProvider.label")}
          </label>
          <Select
            id="learning-search_provider"
            value={currentSearchProvider}
            onChange={event => {
              const next: SearchProviderKind = event.target.value === "brave" ? "brave" : "searxng"
              setSaved(false)
              setPolicy({ ...policy, values: { ...policy.values, search_provider: next } })
            }}
          >
            <option value="searxng">{t("experience.searchProvider.searxngOption")}</option>
            <option value="brave">{t("experience.searchProvider.braveOption")}</option>
          </Select>
          <p className="text-xs text-muted-foreground">
            {t("experience.searchProvider.help")}
          </p>
        </div>

        <label className="flex items-start gap-2 text-xs">
          <input
            id="learning-search_fallback_enabled"
            type="checkbox"
            className="mt-0.5"
            checked={policy.values.search_fallback_enabled ?? true}
            onChange={event => {
              setSaved(false)
              setPolicy({ ...policy, values: { ...policy.values, search_fallback_enabled: event.target.checked } })
            }}
          />
          <span>
            <strong className="font-medium text-foreground">{t("experience.searchProvider.fallbackLabel")}</strong>
            <span className="block text-muted-foreground">{t("experience.searchProvider.fallbackHelp")}</span>
          </span>
        </label>

        <div className="space-y-2 border-t border-border pt-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="learning-brave_api_key" className="text-xs font-medium">
              {t("experience.searchProvider.braveKeyLabel")}
            </label>
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                braveConfigured
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                  : "border-border bg-muted text-muted-foreground"
              }`}
            >
              {braveConfigured
                ? t("experience.searchProvider.keyConfigured")
                : t("experience.searchProvider.keyNotConfigured")}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id="learning-brave_api_key"
              type="password"
              autoComplete="new-password"
              className="min-w-[14rem] flex-1"
              placeholder={braveConfigured
                ? t("experience.searchProvider.keyReplacePlaceholder")
                : t("experience.searchProvider.keyPlaceholder")}
              value={braveKeyInput}
              onChange={event => {
                setKeyNotice("")
                setBraveKeyInput(event.target.value)
              }}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={keyBusy || !braveKeyInput.trim()}
              onClick={handleSaveBraveKey}
            >
              {t("experience.searchProvider.saveKey")}
            </Button>
            {braveConfigured && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={keyBusy}
                onClick={handleClearBraveKey}
              >
                {t("experience.searchProvider.clearKey")}
              </Button>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            {t("experience.searchProvider.braveKeyHelp")}
          </p>
          {keyNotice && <p role="status" className="text-xs text-primary">{keyNotice}</p>}
        </div>
      </div>

      {/* Part 6.1 & 6.2: Configurable Research Mode Selector */}
      <div className="space-y-2 max-w-xl rounded-lg border border-border bg-background/50 p-3">
        <label htmlFor="learning-research_mode" className="text-sm font-medium">
          {isThai ? "โหมดการค้นคว้าความรู้ภายนอก (Research Mode)" : "External Research Mode"}
        </label>
        <Select
          id="learning-research_mode"
          value={currentMode}
          onChange={event => {
            const chosen = (event.target.value as ResearchMode) || "standard"
            const preset = MODE_PRESETS[chosen]
            setSaved(false)
            setPolicy({ ...policy, values: { ...policy.values, ...(preset?.patch ?? { research_mode: chosen }) } })
          }}
        >
          {(["standard", "extended", "continuous"] as const).map(mode => (
            <option key={mode} value={mode}>{isThai ? MODE_PRESETS[mode].th : MODE_PRESETS[mode].en}</option>
          ))}
        </Select>
        <p className="text-xs text-muted-foreground">
          {isThai ? MODE_PRESETS[currentMode].descTh : MODE_PRESETS[currentMode].descEn}
        </p>
        <div className="flex flex-wrap gap-4 pt-1 text-xs">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={policy.values.auto_query_reformulation ?? true}
              onChange={e => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, auto_query_reformulation: e.target.checked } }) }} />
            {isThai ? "ปรับคำค้นอัตโนมัติ (Auto Reformulation)" : "Auto Query Reformulation"}
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={policy.values.auto_checkpoint ?? true}
              onChange={e => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, auto_checkpoint: e.target.checked } }) }} />
            {isThai ? "บันทึก Checkpoint อัตโนมัติ" : "Auto Checkpoint"}
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={policy.values.auto_resume ?? false}
              onChange={e => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, auto_resume: e.target.checked } }) }} />
            {isThai ? "ทำต่ออัตโนมัติเมื่อบริการรีสตาร์ท (Auto Resume)" : "Auto Resume"}
          </label>
        </div>
      </div>

      <div className="space-y-2 max-w-xl">
        <label htmlFor="learning-sufficiency_threshold" className="text-sm font-medium">{t("akaa.threshold")} (%)</label>
        <Input id="learning-sufficiency_threshold" className="max-w-40" required type="number" min={.01} max={100} step="any"
          value={policy.values.sufficiency_threshold === undefined ? 90 : Number.isFinite(policy.values.sufficiency_threshold) ? policy.values.sufficiency_threshold : ""}
          onChange={event => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, sufficiency_threshold: event.target.valueAsNumber } }) }} />
      </div>
      <div className="space-y-2 max-w-xl">
        <label htmlFor="learning-reuse_threshold" className="text-sm font-medium">{t("learningUx.sufficientThreshold")} (%)</label>
        <Input id="learning-reuse_threshold" className="max-w-40" required type="number" min={25} max={95} step="any"
          value={Number.isFinite(policy.values.reuse_threshold) ? Number((policy.values.reuse_threshold * 100).toPrecision(15)) : ""}
          aria-describedby="learning-reuse-help" onChange={event => {
            setSaved(false)
            setPolicy({ ...policy, values: { ...policy.values, reuse_threshold: event.target.valueAsNumber / 100 } })
          }} />
        <p id="learning-reuse-help" className="text-sm text-muted-foreground">{t("learningUx.editThresholdHelp")}
          {policy.defaults && <> {t("learningUx.thresholdDefault", { value: Math.round(policy.defaults.reuse_threshold * 100) })}</>}</p>
      </div>
      {policy.values.retrieval_profile === "native" && <section>
        <Button type="button" onClick={() => api.retrievalIndexing().then(setIndexing).catch(() => setError(t("errors.network")))}>
          {isThai ? "ตรวจสถานะดัชนี" : "Check indexing status"}
        </Button>
        {indexing && <dl className="text-sm">
          {Object.entries(indexing.projections).map(([table,counts]) => <div key={table}><dt>{table}</dt>
            <dd>{Object.entries(counts).map(([state,n]) => `${state} ${n}`).join(" · ") || "0"}</dd></div>)}
          <div><dt>{isThai ? "คิวสร้าง embedding" : "Embedding queue"}</dt><dd>{Object.entries(indexing.queue).map(([state,n]) => `${state} ${n}`).join(" · ") || "0"}</dd></div>
          <div><dt>p95 (ms)</dt><dd>{indexing.traffic.latency_ms["95"]?.toFixed(1) ?? "—"}</dd></div>
        </dl>}
      </section>}
      <details open={advanced} onToggle={event => setAdvanced(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-medium">{t("refinement.advanced")}</summary>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={policy.values.native_ann_enabled ?? false}
            onChange={e => { setSaved(false); setPolicy({ ...policy, values: { ...policy.values, native_ann_enabled: e.target.checked } }) }} />
          {isThai ? "อนุญาต HNSW เมื่อชุดผู้สมัครเกินขนาดค้นแบบ exact" : "Allow HNSW above the exact search limit"}
        </label>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {(["native_model","native_digest"] as const).map(key => <label key={key} className="text-sm">
            {key === "native_model" ? (isThai ? "โมเดล embedding" : "Embedding model") : (isThai ? "Digest ของโมเดล" : "Model digest")}
            <Input value={policy.values[key] ?? ""} onChange={e => {
              setSaved(false); setPolicy({ ...policy, values: { ...policy.values, [key]: e.target.value.trim() } })
            }} />
          </label>)}
          {Object.entries(numbers).map(([key, cfg]) => {
            const rawVal = (policy.values as Record<string, unknown>)[key]
            const numVal = rawVal === undefined ? cfg.fallback : typeof rawVal === "number" && Number.isFinite(rawVal) ? rawVal : ""
            return <label key={key} className="space-y-1 text-sm">
              <span className="font-medium">{t(`experience.policy.${key}`, { defaultValue: isThai ? cfg.th : cfg.en })}</span>
              <Input id={`learning-${key}`} required type="number" value={numVal}
                min={cfg.min} max={cfg.max} step={cfg.step} onChange={event => {
                  setSaved(false)
                  setPolicy({ ...policy, values: { ...policy.values, [key]: event.target.valueAsNumber } })
                }} />
              <span className="block text-xs text-muted-foreground">{isThai ? cfg.helpTh : cfg.helpEn}</span>
            </label>
          })}
        </div>
      </details>
      <div className="flex flex-wrap items-center gap-3"><Button type="submit" disabled={saving}>{t("experience.savePolicy")}</Button>
        {policy.defaults && <Button type="button" variant="outline" disabled={saving} onClick={() => {
          if (policy.defaults) { setSaved(false); setPolicy({ ...policy, values: policy.defaults }) }
        }}>{t("learningUx.loadDefaults")}</Button>}
        {saved && <span className="text-sm text-primary">{t("experience.savedPolicy")}</span>}
        {error && <span className="text-sm text-destructive">{error}</span>}
      </div>
    </form>}
  </section>
}
