from datetime import datetime, timezone

from django.test import TestCase
from unittest.mock import patch
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from people.models import Person
from events.models import Event
from sponsors.models import (
    ArrangementScope, ArrangementStatus, ContributionType, ElevateCommitment,
    HistoricalEventSponsorRecognition, Sponsor, SponsorBranding, SponsorType,
    SponsorshipArrangement, SponsorshipContribution, EventSponsorRecognitionSnapshot,
)
from staff_access.models import StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


class SponsorAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(email="sponsor-admin@example.invalid", password="testpass123", person_first_name="Sponsor", person_last_name="Admin", person_record_type=Person.RecordType.STAFF)
        self.manager = User.objects.create_user(email="sponsor-manager@example.invalid", password="testpass123", person_first_name="Sponsor", person_last_name="Manager", person_record_type=Person.RecordType.STAFF)
        self.viewer = User.objects.create_user(email="sponsor-viewer@example.invalid", password="testpass123", person_first_name="Sponsor", person_last_name="Viewer", person_record_type=Person.RecordType.STAFF)
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        StaffRoleAssignment.objects.assign_role(user=self.manager, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=actor)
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
        event = Event.objects.create(name="Activity Event", start_at=datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc))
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

    def test_activity_projects_owned_related_records_with_text_audit_ids_and_paginates(self):
        event = Event.objects.create(name="Sponsor activity event", start_at=datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc))
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Activity owner")
        other = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Other owner")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.MIXED,
        )
        other_arrangement = SponsorshipArrangement.objects.create(
            sponsor=other, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        contribution = SponsorshipContribution.objects.create(arrangement=arrangement, description="Design support")
        commitment = ElevateCommitment.objects.create(arrangement=arrangement, description="Staff support")
        branding = SponsorBranding.objects.create(sponsor=sponsor, storage_object_key="branding/activity.png")
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=event,
            historical_cutoff_at=datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc),
            source_event_start_at=datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc),
            source_event_end_at=datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc),
            source_event_status="COMPLETED",
            source_event_updated_at=datetime(2026, 12, 9, 2, 15, tzinfo=timezone.utc),
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=event, sponsor=sponsor,
            historical_display_name="Activity owner", effective_at=snapshot.historical_cutoff_at,
            public_recognition_authorized=True,
        )
        audit_rows = [
            ("SponsorshipArrangement", str(arrangement.pk), {"operation": "SPONSOR_ARRANGEMENT_CREATED"}),
            ("SponsorshipContribution", str(contribution.pk), {"arrangement_id": arrangement.pk}),
            ("ElevateCommitment", str(commitment.pk), {"arrangement_id": arrangement.pk}),
            ("SponsorBranding", str(branding.pk), {"sponsor_id": sponsor.pk, "operation": "SPONSOR_BRANDING_UPLOADED"}),
            ("HistoricalEventSponsorRecognition", str(recognition.pk), {"operation": "HISTORICAL_RECOGNITION_CAPTURED"}),
            ("SponsorshipArrangement", str(other_arrangement.pk), {"operation": "SPONSOR_ARRANGEMENT_CREATED"}),
        ]
        for entity_type, entity_id, metadata in audit_rows:
            AuditEvent.objects.create(
                actor_user=self.admin, action=AuditEvent.Action.EVENT_UPDATED,
                entity_type=entity_type, entity_id=entity_id, metadata=metadata,
            )

        self.client.force_authenticate(self.admin)
        response = self.client.get(f"{self.url}{sponsor.pk}/activity/?page=1&page_size=25")
        self.assertEqual(response.status_code, 200, response.data)
        # The public activity projection intentionally omits raw audit entity
        # identifiers.  Count and safe context prove the owned rows were
        # included while the other Sponsor's arrangement was excluded.
        self.assertEqual(response.data["count"], len(audit_rows) - 1)
        self.assertTrue(all(item["context"]["event_id"] == event.pk for item in response.data["results"] if item["context"]))

        paged = self.client.get(f"{self.url}{sponsor.pk}/activity/?page=1&page_size=2")
        self.assertEqual(paged.status_code, 200)
        self.assertEqual(paged.data["count"], len(audit_rows) - 1)
        self.assertEqual(len(paged.data["results"]), 2)

        self.client.force_authenticate(self.viewer)
        viewer = self.client.get(f"{self.url}{sponsor.pk}/activity/?page_size=25")
        self.assertEqual(viewer.status_code, 200)
        self.assertTrue(all(item["reason"] is None for item in viewer.data["results"]))

    def test_sponsor_activity_exposes_amendment_values_to_private_projection_only(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Amendment activity sponsor")
        self.client.force_authenticate(self.admin)
        created = self.client.post("/api/v1/sponsors/arrangements/", {
            "sponsor_id": sponsor.pk, "scope": "ORGANIZATION_WIDE",
            "contribution_type": "FINANCIAL", "agreement_summary": "Initial terms",
            "agreed_amount": "10000.00", "received_amount": "2000.00",
            "start_date": "2026-01-01",
        }, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        confirmed = self.client.post(
            f"/api/v1/sponsors/arrangements/{created.data['id']}/confirm/",
            {"expected_revision": created.data["revision"]}, format="json",
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        amended = self.client.post(
            f"/api/v1/sponsors/arrangements/{created.data['id']}/amend/",
            {
                "expected_revision": confirmed.data["revision"],
                "reason": "Updated sponsorship commitment",
                "agreement_summary": "Updated terms", "agreed_amount": "15000.00",
                "received_amount": "5000.00", "contribution_type": "FINANCIAL",
            }, format="json",
        )
        self.assertEqual(amended.status_code, 200, amended.data)

        activity = self.client.get(f"/api/v1/sponsors/{sponsor.pk}/activity/")
        self.assertEqual(activity.status_code, 200, activity.data)
        amendment = next(item for item in activity.data["results"] if item["metadata"].get("operation") == "SPONSOR_ARRANGEMENT_AMENDED")
        self.assertEqual(amendment["reason"], "Updated sponsorship commitment")
        self.assertEqual(amendment["changes"], {
            "agreement_summary": {"from": "Initial terms", "to": "Updated terms"},
            "agreed_amount": {"from": "10000.00", "to": "15000.00"},
            "received_amount": {"from": "2000.00", "to": "5000.00"},
        })

        self.client.force_authenticate(self.viewer)
        viewer_activity = self.client.get(f"/api/v1/sponsors/{sponsor.pk}/activity/")
        self.assertEqual(viewer_activity.status_code, 200, viewer_activity.data)
        viewer_amendment = next(item for item in viewer_activity.data["results"] if item["metadata"].get("operation") == "SPONSOR_ARRANGEMENT_AMENDED")
        self.assertIsNone(viewer_amendment["reason"])
        self.assertEqual(viewer_amendment["changes"], {})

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

    def test_role_revocation_denies_subsequent_protected_requests(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Revocation Sponsor")
        assignment = StaffRoleAssignment.objects.get(user=self.manager)
        self.client.force_authenticate(self.manager)
        self.assertEqual(self.client.get(f"{self.url}{sponsor.pk}/").status_code, 200)
        assignment.is_active = False
        assignment.revoked_at = datetime.now(timezone.utc)
        assignment.revoked_by = self.admin
        assignment.save(update_fields=["is_active", "revoked_at", "revoked_by", "updated_at"])
        response = self.client.get(f"{self.url}{sponsor.pk}/")
        self.assertEqual(response.status_code, 403)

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

    def test_archive_and_restore_activity_preserve_private_reason_and_redact_viewer(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Lifecycle audit sponsor")
        self.client.force_authenticate(self.admin)
        archived = self.client.post(f"{self.url}{sponsor.pk}/lifecycle/", {
            "action": "archive", "expected_revision": sponsor.revision,
            "justification": "Sponsor requested archival",
        }, format="json")
        self.assertEqual(archived.status_code, 200, archived.data)
        activity = self.client.get(f"{self.url}{sponsor.pk}/activity/")
        event = next(item for item in activity.data["results"] if item["metadata"].get("operation") == "EVENT_ARCHIVED")
        self.assertEqual(event["reason"], "Sponsor requested archival")
        self.assertEqual((event["status_before"], event["status_after"]), ("ACTIVE", "ARCHIVED"))
        self.assertEqual(event["changes"], {"is_archived": {"changed": True}})

        restored = self.client.post(f"{self.url}{sponsor.pk}/lifecycle/", {
            "action": "restore", "expected_revision": archived.data["revision"],
            "justification": "Sponsor is active again",
        }, format="json")
        self.assertEqual(restored.status_code, 200, restored.data)
        self.client.force_authenticate(self.viewer)
        viewer_activity = self.client.get(f"{self.url}{sponsor.pk}/activity/")
        self.assertEqual(viewer_activity.status_code, 200)
        for item in viewer_activity.data["results"]:
            if item["metadata"].get("operation") in {"EVENT_ARCHIVED", "EVENT_RESTORED"}:
                self.assertIsNone(item["reason"])
                self.assertIsNone(item["status_before"])
                self.assertIsNone(item["status_after"])

    @patch("sponsors.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_lifecycle_audit_failure_rolls_back_archival(self, _record_audit):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Rollback sponsor")
        self.client.force_authenticate(self.admin)
        with self.assertRaises(RuntimeError):
            self.client.post(f"{self.url}{sponsor.pk}/lifecycle/", {
                "action": "archive", "expected_revision": sponsor.revision,
                "justification": "Archive for rollback verification",
            }, format="json")
        sponsor.refresh_from_db()
        self.assertFalse(sponsor.is_archived)
        self.assertEqual(sponsor.revision, 1)
        self.assertFalse(AuditEvent.objects.filter(
            entity_type="Sponsor", entity_id=str(sponsor.pk), action=AuditEvent.Action.EVENT_ARCHIVED,
        ).exists())

    def test_directory_filters_archived_and_classification_is_derived(self):
        Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Prospective")
        archived = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Archived", is_archived=True)
        self.client.force_authenticate(self.viewer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["display_name"] for item in response.data["results"]], ["Prospective"])
        self.assertEqual(response.data["results"][0]["classification"], "PROSPECTIVE")
        self.assertFalse(any(item["id"] == archived.pk for item in response.data["results"]))
