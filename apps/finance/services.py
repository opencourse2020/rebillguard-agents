"""Account locks serialize commitments across every budget dimension, including UTC rollovers."""

import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from pydantic import ValidationError

from apps.agents.accounting import PriceTable, Rates, Usage
from apps.agents.eligibility import eligible
from apps.agents.roles import GOVERNED, REGISTERED, Role
from apps.core.controls import Denied, digest, event, operator
from apps.core.models import BusinessObjective
from apps.crm.models import Scope
from apps.governance import services as policy
from apps.governance.models import ActionProposal, PolicyVersion
from apps.orchestration.models import AgentRun, AgentTask, State

from . import mandates
from .models import (
    BudgetAccount,
    InputBound,
    LedgerEntry,
    ProviderRequest,
    StandingDecision,
    StandingMandate,
    TokenCountEvidence,
)

HELD = ("reserved", "dispatched", "received", "observed", "uncertain")
FINAL = ("estimated", "billed")
ZERO = Decimal(0)
MILLION = Decimal(1000000)
MODELS = {
    "routine": "gpt-6-luna",
    "default": "gpt-6.2-sol",
    "escalation": "gpt-6.2-astra",
}
EXAMPLES = dict(
    capital="100", monthly="40", daily="2", routine_task="0.10", advanced_task="0.50"
)


def usd(value):
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise Denied("invalid_amount")
    n = Decimal(value)
    if not n.is_finite() or n < 0 or n >= 10**12 or n.as_tuple().exponent < -10:
        raise Denied("invalid_amount")
    return n


@transaction.atomic
def confirm_objective(
    user, objective, *, remaining, revenue, expenses, period_start, period_end
):
    actor = operator(user, "finance.authorize_capital")
    obj = BusinessObjective.objects.select_for_update().get(pk=objective.pk)
    if (
        not period_start
        or not period_end
        or period_start > period_end
        or (obj.period_start and obj.period_start != period_start)
        or (obj.period_end and obj.period_end != period_end)
    ):
        raise Denied("period_conflict")
    totals = [usd(v) for v in (remaining, revenue, expenses)]
    if any(v.as_tuple().exponent < -2 for v in totals) or totals[0] > obj.capital_cap:
        raise Denied("invalid_balance")
    obj.capital_remaining, obj.collected_revenue, obj.existing_expenses = totals
    obj.period_start, obj.period_end, obj.confirmed_by, obj.confirmed_at = (
        period_start,
        period_end,
        actor,
        timezone.now(),
    )
    obj.status = "confirmed"
    obj.version += 1
    obj.save()
    event(obj, "owner_confirmed", actor)
    return obj


def owner_balance(obj, now):
    if not (
        obj
        and obj.currency == "USD"
        and obj.confirmed_at
        and obj.confirmed_by
        and obj.capital_remaining is not None
        and obj.collected_revenue is not None
        and obj.existing_expenses is not None
        and obj.period_start
        and obj.period_end
        and obj.period_start <= now.date() <= obj.period_end
    ):
        raise Denied("missing_authority")
    return min(obj.capital_cap, obj.capital_remaining)


@transaction.atomic
def authorize(
    user,
    scope,
    synthetic,
    limits,
    *,
    expires_at,
    objective=None,
    role_caps=None,
    tier_caps=None,
):
    actor = operator(user, "finance.authorize_capital", synthetic=synthetic)
    now = timezone.now()
    if (
        expires_at <= now
        or set(limits) != set(EXAMPLES)
        or synthetic != (objective is None)
    ):
        raise Denied("missing_authority")
    caps = {k: usd(v) for k, v in limits.items()}
    if not synthetic:
        obj = BusinessObjective.objects.select_for_update().get(pk=objective.pk)
        if caps["capital"] > owner_balance(obj, now):
            raise Denied("missing_authority")

    def extras(values, names):
        if set(values or {}) - set(names):
            raise Denied("invalid_budget_dimension")
        return {k: str(usd(v)) for k, v in (values or {}).items()}

    account, _ = BudgetAccount.objects.update_or_create(
        scope=scope,
        synthetic=synthetic,
        defaults={
            **caps,
            "authorized_by": actor,
            "expires_at": expires_at,
            "active": True,
            "objective": objective,
            "role_caps": extras(role_caps, {r.key for r in REGISTERED.values()}),
            "tier_caps": extras(tier_caps, MODELS),
        },
    )
    event(account, "budget_authorized", actor, synthetic=synthetic)
    return account


