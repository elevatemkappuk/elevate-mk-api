from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from events.models import Event, EventParticipation, EventRegistrationConfig
from memberships.models import Membership


class CommunityMyEventsApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = timezone.now()
        self.user = get_user_model().objects.create_user(
            email="my-events@example.com", password="test-pass-123",
            person_first_name="My", person_last_name="Events",
            person_primary_email="my-events@example.com",
        )
        Membership.objects.create(
            person=self.user.person, status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(), membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )

    def community_session(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()

    def participation(self, *, name, start_at, end_at=None, lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED, status=EventParticipation.Status.REGISTERED, method=EventParticipation.RegistrationMethod.NATIVE, event_status=Event.Status.SCHEDULED, publication_status=Event.PublicationStatus.PUBLISHED):
        event = Event.objects.create(
            name=name, start_at=start_at, end_at=end_at, timezone="Europe/London",
            status=event_status, publication_status=publication_status,
            visibility=Event.Visibility.PUBLIC,
        )
        EventRegistrationConfig.objects.create(
            event=event, registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            eligibility_policy={"require_active_membership": True},
        )
        return EventParticipation.objects.create(
            event=event, person=self.user.person, registration_method=method,
            registration_lifecycle=lifecycle, status=status,
            reconfirmation_deadline=(self.now - timedelta(minutes=1) if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION else None),
        )

    def test_anonymous_crm_and_mobile_credentials_are_rejected(self):
        url = "/api/v1/community/my-events/"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code, 401)
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()
        self.assertEqual(self.client.get(url).status_code, 401)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=False)
    def test_categories_include_staff_native_and_preserve_read_access_when_disabled(self):
        self.participation(name="Upcoming", start_at=self.now + timedelta(days=1), method=EventParticipation.RegistrationMethod.STAFF)
        self.participation(name="Past", start_at=self.now - timedelta(days=2), end_at=self.now - timedelta(days=1))
        self.participation(name="Cancelled", start_at=self.now + timedelta(days=2), lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED, status=EventParticipation.Status.CANCELLED)
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=upcoming")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["participation"]["registration_method"], "STAFF")
        self.assertEqual(self.client.get("/api/v1/community/my-events/?category=past").data["results"][0]["category"], "past")
        self.assertEqual(self.client.get("/api/v1/community/my-events/?category=cancelled").data["results"][0]["category"], "cancelled")

    def test_event_cancellation_and_expired_reconfirmation_are_cancelled_category(self):
        cancelled = self.participation(name="Cancelled Event", start_at=self.now + timedelta(days=1), event_status=Event.Status.CANCELLED, lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        cancelled.reconfirmation_deadline = self.now + timedelta(hours=2)
        cancelled.reconfirmation_version = 4
        cancelled.save(update_fields=["reconfirmation_deadline", "reconfirmation_version"])
        self.participation(name="Expired Reconfirmation", start_at=self.now + timedelta(days=1), lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=cancelled")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        # The cancelled Event remains Upcoming until its scheduled date passes.
        upcoming = self.client.get("/api/v1/community/my-events/?category=upcoming")
        self.assertEqual(upcoming.data["count"], 1)
        item = upcoming.data["results"][0]
        self.assertEqual(item["participation_state"], "CANCELLED")
        self.assertFalse(item["participation"]["reconfirmation_required"])
        self.assertIsNone(item["participation"]["reconfirmation_deadline"])
        self.assertFalse(item["actions"]["can_reconfirm"])

    def test_cancelled_category_handles_historical_registration_without_current_ticket(self):
        self.participation(
            name="Cancelled without ticket",
            start_at=self.now - timedelta(days=2),
            event_status=Event.Status.CANCELLED,
            lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            status=EventParticipation.Status.CANCELLED,
        )
        self.community_session()

        response = self.client.get("/api/v1/community/my-events/?category=cancelled")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertIsNone(response.data["results"][0]["participation"]["ticket"])
        self.assertFalse(response.data["results"][0]["actions"]["can_view_ticket"])

    def test_external_participation_and_cross_member_rows_are_excluded(self):
        self.participation(name="External", start_at=self.now + timedelta(days=1), method=EventParticipation.RegistrationMethod.EXTERNAL)
        other = get_user_model().objects.create_user(
            email="other-my-events@example.com", password="test-pass-123",
            person_first_name="Other", person_last_name="My Events",
            person_primary_email="other-my-events@example.com",
        )
        Membership.objects.create(person=other.person, status=Membership.Status.ACTIVE, joined_at=timezone.localdate(), membership_source=Membership.Source.COMMUNITY_PLATFORM)
        event = Event.objects.create(name="Other", start_at=self.now + timedelta(days=1), timezone="Europe/London")
        EventParticipation.objects.create(event=event, person=other.person, registration_method=EventParticipation.RegistrationMethod.NATIVE, registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=upcoming")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

    def test_unpublished_owned_event_is_visible_and_response_is_privacy_safe(self):
        self.participation(name="Private Owner Event", start_at=self.now + timedelta(days=1), publication_status=Event.PublicationStatus.UNPUBLISHED)
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=upcoming&page_size=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response.data["results"][0]["event"]["name"], "Private Owner Event")
        self.assertNotIn("person", response.data["results"][0])
        self.assertNotIn("capacity", response.data["results"][0]["registration"])

    def test_invalid_category_and_pagination_are_server_validated(self):
        self.community_session()
        self.assertEqual(self.client.get("/api/v1/community/my-events/?category=unknown").status_code, 400)
        self.assertEqual(self.client.get("/api/v1/community/my-events/?page=0&page_size=100").status_code, 200)

    def test_my_events_uses_the_same_public_event_identifier_as_personal_routes(self):
        event_participation = self.participation(name="Identifier compatible", start_at=self.now + timedelta(days=1))
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=upcoming")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["event"]["public_id"], str(event_participation.event.public_id))

    def test_my_events_exposes_pending_version_and_null_for_other_lifecycles(self):
        pending = self.participation(
            name="Pending version", start_at=self.now + timedelta(days=1),
            lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        )
        pending.reconfirmation_deadline = self.now + timedelta(hours=2)
        pending.reconfirmation_version = 11
        pending.save(update_fields=["reconfirmation_deadline", "reconfirmation_version"])
        self.participation(name="Confirmed version", start_at=self.now + timedelta(days=2))
        self.community_session()
        response = self.client.get("/api/v1/community/my-events/?category=upcoming")
        self.assertEqual(response.status_code, 200)
        versions = {
            item["event"]["name"]: item["participation"]["reconfirmation_version"]
            for item in response.data["results"]
        }
        self.assertEqual(versions["Pending version"], 11)
        self.assertIsNone(versions["Confirmed version"])
