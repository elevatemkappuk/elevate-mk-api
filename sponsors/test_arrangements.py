from decimal import Decimal
from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from people.models import Person
from sponsors.models import Sponsor, SponsorType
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
