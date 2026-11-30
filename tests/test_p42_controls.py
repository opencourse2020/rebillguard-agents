from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.communications import demo, inbox, outbound, policy, workflow
from apps.communications.models import (
    ContactPermission,
    MailboxConnection,
    MockProviderReceipt,
    Purpose,
)
from apps.communications.sync import synchronize
from apps.core.controls import Denied
from apps.crm.models import HistoricalContact, Scope, Suppression
from apps.governance import services as governance
from apps.orchestration.tasks import execute
from tests.test_p42 import MONDAY, MailCase


class AdditionalControls(MailCase):
    def test_personalization_requires_exact_current_crm_proof(self):
        d = self.offer()
        line = "Your published services include less-than-truckload freight."
        self.assertIn(line, d.body)
        proof = d.contact.prospect.evidence.get(claim="ltl")
        self.assertIn(str(proof.pk), d.evidence_refs)
        self.assertTrue(outbound.quality_review(d).passed)
        d.evidence_refs = [
            str(d.contact.proof_id),
            str(self.contacts[1].prospect.evidence.get(claim="ltl").pk),
        ]
        d.save()
        self.assertFalse(outbound.quality_review(d).passed)
        d.evidence_refs = [str(proof.pk), str(d.contact.proof_id)]
        d.save()
        proof.expires_at = MONDAY
        proof.save()
        self.assertFalse(outbound.quality_review(d).passed)

    def test_expired_approval_denied_after_successful_fresh_sync(self):
        e = self.execution()
        with patch(
            "django.utils.timezone.now", return_value=MONDAY + timedelta(days=3)
        ):
            synchronize(self.owner, self.box, self.api)
            with self.assertRaisesMessage(Denied, "approval_denied"):
                outbound.dispatch(self.owner, e, self.api)
        self.assertFalse(MockProviderReceipt.objects.exists())

    def test_revoked_approval_cannot_dispatch_or_be_restored(self):
        e = self.execution()
        governance.review(self.reviewer, e.proposal, "revoke")
        e.refresh_from_db()
        self.assertEqual(e.state, "cancelled")
        with self.assertRaises(Denied):
            outbound.dispatch(self.owner, e, self.api)
        self.assertFalse(MockProviderReceipt.objects.exists())

    def test_ambiguous_optout_pauses_and_review_requires_fresh_consent(self):
        d = self.offer()
        msg = self.ingest(1, "Maybe remove me from your email list.")
        with self.assertRaisesMessage(Denied, "reply_requires_review"):
            policy.eligible(
                self.box, d.permission, Purpose.OFFER, campaign=self.campaign
            )
        inbox.review_pause(
            self.owner,
            msg.classification,
            decision="clear_for_fresh_permission",
            reference="fixture:documented-review",
        )
        with self.assertRaisesMessage(Denied, "contact_permission_denied"):
            policy.eligible(
                self.box, d.permission, Purpose.OFFER, campaign=self.campaign
            )
        self.assertFalse(Suppression.objects.exists())

    def test_owner_confirmation_of_ambiguous_unsubscribe_applies_to_other_campaigns(
        self,
    ):
        d = self.offer()
        msg = self.ingest(2, "Please hold off on email.")
        inbox.review_pause(
            self.owner,
            msg.classification,
            decision="confirm_opt_out",
            reference="fixture:confirmation",
        )
        self.assertTrue(
            Suppression.objects.filter(
                scope=self.box.scope, target=d.recipient, reason="opt_out"
            ).exists()
        )
        new = demo.grant(self.owner, self.box, d.contact, Purpose.OFFER)
        with self.assertRaisesMessage(Denied, "suppressed"):
            policy.eligible(self.box, new, Purpose.OFFER, campaign=self.campaign)

    def test_live_send_scope_checks_the_identity_for_that_access_token(self):
        from unittest.mock import MagicMock
        from uuid import uuid4

        from django.test import override_settings

        from apps.communications.gmail import GmailMailbox, scopes

        box = MailboxConnection(
            scope=Scope.PUBLIC,
            mode="live_gmail",
            address="adam@rebillguard.com",
            authorized_by="user:42",
            send_authorized=True,
        )
        grant = MagicMock(granted_scopes=list(scopes("send")), token=uuid4().hex)
        with (
            override_settings(GMAIL_SEND_ENABLED=True),
            patch("apps.communications.gmail.load_grant", return_value=grant),
            patch("apps.communications.gmail.requests.Session") as sessions,
        ):
            session = sessions.return_value
            session.get.return_value.json.return_value = {
                "email": "different@example.invalid",
                "verified_email": True,
            }
            api = GmailMailbox.live(box)
            with self.assertRaisesMessage(Denied, "wrong_mailbox"):
                api.identity("send")
            self.assertNotIn("send", api.clients)
            self.assertEqual(
                session.get.call_args.args[0],
                "https://www.googleapis.com/oauth2/v2/userinfo",
            )
            self.assertEqual(
                session.get.call_args.kwargs["headers"]["Authorization"],
                "Bearer " + grant.token,
            )
            self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
            grant.granted_scopes = list(scopes("read"))
            with self.assertRaisesMessage(Denied, "oauth_scope_denied"):
                api.identity("send")

    def test_offline_contract_and_role_complete_with_network_disabled(self):
        with (
            patch(
                "socket.socket.connect",
                side_effect=AssertionError("outbound socket denied"),
            ),
            patch(
                "requests.Session.request",
                side_effect=AssertionError("live HTTP denied"),
            ),
            patch(
                "apps.communications.gmail.load_grant",
                side_effect=AssertionError("secret opened"),
            ),
        ):
            d = self.offer()
            job = workflow.queue(
                self.owner,
                "sales",
                self.box,
                permission=d.permission,
                campaign=self.campaign,
            )
            execute.run(str(job.task_id))
            job.refresh_from_db()
            self.assertEqual(job.task.state, "succeeded")
            self.assertEqual(job.result_draft.body, d.body)
            e = outbound.submit(self.owner, d, outbound.quality_review(d))
            outbound.approve(self.reviewer, e)
            sent = outbound.dispatch(self.owner, e, self.api)
            self.assertEqual(sent.state, "provider_accepted")
            self.assertEqual(MockProviderReceipt.objects.count(), 1)


class P41UpgradeTests(TransactionTestCase):
    def test_existing_history_and_suppression_upgrade_without_contact_permission(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate([("communications", None)])
        try:
            old_targets = [node for node in latest if node[0] != "communications"]
            old = executor.loader.project_state(old_targets).apps
            source = old.get_model("crm", "Source").objects.create(
                scope=Scope.PUBLIC,
                category="history",
                reference="import:p42-compatibility",
                rights="facts_only",
            )
            history = old.get_model("crm", "HistoricalContact").objects.create(
                scope=Scope.PUBLIC,
                source=source,
                company="Unverified historical name",
                medium="unknown",
                delivery="unknown",
                reply="unknown",
                digest="a" * 64,
            )
            suppression = old.get_model("crm", "Suppression").objects.create(
                scope=Scope.PUBLIC,
                kind="address",
                target="nobody@fixture.invalid",
                reason="opt_out",
                actor="service:test",
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertIsNone(HistoricalContact.objects.get(pk=history.pk).communicated_on)
        self.assertTrue(Suppression.objects.filter(pk=suppression.pk).exists())
        self.assertFalse(MailboxConnection.objects.exists())
        self.assertFalse(ContactPermission.objects.exists())
