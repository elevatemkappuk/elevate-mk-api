import base64
from datetime import date, timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from events.credentials import CredentialInfrastructureUnavailable, SecureTicketCredentialService
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import (
    register_native,
    evaluate_ticket_validity,
    render_opaque_ticket_qr_png,
    render_ticket_qr,
    register_staff_participation,
    request_reconfirmation,
    reconfirm_registration,
    replace_ticket,
    retrieve_ticket_credential,
)
from memberships.models import Membership
from notifications.models import TransactionalEmailJob
from people.models import Person


def encoded_key(byte):
    return base64.urlsafe_b64encode(bytes([byte]) * 32).decode("ascii")


class Phase3DCredentialTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.person = Person.objects.create(first_name="Native", last_name="Member", primary_email="native@example.com")
        self.user = User.objects.create_user(email="native@example.com", password="password", person=self.person)
        Membership.objects.create(person=self.person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        self.event = Event.objects.create(name="Credential Event", start_at=now + timedelta(days=3), timezone="Europe/London")
        EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            registration_open_at=now - timedelta(hours=1),
            registration_close_at=now + timedelta(days=1),
        )

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_issue_retrieve_and_render_are_opaque_and_repeatable(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=SecureTicketCredentialService())
        credential = retrieve_ticket_credential(ticket_public_id=ticket.public_id, actor=self.user)
        self.assertEqual(credential, retrieve_ticket_credential(ticket_public_id=ticket.public_id, actor=self.user))
        rendered = render_ticket_qr(ticket_public_id=ticket.public_id, actor=self.user, renderer=lambda payload: payload)
        self.assertIn(str(ticket.public_id), rendered)
        self.assertNotIn(self.person.primary_email, rendered)
        self.assertNotIn(self.person.first_name, rendered)
        self.assertEqual(len(ticket.credential_digest), 64)
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=participation).exists())

    @override_settings(
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_png_renderer_returns_image_bytes_for_the_opaque_payload(self):
        png = render_opaque_ticket_qr_png("EMK-TICKET-1.synthetic.opaque")
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="new",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(2),
        EVENTS_TICKET_PREVIOUS_KEYS='{"old": "' + encoded_key(1) + '"}',
    )
    def test_previous_key_can_decrypt_during_rotation(self):
        old_settings = {"EVENTS_TICKET_ACTIVE_KEY_VERSION": "old", "EVENTS_TICKET_ACTIVE_KEY": encoded_key(1), "EVENTS_TICKET_PREVIOUS_KEYS": "{}"}
        with override_settings(**old_settings):
            participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=SecureTicketCredentialService())
        self.assertEqual(ticket.credential_key_version, "old")
        self.assertTrue(retrieve_ticket_credential(ticket_public_id=ticket.public_id, actor=self.user))

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True, EVENTS_TICKET_ACTIVE_KEY_VERSION="", EVENTS_TICKET_ACTIVE_KEY="", EVENTS_TICKET_PREVIOUS_KEYS="{}")
    def test_missing_key_fails_closed(self):
        with self.assertRaises(CredentialInfrastructureUnavailable):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=SecureTicketCredentialService())
        self.assertFalse(EventParticipation.objects.exists())
        self.assertFalse(Ticket.objects.exists())

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_replacement_revokes_old_ticket_and_preserves_one_current_ticket(self, _has_capability):
        participation, old_ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=SecureTicketCredentialService())
        registered_at = participation.registered_at
        replacement = replace_ticket(
            participation_id=participation.pk,
            actor=self.user,
            justification="Compromised credential reported by participant.",
            credential_issuer=SecureTicketCredentialService(),
        )
        old_ticket.refresh_from_db()
        self.assertEqual(old_ticket.status, Ticket.Status.REPLACED)
        self.assertFalse(old_ticket.is_current)
        self.assertFalse(evaluate_ticket_validity(ticket=old_ticket)["valid"])
        self.assertEqual(Ticket.objects.filter(participation=participation, is_current=True).count(), 1)
        participation.refresh_from_db()
        self.assertEqual(participation.registered_at, registered_at)
        self.assertNotEqual(old_ticket.public_id, replacement.public_id)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_invalid_ticket_cannot_be_retrieved(self):
        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            status=EventParticipation.Status.CANCELLED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        ticket = Ticket.objects.create(participation=participation)
        with self.assertRaises(PermissionDenied):
            retrieve_ticket_credential(ticket_public_id=ticket.public_id, actor=self.user)


