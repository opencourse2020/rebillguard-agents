"""Provider contract. The application owns deadlines, authority and final validation."""

import asyncio
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from billiard.exceptions import SoftTimeLimitExceeded
from pydantic import ValidationError

from .accounting import Usage
from .limits import ExecutionContext, Fault, Limits, bounded_json
from .registry import Envelope, Schema, TransientFailure, classify
from .roles import EXECUTIVE, PROSPECT, QUALITY, Plan, Role, supported_references
from .routing import Route
from .tools import invoke


@dataclass(frozen=True)
class AgentExecutionRequest:
    role: Role
    data: Schema
    route: Route
    tools: frozenset[str]
    output_schema: type[Schema]
    limits: Limits
    correlation_id: UUID
    # Only application-validated child findings cross this boundary.
    findings: dict[str, dict] = field(default_factory=dict)

    invocation: UUID | None = None
    parent: UUID | None = None

    def model_input(self, task_id):
        return {
            "task_id": str(task_id),
            "fixture": self.data.model_dump(mode="json"),
            "findings": self.findings,
            "phase": "plan" if self.output_schema is Plan else "review",
        }


@dataclass
class AgentExecutionResult:
    output: Schema | None
    provider: str
    model: str | None
    status: str
    usage: Usage
    error_code: str = ""


class AgentProvider(Protocol):
    async def execute(
        self, request: AgentExecutionRequest, context: ExecutionContext
    ) -> AgentExecutionResult: ...


@dataclass
class Observations:
    usage: Usage
    model: str | None = None


class BoundedProvider(ABC):
    name: str

    @abstractmethod
    async def generate(self, request, ctx, observed): ...

    async def execute(self, request, context):
        start = time.monotonic()
        meter = context.allowances[-1]
        turns, tools = meter.turns, meter.tools
        observed = Observations(
            Usage.zero(), "fake-local" if self.name == "fake" else None
        )
        output, status, code = None, "failed", ""
        try:
            if (
                request.role.key != context.path[-1]
                or request.correlation_id != context.correlation_id
                or request.tools != context.tools
                or not request.tools <= request.role.tools
                or request.limits != context.limits
            ):
                raise Fault("definition_denied")
            bounded_json(
                request.model_input(context.task_id),
                context.limits.input_bytes,
                "input_limit",
            )
            async with asyncio.timeout(context.seconds_left()):
                raw = await self.generate(request, context, observed)
            context.seconds_left()
            bounded_json(raw, context.limits.output_bytes, "output_limit")
            output = request.output_schema.model_validate(raw)
            if isinstance(output, Envelope):
                if output.task_id != context.task_id or not supported_references(
                    output, context.evidence
                ):
                    raise Fault("invalid_output")
                status = output.status
                code = {"blocked": "policy_blocked", "failed": "provider_failure"}.get(
                    status, ""
                )
            else:
                status = "ok"
        except Fault as exc:
            code = exc.code
        except TransientFailure:
            code = "transient"
        except ValidationError:
            code = "invalid_output"
        except (TimeoutError, SoftTimeLimitExceeded):
            code = "timeout"
        except Exception:
            code = "handler_failure"
        if code:
            status = code
            output = (
                None if code not in ("provider_failure", "policy_blocked") else output
            )
        usage = observed.usage.model_copy(
            update={
                "turns": meter.turns - turns,
                "tools": meter.tools - tools,
                "duration_ms": round((time.monotonic() - start) * 1000),
            }
        )
        return AgentExecutionResult(
            output, self.name, observed.model, status, usage, code
        )


class FakeProvider(BoundedProvider):
    name = "fake"

    async def generate(self, request, ctx, observed):
        ctx.spend("turns")
        data = request.data
        if request.output_schema is Plan:
            return Plan(children=list(request.role.delegates))
        if request.role.key == PROSPECT:
            output = classify(ctx.task_id, data, ctx.attempt).model_dump(mode="json")
            if request.role.tools:
                score = 0
                if output["evidence_refs"]:
                    evidence = await invoke(
                        "prospect_evidence", {"reference": "fixture:ltl"}, ctx
                    )
                    if evidence.verified_ltl:
                        score = (
                            await invoke(
                                "qualification_score", {"reference": "fixture:ltl"}, ctx
                            )
                        ).score
                output["result"]["score"] = score
            return output
        present = "fixture:qa" in ctx.evidence
        envelope = {
            "task_id": ctx.task_id,
            "status": "ok" if present else "needs_evidence",
            "evidence_refs": ["fixture:qa"] if present else [],
            "uncertainties": [] if present else ["missing_evidence"],
            "proposed_actions": [],
        }
        review = request.findings.get(PROSPECT, {})
        if request.role.key == QUALITY:
            verdict = "needs_review"
            if present:
                fixture = await invoke(
                    "quality_fixture", {"reference": "fixture:qa"}, ctx
                )
                if (
                    review.get("score") == fixture.expected_score
                    and review.get("classification") == "ltl_review"
                ):
                    verdict = "verified"
            return request.output_schema(**envelope, result={"verdict": verdict})
        if request.role.key == EXECUTIVE:
            if present:
                envelope["evidence_refs"].append("fixture:ltl")
            return request.output_schema(
                **envelope, result={**review, **request.findings[QUALITY]}
            )
        raise Fault("definition_denied")
