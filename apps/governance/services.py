"""The policy pointer and switch are read under lock for every execution decision."""

from datetime import UTC, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from pydantic import Field

from apps.agents.registry import Schema
from apps.core.controls import Denied, digest, event, operator

from .models import (
    ActionExecution,
    ActionProposal,
    ActivePolicy,
    PolicyVersion,
    SafetySwitch,
)
from .policy import Action

SIMULATE = "provider.simulate"
RESPONSES = "provider.responses"
RECORD = "synthetic.record"
MAIL = "communication.gmail_dispatch"
MAIL_SCOPE = "synthetic-communications"
SUPPORTED = {SIMULATE, RESPONSES, RECORD, MAIL}


class Rules(Schema):
    allow: list[
        Literal[
            "provider.simulate",
            "provider.responses",
            "synthetic.record",
            "communication.gmail_dispatch",
        ]
    ] = Field(max_length=3)
    deny: list[str] = Field(max_length=16)
    require_approval: list[str] = Field(max_length=3)
    standing: list[Literal["provider.responses", "provider.input_tokens"]] = Field(
        default_factory=list, max_length=2
    )
    max_action_usd: Decimal = Field(ge=0, le=100, decimal_places=10)


class SyntheticPayload(Schema):
    label: str = Field(pattern=r"^[a-z0-9-]{1,60}$")


class MailGrant(Schema):
    draft: UUID
    review: UUID
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Grant(Schema):
    max_usd: Decimal = Field(gt=0, le=100, decimal_places=10)


class WireGrant(Grant):
    # Independently reviewed bound for this exact serialized provider request.
    body_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    model: Literal["gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-astra"]
    pricing_version: str = Field(min_length=1, max_length=64)
    max_input: int = Field(strict=True, gt=0, le=16384)
    bound_reference: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")


def policy_hash(p):
    return digest(
        [
            p.name,
            p.scope,
            p.synthetic,
            p.version,
            p.effective_at.astimezone(UTC).isoformat(),
            p.rules,
        ]
    )


@transaction.atomic
def draft(user, scope, synthetic, version, rules, *, effective_at=None):
    actor = operator(user, "governance.activate_policy", synthetic=synthetic)
    data = Rules.model_validate(rules)
    allowed = set(data.allow)
    if MAIL in allowed and not (
        synthetic
        and scope == MAIL_SCOPE
        or not synthetic
        and scope == "private-mailbox"
    ):
        raise Denied("invalid_mail_scope")
    if allowed - set(data.require_approval) or (
        RESPONSES in allowed if synthetic else bool(allowed - {RESPONSES, MAIL})
    ):
        raise Denied("invalid_rules")
    p = PolicyVersion(
        scope=scope,
        synthetic=synthetic,
        version=version,
        effective_at=effective_at or timezone.now(),
        rules=data.model_dump(mode="json"),
        created_by=actor,
    )
    p.content_hash = policy_hash(p)
    p.save()
    event(p, "policy_drafted", actor)
    return p


@transaction.atomic
def activate(user, policy):
    p = PolicyVersion.objects.select_for_update().get(pk=policy.pk)
    actor = operator(user, "governance.activate_policy", synthetic=p.synthetic)
    if (
        p.status != "draft"
        or p.content_hash != policy_hash(p)
        or p.effective_at > timezone.now()
    ):
        raise Denied("invalid_policy")
    pointer, _ = ActivePolicy.objects.get_or_create(
        scope=p.scope, synthetic=p.synthetic, defaults={"policy": p}
    )
    pointer = ActivePolicy.objects.select_for_update().get(pk=pointer.pk)
    if pointer.policy_id != p.pk and pointer.policy.version >= p.version:
        raise Denied("obsolete_policy")
    p.status, p.activated_by = "activated", actor
    p.save()
    pointer.policy = p
    pointer.save(update_fields=["policy"])
    event(p, "policy_activated", actor)
    return p


@transaction.atomic
def switch(user, stopped):
    actor = operator(user, "governance.operate_switch")
    row = SafetySwitch.objects.select_for_update().get(key="global")
    row.stopped, row.changed_by = stopped, actor
    row.save()
    event(row, "kill_switch_changed", actor, stopped=stopped)


def running():
    if (
        not SafetySwitch.objects.select_for_update()
        .filter(key="global", stopped=False)
        .exists()
    ):
        raise Denied("kill_switch")


def active(scope, synthetic):
    pointer = (
        ActivePolicy.objects.select_for_update()
        .filter(scope=scope, synthetic=synthetic)
        .first()
    )
    if pointer:
        p = pointer.policy
        if (
            (p.scope, p.synthetic) == (scope, synthetic)
            and p.status == "activated"
            and p.effective_at <= timezone.now()
            and p.content_hash == policy_hash(p)
        ):
            return p


def permits(p, action):
    return (
        p
        and action in SUPPORTED
        and action in p.rules["allow"]
        and action in p.rules["require_approval"]
        and action not in p.rules["deny"]
    )


