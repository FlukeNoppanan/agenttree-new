"""Deterministic analysis and privacy-limited public research topics."""

import json
import re
from unicodedata import normalize

from backend.core.sanitization import sanitize_value
from backend.learning.contracts import Requirements

TOPICS = {
    "translation": ("literary translation terminology and editorial review", (
        "translation", "translate", "chinese novels", "literary", "glossary", "terminology",
        "แปลภาษา", "แปลนิยาย", "แปลบทความ", "แปลเอกสาร", "การแปล", "นักแปล", "นิยายจีน", "วรรณกรรมแปล", "อภิธานศัพท์")),
    "security": ("web application security, RBAC and audit controls", (
        "web security", "security audit", "rbac", "owasp", "jwt", "cors", "rate limiting",
        "authentication", "authorization", "vulnerability", "penetration test", "appsec",
        "ความปลอดภัยเว็บ", "ความปลอดภัยแอปพลิเคชัน", "ตรวจสอบสิทธิ์", "ตรวจสอบความปลอดภัย", "ช่องโหว่")),
    "devops": ("DevOps, SRE incident response, backup and observability", (
        "devops", "sre", "incident response", "runbook", "backup/restore", "zero-downtime",
        "docker compose", "kubernetes", "ci/cd", "site reliability", "postmortem",
        "แผนรับมือเหตุฉุกเฉิน", "สำรองข้อมูล", "กู้คืนระบบ", "รันบุ๊ก")),
    "ai_systems": ("multi-provider LLM routing, caching, fallback and model evaluation", (
        "llm routing", "multi-provider llm", "semantic caching", "fallback policy", "model evaluation",
        "benchmark", "ollama", "cerebras", "prompt engineering", "multi-agent",
        "กลยุทธ์การจัดการ llm", "การจัดการ llm", "ประเมินโมเดล", "เปรียบเทียบโมเดล")),
    "product": ("product positioning, pricing tiers and go-to-market strategy", (
        "go-to-market", "gtm", "product positioning", "pricing tier", "value proposition",
        "audience messaging", "product strategy", "launch plan",
        "กลยุทธ์ผลิตภัณฑ์", "แผนการตลาด", "จุดขายผลิตภัณฑ์", "โครงสร้างราคา")),
    "backend_api": ("backend API, notification, webhook and resilient queue architecture", (
        "webhook delivery", "notification", "dead-letter queue", "dlq", "idempotency",
        "exponential backoff", "hmac signature", "message queue", "event-driven",
        "ระบบส่งแจ้งเตือน", "สถาปัตยกรรมระบบส่งแจ้งเตือน", "ออกแบบ api")),
    "network": ("enterprise campus network design", (
        "network architecture", "network design", "enterprise network", "campus network", "vlan",
        "routing", "dhcp", "dns", "firewall", "acl", "subnet", "subnetting", "ip addressing",
        "network security", "network segmentation", "เครือข่ายองค์กร", "ออกแบบเครือข่าย", "ระบบเครือข่าย",
        "สถาปัตยกรรมเครือข่าย", "เราท์ติ้ง", "ไฟร์วอลล์")),
    "software": ("software architecture and testing", (
        "software", "offline", "web app", "exam platform", "microservices", "api architecture",
        "ซอฟต์แวร์", "ออฟไลน์", "แพลตฟอร์มสอบ", "เว็บแอป", "แอปพลิเคชัน")),
    "education": ("instructional design and assessment", (
        "education", "lesson", "curriculum", "การศึกษา", "แผนการสอน", "หลักสูตร")),
    "rpg_open": ("open-world RPG design and development", (
        "role-playing game", "role playing game", "game design document", "video game design",
        "วิดีโอเกม", "ออกแบบเกม", "พัฒนาเกม", "เกม rpg")),
    "document": ("document review and editorial quality assurance", (
        "document", "editorial", "report", "draft", "review", "legal document", "contract review",
        "technical specification", "design document", "tdd",
        "เอกสาร", "รายงาน", "ตรวจแก้", "บรรณาธิการ")),
    "data": ("retail sales data analytics and statistical modeling", (
        "dataset", "statistics", "statistical", "data analysis", "sales analytics", "retail analytics",
        "csv", "anomaly detection", "forecasting", "วิเคราะห์ข้อมูล", "ยอดขาย", "สถิติ", "ชุดข้อมูล", "ความผิดปกติของข้อมูล")),
    "operations": ("project planning and process improvement", (
        "project plan", "operations", "supply chain", "วางแผนโครงการ", "กระบวนการปฏิบัติงาน", "จัดการโครงการ")),
}

