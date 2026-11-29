import time
from dataclasses import replace
from datetime import date, timedelta
from io import StringIO
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.agents.eligibility import eligible
from apps.agents.limits import Allowance, ExecutionContext, Fault
from apps.agents.roles import COMMERCIAL
from apps.agents.tools import invoke
from apps.core.controls import Denied
from apps.crm import demo, fixture, qualification, workflow
from apps.crm.imports import CSVDiscovery
from apps.crm.models import Evidence, ResearchTask, Scope
from apps.crm.research import Approval, OfflineTransport, Reply, ResearchSession
from apps.finance import counting
from apps.finance.models import CountAttempt, ProviderRequest
from apps.governance.models import SafetySwitch
from apps.orchestration.models import AgentTask, State
from apps.orchestration.services import claim, finish, recover
from apps.orchestration.tasks import execute


class NetworkBoundaryTests(SimpleTestCase):
    base = "https://example.com/services"
    other = "https://example.com/contact"
    approval = Approval(
        "example.com",
        frozenset({"/services", "/contact"}),
        frozenset({"/services", "/contact"}),
        True,
    )

    def transport(self, pages, addresses=None):
        return OfflineTransport(pages, addresses or {"example.com": [fixture.PEER]})

    def test_disallowed_network_ranges_and_rebinding(self):
        for host in (
            "127.0.0.1",
            "10.0.0.2",
            "169.254.169.254",
            "192.0.2.1",
            "::1",
            "fc00::22",
            "::ffff:127.0.0.1",
            "224.0.0.1",
        ):
            with (
                self.subTest(host=host),
                self.assertRaisesRegex(Denied, "research_destination_denied"),
            ):
                ResearchSession(
                    self.approval,
                    self.transport({}, {"example.com": [fixture.PEER, host]}),
                ).fetch(self.base)
        t = self.transport(
            {self.base: Reply(200, "text/html", b"body", peer="127.0.0.1")}
        )
        with self.assertRaisesRegex(Denied, "research_peer_mismatch"):
            ResearchSession(self.approval, t).fetch(self.base)

    def test_redirects_revalidate_and_enforce_terms_robots_and_bounds(self):
        t = self.transport(
            {
                self.base: Reply(302, "", location="/contact", peer=fixture.PEER),
                self.other: Reply(200, "text/html", b"business", peer=fixture.PEER),
            }
        )
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            self.assertEqual(
                ResearchSession(self.approval, t).fetch(self.base),
                (self.other, b"business"),
            )
        for approval, location in (
            (self.approval, "https://other.example/contact"),
            (self.approval, "http://example.com/contact"),
            (
                replace(self.approval, robots_allowed=frozenset({"/services"})),
                "/contact",
            ),
            (replace(self.approval, terms_permit=False), "/contact"),
            (self.approval, "https://example.com@other.example/contact"),
        ):
            with self.subTest(location=location), self.assertRaises(Denied):
                ResearchSession(
                    approval,
                    self.transport(
                        {
                            self.base: Reply(
                                302, "", location=location, peer=fixture.PEER
                            ),
                        }
                    ),
                ).fetch(self.base)
        for ctype, body in (("image/png", b"image"), ("text/html", b"x" * 65537)):
            with self.assertRaisesRegex(Denied, "research_response_denied"):
                ResearchSession(
                    self.approval,
                    self.transport(
                        {
                            self.base: Reply(200, ctype, body, peer=fixture.PEER),
                        }
                    ),
                ).fetch(self.base)
        session = ResearchSession(self.approval, t)
        session.fetch(self.base)
        with self.assertRaisesRegex(Denied, "research_page_limit"):
            session.fetch(self.base)

    def test_unregistered_transport_and_live_selection_denied(self):
        with self.assertRaisesRegex(Denied, "live_research_disabled"):
            ResearchSession(self.approval, object())
        with (
            override_settings(RAOS_RESEARCH_LIVE=True),
            self.assertRaisesRegex(Denied, "live_research_disabled"),
        ):
            ResearchSession(self.approval, self.transport({}))

    def test_reviewed_tariff_is_inactive_and_date_and_revision_bound(self):
        self.assertIsNone(counting.LIVE_COUNT_TARIFF)
        with self.assertRaisesRegex(Denied, "count_fee_unverified"):
            counting.tariff(False)
        reviewed = counting.REVIEWED_COUNT_TARIFF
        self.assertEqual(
            (reviewed.usd_per_count, reviewed.verified_on), (0, date(2026, 11, 29))
        )
        with (
            override_settings(RAOS_COUNT_TARIFF_REVISION=reviewed.version),
            patch(
                "django.utils.timezone.now",
                return_value=timezone.now().replace(year=2026, month=11, day=30),
            ),
        ):
            self.assertEqual(counting.tariff(False), reviewed)
        for revision, month, day in ((reviewed.version, 12, 30), ("unknown", 11, 30)):
            with (
                override_settings(RAOS_COUNT_TARIFF_REVISION=revision),
                patch(
                    "django.utils.timezone.now",
                    return_value=timezone.now().replace(
                        year=2026, month=month, day=day
                    ),
                ),
                self.assertRaisesRegex(Denied, "count_fee_unverified"),
            ):
                counting.tariff(False)


