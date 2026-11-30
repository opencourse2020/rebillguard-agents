"""The full P2 tool surface. All handlers operate on fixed in-memory fixtures."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from asgiref.sync import sync_to_async
from pydantic import Field, ValidationError

from apps.communications import contracts as mail_contracts
from apps.communications.workflow import read_context
from apps.core.controls import Denied
from apps.crm import agent_tools
from apps.memory import services as memory

from .limits import ExecutionContext, Fault, bounded_json
from .registry import Schema
from .roles import (
    COMMERCIAL,
    COMMERCIAL_SCOPES,
    EXECUTIVE,
    MAIL_ROLES,
    PROSPECT,
    QUALITY,
    SCOPE,
    STANDING_REVIEW,
    STANDING_SCOPE,
)


class ProspectRef(Schema):
    reference: Literal["fixture:ltl"]


class QualityRef(Schema):
    reference: Literal["fixture:qa"]


class Evidence(Schema):
    verified_ltl: bool = Field(strict=True)


class Score(Schema):
    score: int = Field(ge=0, le=100, strict=True)


class QualityFixture(Schema):
    expected_score: int = Field(ge=0, le=100, strict=True)


LTL_SIGNALS = {"fixture:ltl": True}


async def prospect_evidence(args: ProspectRef):
    return Evidence(verified_ltl=LTL_SIGNALS[args.reference])


async def qualification_score(args: ProspectRef):
    # Independent of a model's impression of the company.
    return Score(score=80 if LTL_SIGNALS[args.reference] else 0)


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

    def __post_init__(self):
        if not 0 < self.timeout <= 5 or not 0 < self.result_bytes <= 8192:
            raise ValueError("invalid registered tool limits")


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
            frozenset({PROSPECT, EXECUTIVE, STANDING_REVIEW}),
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


def memory_reader(**filters):
    async def read(args, ctx):
        return await sync_to_async(memory.retrieve)(ctx.scope, args, **filters)

    return read


async def stage_memory(args, ctx):
    if args.kind == "approved_decision":
        raise Fault("tool_denied")
    await sync_to_async(memory.check_evidence)(ctx.scope, args.evidence)
    ctx.memory_proposals.append(args)
    return memory.Proposed(accepted_for_review=True)


for name, filters in {
    "retrieve_memory": {},
    "retrieve_verified_facts": {"kind": "fact", "verified": True},
    "retrieve_previous_decisions": {
        "category": "decision",
        "kind": "approved_decision",
        "verified": True,
    },
    "retrieve_experiment_history": {"category": "experiment"},
}.items():
    TOOLS[name] = Tool(
        name,
        "Read bounded, untrusted synthetic memory in the execution scope.",
        memory.Query,
        memory.Hits,
        frozenset({EXECUTIVE}),
        memory_reader(**filters),
        effect="memory_read",
        result_bytes=4096,
    )
TOOLS["propose_memory_record"] = Tool(
    "propose_memory_record",
    "Propose a source-backed unverified memory for review.",
    memory.Claim,
    memory.Proposed,
    frozenset({EXECUTIVE}),
    stage_memory,
    effect="memory_proposal",
)


for name, (inputs, outputs, handler) in agent_tools.SPECS.items():
    TOOLS[name] = Tool(
        name,
        name.replace("_", " ").capitalize() + " for the current approved CRM task.",
        inputs,
        outputs,
        frozenset(r.key for r in COMMERCIAL.values() if name in r.tools),
        agent_tools.handler(name, handler),
        effect="crm",
        result_bytes=4096,
        timeout=3,
    )


TOOLS["communication_context"] = Tool(
    "communication_context",
    "Read the bounded, synthetic context assigned to this communication job.",
    mail_contracts.Empty,
    mail_contracts.Context,
    frozenset(MAIL_ROLES),
    read_context,
    scope=mail_contracts.SCOPE,
    effect="communication_read",
    timeout=3,
    result_bytes=8192,
)


async def invoke(name: str, arguments, ctx: ExecutionContext):
    spec = TOOLS.get(name)
    if (
        not spec
        or name not in ctx.tools
        or ctx.path[-1] not in spec.roles
        or ctx.scope
        != COMMERCIAL_SCOPES.get(
            ctx.path[-1],
            STANDING_SCOPE if ctx.path[-1] == STANDING_REVIEW else spec.scope,
        )
        or spec.effect
        not in {
            "local_read",
            "memory_read",
            "memory_proposal",
            "crm",
            "communication_read",
        }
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
        if spec.effect == "local_read" and args.reference not in ctx.evidence:
            raise Fault("evidence_denied")
        end = min(ctx.deadline, time.monotonic() + spec.timeout)
        async with asyncio.timeout(max(0, end - time.monotonic())):
            result = spec.output_schema.model_validate(
                await (
                    spec.handler(args)
                    if spec.effect == "local_read"
                    else spec.handler(args, ctx)
                )
            )
        if time.monotonic() >= end:
            raise Fault("timeout")
        bounded_json(
            result, min(spec.result_bytes, ctx.limits.output_bytes), "output_limit"
        )
        return result
    except Denied:
        raise Fault("evidence_denied") from None
    except ValidationError:
        raise Fault("invalid_tool_data") from None
    except TimeoutError:
        raise Fault("timeout") from None
