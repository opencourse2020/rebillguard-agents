"""Offline commercial role behavior and synthetic governed Responses fixture."""

import json
from uuid import uuid4

from apps.agents.providers import FakeProvider
from apps.agents.tools import invoke


async def recommendation(request, ctx):
    phase = request.data.phase
    if phase == "market":
        context = await invoke("search_imported_candidates", {}, ctx)
        memory = await invoke("retrieve_commercial_memory", {"limit": 2}, ctx)
        result = {
            "segment": context.market,
            "hypothesis": "Published LTL broker or 3PL services may indicate review fit.",
            "suggested_queries": [
                "LTL brokerage accessorial disputes",
                "LTL freight 3PL services",
            ],
            "exclusions": ["truckload only", "inactive operating authority"],
            "opportunity": "medium" if context.count else "unknown",
            "uncertainties": [
                "Demand is unmeasured",
                "Scoped memory available"
                if memory.records
                else "No scoped memory available",
            ],
            "batch_cap": min(max(context.count, 1), context.max_candidates),
        }
    elif phase == "research":
        await invoke("get_prospect", {}, ctx)
        evidence = await invoke("get_prospect_evidence", {}, ctx)
        await invoke("find_duplicate_candidates", {}, ctx)
        request_page = await invoke("request_company_research", {}, ctx)
        known = {item.claim for item in evidence.evidence if item.state == "verified"}
        missing = [
            k
            for k in (
                "identity",
                "ltl",
                "brokerage",
                "size",
                "contact",
                "rebill",
                "operating",
            )
            if k not in known
        ]
        result = {
            "needs_research": bool(missing and request_page.admissible),
            "missing": missing,
        }
    elif phase == "qualify":
        score = await invoke("calculate_qualification_score", {}, ctx)
        result = {
            "score": score.score,
            "explanation": "Calculated by the versioned evidence policy.",
        }
    else:
        await invoke("get_prospect_evidence", {}, ctx)
        suppression = await invoke("check_suppression", {}, ctx)
        score = await invoke("calculate_qualification_score", {}, ctx)
        verdict = (
            "verified"
            if not score.blockers and suppression.admissible
            else "more_research_required"
        )
        result = {"verdict": verdict}
    return {
        "task_id": str(ctx.task_id),
        "schema_version": 1,
        "status": "ok",
        "result": result,
        "evidence_refs": request.data.evidence_refs,
        "uncertainties": [],
        "proposed_actions": [],
    }


class CommercialFakeProvider(FakeProvider):
    async def generate(self, request, ctx, observed):
        ctx.spend("turns")
        return await recommendation(request, ctx)


async def respond(body, request, ctx):
    return mock_response(body, await recommendation(request, ctx))


def mock_response(body, result):
    ident = uuid4().hex
    return 200, {
        "id": "resp_" + ident,
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "model": body["model"],
        "output": [
            {
                "type": "message",
                "id": "msg_" + ident,
                "status": "completed",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(result),
                        "annotations": [],
                    }
                ],
            }
        ],
        "tools": [],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }
