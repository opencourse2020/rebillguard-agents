from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from pydantic import ValidationError

from apps.agents.roles import STANDING, STANDING_SCOPE
from apps.agents.token_counter import FakeTokenCounter
from apps.core.controls import Denied, digest
from apps.finance import counting, mandates
from apps.finance import services as f
from apps.finance.models import (
    CountAttempt,
    ProviderRequest,
    StandingDecision,
    StandingMandate,
    TokenCountEvidence,
)
from apps.governance import services as gov
from apps.governance.models import SafetySwitch
from apps.orchestration.models import AgentTask
from apps.orchestration.services import claim, enqueue, finish
from apps.orchestration.tasks import execute
from apps.orchestration.watchdog import reconcile
from tests.test_p3_memory_policy import race
from workflows import p31_demo as demo
from workflows.demo_executive import seed_executive


class StandingCase(TransactionTestCase):
    def setUp(self):
        SafetySwitch.objects.get_or_create(
            key="global", defaults={"stopped": False, "changed_by": "service:test"}
        )
        self.user, self.definition, self.account, self.policy = demo.setup()

    def mandate(self, **changes):
        terms = mandates.pilot_terms().model_dump(mode="json")
        return demo.activate_demo(
            self.user, self.account, self.policy, terms={**terms, **changes}
        )

    def bind(self, m, key="case"):
        return demo.claimed(m, self.definition, key)

    def counted(self, b, seq=1):
        i, w = demo.sample(b, seq)
        evidence = demo.counted(b, i, w)
        return i, w, evidence


