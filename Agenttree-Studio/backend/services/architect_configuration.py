"""Plan new Architect requests within the explicitly selected provider boundary."""
from dataclasses import dataclass
import re

from backend.models.provider import ProviderModel
from backend.schemas.architect import ArchitectConfiguration, ArchitectModel, EffectiveArchitectConfiguration, MAX_AGENTS
from backend.services.architect_catalog import matches_model
from backend.services.architect_multistage import discover_model_context
from backend.services.errors import RunRequestError
from backend.services.runtime_policy import provider_policy, resolve

_NUMBER_WORDS = {word: number for number, word in enumerate((
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
))}
_BRIEF_LIMIT = re.compile(
    r"\b(?:maximum(?:\s+of)?|max|at most|no more than|up to)\s+(\d{1,2}|"
    + "|".join(_NUMBER_WORDS) + r")\s+(?:agents?|(?:team\s+)?members?)\b|"
    r"(?:จำนวน(?:สมาชิก)?(?:\s*Agent)?\s*)?ไม่เกิน\s*(\d{1,2})\s*(?:Agent|คน|ตัว|บทบาท)", re.I,
)

_EXACT_TEAM_SIZE = re.compile(
    r"\b(?:exactly\s+|team\s+of\s+)(\d{1,2}|" + "|".join(_NUMBER_WORDS)
    + r")\s+(?:agents?|roles?|(?:team\s+)?members?)\b|"
    r"(?:จำนวน(?:สมาชิก|\s*Agent)?\s*)(\d{1,2})\s*(?:Agent|คน|ตัว|บทบาท)\s*(?:เท่านั้น|พอดี)",
    re.I,
)


def explicit_team_size(brief: str) -> int | None:
    """Recognize unambiguous total-team counts, independently of role counts."""
    sizes = {
        int(value) if value.isdecimal() else _NUMBER_WORDS[value]
        for english, thai in _EXACT_TEAM_SIZE.findall(brief)
        for value in [(english or thai).lower()]
    }
    if len(sizes) > 1:
        raise RunRequestError("ARCHITECT_TEAM_LIMIT", "The request specifies conflicting exact team sizes.")
    return next(iter(sizes), None)


@dataclass(frozen=True)
class DesignSettings:
    requested: ArchitectConfiguration
    models: list[ArchitectModel]
    team_provider_id: str
    strategy: str
    agent_limit: int
    suggested_agents: int | None
    scope_topics: int
    architect_model_id: str

    def report(self, count, assignments):
        return EffectiveArchitectConfiguration(
            model_mode=self.requested.model_mode, count_mode=self.requested.count_mode,
            requested_strategy=self.requested.strategy, strategy=self.strategy,
            agent_limit=self.agent_limit, suggested_agents=self.suggested_agents, scope_topics=self.scope_topics,
            team_provider_id=self.team_provider_id, selected_agents=count, model_decisions=assignments,
        )


def resolve_design(db, request, architect, available, policy):
    config = request.configuration
    if config is None:
        return None
    from backend.learning.open_domain import deterministic_open_domain_analyse
    from backend.learning.requirements import analyse, facets

    requested_provider = config.team_provider_id or architect.provider_connection_id
    models = [model for model in available if model.provider_connection_id == requested_provider and model.roles]
    if not models:
        raise RunRequestError("ARCHITECT_TEAM_PROVIDER_UNAVAILABLE", "Reconnect the selected team provider or choose a provider with qualified member models.")
    valid_ids = {model.id for model in models}
    requested_ids = set(config.role_model_ids.values())
    if request.preferred_model_id:
        requested_ids.add(request.preferred_model_id)
    if config.model_mode == "manual" and not requested_ids <= valid_ids:
        raise RunRequestError("ARCHITECT_PREFERENCE_INVALID", "Choose member models qualified on the selected team provider.")
    if config.model_mode == "automatic" and requested_ids:
        raise RunRequestError("ARCHITECT_PREFERENCE_INVALID", "Use Manual member configuration to specify a model.")

    structured = deterministic_open_domain_analyse(request.requirements)
    baseline = analyse(request.requirements, max_agents=MAX_AGENTS)
    scope = {(row.domain, row.subdomain or row.title.casefold()) for row in structured.requirements
             if row.category in {"DOMAIN_KNOWLEDGE", "CAPABILITY"}}
    scope_count = max(1, len(scope), len(facets(baseline.objective, baseline.category)),
                      len([row for row in structured.requirements if row.category == "WORKFLOW"]))
    strategy = config.strategy
    if strategy == "automatic":
        strategy = "economy" if scope_count <= 2 or request.budget == "low_cost" else "balanced"
    system_policy, _, _ = resolve(db)
    limit = min(MAX_AGENTS, system_policy["team_limit"], policy["team_limit"])
    if requested_provider != architect.provider_connection_id:
        limit = min(limit, provider_policy(db, requested_provider, None)["team_limit"])
    if config.count_mode == "manual":
        limit = min(limit, request.max_agents)
    explicit_limits = []
    for english, thai in _BRIEF_LIMIT.findall(baseline.objective):
        number = (english or thai).lower()
        explicit_limits.append(int(number) if number.isdecimal() else _NUMBER_WORDS[number])
    if explicit_limits:
        limit = min(limit, *explicit_limits)
    if limit < 3:
        raise RunRequestError("ARCHITECT_TEAM_LIMIT", "The supported hierarchy uses at least three members. Increase the requested limit.")
    suggested = None
    if config.count_mode == "automatic":
        # One Root and one Manager plus independently grounded work areas.
        # Deliberately keep room for review and avoid matching the cap by default.
        suggested = min(limit, 2 + max(1, min(scope_count, 6)))
    return DesignSettings(config, models, requested_provider, strategy, limit, suggested, scope_count, architect.id)


def pick_member(db, settings, role, *, needs_tool, needs_stream, preferred, suggested, fits_context=None):
    candidates = [model for model in settings.models if matches_model(model, role, tools=needs_tool, streaming=needs_stream)
                  and (fits_context is None or fits_context(model))]
    by_id = {model.id: model for model in candidates}
    if pinned := settings.requested.role_model_ids.get(role):
        selected = by_id.get(pinned)
        return selected, "manual_role" if selected else "missing"
    if settings.requested.model_mode == "manual" and preferred in by_id:
        return by_id[preferred], "preferred"
    # Provider prices are not in the registry. A remote model must be explicitly
    # selected before it can become a new binding with an unknown price.
    candidates = [model for model in candidates if model.local_endpoint or model.id == settings.architect_model_id]
    if not candidates:
        return None, "missing"

    def score(model):
        storage = db.get(ProviderModel, model.id)
        policy = provider_policy(db, model.provider_connection_id, model.id)
        profile = discover_model_context(model_id=model.model_id, provider_type=model.provider_type,
                                         metadata_json=storage.metadata_json if storage else None, policy=policy)
        context = profile.effective_context_limit
        floor = 8192 if role == "specialist" and settings.scope_topics < 4 else 16384
        minute_ceiling = min((limits["provider_tpm"] for _, limits in policy["_traffic_layers"]
                              if limits.get("provider_tpm", 0) > 0), default=floor)
        return (context >= floor, model.qualification_status == "qualified", minute_ceiling >= floor, model.id == suggested,
                context if settings.strategy == "quality" else min(context, floor))

    return max(candidates, key=score), "qualified_fit"