# Stable aliases give lexical fallback a cross-language signal and restrict
# external queries to generic vocabulary. User wording never becomes a query.
FACETS = {
    "network": {
        "network_segmentation": ("VLAN segmentation and routing design", ("vlan", "segmentation", "network segmentation", "routing", "แบ่งเครือข่าย", "แบ่งวง", "เราท์ติ้ง")),
        "ip_addressing_services": ("enterprise IP addressing, subnetting, DHCP and DNS design", ("ip address", "ip addressing", "subnet", "subnetting", "cidr", "dhcp", "dns", "ซับเน็ต", "แจก ip", "ไอพี")),
        "network_security": ("enterprise network security, firewall and ACL design", ("network security", "firewall", "acl", "access control list", "ids", "ips", "zero trust", "ความปลอดภัยเครือข่าย", "ไฟร์วอลล์")),
        "network_capacity": ("capacity planning and uplink sizing", ("employee", "department", "capacity", "bandwidth", "users", "ผู้ใช้งาน", "พนักงาน", "แผนก", "รองรับผู้ใช้", "รองรับพนักงาน", "รองรับเครื่อง", "แบนด์วิดท์")),
        "network_redundancy": ("redundancy and high availability design", ("redundan", "availability", "failover", "ความพร้อมใช้", "ลิงก์สำรอง")),
        "network_wireless": ("wireless coverage and density planning", ("wireless", "wi-fi", "wifi", "ไร้สาย", "ไวไฟ")),
        "disaster_recovery": ("enterprise disaster recovery and backup architecture", ("disaster recovery", "rto", "rpo", "backup", "กู้คืนระบบ", "สำรองข้อมูล")),
        "identity_management": ("identity and access management security architecture", ("identity management", "iam", "active directory", "sso", "rbac", "จัดการสิทธิ์")),
        "monitoring": ("network and server infrastructure monitoring observability", ("monitoring", "observability", "alerting", "telemetry", "เฝ้าระวัง", "มอนิเตอร์")),
    },
    "translation": {
        "translation_terminology": ("literary translation glossary and terminology consistency", ("terminology", "glossary", "proper names", "อภิธานศัพท์", "คำศัพท์เฉพาะ", "ชื่อเฉพาะ", "ชื่อบุคคล")),
        "translation_continuity": ("fiction translation continuity and editorial quality", ("continuity", "character voice", "serial fiction", "ความต่อเนื่อง", "สำนวนตัวละคร", "น้ำเสียงตัวละคร")),
        "translation_fiction": ("literary translation style and editorial review", ("novel", "fiction", "literary", "นิยาย", "วรรณกรรม")),
    },
    "software": {
        "offline_delivery": ("offline application architecture and recovery", ("offline", "without internet", "air-gapped", "ออฟไลน์", "ไม่มีอินเทอร์เน็ต")),
        "load_testing": ("application load testing and capacity validation", ("load test", "concurrent", "stress test", "ทดสอบโหลด", "ผู้ใช้พร้อมกัน")),
        "security_compliance": ("application security and regulatory compliance architecture", ("owasp", "pci-dss", "pci dss", "hipaa", "iso 27001", "soc 2", "pdpa", "gdpr", "compliance standard", "มาตรฐานความปลอดภัยสารสนเทศ")),
    },
    "data": {
        "statistical_methodology": ("statistical modeling and time-series forecasting methodology", (
            "hypothesis test", "p-value", "bayesian", "arima", "econometric", "causal inference",
            "การทดสอบสมมติฐานทางสถิติ", "แบบจำลองทางสถิติขั้นสูง", "อนุกรมเวลาเชิงเศรษฐมิติ")),
        "data_governance": ("data privacy governance and regulatory compliance", (
            "pdpa", "gdpr", "hipaa", "pii anonymization", "data governance", "คุ้มครองข้อมูลส่วนบุคคล")),
    },
}
CAPACITY_GAP = "changed_scale"

