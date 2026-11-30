"""Gmail v1 static discovery. The mock uses the same generated requests as the live adapter."""

import base64
import json
import os
import stat
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from urllib.parse import parse_qs, unquote, urlsplit

import httplib2
import requests
from django.conf import settings
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from apps.core.controls import Denied
from apps.crm.models import Scope

from .providers import (
    EMAIL,
    PAGE_SIZE,
    READ,
    RFC,
    SEND,
    TOKEN,
    FakeMailbox,
    Identity,
    MailItem,
    Page,
    ProviderError,
    Receipt,
    address,
)

HEADERS = [
    "From",
    "To",
    "Cc",
    "Bcc",
    "Subject",
    "Message-ID",
    "References",
    "In-Reply-To",
    "Auto-Submitted",
    "Content-Type",
    "Content-Disposition",
    "X-Failed-Recipients",
    "X-RAOS-Content-Digest",
]
META = (
    "id,threadId,labelIds,internalDate,sizeEstimate,payload(mimeType,filename,headers)"
)
ALLOWED_HOSTS = {"gmail.googleapis.com", "www.googleapis.com"}


def scopes(cap):
    if cap == "read":
        return {READ}
    if cap == "send":
        return {SEND, "openid", EMAIL}
    raise Denied("oauth_capability_denied")


def load_grant(cap):
    """Owner mounts independent grants. File contents and library errors never enter RAOS records."""
    required = scopes(cap)
    try:
        fd = os.open(
            "/run/secrets/raos-gmail-" + cap + ".json",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
        )
        with os.fdopen(fd) as stream:
            st = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid not in {0, os.geteuid()}
                or stat.S_IMODE(st.st_mode) & 0o077
                or st.st_size > 16384
            ):
                raise Denied("oauth_secret_denied")
            payload = json.load(stream)
        if (
            set(payload["scopes"]) != required
            or payload["client_id"] != settings.GMAIL_OAUTH_CLIENT_ID
            or not settings.GMAIL_OAUTH_CLIENT_ID
            or payload.get("token_uri") != "https://oauth2.googleapis.com/token"
            or payload.get("universe_domain", "googleapis.com") != "googleapis.com"
        ):
            raise Denied("oauth_scope_denied")
        return Credentials.from_authorized_user_info(
            {
                k: payload[k]
                for k in ("client_id", "client_secret", "refresh_token", "token_uri")
            },
            scopes=sorted(required),
        )
    except Denied:
        raise
    except Exception:
        raise Denied("oauth_secret_unavailable") from None


class HTTPS:
    """Fixed Gmail origin, no redirects, transport retries or automatic send replays."""

    def __init__(self, session, token):
        self.session, self.token = session, token

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        url = urlsplit(uri)
        if (
            url.scheme != "https"
            or url.netloc not in ALLOWED_HOSTS
            or not url.path.startswith("/gmail/v1/users/")
        ):
            raise Denied("gmail_origin_denied")
        response = self.session.request(
            method,
            uri,
            data=body,
            headers={**(headers or {}), "Authorization": "Bearer " + self.token},
            timeout=(3, 8),
            allow_redirects=False,
        )
        return httplib2.Response(
            {**response.headers, "status": str(response.status_code)}
        ), response.content


def client(http):
    return build(
        "gmail", "v1", http=http, static_discovery=True, cache_discovery=False
    ).users()