@override_settings(
    EVENTS_TICKET_ACTIVE_KEY_VERSION="phase3f4a-test",
    EVENTS_TICKET_ACTIVE_KEY=encoded_key(3),
    EVENTS_TICKET_PREVIOUS_KEYS="{}",
)
class Phase3F4APolicySpecificTicketEligibilityTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.person = Person.objects.create(first_name="Policy", last_name="Member", primary_email="policy@example.com")
        self.user = User.objects.create_user(email="policy@example.com", password="password", person=self.person)
        self.membership = Membership.objects.create(
            person=self.person,
            status=Membership.Status.ACTIVE,
            joined_at=date.today(),
            membership_source=Membership.Source.STAFF,
        )
        self.event = Event.objects.create(name="Policy Event", start_at=now + timedelta(days=2), timezone="Europe/London")
        self.config = EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            registration_open_at=now - timedelta(hours=1),
            registration_close_at=now + timedelta(days=1),
        )

    def _register(self, *, require_active_membership=True):
        self.config.eligibility_policy = {"require_active_membership": require_active_membership}
        self.config.save(update_fields=["eligibility_policy", "updated_at"])
        return register_native(
            event_id=self.event.pk,
            user_id=self.user.pk,
            credential_issuer=SecureTicketCredentialService(),
        )

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_active_member_ticket_remains_valid_for_members_only_event(self):
        _participation, ticket = self._register(require_active_membership=True)
        self.assertTrue(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_former_member_ticket_is_invalid_and_cannot_be_retrieved_or_rendered_for_members_only_event(self):
        _participation, ticket = self._register(require_active_membership=True)
        self.membership.status = Membership.Status.FORMER
        self.membership.ended_at = date.today()
        self.membership.save(update_fields=["status", "ended_at", "updated_at"])

        self.assertIn("ACTIVE_MEMBERSHIP_REQUIRED", evaluate_ticket_validity(ticket=ticket)["reasons"])
        self.assertFalse(evaluate_ticket_validity(ticket=ticket)["valid"])
        with self.assertRaises(PermissionDenied):
            retrieve_ticket_credential(ticket_public_id=ticket.public_id, actor=self.user)
        with self.assertRaises(PermissionDenied):
            render_ticket_qr(ticket_public_id=ticket.public_id, actor=self.user, renderer=lambda payload: payload)
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
                entity_type="EventParticipationAuthorization",
            ).exists()
        )

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_former_member_ticket_remains_valid_for_nonmember_event(self):
        _participation, ticket = self._register(require_active_membership=False)
        self.membership.status = Membership.Status.FORMER
        self.membership.ended_at = date.today()
        self.membership.save(update_fields=["status", "ended_at", "updated_at"])
        self.assertTrue(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    def test_contact_without_membership_remains_valid_for_nonmember_event(self):
        _participation, ticket = self._register(require_active_membership=False)
        self.membership.delete()
        self.assertTrue(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_registration_with_active_member_remains_ticket_compatible(self, _has_capability):
        participation, ticket = register_staff_participation(
            event_id=self.event.pk,
            person_id=self.person.pk,
            actor=self.user,
            justification="Staff-created registration for approved member.",
            credential_issuer=SecureTicketCredentialService(),
        )
        self.assertEqual(participation.registration_method, EventParticipation.RegistrationMethod.STAFF)
        self.assertTrue(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(
        EVENTS_NATIVE_REGISTRATION_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY=encoded_key(1),
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_contact_ticket_remains_valid_when_optional_policy_flags_are_unchecked(self, _has_capability):
        contact = Person.objects.create(
            first_name="Staff Contact",
            last_name="No Account",
            primary_email="staff-contact-no-account@example.com",
        )
        participation, ticket = register_staff_participation(
            event_id=self.event.pk,
            person_id=contact.pk,
            actor=self.user,
            justification="Staff registration for a Contact without Community access.",
            credential_issuer=SecureTicketCredentialService(),
        )

        self.assertFalse(User.objects.filter(person=contact).exists())
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        validity = evaluate_ticket_validity(ticket=ticket)
        self.assertTrue(validity["valid"], validity["reasons"])
        self.assertNotIn("COMMUNITY_ACCESS_REQUIRED", validity["reasons"])
        self.assertNotIn("ACTIVE_MEMBERSHIP_REQUIRED", validity["reasons"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_archived_person_cannot_complete_owner_reconfirmation(self):
        participation, _ticket = self._register(require_active_membership=True)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        self.person.archived_at = timezone.now()
        self.person.save(update_fields=["archived_at", "updated_at"])
        participation.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            reconfirm_registration(
                participation_id=participation.pk,
                expected_reconfirmation_version=participation.reconfirmation_version,
                actor=self.user,
            )