# Domains whose specialized engineering/compliance facets carry critical design risk
# when coupled with mandatory directives.
CRITICAL_DESIGN_FACETS: frozenset[str] = frozenset({
    "network_segmentation",
    "ip_addressing_services",
    "network_security",
    "network_redundancy",
    "network_wireless",
    "disaster_recovery",
    "identity_management",
    "offline_delivery",
    "load_testing",
    "security_compliance",
    "translation_terminology",
    "translation_continuity",
    "statistical_methodology",
    "data_governance",
})

REQUIREMENT_CATEGORIES = (
    "DOMAIN_KNOWLEDGE",
    "TEAM_STRUCTURE",
    "WORKFLOW",
    "CAPABILITY",
    "QUALITY_CONSTRAINT",
    "RUNTIME_REQUIREMENT",
    "OUTPUT_CONTRACT",
)

_TEAM_STRUCTURE_RE = re.compile(
    r"\b(?:root|manager|specialist|specialists|agent count|number of agents|hierarchy|team structure|"
    r"role breakdown|lead agent|sub-?agent|max(?:imum)?(?:\s+of)?\s+(?:\d+|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+agents?)\b|"
    r"กำหนดให้มี\s*agent|จำนวน(?:ไม่เกิน)?\s*\d*\s*agent|โครงสร้าง(?:\s*root|ทีม)|นับ\s*root|"
    r"บทบาทหลัก|ผู้เชี่ยวชาญ.*ตัว|ต้องมี\s*root|ออกแบบโครงสร้าง",
    re.I,
)
_OUTPUT_CONTRACT_RE = re.compile(
    r"\b(?:executive\s+report|management\s+report|summary\s+table|business\s+recommendation|decision\s+report|"
    r"dashboard|deliverable|output\s+format|report\s+format|chart(?:s)?\s+and\s+table|markdown\s+report|"
    r"json\s+output|structured\s+report|final\s+report|executive\s+summary)\b|"
    r"รายงาน(?:ที่)?ผู้บริหาร|จัดทำรายงาน|ตารางสรุป|ข้อเสนอแนะทางธุรกิจ|สร้างกราฟและตาราง|สรุปสำหรับผู้บริหาร|"
    r"นำไปใช้ตัดสินใจ|รูปแบบผลลัพธ์|รายงานสรุป",
    re.I,
)
_CAPABILITY_RE = re.compile(
    r"\b(?:skill|skills|tool|tools|mcp|plugin|permission|capability|capabilities|tool assignment|"
    r"csv|excel|spreadsheet|file\s+read\w*|data\s+ingestion|chart\w*|graph\w*|plot\w*|visualiz\w*|"
    r"python\s+code|sql\s+query|calculator|comput\w*)\b|"
    r"พิจารณา(?:มอบหมาย)?\s*skill|เลือก\s*tool|มอบหมาย\s*skill|เครื่องมือ|ทักษะที่จำเป็น|สิทธิ์การใช้งาน|"
    r"ไฟล์\s*csv|อ่านไฟล์|สร้างกราฟ|การคำนวณ|ความสามารถที่มีอยู่จริง",
    re.I,
)
_WORKFLOW_RE = re.compile(
    r"\b(?:dependenc(?:y|ies)|dag|handoff|workflow|parallel|sequential|revision|review loop|"
    r"escalat\w*|delegate|send back|task breakdown|task decomposition|manager review|root review|"
    r"sales\s+trend|customer\s+behavior|product\s+performance|anomaly\s+detection|data\s+clean\w*|"
    r"general\s+assistant|q&a|question\s+answering|novel\s+translation|code\s+review|agile\s+workflow)\b|"
    r"ลำดับงาน|ความสัมพันธ์ระหว่าง\s*agent|ส่งงานกลับไปแก้ไข|ทบทวนผลลัพธ์|ตรวจสอบผลลัพธ์|"
    r"มอบหมายงาน|ส่งต่อผลลัพธ์|แบ่งหน้าที่ตามความเชี่ยวชาญ|ตรวจสอบความถูกต้องระหว่าง|"
    r"วิเคราะห์แนวโน้มยอดขาย|พฤติกรรมลูกค้า|ประสิทธิภาพของสินค้า|ตรวจสอบความผิดปกติของข้อมูล|"
    r"วิเคราะห์ข้อมูลยอดขาย|ตอบคำถามทั่วไป|แปลนิยาย|พัฒนาซอฟต์แวร์",
    re.I,
)
_QUALITY_CONSTRAINT_RE = re.compile(
    r"\b(?:clarity|consistency|accuracy|non-?redundant|no duplicate|concise|auditab\w*|"
    r"readab\w*|actionable|natural\s+tone|faithful\s+translation|maintainab\w*|code\s+quality|"
    r"general\s+recommendations?\s+only|official\s+or\s+academic\s+sources?|no\s+actual\s+implementation|"
    r"public-?reference\s+checklist)\b|"
    r"ความถูกต้องและความสอดคล้อง|ความสอดคล้อง|คุณภาพผลลัพธ์|ตรวจสอบย้อนกลับได้|ไม่ซ้ำซ้อน|"
    r"อ่านง่าย|เป็นธรรมชาติ|ถูกต้องแม่นยำ|อ้างอิงแหล่งวิชาการ|หน่วยงานรัฐ|เน้นคำแนะนำทั่วไป|ไม่ลงมือปฏิบัติจริง",
    re.I,
)
_RUNTIME_REQUIREMENT_RE = re.compile(
    r"\b(?:multi-?agent runtime|agenttree runtime|runtime execution|execution trace|local model|ollama|context window|"
    r"token budget|timeout|latency|real execution|executable runtime|production runtime)\b|"
    r"multi-?agent\s*runtime|นำไปใช้งานผ่าน.*runtime|ใช้งานจริงใน.*agenttree|รันได้จริง|รันบน\s*runtime|ตรวจสอบ\s*trace",
    re.I,
)

