from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import override_settings
from django.utils import timezone

from apps.agents.governed_provider import ENDPOINT, GovernedProvider
from apps.agents.limits import Fault
from apps.agents.roles import GOVERNED, REVIEW, SCOPE
from apps.core.controls import Denied, digest
from apps.core.models import BusinessObjective
from apps.finance import services as f
from apps.finance.models import BudgetAccount, ProviderRequest
from apps.governance import services as gov
from apps.governance.models import SafetySwitch
from apps.orchestration.models import AgentTask
from apps.orchestration.services import claim, finish
from apps.orchestration.watchdog import reconcile
from tests.test_p3_memory_policy import P3Case, race
from workflows.p3_demo import binding, fixture_request, start


def usage(input_tokens=100, cached=10, output_tokens=20):
    return {
        "input_tokens": input_tokens,
        "input_tokens_details": {"cached_tokens": cached},
        "output_tokens": output_tokens,
        "output_tokens_details": {"reasoning_tokens": 4},
    }


class FinancialTests(P3Case):
    def setUp(self):
        super().setUp()
        self.task = claim(self.task.pk)
        self.b = binding(self.task)
        self.i, self.w = fixture_request(self.b)
        self.a = BudgetAccount.objects.get()

    def reserve(self, seq=1):
        return f.reserve(self.b, replace(self.i, sequence=seq), self.w)

    def send(self):
        r = self.reserve()
        f.mark_dispatch(self.b, self.i, self.w, r)
        return r

    def test_racing_global_budget_and_request_identity(self):
        # Independent tasks, connections and grants share the same capital allocation.
        other = binding(claim(start("another").pk))
        a, b = fixture_request(other)
        BudgetAccount.objects.update(capital="0.04")
        result = race(
            lambda args: f.reserve(*args), [(self.b, self.i, self.w), (other, a, b)]
        )
        self.assertEqual(result.count("budget_exceeded"), 1)
        self.assertEqual(ProviderRequest.objects.count(), 1)
        row = ProviderRequest.objects.get()
        with self.assertRaisesRegex(Denied, "duplicate_request"):
            f.reserve(
                *(
                    (self.b, self.i, self.w)
                    if row.task_id == self.task.pk
                    else (other, a, b)
                )
            )

    def test_all_budget_dimensions_and_utc_windows(self):
        for field, value in (
            ("daily", "0.02"),
            ("monthly", "0.02"),
            ("routine_task", "0.02"),
            ("tier_caps", {"default": "0.02"}),
            ("role_caps", {GOVERNED.key: "0.02"}),
        ):
            BudgetAccount.objects.update(**{field: value})
            with self.assertRaisesRegex(Denied, "budget_exceeded"):
                self.reserve()
            BudgetAccount.objects.update(**{field: getattr(self.a, field)})
        r = self.send()
        f.interrupted(r.request_id)
        prior = timezone.now().replace(day=1, hour=0, minute=0, second=0) - timedelta(
            seconds=1
        )
        ProviderRequest.objects.update(created_at=prior, dispatched_at=prior)
        for field in ("daily", "monthly"):
            BudgetAccount.objects.update(**{field: "0.05"})
            with self.assertRaisesRegex(Denied, "budget_exceeded"):
                self.reserve(2)
            BudgetAccount.objects.update(**{field: getattr(self.a, field)})
        self.assertEqual(
            f.committed(self.a.requests.all(), timezone.now()), Decimal("0.03328")
        )

    def test_pre_network_commit_gates_and_fencing(self):
        r = self.reserve()
        row = ProviderRequest.objects.get()
        self.assertIsNone(row.dispatched_at)
        SafetySwitch.objects.update(stopped=True)
        with self.assertRaisesRegex(Denied, "kill_switch"):
            f.mark_dispatch(self.b, self.i, self.w, r)
        SafetySwitch.objects.update(stopped=False)
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            f.mark_dispatch(self.b, self.i, {**self.w, "input": "different"}, r)
        AgentTask.objects.update(lease_until=timezone.now() - timedelta(seconds=1))
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            f.mark_dispatch(self.b, self.i, self.w, r)
        self.assertEqual(f.interrupted(row.pk), "released")
        self.assertEqual(f.committed(self.a.requests.all()), 0)

    def test_missing_authority_pricing_and_unsupported_request_types(self):
        for table in (
            {},
            {**settings.RAOS_PRICING, "models": {}},
            {**settings.RAOS_PRICING, "review_until": "2020-01-01"},
        ):
            with (
                override_settings(RAOS_PRICING=table),
                self.assertRaisesRegex(Denied, "pricing_"),
            ):
                self.reserve()
        for changes in (
            {"service_tier": "priority"},
            {"tools": [{"type": "web_search"}]},
            {"max_output_tokens": None},
            {"store": True},
            {"prompt_cache_retention": "24h"},
            {"input": [{"content": [{"type": "input_image", "image_url": "fixture"}]}]},
        ):
            with self.assertRaisesRegex(Denied, "unsupported_request"):
                f.reserve(self.b, self.i, {**self.w, **changes})
        BudgetAccount.objects.update(active=False)
        with self.assertRaisesRegex(Denied, "missing_authority"):
            self.reserve()
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            f.reserve(replace(self.b, synthetic=False), self.i, self.w)
        self.assertFalse(ProviderRequest.objects.exists())

    def test_receipt_authentication_late_settlement_and_no_double_count(self):
        r = self.send()
        f.interrupted(r.request_id)
        AgentTask.objects.update(lease_until=timezone.now())
        reconcile()
        self.assertFalse(finish(self.task.pk, self.b.lease, error="handler_failure"))
        with self.assertRaisesRegex(Denied, "receipt_denied"):
            f.receive(replace(r, key="unauthorized"), "resp_good")
        f.receive(r, "resp_good")
        with self.assertRaisesRegex(Denied, "response_denied"):
            f.observe(r, "resp_other", self.w["model"], usage())
        with self.assertRaisesRegex(Denied, "usage_missing"):
            f.observe(r, "resp_good", self.w["model"], None)
        f.observe(r, "resp_good", self.w["model"], usage())
        f.observe(r, "resp_good", self.w["model"], usage())
        results = race(lambda _: f.settle(r.request_id), range(3))
        self.assertEqual(results, [Decimal("0.000381")] * 3)
        row = ProviderRequest.objects.get()
        self.assertEqual(row.entries.filter(kind="estimated").count(), 1)
        self.assertEqual(row.rates["cached"], "0.10")
        self.assertIsNone(self.task.runs.get().result)

    def test_crash_points_watchdog_and_retry_authority(self):
        a = self.reserve()
        i2 = replace(self.i, sequence=2)
        b = f.reserve(self.b, i2, self.w)
        f.mark_dispatch(self.b, i2, self.w, b)
        i3 = replace(self.i, sequence=3)
        c = f.reserve(self.b, i3, self.w)
        f.mark_dispatch(self.b, i3, self.w, c)
        f.receive(c, "resp_lost")
        old = timezone.now() - timedelta(minutes=5)
        ProviderRequest.objects.update(created_at=old)
        ProviderRequest.objects.filter(pk__in=[b.request_id, c.request_id]).update(
            dispatched_at=old
        )
        ProviderRequest.objects.filter(pk=c.request_id).update(received_at=old)
        AgentTask.objects.update(lease_until=old)
        tasks, charges = reconcile()
        self.assertEqual((tasks, charges), (1, 3))
        for receipt, state in ((a, "released"), (b, "uncertain"), (c, "uncertain")):
            self.assertEqual(
                ProviderRequest.objects.get(pk=receipt.request_id).state, state
            )
        AgentTask.objects.update(due=timezone.now())
        retry = binding(claim(self.task.pk))
        retry_receipt = f.reserve(retry, *fixture_request(retry))
        self.assertEqual(
            ProviderRequest.objects.get(pk=retry_receipt.request_id).attempt, 2
        )
        with self.assertRaisesRegex(Denied, "budget_exceeded"):
            f.reserve(retry, *fixture_request(retry, sequence=2))
        self.assertEqual(reconcile()[1], 0)

    def test_after_observation_crash_overrun_blocks_and_billing_review(self):
        r = self.send()
        f.receive(r, "resp_high")
        f.observe(r, "resp_high", self.w["model"], usage(output_tokens=4000))
        self.assertEqual(reconcile()[1], 1)
        row = ProviderRequest.objects.get()
        self.assertGreater(row.cost, row.reserved)
        self.a.refresh_from_db()
        self.assertTrue(self.a.incident)
        with self.assertRaises(Denied):
            self.reserve(2)
        with self.assertRaises(Denied):
            f.review_incident(self.user, self.a, "case-1")
        f.reconcile(self.user, row.pk, "0.21", "bill-1")
        f.reconcile(self.user, row.pk, "0.21", "bill-1")
        self.assertEqual(row.entries.filter(kind="billed").count(), 1)
        f.review_incident(self.user, self.a, "case-1")
        self.a.refresh_from_db()
        self.assertFalse(self.a.incident)

    def test_unsupported_observed_tariff_keeps_full_hold(self):
        r = self.send()
        f.receive(r, "resp_long")
        self.assertFalse(
            f.observe(r, "resp_long", self.w["model"], usage(input_tokens=20000))
        )
        row = ProviderRequest.objects.get()
        self.assertEqual(row.state, "uncertain")
        self.assertEqual(f.committed(self.a.requests.all()), row.reserved)
        self.assertTrue(row.account.incident)
        with self.assertRaises(Denied):
            f.review_incident(self.user, self.a, "review")

    def test_task_grant_aggregates_children_and_limits_premium(self):
        BudgetAccount.objects.update(routine_task="0.5")
        grant = self.task.actionproposal_set.get()
        gov.review(self.user, grant, "revoke")
        p = gov.propose(
            self.task,
            gov.SIMULATE,
            {"max_usd": "0.5"},
            key="advanced",
            proposer="service:test",
            reason="test",
        )
        gov.review(self.user, p, "approve")
        i, w = fixture_request(self.b, tier="escalation")
        f.reserve(self.b, i, w)
        with self.assertRaisesRegex(Denied, "premium_limit"):
            f.reserve(self.b, replace(i, sequence=2), w)
        child = replace(
            self.i, invocation=uuid4(), parent=self.b.root_id, role=REVIEW.key
        )
        f.reserve(self.b, child, self.w)
        rows = ProviderRequest.objects.filter(task=self.task)
        self.assertEqual(rows.values("root_id").distinct().count(), 1)
        self.assertEqual(rows.values("invocation").distinct().count(), 2)
        self.assertEqual(f.committed(rows), sum(r.reserved for r in rows))

    def test_timeout_and_missing_usage_in_mock_wire_adapter(self):
        async def timeout(*args):
            raise TimeoutError()

        async def no_usage(*args):
            return 200, {"id": "resp_missing", "model": self.w["model"]}

        request = SimpleNamespace(
            invocation=self.i.invocation,
            parent=None,
            role=GOVERNED,
            route=SimpleNamespace(alias="default"),
        )
        ctx = SimpleNamespace(task_id=self.task.pk, attempt=self.b.attempt)
        provider = GovernedProvider(self.b, fixture=timeout)
        with self.assertRaises(TimeoutError):
            async_to_sync(provider.wire_request)(self.w, request, ctx)
        provider.fixture = no_usage
        with self.assertRaises(Fault):
            async_to_sync(provider.wire_request)(self.w, request, ctx)
        self.assertEqual(ProviderRequest.objects.filter(state="uncertain").count(), 2)


