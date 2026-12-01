"""Durable count admission and exact-body evidence. Only supported zero-fee tariffs can dispatch."""

import re
import secrets
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.agents.eligibility import eligible
from apps.core.controls import Denied, digest, event

from . import mandates, services
from .models import CountAttempt, TokenCountEvidence

MOCK_METHOD = "openai-count-v1.mock-lexical-v1"
LIVE_METHOD = "openai-responses-input-tokens-v1"
COUNT_FIELDS = frozenset(
    {
        "model",
        "instructions",
        "input",
        "text",
        "tools",
        "tool_choice",
        "reasoning",
        "parallel_tool_calls",
    }
)
CONTROL_VALUES = {
    "store": False,
    "stream": False,
    "service_tier": "default",
    "include": [],
}


@dataclass(frozen=True)
class CountTariff:
    version: str
    usd_per_count: Decimal
    verified_on: date
    review_until: date
    source: str = ""
    applicability: tuple[str, ...] = ()


COUNT_ENDPOINT_TERMS = ("responses_input_tokens", "standard_text", "no_inference_quota")
REVIEWED_COUNT_TARIFF = CountTariff(
    "openai-count-free-2026-11-29-v1",
    Decimal(0),
    date(2026, 11, 29),
    date(2026, 12, 29),
    "https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens",
    COUNT_ENDPOINT_TERMS,
)

# An explicit deployment selector is required. Test doubles can exercise the inactive path.
LIVE_COUNT_TARIFF: CountTariff | None = None
MOCK_COUNT_TARIFF = CountTariff(
    "simulation-free-v1", Decimal(0), date(2026, 11, 29), date.max
)


def tariff(synthetic):
    t = MOCK_COUNT_TARIFF if synthetic else LIVE_COUNT_TARIFF
    if (
        not synthetic
        and not t
        and settings.RAOS_COUNT_TARIFF_REVISION == REVIEWED_COUNT_TARIFF.version
    ):
        t = REVIEWED_COUNT_TARIFF
        if t.applicability != COUNT_ENDPOINT_TERMS or not t.source:
            raise Denied("count_fee_unverified")
    today = timezone.now().date() if not synthetic else date(2026, 11, 29)
    if not t or not t.verified_on <= today <= t.review_until or t.usd_per_count != 0:
        raise Denied("count_fee_unverified")
    return t