class MandateTests(StandingCase):
    def test_owner_version_lifecycle_and_db_immutability(self):
        guest = get_user_model().objects.create_user("general-staff", is_staff=True)
        now = timezone.now()
        with self.assertRaises(PermissionDenied):
            mandates.activate(
                guest,
                self.account,
                self.policy,
                mandates.pilot_terms(),
                effective_at=now,
                expires_at=now + timedelta(hours=1),
            )
        first = self.mandate()
        with self.assertRaisesRegex(IntegrityError, "immutable_standing_history"):
            StandingMandate.objects.filter(pk=first.pk).update(
                expires_at=now + timedelta(days=200)
            )
        with self.assertRaisesRegex(Denied, "mandate_version_conflict"):
            mandates.activate(
                self.user,
                self.account,
                self.policy,
                mandates.pilot_terms(),
                effective_at=now,
                expires_at=now + timedelta(hours=1),
            )
        second = self.mandate()
        self.assertEqual(second.supersedes_id, first.pk)
        self.assertEqual(mandates.state(first, now), "superseded")
        self.assertEqual(second.content_digest, mandates.mandate_digest(second))
        with self.assertRaises(PermissionDenied):
            mandates.revoke(guest, second)
        mandates.revoke(self.user, second)
        self.assertEqual(mandates.state(second, timezone.now()), "revoked")
        third = mandates.activate(
            self.user,
            self.account,
            self.policy,
            mandates.pilot_terms(),
            effective_at=now + timedelta(hours=1),
            expires_at=now + timedelta(hours=2),
            replaces=second.pk,
        )
        self.assertEqual(mandates.state(third, now), "scheduled")
        self.assertEqual(mandates.state(third, now + timedelta(hours=2)), "expired")

    def test_registry_scope_role_classification_and_capabilities(self):
        with self.assertRaisesRegex(Denied, "workflow_denied"):
            self.mandate(workflows=["arbitrary"])
        with self.assertRaisesRegex(Denied, "workflow_denied"):
            self.mandate(roles={STANDING.key: [999]})
        with self.assertRaises(ValidationError):
            self.mandate(destinations=["https://unapproved.invalid/"])
        for n, terms in enumerate(
            (
                {"classifications": ["approved_public_business"]},
                {"efforts": ["medium"]},
                {"capabilities": ["structured"]},
                {"models": ["gpt-6.2-sol"]},
                {"max_output": 32},
            )
        ):
            b = self.bind(self.mandate(**terms), str(n))
            with self.assertRaisesRegex(Denied, "mandate_scope_denied"):
                demo.counted(b, *demo.sample(b))
        b = self.bind(self.mandate(), "normal")
        i, w = demo.sample(b)
        for bad in (
            replace(i, role="unknown"),
            replace(i, role=STANDING.key, parent=uuid4()),
        ):
            with self.assertRaisesRegex(Denied, "invalid_binding"):
                demo.counted(b, bad, w)
        with self.assertRaisesRegex(Denied, "standing_route_denied"):
            demo.counted(
                b,
                replace(i, tier="default"),
                {**w, "model": "gpt-6.2-sol", "reasoning": {"effort": "medium"}},
            )
        with self.assertRaisesRegex(Denied, "unsupported_request"):
            demo.counted(b, i, {**w, "model": "gpt-6.2-astra"})
        other = claim(enqueue(seed_executive(), "old-role", {}).pk)
        with self.assertRaisesRegex(Denied, "workflow_denied"):
            demo.counted(
                replace(
                    b,
                    task_id=other.pk,
                    root_id=other.runs.get().pk,
                    lease=other.lease_token,
                ),
                i,
                w,
            )
        self.assertFalse(CountAttempt.objects.exists())

    def test_count_and_inference_recheck_policy_switch_expiry_revocation(self):
        b = self.bind(self.mandate())
        i, w, e = self.counted(b)
        receipt = f.reserve(b, i, w, evidence_id=e)
        with self.assertRaisesRegex(Denied, "duplicate_request"):
            f.reserve(b, i, w, evidence_id=e)
        SafetySwitch.objects.update(stopped=True)
        with self.assertRaisesRegex(Denied, "kill_switch"):
            f.mark_dispatch(b, i, w, receipt, evidence_id=e)
        with self.assertRaisesRegex(Denied, "kill_switch"):
            self.counted(b, 2)
        SafetySwitch.objects.update(stopped=False)
        snap = StandingDecision.objects.get()
        with self.assertRaisesRegex(IntegrityError, "immutable_standing_history"):
            StandingDecision.objects.filter(pk=snap.pk).update(wire_digest="a" * 64)
        self.policy = gov.activate(
            self.user, gov.draft(self.user, STANDING_SCOPE, True, 2, self.policy.rules)
        )
        with self.assertRaisesRegex(Denied, "mandate_inactive"):
            f.mark_dispatch(b, i, w, receipt, evidence_id=e)
        self.assertEqual(f.interrupted(receipt.request_id), "released")
        short = demo.activate_demo(
            self.user,
            self.account,
            self.policy,
            expires_at=timezone.now() + timedelta(seconds=8),
        )
        b = self.bind(short, "short")
        i, w, e = self.counted(b)
        receipt = f.reserve(b, i, w, evidence_id=e)
        with patch("django.utils.timezone.now", return_value=short.expires_at):
            with self.assertRaisesRegex(Denied, "mandate_inactive"):
                f.mark_dispatch(b, i, w, receipt, evidence_id=e)
        mandates.revoke(self.user, short)
        with self.assertRaisesRegex(Denied, "mandate_inactive"):
            f.mark_dispatch(b, i, w, receipt, evidence_id=e)
        self.assertIsNone(
            ProviderRequest.objects.get(pk=receipt.request_id).dispatched_at
        )

    def test_missing_mandate_and_authority_mode_isolation(self):
        m = self.mandate()
        b = self.bind(m)
        i, w = demo.sample(b)
        with self.assertRaisesRegex(Denied, "invalid_binding"):
            f.reserve(replace(b, standing=False), i, w)
        with self.assertRaisesRegex(Denied, "dispatch_denied"):
            f.reserve(replace(b, synthetic=False), i, w)
        with (
            override_settings(RAOS_STANDING_LIVE=True),
            self.assertRaisesRegex(Denied, "missing_authority"),
        ):
            f.reserve(replace(b, synthetic=False), i, w)
        rogue = enqueue(self.definition, "unassigned", {})
        execute.run(rogue.pk)
        rogue.refresh_from_db()
        self.assertEqual(rogue.state, "blocked")


