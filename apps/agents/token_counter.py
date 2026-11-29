"""Count complete provider input with the installed Responses contract, upstream of inference."""

import json
import os
import re

import httpx2
from asgiref.sync import sync_to_async
from openai import AsyncOpenAI

from apps.core.controls import Denied
from apps.finance import counting
from apps.finance.mandates import COUNT

from .provider_transport import fixed_post, protected_key


class FakeTokenCounter:
    """Tokenization defined solely for this in-process simulator."""

    def count(self, params):
        canonical = json.dumps(
            params, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return 32 + len(re.findall(r"\w+|[^\w\s]", canonical))


class OpenAIInputCounter:
    async def certify(self, binding, identity, wire, seconds):
        if "OPENAI_CUSTOM_HEADERS" in os.environ:
            raise Denied("unsafe_configuration")
        mapped = counting.projection(wire)
        ticket = None
        denied = None

        async def exchange(request):
            nonlocal ticket, denied
            if str(request.url) != COUNT or request.method != "POST" or ticket:
                raise Denied("count_endpoint_denied")
            serialized = json.loads(request.content)
            try:
                key = None
                if not binding.synthetic:
                    await sync_to_async(counting.begin)(
                        binding, identity, wire, serialized, preflight=True
                    )
                    key = protected_key()
                ticket = await sync_to_async(counting.begin)(
                    binding, identity, wire, serialized
                )
            except Denied as exc:
                denied = exc
                raise
            if binding.synthetic:
                return httpx2.Response(
                    200,
                    json={
                        "object": "response.input_tokens",
                        "input_tokens": FakeTokenCounter().count(serialized),
                    },
                    headers={"x-request-id": "mock_" + ticket.id.hex},
                )
            response = await fixed_post(COUNT, serialized, key, ticket.id, seconds)
            return httpx2.Response(
                response.status_code,
                content=response.content,
                headers={"x-request-id": response.headers.get("x-request-id", "")},
            )

        async with AsyncOpenAI(
            api_key="offline-fixture",
            admin_api_key="",
            organization="",
            project="",
            webhook_secret="",
            base_url="https://api.openai.com/v1",
            max_retries=0,
            timeout=seconds,
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(exchange),
                trust_env=False,
                follow_redirects=False,
            ),
        ) as client:
            try:
                raw = await client.responses.input_tokens.with_raw_response.count(
                    **mapped
                )
                if raw.status_code != 200:
                    raise Denied("count_response_denied")
                data = raw.http_response.json()
                if (
                    data.get("object") != "response.input_tokens"
                    or type(data.get("input_tokens")) is not int
                ):
                    raise Denied("invalid_count_response")
                reference = raw.headers.get("x-request-id", "")
            except Exception:
                raise denied or Denied("token_count_failed") from None
        return await sync_to_async(counting.certify)(
            ticket, data["input_tokens"], reference
        )