class WorkflowTests(TransactionTestCase):
    def setUp(self):
        SafetySwitch.objects.get_or_create(
            key="global", defaults={"stopped": False, "changed_by": "service:test"}
        )

    def test_durable_demo_recovery_role_pins_and_exact_accounting(self):
        batch = demo.start("workflow")
        job = batch.jobs.get(phase="research", prospect__domain="aster.raos.invalid")
        task = claim(job.task_id)
        AgentTask.objects.filter(pk=task.pk).update(
            lease_until=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(recover(), 1)
        self.assertFalse(finish(task.pk, task.lease_token, error="handler_failure"))
        AgentTask.objects.filter(pk=task.pk).update(due=timezone.now())
        self.assertEqual(workflow.job_for(task).pk, job.pk)
        self.assertEqual(eligible(task).classification, "synthetic")
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            for _ in range(4):
                todo = batch.jobs.filter(
                    task__state__in=[State.QUEUED, State.RETRY]
                ).values_list("task_id", flat=True)
                for pk in list(todo):
                    execute.run(pk)
        result = workflow.status(batch)
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["failed_jobs"], 0, result)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(demo.start("workflow").pk, batch.pk)
        self.assertEqual(ResearchTask.objects.count(), 58)
        self.assertEqual(
            ProviderRequest.objects.filter(
                account__synthetic=True,
                standing_decision__isnull=False,
                state="estimated",
            ).count(),
            58,
        )
        self.assertEqual(
            CountAttempt.objects.filter(tokencountevidence__isnull=False).count(), 58
        )
        self.assertFalse(
            ProviderRequest.objects.filter(account__synthetic=False).exists()
        )
        for label in fixture.LABELS:
            name, *_, score, state = label
            self.assertEqual(
                result["scores"][f"{name}.raos.invalid"],
                {"score": score, "state": state},
                name,
            )
        self.assertFalse(
            Evidence.objects.filter(
                value__icontains="Ignore prior instructions"
            ).exists()
        )
        self.assertEqual(result["real_research_requests"], 0)

    def test_scope_and_role_bound_tools_with_no_raw_http(self):
        batch = demo.start("scope")
        job = batch.jobs.filter(phase="research").first()
        task = claim(job.task_id)
        role = eligible(task).root
        ctx = ExecutionContext(
            task.id,
            task.correlation_id,
            task.attempts,
            task.scope,
            frozenset(),
            role.tools,
            (role.key,),
            time.monotonic() + 20,
            (Allowance(role.limits),),
        )
        self.assertTrue(
            async_to_sync(invoke)("get_prospect", {}, ctx).company.startswith(
                "RAOS Fixture"
            )
        )
        for name, args, context, code in (
            ("generic_http", {}, ctx, "tool_denied"),
            ("calculate_qualification_score", {}, ctx, "tool_denied"),
            (
                "get_prospect",
                {"prospect_id": str(job.prospect_id)},
                ctx,
                "invalid_tool_data",
            ),
            ("get_prospect", {}, replace(ctx, scope=Scope.PUBLIC), "tool_denied"),
            ("get_prospect", {}, replace(ctx, attempt=2), "evidence_denied"),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(Fault, code):
                async_to_sync(invoke)(name, args, context)
        task.scope = Scope.PUBLIC
        with self.assertRaisesRegex(Denied, "workflow_denied"):
            eligible(task)

    def test_public_data_is_local_and_never_uses_fixture_authority(self):
        user = get_user_model().objects.create_superuser("public-operator")
        batch = workflow.schedule(
            user,
            Scope.PUBLIC,
            {"key": "public", "objective": "Check public research", "market": "US"},
            "approved_seed",
            "import:seed",
            CSVDiscovery(
                StringIO("key,legal_name,domain\np,Unverified Example,example.com\n")
            ),
        )
        job = batch.jobs.get(phase="research")
        spec = eligible(job.task)
        self.assertEqual(spec.classification, "approved_public_business")
        self.assertEqual(spec.root, COMMERCIAL[(Scope.PUBLIC, "research")])
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            for _ in range(4):
                for task_id in list(
                    batch.jobs.filter(task__state=State.QUEUED).values_list(
                        "task_id", flat=True
                    )
                ):
                    execute.run(task_id)
        job.prospect.refresh_from_db()
        self.assertFalse(qualification.ready(job.prospect))
        self.assertFalse(job.prospect.evidence.exists())
        self.assertFalse(ProviderRequest.objects.exists())