@dataclass(frozen=True)
class Binding:
    task_id: UUID
    attempt: int
    root_id: UUID
    lease: UUID = field(repr=False)
    synthetic: bool = True
    standing: bool = False


@dataclass(frozen=True)
class Identity:
    invocation: UUID
    parent: UUID | None
    sequence: int
    role: str
    tier: str


@dataclass(frozen=True)
class Receipt:
    request_id: UUID
    key: str = field(repr=False)


@transaction.atomic
def certify_bound(user, scope, certificate, expires_at):
    actor = operator(user, "finance.certify_input")
    cert = policy.WireGrant.model_validate(certificate)
    if expires_at <= timezone.now():
        raise Denied("unbounded_request")
    proof = InputBound.objects.create(
        scope=scope,
        reference=cert.bound_reference,
        body_digest=cert.body_digest,
        model=cert.model,
        pricing_version=cert.pricing_version,
        max_input=cert.max_input,
        verified_by=actor,
        expires_at=expires_at,
    )
    event(proof, "input_bound_certified", actor)
    return proof


def pricing(on_date):
    try:
        table = PriceTable.model_validate(settings.RAOS_PRICING)
    except (ValidationError, ValueError):
        raise Denied("pricing_unknown") from None
    if not (
        table.verified_at
        and table.review_until
        and table.effective_from <= on_date
        and table.verified_at <= on_date <= table.review_until
        and table.usd_per_tokens == MILLION
        and table.short_context
        and 0 < table.short_context <= 16384
    ):
        raise Denied("pricing_stale")
    return table


def validate_wire(body, spec, tier):
    allowed = {
        "model",
        "input",
        "instructions",
        "tools",
        "text",
        "parallel_tool_calls",
        "reasoning",
        "max_output_tokens",
        "store",
        "stream",
        "service_tier",
        "include",
        "tool_choice",
    }
    model = MODELS.get(tier)
    out = body.get("max_output_tokens")
    if (
        set(body) - allowed
        or model is None
        or tier not in spec.aliases
        or model != body.get("model")
        or settings.MODEL_ALIASES.get(tier) != model
        or body.get("reasoning", {}).get("effort")
        != {"routine": "low", "default": "medium", "escalation": "high"}.get(tier)
        or body.get("store") is not False
        or body.get("stream", False)
        or body.get("service_tier", "default") != "default"
        or body.get("include")
        or body.get("tool_choice", "auto") != "auto"
        or type(out) is not int
        or not 0 < out <= spec.limits.output_tokens
        or any(
            t.get("type") != "function" or t.get("name") not in spec.tools
            for t in body.get("tools", [])
        )
    ):
        raise Denied("unsupported_request")
    # No file, image, audio, remote reference or hosted tool content, including follow-ups.
    inputs = body.get("input")
    if not isinstance(inputs, (str, list)):
        raise Denied("unsupported_request")
    for item in inputs if isinstance(inputs, list) else ():
        if not isinstance(item, dict) or item.get("type", "message") not in {
            "message",
            "function_call",
            "function_call_output",
        }:
            raise Denied("unsupported_request")
        content = item.get("content", item.get("output", ""))
        if not isinstance(content, str) and (
            not isinstance(content, list)
            or any(
                not isinstance(part, dict)
                or part.get("type") not in {"input_text", "output_text"}
                or not isinstance(part.get("text"), str)
                for part in content
            )
        ):
            raise Denied("unsupported_request")
    return model, out


