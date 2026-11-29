"""Preapproved, bounded public-page retrieval contract and inert offline transport."""

import ipaddress
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from django.conf import settings

from apps.core.controls import Denied

from .schemas import domain_name

MAX_BYTES = 65536
MAX_PAGES = 3


@dataclass(frozen=True)
class Approval:
    domain: str
    paths: frozenset[str]
    robots_allowed: frozenset[str]
    terms_permit: bool


@dataclass(frozen=True)
class Reply:
    status: int
    content_type: str
    body: bytes = b""
    location: str = ""
    peer: str = ""


class OfflineTransport:
    def __init__(self, pages, addresses):
        self.pages = pages
        self.addresses = addresses

    def resolve(self, host):
        return self.addresses.get(host, ())

    def get(self, url, *, peer, timeout, max_bytes):
        if url not in self.pages:
            raise Denied("page_unavailable")
        return self.pages[url]


class ResearchSession:
    """Every hop requires approval and DNS admission. A transport must pin the checked peer."""

    def __init__(self, approval, transport):
        if type(transport) is not OfflineTransport or settings.RAOS_RESEARCH_LIVE:
            raise Denied("live_research_disabled")
        self.approval = approval
        self.transport = transport
        self.pages = 0
        self.urls = set()

    def target(self, url):
        try:
            parsed = urlsplit(url)
            host = parsed.hostname
            path = parsed.path or "/"
            if (
                not self.approval.terms_permit
                or len(url) > 480
                or any(ord(c) < 33 or ord(c) > 126 for c in url)
                or parsed.scheme not in {"https", "http"}
                or domain_name(host) != self.approval.domain
                or parsed.netloc != host
                or parsed.query
                or parsed.fragment
                or "\\" in path
                or "%" in path
                or path not in self.approval.paths
                or path not in self.approval.robots_allowed
            ):
                raise ValueError()
            addresses = [ipaddress.ip_address(a) for a in self.transport.resolve(host)]
            if not addresses or any(
                not a.is_global
                or a.is_multicast
                or a.is_reserved
                or a.is_link_local
                or a.is_loopback
                or (a.version == 6 and (a.ipv4_mapped or a.sixtofour or a.teredo))
                for a in addresses
            ):
                raise ValueError()
        except (ValueError, TypeError):
            raise Denied("research_destination_denied") from None
        return str(addresses[0])

    def fetch(self, url):
        for _ in range(MAX_PAGES):
            peer = self.target(url)
            if self.pages >= MAX_PAGES or url in self.urls:
                raise Denied("research_page_limit")
            self.pages += 1
            self.urls.add(url)
            page = self.transport.get(url, peer=peer, timeout=3, max_bytes=MAX_BYTES)
            if page.peer != peer:
                raise Denied("research_peer_mismatch")
            if page.status in {301, 302, 303, 307, 308}:
                candidate = urljoin(url, page.location)
                if url.startswith("https:") and not candidate.startswith("https:"):
                    raise Denied("research_redirect_denied")
                url = candidate
                continue
            if (
                page.status != 200
                or len(page.body) > MAX_BYTES
                or page.content_type.split(";")[0].strip().lower()
                not in {"text/html", "text/plain"}
            ):
                raise Denied("research_response_denied")
            return url, page.body
        raise Denied("research_redirect_limit")