def fingerprint(p):
    return digest(
        [
            str(p.task_id),
            str(p.run_id),
            p.scope,
            p.synthetic,
            p.action,
            p.payload,
            str(p.policy_id),
            p.proposer,
            p.reason,
            p.evidence,
            p.expires_at.astimezone(UTC).isoformat(),
        ]
    )


@transaction.atomic
def propose(
    task,
    action,
    payload,
    *,
    key,
    proposer,
    reason,
    evidence=(),
    run=None,
    synthetic=True,
    expires_at=None,
):
    if (
        (run and run.task_id != task.pk)
        or not key
        or len(key) > 100
        or len(reason) > 80
    ):
        raise Denied("invalid_proposal")
    policy = active(task.scope, synthetic)
    if action in SUPPORTED:
        schema = {
            MAIL: MailGrant,
            RECORD: SyntheticPayload,
            SIMULATE: Grant,
            RESPONSES: WireGrant,
        }[action]
        data = schema.model_validate(payload).model_dump(mode="json")
    elif action in set(Action) and payload == {"target": task.scope}:
        data = payload
    else:
        raise Denied("action_denied")
    existing = ActionProposal.objects.filter(task=task, key=key).first()
    expiry = expires_at or (
        existing.expires_at if existing else timezone.now() + timedelta(hours=1)
    )
    p = ActionProposal(
        task=task,
        run=run,
        correlation_id=task.correlation_id,
        scope=task.scope,
        synthetic=synthetic,
        key=key,
        action=action,
        payload=data,
        policy=policy,
        proposer=proposer,
        reason=reason,
        evidence=list(evidence),
        expires_at=expiry,
        state="pending" if permits(policy, action) else "denied",
    )
    p.payload_digest = fingerprint(p)
    row, created = ActionProposal.objects.get_or_create(
        task=task,
        key=key,
        defaults={
            f.name: getattr(p, f.name)
            for f in p._meta.fields
            if f.name not in {"id", "created_at", "task", "key"}
        },
    )
    if row.payload_digest != p.payload_digest:
        raise Denied("proposal_conflict")
    if created:
        event(row, "proposal_" + row.state, proposer)
    return row


def valid(p, policy):
    return (
        p.task.scope == p.scope
        and p.policy_id
        and policy
        and p.policy_id == policy.pk
        and permits(policy, p.action)
        and p.expires_at > timezone.now()
        and p.payload_digest == fingerprint(p)
    )


def approved(p, policy):
    if not (
        valid(p, policy)
        and p.state == "approved"
        and p.approved_digest == p.payload_digest
        and p.approved_policy_id == p.policy_id
    ):
        raise Denied("approval_denied")


@transaction.atomic
def review(user, proposal, decision):
    if proposal.action == MAIL:
        from apps.crm.models import Scope
        from apps.crm.services import lock

        lock(Scope.SYNTHETIC if proposal.synthetic else Scope.PUBLIC)
    policy = active(proposal.scope, proposal.synthetic)
    p = ActionProposal.objects.select_for_update().get(pk=proposal.pk)
    actor = operator(user, "governance.review_proposal", synthetic=p.synthetic)
    if p.action == MAIL:
        operator(user, "communications.approve_outbound")
        if decision == "approve":
            from apps.communications.outbound import validate_proposal

            validate_proposal(p, actor)
    if actor == p.proposer or decision not in {"approve", "reject", "revoke"}:
        raise Denied("review_denied")
    if decision == "revoke":
        if p.state != "approved":
            raise Denied("review_denied")
        p.state = "revoked"
    else:
        if p.state != "pending" or (decision == "approve" and not valid(p, policy)):
            raise Denied("review_denied")
        p.state = "approved" if decision == "approve" else "rejected"
    p.reviewed_by, p.reviewed_at = actor, timezone.now()
    if p.state == "approved":
        p.approved_digest, p.approved_policy_id = p.payload_digest, p.policy_id
    p.save()
    if p.action == MAIL:
        from apps.communications.outbound import reflect_review

        reflect_review(p, actor)
    event(p, "proposal_" + p.state, actor)
    return p


def consumed(p, actor, code):
    ActionExecution.objects.create(
        proposal=p, correlation_id=p.correlation_id, executor=actor, outcome=code
    )
    p.state = "consumed"
    p.save(update_fields=["state"])
    event(p, "approval_consumed", actor)


@transaction.atomic
def execute_synthetic(user, proposal):
    running()
    policy = active(proposal.scope, proposal.synthetic)
    p = ActionProposal.objects.select_for_update().get(pk=proposal.pk)
    actor = operator(user, "governance.review_proposal", synthetic=p.synthetic)
    approved(p, policy)
    if p.action != RECORD or not p.synthetic:
        raise Denied("action_denied")
    consumed(p, actor, "synthetic_recorded")
