"""Bounded mailbox contract. Network providers and fixtures share the same release boundary."""

import base64
import re
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import SMTP
from typing import Literal, Protocol

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from pydantic import AwareDatetime, Field

from apps.agents.registry import Schema
from apps.core.controls import Denied, digest
from apps.crm.models import Scope

from .models import MockProviderReceipt

TOKEN = re.compile(r"[A-Za-z0-9_:.@-]{1,160}\Z")
RFC = re.compile(r"<[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+>\Z")
PAGE_SIZE = 20
READ = "https://www.googleapis.com/auth/gmail.readonly"
SEND = "https://www.googleapis.com/auth/gmail.send"
EMAIL = "https://www.googleapis.com/auth/userinfo.email"


def address(value):
    if (
        not isinstance(value, str)
        or not value.isascii()
        or value != value.strip()
        or any(ord(c) < 33 for c in value)
    ):
        raise Denied("invalid_address")
    try:
        validate_email(value)
    except ValidationError:
        raise Denied("invalid_address") from None
    return value.lower()


def header(value, limit):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise Denied("invalid_header")
    return value


class MailItem(Schema):
    id: str = Field(min_length=1, max_length=160)
    thread: str = Field(min_length=1, max_length=160)
    rfc_id: str = Field(default="", max_length=255)
    references: list[str] = Field(default_factory=list, max_length=16)
    sender: str = Field(max_length=254)
    recipient: str = Field(max_length=254)
    subject: str = Field(max_length=200)
    summary: str = Field(default="", max_length=1000)
    content_complete: bool = True
    at: AwareDatetime
    labels: list[str] = Field(max_length=64)
    auto: bool = False
    out_of_office: bool = False
    # A trusted parsed delivery report needs a matching original outbound ID and addressee.
    dsn_status: str = Field(default="", max_length=12)
    dsn_recipient: str = Field(default="", max_length=254)
    original_id: str = Field(default="", max_length=255)
    unsubscribe_event: bool = False


@dataclass(frozen=True)
class Identity:
    address: str
    history: str = ""


@dataclass(frozen=True)
class Page:
    items: tuple[MailItem, ...]
    next_token: str
    high_water: str


@dataclass(frozen=True)
class Wire:
    sender: str
    recipient: str
    subject: str
    body: str
    rfc_id: str
    thread: str
    parent: str
    references: tuple[str, ...]
    unsubscribe: str

    @property
    def fingerprint(self):
        return digest(self.__dict__)

    def gmail(self):
        msg = EmailMessage(policy=SMTP)
        msg["From"], msg["To"] = address(self.sender), address(self.recipient)
        msg["Subject"], msg["Message-ID"] = header(self.subject, 200), self.rfc_id
        if not all(
            RFC.fullmatch(ref)
            for ref in (
                self.rfc_id,
                *self.references,
                *((self.parent,) if self.parent else ()),
            )
        ):
            raise Denied("invalid_message_id")
        if self.parent:
            msg["References"], msg["In-Reply-To"] = (
                " ".join(self.references),
                self.parent,
            )
        if self.unsubscribe:
            msg["List-Unsubscribe"] = (
                "<mailto:" + address(self.unsubscribe) + "?subject=unsubscribe>"
            )
        # Match searches against a digest of approved content without fetching message bodies.
        msg["X-RAOS-Content-Digest"] = self.fingerprint
        msg.set_content(self.body)
        return {
            "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode(),
            **({"threadId": self.thread} if self.thread else {}),
        }


@dataclass(frozen=True)
class Receipt:
    id: str
    thread: str


class ProviderError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class MailProvider(Protocol):
    mode: str

    def identity(self, capability: Literal["read", "send"]) -> Identity: ...
    def initial(self, label: str, page: str) -> Page: ...
    def changes(self, label: str, start: str, page: str) -> Page: ...
    def conversation(self, thread: str, label: str) -> tuple[MailItem, ...]: ...
    def prepare(self, wire: Wire) -> dict: ...
    def send(self, wire: Wire) -> Receipt: ...
    def reconcile(self, wire: Wire) -> Receipt | None: ...