class CountTests(StandingCase):
    def test_count_mapping_covers_tools_schema_history_and_sdk_transport(self):
        b = self.bind(self.mandate())
        i, w = demo.sample(b)
        w.update(
            tools=[
                {
                    "type": "function",
                    "name": "qualification_score",
                    "parameters": {
                        "type": "object",
                        "properties": {"reference": {"type": "string"}},
                    },
                }
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "result",
                    "schema": {
                        "type": "object",
                        "properties": {"score": {"type": "integer"}},
                    },
                    "strict": True,
                }
            },
            input=[
                {"role": "user", "content": "fixture"},
                {
                    "type": "function_call",
                    "name": "qualification_score",
                    "call_id": "call-1",
                    "arguments": "{}",
                },
                {"type": "function_call_output", "call_id": "call-1", "output": "80"},
            ],
            parallel_tool_calls=False,
            tool_choice="auto",
        )
        with (
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch(
                "apps.agents.token_counter.protected_key",
                side_effect=AssertionError("secret"),
            ),
        ):
            evidence = TokenCountEvidence.objects.get(pk=demo.counted(b, i, w))
        mapped = counting.projection(w)
        for k in (
            "input",
            "text",
            "tools",
            "instructions",
            "model",
            "reasoning",
            "tool_choice",
            "parallel_tool_calls",
        ):
            self.assertEqual(mapped[k], w[k])
        self.assertEqual(evidence.count.projection_digest, digest(mapped))
        self.assertEqual(evidence.count.wire_digest, digest(w))
        self.assertEqual(evidence.input_tokens, FakeTokenCounter().count(mapped))
        self.assertGreater(evidence.margin, 0)
        self.assertEqual(evidence.count.method, counting.MOCK_METHOD)
        self.assertRegex(evidence.provider_reference, "^mock_")
        self.assertEqual(
            evidence.count.pricing_version, settings.RAOS_PRICING["version"]
        )
        quote = f.reserve(b, i, w, evidence_id=evidence.pk)
        row = ProviderRequest.objects.get(pk=quote.request_id)
        self.assertEqual(row.max_input, evidence.input_tokens + evidence.margin)
        self.assertEqual(
            row.reserved,
            (Decimal("0.10") * row.max_input + Decimal("0.50") * row.max_output)
            / 1000000,
        )
        self.assertEqual(row.standing_decision.wire_digest, digest(w))
        self.assertIsNone(row.proposal_id)

    def test_certification_binding_expiry_unsupported_parameters_and_role(self):
        b = self.bind(self.mandate())
        i, w = demo.sample(b)
        for change in (
            {"conversation": "id"},
            {"previous_response_id": "resp_x"},
            {"service_tier": "priority"},
            {"truncation": "auto"},
            {"tools": [{"type": "web_search"}]},
            {"input": [{"type": "item_reference", "id": "x"}]},
        ):
            with self.assertRaises(Denied):
                demo.counted(b, i, {**w, **change})
        with self.assertRaisesRegex(Denied, "count_mapping_denied"):
            counting.begin(b, i, w, {"input": "omitted context"})
        with self.assertRaisesRegex(Denied, "count_evidence_denied"):
            f.reserve(b, i, w)
        _, _, e = self.counted(b)
        for body in (
            {**w, "input": "changed"},
            {**w, "instructions": "changed"},
            {**w, "max_output_tokens": 32},
        ):
            with self.assertRaisesRegex(Denied, "count_evidence_denied"):
                f.reserve(b, i, body, evidence_id=e)
        with self.assertRaisesRegex(Denied, "count_evidence_denied"):
            f.reserve(b, replace(i, sequence=2), w, evidence_id=e)
        with self.assertRaisesRegex(IntegrityError, "immutable_standing_history"):
            TokenCountEvidence.objects.filter(pk=e).update(input_tokens=1)
        record = TokenCountEvidence.objects.get(pk=e)
        AgentTask.objects.filter(pk=b.task_id).update(
            lease_until=record.expires_at + timedelta(minutes=1)
        )
        with (
            patch("django.utils.timezone.now", return_value=record.expires_at),
            self.assertRaisesRegex(Denied, "count_evidence_denied"),
        ):
            f.reserve(b, i, w, evidence_id=e)

    def test_certified_input_exceeds_mandate_ceiling(self):
        b = self.bind(self.mandate(max_input=32))
        i, w, e = self.counted(b)
        with self.assertRaisesRegex(Denied, "mandate_input_limit"):
            f.reserve(b, i, w, evidence_id=e)
        self.assertTrue(TokenCountEvidence.objects.filter(pk=e).exists())
        self.assertFalse(ProviderRequest.objects.exists())

    def test_endpoint_fees_pricing_and_bounded_count_rate(self):
        b = self.bind(self.mandate(destinations=[mandates.INFERENCE]))
        with self.assertRaisesRegex(Denied, "endpoint_denied"):
            self.counted(b)
        b = self.bind(self.mandate(counts_per_minute=1), "rate")
        for fee in (
            None,
            replace(counting.MOCK_COUNT_TARIFF, usd_per_count=Decimal("0.001")),
        ):
            with (
                patch.object(counting, "MOCK_COUNT_TARIFF", fee),
                self.assertRaisesRegex(Denied, "count_fee_unverified"),
            ):
                self.counted(b)
        with (
            override_settings(
                RAOS_PRICING={**settings.RAOS_PRICING, "review_until": "2020-01-01"}
            ),
            self.assertRaisesRegex(Denied, "pricing_stale"),
        ):
            self.counted(b)
        i, w = demo.sample(b)
        ticket = counting.begin(b, i, w, counting.projection(w))
        with self.assertRaisesRegex(Denied, "count_receipt_denied"):
            counting.certify(replace(ticket, key="invalid"), 5, "x")
        with self.assertRaisesRegex(Denied, "invalid_count_response"):
            counting.certify(ticket, False, "x")
        with self.assertRaisesRegex(Denied, "duplicate_count"):
            demo.counted(b, i, w)
        with self.assertRaisesRegex(Denied, "count_rate_limit"):
            self.counted(b, 2)
        self.assertEqual(CountAttempt.objects.count(), 1)
        self.assertFalse(TokenCountEvidence.objects.exists())


