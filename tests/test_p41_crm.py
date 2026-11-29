from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TransactionTestCase
from django.utils import timezone
from pydantic import ValidationError

from apps.core.controls import Denied
from apps.crm import commercial_memory, imports, qualification, services, workflow
from apps.crm.models import (
    Assessment,
    BusinessContact,
    CandidateRecord,
    HistoricalContact,
    Lifecycle,
    Prospect,
    Scope,
    Suppression,
)
from tests.test_p3_memory_policy import race


class CRMTests(TransactionTestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_superuser("crm-operator")
        self.reviewer = get_user_model().objects.create_superuser("crm-reviewer")
        self.scope = Scope.SYNTHETIC

    def imported(
        self, content="one,Acme Fixture,acme.invalid,US", *, ref="import:batch"
    ):
        src = StringIO("key,legal_name,domain,country\n" + content + "\n")
        return services.ingest(
            self.operator, self.scope, "csv", ref, imports.CSVDiscovery(src)
        )

    def verified(
        self,
        p,
        kind,
        value,
        *,
        state="verified",
        category="fixture_page",
        observed=None,
        reference=None,
    ):
        return services.verify_evidence(
            self.reviewer,
            p.scope,
            p.pk,
            category,
            reference or f"https://{p.domain}/services",
            {"kind": kind, "value": value, "state": state},
            observed_at=observed or timezone.now(),
        )

    def eligible(self):
        p = self.imported()[0].prospect
        for kind, value in {
            "identity": p.legal_name,
            "country": "US",
            "ltl": "explicit",
            "brokerage": "3pl",
            "size": "estimated_small",
            "contact": "quotes@acme.invalid",
            "rebill": "accessorial",
            "operating": "active",
        }.items():
            self.verified(p, kind, value)
        p.refresh_from_db()
        return p

    def assess_and_review(self, p):
        assessment = qualification.operator_assess(self.operator, p.scope, p.pk)
        row = qualification.operator_review(self.reviewer, p.scope, assessment.pk)
        p.refresh_from_db()
        return assessment, row

    def test_csv_errors_rollback_and_duplicate_headers(self):
        for source in (
            "key,legal_name,nope\none,A,b",
            "key,legal_name,legal_name\none,A,B",
            "key,legal_name\none,A\ntwo,",
            "key,legal_name\none,A\ntwo,B,unexpected",
        ):
            with self.assertRaises((Denied, ValidationError)):
                services.ingest(
                    self.operator,
                    self.scope,
                    "csv",
                    "import:bad",
                    imports.CSVDiscovery(StringIO(source)),
                )
        self.assertFalse(Prospect.objects.exists())

    def test_fmcsa_normalized_file_does_not_infer_authority_or_service(self):
        csv = StringIO(
            "record_id,legal_name,dba_name,usdot_number,docket_number,authority_label\na,Sample Co,ABC,123,MC456,PENDING\nb,Unknown Co,,987,MC111,FLAG_V"
        )
        pending, unknown = services.ingest(
            self.operator,
            Scope.PUBLIC,
            "fmcsa",
            "import:normalized",
            imports.FMCSAFile(csv),
        )
        self.assertEqual(
            (
                pending.payload["authority"],
                unknown.payload["authority"],
                unknown.payload["authority_raw"],
            ),
            ("pending", "unknown", "FLAG_V"),
        )
        self.assertEqual(
            set(pending.prospect.identifiers.values_list("kind", "value")),
            {("usdot", "123"), ("docket", "MC456")},
        )
        self.assertEqual(qualification.snapshot(pending.prospect)[0]["score"], 0)
        with self.assertRaises(ValidationError):
            list(
                imports.CSVDiscovery(
                    StringIO("key,legal_name,authority\na,Acme,N")
                ).candidates()
            )
        with self.assertRaises(Denied):
            list(imports.ApprovedSeeds(StringIO("key,legal_name\na,Acme")).candidates())

    def test_duplicates_and_ambiguity_preserve_source_rows(self):
        first = self.imported()[0]
        again = self.imported("one,Acme Fixture,WWW.ACME.INVALID.,US")[0]
        self.assertEqual(first.pk, again.pk)
        duplicate = self.imported(
            "two,Acme Fixture,acme.invalid,US", ref="import:other"
        )[0]
        conflict = self.imported(
            "three,Acme Fixture,new-acme.invalid,US", ref="import:third"
        )[0]
        self.assertEqual(duplicate.prospect_id, first.prospect_id)
        self.assertEqual(
            (duplicate.outcome, conflict.outcome), ("duplicate", "conflict")
        )
        self.assertIsNone(conflict.prospect_id)
        self.assertEqual(
            list(conflict.matches.values_list("id", flat=True)), [first.prospect_id]
        )
        first.prospect.refresh_from_db()
        self.assertTrue(first.prospect.identity_conflict)
        self.assertEqual(first.prospect.status, Lifecycle.REVIEW)
        services.dismiss_duplicate(self.reviewer, self.scope, conflict.pk)
        first.prospect.refresh_from_db()
        self.assertFalse(first.prospect.identity_conflict)

    def test_concurrent_imports_use_same_prospect(self):
        results = race(
            lambda key: (
                self.imported(
                    f"{key},Acme Fixture,acme.invalid,US", ref=f"import:{key}"
                )[0].outcome
            ),
            ["one", "two"],
        )
        self.assertCountEqual(results, ["created", "duplicate"])
        self.assertEqual(
            (Prospect.objects.count(), CandidateRecord.objects.count()), (1, 2)
        )

    def test_provenance_contact_guess_and_regulatory_signal(self):
        p = self.imported()[0].prospect
        with self.assertRaisesRegex(Denied, "source_domain_denied"):
            self.verified(
                p, "ltl", "explicit", reference="https://different.invalid/page"
            )
        with self.assertRaisesRegex(Denied, "provenance_denied"):
            self.verified(
                p, "ltl", "explicit", category="csv", reference="import:unreviewed"
            )
        initial = self.verified(p, "contact", "info@acme.invalid", state="observed")
        with self.assertRaisesRegex(Denied, "published_contact_required"):
            services.record_contact(
                p, {"address": "info@acme.invalid", "evidence_id": initial.pk}
            )
        proof = self.verified(p, "contact", "quotes@acme.invalid")
        with self.assertRaisesRegex(Denied, "published_contact_required"):
            services.record_contact(
                p, {"address": "guessed@acme.invalid", "evidence_id": proof.pk}
            )
        channel = BusinessContact.objects.get()
        self.assertEqual(
            (channel.channel, channel.delivery, channel.proof_id),
            ("role", "unknown", proof.pk),
        )

    def test_score_and_independent_promotion(self):
        p = self.eligible()
        draft = qualification.operator_assess(self.operator, self.scope, p.pk)
        self.assertEqual(
            draft.components,
            {
                "ltl": 30,
                "brokerage": 20,
                "size": 7,
                "contact": 15,
                "rebill": 8,
                "operating": 5,
            },
        )
        self.assertEqual((draft.score, draft.priority), (85, "A"))
        p.refresh_from_db()
        self.assertEqual(p.status, Lifecycle.QUALIFIED)
        self.assertFalse(qualification.ready(p))
        with self.assertRaisesRegex(Denied, "independent_review_required"):
            qualification.operator_review(self.operator, self.scope, draft.pk)
        qualification.operator_review(self.reviewer, self.scope, draft.pk)
        p.refresh_from_db()
        self.assertTrue(qualification.ready(p))
        self.assertEqual(
            list(p.status_events.values_list("current", flat=True)),
            ["discovered", "researched", "qualified", "outreach_ready"],
        )
        self.assertEqual(
            qualification.operator_assess(self.operator, self.scope, p.pk).pk, draft.pk
        )
        self.assertEqual(Assessment.objects.count(), 1)

    def test_stale_and_contradicted_evidence_block_ready(self):
        p = self.eligible()
        self.assess_and_review(p)
        self.verified(p, "ltl", "absent", state="contradicted")
        draft = qualification.operator_assess(self.operator, self.scope, p.pk)
        p.refresh_from_db()
        self.assertIn("contradicted", draft.blockers)
        self.assertFalse(qualification.ready(p))
        p.evidence.filter(claim="ltl").update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.verified(
            p, "ltl", "explicit", observed=timezone.now() - timedelta(days=91)
        )
        draft = qualification.operator_assess(self.operator, self.scope, p.pk)
        self.assertIn("ltl_missing", draft.blockers)
        self.assertEqual(draft.components["ltl"], 0)

    def test_inactive_authority_blocks_even_high_score(self):
        p = self.eligible()
        self.verified(p, "operating", "inactive")
        draft = qualification.operator_assess(self.operator, self.scope, p.pk)
        self.assertGreaterEqual(draft.score, 75)
        self.assertIn("inactive_authority", draft.blockers)
        with self.assertRaisesRegex(Denied, "independent_review_required"):
            qualification.operator_review(self.reviewer, self.scope, draft.pk)

    def test_history_unknowns_optouts_bounces_and_idempotent_reimport(self):
        p = self.eligible()
        self.assess_and_review(p)
        payload = "company,domain,address,communicated_on,medium,delivery,reply,opt_out\nAcme Fixture,acme.invalid,quotes@acme.invalid,,email,hard_bounce,,true\n"
        for expected in (1, 0):
            self.assertEqual(
                services.ingest_history(
                    self.operator,
                    self.scope,
                    "import:old",
                    imports.history_rows(StringIO(payload)),
                ),
                expected,
            )
        item = HistoricalContact.objects.get()
        self.assertIsNone(item.communicated_on)
        self.assertEqual((item.reply, item.external_reference), ("unknown", ""))
        self.assertEqual(
            set(Suppression.objects.values_list("reason", flat=True)),
            {"opt_out", "hard_bounce"},
        )
        p.refresh_from_db()
        self.assertEqual(
            (p.status, p.contacts.get().delivery), ("suppressed", "hard_bounce")
        )
        self.assertFalse(qualification.ready(p))

    def test_previously_contacted_by_name_before_discovery(self):
        services.ingest_history(
            self.operator,
            self.scope,
            "import:old",
            [{"company": "Acme Fixture", "medium": "email"}],
        )
        p = self.eligible()
        row = qualification.operator_assess(self.operator, self.scope, p.pk)
        p.refresh_from_db()
        self.assertIn("previously_contacted", row.blockers)
        self.assertEqual(p.status, Lifecycle.CONTACTED)

    def test_manual_review_and_scope_permissions(self):
        p = self.eligible()
        guest = get_user_model().objects.create_user("viewer", is_staff=True)
        with self.assertRaises(PermissionDenied):
            services.suppress(guest, self.scope, "prospect", str(p.pk))
        with self.assertRaises(Prospect.DoesNotExist):
            qualification.operator_assess(self.operator, Scope.PUBLIC, p.pk)
        with self.assertRaisesRegex(Denied, "candidate_scope_denied"):
            services.ingest(
                self.operator,
                Scope.PUBLIC,
                "csv",
                "import:wrong",
                imports.CSVDiscovery(
                    StringIO("key,legal_name,domain\na,Fixture,acme.invalid\n")
                ),
            )
        with self.assertRaisesRegex(Denied, "source_scope_denied"):
            self.verified(p, "ltl", "explicit", category="company_page")

    def test_scoped_memory_uses_crm_references_and_hypotheses_remain_unverified(self):
        batch = workflow.schedule(
            self.operator,
            self.scope,
            {"key": "research", "objective": "Review fixture", "market": "US"},
            "csv",
            "import:scope",
            imports.CSVDiscovery(
                StringIO("key,legal_name,domain\nx,Fixture,acme.invalid\n")
            ),
        )
        note = {"kind": "hypothesis", "reference": batch.pk, "text": "LTL hypothesis"}
        row = commercial_memory.remember(self.operator, self.scope, note)
        self.assertFalse(row.verified)
        self.assertEqual(row.kind, "hypothesis")
        with self.assertRaisesRegex(Denied, "crm_batch_required"):
            commercial_memory.remember(self.operator, Scope.PUBLIC, note)