def check_identity(box, provider, capability):
    permitted = box.read_authorized if capability == "read" else box.send_authorized
    if (
        capability not in {"read", "send"}
        or not permitted
        or not box.authorized_by.startswith("user:")
        or provider.mode != box.mode
    ):
        raise Denied("mailbox_capability_denied")
    synthetic = box.scope == Scope.SYNTHETIC
    if synthetic != (
        box.mode in {"fake", "mock_gmail"}
    ) or synthetic != box.address.endswith(".invalid"):
        raise Denied("mailbox_scope_denied")
    if not synthetic and (
        box.mode != "live_gmail"
        or box.address != settings.GMAIL_EXPECTED_MAILBOX
        or not (
            settings.GMAIL_READ_ENABLED
            if capability == "read"
            else settings.GMAIL_SEND_ENABLED
        )
    ):
        raise Denied("live_mailbox_disabled")
    actual = provider.identity(capability)
    if address(actual.address) != box.address:
        raise Denied("wrong_mailbox")
    box.identity_verified_at = timezone.now()
    box.save(update_fields=["identity_verified_at"])
    return actual


class FakeMailbox:
    mode = "fake"

    def __init__(self, box, items=(), *, identity=None, minimum=0):
        self.box = box
        if box.scope != Scope.SYNTHETIC or not box.address.endswith(".invalid"):
            raise Denied("synthetic_mailbox_required")
        self.items = list(items)
        self.account = identity or box.address
        self.minimum = minimum

    def identity(self, capability):
        return Identity(self.account, str(len(self.items) + 1))

    def _page(self, label, page, start):
        items = [x for x in self.items[start:] if label in x.labels]
        pos = int(page or 0)
        end = pos + PAGE_SIZE
        return Page(
            tuple(items[pos:end]),
            str(end) if end < len(items) else "",
            str(len(self.items) + 1),
        )

    def initial(self, label, page):
        return self._page(label, page, 0)

    def changes(self, label, start, page):
        if int(start) < self.minimum:
            raise ProviderError("cursor_expired")
        return self._page(label, page, int(start) - 1)

    def conversation(self, thread, label):
        return tuple(x for x in self.items if x.thread == thread and label in x.labels)[
            :PAGE_SIZE
        ]

    def prepare(self, wire):
        if (
            not all(
                address(x).endswith(".invalid") for x in (wire.sender, wire.recipient)
            )
            or wire.sender != self.account
        ):
            raise Denied("synthetic_address_required")
        return wire.gmail()

    def send(self, wire):
        if self.box.mode == "fake":
            from .outbound import handoff

            handoff(self.box, wire)
        self.prepare(wire)
        attempt = (
            MockProviderReceipt.objects.filter(
                mailbox=self.box, rfc_id=wire.rfc_id
            ).count()
            + 1
        )
        row = MockProviderReceipt.objects.create(
            mailbox=self.box,
            rfc_id=wire.rfc_id,
            wire_digest=wire.fingerprint,
            provider_id=digest([self.box.address, wire.rfc_id, attempt])[:32],
            provider_thread=wire.thread
            or digest(["thread", self.box.address, wire.rfc_id])[:32],
        )
        return Receipt(row.provider_id, row.provider_thread)

    def reconcile(self, wire):
        rows = list(
            MockProviderReceipt.objects.filter(
                mailbox=self.box, rfc_id=wire.rfc_id, wire_digest=wire.fingerprint
            )[:2]
        )
        return (
            Receipt(rows[0].provider_id, rows[0].provider_thread)
            if len(rows) == 1
            else None
        )


def provider_for(box):
    if box.mode == "fake":
        return FakeMailbox(box)
    from .gmail import GmailMailbox, MockGmailMailbox

    if box.mode == "mock_gmail":
        return MockGmailMailbox(box)
    if box.mode == "live_gmail":
        return GmailMailbox.live(box)
    raise Denied("unknown_mailbox_provider")
