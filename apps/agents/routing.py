from dataclasses import dataclass

from django.conf import settings

from .limits import Fault

# Review the model capability catalog before adding a concrete model.
CAPABILITIES = {
    "fake-local": (None, {"structured"}),
    "gpt-6-luna": ("low", {"structured", "functions"}),
    "gpt-6.2-sol": ("medium", {"structured", "functions", "coordination"}),
    "gpt-6.2-astra": ("high", {"structured", "functions", "coordination"}),
}


@dataclass(frozen=True)
class Route:
    alias: str
    model: str
    effort: str | None
    reason: str


def route(
    role,
    complexity,
    *,
    mode="dry_run",
    requested=None,
    required=frozenset(),
    limits=None,
):
    if mode != "dry_run" or complexity not in {"routine", "standard", "complex"}:
        raise Fault("routing_denied")
    alias = role.default_alias
    reason = "role_default"
    if alias == "routine" and complexity in {"standard", "complex"}:
        alias, reason = "default", "complexity"
    alias = requested if requested is not None else alias
    if alias not in role.aliases or alias not in settings.MODEL_ALIASES:
        raise Fault("routing_denied")
    model = settings.MODEL_ALIASES[alias]
    if alias == "escalation" or model == "gpt-6.2-astra":
        raise Fault("escalation_denied")
    if model not in CAPABILITIES or (alias == "fake") != (model == "fake-local"):
        raise Fault("routing_denied")
    effort, capabilities = CAPABILITIES[model]
    if settings.MODEL_EFFORTS.get(alias) != effort:
        raise Fault("invalid_reasoning")
    needs = {"structured"} | set(required)
    if role.tools:
        needs.add("functions")
    if role.delegates:
        needs.add("coordination")
        if (limits or role.limits).turns < 2 + len(role.delegates):
            raise Fault("turn_limit")
    if not needs <= capabilities:
        raise Fault("unsupported_capability")
    return Route(alias, model, effort, reason)
