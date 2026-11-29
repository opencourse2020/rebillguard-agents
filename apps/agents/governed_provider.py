"""The SDK only sees its inert in-memory endpoint. This adapter owns every wire dispatch."""

import os
import stat
from collections import Counter
from pathlib import Path

import httpx2
from asgiref.sync import sync_to_async
from django.conf import settings

from apps.core.controls import Denied
from apps.finance import services as finance

from .limits import Fault
from .openai_provider import OpenAIProvider

ENDPOINT = "https://api.openai.com/v1/responses"
SECRET_PATH = Path("/run/secrets/raos_openai_key")


def protected_key():
    fd = os.open(SECRET_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid not in {0, os.geteuid()}
        ):
            raise Denied("unsafe_secret")
        key = f.read(1025).strip()
        if not 1 <= len(key) <= 1024 or any(c < 33 or c > 126 for c in key):
            raise Denied("unsafe_secret")
        return key.decode("ascii")


class GovernedProvider(OpenAIProvider):
    def __init__(self, binding, *, fixture=None):
        if binding.synthetic != (fixture is not None):
            raise Denied("invalid_transport")
        self.binding, self.fixture = binding, fixture
        self.sequence = Counter()
        self.name = "openai_mock" if binding.synthetic else "openai"

    async def wire_request(self, body, request, ctx):
        if (
            ctx.task_id != self.binding.task_id
            or ctx.attempt != self.binding.attempt
            or (not self.binding.synthetic and not settings.RAOS_LIVE)
        ):
            raise Fault("policy_blocked")
        self.sequence[request.invocation] += 1
        identity = finance.Identity(
            request.invocation,
            request.parent,
            self.sequence[request.invocation],
            request.role.key,
            request.route.alias,
        )
        wire = {**body, "service_tier": "default"}
        db = sync_to_async
        try:
            receipt = await db(finance.reserve)(self.binding, identity, wire)
        except Denied:
            raise Fault("policy_blocked") from None
        try:
            # Resolve a credential only after an authorized reservation. Secret failure is pre-dispatch.
            key = None if self.binding.synthetic else protected_key()
            await db(finance.mark_dispatch)(self.binding, identity, wire, receipt)
            if self.binding.synthetic:
                status, raw = await self.fixture(wire, request, ctx)
            else:
                async with httpx2.AsyncClient(
                    trust_env=False,
                    follow_redirects=False,
                    timeout=min(10, ctx.seconds_left()),
                    transport=httpx2.AsyncHTTPTransport(retries=0, trust_env=False),
                ) as client:
                    response = await client.post(
                        ENDPOINT,
                        json=wire,
                        headers={
                            "Authorization": "Bearer " + key,
                            "X-Client-Request-Id": str(receipt.request_id),
                        },
                    )
                    status = response.status_code
                    raw = response.json()
            if status != 200:
                await db(finance.interrupted)(receipt.request_id)
                return status, raw
            response_id = raw.get("id")
            await db(finance.receive)(receipt, response_id)
            priced = await db(finance.observe)(
                receipt,
                response_id,
                raw.get("model"),
                raw.get("usage"),
                raw.get("service_tier"),
            )
            if not priced:
                raise Denied("unsupported_usage")
            await db(finance.settle)(receipt.request_id)
            return status, raw
        except Denied:
            await db(finance.interrupted)(receipt.request_id)
            raise Fault("policy_blocked") from None
        except BaseException:
            # A killed process may never reach this block. The watchdog repeats it from durable state.
            await db(finance.interrupted)(receipt.request_id)
            raise
