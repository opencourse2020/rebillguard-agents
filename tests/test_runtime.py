import asyncio
import hashlib
import time
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from pydantic import ValidationError

from apps.agents.accounting import Usage, estimate
from apps.agents.limits import Allowance, ExecutionContext, Fault, Limits
from apps.agents.providers import AgentExecutionRequest, FakeProvider
from apps.agents.roles import (
    CURRENT,
    EXEC,
    QA,
    REVIEW,
    SCOPE,
)
from apps.agents.routing import route
from apps.agents.runtime import Runtime
from apps.agents.tools import TOOLS, invoke


def context(role=REVIEW, limits=None):
    return ExecutionContext(
        uuid4(),
        uuid4(),
        1,
        SCOPE,
        frozenset({"fixture:ltl", "fixture:qa"}),
        role.tools,
        (role.key,),
        time.monotonic() + 30,
        (Allowance(limits or role.limits),),
    )


def request(ctx, role=REVIEW):
    return AgentExecutionRequest(
        role,
        role.input_schema(),
        route(role, "routine"),
        ctx.tools,
        role.output_schema,
        ctx.limits,
        ctx.correlation_id,
    )


async def tree(role=EXEC, **payload):
    return await Runtime({**CURRENT, role.key: role}).execute(
        role,
        payload,
        task_id=uuid4(),
        attempt=1,
        scope=SCOPE,
        correlation_id=uuid4(),
        deadline=time.monotonic() + 30,
        root_id=uuid4(),
    )