_PRIVATE = re.compile(
    r"https?://\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}|"
    r"\b(?:api[ _-]?key|secret|password|token|credential|รหัสผ่าน)\s*[:=]\s*\S+|"
    r"\b(?:sk-|ghp_|AIza)[A-Za-z0-9_\-]{12,}|\b\d{9,}\b",
    re.IGNORECASE,
)


def unwrap_structured_brief(value: str) -> str:
    """Extract clean human-readable prose if a caller passed a JSON requirement envelope."""
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return value
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        return value
    if not isinstance(parsed, dict):
        return value
    # Only unwrap known requirement / lifecycle envelopes (never arbitrary JSON user text).
    envelope_keys = {"specification", "attachment_ids", "conversation_id", "message_id", "goal", "summary", "objective", "requirements"}
    if not (envelope_keys & set(parsed.keys())):
        return value
    spec = parsed.get("specification") if isinstance(parsed.get("specification"), dict) else parsed
    lines: list[str] = []
    for field, label in (
        ("objective", ""),
        ("goal", ""),
        ("summary", ""),
    ):
        text = spec.get(field) if isinstance(spec, dict) else None
        if isinstance(text, str) and text.strip():
            lines.append(f"{label}{text.strip()}")
    if isinstance(spec, dict):
        for field, label in (
            ("deliverables", "Deliverables"),
            ("constraints", "Constraints"),
            ("capabilities", "Capabilities"),
            ("tools", "Tools"),
            ("verification", "Verification"),
        ):
            items = spec.get(field)
            if isinstance(items, list):
                cleaned = [str(item).strip() for item in items if isinstance(item, str) and item.strip()]
                if cleaned:
                    lines.append(f"{label}: " + "; ".join(cleaned))
            elif isinstance(items, str) and items.strip():
                lines.append(f"{label}: {items.strip()}")
        for field, label in (("output_format", "Output format"), ("audience", "Audience"), ("domain", "Domain"), ("language", "Language")):
            val = spec.get(field)
            if isinstance(val, str) and val.strip():
                lines.append(f"{label}: {val.strip()}")
    size_note = parsed.get("original_team_size_requirement")
    if isinstance(size_note, str) and size_note.strip() and size_note.strip() not in "\n".join(lines):
        lines.append(size_note.strip())
    if not lines:
        return value
    return "\n".join(lines)