def execute(request, *, history=False, missing=False):
    try:
        return request.execute(num_retries=0)
    except HttpError as exc:
        status = exc.resp.status
        if status == 404 and missing:
            return {}
        code = {
            401: "credentials_revoked",
            403: "authorization_or_quota",
            429: "rate_limited",
        }.get(status, "provider_unavailable")
        if status == 403 and any(
            isinstance(e, dict)
            and e.get("reason")
            in {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"}
            for e in exc.error_details or []
        ):
            code = "rate_limited"
        if history and status == 404:
            code = "cursor_expired"
        raise ProviderError(code) from None
    except (Denied, ProviderError):
        raise
    except Exception:
        raise ProviderError("provider_unavailable") from None


def metadata(row):
    payload = row.get("payload", {})
    headers = {}
    for h in payload.get("headers", []):
        key = h["name"].lower()
        if key in headers and key in {"from", "to", "cc", "bcc", "message-id"}:
            return None
        headers[key] = h["value"]
    parties = getaddresses([headers.get("from", ""), headers.get("to", "")])
    if len(parties) != 2 or headers.get("cc") or headers.get("bcc"):
        return None
    try:
        sender, recipient = [address(x[1]) for x in parties]
        return MailItem(
            id=row["id"],
            thread=row["threadId"],
            rfc_id=headers.get("message-id", ""),
            content_complete=False,
            references=[
                i for i in headers.get("references", "").split() if RFC.fullmatch(i)
            ][-15:],
            sender=sender,
            recipient=recipient,
            subject=headers.get("subject", "")[:200],
            at=datetime.fromtimestamp(int(row["internalDate"]) / 1000, UTC),
            labels=row.get("labelIds", []),
            auto=headers.get("auto-submitted", "no").lower() != "no",
            original_id=headers.get("in-reply-to", "")
            if RFC.fullmatch(headers.get("in-reply-to", ""))
            else "",
            dsn_recipient=headers.get("x-failed-recipients", "")
            if "delivery-status" in headers.get("content-type", "").lower()
            else "",
        )
    except (KeyError, ValueError, OverflowError, OSError):
        return None


class GmailMailbox:
    mode = "live_gmail"

    def __init__(self, box):
        self.box, self.clients = box, {}

    @classmethod
    def live(cls, box):
        if (
            box.scope != Scope.PUBLIC
            or box.address != settings.GMAIL_EXPECTED_MAILBOX
            or not box.authorized_by.startswith("user:")
            or not (settings.GMAIL_READ_ENABLED or settings.GMAIL_SEND_ENABLED)
        ):
            raise Denied("live_mailbox_disabled")
        return cls(box)

    def _connect(self, cap):
        if (
            self.box.scope != Scope.PUBLIC
            or self.box.address != settings.GMAIL_EXPECTED_MAILBOX
            or not (
                self.box.authorized_by.startswith("user:")
                and (
                    settings.GMAIL_READ_ENABLED and self.box.read_authorized
                    if cap == "read"
                    else settings.GMAIL_SEND_ENABLED and self.box.send_authorized
                )
            )
        ):
            raise Denied("mailbox_capability_denied")
        creds = load_grant(cap)
        try:
            session = requests.Session()
            session.trust_env = False
            creds.refresh(Request(session=session))
            if set(creds.granted_scopes or ()) != scopes(cap):
                raise Denied("oauth_scope_denied")
            api = client(HTTPS(session, creds.token))
            if cap == "read":
                profile = execute(api.getProfile(userId="me"))
                identity = Identity(profile["emailAddress"], str(profile["historyId"]))
            else:
                # gmail.send cannot call getProfile. Verify the account for this very access token.
                response = session.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": "Bearer " + creds.token},
                    timeout=5,
                    allow_redirects=False,
                )
                response.raise_for_status()
                info = response.json()
                if info.get("verified_email") is not True:
                    raise Denied("unverified_oauth_identity")
                identity = Identity(info["email"])
        except (Denied, ProviderError):
            raise
        except Exception:
            raise ProviderError("credential_or_provider_error") from None
        if address(identity.address) != self.box.address:
            raise Denied("wrong_mailbox")
        self.clients[cap] = api
        return identity

    def identity(self, capability):
        return self._connect(capability)

    def api(self, cap):
        if cap not in self.clients:
            self.identity(cap)
        return self.clients[cap]

    def _item(self, ident, label):
        if not TOKEN.fullmatch(ident):
            raise ProviderError("invalid_provider_id")
        messages = self.api("read").messages()
        row = execute(
            messages.get(
                userId="me",
                id=ident,
                format="metadata",
                metadataHeaders=HEADERS,
                fields=META,
            ),
            missing=True,
        )
        if label not in row.get("labelIds", []):
            return None
        item = metadata(row)
        if not item:
            return None
        people = {item.sender, item.recipient} - {self.box.address}
        if (
            len(people) != 1
            or self.box.address not in (item.sender, item.recipient)
            or not self.box.participants.filter(
                prospect__scope=self.box.scope, address__in=people
            ).exists()
        ):
            # A correlated delivery report is validated against a known Sent record during ingestion.
            if not (
                item.dsn_recipient
                and item.original_id
                and item.recipient == self.box.address
                and item.sender.split("@")[0] in {"postmaster", "mailer-daemon"}
                and self.box.participants.filter(
                    address=item.dsn_recipient, prospect__scope=self.box.scope
                ).exists()
            ):
                return None
            # Read only RFC 3464 per-recipient headers, never attachment bodies.
            report = execute(
                messages.get(
                    userId="me",
                    id=ident,
                    format="full",
                    fields="labelIds,payload(parts(mimeType,filename,parts(headers)))",
                ),
                missing=True,
            )
            if label not in report.get("labelIds", []):
                return None
            for part in report.get("payload", {}).get("parts", []):
                if part.get("mimeType") not in {
                    "message/delivery-status",
                    "message/global-delivery-status",
                } or part.get("filename"):
                    continue
                for block in part.get("parts", []):
                    values = {
                        h["name"].lower(): h["value"] for h in block.get("headers", [])
                    }
                    if (
                        values.get("final-recipient", "").split(";")[-1].strip().lower()
                        == item.dsn_recipient
                    ):
                        return item.model_copy(
                            update={"dsn_status": values.get("status", "")[:12]}
                        )
            return item
        part = row["payload"]
        disposition = [
            h["value"].lower()
            for h in part.get("headers", [])
            if h["name"].lower() == "content-disposition"
        ]
        if (
            item.recipient == self.box.address
            and 0 < int(row.get("sizeEstimate", 0)) <= 8192
            and part.get("mimeType") == "text/plain"
            and not part.get("filename")
            and not any("attachment" in v for v in disposition)
        ):
            # No parts, attachment IDs, raw MIME, unrelated bodies or attachments are requested.
            limited = execute(
                messages.get(
                    userId="me",
                    id=ident,
                    format="full",
                    fields="labelIds,payload(mimeType,filename,body(size,data))",
                ),
                missing=True,
            )
            plain = limited.get("payload", {})
            body = plain.get("body", {})
            if (
                label in limited.get("labelIds", [])
                and plain.get("mimeType") == "text/plain"
                and not plain.get("filename")
                and 0 < int(body.get("size", 0)) <= 4096
            ):
                data = base64.urlsafe_b64decode(body.get("data", "") + "===")
                text = data.decode("utf-8", errors="replace").strip()
                item = item.model_copy(
                    update={
                        "summary": text[:1000],
                        "content_complete": len(text) <= 1000
                        and len(data) == body["size"],
                    }
                )
        return item

    def _items(self, ids, label):
        return tuple(
            item for ident in dict.fromkeys(ids) if (item := self._item(ident, label))
        )

    def initial(self, label, page):
        data = execute(
            self.api("read")
            .messages()
            .list(
                userId="me",
                labelIds=[label],
                maxResults=PAGE_SIZE,
                pageToken=page or None,
                fields="messages/id,nextPageToken",
            )
        )
        return Page(
            self._items([m["id"] for m in data.get("messages", [])], label),
            data.get("nextPageToken", ""),
            "",
        )

    def changes(self, label, start, page):
        data = execute(
            self.api("read")
            .history()
            .list(
                userId="me",
                startHistoryId=start,
                labelId=label,
                pageToken=page or None,
                maxResults=PAGE_SIZE,
                historyTypes=["messageAdded", "labelAdded"],
                fields="history(messagesAdded/message/id,labelsAdded/message/id),nextPageToken,historyId",
            ),
            history=True,
        )
        ids = [
            entry["message"]["id"]
            for h in data.get("history", [])
            for kind in ("messagesAdded", "labelsAdded")
            for entry in h.get(kind, [])
        ]
        # Process a bounded History page completely or leave its checkpoint untouched.
        if len(set(ids)) > 200:
            raise ProviderError("history_page_limit")
        return Page(
            self._items(ids, label),
            data.get("nextPageToken", ""),
            str(data["historyId"]),
        )

    def conversation(self, thread, label):
        if (
            label != self.box.label
            or not self.box.communicationthread_set.filter(
                provider_id=thread, contact__in=self.box.participants.all()
            ).exists()
        ):
            raise Denied("thread_not_authorized")
        row = execute(
            self.api("read")
            .threads()
            .get(userId="me", id=thread, format="metadata", fields="messages/id")
        )
        return self._items(
            [m["id"] for m in row.get("messages", [])][-PAGE_SIZE:], label
        )

    def prepare(self, wire):
        if (
            wire.sender != self.box.address
            or not self.box.participants.filter(
                address=wire.recipient, prospect__scope=self.box.scope
            ).exists()
        ):
            raise Denied("unauthorized_participant")
        return wire.gmail()

    def send(self, wire):
        from .outbound import handoff

        handoff(self.box, wire)
        try:
            row = (
                self.api("send")
                .messages()
                .send(userId="me", body=self.prepare(wire), fields="id,threadId")
                .execute(num_retries=0)
            )
        except HttpError as exc:
            # A direct invalidArgument response rejects this request before acceptance.
            if exc.resp.status == 400 and any(
                isinstance(i, dict) and i.get("reason") == "invalidArgument"
                for i in exc.error_details or []
            ):
                raise ProviderError("definitive_provider_rejection") from None
            raise ProviderError("provider_handoff_unresolved") from None
        except Exception:
            raise ProviderError("provider_handoff_unresolved") from None
        return Receipt(row["id"], row["threadId"])

    def reconcile(self, wire):
        messages = self.api("read").messages()
        found = execute(
            messages.list(
                userId="me",
                labelIds=["SENT"],
                q="rfc822msgid:" + wire.rfc_id[1:-1],
                maxResults=2,
                fields="messages/id,nextPageToken",
            )
        )
        if len(found.get("messages", [])) != 1 or found.get("nextPageToken"):
            return None
        row = execute(
            messages.get(
                userId="me",
                id=found["messages"][0]["id"],
                format="metadata",
                metadataHeaders=HEADERS,
                fields=META,
            ),
            missing=True,
        )
        h = {
            i["name"].lower(): i["value"]
            for i in row.get("payload", {}).get("headers", [])
        }
        item = metadata(row)
        if (
            item
            and "SENT" in item.labels
            and (item.rfc_id, item.sender, item.recipient, item.subject)
            == (wire.rfc_id, wire.sender, wire.recipient, wire.subject)
            and (not wire.thread or wire.thread == item.thread)
            and h.get("x-raos-content-digest") == wire.fingerprint
        ):
            return Receipt(item.id, item.thread)
        return None