@dataclass(frozen=True)
class Quote:
    version: str
    model: str
    rates: Rates
    max_input: int
    max_output: int
    short_context: int
    maximum: Decimal
    valid_until: datetime

    def check_expiry(self):
        if timezone.now() >= self.valid_until:
            raise Denied("dispatch_denied")


@dataclass(frozen=True)
class DispatchContext:
    task: AgentTask
    account: BudgetAccount
    current: PolicyVersion
    spec: Role
    model: str
    output: int
    table: PriceTable
    rates: Rates
    valid_until: datetime

    def quote(self, bound, expires_at):
        if bound < 1 or bound + self.output > self.table.short_context:
            raise Denied("unbounded_request")
        cost = (bound * self.rates.input + self.output * self.rates.output) / MILLION
        return Quote(
            self.table.version,
            self.model,
            self.rates,
            bound,
            self.output,
            self.table.short_context,
            cost.quantize(Decimal("0.0000000001"), rounding=ROUND_CEILING),
            min(expires_at, self.valid_until),
        )


@dataclass(frozen=True)
class Authorization:
    quote: Quote
    grant: ActionProposal | None = None
    mandate: StandingMandate | None = None
    evidence: TokenCountEvidence | None = None
    terms: mandates.Terms | None = None


def lock_context(binding, identity, body):
    now = timezone.now().astimezone(UTC)
    task = (
        AgentTask.objects.select_for_update(of=("self",))
        .select_related("agent")
        .get(pk=binding.task_id)
    )
    if settings.RAOS_PILOT and not binding.synthetic and not binding.standing:
        raise Denied("pilot_mandate_required")
    live_enabled = (
        settings.RAOS_STANDING_LIVE if binding.standing else settings.RAOS_LIVE
    )
    if (not binding.synthetic and not live_enabled) or not (
        task.state == State.RUNNING
        and task.lease_token == binding.lease
        and task.lease_until > now
        and task.attempts == binding.attempt
        and (task.deadline is None or task.deadline > now)
    ):
        raise Denied("dispatch_denied")
    root = AgentRun.objects.filter(
        pk=binding.root_id,
        task=task,
        attempt=task.attempts,
        parent=None,
        outcome="running",
    ).first()
    spec = REGISTERED.get((task.task_type, task.agent.prompt_version))
    workflow = eligible(task) if binding.standing else None
    if (
        workflow
        and workflow.scope == Scope.PUBLIC
        and (binding.synthetic or not settings.RAOS_COMMERCIAL_LIVE)
    ):
        raise Denied("commercial_dispatch_disabled")
    if (
        workflow
        and workflow.scope in {Scope.SYNTHETIC, "synthetic-communications"}
        and not binding.synthetic
    ):
        raise Denied("commercial_scope_denied")
    expected = workflow.root if workflow else GOVERNED
    if not root or spec != expected or identity.sequence < 1:
        raise Denied("invalid_binding")
    if identity.invocation == root.pk:
        if identity.parent is not None or identity.role != spec.key:
            raise Denied("invalid_binding")
    else:
        if identity.parent != root.pk or identity.role not in spec.delegates:
            raise Denied("invalid_binding")
        from apps.agents.roles import CURRENT

        if workflow:
            spec = next((r for r in workflow.delegates if r.key == identity.role), None)
            if not spec:
                raise Denied("invalid_binding")
        else:
            spec = CURRENT[identity.role]
    if binding.standing:
        from apps.agents.routing import route

        if (
            root.role != expected.key
            or root.definition_version != expected.version
            or route(spec, task.payload["complexity"]).alias != identity.tier
        ):
            raise Denied("standing_route_denied")
    policy.running()
    current = policy.active(task.scope, binding.synthetic)
    objective = None
    if not binding.synthetic:
        objective = (
            BusinessObjective.objects.select_for_update()
            .filter(key="original-target")
            .first()
        )
    allocation = {"scope": task.scope}
    if binding.standing:
        from .models import MandateTask

        allocation = {
            "pk": MandateTask.objects.filter(
                task=task, mandate__policy__scope=task.scope
            )
            .values_list("mandate__account_id", flat=True)
            .first()
        }
    account = (
        BudgetAccount.objects.select_for_update()
        .filter(
            **allocation,
            synthetic=binding.synthetic,
            active=True,
            incident=False,
            expires_at__gt=now,
        )
        .first()
    )
    if not account or not current:
        raise Denied("missing_authority")
    if not binding.synthetic and (
        not objective
        or account.objective_id != objective.pk
        or account.capital > owner_balance(objective, now)
    ):
        raise Denied("missing_authority")
    model, out = validate_wire(body, spec, identity.tier)
    # The recorded synthetic tariff has a fixed as-of date. Real authorization uses the current UTC day.
    table = pricing(date(2026, 11, 29) if binding.synthetic else now.date())
    rates = table.models.get(model)
    if (
        not rates
        or rates.cached is None
        or rates.cached > rates.input
        or not rates.input
        or not rates.output
    ):
        raise Denied("pricing_unknown")
    ends = [task.lease_until, account.expires_at]
    if task.deadline:
        ends.append(task.deadline)
    if objective:
        ends.append(
            datetime.combine(
                min(table.review_until, objective.period_end) + timedelta(days=1),
                time.min,
                UTC,
            )
        )
    return DispatchContext(
        task, account, current, spec, model, out, table, rates, min(ends)
    )


