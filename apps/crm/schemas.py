import re
import unicodedata
from datetime import date
from typing import Literal
from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from pydantic import Field, field_validator, model_validator

from apps.agents.registry import Schema


def domain_name(value):
    if not value:
        return ""
    value = value.strip().lower().removesuffix(".").removeprefix("www.")
    if not re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",
        value,
    ):
        raise ValueError("invalid_domain")
    return value


def normalized(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def mailbox(value):
    if not value:
        return ""
    value = value.strip().lower()
    try:
        validate_email(value)
        domain_name(value.rsplit("@", 1)[1])
    except DjangoValidationError:
        raise ValueError("invalid_email") from None
    return value


class Candidate(Schema):
    key: str = Field(pattern=r"^[a-zA-Z0-9._:-]{1,96}$")
    legal_name: str = Field(min_length=1, max_length=160)
    trading_name: str = Field(default="", max_length=160)
    domain: str = Field(default="", max_length=253)
    country: str = Field(default="", pattern=r"^(?:[A-Z]{2})?$")
    region: str = Field(default="", max_length=32)
    city: str = Field(default="", max_length=80)
    usdot: str = Field(default="", pattern=r"^(?:[1-9][0-9]{0,8})?$")
    docket: str = Field(default="", pattern=r"^(?:(?:MC|FF|MX)[1-9][0-9]{0,8})?$")
    authority_raw: str = Field(default="", max_length=80)
    contact_hint: str = Field(default="", max_length=254)
    authority: Literal["active", "inactive", "pending", "unknown", "not_applicable"] = (
        "unknown"
    )

    @field_validator("legal_name", "trading_name", "city", "region")
    @classmethod
    def trim(cls, value):
        if any(ord(c) < 32 for c in value):
            raise ValueError("invalid_text")
        return value.strip()

    @field_validator("domain")
    @classmethod
    def normalize_domain(cls, value):
        return domain_name(value)

    @field_validator("contact_hint")
    @classmethod
    def normalize_mail(cls, value):
        return mailbox(value)

    @model_validator(mode="after")
    def identity(self):
        if not normalized(self.legal_name):
            raise ValueError("invalid_identity")
        return self


class History(Schema):
    company: str = Field(default="", max_length=160)
    domain: str = Field(default="", max_length=253)
    address: str = Field(default="", max_length=254)
    communicated_on: date | None = None
    medium: Literal["email", "phone", "other", "unknown"] = "unknown"
    external_reference: str = Field(default="", max_length=160)
    delivery: Literal["delivered", "hard_bounce", "soft_bounce", "sent", "unknown"] = (
        "unknown"
    )
    reply: Literal["replied", "no_reply", "unknown"] = "unknown"
    opt_out: bool | None = None
    notes: str = Field(default="", max_length=240)

    @field_validator("domain")
    @classmethod
    def normalize_domain(cls, value):
        return domain_name(value)

    @field_validator("address")
    @classmethod
    def normalize_mail(cls, value):
        return mailbox(value)

    @model_validator(mode="after")
    def target(self):
        if not (normalized(self.company) or self.domain or self.address):
            raise ValueError("history_target_required")
        if (self.opt_out or self.delivery == "hard_bounce") and not (
            self.address or self.domain
        ):
            raise ValueError("suppression_target_required")
        return self


ClaimType = Literal[
    "identity",
    "country",
    "ltl",
    "brokerage",
    "size",
    "contact",
    "rebill",
    "operating",
    "research_failure",
]


class Claim(Schema):
    kind: ClaimType
    value: str | None = Field(max_length=254)
    state: Literal[
        "verified", "observed", "inferred", "unknown", "contradicted", "stale"
    ]
    excerpt: str = Field(default="", max_length=400)
    published_on: date | None = None

    @model_validator(mode="after")
    def valid_claim(self):
        values = {
            "ltl": {"explicit", "limited", "absent"},
            "brokerage": {"broker", "3pl", "related", "absent"},
            "size": {"small", "estimated_small", "large"},
            "rebill": {"explicit", "accessorial", "absent"},
            "operating": {"active", "inactive", "pending", "unknown", "not_applicable"},
        }
        if (
            self.kind in values
            and self.value is not None
            and self.value not in values[self.kind]
        ):
            raise ValueError("invalid_claim_value")
        if (
            self.kind == "country"
            and self.value is not None
            and not re.fullmatch(r"[A-Z]{2}", self.value)
        ):
            raise ValueError("invalid_country_claim")
        if self.kind == "contact":
            if not self.value or mailbox(self.value) != self.value:
                raise ValueError("invalid_contact_claim")
        if self.state == "verified" and not self.value:
            raise ValueError("verified_value_required")
        return self


class ContactCandidate(Schema):
    address: str = Field(max_length=254)
    department: str = Field(default="", max_length=80)
    evidence_id: UUID

    @field_validator("address")
    @classmethod
    def normalize_mail(cls, value):
        if not value:
            raise ValueError("missing_address")
        return mailbox(value)