class BudgetTests(StandingCase):
    def test_concurrent_accounting_and_supersession_do_not_reset_exposure(self):
        m = self.mandate(aggregate="0.000070")
        bindings = [self.bind(m, "race-" + str(i)) for i in range(2)]
        requests = [self.counted(b) for b in bindings]

        def reserve(idx):
            i, w, e = requests[idx]
            return f.reserve(bindings[idx], i, w, evidence_id=e)

        results = race(reserve, range(2))
        self.assertEqual(results.count("budget_exceeded"), 1, results)
        winner = 1 - results.index("budget_exceeded")
        i, w, e = requests[winner]
        receipt = results[winner]
        f.mark_dispatch(bindings[winner], i, w, receipt, evidence_id=e)
        self.assertEqual(f.interrupted(receipt.request_id), "uncertain")
        replacement = self.mandate(aggregate="0.000070")
        b = self.bind(replacement, "third")
        i, w = demo.sample(b)
        with self.assertRaisesRegex(Denied, "budget_exceeded"):
            e = demo.counted(b, i, w)
            f.reserve(b, i, w, evidence_id=e)
        self.assertEqual(StandingDecision.objects.count(), 1)
        self.assertGreater(f.committed(self.account.requests.all()), 0)

    def test_utc_holds_and_per_mandate_daily_monthly_task_limits(self):
        for idx, dimension in enumerate(("daily", "monthly", "routine_task")):
            m = self.mandate(**{dimension: "0.000070"})
            b = self.bind(m, "window-" + str(idx))
            i, w, e = self.counted(b)
            receipt = f.reserve(b, i, w, evidence_id=e)
            f.mark_dispatch(b, i, w, receipt, evidence_id=e)
            f.interrupted(receipt.request_id)
            previous_month = timezone.now().replace(
                day=1, hour=0, minute=0, second=0
            ) - timedelta(seconds=1)
            ProviderRequest.objects.filter(pk=receipt.request_id).update(
                created_at=previous_month, dispatched_at=previous_month
            )
            with self.assertRaisesRegex(Denied, "budget_exceeded"):
                i, w, e = self.counted(b, 2)
                f.reserve(b, i, w, evidence_id=e)
            f.reconcile(
                self.user, receipt.request_id, "0", "synthetic-bill-" + str(idx)
            )

    def test_observed_bound_violation_preserves_cost_and_blocks_new_count(self):
        b = self.bind(self.mandate())
        i, w, e = self.counted(b)
        r = f.reserve(b, i, w, evidence_id=e)
        f.mark_dispatch(b, i, w, r, evidence_id=e)
        f.receive(r, "resp_unexpected")
        f.observe(
            r,
            "resp_unexpected",
            w["model"],
            {
                "input_tokens": 9000,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 32,
            },
        )
        self.assertEqual(f.settle(r.request_id), Decimal("0.000916"))
        row = ProviderRequest.objects.get(pk=r.request_id)
        self.assertGreater(row.cost, row.reserved)
        self.assertTrue(row.account.incident)
        self.assertTrue(row.entries.filter(kind="bound_violation").exists())
        with self.assertRaisesRegex(Denied, "missing_authority"):
            self.counted(b, 2)

    def test_logical_task_count_survives_crash_and_retry(self):
        m = self.mandate(requests_per_task=1)
        b = self.bind(m)
        i, w, e = self.counted(b)
        r = f.reserve(b, i, w, evidence_id=e)
        f.mark_dispatch(b, i, w, r, evidence_id=e)
        old = timezone.now() - timedelta(minutes=5)
        AgentTask.objects.filter(pk=b.task_id).update(lease_until=old)
        ProviderRequest.objects.filter(pk=r.request_id).update(dispatched_at=old)
        self.assertEqual(reconcile(), (1, 1))
        self.assertEqual(ProviderRequest.objects.get().state, "uncertain")
        self.assertFalse(finish(b.task_id, b.lease, error="handler_failure"))
        AgentTask.objects.filter(pk=b.task_id).update(due=timezone.now())
        task = claim(b.task_id)
        retry = replace(
            b, attempt=2, lease=task.lease_token, root_id=task.runs.get(attempt=2).pk
        )
        with self.assertRaisesRegex(Denied, "request_limit"):
            self.counted(retry)
        f.receive(r, "resp_late")
        f.observe(
            r,
            "resp_late",
            "gpt-6-luna",
            {
                "input_tokens": 10,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 3,
            },
        )
        self.assertEqual(f.settle(r.request_id), Decimal("0.0000025"))
        self.assertIsNone(task.runs.get(attempt=1).result)

    def test_multiple_tasks_use_one_mandate_and_no_network(self):
        with patch(
            "socket.socket.connect", side_effect=AssertionError("external network")
        ):
            m = demo.start("team")
            for task in AgentTask.objects.filter(standing_assignment__mandate=m):
                execute.run(task.pk)
        state = demo.status("team")
        self.assertEqual(
            state["tasks"],
            ["succeeded", "succeeded"],
            list(AgentTask.objects.values_list("runs__error_code", flat=True)),
        )
        self.assertEqual(
            (state["counted"], state["decisions"], state["settled"]), (4, 4, 4)
        )
        self.assertEqual(state["individual_proposals"], 0)
        self.assertEqual(
            (state["real_provider_requests"], state["real_counts"]), (0, 0)
        )
        self.assertEqual(
            CountAttempt.objects.values("projection_digest").distinct().count(), 4
        )
        for row in ProviderRequest.objects.all():
            self.assertEqual(row.standing_decision.mandate_id, m.pk)
            self.assertLessEqual(row.standing_decision.created_at, row.created_at)
            self.assertLessEqual(row.created_at, row.dispatched_at)