def approval_authority(context, body):
    action = policy.SIMULATE if context.account.synthetic else policy.RESPONSES
    proposals = ActionProposal.objects.select_for_update().filter(
        task=context.task,
        scope=context.task.scope,
        synthetic=context.account.synthetic,
        action=action,
        state="approved",
        policy=context.current,
    )
    body_hash = digest(body)
    if not context.account.synthetic:
        proposals = proposals.filter(payload__body_digest=body_hash)
    grant = proposals.order_by("created_at").first()
    if not grant:
        raise Denied("approval_denied")
    policy.approved(grant, context.current)
    bound = context.table.short_context - context.output
    expires_at = grant.expires_at
    if not context.account.synthetic:
        cert = policy.WireGrant.model_validate(grant.payload)
        if (
            cert.model != context.model
            or cert.pricing_version != context.table.version
            or cert.max_usd > Decimal("0.25")
        ):
            raise Denied("unbounded_request")
        proof = (
            InputBound.objects.filter(
                scope=context.task.scope,
                reference=cert.bound_reference,
                body_digest=body_hash,
                model=context.model,
                pricing_version=context.table.version,
                max_input=cert.max_input,
                expires_at__gt=timezone.now(),
            )
            .exclude(verified_by=grant.reviewed_by)
            .first()
        )
        if not proof:
            raise Denied("unbounded_request")
        bound = proof.max_input
        expires_at = min(expires_at, proof.expires_at)
    return Authorization(context.quote(bound, expires_at), grant=grant)


def gates(binding, identity, body, evidence_id):
    ctx = lock_context(binding, identity, body)
    if not binding.standing:
        if evidence_id:
            raise Denied("wrong_authority_mode")
        return ctx, approval_authority(ctx, body)
    from .counting import verify_evidence

    mandate, terms = mandates.authorized(ctx, identity, body)
    proof = verify_evidence(ctx, binding, identity, body, mandate, evidence_id)
    bound = proof.input_tokens + proof.margin
    if bound > terms.max_input:
        raise Denied("mandate_input_limit")
    quote = ctx.quote(bound, min(mandate.expires_at, proof.expires_at))
    return ctx, Authorization(quote, mandate=mandate, evidence=proof, terms=terms)


def committed(rows, start=None):
    # Open holds count in every new window. Settled costs enter the UTC settlement window.
    amounts = rows.aggregate(
        held=Sum("reserved", filter=Q(state__in=HELD)),
        spent=Sum(
            "cost",
            filter=Q(state__in=FINAL) & (Q(settled_at__gte=start) if start else Q()),
        ),
    )
    return (amounts["held"] or ZERO) + (amounts["spent"] or ZERO)


