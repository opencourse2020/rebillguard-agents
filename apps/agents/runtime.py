"""Sequential application-managed delegation. No ORM, broker, SDK handoffs or credentials."""

import time
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from pydantic import ValidationError

from .accounting import Usage
from .limits import Allowance, ExecutionContext, Fault
from .providers import AgentExecutionRequest, AgentProvider, FakeProvider
from .registry import Envelope
from .roles import EXECUTIVE, PROSPECT, QUALITY, Plan, Role, evidence_for, scope_for
from .routing import Route, route


@dataclass
class Invocation:
    id: UUID
    parent: UUID | None
    role: Role
    route: Route | None = None
    provider: str = "fake"
    model: str | None = None
    usage: Usage = field(default_factory=Usage.zero)
    status: str = "running"
    error_code: str = ""
    output: Envelope | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    memory_proposals: list = field(default_factory=list)


class Runtime:
    def __init__(
        self, definitions: dict[str, Role], provider: AgentProvider | None = None
    ):
        self.definitions = definitions
        self.provider = provider or FakeProvider()

    async def execute(
        self,
        role,
        payload,
        *,
        task_id,
        attempt,
        correlation_id,
        scope,
        deadline,
        root_id,
    ):
        records = []
        root = Invocation(root_id, None, role)
        records.append(root)
        try:
            if (
                scope != scope_for(role)
                or self.definitions.get(role.key) != role
                or not role.enabled
            ):
                raise Fault("definition_denied")
            data = role.input_schema.model_validate(payload)
            ctx = ExecutionContext(
                task_id,
                correlation_id,
                attempt,
                scope,
                evidence_for(data),
                role.tools,
                (role.key,),
                min(deadline, time.monotonic() + role.limits.seconds),
                (Allowance(role.limits),),
            )
            await self._run(root, data, ctx, {}, records)
            root.memory_proposals.extend(ctx.memory_proposals)
        except (Fault, ValidationError) as exc:
            root.status = root.error_code = (
                exc.code if isinstance(exc, Fault) else "invalid_input"
            )
        finally:
            root.finished_at = time.time()
        return records

    async def _call(self, record, schema, data, ctx, findings):
        request = AgentExecutionRequest(
            record.role,
            data,
            record.route,
            ctx.tools,
            schema,
            ctx.limits,
            ctx.correlation_id,
            dict(findings),
            record.id,
            record.parent,
        )
        result = await self.provider.execute(request, ctx)
        different_models = (
            record.model and result.model and record.model != result.model
        )
        record.provider = result.provider
        record.model = None if different_models else result.model or record.model
        record.usage = record.usage.plus(result.usage)
        if different_models:
            raise Fault("unexpected_model")
        record.status = result.status
        if result.error_code:
            raise Fault(result.error_code)
        return result.output

    async def _run(self, record, data, ctx, findings, records):
        role = record.role
        try:
            ctx.seconds_left()
            record.route = route(
                role, getattr(data, "complexity", "routine"), limits=ctx.limits
            )
            child_refs = set()
            missing_evidence = False
            if role.delegates:
                plan = await self._call(record, Plan, data, ctx, {})
                if tuple(plan.children) != role.delegates:
                    raise Fault("delegation_denied")
                for key in plan.children:
                    child = self.definitions.get(key)
                    if child is None or not child.enabled:
                        raise Fault("definition_denied")
                    child_ctx = ctx.child(child, role.delegates)
                    child_data = child.input_schema.model_validate(data.model_dump())
                    child_record = Invocation(uuid4(), record.id, child)
                    records.append(child_record)
                    await self._run(
                        child_record, child_data, child_ctx, dict(findings), records
                    )
                    findings[key] = child_record.output.result.model_dump(mode="json")
                    child_refs.update(child_record.output.evidence_refs)
                    missing_evidence |= child_record.status == "needs_evidence"
            output = await self._call(record, role.output_schema, data, ctx, findings)
            ctx.seconds_left()
            if role.key == EXECUTIVE:
                expected = {**findings[PROSPECT], **findings[QUALITY]}
                if (
                    output.result.model_dump() != expected
                    or not set(output.evidence_refs) <= child_refs
                    or (missing_evidence and output.status == "ok")
                ):
                    raise Fault("invalid_output")
            record.output = output
        except Fault as exc:
            record.status = record.error_code = exc.code
            raise
        finally:
            record.finished_at = time.time()