def private_text(value: str, limit: int = 6000) -> str:
    unwrapped = unwrap_structured_brief(value)
    return _PRIVATE.sub("[redacted]", sanitize_value(unwrapped))[:limit]


def classify_clause(clause: str, default_domain: str = "general") -> tuple[str, set[str], set[str]]:
    """Classify a single atomic brief clause into one of the 7 requirement categories.

    Returns (primary_category, matched_domains, secondary_categories).
    Strict separation of Team Design Knowledge vs Task Execution:
      - Only clauses carrying genuine specialized domain-design facets (or explicit
        domain design/editorial standards without operational/structural classification)
        enter DOMAIN_KNOWLEDGE for RKSA verification.
      - Operational task execution steps (reading CSV, anomaly checks, sales trend analysis,
        charts, executive reports, Q&A, general translation, standard software tasks) route
        to CAPABILITY, WORKFLOW, OUTPUT_CONTRACT, TEAM_STRUCTURE, QUALITY_CONSTRAINT, or
        RUNTIME_REQUIREMENT instead of falsely blocking the Knowledge Sufficiency Gate.
    """
    folded = normalize("NFKC", clause).casefold()
    matched_domains = {name for name, (_, terms) in TOPICS.items() if any(term in folded for term in terms)}
    matched_facets: set[str] = set()
    facet_domains: set[str] = set()
    for dom_name in FACETS:
        dom_facets = facets(clause, dom_name)
        if dom_name == "network":
            has_net_ctx = (
                "network" in matched_domains
                or default_domain == "network"
                or any(k in folded for k in (
                    "bandwidth", "uplink", "throughput", "แบนด์วิดท์",
                    "server", "router", "switch", "firewall", "vlan", "subnet",
                    "snmp", "netflow", "datacenter", "cloud", "kubernetes",
                    "เซิร์ฟเวอร์", "เครือข่าย", "ไฟร์วอลล์", "เราท์ติ้ง",
                ))
            )
            if "network_capacity" in dom_facets and not has_net_ctx:
                dom_facets.discard("network_capacity")
            if "monitoring" in dom_facets and not has_net_ctx:
                # Generic 'monitoring' / 'telemetry' / 'เฝ้าระวัง' only maps to IT network/monitoring
                # when IT/networking context is actually present (never ecology, agriculture, medical, ocean, etc.).
                dom_facets.discard("monitoring")
            if "identity_management" in dom_facets and not has_net_ctx:
                # App-level RBAC / JWT / web security belongs to 'security', not enterprise 'network'.
                dom_facets.discard("identity_management")
        if dom_name == "translation":
            # translation_fiction is a bilingual Experience Memory similarity facet;
            # only explicit glossary/terminology or serial continuity governance requires domain knowledge verification.
            dom_facets.discard("translation_fiction")
        if dom_facets:
            facet_domains.add(dom_name)
            matched_domains.add(dom_name)
            matched_facets.update(dom_facets)

    non_domain_hits: list[str] = []
    if _TEAM_STRUCTURE_RE.search(clause):
        non_domain_hits.append("TEAM_STRUCTURE")
    if _OUTPUT_CONTRACT_RE.search(clause):
        non_domain_hits.append("OUTPUT_CONTRACT")
    if _CAPABILITY_RE.search(clause):
        non_domain_hits.append("CAPABILITY")
    if _WORKFLOW_RE.search(clause):
        non_domain_hits.append("WORKFLOW")
    if _RUNTIME_REQUIREMENT_RE.search(clause):
        non_domain_hits.append("RUNTIME_REQUIREMENT")
    if _QUALITY_CONSTRAINT_RE.search(clause):
        non_domain_hits.append("QUALITY_CONSTRAINT")

    # Headings like "### 1. Root — Network Assurance Lead" are TEAM_STRUCTURE even if "network" appears in the role title.
    is_role_heading = bool(re.match(r"^(?:#{1,4}\s*)?(?:\d+\.\s*)?(?:root|manager|specialist)\b", clause.strip(), re.I))
    if is_role_heading and not matched_facets:
        return "TEAM_STRUCTURE", set(), set(non_domain_hits[1:])

    # Genuine specialized design facets (VLAN, Firewall/ACL, DHCP/DNS, Offline Delivery, Load Testing,
    # Translation Glossary/Terminology, Security Compliance, Statistical Methodology, Data Governance)
    # ALWAYS require DOMAIN_KNOWLEDGE evaluation (while keeping secondary non-domain directives attached).
    if matched_facets:
        return "DOMAIN_KNOWLEDGE", facet_domains, set(non_domain_hits)

    # Pure structural / output / capability / workflow / runtime / quality directives
    # NEVER pollute DOMAIN_KNOWLEDGE (AI Team Architect designs the team; specialists execute these at runtime).
    if non_domain_hits:
        # Preserve priority order: TEAM_STRUCTURE > CAPABILITY (when explicit skills/tools or CSV) > OUTPUT_CONTRACT > WORKFLOW > RUNTIME > QUALITY
        if "CAPABILITY" in non_domain_hits and "OUTPUT_CONTRACT" in non_domain_hits:
            # Explicit Skills/Tools assignment clauses lead with CAPABILITY; report/chart deliverable clauses lead with OUTPUT_CONTRACT
            if re.search(r"\b(?:skill|skills|tool|tools|mcp|csv)\b|มอบหมาย|อ่านไฟล์|ไฟล์\s*csv", clause, re.I):
                primary = "CAPABILITY"
            else:
                primary = "OUTPUT_CONTRACT"
            return primary, set(), set(non_domain_hits) - {primary}
        return non_domain_hits[0], set(), set(non_domain_hits[1:])

    # Explicit high-rigor engineering/legal domain phrases without operational tags
    if "network" in matched_domains:
        return "DOMAIN_KNOWLEDGE", {"network"}, set()

    if "document" in matched_domains and re.search(
        r"\b(?:editorial\s+guideline|legal\s+document|contract\s+review|regulatory\s+filing|policy\s+document)\b|เอกสารทางกฎหมาย|ตรวจสัญญา|บรรณาธิการ",
        clause,
        re.I,
    ):
        return "DOMAIN_KNOWLEDGE", {"document"}, set()

    if "translation" in matched_domains and re.search(r"\b(?:literary|editorial|glossary|terminology)\b|บรรณาธิการ|อภิธานศัพท์", clause, re.I):
        return "DOMAIN_KNOWLEDGE", {"translation"}, set()

    if "software" in matched_domains and re.search(r"\b(?:architecture|offline|compliance|security|distributed|high availability)\b|สถาปัตยกรรม|ออฟไลน์", clause, re.I):
        return "DOMAIN_KNOWLEDGE", {"software"}, set()

    # General assistant / operational brief clauses without specialized design knowledge needs
    # route to WORKFLOW (task execution specification) instead of blocking Knowledge Gate.
    return "WORKFLOW", set(), set()