def available(context, authority, identity, *, exclude=None):
    task, account = context.task, context.account
    amount = authority.quote.maximum
    now = timezone.now().astimezone(UTC)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = account.requests.exclude(pk=exclude)
    checks = [
        (rows, account.capital, None),
        (rows, account.daily, day),
        (rows, account.monthly, day.replace(day=1)),
        (
            rows.filter(task=task),
            account.advanced_task
            if task.payload.get("complexity") == "complex"
            else account.routine_task,
            None,
        ),
    ]
    if authority.mandate:
        terms = authority.terms
        # One lineage per account. Replacing the mandate cannot erase earlier holds or reset a task.
        standing = rows.filter(standing_decision__isnull=False)
        per_task = standing.filter(task=task)
        if per_task.count() >= terms.requests_per_task:
            raise Denied("request_limit")
        task_cap = (
            terms.advanced_task
            if task.payload.get("complexity") == "complex"
            else terms.routine_task
        )
        checks.extend(
            [
                (standing, terms.aggregate, None),
                (standing, terms.monthly, day.replace(day=1)),
                (standing, terms.daily, day),
                (
                    per_task,
                    min(task_cap, usd(context.current.rules["max_action_usd"])),
                    None,
                ),
            ]
        )
    else:
        grant = authority.grant
        checks.append(
            (
                rows.filter(proposal=grant),
                min(
                    usd(grant.payload["max_usd"]),
                    usd(context.current.rules["max_action_usd"]),
                ),
                None,
            )
        )
        if not account.synthetic:
            smoke = rows.filter(proposal__isnull=False)
            if smoke.exclude(task=task).exclude(state="released").exists():
                raise Denied("one_time_smoke")
            checks.append((smoke, Decimal("0.25"), None))
    for key, value, limits in (
        ("role", identity.role, account.role_caps),
        ("tier", identity.tier, account.tier_caps),
    ):
        if value in limits:
            checks.append((rows.filter(**{key: value}), usd(limits[value]), None))
    if any(committed(q, start) + amount > ceiling for q, ceiling, start in checks):
        raise Denied("budget_exceeded")
    if (
        identity.tier == "escalation"
        and rows.filter(task=task, tier="escalation").exclude(state="released").exists()
    ):
        raise Denied("premium_limit")


def audit_standing_denial(binding, wire, code):
    from .models import MandateTask

    assignment = (
        MandateTask.objects.select_related("task", "mandate")
        .filter(task_id=binding.task_id)
        .first()
    )
    if assignment:
        event(
            assignment.task,
            "standing_request_denied",
            wire_digest=digest(wire),
            mandate=str(assignment.mandate_id),
            version=assignment.mandate.version,
            code=code,
        )


def entry(r, kind, amount, actor="service:gateway", reference=""):
    LedgerEntry.objects.create(
        request=r, kind=kind, amount=amount, actor=actor, reference=reference
    )
    event(r, "request_" + kind, actor)


@transaction.atomic
def reserve(binding, identity, body, *, evidence_id=None):
    context, auth = gates(binding, identity, body, evidence_id)
    task, account, quote = context.task, context.account, auth.quote
    if account.requests.filter(
        task=task,
        attempt=binding.attempt,
        invocation=identity.invocation,
        sequence=identity.sequence,
    ).exists():
        raise Denied("duplicate_request")
    available(context, auth, identity)
    quote.check_expiry()
    key = secrets.token_urlsafe(32)
    decision = None
    if auth.mandate:
        decision = StandingDecision.objects.create(
            mandate=auth.mandate,
            evidence=auth.evidence,
            wire_digest=digest(body),
            mandate_digest=auth.mandate.content_digest,
            maximum=quote.maximum,
        )
        event(decision, "standing_request_authorized", correlation=task.correlation_id)
    r = ProviderRequest.objects.create(
        account=account,
        root_id=binding.root_id,
        task=task,
        attempt=binding.attempt,
        invocation=identity.invocation,
        parent_invocation=identity.parent,
        sequence=identity.sequence,
        correlation_id=task.correlation_id,
        proposal=auth.grant,
        standing_decision=decision,
        role=identity.role,
        tier=identity.tier,
        model=quote.model,
        provider="openai_mock" if binding.synthetic else "openai",
        pricing_version=quote.version,
        rates=quote.rates.model_dump(mode="json"),
        body_digest=digest(body),
        receipt_key_hash=digest(key),
        short_context=quote.short_context,
        max_input=quote.max_input,
        max_output=quote.max_output,
        reserved=quote.maximum,
    )
    entry(r, "reserved", quote.maximum)
    return Receipt(r.pk, key)


