from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from memberships.models import Membership


class CommunityParticipationApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = timezone.now()
        self.user = get_user_model().objects.create_user(
            email="member@example.com", password="test-pass-123",
            person_first_name="Active", person_last_name="Member",
            person_primary_email="member@example.com",
        )
        Membership.objects.create(person=self.user.person, status=Membership.Status.ACTIVE, joined_at=timezone.localdate(), membership_source=Membership.Source.COMMUNITY_PLATFORM)
        self.event = Event.objects.create(name="Community Event", start_at=self.now + timedelta(days=3), timezone="Europe/London", publication_status=Event.PublicationStatus.PUBLISHED, visibility=Event.Visibility.PUBLIC)
        EventRegistrationConfig.objects.create(event=self.event, registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE, eligibility_policy={"require_active_membership": True})

    def community_session(self, user=None):
        self.client.force_login(user or self.user)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = (user or self.user).auth_version
        session.save()

    def test_anonymous_and_mobile_credentials_cannot_read_personal_participation(self):
        url = f"/api/v1/community/events/{self.event.pk}/participation/"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code, 401)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_response_is_private_no_store_and_uses_allowlisted_fields(self):
        participation = EventParticipation.objects.create(
            event=self.event, person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED, registered_at=self.now,
        )
        Ticket.objects.create(participation=participation)
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("Authorization", response["Vary"])
        self.assertIn("Cookie", response["Vary"])
        self.assertEqual(set(response.data["participation"]["ticket"]), {"reference", "status", "effective_valid"})

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_participation_is_owner_scoped(self):
        EventParticipation.objects.create(
            event=self.event, person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED, registered_at=self.now,
        )
        other = get_user_model().objects.create_user(
            email="other@example.com", password="test-pass-123",
            person_first_name="Other", person_last_name="Member",
            person_primary_email="other@example.com",
        )
        Membership.objects.create(person=other.person, status=Membership.Status.ACTIVE, joined_at=timezone.localdate(), membership_source=Membership.Source.COMMUNITY_PLATFORM)
        self.event.publication_status = Event.PublicationStatus.DRAFT
        self.event.save(update_fields=["publication_status"])
        self.community_session(other)
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/").status_code, 404)

    def test_crm_session_is_rejected_by_session_only_boundary(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/").status_code, 401)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_valid_session_receives_explicit_no_participation_and_actions(self):
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["participation_state"], "NONE")
        self.assertIsNone(response.data["participation"])
        self.assertTrue(response.data["actions"]["can_join"])
        self.assertNotIn("capacity", response.data["registration"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_staff_native_participation_is_included_but_external_participation_is_not(self):
        participation = EventParticipation.objects.create(event=self.event, person=self.user.person, registration_method=EventParticipation.RegistrationMethod.STAFF, registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED, status=EventParticipation.Status.REGISTERED, registered_at=self.now)
        Ticket.objects.create(participation=participation)
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["registration_method"], "STAFF")
        self.assertIn("reference", response.data["participation"]["ticket"])
        self.assertNotIn("credential", response.data["participation"]["ticket"])

    def test_unpublished_event_is_available_only_when_owned(self):
        self.event.publication_status = Event.PublicationStatus.UNPUBLISHED
        self.event.save(update_fields=["publication_status"])
        participation = EventParticipation.objects.create(event=self.event, person=self.user.person, registration_method=EventParticipation.RegistrationMethod.NATIVE, registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED, status=EventParticipation.Status.REGISTERED)
        self.community_session()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/").status_code, 200)
        participation.delete()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/").status_code, 404)

    def test_ineligible_account_is_denied_without_participant_projection(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("participation", response.data)
