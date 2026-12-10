from datetime import date, datetime, timedelta, timezone

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from events.models import Event, EventSeries
from people.models import Person
from accounts.models import User
from sponsors.models import (
    ArrangementScope, ArrangementStatus, ContributionType,
    EventSponsorRecognitionSnapshot, HistoricalEventSponsorRecognition,
    Sponsor, SponsorType, SponsorshipArrangement,
)


@override_settings(PUBLIC_SPONSOR_RECOGNITION_API_ENABLED=True)
class PublicSponsorRecognitionAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION,
            organization_name="Public Sponsor",
            description="A public-safe description.",
            website_url="https://public.example.invalid",
            organization_representative_name="Private Representative",
            organization_contact_email="private@example.invalid",
        )
        self.other = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION,
            organization_name="Other Sponsor",
        )
        self.event = Event.objects.create(
            name="Public Event", public_id="11111111-1111-4111-8111-111111111111",
            start_at=datetime(2027, 1, 1, tzinfo=timezone.utc), timezone="UTC",
            visibility=Event.Visibility.PUBLIC,
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        self.arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT, event=self.event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=True,
            start_date=date(2026, 1, 1), agreement_summary="Private commercial term",
        )

    def test_event_response_is_public_allowlisted_and_cached(self):
        response = self.client.get(f"/api/v1/public/events/{self.event.public_id}/sponsors/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.data["results"][0]["display_name"], "Public Sponsor")
        self.assertEqual(response.data["results"][0]["website_url"], "https://public.example.invalid")
        self.assertIsNone(response.data["results"][0]["linkedin_url"])
        self.assertNotIn("organization_representative_name", response.data["results"][0])
        self.assertNotIn("agreement_summary", response.data["results"][0])
        self.assertNotIn("revision", response.data["results"][0])

    def test_event_logo_route_rejects_a_sponsor_without_an_event_arrangement(self):
        response = self.client.get(
            f"/api/v1/public/events/{self.event.public_id}/sponsors/{self.other.pk}/logo/"
        )
        self.assertEqual(response.status_code, 404)

    def test_unpublished_event_is_not_enumerable(self):
        self.event.publication_status = Event.PublicationStatus.UNPUBLISHED
        self.event.save(update_fields=["publication_status"])
        response = self.client.get(f"/api/v1/public/events/{self.event.public_id}/sponsors/")
        self.assertEqual(response.status_code, 404)

    def test_public_surface_is_disabled_by_default(self):
        with self.settings(PUBLIC_SPONSOR_RECOGNITION_API_ENABLED=False):
            response = self.client.get(f"/api/v1/public/events/{self.event.public_id}/sponsors/")
        self.assertEqual(response.status_code, 404)

    def test_organization_wide_recognition_is_deduplicated(self):
        SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=True,
            start_date=date(2026, 1, 1),
        )
        SponsorshipArrangement.objects.create(
            sponsor=self.other, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=False,
            start_date=date(2026, 1, 1),
        )
        response = self.client.get("/api/v1/public/sponsor-recognition/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["display_name"] for row in response.data["results"]], ["Public Sponsor"])

    def test_paginated_recognition_order_keeps_global_position(self):
        SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=True,
            start_date=date(2026, 1, 1),
        )
        second = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Second Sponsor")
        SponsorshipArrangement.objects.create(
            sponsor=second, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=True,
            start_date=date(2026, 1, 1),
        )
        response = self.client.get("/api/v1/public/sponsor-recognition/?page_size=1&page=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["recognition_order"], 2)

    def test_series_recognition_uses_public_series_and_approved_arrangement(self):
        series = EventSeries.objects.create(
            title="Public Series", public_id="22222222-2222-4222-8222-222222222222",
            first_start_at=datetime(2027, 1, 1, tzinfo=timezone.utc), timezone="UTC",
            recurrence_rule='{"frequency":"WEEKLY","interval":1}',
            generation_mode=EventSeries.GenerationMode.FINITE,
            generation_until=datetime(2027, 12, 31, tzinfo=timezone.utc),
            visibility=Event.Visibility.PUBLIC,
        )
        SponsorshipArrangement.objects.create(
            sponsor=self.sponsor, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED, publication_authorized=True,
            start_date=date(2026, 1, 1),
        )
        response = self.client.get(f"/api/v1/public/event-series/{series.public_id}/sponsors/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)

    def test_historical_response_preserves_snapshot_name(self):
        self.event.status = Event.Status.COMPLETED
        self.event.save(update_fields=["status"])
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.COMPLETED,
            source_event_updated_at=self.event.updated_at,
        )
        HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Historical Public Name",
            public_recognition_authorized=True, effective_at=self.event.start_at,
        )
        response = self.client.get(f"/api/v1/public/events/{self.event.public_id}/historical-sponsors/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["display_name"], "Historical Public Name")

    def test_withdrawn_historical_recognition_is_not_public(self):
        self.event.status = Event.Status.COMPLETED
        self.event.save(update_fields=["status"])
        snapshot = EventSponsorRecognitionSnapshot.objects.create(
            event=self.event, historical_cutoff_at=self.event.start_at,
            source_event_start_at=self.event.start_at, source_event_status=Event.Status.COMPLETED,
            source_event_updated_at=self.event.updated_at,
        )
        HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot, event=self.event, sponsor=self.sponsor,
            historical_display_name="Withdrawn Name", public_recognition_authorized=True,
            recognition_withdrawn=True, effective_at=self.event.start_at,
        )
        response = self.client.get(f"/api/v1/public/events/{self.event.public_id}/historical-sponsors/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"], [])
