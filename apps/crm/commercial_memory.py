"""CRM references in the existing scoped memory journal."""

from typing import Literal
from uuid import UUID

from django.db import transaction
from pydantic import Field

from apps.agents.registry import Schema
from apps.core.controls import Denied
from apps.memory import services as memory

from .models import Assessment, Evidence, ProofState, ResearchBatch, Scope
from .services import lock, permission


class CommercialNote(Schema):
    kind: Literal[
        "fact", "qualification", "failure", "exclusion", "hypothesis", "outcome"
    ]
    reference: UUID
    text: str = Field(min_length=1, max_length=240)


@transaction.atomic
def remember(user, scope, note):
    permission(user, scope, "operate_research")
    note = CommercialNote.model_validate(note)
    lock(scope)
    verified = False
    expires = None
    if note.kind == "fact":
        proof = Evidence.objects.filter(
            pk=note.reference, prospect__scope=scope, state=ProofState.VERIFIED
        ).first()
        if not proof:
            raise Denied("verified_crm_evidence_required")
        content = {"text": f"Verified CRM evidence {proof.pk}", "outcome": proof.claim}
        kind, category, verified, expires = "fact", "knowledge", True, proof.expires_at
    elif note.kind == "qualification":
        assessment = Assessment.objects.filter(
            pk=note.reference, prospect__scope=scope
        ).first()
        if not assessment:
            raise Denied("crm_assessment_required")
        verified = assessment.verification_set.filter(verdict="verified").exists()
        kind, category = (
            ("approved_decision" if verified else "observation"),
            "decision",
        )
        content = {
            "text": f"Historical CRM qualification assessment {note.reference}",
            "outcome": "verified" if verified else "assessment_recorded",
        }
    else:
        if not ResearchBatch.objects.filter(pk=note.reference, scope=scope).exists():
            raise Denied("crm_batch_required")
        content = {"text": note.text, "outcome": f"CRM batch {note.reference}"}
        kind, category = (
            ("hypothesis" if note.kind == "hypothesis" else "observation"),
            "experiment",
        )
    source = memory.register_source(
        user,
        scope,
        f"crm:{note.kind}:{note.reference.hex}",
        content,
        expires_at=expires,
    )
    return memory.write(
        scope,
        memory.Claim(
            key=f"crm-{note.kind}-{source.pk}",
            category=category,
            kind=kind,
            content=memory.Content.model_validate(content),
            evidence=[memory.EvidenceRef(id=source.pk, digest=source.content_hash)],
        ),
        user=user,
        verify=verified,
        expires_at=expires,
        sensitivity="synthetic" if scope == Scope.SYNTHETIC else "internal",
    )
