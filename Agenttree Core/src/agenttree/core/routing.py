"""Select a small deterministic cover, without duplicating equivalent agents."""
def select_cover(candidates, capabilities, policy):
    candidates = tuple(candidates)
    if policy == "all":
        return candidates
    remaining = {cap.strip().casefold() for cap in capabilities}
    selected = []
    while remaining:
        best = max((agent for agent in candidates if agent not in selected),
                   key=lambda agent: len(remaining & {cap.strip().casefold() for cap in agent.capabilities}),
                   default=None)
        if best is None:
            break
        covered = remaining & {cap.strip().casefold() for cap in best.capabilities}
        if not covered:
            break
        selected.append(best)
        remaining -= covered
    return () if remaining else tuple(selected)


COLLABORATION_REASONS = frozenset({
    "specialist_expertise", "authorized_tools", "dependencies", "independent_verification", "multiple_disciplines",
})
DIRECT_REASONS = frozenset({"simple_request", "team_information", "clarification", "capability_missing"})


def hierarchy_policy(task):
    if task.execution_mode.value == "deep" and task.metadata.get("allow_deep_direct_review") is not True:
        return "deep_policy"
    if task.metadata.get("require_team_execution") is True:
        return "team_policy"
    return None


def execution_route(task, proposed, reason, hierarchy, usable):
    """Resolve planner intent against the requested policy and actual hierarchy."""
    policy = hierarchy_policy(task)
    if policy:
        return ("delegate", "hierarchy_required", policy) if hierarchy else ("unavailable", "hierarchy_missing", policy)
    if task.execution_mode.value == "fast" and routine_request(task.objective) and not proposed and usable:
        return "direct", "simple_request", "planner"
    if task.execution_mode.value == "fast" and hierarchy and not proposed and collaboration_benefit(task):
        return "delegate", "independent_verification", "validated_override"
    if proposed and hierarchy:
        return "delegate", reason if reason in COLLABORATION_REASONS else "planner_delegation", "planner"
    if not proposed and reason in COLLABORATION_REASONS and hierarchy:
        return "delegate", reason, "validated_override"
    if not proposed and usable:
        return "direct", reason if reason in DIRECT_REASONS else (
            "capability_missing" if reason in COLLABORATION_REASONS else "direct_suitable"
        ), "planner"
    if hierarchy:
        return "delegate", "invalid_direct_output", "validated_override"
    return "unavailable", "capability_missing" if proposed else "invalid_direct_output", "validated_override"


def routine_request(objective):
    return objective.strip().casefold().rstrip("!.?！。") in {
        "hi", "hello", "hey", "good morning", "good evening", "สวัสดี", "สวัสดีครับ", "สวัสดีค่ะ", "หวัดดี",
    }


def collaboration_benefit(task):
    """Look for independent checks on concrete, multi-part work."""
    from re import search
    text = task.objective.casefold()
    team = task.metadata.get("registered_team", [])
    catalog = " ".join(" ".join(agent.get("capabilities", ())) for manager in team
                       for agent in [manager, *manager.get("specialists", ())]).casefold()
    verification = search(r"\b(cross.check|verify|validate|check|audit|compare|calculate|reconcile)\w*\b|ตรวจสอบ|ตรวจทาน|เปรียบเทียบ|คำนวณ", text)
    domains = [
        r"financ|budget|payback|accounting|cost|การเงิน|งบประมาณ|ต้นทุน|คืนทุน",
        r"market|competit|customer|marketing|การตลาด|ตลาด|ลูกค้า",
        r"risk|scenario|assumption|ความเสี่ยง|สมมติฐาน",
        r"implement|schedule|roadmap|action.plan|operation|แผน|ดำเนินการ",
        r"qualit|test|verification|ตรวจสอบ|ทดสอบ",
    ]
    matched = sum(bool(search(pattern, text) and search(pattern, catalog)) for pattern in domains)
    return bool(verification and matched >= 2)