class MockGmailMailbox(GmailMailbox):
    """Official discovery serializer backed only by the injected in-process mailbox."""

    mode = "mock_gmail"

    def __init__(self, box, items=(), *, identity=None, minimum=0):
        super().__init__(box)
        self.fixture = FakeMailbox(box, items, identity=identity, minimum=minimum)
        self.sent_wires = {}
        self.calls = []
        self.http = self

    def _connect(self, cap):
        self.clients[cap] = client(self)
        profile = (
            execute(self.clients[cap].getProfile(userId="me"))
            if cap == "read"
            else {"emailAddress": self.fixture.account}
        )
        return Identity(profile["emailAddress"], str(profile.get("historyId", "")))

    def send(self, wire):
        self.sent_wires[wire.rfc_id] = wire
        return super().send(wire)

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        from .models import MockProviderReceipt

        query = parse_qs(urlsplit(uri).query)
        path = unquote(urlsplit(uri).path).split("/users/me/")[-1]
        self.calls.append((method, path))

        def args(k, default=""):
            return query.get(k, [default])[0]

        box = self.box
        code, data = 200, {}
        if path == "profile":
            ident = self.fixture.identity("read")
            data = {"emailAddress": ident.address, "historyId": ident.history}
        elif path == "messages/send" and method == "POST":
            msg = BytesParser(policy=policy.default).parsebytes(
                base64.urlsafe_b64decode(json.loads(body)["raw"])
            )
            receipt = self.fixture.send(self.sent_wires[str(msg["Message-ID"])])
            data = {"id": receipt.id, "threadId": receipt.thread}
        elif path == "messages" and args("labelIds") == "SENT":
            data = {
                "messages": [
                    {"id": i}
                    for i in MockProviderReceipt.objects.filter(
                        mailbox=box,
                        rfc_id="<" + args("q").removeprefix("rfc822msgid:") + ">",
                    ).values_list("provider_id", flat=True)[:2]
                ]
            }
        elif path == "messages":
            page = self.fixture.initial(args("labelIds"), args("pageToken"))
            data = {
                "messages": [{"id": i.id} for i in page.items],
                "nextPageToken": page.next_token,
            }
        elif path == "history":
            try:
                page = self.fixture.changes(
                    box.label, args("startHistoryId"), args("pageToken")
                )
                data = {
                    "historyId": page.high_water,
                    "history": [
                        {
                            "messagesAdded": [
                                {"message": {"id": i.id}} for i in page.items
                            ]
                        }
                    ],
                    "nextPageToken": page.next_token,
                }
            except ProviderError:
                code = 404
        elif path.startswith("threads/"):
            data = {
                "messages": [
                    {"id": i.id}
                    for i in self.fixture.conversation(path.split("/")[-1], box.label)
                ]
            }
        elif path.startswith("messages/"):
            ident = path.split("/")[-1]
            item = next((m for m in self.fixture.items if m.id == ident), None)
            if item:
                h = {
                    "From": item.sender,
                    "To": item.recipient,
                    "Message-ID": item.rfc_id,
                    "Subject": item.subject,
                    "References": " ".join(item.references),
                    "Auto-Submitted": "auto-replied" if item.auto else "no",
                }
                if item.dsn_recipient:
                    h.update(
                        {
                            "X-Failed-Recipients": item.dsn_recipient,
                            "In-Reply-To": item.original_id,
                            "Content-Type": "multipart/report; report-type=delivery-status",
                        }
                    )
                data = {
                    "id": ident,
                    "sizeEstimate": len(item.summary.encode()) + 256,
                    "threadId": item.thread,
                    "internalDate": str(int(item.at.timestamp() * 1000)),
                    "labelIds": item.labels,
                    "payload": {
                        "mimeType": "text/plain",
                        "headers": [{"name": k, "value": v} for k, v in h.items()],
                        "body": {
                            "size": len(item.summary.encode()),
                            "data": base64.urlsafe_b64encode(
                                item.summary.encode()
                            ).decode(),
                        },
                    },
                }
                if item.dsn_recipient:
                    data["payload"]["parts"] = [
                        {
                            "mimeType": "message/delivery-status",
                            "parts": [
                                {
                                    "headers": [
                                        {
                                            "name": "Final-Recipient",
                                            "value": "rfc822; " + item.dsn_recipient,
                                        },
                                        {"name": "Status", "value": item.dsn_status},
                                    ]
                                }
                            ],
                        }
                    ]
            else:
                receipt = MockProviderReceipt.objects.filter(
                    mailbox=box, provider_id=ident
                ).first()
                execution = (
                    box.outboundexecution_set.filter(rfc_id=receipt.rfc_id).first()
                    if receipt
                    else None
                )
                if execution:
                    draft = execution.draft
                    h = {
                        "From": box.address,
                        "To": draft.recipient,
                        "Message-ID": receipt.rfc_id,
                        "Subject": draft.subject,
                        "X-RAOS-Content-Digest": receipt.wire_digest,
                    }
                    data = {
                        "id": ident,
                        "threadId": receipt.provider_thread,
                        "internalDate": str(int(receipt.created_at.timestamp() * 1000)),
                        "labelIds": ["SENT"],
                        "payload": {
                            "headers": [{"name": k, "value": v} for k, v in h.items()]
                        },
                    }
                else:
                    code = 404
        else:
            raise Denied("mock_operation_denied")
        return httplib2.Response(
            {"status": str(code), "content-type": "application/json"}
        ), json.dumps(data).encode()
