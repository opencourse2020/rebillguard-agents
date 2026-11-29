from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from apps.agents.governed_provider import GovernedProvider
from apps.agents.limits import Fault
from apps.agents.roles import SCOPE, STANDING, STANDING_SCOPE
from apps.core.controls import Denied, digest
from apps.core.models import BusinessObjective
from apps.finance import counting, mandates
from apps.finance import services as f
from apps.finance.models import CountAttempt, ProviderRequest, TokenCountEvidence
from apps.governance import services as gov
from tests.test_p31_standing import StandingCase
from workflows import p31_demo as demo
from workflows.demo_prospect_review import seed


class TransportTests(StandingCase):
    def test_shared_real_pool_c_requires_owner_and_verified_fee_before_any_io(self):
        # Ephemeral PostgreSQL test records and inert credentials. Both HTTP destinations are intercepted.
        seed()
        obj = BusinessObjective.objects.get(key="original-target")
        owner = get_user_model().objects.create_user(
            "test-owner", is_staff=True, is_superuser=True
        )
        other = get_user_model().objects.create_user(
            "test-other", is_staff=True, is_superuser=True
        )
        now = timezone.now()
        expiry = now + timedelta(days=2)
        with self.assertRaisesRegex(Denied, "missing_authority"):
            f.authorize(
                owner, SCOPE, False, f.EXAMPLES, expires_at=expiry, objective=obj
            )
        f.confirm_objective(
            owner,
            obj,
            remaining="100",
            revenue="0",
            expenses="0",
            period_start=now.date(),
            period_end=expiry.date(),
        )
        account = f.authorize(
            owner, SCOPE, False, f.EXAMPLES, expires_at=expiry, objective=obj
        )
        p = gov.activate(
            owner,
            gov.draft(
                owner,
                STANDING_SCOPE,
                False,
                1,
                {
                    "standing": list(mandates.OPERATIONS.values()),
                    "allow": [],
                    "deny": ["commercial_email.send"],
                    "require_approval": [],
                    "max_action_usd": "0.50",
                },
            ),
        )
        with self.assertRaisesRegex(Denied, "owner_required"):
            mandates.activate(
                other,
                account,
                p,
                mandates.pilot_terms(),
                effective_at=now,
                expires_at=expiry,
            )
        m = mandates.activate(
            owner,
            account,
            p,
            mandates.pilot_terms(),
            effective_at=now,
            expires_at=expiry,
        )
        self.assertEqual(m.account.scope, SCOPE)
        b = replace(demo.claimed(m, self.definition, "real-test"), synthetic=False)
        i, w = demo.sample(b)
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            demo.counted(b, i, w)
        with (
            override_settings(RAOS_LIVE=True, RAOS_STANDING_LIVE=False),
            self.assertRaisesRegex(Denied, "dispatch_denied"),
        ):
            demo.counted(b, i, w)
        with self.assertRaises(Denied):
            demo.counted(replace(b, synthetic=True), i, w)
        sku = GovernedProvider(b)
        request = SimpleNamespace(
            invocation=i.invocation,
            parent=None,
            role=STANDING,
            route=SimpleNamespace(alias="routine"),
        )
        ctx = SimpleNamespace(task_id=b.task_id, attempt=1, seconds_left=lambda: 10)
        calls = []

        async def transport(req):
            calls.append((str(req.url), req.method))
            self.assertEqual(req.method, "POST")
            self.assertTrue(req.headers["x-client-request-id"])
            self.assertEqual(req.headers["authorization"], "Bearer inert-fixture")
            self.assertNotIn("x-injected", req.headers)
            if str(req.url) == mandates.COUNT:
                self.assertEqual(
                    (await sync_to_async(CountAttempt.objects.get)()).method,
                    counting.LIVE_METHOD,
                )
                return httpx2.Response(
                    200,
                    json={"object": "response.input_tokens", "input_tokens": 64},
                    headers={"x-request-id": "mocked_count_receipt"},
                )
            self.assertEqual(
                (await sync_to_async(ProviderRequest.objects.get)()).state, "dispatched"
            )
            return httpx2.Response(
                200,
                json={
                    "id": "resp_mocked_live",
                    "model": w["model"],
                    "usage": {
                        "input_tokens": 63,
                        "input_tokens_details": {"cached_tokens": 4},
                        "output_tokens": 4,
                    },
                },
            )

        # The reviewed zero tariff below is a test double. The delivered live catalog is empty.
        verified = counting.CountTariff(
            "test-only-free", Decimal(0), date(2020, 1, 1), date.max
        )
        with (
            override_settings(RAOS_STANDING_LIVE=True, RAOS_LIVE=False),
            patch(
                "apps.agents.token_counter.protected_key", return_value="inert-fixture"
            ) as secret_count,
            patch(
                "apps.agents.governed_provider.protected_key",
                return_value="inert-fixture",
            ) as secret_infer,
            patch(
                "httpx2.AsyncHTTPTransport",
                return_value=httpx2.MockTransport(transport),
            ),
            patch("socket.socket.connect", side_effect=AssertionError("network")),
        ):
            with self.assertRaises(Fault):
                async_to_sync(sku.wire_request)(w, request, ctx)
            secret_count.assert_not_called()
            secret_infer.assert_not_called()
            self.assertEqual(calls, [])
            self.assertFalse(CountAttempt.objects.exists())
            with patch.object(counting, "LIVE_COUNT_TARIFF", verified):
                async_to_sync(sku.wire_request)(w, request, ctx)
        self.assertEqual(
            calls, [(mandates.COUNT, "POST"), (mandates.INFERENCE, "POST")]
        )
        record = ProviderRequest.objects.get()
        self.assertEqual(record.state, "estimated")
        self.assertEqual(record.account_id, account.pk)
        proof = TokenCountEvidence.objects.get()
        self.assertEqual(
            (proof.provider_reference, proof.count.method),
            ("mocked_count_receipt", counting.LIVE_METHOD),
        )
        self.assertEqual(record.standing_decision.evidence_id, proof.pk)

        # The same confirmed pool can still fund exactly one independently approved P3 smoke task.
        from apps.orchestration.services import claim, enqueue
        from workflows.p3_demo import binding, fixture_request
        from workflows.p3_demo import setup as setup_p3

        p3_role, _ = setup_p3()
        gov.activate(
            owner,
            gov.draft(
                owner,
                SCOPE,
                False,
                1,
                {
                    "allow": [gov.RESPONSES],
                    "deny": [],
                    "require_approval": [gov.RESPONSES],
                    "max_action_usd": "0.25",
                },
            ),
        )
        with override_settings(RAOS_STANDING_LIVE=False, RAOS_LIVE=True):
            for idx in (1, 2):
                task = claim(enqueue(p3_role, f"p3-smoke-{idx}", {}).pk)
                smoke = replace(binding(task), synthetic=False)
                identity, body = fixture_request(smoke)
                cert = {
                    "model": body["model"],
                    "body_digest": digest(body),
                    "pricing_version": record.pricing_version,
                    "max_input": 1024,
                    "max_usd": "0.25",
                    "bound_reference": f"manual-{idx}",
                }
                grant = gov.propose(
                    task,
                    gov.RESPONSES,
                    cert,
                    key="exact",
                    reason="test",
                    proposer="service:test",
                    synthetic=False,
                )
                gov.review(owner, grant, "approve")
                f.certify_bound(other, SCOPE, cert, expiry)
                if idx == 1:
                    receipt = f.reserve(smoke, identity, body)
                    f.mark_dispatch(smoke, identity, body, receipt)
                    self.assertEqual(f.interrupted(receipt.request_id), "uncertain")
                    grant.refresh_from_db()
                    self.assertEqual(grant.state, "consumed")
                else:
                    with self.assertRaisesRegex(Denied, "one_time_smoke"):
                        f.reserve(smoke, identity, body)

    def test_sdk_serialization_cannot_drop_token_affecting_fields(self):
        from apps.agents.token_counter import OpenAIInputCounter

        b = self.bind(self.mandate())
        i, w = demo.sample(b)
        request = {"model": w["model"], "input": "dropped schema"}
        # Intercept at the count SDK's wire boundary to simulate a future serialization regression.
        original = httpx2.MockTransport

        def altered(exchange):
            async def handler(req):
                return await exchange(httpx2.Request("POST", req.url, json=request))

            return original(handler)

        with (
            patch("httpx2.MockTransport", side_effect=altered),
            self.assertRaisesRegex(Denied, "count_mapping_denied"),
        ):
            async_to_sync(OpenAIInputCounter().certify)(b, i, w, 10)
        self.assertFalse(CountAttempt.objects.exists())