def authenticated(receipt):
    r = ProviderRequest.objects.select_for_update().get(pk=receipt.request_id)
    if not secrets.compare_digest(r.receipt_key_hash, digest(receipt.key)):
        raise Denied("receipt_denied")
    return r


@transaction.atomic
def mark_dispatch(binding, identity, body, receipt, *, evidence_id=None):
    context, auth = gates(binding, identity, body, evidence_id)
    task, account, quote = context.task, context.account, auth.quote
    r = authenticated(receipt)
    if (
        r.state != "reserved"
        or (
            r.task_id,
            r.account_id,
            r.proposal_id,
            r.body_digest,
            r.pricing_version,
            r.invocation,
            r.sequence,
            r.parent_invocation,
            r.role,
            r.tier,
            r.root_id,
            r.attempt,
            r.reserved,
        )
        != (
            task.pk,
            account.pk,
            auth.grant.pk if auth.grant else None,
            digest(body),
            quote.version,
            identity.invocation,
            identity.sequence,
            identity.parent,
            identity.role,
            identity.tier,
            binding.root_id,
            binding.attempt,
            quote.maximum,
        )
        or (
            auth.mandate
            and (
                not r.standing_decision_id
                or r.standing_decision.mandate_id != auth.mandate.pk
                or r.standing_decision.evidence_id != auth.evidence.pk
                or r.standing_decision.wire_digest != r.body_digest
            )
        )
        or r.max_input != quote.max_input
        or r.max_output != quote.max_output
        or r.rates != quote.rates.model_dump(mode="json")
    ):
        raise Denied("dispatch_denied")
    available(context, auth, identity, exclude=r.pk)
    quote.check_expiry()
    if not binding.synthetic and auth.grant:
        policy.consumed(auth.grant, "service:gateway", "provider_dispatch")
    r.state, r.dispatched_at = "dispatched", timezone.now()
    r.save(update_fields=["state", "dispatched_at"])
    entry(r, "dispatched", r.reserved)


def transition(r, state, fields=()):
    r.state = state
    r.save(update_fields=["state", *fields])


@transaction.atomic
def receive(receipt, response_id, reported_model=None):
    r = authenticated(receipt)
    if not isinstance(response_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{1,128}", response_id
    ):
        raise Denied("response_denied")
    if r.provider_response_id == response_id and r.received_at:
        return
    if r.state not in {"dispatched", "uncertain"} or r.provider_response_id:
        raise Denied("response_denied")
    r.received_at, r.provider_response_id = timezone.now(), response_id
    transition(r, "received", ["received_at", "provider_response_id"])
    entry(r, "received", ZERO)
    if settings.RAOS_PILOT and reported_model in tuple(MODELS.values()):
        event(
            r,
            "pilot_response_model",
            correlation=r.correlation_id,
            model=reported_model,
        )


