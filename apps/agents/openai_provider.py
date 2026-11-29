"""Official Agents Runner and Responses API, reachable only with an in-memory responder."""

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable

import httpx2
from agents import (
    Agent,
    FunctionTool,
    MaxTurnsExceeded,
    ModelBehaviorError,
    ModelRefusalError,
    ModelSettings,
    ModelTimeoutError,
    OpenAIResponsesModel,
    RunConfig,
    Runner,
    UserError,
    set_trace_processors,
    set_tracing_disabled,
)
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
from openai.types.shared import Reasoning

from .accounting import Usage
from .limits import Fault, bounded_json
from .providers import BoundedProvider
from .tools import TOOLS, invoke

# Neither tracing nor a processor capable of exporting spans belongs in the P2 process.
set_tracing_disabled(True)
set_trace_processors([])

Responder = Callable[[dict], Awaitable[tuple[int, dict]]]


def sdk_tool(name):
    spec = TOOLS[name]

    async def run(wrapper, arguments):
        output = await invoke(name, arguments, wrapper.context)
        return output.model_dump_json()

    return FunctionTool(
        name=name,
        description=spec.description,
        params_json_schema=spec.input_schema.model_json_schema(),
        on_invoke_tool=run,
    )


class OpenAIProvider(BoundedProvider):
    name = "openai_mock"

    def __init__(self, respond: Responder):
        self.respond = respond

    async def wire_request(self, body, request, ctx):
        return await self.respond(body)

    async def generate(self, request, ctx, observed):
        if "OPENAI_CUSTOM_HEADERS" in os.environ:
            raise Fault("unsafe_configuration")
        # The SDK may wrap transport exceptions. Retain only our locally generated code.
        transport_fault = None

        async def exchange(http_request):
            nonlocal transport_fault
            try:
                if (
                    http_request.url.host != "offline.invalid"
                    or http_request.url.path != "/v1/responses"
                ):
                    raise Fault("policy_blocked")
                body = json.loads(http_request.content)
                bounded_json(
                    [body.get("instructions"), body["input"]],
                    ctx.limits.input_bytes,
                    "input_limit",
                )
                ctx.spend("turns")
                try:
                    async with asyncio.timeout(min(15, ctx.seconds_left())):
                        status, raw = await self.wire_request(body, request, ctx)
                except (Exception, asyncio.CancelledError):
                    observed.usage = observed.usage.plus(Usage(requests=1))
                    raise
                observed.usage = observed.usage.plus(
                    Usage.from_response(raw.get("usage"))
                )
                model = raw.get("model")
                if isinstance(model, str) and re.fullmatch(
                    r"[A-Za-z0-9._-]{1,80}", model
                ):
                    if observed.model and observed.model != model:
                        observed.model = None
                        raise Fault("unexpected_model")
                    observed.model = model
                    if model != request.route.model and not re.fullmatch(
                        re.escape(request.route.model) + r"-\d{4}-\d{2}-\d{2}", model
                    ):
                        raise Fault("unexpected_model")
                bounded_json(
                    raw.get("output", []), ctx.limits.output_bytes, "output_limit"
                )
                return httpx2.Response(status, json=raw)
            except (TimeoutError, Fault) as exc:
                transport_fault = exc.code if isinstance(exc, Fault) else "timeout"
                raise

        timeout = min(15, ctx.seconds_left())
        async with AsyncOpenAI(
            api_key="offline-fixture",
            admin_api_key="",
            organization="",
            project="",
            webhook_secret="",
            base_url="https://offline.invalid/v1",
            max_retries=0,
            timeout=timeout,
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(exchange), trust_env=False
            ),
        ) as client:
            agent = Agent(
                name=request.role.key,
                instructions=request.role.prompt.instructions,
                model=OpenAIResponsesModel(request.route.model, client),
                output_type=request.output_schema,
                model_settings=ModelSettings(
                    store=False,
                    max_tokens=request.limits.output_tokens,
                    reasoning=Reasoning(effort=request.route.effort)
                    if request.route.effort
                    else None,
                    parallel_tool_calls=False,
                    timeout=timeout,
                ),
                tools=[sdk_tool(name) for name in sorted(request.tools)],
            )
            try:
                turns = ctx.remaining("turns")
                if turns < 1:
                    raise Fault("turn_limit")
                result = await Runner.run(
                    agent,
                    input=bounded_json(
                        request.model_input(ctx.task_id),
                        request.limits.input_bytes,
                        "input_limit",
                    ),
                    context=ctx,
                    max_turns=turns,
                    run_config=RunConfig(
                        tracing_disabled=True, trace_include_sensitive_data=False
                    ),
                )
                return result.final_output
            except (ModelTimeoutError, APITimeoutError):
                raise Fault("timeout") from None
            except APIConnectionError:
                raise Fault(transport_fault or "transient") from None
            except APIStatusError as exc:
                raise Fault(
                    "transient"
                    if exc.status_code in (408, 429) or exc.status_code >= 500
                    else "provider_failure"
                ) from None
            except ModelRefusalError:
                raise Fault("refusal") from None
            except MaxTurnsExceeded:
                raise Fault("turn_limit") from None
            except UserError as exc:
                if isinstance(exc.__cause__, Fault):
                    raise Fault(exc.__cause__.code) from None
                raise Fault("provider_failure") from None
            except ModelBehaviorError:
                raise Fault("invalid_output") from None
