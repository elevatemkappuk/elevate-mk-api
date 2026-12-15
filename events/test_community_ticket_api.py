from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken
from pypdf import PdfReader

from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import render_opaque_ticket_qr_png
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
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/")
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
            response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["registration_method"], "STAFF")
        self.assertTrue(response.data["ticket"]["effective_valid"])

    def test_ticket_projection_exposes_current_reconfirmation_version_only_when_required(self):
        participation = self.ticket.participation
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        participation.reconfirmation_deadline = self.now + timedelta(hours=2)
        participation.reconfirmation_version = 13
        participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline", "reconfirmation_version"])
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["reconfirmation_version"], 13)

        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
        participation.save(update_fields=["registration_lifecycle"])
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["participation"]["reconfirmation_version"])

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
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/").status_code, 404)

    @patch("events.consumer_ticket.render_ticket_qr", return_value=b"png-bytes")
    def test_qr_is_png_private_and_rendered_without_json_credentials(self, render_qr):
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/qr/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.content, b"png-bytes")
        render_qr.assert_called_once()

    def test_anonymous_mobile_and_crm_sessions_cannot_access_ticket(self):
        url = f"/api/v1/community/events/{self.event.public_id}/ticket/"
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
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/qr/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("credential", response.content.decode())

    def test_qr_read_does_not_materialize_overdue_reconfirmation(self):
        participation = self.ticket.participation
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        participation.reconfirmation_deadline = self.now - timedelta(minutes=1)
        participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline"])
        self.community_session()
        with patch("events.consumer_ticket.render_ticket_qr") as render_qr:
            response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/qr/")
        self.assertEqual(response.status_code, 404)
        render_qr.assert_not_called()
        participation.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)

    def test_pdf_download_is_branded_private_and_contains_only_ticket_fields(self):
        self.event.name = "A Very Long Community Event Name That Must Wrap Safely"
        self.event.location_name = "A venue with a deliberately long address that must wrap correctly"
        self.event.save(update_fields=["name", "location_name"])
        self.community_session()
        qr_bytes = render_opaque_ticket_qr_png("synthetic-credential-payload")
        with patch("events.consumer_ticket.render_ticket_qr", return_value=qr_bytes), patch(
            "events.consumer_ticket.retrieve_ticket_credential", return_value="synthetic-credential"
        ):
            response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/download/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertRegex(response["Content-Disposition"], r'^attachment; filename="elevate-mk-[a-z0-9-]+-ticket\.pdf"$')
        text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(response.content)).pages)
        self.assertIn("EVENT TICKET", text)
        self.assertIn("A Very Long Community Event Name", text)
        self.assertIn("FREE ADMISSION", text)
        self.assertIn(str(self.ticket.public_id), text)
        self.assertNotIn("synthetic-credential", text)

    def test_pdf_download_preserves_valid_access_when_native_registration_is_disabled(self):
        self.community_session()
        qr_bytes = render_opaque_ticket_qr_png("synthetic-credential-payload")
        with self.settings(EVENTS_NATIVE_REGISTRATION_ENABLED=False), patch(
            "events.consumer_ticket.render_ticket_qr", return_value=qr_bytes
        ), patch("events.consumer_ticket.retrieve_ticket_credential", return_value="synthetic-credential"):
            response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/download/")
        self.assertEqual(response.status_code, 200)

    def test_pdf_download_is_denied_for_replaced_ticket(self):
        self.ticket.is_current = False
        self.ticket.status = Ticket.Status.REPLACED
        self.ticket.save(update_fields=["is_current", "status"])
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/ticket/download/")
        self.assertEqual(response.status_code, 404)

    def test_ticket_resend_queues_without_accepting_client_recipient(self):
        self.community_session()
        with patch("events.consumer_ticket.resend_community_ticket_notification") as resend:
            response = self.client.post(
                f"/api/v1/community/events/{self.event.public_id}/ticket/resend/",
                {"email": "attacker@example.test"},
                format="json",
            )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data["code"], "ticket_resend_queued")
        self.assertNotIn("email", resend.call_args.kwargs)
        self.assertEqual(resend.call_args.kwargs["actor"], self.user)

    def test_ticket_resend_rejects_anonymous_and_mobile_requests(self):
        url = f"/api/v1/community/events/{self.event.public_id}/ticket/resend/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 401)
        self.assertEqual(self.client.post(url, {}, format="json", HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code, 401)

    def test_ticket_resend_requires_csrf_for_community_session(self):
        self.community_session()
        csrf_client = APIClient(enforce_csrf_checks=True)
        csrf_client.cookies.update(self.client.cookies)
        response = csrf_client.post(f"/api/v1/community/events/{self.event.public_id}/ticket/resend/", {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_ticket_resend_maps_existing_cooldown(self):
        self.community_session()
        with patch(
            "events.consumer_ticket.resend_community_ticket_notification",
            side_effect=DjangoValidationError({"notification": "Ticket resend is temporarily rate limited."}),
        ):
            response = self.client.post(f"/api/v1/community/events/{self.event.public_id}/ticket/resend/", {}, format="json")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data["code"], "ticket_resend_rate_limited")

    def test_ticket_resend_denies_replaced_ticket(self):
        self.ticket.is_current = False
        self.ticket.status = Ticket.Status.REPLACED
        self.ticket.save(update_fields=["is_current", "status"])
        self.community_session()
        response = self.client.post(f"/api/v1/community/events/{self.event.public_id}/ticket/resend/", {}, format="json")
        self.assertEqual(response.status_code, 404)