@transaction.atomic
def observe(receipt, response_id, model, raw, service_tier="default"):
    account, r = lock_account_request(receipt.request_id)
    if not secrets.compare_digest(r.receipt_key_hash, digest(receipt.key)):
        raise Denied("receipt_denied")
    if not response_id or response_id != r.provider_response_id or model != r.model:
        raise Denied("response_denied")
    usage = Usage.from_response(raw)
    if None in (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens):
        raise Denied("usage_missing")
    values = usage.model_dump()
    if r.usage == values and r.observed_at:
        return r.state in {"observed", *FINAL}
    if r.state not in {"received", "uncertain"} or r.observed_at:
        raise Denied("response_denied")
    r.usage, r.observed_at = values, timezone.now()
    details = raw.get("input_tokens_details") or {}
    unsupported = (
        service_tier not in (None, "default")
        or usage.input_tokens + usage.output_tokens > r.short_context
        or any(
            details.get(key, 0)
            for key in (
                "cache_write_tokens",
                "cache_creation_input_tokens",
                "audio_tokens",
            )
        )
    )
    if unsupported:
        transition(r, "uncertain", ["usage", "observed_at"])
        entry(r, "tariff_unknown", r.reserved)
        account.incident = True
        account.save(update_fields=["incident"])
        return False
    transition(r, "observed", ["usage", "observed_at"])
    entry(r, "observed", ZERO)
    return True


def lock_account_request(pk):
    account_id = ProviderRequest.objects.values_list("account_id", flat=True).get(pk=pk)
    account = BudgetAccount.objects.select_for_update().get(pk=account_id)
    return account, ProviderRequest.objects.select_for_update().get(pk=pk)


def overrun(account, r):
    if r.cost > r.reserved:
        account.incident = True
        account.save(update_fields=["incident"])
        event(r, "budget_overrun")


@transaction.atomic
def settle(pk):
    # Only authenticated observe() can produce this state and its persisted usage.
    account, r = lock_account_request(pk)
    if r.state in FINAL:
        return r.cost
    if r.state != "observed":
        raise Denied("usage_missing")
    u = Usage.model_validate(r.usage)
    rates = Rates.model_validate(r.rates)
    r.cost = (
        (u.input_tokens - u.cached_input_tokens) * rates.input
        + u.cached_input_tokens * rates.cached
        + u.output_tokens * rates.output
    ) / MILLION
    r.settled_at = timezone.now()
    transition(r, "estimated", ["cost", "settled_at"])
    entry(r, "estimated", r.cost)
    if r.standing_decision_id and (
        u.input_tokens > r.max_input or u.output_tokens > r.max_output
    ):
        account.incident = True
        account.save(update_fields=["incident"])
        entry(r, "bound_violation", r.cost)
    overrun(account, r)
    return r.cost


@transaction.atomic
def interrupted(pk):
    _, r = lock_account_request(pk)
    if r.state == "reserved":
        transition(r, "released")
        entry(r, "released", r.reserved)
    elif r.state in {"dispatched", "received"}:
        transition(r, "uncertain")
        # A late response can arrive between sweeps.
        if not r.entries.filter(kind="uncertain").exists():
            entry(r, "uncertain", r.reserved)
    return r.state


@transaction.atomic
def reconcile(user, pk, amount, reference):
    account, r = lock_account_request(pk)
    actor = operator(user, "finance.reconcile_charge", synthetic=account.synthetic)
    cost = usd(amount)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", reference):
        raise Denied("billing_reference_required")
    if (
        r.state == "billed"
        and r.cost == cost
        and r.entries.filter(kind="billed", reference=reference).exists()
    ):
        return r
    if r.state not in {"uncertain", "estimated"}:
        raise Denied("reconciliation_denied")
    r.cost, r.settled_at = cost, r.settled_at or timezone.now()
    transition(r, "billed", ["cost", "settled_at"])
    entry(r, "billed", r.cost, actor, reference)
    overrun(account, r)
    return r


@transaction.atomic
def review_incident(user, account, reference):
    account = BudgetAccount.objects.select_for_update().get(pk=account.pk)
    actor = operator(user, "finance.authorize_capital", synthetic=account.synthetic)
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", reference)
        or account.requests.exclude(state__in=["billed", "released"])
        .filter(
            Q(cost__gt=F("reserved"))
            | Q(entries__kind__in=["tariff_unknown", "bound_violation"])
        )
        .exists()
    ):
        raise Denied("incident_unresolved")
    account.incident = False
    account.save(update_fields=["incident"])
    event(account, "incident_reviewed", actor, reference=reference)
