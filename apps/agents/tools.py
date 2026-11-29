"""The full P2 tool surface. All handlers operate on fixed in-memory fixtures."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, ValidationError

from .limits import ExecutionContext, Fault, bounded_json
from .registry import Schema
from .roles import EXECUTIVE, PROSPECT, QUALITY, SCOPE


class ProspectRef(Schema):
    reference: Literal["fixture:ltl"]


class QualityRef(Schema):
    reference: Literal["fixture:qa"]


class Evidence(Schema):
    verified_ltl: bool


class Score(Schema):
    score: int = Field(ge=0, le=100, strict=True)


class QualityFixture(Schema):
    expected_score: int = Field(ge=0, le=100, strict=True)


async def prospect_evidence(args):
    return Evidence(verified_ltl=True)


async def qualification_score(args):
    # Independent of a model's impression of the company.
    evidence = await prospect_evidence(args)
    return Score(score=80 if evidence.verified_ltl else 0)


async def quality_fixture(args):
    return QualityFixture(expected_score=80)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: type[Schema]
    output_schema: type[Schema]
    roles: frozenset[str]
    handler: Callable[[Schema], Awaitable[Schema]]
    scope: str = SCOPE
    version: str = "v1"
    effect: str = "local_read"
    timeout: float = 1.0
    result_bytes: int = 256


TOOLS = {
    spec.name: spec
    for spec in (
        Tool(
            "prospect_evidence",
            "Read the verified LTL signal from the synthetic fixture.",
            ProspectRef,
            Evidence,
            frozenset({PROSPECT, EXECUTIVE}),
            prospect_evidence,
        ),
        Tool(
            "qualification_score",
            "Calculate the fixed LTL fixture score.",
            ProspectRef,
            Score,
            frozenset({PROSPECT, EXECUTIVE}),
            qualification_score,
        ),
        Tool(
            "quality_fixture",
            "Read the independently labeled synthetic quality fixture.",
            QualityRef,
            QualityFixture,
            frozenset({QUALITY, EXECUTIVE}),
            quality_fixture,
        ),
    )
}


async def invoke(name: str, arguments, ctx: ExecutionContext):
    spec = TOOLS.get(name)
    if (
        not spec
        or name not in ctx.tools
        or ctx.path[-1] not in spec.roles
        or ctx.scope != spec.scope
        or spec.effect != "local_read"
    ):
        raise Fault("tool_denied")
    ctx.spend("tools")
    try:
        if isinstance(arguments, str):
            if len(arguments.encode()) > ctx.limits.input_bytes:
                raise Fault("input_limit")
            args = spec.input_schema.model_validate_json(arguments)
        else:
            bounded_json(arguments, ctx.limits.input_bytes, "input_limit")
            args = spec.input_schema.model_validate(arguments)
        if args.reference not in ctx.evidence:
            raise Fault("evidence_denied")
        async with asyncio.timeout(min(spec.timeout, ctx.seconds_left())):
            result = spec.output_schema.model_validate(await spec.handler(args))
        ctx.seconds_left()
        bounded_json(
            result, min(spec.result_bytes, ctx.limits.output_bytes), "output_limit"
        )
        return result
    except ValidationError:
        raise Fault("invalid_tool_data") from None
    except TimeoutError:
        raise Fault("timeout") from None
