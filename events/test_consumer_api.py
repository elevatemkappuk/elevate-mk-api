from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from events.models import Event
from memberships.models import Membership


class ConsumerEventApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        now = timezone.now()
        self.public_event = Event.objects.create(
            name="Public event",
            short_description="Public summary",
            start_at=now + timedelta(days=3),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        self.members_event = Event.objects.create(
            name="Members event",
            start_at=now + timedelta(days=4),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.MEMBERS_ONLY,
        )
        self.unpublished_event = Event.objects.create(
            name="Draft event",
            start_at=now + timedelta(days=5),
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

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["name"], "Members event")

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