def safety_margin(tokens):
    return max(16, (tokens + 9) // 10)


def projection(body):
    """Forward every token-affecting field untouched, rejecting unmapped semantics."""
    if set(body) - COUNT_FIELDS - set(CONTROL_VALUES) - {"max_output_tokens"}:
        raise Denied("count_mapping_denied")
    if any(
        k in body and (type(body[k]) is not type(v) or body[k] != v)
        for k, v in CONTROL_VALUES.items()
    ):
        raise Denied("count_mapping_denied")
    if (
        body.get("store") is not False
        or body.get("parallel_tool_calls", False) is not False
        or type(body.get("max_output_tokens")) is not int
    ):
        raise Denied("count_mapping_denied")
    if not isinstance(body.get("reasoning"), dict) or set(body["reasoning"]) != {
        "effort"
    }:
        raise Denied("count_mapping_denied")
    inputs = body.get("input")
    if not isinstance(inputs, (str, list)):
        raise Denied("count_mapping_denied")
    for item in inputs if isinstance(inputs, list) else ():
        if not isinstance(item, dict):
            raise Denied("count_mapping_denied")
        kind = item.get("type", "message")
        if kind == "message":
            if (
                set(item) - {"type", "id", "role", "content", "status"}
                or "content" not in item
            ):
                raise Denied("count_mapping_denied")
            content = item["content"]
            if not isinstance(content, str) and (
                not isinstance(content, list)
                or any(
                    not isinstance(p, dict)
                    or set(p) - {"type", "text", "annotations"}
                    or p.get("type") not in {"input_text", "output_text"}
                    or not isinstance(p.get("text"), str)
                    or p.get("annotations")
                    for p in content
                )
            ):
                raise Denied("count_mapping_denied")
        elif kind == "function_call":
            if set(item) - {
                "type",
                "id",
                "call_id",
                "name",
                "arguments",
                "status",
            } or not isinstance(item.get("arguments"), str):
                raise Denied("count_mapping_denied")
        elif kind == "function_call_output":
            if set(item) - {
                "type",
                "id",
                "call_id",
                "output",
                "status",
            } or not isinstance(item.get("output"), str):
                raise Denied("count_mapping_denied")
        else:
            raise Denied("count_mapping_denied")
    return {k: v for k, v in body.items() if k in COUNT_FIELDS}


@dataclass(frozen=True)
class CountTicket:
    id: UUID
    key: str = field(repr=False)


@transaction.atomic
def begin(binding, identity, wire, serialized, *, preflight=False):
    if not binding.standing:
        raise Denied("wrong_authority_mode")
    mapped = projection(wire)
    if digest(mapped) != digest(serialized):
        raise Denied("count_mapping_denied")
    ctx = services.lock_context(binding, identity, wire)
    mandate, terms = mandates.authorized(ctx, identity, wire)
    fee = tariff(binding.synthetic)
    attempts = CountAttempt.objects.filter(mandate__account=ctx.account)
    now = timezone.now()
    if attempts.filter(
        task=ctx.task,
        attempt=binding.attempt,
        invocation=identity.invocation,
        sequence=identity.sequence,
    ).exists():
        raise Denied("duplicate_count")
    task_counts = attempts.filter(task=ctx.task)
    if terms.single_smoke:
        settled_counts = ctx.account.requests.filter(
            task=ctx.task, state__in=services.FINAL
        ).values_list("standing_decision__evidence__count_id", flat=True)
        if task_counts.exclude(pk__in=settled_counts).exists():
            raise Denied("previous_request_unresolved")
    if task_counts.count() >= terms.requests_per_task:
        raise Denied("request_limit")
    if (
        attempts.filter(created_at__gt=now - timedelta(minutes=1)).count()
        >= terms.counts_per_minute
    ):
        raise Denied("count_rate_limit")
    # Counting transfers input. Include the margin even in the minimum possible inference.
    minimum = 1 + safety_margin(1)
    if terms.max_input < minimum:
        raise Denied("mandate_input_limit")
    quote = ctx.quote(minimum, mandate.expires_at)
    services.available(
        ctx, services.Authorization(quote, mandate=mandate, terms=terms), identity
    )
    quote.check_expiry()
    if preflight:
        return None
    key = secrets.token_urlsafe(32)
    count = CountAttempt.objects.create(
        mandate=mandate,
        task=ctx.task,
        root_id=binding.root_id,
        attempt=binding.attempt,
        invocation=identity.invocation,
        sequence=identity.sequence,
        role=identity.role,
        role_version=ctx.spec.version,
        classification=eligible(ctx.task).classification,
        model=ctx.model,
        wire_digest=digest(wire),
        projection_digest=digest(mapped),
        method=MOCK_METHOD if binding.synthetic else LIVE_METHOD,
        pricing_version=ctx.table.version,
        fee_version=fee.version,
        receipt_hash=digest(key),
    )
    event(count, "token_count_dispatched", correlation=ctx.task.correlation_id)
    return CountTicket(count.pk, key)


@transaction.atomic
def certify(ticket, number, reference):
    c = CountAttempt.objects.select_for_update().get(pk=ticket.id)
    if not secrets.compare_digest(digest(ticket.key), c.receipt_hash):
        raise Denied("count_receipt_denied")
    if (
        type(number) is not int
        or not 0 < number <= 16384
        or not re.fullmatch(r"[a-zA-Z0-9_-]{0,128}", reference)
    ):
        raise Denied("invalid_count_response")
    expiry = min(c.created_at + timedelta(seconds=60), c.mandate.expires_at)
    if timezone.now() >= expiry:
        raise Denied("count_expired")
    evidence, created = TokenCountEvidence.objects.get_or_create(
        count=c,
        defaults={
            "input_tokens": number,
            "margin": safety_margin(number),
            "provider_reference": reference,
            "expires_at": expiry,
        },
    )
    if evidence.input_tokens != number or evidence.provider_reference != reference:
        raise Denied("conflicting_count")
    if created:
        event(evidence, "tokens_certified", correlation=c.task.correlation_id)
    return evidence.pk


def verify_evidence(context, binding, identity, wire, mandate, evidence_id):
    fee = tariff(binding.synthetic)
    now = timezone.now()
    evidence = (
        TokenCountEvidence.objects.select_related("count")
        .filter(
            pk=evidence_id,
            expires_at__gt=now,
            created_at__lte=now,
            count__mandate=mandate,
            count__task=context.task,
            count__attempt=binding.attempt,
            count__root_id=binding.root_id,
            count__invocation=identity.invocation,
            count__sequence=identity.sequence,
            count__model=context.model,
            count__role=identity.role,
            count__role_version=context.spec.version,
            count__wire_digest=digest(wire),
            count__projection_digest=digest(projection(wire)),
            count__method=MOCK_METHOD if binding.synthetic else LIVE_METHOD,
            count__fee_version=fee.version,
            count__pricing_version=context.table.version,
        )
        .first()
    )
    if not evidence:
        raise Denied("count_evidence_denied")
    return evidence
