from django.test import TestCase
from unittest.mock import patch
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from people.models import Person
from events.models import Event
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

    def test_activity_projects_owned_arrangement_context_reason_and_actor_name(self):
        event = Event.objects.create(name="Activity Event")
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Activity Sponsor")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        AuditEvent.objects.create(
            actor_user=self.admin, action=AuditEvent.Action.EVENT_UPDATED,
            entity_type="EventRecognitionSuppression", entity_id="99",
            metadata={"operation": "RECOGNITION_SUPPRESSION_UPDATED", "sponsor_id": sponsor.pk,
                      "arrangement_id": arrangement.pk, "event_id": event.pk,
                      "reason": "Sponsor requested privacy", "status_before": "VISIBLE", "status_after": "HIDDEN"},
        )
        self.client.force_authenticate(self.admin)
        response = self.client.get(f"{self.url}{sponsor.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        item = response.data["results"][0]
        self.assertEqual(item["actor"]["display_name"], "Sponsor Admin")
        self.assertEqual(item["reason"], "Sponsor requested privacy")
        self.assertEqual(item["context"]["event_name"], "Activity Event")
        self.assertEqual(item["status_after"], "HIDDEN")

    def test_viewer_activity_redacts_changed_field_names_and_reason(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Viewer Activity Sponsor")
        AuditEvent.objects.create(
            actor_user=self.admin, action=AuditEvent.Action.EVENT_UPDATED,
            entity_type="Sponsor", entity_id=str(sponsor.pk),
            changes={"agreed_amount": {"changed": True}},
            metadata={"operation": "SPONSOR_UPDATED", "fields": ["agreed_amount"], "reason": "Private reason"},
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"{self.url}{sponsor.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        item = response.data["results"][0]
        self.assertEqual(item["changes"], {})
        self.assertIsNone(item["reason"])
        self.assertEqual(item["metadata"], {"operation": "SPONSOR_UPDATED"})

    def test_sensitive_sponsor_responses_are_private_and_not_cached(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Header Org")
        self.client.force_authenticate(self.admin)
        responses = [
            self.client.get(self.url),
            self.client.get(f"{self.url}{sponsor.pk}/"),
            self.client.get(f"{self.url}{sponsor.pk}/activity/"),
            self.client.post(self.url, {"sponsor_type": "ORGANIZATION", "organization_name": "Header New"}, format="json"),
        ]
        for response in responses:
            self.assertEqual(response["Cache-Control"], "private, no-store")
            self.assertEqual(response["Pragma"], "no-cache")

    def test_denied_mutation_is_audited_once_with_safe_metadata(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Protected Org")
        self.client.force_authenticate(self.viewer)
        before = AuditEvent.objects.filter(entity_type="SponsorAuthorization").count()
        response = self.client.patch(f"{self.url}{sponsor.pk}/", {"organization_name": "Changed", "expected_revision": 1}, format="json")
        self.assertEqual(response.status_code, 403)
        denied = AuditEvent.objects.filter(entity_type="SponsorAuthorization").order_by("-id").first()
        self.assertEqual(AuditEvent.objects.filter(entity_type="SponsorAuthorization").count(), before + 1)
        self.assertEqual(denied.metadata["outcome"], "DENIED")
        self.assertEqual(denied.metadata["reason_code"], "SPONSOR_MANAGEMENT_REQUIRED")
        self.assertNotIn("Changed", str(denied.metadata))
        self.assertNotIn("organization_name", str(denied.metadata))
        self.assertEqual(Sponsor.objects.get(pk=sponsor.pk).organization_name, "Protected Org")

    @patch("sponsors.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_audit_failure_does_not_grant_denied_access(self, _record_audit):
        self.client.force_authenticate(self.viewer)
        response = self.client.post(self.url, {"sponsor_type": "ORGANIZATION", "organization_name": "Denied Org"}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Sponsor.objects.filter(organization_name="Denied Org").exists())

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

    def test_organization_website_domain_is_duplicate_signal(self):
        Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Existing Org", website_url="https://www.example.org/about")
        self.client.force_authenticate(self.admin)
        response = self.client.post(self.url, {"sponsor_type": "ORGANIZATION", "organization_name": "Different Name", "website_url": "https://example.org/new"}, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertIn("website_domain", response.data["candidates"][0]["match_basis"])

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