class RuntimeTests(SimpleTestCase):
    def test_routing(self):
        self.assertEqual(route(REVIEW, "routine").alias, "routine")
        self.assertEqual(route(REVIEW, "complex").reason, "complexity")
        for kwargs in (
            {"requested": "nonsense"},
            {"requested": "escalation"},
            {"required": {"image"}},
            {"mode": "live"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(Fault):
                route(REVIEW, "routine", **kwargs)
        with self.assertRaisesRegex(Fault, "escalation_denied"):
            route(EXEC, "complex", requested="escalation")
        with (
            override_settings(MODEL_EFFORTS={"routine": "unknown"}),
            self.assertRaisesRegex(Fault, "invalid_reasoning"),
        ):
            route(REVIEW, "routine")
        with (
            override_settings(
                MODEL_ALIASES={**settings.MODEL_ALIASES, "routine": "gpt-6.2-astra"}
            ),
            self.assertRaisesRegex(Fault, "escalation_denied"),
        ):
            route(REVIEW, "routine")

    def test_limits_validate_bounds(self):
        for name, value in (
            ("turns", 0),
            ("tools", -1),
            ("depth", 3),
            ("children", 4),
            ("input_bytes", 20000),
            ("output_bytes", 9000),
            ("seconds", 46),
            ("output_tokens", 10000),
            ("max_attempts", 4),
        ):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                Limits(**{name: value})

    async def test_offline_tree(self):
        with patch(
            "socket.socket.connect", side_effect=AssertionError("network access")
        ):
            records = await tree(propose_email=True)
        root, prospect, quality = records
        self.assertEqual(root.output.result.verdict, "verified")
        self.assertEqual({p.parent for p in records[1:]}, {root.id})
        self.assertEqual(sum(r.usage.turns for r in records), 4)
        self.assertEqual(sum(r.usage.tools for r in records), 3)
        for r in records:
            self.assertEqual(r.model, "fake-local")
            self.assertEqual(r.usage.requests, 0)
            self.assertEqual(
                r.role.prompt.digest,
                hashlib.sha256(r.role.prompt.instructions.encode()).hexdigest(),
            )
        self.assertEqual(prospect.output.result.score, 80)
        self.assertEqual(quality.output.result.verdict, "verified")

    async def test_missing_evidence(self):
        root, *children = await tree(evidence="synthetic missing evidence")
        self.assertEqual(root.status, "needs_evidence")
        self.assertEqual(root.output.result.verdict, "needs_review")
        self.assertEqual(sum(r.usage.tools for r in children), 0)

    async def test_shared_limits(self):
        for limits, code in (
            (Limits(turns=3), "turn_limit"),
            (Limits(tools=2), "tool_limit"),
            (Limits(children=1), "child_limit"),
            (Limits(depth=0), "depth_limit"),
            (Limits(input_bytes=10), "input_limit"),
            (Limits(output_bytes=10), "output_limit"),
        ):
            with self.subTest(code=code):
                records = await tree(replace(EXEC, limits=limits))
                self.assertEqual(records[0].error_code, code)
                self.assertLessEqual(sum(r.usage.tools for r in records), limits.tools)
                self.assertLessEqual(sum(r.usage.turns for r in records), limits.turns)

    def test_delegation_authority(self):
        root = context(EXEC)
        child = root.child(REVIEW, EXEC.delegates)
        self.assertEqual(child.scope, root.scope)
        self.assertEqual(child.evidence, root.evidence)
        self.assertLessEqual(child.deadline, root.deadline)
        with self.assertRaisesRegex(Fault, "delegation_cycle"):
            child.child(EXEC, {EXEC.key})
        with self.assertRaisesRegex(Fault, "delegation_denied"):
            child.child(QA, {QA.key})
        with self.assertRaisesRegex(Fault, "delegation_denied"):
            root.child(REVIEW, set())

    async def test_tool_authority(self):
        ctx = context()
        for name, args, who, code in [
            ("shell", {}, ctx, "tool_denied"),
            ("quality_fixture", {"reference": "fixture:qa"}, ctx, "tool_denied"),
            (
                "prospect_evidence",
                {"reference": "fixture:ltl"},
                replace(ctx, scope="other"),
                "tool_denied",
            ),
            (
                "prospect_evidence",
                {"reference": "fixture:ltl"},
                replace(ctx, evidence=frozenset()),
                "evidence_denied",
            ),
            (
                "prospect_evidence",
                {"reference": "fixture:ltl", "url": "https://invalid"},
                ctx,
                "invalid_tool_data",
            ),
        ]:
            with (
                self.subTest(name=name, code=code),
                self.assertRaisesRegex(Fault, code),
            ):
                await invoke(name, args, who)

    async def test_tool_limits(self):
        async def slow(args):
            await asyncio.sleep(10)

        async def invalid(args):
            return {"unapproved": True}

        name = "prospect_evidence"
        for attrs, code in (
            ({"handler": slow, "timeout": 0.01}, "timeout"),
            ({"handler": invalid}, "invalid_tool_data"),
            ({"result_bytes": 1}, "output_limit"),
        ):
            with (
                patch.dict(TOOLS, {name: replace(TOOLS[name], **attrs)}),
                self.assertRaisesRegex(Fault, code),
            ):
                await invoke(name, {"reference": "fixture:ltl"}, context())

    async def test_provider_timeout(self):
        ctx = replace(context(), deadline=time.monotonic() + 0.02)

        async def slow(*args):
            await asyncio.sleep(10)

        provider = FakeProvider()
        with patch.object(provider, "generate", side_effect=slow):
            result = await provider.execute(request(ctx), ctx)
        self.assertEqual(result.error_code, "timeout")
        self.assertIsNone(result.output)

    async def test_invalid_output_or_scope(self):
        ctx = context()
        provider = FakeProvider()
        req = request(ctx)
        good = (await provider.execute(req, ctx)).output.model_dump(mode="json")
        for bad in (
            {**good, "task_id": str(uuid4())},
            {**good, "extra": True},
            {**good, "evidence_refs": []},
            good,
        ):
            with patch.object(provider, "generate", return_value=bad):
                res = await provider.execute(req, replace(ctx, evidence=frozenset()))
            self.assertEqual(res.error_code, "invalid_output")
            self.assertIsNone(res.output)


class UsageTests(SimpleTestCase):
    def test_estimate(self):
        usage = Usage(
            input_tokens=1000,
            output_tokens=100,
            cached_input_tokens=0,
            reasoning_tokens=70,
        )
        self.assertEqual(
            estimate("openai_mock", "gpt-6.2-sol", usage)[:2],
            ("estimated", Decimal("0.003")),
        )
        self.assertEqual(
            estimate("fake", "fake-local", Usage())[:2], ("free", Decimal(0))
        )

    @override_settings(
        RAOS_PRICING={
            **settings.RAOS_PRICING,
            "models": {"gpt-6-luna": {"input": "0.10", "output": "0.50"}},
        }
    )
    def test_missing_is_unknown(self):
        zero = Usage.zero()
        self.assertEqual(estimate("openai_mock", "gpt-6-luna", zero)[1], 0)
        for usage in (
            Usage(),
            zero.plus(Usage(requests=1)),
            Usage(input_tokens=1, cached_input_tokens=1, output_tokens=1),
        ):
            self.assertEqual(
                estimate("openai_mock", "gpt-6-luna", usage)[:2], ("incomplete", None)
            )
        self.assertEqual(
            estimate("openai_mock", "unpriced", zero)[:2], ("unknown", None)
        )
        with self.assertRaises(ValidationError):
            Usage(output_tokens=5, reasoning_tokens=6)