def split_clauses_with_spans(objective: str) -> list[tuple[str, int, int]]:
    """Split a brief into atomic clauses while preserving exact (start, end) source spans."""
    results: list[tuple[str, int, int]] = []
    # Step 1: Primary split on line breaks, semicolons, sentence boundaries, or explicit mandatory transitions
    primary_boundary = re.compile(
        r"[\n;]+|(?<=[.!?])\s+|(?=,\s*(?:must|ต้อง|ห้าม))|"
        r"\s+(?:and\s+)(?=(?:identify|assess|evaluate|verify|determine|calibrate|classify|inspect)\s)",
        re.I,
    )
    # Step 2: Secondary atomic split inside long multi-concern Thai/English clauses (>85 chars)
    sub_boundary = re.compile(
        r"(?=\s+(?:โดยสามารถ|โดยแบ่ง|พร้อมจัดทำ|พร้อมทั้ง|และจัดทำ|รวมถึงการจัดทำ|ตรวจสอบความผิดปกติ|วิเคราะห์แนวโน้ม|สร้างกราฟ))|"
        r"(?=,\s+(?:and\s+(?:generate|produce|create|build|verify|check)|while\s+|as\s+well\s+as\s+))",
        re.I,
    )

    def _emit_segment(text_slice: str, abs_start: int) -> None:
        stripped = text_slice.strip(" ;•-\t*,")
        if not stripped:
            return
        rel = text_slice.find(stripped)
        seg_start = abs_start + max(0, rel)
        if len(stripped) > 85:
            sub_matches = list(sub_boundary.finditer(stripped))
            if sub_matches:
                spos = 0
                emitted_any = False
                for sm in sub_matches:
                    part = stripped[spos:sm.start()]
                    p_clean = part.strip(" ;•-\t*,")
                    if len(p_clean) >= 12:
                        prel = part.find(p_clean)
                        ps = seg_start + spos + max(0, prel)
                        results.append((p_clean, ps, ps + len(p_clean)))
                        emitted_any = True
                        spos = sm.start()
                tail_part = stripped[spos:]
                t_clean = tail_part.strip(" ;•-\t*,")
                if t_clean and (emitted_any or len(t_clean) >= 8):
                    trel = tail_part.find(t_clean)
                    ts = seg_start + spos + max(0, trel)
                    results.append((t_clean, ts, ts + len(t_clean)))
                    return
        results.append((stripped, seg_start, seg_start + len(stripped)))

    pos = 0
    for match in primary_boundary.finditer(objective):
        _emit_segment(objective[pos:match.start()], pos)
        pos = match.end()
    _emit_segment(objective[pos:], pos)
    return results


