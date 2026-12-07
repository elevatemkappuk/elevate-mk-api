from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from people.models import Person
from sponsors.models import ArrangementScope, ArrangementStatus, ContributionType, Sponsor, SponsorType, SponsorshipArrangement
from staff_access.models import StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


class SponsorAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(email="sponsor-admin@example.invalid", password="testpass123", person_first_name="Sponsor", person_last_name="Admin", person_record_type=Person.RecordType.STAFF)
        self.viewer = User.objects.create_user(email="sponsor-viewer@example.invalid", password="testpass123", person_first_name="Sponsor", person_last_name="Viewer", person_record_type=Person.RecordType.STAFF)
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=actor)
        self.url = "/api/v1/sponsors/"

    def test_create_detail_and_audit(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {"sponsor_type": "ORGANIZATION", "organization_name": "Acme Foundation", "organization_contact_email": "contact@acme.example"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["display_name"], "Acme Foundation")
        self.assertEqual(response.data["revision"], 1)
        self.assertTrue(AuditEvent.objects.filter(entity_type="Sponsor", entity_id=str(response.data["id"])).exists())

    def test_viewer_receives_safe_projection_and_cannot_mutate(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Open Org", organization_contact_email="contact@org.example", organization_representative_name="Private Representative", organization_representative_email="private@org.example")
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"{self.url}{sponsor.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["organization_representative_email"])
        self.assertEqual(response.data["organization_contact_email"], "contact@org.example")
        response = self.client.patch(f"{self.url}{sponsor.pk}/", {"organization_name": "Changed", "expected_revision": 1}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_duplicate_review_is_payload_bound_and_confirmation_creates(self):
        Sponsor.objects.create(sponsor_type=SponsorType.INDIVIDUAL, first_name="Ada", last_name="Lovelace", individual_email="ada@example.com")
        self.client.force_authenticate(self.admin)
        payload = {"sponsor_type": "INDIVIDUAL", "first_name": "Ada", "last_name": "Lovelace"}
        response = self.client.post(self.url, payload, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "DUPLICATE_REVIEW_REQUIRED")
        response = self.client.post(self.url, {**payload, "confirm_distinct": True, "duplicate_confirmation": response.data["confirmation_token"]}, format="json")
        self.assertEqual(response.status_code, 201)

    def test_revision_conflict_and_archive_blocker(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Blocked Sponsor")
        SponsorshipArrangement.objects.create(sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE, contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.DRAFT)
        self.client.force_authenticate(self.admin)
        response = self.client.post(f"{self.url}{sponsor.pk}/lifecycle/", {"action": "archive", "expected_revision": 1, "justification": "No longer needed"}, format="json")
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(f"{self.url}{sponsor.pk}/", {"organization_name": "New Name", "expected_revision": 9}, format="json")
        self.assertEqual(response.status_code, 409)

    def test_directory_filters_archived_and_classification_is_derived(self):
        Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Prospective")
        archived = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Archived", is_archived=True)
        self.client.force_authenticate(self.viewer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["display_name"] for item in response.data["results"]], ["Prospective"])
        self.assertEqual(response.data["results"][0]["classification"], "PROSPECTIVE")
        self.assertFalse(any(item["id"] == archived.pk for item in response.data["results"]))
