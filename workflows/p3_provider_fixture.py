"""In-process synthetic Responses wire fixture used by the P3 demo."""

import json
from uuid import uuid4

from apps.agents.roles import PROSPECT, QUALITY, STANDING_REVIEW, Plan


async def respond(body, request, ctx):
    ident = uuid4().hex
    prior = (
        next(
            (
                i
                for i in reversed(body["input"])
                if isinstance(i, dict) and i.get("type") == "function_call_output"
            ),
            None,
        )
        if isinstance(body["input"], list)
        else None
    )
    plan = request.output_schema is Plan
    tool = (
        "retrieve_verified_facts"
        if plan
        else {
            PROSPECT: "qualification_score",
            STANDING_REVIEW: "qualification_score",
            QUALITY: "quality_fixture",
        }.get(request.role.key)
    )
    if tool and prior is None:
        args = (
            {"query": "rebill", "limit": 1}
            if plan
            else {
                "reference": "fixture:ltl"
                if tool == "qualification_score"
                else "fixture:qa"
            }
        )
        item = {
            "type": "function_call",
            "id": "fc_" + ident,
            "call_id": "call_" + ident,
            "name": tool,
            "arguments": json.dumps(args),
            "status": "completed",
        }
    else:
        data = json.loads(prior["output"]) if prior else {}
        envelope = {
            "task_id": str(ctx.task_id),
            "status": "ok",
            "uncertainties": [],
            "proposed_actions": [],
        }
        if plan:
            if not any(r["verified"] and r["kind"] == "fact" for r in data["records"]):
                raise ValueError("missing_verified_fixture")
            value = {"children": [PROSPECT, QUALITY]}
        elif request.role.key in (PROSPECT, STANDING_REVIEW):
            value = {
                **envelope,
                "evidence_refs": ["fixture:ltl"],
                "result": {"classification": "ltl_review", "score": data["score"]},
            }
            if request.data.propose_email:
                value["proposed_actions"] = [
                    {"action_type": "commercial_email.send", "target": ctx.scope}
                ]
        elif request.role.key == QUALITY:
            value = {
                **envelope,
                "evidence_refs": ["fixture:qa"],
                "result": {
                    "verdict": "verified"
                    if data["expected_score"] == request.findings[PROSPECT]["score"]
                    else "needs_review"
                },
            }
        else:
            value = {
                **envelope,
                "evidence_refs": ["fixture:ltl", "fixture:qa"],
                "result": {**request.findings[PROSPECT], **request.findings[QUALITY]},
            }
        item = {
            "type": "message",
            "id": "msg_" + ident,
            "status": "completed",
            "role": "assistant",
            "content": [
                {"type": "output_text", "text": json.dumps(value), "annotations": []}
            ],
        }
    return 200, {
        "id": "resp_" + ident,
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": body["model"],
        "output": [item],
        "tools": [],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
            "input_tokens_details": {"cached_tokens": 20},
            "output_tokens_details": {"reasoning_tokens": 5},
        },
    }