def analyse(brief: str, max_agents: int, budget: str = "balanced") -> Requirements:
    objective = private_text(brief)
    folded = normalize("NFKC", objective).casefold()
    category = domain(folded)
    clauses = [part.strip()[:300] for part in re.split(r"[\n.!?]+", objective) if part.strip()]
    constraints = [line for line in clauses if re.search(
        r"\b(?:must|without|only|never|offline|no external)\b|ต้อง|ห้าม|เท่านั้น|ออฟไลน์", line, re.I,
    )]
    return Requirements(
        objective=objective, language="th" if re.search(r"[ก-๙]", objective) else "en",
        category=category, max_agents=max_agents, budget=budget,
        objectives=clauses[:1], explicit_constraints=constraints[:8],
    )


def domain(text: str) -> str:
    folded = normalize("NFKC", text).casefold()
    if re.search(r"\b(?:rpg|open[- ]world)\b|เกมอาร์พีจี", folded) and (
        re.search(r"\b(?:game|gaming|quest|rpg)\b", folded) or "เกม" in folded
    ):
        return "rpg_open"
    return next((name for name, (_, terms) in TOPICS.items() if any(term in folded for term in terms)), "general")


def facets(text: str, category: str) -> set[str]:
    folded = normalize("NFKC", text).casefold().replace("-", " ").replace("_", " ")
    return {name for name, (_, terms) in FACETS.get(category, {}).items()
            if any(term.replace("-", " ") in folded for term in terms)}


def research_queries(requirement: Requirements, gaps: list[str] | None = None) -> list[str]:
    category = domain(requirement.objective)
    topic = TOPICS.get(category)
    if topic is None:
        return []
    focused = [value[0] for key, value in FACETS.get(category, {}).items() if key in (gaps or ())]
    if CAPACITY_GAP in (gaps or ()) and category == "network":
        focused.insert(0, "enterprise campus network capacity validation")
    focused = list(dict.fromkeys(focused))
    if focused:
        return [f"{value} guidelines" for value in focused] + [f"{focused[0]} design review"]
    return [f"{topic[0]} official guidelines", f"{topic[0]} review practices",
            f"{topic[0]} implementation tradeoffs", f"{topic[0]} validation criteria"]
