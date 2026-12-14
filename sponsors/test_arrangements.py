from decimal import Decimal
from datetime import date, timedelta

from django.test import TestCase
from unittest.mock import patch
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from people.models import Person
from sponsors.models import ArrangementStatus, ContributionType, Sponsor, SponsorType, SponsorshipArrangement
from staff_access.models import StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


class SponsorshipArrangementAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email="arrangement-admin@example.invalid", password="testpass123",
            person_first_name="Arrangement", person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer = User.objects.create_user(
            email="arrangement-viewer@example.invalid", password="testpass123",
            person_first_name="Arrangement", person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=actor)
        self.sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Arrangement Sponsor")
        self.url = "/api/v1/sponsors/arrangements/"

    def test_draft_confirmation_financial_derivation_and_cache_policy(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreed_amount": "100.00", "start_date": str(date.today()),
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        arrangement_id = response.data["id"]
        self.assertEqual(response.data["effective_status"], "DRAFT")
        response = self.client.post(f"{self.url}{arrangement_id}/confirm/", {
            "expected_revision": response.data["revision"],
        }, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "CONFIRMED")
        self.assertEqual(response.data["outstanding_amount"], "100.00")

    def test_archived_sponsor_cannot_receive_a_new_arrangement(self):
        self.sponsor.is_archived = True
        self.sponsor.save(update_fields=["is_archived"])
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreed_amount": "100.00",
            "start_date": str(date.today()),
        }, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("sponsor_id", response.data)
        self.assertFalse(SponsorshipArrangement.objects.filter(sponsor=self.sponsor).exists())

    def test_non_financial_creation_rejects_meaningful_cash_terms(self):
        self.client.force_authenticate(self.admin)
        cases = (
            {"agreed_amount": "10.00"},
            {"received_amount": "1.00"},
            {"payment_due_date": str(date.today())},
        )
        for financial_values in cases:
            with self.subTest(financial_values=financial_values):
                response = self.client.post(self.url, {
                    "sponsor_id": self.sponsor.pk,
                    "scope": "ORGANIZATION_WIDE",
                    "contribution_type": "NON_FINANCIAL",
                    **financial_values,
                }, format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertTrue(set(financial_values) & set(response.data))
        self.assertFalse(SponsorshipArrangement.objects.filter(sponsor=self.sponsor).exists())

    def test_non_financial_draft_and_amendment_cannot_introduce_cash_terms(self):
        self.client.force_authenticate(self.admin)
        draft = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk,
            "scope": "ORGANIZATION_WIDE",
            "contribution_type": "NON_FINANCIAL",
        }, format="json")
        self.assertEqual(draft.status_code, 201, draft.data)
        draft_response = self.client.patch(f"{self.url}{draft.data['id']}/", {
            "expected_revision": draft.data["revision"], "agreed_amount": "10.00",
        }, format="json")
        self.assertEqual(draft_response.status_code, 400, draft_response.data)

        financial = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk,
            "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL",
            "agreed_amount": "100.00",
            "start_date": str(date.today()),
        }, format="json").data
        confirmed = self.client.post(f"{self.url}{financial['id']}/confirm/", {
            "expected_revision": financial["revision"],
        }, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        amendment = self.client.post(f"{self.url}{financial['id']}/amend/", {
            "expected_revision": confirmed.data["revision"],
            "reason": "Keep the cash terms explicit.",
            "contribution_type": "NON_FINANCIAL",
        }, format="json")
        self.assertEqual(amendment.status_code, 400, amendment.data)
        self.assertIn("agreed_amount", amendment.data)

    def test_lifecycle_activity_persists_reason_and_status_transition(self):
        self.client.force_authenticate(self.admin)
        created = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreed_amount": "100.00",
            "start_date": str(date.today()),
        }, format="json").data
        confirmed = self.client.post(
            f"{self.url}{created['id']}/confirm/",
            {"expected_revision": created["revision"]}, format="json",
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        terminated = self.client.post(
            f"{self.url}{created['id']}/terminate/",
            {"expected_revision": confirmed.data["revision"], "reason": "Agreement ended early"},
            format="json",
        )
        self.assertEqual(terminated.status_code, 200, terminated.data)
        activity = self.client.get(f"{self.url}{created['id']}/activity/")
        termination = next(entry for entry in activity.data["results"] if entry["label"] == "Agreement terminated")
        self.assertEqual(termination["reason"], "Agreement ended early")
        self.assertEqual((termination["status_before"], termination["status_after"]), ("CONFIRMED", "TERMINATED"))
        self.assertEqual(termination["changes"], {"status": {"from": "CONFIRMED", "to": "TERMINATED"}})

        self.client.force_authenticate(self.viewer)
        viewer_activity = self.client.get(f"{self.url}{created['id']}/activity/")
        viewer_termination = next(entry for entry in viewer_activity.data["results"] if entry["label"] == "Agreement terminated")
        self.assertIsNone(viewer_termination["reason"])
        self.assertIsNone(viewer_termination["status_before"])
        self.assertIsNone(viewer_termination["status_after"])
        self.assertEqual(viewer_termination["changes"], {})

    def test_cancellation_activity_persists_reason_and_status_transition(self):
        self.client.force_authenticate(self.admin)
        created = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "NON_FINANCIAL", "start_date": str(date.today()),
        }, format="json").data
        confirmed = self.client.post(
            f"{self.url}{created['id']}/confirm/",
            {"expected_revision": created["revision"]}, format="json",
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        cancelled = self.client.post(
            f"{self.url}{created['id']}/cancel/",
            {"expected_revision": confirmed.data["revision"], "reason": "Agreement no longer required"},
            format="json",
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        activity = self.client.get(f"{self.url}{created['id']}/activity/")
        cancellation = next(entry for entry in activity.data["results"] if entry["label"] == "Agreement cancelled")
        self.assertEqual(cancellation["reason"], "Agreement no longer required")
        self.assertEqual((cancellation["status_before"], cancellation["status_after"]), ("CONFIRMED", "CANCELLED"))
        self.assertEqual(cancellation["changes"], {"status": {"from": "CONFIRMED", "to": "CANCELLED"}})

    def test_payment_status_is_backend_derived_and_overdue_is_separate(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreed_amount": "1250000.00",
            "received_amount": "400.00", "payment_due_date": str(date.today() - timedelta(days=1)),
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["payment_status"], "PARTIALLY_PAID")
        self.assertTrue(response.data["payment_overdue"])

        response = self.client.patch(f"{self.url}{response.data['id']}/", {
            "expected_revision": response.data["revision"], "received_amount": "1250000.00",
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["payment_status"], "PAID")
        self.assertFalse(response.data["payment_overdue"])

    def test_payment_due_date_boundary_and_payment_states(self):
        today = date(2026, 12, 10)
        with patch("sponsors.models.timezone.localdate", return_value=today):
            due_yesterday = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("0.00"),
                payment_due_date=today - timedelta(days=1), start_date=today,
            )
            due_today_zero = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("0.00"),
                payment_due_date=today, start_date=today,
            )
            due_today_partial = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("25.00"),
                payment_due_date=today, start_date=today,
            )
            due_tomorrow = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("0.00"),
                payment_due_date=today + timedelta(days=1), start_date=today,
            )
            no_due_date = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("0.00"),
                start_date=today,
            )
            fully_paid = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.FINANCIAL,
                agreed_amount=Decimal("100.00"), received_amount=Decimal("100.00"),
                payment_due_date=today - timedelta(days=1), start_date=today,
            )
            non_financial = SponsorshipArrangement.objects.create(
                sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.NON_FINANCIAL,
                start_date=today,
            )

        with patch("sponsors.models.timezone.localdate", return_value=today):
            self.assertEqual(due_yesterday.payment_status, "UNPAID")
            self.assertTrue(due_yesterday.payment_overdue)
            self.assertEqual(due_today_zero.payment_status, "AGREED")
            self.assertFalse(due_today_zero.payment_overdue)
            self.assertEqual(due_today_partial.payment_status, "PARTIALLY_PAID")
            self.assertFalse(due_today_partial.payment_overdue)
            self.assertEqual(due_tomorrow.payment_status, "AGREED")
            self.assertFalse(due_tomorrow.payment_overdue)
            self.assertEqual(no_due_date.payment_status, "AGREED")
            self.assertFalse(no_due_date.payment_overdue)
            self.assertEqual(fully_paid.payment_status, "PAID")
            self.assertFalse(fully_paid.payment_overdue)
            self.assertEqual(non_financial.payment_status, "NOT_APPLICABLE")
            self.assertFalse(non_financial.payment_overdue)

    def test_viewer_receives_nonconfidential_projection_and_cannot_mutate(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreement_summary": "private terms",
            "agreed_amount": "125.00", "start_date": str(date.today()),
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"{self.url}{response.data['id']}/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["agreed_amount"])
        self.assertIsNone(response.data["agreement_summary"])
        response = self.client.patch(f"{self.url}{response.data['id']}/", {"expected_revision": 1, "agreement_summary": "changed"}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_nested_contribution_and_commitment_use_parent_revision(self):
        self.client.force_authenticate(self.admin)
        arrangement = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "MIXED", "agreed_amount": "50.00",
        }, format="json").data
        contribution_url = f"{self.url}{arrangement['id']}/contributions/"
        response = self.client.post(contribution_url, {
            "expected_revision": arrangement["revision"], "description": "Design support",
            "estimated_value_gbp": "25.00",
        }, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["estimated_value_gbp"], "25.00")
        commitment_url = f"{self.url}{arrangement['id']}/commitments/"
        response = self.client.post(commitment_url, {
            "expected_revision": arrangement["revision"] + 1, "description": "Provide feedback",
        }, format="json")
        self.assertEqual(response.status_code, 201)

    def test_stale_confirmation_is_rejected(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "NON_FINANCIAL",
        }, format="json")
        arrangement_id = response.data["id"]
        response = self.client.post(f"{self.url}{arrangement_id}/confirm/", {"expected_revision": 99}, format="json")
        self.assertEqual(response.status_code, 409)

    def test_viewer_search_does_not_match_private_terms(self):
        self.client.force_authenticate(self.admin)
        self.client.post(self.url, {"sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE", "contribution_type": "NON_FINANCIAL", "agreement_summary": "TOP-SECRET-TERM"}, format="json")
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"{self.url}?q=TOP-SECRET-TERM")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)
        self.client.force_authenticate(self.admin)
        response = self.client.get(f"{self.url}?q=TOP-SECRET-TERM")
        self.assertEqual(response.data["count"], 1)

    def test_historical_child_status_update_survives_closed_arrangement_but_new_child_is_rejected(self):
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope="ORGANIZATION_WIDE", contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CANCELLED,
        )
        self.client.force_authenticate(self.admin)
        child = arrangement.contributions.create(description="Existing obligation")
        response = self.client.patch(f"{self.url}{arrangement.pk}/contributions/{child.pk}/", {"expected_revision": 1, "status": "FULFILLED"}, format="json")
        self.assertEqual(response.status_code, 200)
        response = self.client.post(f"{self.url}{arrangement.pk}/contributions/", {"expected_revision": 2, "description": "New obligation"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_arrangement_activity_includes_parent_children_and_documents_without_private_values(self):
        self.client.force_authenticate(self.admin)
        arrangement = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE", "contribution_type": "MIXED",
            "agreed_amount": "100.00",
        }, format="json").data
        self.client.post(f"{self.url}{arrangement['id']}/contributions/", {
            "expected_revision": arrangement["revision"], "description": "Design support", "estimated_value_gbp": "25.00",
        }, format="json")
        response = self.client.get(f"{self.url}{arrangement['id']}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertTrue(response.data["results"])
        self.assertTrue({"id", "action", "label", "occurred_at", "entity_type", "entity_id", "actor", "fields"}.issubset(response.data["results"][0]))
        labels = {entry["label"] for entry in response.data["results"]}
        self.assertIn("Agreement created", labels)
        self.assertIn("Non-financial contribution added", labels)
        self.assertTrue(all("agreed_amount" not in entry["fields"] for entry in response.data["results"]))
        self.assertEqual(response.data["results"][0]["actor"]["display_name"], "Arrangement Admin")
        self.assertIn("context", response.data["results"][0])

    def test_arrangement_activity_serializer_keeps_fields_contract_without_get_fields_collision(self):
        self.client.force_authenticate(self.admin)
        arrangement = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE", "contribution_type": "NON_FINANCIAL",
        }, format="json").data
        response = self.client.get(f"{self.url}{arrangement['id']}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("fields", response.data["results"][0])

    def test_amendment_activity_records_only_real_changes_and_private_values(self):
        self.client.force_authenticate(self.admin)
        created = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreement_summary": "Initial terms",
            "agreed_amount": "10000.00", "received_amount": "2000.00",
            "start_date": str(date.today()),
        }, format="json").data
        confirmed = self.client.post(f"{self.url}{created['id']}/confirm/", {
            "expected_revision": created["revision"],
        }, format="json").data
        amended = self.client.post(f"{self.url}{created['id']}/amend/", {
            "expected_revision": confirmed["revision"],
            "reason": "Updated sponsorship commitment",
            "agreement_summary": "Updated terms",
            "agreed_amount": "15000.00", "received_amount": "5000.00",
            "contribution_type": "FINANCIAL",
            "start_date": str(date.today()),
        }, format="json")
        self.assertEqual(amended.status_code, 200, amended.data)

        activity = self.client.get(f"{self.url}{created['id']}/activity/")
        self.assertEqual(activity.status_code, 200)
        amendment = next(entry for entry in activity.data["results"] if entry["label"] == "Agreement amended")
        self.assertEqual(amendment["reason"], "Updated sponsorship commitment")
        self.assertEqual(amendment["changes"], {
            "agreement_summary": {"from": "Initial terms", "to": "Updated terms"},
            "agreed_amount": {"from": "10000.00", "to": "15000.00"},
            "received_amount": {"from": "2000.00", "to": "5000.00"},
        })
        self.assertNotIn("contribution_type", amendment["changes"])
        self.assertNotIn("start_date", amendment["changes"])

        self.client.force_authenticate(self.viewer)
        viewer_activity = self.client.get(f"{self.url}{created['id']}/activity/")
        self.assertEqual(viewer_activity.status_code, 200)
        viewer_amendment = next(entry for entry in viewer_activity.data["results"] if entry["label"] == "Agreement amended")
        self.assertIsNone(viewer_amendment["reason"])
        self.assertEqual(viewer_amendment["changes"], {})
        self.assertEqual(viewer_amendment["fields"], [])

    def test_amendment_with_no_real_changes_is_rejected_without_audit(self):
        self.client.force_authenticate(self.admin)
        created = self.client.post(self.url, {
            "sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "NON_FINANCIAL", "start_date": str(date.today()),
        }, format="json").data
        confirmed = self.client.post(f"{self.url}{created['id']}/confirm/", {
            "expected_revision": created["revision"],
        }).data
        response = self.client.post(f"{self.url}{created['id']}/amend/", {
            "expected_revision": confirmed["revision"],
            "reason": "No actual change",
            "contribution_type": "NON_FINANCIAL", "start_date": str(date.today()),
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("changes", response.data)
        self.assertFalse(AuditEvent.objects.filter(
            entity_type="SponsorshipArrangement", entity_id=str(created["id"]),
            metadata__operation="SPONSOR_ARRANGEMENT_AMENDED",
        ).exists())

    def test_arrangement_activity_isolation_and_viewer_actor_projection(self):
        self.client.force_authenticate(self.admin)
        first = self.client.post(self.url, {"sponsor_id": self.sponsor.pk, "scope": "ORGANIZATION_WIDE", "contribution_type": "NON_FINANCIAL"}, format="json").data
        other_sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Other Sponsor")
        second = self.client.post(self.url, {"sponsor_id": other_sponsor.pk, "scope": "ORGANIZATION_WIDE", "contribution_type": "NON_FINANCIAL"}, format="json").data
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"{self.url}{first['id']}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(all(entry["entity_id"] != str(second["id"]) for entry in response.data["results"]))
        self.assertTrue(all(entry["actor"] is None or entry["actor"]["email"] is None for entry in response.data["results"]))
