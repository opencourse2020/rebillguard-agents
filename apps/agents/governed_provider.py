"""The SDK only sees its inert in-memory endpoint. This adapter owns every wire dispatch."""

from collections import Counter

from asgiref.sync import sync_to_async
from django.conf import settings

from apps.core.controls import Denied
from apps.finance import services as finance
from apps.finance.mandates import INFERENCE as ENDPOINT

from .limits import Fault
from .openai_provider import OpenAIProvider
from .provider_transport import fixed_post, protected_key
from .token_counter import OpenAIInputCounter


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
            or (
                not self.binding.synthetic
                and not (
                    settings.RAOS_STANDING_LIVE
                    if self.binding.standing
                    else settings.RAOS_LIVE
                )
            )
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
        wire = {"service_tier": "default", **body}
        db = sync_to_async
        try:
            evidence_id = None
            if self.binding.standing:
                evidence_id = await OpenAIInputCounter().certify(
                    self.binding, identity, wire, min(10, ctx.seconds_left())
                )
            receipt = await db(finance.reserve)(
                self.binding, identity, wire, evidence_id=evidence_id
            )
        except Denied as exc:
            if self.binding.standing:
                await db(finance.audit_standing_denial)(self.binding, wire, str(exc))
            raise Fault("policy_blocked") from None
        try:
            # Resolve a credential only after an authorized reservation. Secret failure is pre-dispatch.
            key = None if self.binding.synthetic else protected_key()
            await db(finance.mark_dispatch)(
                self.binding, identity, wire, receipt, evidence_id=evidence_id
            )
            if self.binding.synthetic:
                status, raw = await self.fixture(wire, request, ctx)
            else:
                response = await fixed_post(
                    ENDPOINT, wire, key, receipt.request_id, min(10, ctx.seconds_left())
                )
                status, raw = response.status_code, response.json()
            if status != 200:
                await db(finance.interrupted)(receipt.request_id)
                return status, raw
            response_id = raw.get("id")
            await db(finance.receive)(receipt, response_id, raw.get("model"))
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
        except Denied as exc:
            await db(finance.interrupted)(receipt.request_id)
            if self.binding.standing:
                await db(finance.audit_standing_denial)(self.binding, wire, str(exc))
            raise Fault("policy_blocked") from None
        except BaseException:
            # A killed process may never reach this block. The watchdog repeats it from durable state.
            await db(finance.interrupted)(receipt.request_id)
            raise
