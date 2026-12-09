from datetime import date, datetime, timezone
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from events.models import Event, EventSeries
from people.models import Person
from sponsors.models import (
    ArrangementScope, ArrangementStatus, ContributionType,
    EventRecognitionSuppression, EventSponsorRecognitionSnapshot, HistoricalEventSponsorRecognition,
    HistoricalEventSponsorshipSource, HistoricalSourceProvenance, Sponsor,
    SponsorType, SponsorshipArrangement,
)
from staff_access.models import CapabilityDefinition, StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


class RecognitionReadAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(email="recognition-admin@example.invalid", password="pass", person_first_name="Recognition", person_last_name="Admin", person_record_type=Person.RecordType.STAFF)
        self.viewer = User.objects.create_user(email="recognition-viewer@example.invalid", password="pass", person_first_name="Recognition", person_last_name="Viewer", person_record_type=Person.RecordType.STAFF)
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=actor)
        self.sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Read Sponsor")
        self.event = Event.objects.create(name="Read Event", start_at=datetime(2027, 1, 1, tzinfo=timezone.utc), timezone="UTC")
        self.arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=self.event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            publication_authorized=True, start_date=date(2026, 1, 1),
        )

    def test_contextual_read_is_deduplicated_and_no_store(self):
        SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/events/{self.event.pk}/sponsorships/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["sponsor"]["organization_name"], "Read Sponsor")
        self.assertNotIn("agreed_amount", response.data[0])

    def test_contextual_read_keeps_direct_draft_and_inherited_arrangements_independent(self):
        series = EventSeries.objects.create(
            title="Overlapping sponsorship series", timezone="UTC",
            first_start_at=datetime(2027, 1, 8, tzinfo=timezone.utc),
            generation_until=datetime(2027, 2, 1, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY"}',
        )
        event = Event.objects.create(
            name="Overlapping sponsorship event", series=series,
            start_at=datetime(2027, 1, 8, tzinfo=timezone.utc), timezone="UTC",
        )
        direct = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.DRAFT,
        )
        inherited = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            publication_authorized=True, start_date=date(2026, 1, 1),
        )

        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/events/{event.pk}/sponsorships/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(
            {item["id"] for item in response.data[0]["arrangements"]},
            {direct.pk, inherited.pk},
        )
        self.assertEqual(
            {item["status"] for item in response.data[0]["arrangements"]},
            {ArrangementStatus.DRAFT, ArrangementStatus.CONFIRMED},
        )
        self.assertTrue(response.data[0]["recognition_authorized"])

    def test_direct_event_recognition_can_be_hidden_and_restored_but_not_excluded(self):
        self.client.force_authenticate(self.admin)
        self.arrangement.revision = 7
        self.arrangement.save(update_fields=["revision"])
        url = f"/api/v1/events/{self.event.pk}/sponsorship-arrangements/{self.arrangement.pk}/suppression/"
        hidden = self.client.post(url, {"expected_revision": 7, "reason": "Hide for this Event."}, format="json")
        self.assertEqual(hidden.status_code, 200)
        self.assertTrue(hidden.data["is_active"])
        self.assertTrue(EventRecognitionSuppression.objects.get(arrangement=self.arrangement, event=self.event).is_active)
        contextual = self.client.get(f"/api/v1/events/{self.event.pk}/sponsorships/")
        self.assertEqual(contextual.data[0]["arrangements"][0]["suppression_revision"], 1)
        restored = self.client.post(f"{url}restore/", {"expected_revision": 1, "reason": "Restore for this Event."}, format="json")
        self.assertEqual(restored.status_code, 200)
        self.assertFalse(restored.data["is_active"])
        self.assertFalse(EventRecognitionSuppression.objects.get(arrangement=self.arrangement, event=self.event).is_active)
        contextual_after_restore = self.client.get(f"/api/v1/events/{self.event.pk}/sponsorships/")
        self.assertEqual(contextual_after_restore.data[0]["arrangements"][0]["suppression_revision"], 2)
        exclusion = self.client.post(
            f"/api/v1/events/{self.event.pk}/sponsorship-arrangements/{self.arrangement.pk}/exclusion/",
            {"expected_revision": 1, "reason": "This is not an inherited relationship."}, format="json",
        )
        self.assertEqual(exclusion.status_code, 400)
        self.assertIn("arrangement", exclusion.data)

    def test_suppression_rejects_an_unrelated_arrangement(self):
        other_event = Event.objects.create(name="Other Event", start_at=datetime(2027, 2, 1, tzinfo=timezone.utc), timezone="UTC")
        unrelated = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=other_event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            f"/api/v1/events/{self.event.pk}/sponsorship-arrangements/{unrelated.pk}/suppression/",
            {"expected_revision": 1, "reason": "Should not be accepted."}, format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("arrangement", response.data)

    def test_source_specific_hiding_preserves_independent_recognition_until_both_sources_are_hidden(self):
        series = EventSeries.objects.create(
            title="Independent recognition series", timezone="UTC",
            first_start_at=datetime(2027, 1, 8, tzinfo=timezone.utc),
            generation_until=datetime(2027, 2, 1, tzinfo=timezone.utc),
            recurrence_rule='{"frequency":"WEEKLY"}',
        )
        event = Event.objects.create(
            name="Independent recognition event", series=series,
            start_at=datetime(2027, 1, 8, tzinfo=timezone.utc), timezone="UTC",
        )
        direct = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            publication_authorized=True, start_date=date(2026, 1, 1),
        )
        inherited = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            publication_authorized=True, start_date=date(2026, 1, 1),
        )
        self.client.force_authenticate(self.admin)
        base = f"/api/v1/events/{event.pk}/sponsorship-arrangements"

        inherited_hidden = self.client.post(
            f"{base}/{inherited.pk}/suppression/",
            {"expected_revision": 1, "reason": "Hide inherited source for this Event."}, format="json",
        )
        self.assertEqual(inherited_hidden.status_code, 200)
        contextual = self.client.get(f"/api/v1/events/{event.pk}/sponsorships/")
        self.assertTrue(contextual.data[0]["recognition_authorized"])

        direct_hidden = self.client.post(
            f"{base}/{direct.pk}/suppression/",
            {"expected_revision": 1, "reason": "Hide direct source for this Event."}, format="json",
        )
        self.assertEqual(direct_hidden.status_code, 200)
        contextual = self.client.get(f"/api/v1/events/{event.pk}/sponsorships/")
        self.assertFalse(contextual.data[0]["recognition_authorized"])

        restored = self.client.post(
            f"{base}/{direct.pk}/suppression/restore/",
            {"expected_revision": direct_hidden.data["revision"], "reason": "Restore direct source."}, format="json",
        )
        self.assertEqual(restored.status_code, 200)
        contextual = self.client.get(f"/api/v1/events/{event.pk}/sponsorships/")
        self.assertTrue(contextual.data[0]["recognition_authorized"])

    def test_draft_arrangement_never_authorises_public_recognition(self):
        event = Event.objects.create(name="Draft recognition event", start_at=datetime(2027, 1, 2, tzinfo=timezone.utc), timezone="UTC")
        draft = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.DRAFT,
            publication_authorized=True, start_date=date(2026, 1, 1),
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/events/{event.pk}/sponsorships/")
        self.assertEqual(response.status_code, 200)
        arrangements = response.data[0]["arrangements"]
        self.assertEqual([item["id"] for item in arrangements if item["id"] == draft.pk], [draft.pk])
        self.assertTrue(any(item["id"] == draft.pk for item in arrangements))
        self.assertFalse(response.data[0]["recognition_authorized"])

    def test_inherited_hide_restore_and_exclude_reinstate_use_relationship_revisions(self):
        series = EventSeries.objects.create(
            title="Recognition series", timezone="UTC", first_start_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
            generation_until=datetime(2027, 2, 1, tzinfo=timezone.utc), recurrence_rule='{"frequency":"WEEKLY"}',
        )
        event = Event.objects.create(name="Series event", series=series, start_at=datetime(2027, 1, 8, tzinfo=timezone.utc), timezone="UTC")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        self.client.force_authenticate(self.admin)
        base = f"/api/v1/events/{event.pk}/sponsorship-arrangements/{arrangement.pk}"
        hidden = self.client.post(f"{base}/suppression/", {"expected_revision": 1, "reason": "Hide once."}, format="json")
        self.assertEqual(hidden.status_code, 200)
        restored = self.client.post(f"{base}/suppression/restore/", {"expected_revision": hidden.data["revision"], "reason": "Restore once."}, format="json")
        self.assertEqual(restored.status_code, 200)
        excluded = self.client.post(f"{base}/exclusion/", {"expected_revision": 1, "reason": "Exclude once."}, format="json")
        self.assertEqual(excluded.status_code, 200)
        reinstated = self.client.post(f"{base}/exclusion/restore/", {"expected_revision": excluded.data["revision"], "reason": "Reinstate once."}, format="json")
        self.assertEqual(reinstated.status_code, 200)

    def test_historical_read_is_paginated_and_viewer_safe(self):
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.SCHEDULED,
            source_event_updated_at=self.event.updated_at,
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Historical Read Sponsor", effective_at=self.event.start_at,
            historical_branding_storage_object_key="opaque:branding",
        )
        HistoricalEventSponsorshipSource.objects.create(
            recognition=recognition, arrangement=self.arrangement,
            provenance=HistoricalSourceProvenance.DIRECT,
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get("/api/v1/historical-sponsor-recognitions/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("results", response.data)
        self.assertEqual(response.data["results"][0]["historical_display_name"], "Historical Read Sponsor")
        self.assertTrue(response.data["results"][0]["historical_branding_available"])
        self.assertIsNone(response.data["results"][0]["historical_branding_preview_url"])
        self.assertEqual(response.data["results"][0]["event_timezone"], "UTC")
        self.assertIsNone(response.data["results"][0]["event_end_at"])
        self.assertIsNone(response.data["results"][0]["completion_recorded_at"])
        self.assertNotIn("storage_object_key", response.data["results"][0])

    def test_viewer_cannot_receive_admin_correction_action(self):
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.SCHEDULED,
            source_event_updated_at=self.event.updated_at,
        )
        HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Historical Read Sponsor", effective_at=self.event.start_at,
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get("/api/v1/historical-sponsor-recognitions/")
        self.assertEqual(response.data["results"][0]["available_actions"], [])

    def test_manager_actions_are_projected_from_historical_recognition_state(self):
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.SCHEDULED,
            source_event_updated_at=self.event.updated_at,
        )
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Action projection sponsor", effective_at=self.event.start_at,
        )
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/v1/historical-sponsor-recognitions/")
        self.assertEqual(response.data["results"][0]["available_actions"], ["withdraw", "retrospective"])

        HistoricalEventSponsorRecognition.objects.filter(pk=recognition.pk).update(public_recognition_authorized=True)
        response = self.client.get("/api/v1/historical-sponsor-recognitions/")
        self.assertEqual(response.data["results"][0]["available_actions"], ["withdraw", "correct"])

        HistoricalEventSponsorRecognition.objects.filter(pk=recognition.pk).update(public_recognition_authorized=False, recognition_withdrawn=True)
        response = self.client.get("/api/v1/historical-sponsor-recognitions/")
        self.assertEqual(response.data["results"][0]["available_actions"], ["retrospective", "correct"])

    def test_arrangement_public_recognition_is_revision_protected_and_manager_only(self):
        self.client.force_authenticate(self.viewer)
        denied = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/public-recognition/withdraw/",
            {"expected_revision": self.arrangement.revision, "justification": "No longer approved."},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)
        self.client.force_authenticate(self.admin)
        stale = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/public-recognition/withdraw/",
            {"expected_revision": self.arrangement.revision + 1, "justification": "No longer approved."},
            format="json",
        )
        self.assertEqual(stale.status_code, 409)
        withdrawn = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/public-recognition/withdraw/",
            {"expected_revision": self.arrangement.revision, "justification": "No longer approved."},
            format="json",
        )
        self.assertEqual(withdrawn.status_code, 200)
        self.assertEqual(withdrawn.data["recognition_count"], 0)
        detail = self.client.get(f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/")
        self.assertEqual(detail.data["recognition_status"], "PRIVATE")
        self.assertEqual(detail.data["available_recognition_actions"], ["AUTHORISE"])

    @patch("sponsors.recognition_views.user_has_capability")
    def test_event_recognition_mutation_requires_events_read(self, has_capability):
        has_capability.side_effect = lambda user, capability, request=None: capability != CapabilityDefinition.EVENTS_READ
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            f"/api/v1/events/{self.event.pk}/sponsorship-arrangements/{self.arrangement.pk}/exclusion/",
            {"expected_revision": 1, "reason": "No public recognition for this Event."},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.arrangement.event_exclusions.filter(is_active=True).exists())
