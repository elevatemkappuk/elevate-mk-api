from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from audit.models import AuditEvent
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import TicketCredential
from memberships.models import Membership
from notifications.models import TransactionalEmailJob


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

    class FakeCredentialIssuer:
        def issue(self, *, participation, ticket_public_id=None):
            return TicketCredential(
                credential="community-test-credential",
                credential_digest=uuid4().hex.ljust(64, "0"),
                credential_ciphertext=b"encrypted",
                credential_nonce=b"0123456789ab",
                credential_key_version="test-v1",
            )

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.SecureTicketCredentialService", FakeCredentialIssuer)
    def test_join_returns_authoritative_projection_and_duplicate_is_conflict(self):
        self.community_session()
        url = f"/api/v1/community/events/{self.event.public_id}/participation/"
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["participation_state"], "CONFIRMED")
        duplicate = self.client.post(url, {}, format="json")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.data["code"], "already_registered")

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.SecureTicketCredentialService", FakeCredentialIssuer)
    def test_cancel_is_allowed_after_registration_close_but_before_event_start(self):
        self.community_session()
        url = f"/api/v1/community/events/{self.event.public_id}/participation/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 201)
        self.event.registration_config.registration_close_at = self.now - timedelta(hours=1)
        self.event.registration_config.save(update_fields=["registration_close_at"])
        response = self.client.post(f"{url}cancel/", {}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation_state"], "CANCELLED")

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_reconfirm_requires_version_and_csrf_protected_community_session(self):
        participation = EventParticipation.objects.create(
            event=self.event, person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            status=EventParticipation.Status.REGISTERED,
            reconfirmation_deadline=self.now + timedelta(hours=2),
            reconfirmation_version=2,
        )
        self.community_session()
        csrf_client = APIClient(enforce_csrf_checks=True)
        csrf_client.cookies.update(self.client.cookies)
        response = csrf_client.post(
            f"/api/v1/community/events/{self.event.public_id}/participation/reconfirm/",
            {"reconfirmation_version": participation.reconfirmation_version},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_mutations_reject_mobile_jwt_and_anonymous_requests(self):
        url = f"/api/v1/community/events/{self.event.public_id}/participation/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 401)
        self.assertEqual(self.client.post(url, {}, format="json", HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code, 401)

    def test_anonymous_and_mobile_credentials_cannot_read_personal_participation(self):
        url = f"/api/v1/community/events/{self.event.public_id}/participation/"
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
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("Authorization", response["Vary"])
        self.assertIn("Cookie", response["Vary"])
        self.assertEqual(set(response.data["participation"]["ticket"]), {"reference", "status", "effective_valid"})
        self.assertIsNone(response.data["participation"]["reconfirmation_version"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_pending_reconfirmation_exposes_authoritative_version(self):
        participation = EventParticipation.objects.create(
            event=self.event, person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            status=EventParticipation.Status.REGISTERED,
            reconfirmation_deadline=self.now + timedelta(hours=2),
            reconfirmation_version=7,
        )
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["reconfirmation_version"], 7)

        participation.reconfirmation_version = 8
        participation.save(update_fields=["reconfirmation_version"])
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["reconfirmation_version"], 8)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_cancelled_event_overrides_reconfirmation_projection_without_mutating_history(self):
        participation = EventParticipation.objects.create(
            event=self.event, person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            status=EventParticipation.Status.REGISTERED,
            reconfirmation_deadline=self.now + timedelta(hours=2),
            reconfirmation_version=9,
        )
        Ticket.objects.create(participation=participation)
        self.event.status = Event.Status.CANCELLED
        self.event.cancellation_reason = "Venue unavailable"
        self.event.save(update_fields=["status", "cancellation_reason"])
        self.community_session()

        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation_state"], "CANCELLED")
        self.assertEqual(response.data["participation"]["registration_lifecycle"], "CANCELLED")
        self.assertFalse(response.data["participation"]["reconfirmation_required"])
        self.assertIsNone(response.data["participation"]["reconfirmation_deadline"])
        self.assertIsNone(response.data["participation"]["reconfirmation_version"])
        self.assertFalse(response.data["actions"]["can_reconfirm"])
        self.assertFalse(response.data["actions"]["can_cancel"])
        self.assertFalse(response.data["participation"]["ticket"]["effective_valid"])
        participation.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)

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
        self.event.publication_status = Event.PublicationStatus.UNPUBLISHED
        self.event.save(update_fields=["publication_status"])
        self.community_session(other)
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/").status_code, 404)

    def test_crm_session_is_rejected_by_session_only_boundary(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/").status_code, 401)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_valid_session_receives_explicit_no_participation_and_actions(self):
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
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
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["participation"]["registration_method"], "STAFF")
        self.assertIn("reference", response.data["participation"]["ticket"])
        self.assertNotIn("credential", response.data["participation"]["ticket"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.SecureTicketCredentialService", FakeCredentialIssuer)
    def test_staff_registration_can_be_cancelled_and_rejoined_through_community(self):
        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
            registered_at=self.now,
        )
        original_ticket = Ticket.objects.create(participation=participation)
        self.community_session()
        base_url = f"/api/v1/community/events/{self.event.public_id}/participation/"

        cancel_response = self.client.post(f"{base_url}cancel/", {}, format="json")
        self.assertEqual(cancel_response.status_code, 200, cancel_response.data)
        self.assertTrue(cancel_response.data["actions"]["can_rejoin"])
        participation.refresh_from_db()
        original_ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(original_ticket.is_current)

        rejoin_response = self.client.post(f"{base_url}rejoin/", {}, format="json")
        self.assertEqual(rejoin_response.status_code, 200, rejoin_response.data)
        participation.refresh_from_db()
        current_tickets = list(Ticket.objects.filter(participation=participation, is_current=True))
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertEqual(participation.registration_method, EventParticipation.RegistrationMethod.STAFF)
        self.assertEqual(len(current_tickets), 1)
        self.assertTrue(rejoin_response.data["participation"]["ticket"]["effective_valid"])
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.EVENT_REGISTRATION_REJOINED,
                actor_user=self.user,
                entity_type="EventParticipation",
                entity_id=str(participation.pk),
                metadata__registration_method=EventParticipation.RegistrationMethod.STAFF,
            ).exists()
        )
        self.assertTrue(
            TransactionalEmailJob.objects.filter(
                participation=participation,
                notification_kind="REGISTRATION_REJOINED",
                ticket=current_tickets[0],
            ).exists()
        )

    def test_unpublished_event_is_available_only_when_owned(self):
        self.event.publication_status = Event.PublicationStatus.UNPUBLISHED
        self.event.save(update_fields=["publication_status"])
        participation = EventParticipation.objects.create(event=self.event, person=self.user.person, registration_method=EventParticipation.RegistrationMethod.NATIVE, registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED, status=EventParticipation.Status.REGISTERED)
        self.community_session()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/").status_code, 200)
        participation.delete()
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/").status_code, 404)

    def test_ineligible_account_is_denied_without_participant_projection(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.community_session()
        response = self.client.get(f"/api/v1/community/events/{self.event.public_id}/participation/")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("participation", response.data)

    def test_personal_participation_requires_a_known_public_event_uuid(self):
        self.community_session()
        self.assertEqual(self.client.get("/api/v1/community/events/not-a-uuid/participation/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/v1/community/events/{uuid4()}/participation/").status_code, 404)
        # Internal numeric Event IDs are no longer valid Community identifiers.
        self.assertEqual(self.client.get(f"/api/v1/community/events/{self.event.pk}/participation/").status_code, 404)