class LiveBoundaryTests(P3Case):
    def test_owner_real_mode_exact_bound_and_fixed_transport(self):
        task = claim(self.task.pk)
        bind = replace(binding(task), synthetic=False)
        i, wire = fixture_request(bind)
        obj = BusinessObjective.objects.get(key="original-target")
        self.assertEqual(
            (
                obj.capital_remaining,
                obj.existing_expenses,
                obj.collected_revenue,
                obj.period_end,
            ),
            (None, None, None, None),
        )
        expiry = timezone.now() + timedelta(hours=2)
        with self.assertRaises(PermissionDenied):
            f.authorize(
                self.user, SCOPE, False, f.EXAMPLES, expires_at=expiry, objective=obj
            )
        owner = get_user_model().objects.create_user(
            "test-owner", is_staff=True, is_superuser=True
        )
        verifier = get_user_model().objects.create_user(
            "test-verifier", is_staff=True, is_superuser=True
        )
        with self.assertRaisesRegex(Denied, "missing_authority"):
            f.authorize(
                owner, SCOPE, False, f.EXAMPLES, expires_at=expiry, objective=obj
            )
        today = timezone.now().date()
        f.confirm_objective(
            owner,
            obj,
            remaining="100",
            revenue="0",
            expenses="0",
            period_start=today,
            period_end=today + timedelta(days=1),
        )
        f.authorize(owner, SCOPE, False, f.EXAMPLES, expires_at=expiry, objective=obj)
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
        payload = {
            "max_usd": "0.03",
            "body_digest": digest(wire),
            "max_input": 4000,
            "model": wire["model"],
            "bound_reference": "reviewed-test-wire",
            "pricing_version": settings.RAOS_PRICING["version"],
        }
        grant = gov.propose(
            task,
            gov.RESPONSES,
            payload,
            key="once",
            proposer="service:test",
            reason="fixture",
            synthetic=False,
        )
        gov.review(owner, grant, "approve")
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            f.reserve(bind, i, wire)
        # Exercise the real branch exclusively with a mocked network transport and an inert secret.
        import httpx2

        seen = []

        def mock_http(req):
            seen.append(req)
            self.assertEqual(str(req.url), ENDPOINT)
            self.assertTrue(req.headers["x-client-request-id"])
            self.assertNotIn("x-injected", req.headers)
            return httpx2.Response(
                200,
                json={"id": "resp_simulated", "model": wire["model"], "usage": usage()},
            )

        provider = GovernedProvider(bind)
        req = SimpleNamespace(
            invocation=i.invocation,
            parent=None,
            role=GOVERNED,
            route=SimpleNamespace(alias="default"),
        )
        ctx = SimpleNamespace(task_id=task.pk, attempt=1, seconds_left=lambda: 5)
        with (
            override_settings(RAOS_LIVE=True),
            patch(
                "apps.agents.governed_provider.protected_key",
                return_value="inert-test-value",
            ) as secret,
            patch(
                "httpx2.AsyncHTTPTransport",
                return_value=httpx2.MockTransport(mock_http),
            ),
            patch("socket.socket.connect", side_effect=AssertionError("network")),
        ):
            with self.assertRaises(Fault):
                async_to_sync(provider.wire_request)(wire, req, ctx)
            secret.assert_not_called()
            f.certify_bound(verifier, SCOPE, payload, expiry)
            with self.assertRaises(Fault):
                async_to_sync(provider.wire_request)(
                    {**wire, "instructions": "modified"}, req, ctx
                )
            async_to_sync(provider.wire_request)(wire, req, ctx)
            with self.assertRaises(Fault):
                async_to_sync(provider.wire_request)(wire, req, ctx)
        self.assertEqual(len(seen), 1)
        row = ProviderRequest.objects.get()
        self.assertEqual(row.state, "estimated")
        self.assertEqual(row.reserved, (Decimal(4000) * 2 + Decimal(64) * 10) / 1000000)
