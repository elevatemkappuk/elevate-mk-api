from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from memberships.models import Membership


class CommunityTicketApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.now = timezone.now()
        self.user = get_user_model().objects.create_user(
            email="ticket-member@example.com",
            password="test-pass-123",
            person_first_name="Ticket",
            person_last_name="Member",
            person_primary_email="ticket-member@example.com",
        )
        Membership.objects.create(
            person=self.user.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        self.event = Event.objects.create(
            name="Ticket Event",
            start_at=self.now + timedelta(days=3),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            eligibility_policy={"require_active_membership": True},
        )
        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
            registered_at=self.now,
        )
        self.ticket = Ticket.objects.create(participation=participation)

    def community_session(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()

    def test_ticket_metadata_is_owner_scoped_and_never_contains_credentials(self):
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.data["ticket"]["reference"], str(self.ticket.public_id))
        self.assertNotIn("credential", response.data)
        self.assertNotIn("credential_digest", response.data)

    def test_staff_created_ticket_is_included_and_survives_registration_flag_state(self):
        self.ticket.participation.registration_method = EventParticipation.RegistrationMethod.STAFF
        self.ticket.participation.save(update_fields=["registration_method"])
        self.community_session()
        with self.settings(EVENTS_NATIVE_REGISTRATION_ENABLED=False):
            response = self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["registration_method"], "STAFF")
        self.assertTrue(response.data["ticket"]["effective_valid"])

    def test_ticket_metadata_is_not_available_to_another_member(self):
        other = get_user_model().objects.create_user(
            email="other-ticket-member@example.com",
            password="test-pass-123",
            person_first_name="Other",
            person_last_name="Member",
            person_primary_email="other-ticket-member@example.com",
        )
        Membership.objects.create(
            person=other.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        self.client.force_login(other)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = other.auth_version
        session.save()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/").status_code, 404)

    @patch("events.consumer_ticket.render_ticket_qr", return_value=b"png-bytes")
    def test_qr_is_png_private_and_rendered_without_json_credentials(self, render_qr):
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/qr/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.content, b"png-bytes")
        render_qr.assert_called_once()

    def test_anonymous_mobile_and_crm_sessions_cannot_access_ticket(self):
        url = f"/api/v1/community/events/{self.event.pk}/ticket/"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code, 401)
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_qr_denies_non_current_ticket_without_exposing_credential(self):
        self.ticket.is_current = False
        self.ticket.status = Ticket.Status.REPLACED
        self.ticket.save(update_fields=["is_current", "status"])
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/qr/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("credential", response.content.decode())

    def test_qr_read_does_not_materialize_overdue_reconfirmation(self):
        participation = self.ticket.participation
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        participation.reconfirmation_deadline = self.now - timedelta(minutes=1)
        participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline"])
        self.community_session()
        with patch("events.consumer_ticket.render_ticket_qr") as render_qr:
            response = self.client.get(f"/api/v1/community/events/{self.event.pk}/ticket/qr/")
        self.assertEqual(response.status_code, 404)
        render_qr.assert_not_called()
        participation.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
