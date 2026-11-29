"""Run the actual Agents loop through OpenAIResponsesModel and an in-memory HTTP transport."""

import json
from dataclasses import replace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.agents.limits import Limits
from apps.agents.openai_provider import OpenAIProvider
from apps.agents.roles import REVIEW
from tests.test_runtime import context, request


def response(output, usage=None):
    raw = {
        "id": "resp_demo",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": "gpt-6-luna",
        "output": output,
        "tools": [],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
    }
    if usage is not None:
        raw["usage"] = usage
    return 200, raw


def message(content):
    return {
        "type": "message",
        "id": "msg_demo",
        "status": "completed",
        "role": "assistant",
        "content": [content],
    }


def text_item(value):
    return message(
        {"type": "output_text", "text": json.dumps(value), "annotations": []}
    )


CALL = {
    "type": "function_call",
    "id": "fc_demo",
    "call_id": "call_demo",
    "name": "prospect_evidence",
    "arguments": '{"reference":"fixture:ltl"}',
    "status": "completed",
}


def output(ctx):
    return {
        "schema_version": 1,
        "task_id": str(ctx.task_id),
        "status": "ok",
        "result": {"classification": "ltl_review", "score": 80},
        "evidence_refs": ["fixture:ltl"],
        "uncertainties": [],
        "proposed_actions": [],
    }


class OpenAITests(SimpleTestCase):
    async def test_responses_function_round_trip(self):
        ctx = context()
        calls = []
        usage = {
            "input_tokens": 10,
            "output_tokens": 6,
            "total_tokens": 16,
            "input_tokens_details": {"cached_tokens": 2},
            "output_tokens_details": {"reasoning_tokens": 3},
        }

        async def respond(body):
            calls.append(body)
            return response(
                [CALL] if len(calls) == 1 else [text_item(output(ctx))], usage
            )

        with patch(
            "socket.socket.connect", side_effect=AssertionError("network access")
        ):
            result = await OpenAIProvider(respond).execute(request(ctx), ctx)
        self.assertEqual(result.status, "ok", result)
        self.assertEqual(result.output.result.score, 80)
        self.assertEqual(result.model, "gpt-6-luna")
        self.assertEqual(result.provider, "openai_mock")
        self.assertEqual(
            (result.usage.turns, result.usage.requests, result.usage.tools), (2, 2, 1)
        )
        self.assertEqual(
            (
                result.usage.input_tokens,
                result.usage.cached_input_tokens,
                result.usage.output_tokens,
                result.usage.reasoning_tokens,
            ),
            (20, 4, 12, 6),
        )
        first, second = calls
        self.assertEqual(first["instructions"], REVIEW.prompt.instructions)
        self.assertEqual(first["model"], "gpt-6-luna")
        self.assertEqual(first["reasoning"]["effort"], "low")
        self.assertEqual(first["max_output_tokens"], ctx.limits.output_tokens)
        self.assertIs(first["store"], False)
        self.assertEqual(first["text"]["format"]["type"], "json_schema")
        self.assertEqual({t["name"] for t in first["tools"]}, REVIEW.tools)
        self.assertNotIn("lease_token", json.dumps(calls))
        self.assertFalse({"previous_response_id", "conversation"} & second.keys())
        result_item = next(
            i for i in second["input"] if i.get("type") == "function_call_output"
        )
        self.assertEqual(result_item["call_id"], "call_demo")
        self.assertEqual(json.loads(result_item["output"]), {"verified_ltl": True})

    async def test_absent_usage(self):
        ctx = context()

        async def respond(body):
            return response([text_item(output(ctx))])

        res = await OpenAIProvider(respond).execute(request(ctx), ctx)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.usage.requests, 1)
        self.assertIsNone(res.usage.input_tokens)
        self.assertIsNone(res.usage.cached_input_tokens)

    async def test_safe_error_classification(self):
        refusal = message({"type": "refusal", "refusal": "private-marker"})
        for reply, code in (
            (response([refusal]), "refusal"),
            (response([text_item({"wrong": True})]), "invalid_output"),
            ((429, {"error": {"message": "private-marker"}}), "transient"),
            ((400, {"error": {"message": "private-marker"}}), "provider_failure"),
        ):

            async def respond(body):
                return reply

            ctx = context()
            with self.subTest(code=code):
                res = await OpenAIProvider(respond).execute(request(ctx), ctx)
                self.assertEqual(res.error_code, code)
                self.assertIsNone(res.output)
                self.assertEqual(res.usage.requests, 1)
                self.assertNotIn("private-marker", repr(res))

    async def test_sdk_turn_limit(self):
        ctx = context(limits=Limits(turns=1))

        async def respond(body):
            return response([CALL])

        res = await OpenAIProvider(respond).execute(request(ctx), ctx)
        self.assertEqual(res.error_code, "turn_limit")
        self.assertEqual(res.usage.requests, 1)

    async def test_sdk_tool_cannot_expand_evidence(self):
        ctx = replace(context(), evidence=frozenset())

        async def respond(body):
            return response([CALL])

        res = await OpenAIProvider(respond).execute(request(ctx), ctx)
        self.assertEqual(res.error_code, "evidence_denied")
        self.assertEqual(res.usage.requests, 1)

    async def test_provider_model_substitution_stops(self):
        ctx = context()

        async def respond(body):
            status, raw = response([text_item(output(ctx))])
            raw["model"] = "gpt-6.2-astra"
            return status, raw

        result = await OpenAIProvider(respond).execute(request(ctx), ctx)
        self.assertEqual(
            (result.error_code, result.model, result.usage.requests),
            ("unexpected_model", "gpt-6.2-astra", 1),
        )
