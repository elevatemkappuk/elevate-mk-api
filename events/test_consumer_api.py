from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from events.models import Event, EventCategory, EventSeries, EventSpeaker, Speaker
from memberships.models import Membership


class ConsumerEventApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = timezone.now()
        self.public_event = Event.objects.create(
            name="Public event",
            short_description="Public summary",
            start_at=self.now + timedelta(days=3),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        self.members_event = Event.objects.create(
            name="Members event",
            start_at=self.now + timedelta(days=4),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.MEMBERS_ONLY,
        )
        self.unpublished_event = Event.objects.create(
            name="Draft event",
            start_at=self.now + timedelta(days=5),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.UNPUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        self.member = get_user_model().objects.create_user(
            email="member@example.com",
            password="test-pass-123",
            person_first_name="Active",
            person_last_name="Member",
        )
        Membership.objects.create(
            person=self.member.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )

    def test_anonymous_list_contains_only_published_public_events(self):
        response = self.client.get("/api/v1/community/events/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("Authorization", response["Vary"])
        ids = {item["public_id"] for item in response.data["results"]}
        self.assertIn(str(self.public_event.public_id), ids)
        self.assertNotIn(str(self.members_event.public_id), ids)
        self.assertNotIn(str(self.unpublished_event.public_id), ids)

    def test_member_can_read_members_only_event(self):
        self.client.force_authenticate(user=self.member)

        response = self.client.get(f"/api/v1/community/events/{self.members_event.public_id}/")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["name"], "Members event")
        self.assertNotIn("membership_required", response.data)
        self.assertIn("speakers", response.data)
        self.assertIn("sponsors", response.data)

    def test_community_session_can_read_members_only_event(self):
        self.client.force_login(self.member)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.member.auth_version
        session.save()

        response = self.client.get(f"/api/v1/community/events/{self.members_event.public_id}/")

        self.assertEqual(response.status_code, 200)

    def test_recognized_session_and_bearer_credentials_are_rejected_together(self):
        self.client.force_login(self.member)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.member.auth_version
        session.save()

        response = self.client.get(
            f"/api/v1/community/events/{self.public_event.public_id}/",
            HTTP_AUTHORIZATION="Bearer deliberately-invalid-token",
        )

        self.assertEqual(response.status_code, 401)

    def test_anonymous_member_event_detail_is_not_enumerable(self):
        response = self.client.get(f"/api/v1/community/events/{self.members_event.public_id}/")

        self.assertEqual(response.status_code, 404)

    def test_consumer_projection_does_not_expose_crm_fields(self):
        response = self.client.get(f"/api/v1/community/events/{self.public_event.public_id}/")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("publication_status", response.data)
        self.assertNotIn("online_join_url", response.data)
        self.assertNotIn("created_by", response.data)
        self.assertNotIn("tags", response.data)

    @override_settings(CANONICAL_EVENT_ORIGIN="https://community.example")
    def test_event_detail_exposes_configured_canonical_https_url(self):
        response = self.client.get(f"/api/v1/community/events/{self.public_event.public_id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["canonical_url"],
            f"https://community.example/community/events/{self.public_event.public_id}/",
        )

    def test_event_detail_uses_explicit_content_sections_and_excludes_online_credentials(self):
        self.public_event.online_join_url = "https://meeting.invalid/private"
        self.public_event.online_access_instructions = "secret instructions"
        self.public_event.save(update_fields=["online_join_url", "online_access_instructions"])

        response = self.client.get(f"/api/v1/community/events/{self.public_event.public_id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["media"], [])
        self.assertEqual(response.data["speakers"], [])
        self.assertEqual(response.data["sponsors"], [])
        self.assertIsNone(response.data["agenda"])
        self.assertIsNone(response.data["online"])
        self.assertNotIn("online_join_url", response.data)

    def test_event_detail_with_public_speaker_projection_returns_uuid_content(self):
        speaker = Speaker.objects.create(
            first_name="Ada",
            last_name="Lovelace",
            consumer_visibility_enabled=True,
        )
        EventSpeaker.objects.create(event=self.public_event, speaker=speaker)

        response = self.client.get(f"/api/v1/community/events/{self.public_event.public_id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["speakers"][0]["public_id"], str(speaker.public_id))

    def test_related_resource_routes_fail_closed_for_ineligible_identifiers(self):
        self.assertEqual(self.client.get("/api/v1/community/event-series/00000000-0000-0000-0000-000000000000/").status_code, 404)
        self.assertEqual(self.client.get("/api/v1/community/speakers/999999/").status_code, 404)
        self.assertEqual(self.client.get("/api/v1/community/sponsors/999999/").status_code, 404)

    def test_default_discovery_is_upcoming_and_classifies_results(self):
        past = Event.objects.create(
            name="Past public event",
            start_at=self.now - timedelta(days=3),
            end_at=self.now - timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        ongoing = Event.objects.create(
            name="Ongoing public event",
            start_at=self.now - timedelta(hours=1),
            end_at=self.now + timedelta(hours=1),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )

        response = self.client.get("/api/v1/community/events/")

        self.assertEqual(response.status_code, 200)
        ids = {item["public_id"] for item in response.data["results"]}
        self.assertNotIn(str(past.public_id), ids)
        self.assertNotIn(str(ongoing.public_id), ids)
        self.assertEqual(response.data["results"][0]["lifecycle"], "upcoming")

        past_response = self.client.get("/api/v1/community/events/", {"lifecycle": "past"})
        self.assertEqual(past_response.status_code, 200)
        self.assertEqual(past_response.data["results"][0]["lifecycle"], "past")
        self.assertIn(str(past.public_id), {item["public_id"] for item in past_response.data["results"]})

        ongoing_response = self.client.get("/api/v1/community/events/", {"lifecycle": "ongoing"})
        self.assertEqual(ongoing_response.status_code, 200)
        self.assertIn(str(ongoing.public_id), {item["public_id"] for item in ongoing_response.data["results"]})

    def test_cancelled_and_postponed_events_remain_discoverable_but_not_next(self):
        self.public_event.status = Event.Status.COMPLETED
        self.public_event.save(update_fields=["status"])
        cancelled = Event.objects.create(
            name="Cancelled public event",
            start_at=self.now + timedelta(hours=1),
            timezone="Europe/London",
            status=Event.Status.CANCELLED,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        postponed = Event.objects.create(
            name="Postponed public event",
            start_at=self.now + timedelta(hours=2),
            timezone="Europe/London",
            status=Event.Status.POSTPONED,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        eligible = Event.objects.create(
            name="Eligible next event",
            start_at=self.now + timedelta(days=1),
            timezone="Europe/London",
            status=Event.Status.SCHEDULED,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        Event.objects.create(
            name="Later eligible next event",
            start_at=self.now + timedelta(days=2),
            timezone="Europe/London",
            status=Event.Status.SCHEDULED,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )

        response = self.client.get("/api/v1/community/events/", {"status": "CANCELLED"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["public_id"], str(cancelled.public_id))

        next_response = self.client.get("/api/v1/community/events/", {"next_event": "true"})
        self.assertEqual(next_response.status_code, 200)
        self.assertEqual(next_response.data["count"], 1)
        self.assertEqual(next_response.data["results"][0]["public_id"], str(eligible.public_id))
        self.assertNotEqual(next_response.data["results"][0]["public_id"], str(postponed.public_id))

    def test_approved_filters_are_composed_without_exposing_members_events(self):
        # The taxonomy migration intentionally seeds the canonical Networking
        # category in every test database. Use a test-owned category instead of
        # colliding with that production seed.
        category = EventCategory.objects.create(name="Consumer networking", slug="consumer-networking")
        series = EventSeries.objects.create(
            title="Networking series",
            first_start_at=self.now + timedelta(days=2),
            timezone="Europe/London",
            recurrence_rule='{"frequency": "WEEKLY"}',
        )
        target = Event.objects.create(
            name="Networking breakfast",
            short_description="Milton Keynes networking",
            start_at=self.now + timedelta(days=2),
            timezone="Europe/London",
            location_name="Milton Keynes",
            format=Event.Format.ONLINE,
            category=category,
            series=series,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )

        response = self.client.get(
            "/api/v1/community/events/",
            {
                "q": "networking",
                "from_date": (self.now + timedelta(days=1)).date().isoformat(),
                "to_date": (self.now + timedelta(days=3)).date().isoformat(),
                "category": str(category.pk),
                "format": Event.Format.ONLINE,
                "location": "Milton",
                "audience": Event.Visibility.PUBLIC,
                "series": str(series.public_id),
            },
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["public_id"] for item in response.data["results"]], [str(target.public_id)])

        member_only = self.client.get(
            "/api/v1/community/events/", {"audience": Event.Visibility.MEMBERS_ONLY}
        )
        self.assertEqual(member_only.status_code, 200)
        self.assertEqual(member_only.data["count"], 0)

    def test_discovery_rejects_unsupported_and_unbounded_query_values(self):
        unsupported = self.client.get("/api/v1/community/events/", {"featured": "true"})
        self.assertEqual(unsupported.status_code, 400)

        oversized = self.client.get("/api/v1/community/events/", {"page_size": "51"})
        self.assertEqual(oversized.status_code, 400)

        reversed_dates = self.client.get(
            "/api/v1/community/events/",
            {"from_date": "2027-01-02", "to_date": "2027-01-01"},
        )
        self.assertEqual(reversed_dates.status_code, 400)

    def test_member_next_event_can_include_members_only_event(self):
        member_next = Event.objects.create(
            name="Member next event",
            start_at=self.now + timedelta(hours=1),
            timezone="Europe/London",
            status=Event.Status.SCHEDULED,
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.MEMBERS_ONLY,
        )
        self.client.force_authenticate(user=self.member)

        response = self.client.get("/api/v1/community/events/", {"next_event": "true"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["public_id"], str(member_next.public_id))
