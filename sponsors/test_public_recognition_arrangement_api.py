from datetime import date, datetime, timezone

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from config.test_utils import test_actor
from events.models import Event
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ContributionType,
    EventSponsorRecognitionSnapshot,
    HistoricalEventSponsorRecognition,
    HistoricalEventSponsorshipSource,
    HistoricalSourceProvenance,
    Sponsor,
    SponsorType,
    SponsorshipArrangement,
)


class ArrangementPublicRecognitionAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        assigner = test_actor()
        self.manager = User.objects.create_user(
            email="recognition-manager@example.invalid", password="pass",
            person_first_name="Recognition", person_last_name="Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer = User.objects.create_user(
            email="recognition-viewer@example.invalid", password="pass",
            person_first_name="Recognition", person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.manager, role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER), assigned_by=assigner,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=assigner,
        )
        self.sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION, organization_name="Captured Sponsor",
        )
        self.event = Event.objects.create(
            name="Captured Event", start_at=datetime(2027, 1, 1, tzinfo=timezone.utc), timezone="UTC",
        )
        self.arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=self.event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.SCHEDULED,
            source_event_updated_at=self.event.updated_at,
        )
        self.recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Captured Sponsor", effective_at=self.event.start_at,
        )
        HistoricalEventSponsorshipSource.objects.create(
            recognition=self.recognition, arrangement=self.arrangement,
            provenance=HistoricalSourceProvenance.DIRECT,
        )

    def url(self, action):
        return f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/public-recognition/{action}/"

    def test_manager_authorizes_captured_facts_and_activity_is_arrangement_scoped(self):
        self.client.force_authenticate(self.manager)
        response = self.client.post(
            self.url("authorize"),
            {"expected_revision": 1, "justification": "Evidence reviewed by Sponsor Manager."},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["operation"], "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED")
        self.assertEqual(response.data["revision"], 2)
        self.assertEqual(response.data["arrangement"]["recognition_status"], "AUTHORISED")
        self.assertEqual(response.data["arrangement"]["available_recognition_actions"], ["WITHDRAW"])
        self.recognition.refresh_from_db()
        self.arrangement.refresh_from_db()
        self.assertTrue(self.arrangement.publication_authorized)
        self.assertTrue(self.recognition.public_recognition_authorized)
        contextual = self.client.get(f"/api/v1/events/{self.event.pk}/sponsorships/")
        self.assertEqual(contextual.status_code, 200)
        self.assertTrue(contextual.data[0]["recognition_authorized"])
        self.assertFalse(self.recognition.recognition_withdrawn)
        self.assertTrue(AuditEvent.objects.filter(
            entity_type="SponsorshipArrangement", entity_id=str(self.arrangement.pk),
            metadata__operation="SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED",
        ).exists())

        activity = self.client.get(f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/activity/")
        self.assertEqual(activity.status_code, 200)
        self.assertTrue(any(
            item["label"] == "Public recognition authorised" for item in activity.data["results"]
        ))
        detail = self.client.get(f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["recognition_status"], "AUTHORISED")
        self.assertEqual(detail.data["available_recognition_actions"], ["WITHDRAW"])

    def test_withdraw_requires_current_arrangement_revision(self):
        self.client.force_authenticate(self.manager)
        self.client.post(
            self.url("authorize"),
            {"expected_revision": 1, "justification": "Evidence reviewed."}, format="json",
        )
        response = self.client.post(
            self.url("withdraw"),
            {"expected_revision": 2, "justification": "Recognition withdrawal approved."}, format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["arrangement"]["recognition_status"], "PRIVATE")
        self.assertEqual(response.data["arrangement"]["available_recognition_actions"], ["AUTHORISE"])
        self.recognition.refresh_from_db()
        self.arrangement.refresh_from_db()
        self.assertFalse(self.arrangement.publication_authorized)
        self.assertFalse(self.recognition.public_recognition_authorized)
        self.assertTrue(self.recognition.recognition_withdrawn)

        stale = self.client.post(
            self.url("authorize"),
            {"expected_revision": 2, "justification": "Stale retry."}, format="json",
        )
        self.assertEqual(stale.status_code, 409)

    def test_viewer_cannot_authorize_and_pre_capture_authorization_is_allowed(self):
        self.client.force_authenticate(self.viewer)
        denied = self.client.post(
            self.url("authorize"),
            {"expected_revision": 1, "justification": "Not permitted."}, format="json",
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(self.manager)
        missing_arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=self.event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        missing = self.client.post(
            f"/api/v1/sponsors/arrangements/{missing_arrangement.pk}/public-recognition/authorize/",
            {"expected_revision": 1, "justification": "No captured facts."}, format="json",
        )
        self.assertEqual(missing.status_code, 200)
        missing_arrangement.refresh_from_db()
        self.assertTrue(missing_arrangement.publication_authorized)
        self.assertFalse(HistoricalEventSponsorRecognition.objects.get(pk=self.recognition.pk).public_recognition_authorized)

