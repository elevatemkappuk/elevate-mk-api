from datetime import date, timedelta, timezone as datetime_timezone
import threading
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import (
    CredentialInfrastructureUnavailable,
    TicketCredential,
    apply_significant_event_change_reconfirmation,
    cancel_registration,
    cancel_staff_participation,
    evaluate_ticket_validity,
    effective_registration_window,
    register_native,
    register_staff_participation,
    request_reconfirmation,
    reconfirm_registration,
    registration_metrics,
    override_registration_config,
    update_registration_config,
    validate_contact_email,
    validate_registration_config,
    override_registration_lifecycle,
)
from events.services import transition_event, update_event
from memberships.models import Membership
from notifications.models import TransactionalEmailJob
from people.models import Person


class FakeCredentialIssuer:
    def issue(self, *, participation, ticket_public_id=None):
        return TicketCredential(
            credential="fake-credential",
            credential_digest=uuid4().hex.ljust(64, "0"),
            credential_ciphertext=b"encrypted",
            credential_nonce=b"0123456789ab",
            credential_key_version="test-v1",
        )


class Phase3CLifecycleServiceTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.person = Person.objects.create(first_name="Native", last_name="Member", primary_email="native@example.com")
        self.user = User.objects.create_user(email="native@example.com", password="password", person=self.person)
        Membership.objects.create(person=self.person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        self.event = Event.objects.create(name="Lifecycle Event", start_at=now + timedelta(days=3), timezone="Europe/London")
        self.config = EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            registration_open_at=now - timedelta(hours=1),
            registration_close_at=now + timedelta(days=1),
            cancellation_deadline=now + timedelta(days=1),
            capacity=1,
        )
        self.issuer = FakeCredentialIssuer()

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=False)
    def test_native_registration_fails_closed_before_mutation_when_disabled(self):
        with self.assertRaises(ValidationError):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        self.assertFalse(EventParticipation.objects.exists())

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_registration_and_rejoin_issue_secure_ticket_atomically(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(ticket.is_current)
        with self.assertRaises(ValidationError):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=None)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_rejoin_refreshes_registered_at_without_ticket_operations_changing_it(self):
        participation, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        first_registered_at = participation.registered_at
        cancel_registration(participation_id=participation.pk, actor=self.user)
        participation, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        self.assertGreaterEqual(participation.registered_at, first_registered_at)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_incomplete_credential_material_rolls_back_registration(self):
        issuer = type("Issuer", (), {"issue": lambda self, participation, ticket_public_id=None: {"credential_digest": "", "credential_ciphertext": b"x", "credential_nonce": b"n", "credential_key_version": "v"}})()
        with self.assertRaises(CredentialInfrastructureUnavailable):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=issuer)
        self.assertFalse(EventParticipation.objects.exists())

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_capacity_is_derived_and_duplicate_requests_do_not_overbook(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        registered_at = participation.registered_at
        ticket_count = Ticket.objects.filter(participation=participation).count()
        self.assertEqual(EventParticipation.objects.filter(registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED).count(), 1)
        with self.assertRaisesMessage(ValidationError, "This person is already registered for this Event."):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=None)
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registered_at, registered_at)
        self.assertEqual(Ticket.objects.filter(participation=participation).count(), ticket_count)
        self.assertTrue(ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_pending_reconfirmation_cannot_be_registered_again(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        deadline = participation.reconfirmation_deadline
        with self.assertRaisesMessage(ValidationError, "This person has a pending reconfirmation. Use the existing reconfirmation workflow."):
            register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertEqual(participation.reconfirmation_deadline, deadline)
        self.assertTrue(ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_full_capacity_returns_user_facing_fully_booked_message(self):
        register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        person = Person.objects.create(first_name="Second", last_name="Member", primary_email="second@example.com")
        user = User.objects.create_user(email="second@example.com", password="password", person=person)
        Membership.objects.create(person=person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        with self.assertRaisesMessage(ValidationError, "This event is fully booked."):
            register_native(event_id=self.event.pk, user_id=user.pk, credential_issuer=self.issuer)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_published_event_with_null_opening_uses_publication_as_effective_opening(self):
        now = timezone.now()
        self.event.publication_status = Event.PublicationStatus.PUBLISHED
        self.event.first_published_at = now - timedelta(minutes=1)
        self.event.save(update_fields=["publication_status", "first_published_at"])
        self.config.registration_open_at = None
        self.config.registration_close_at = None
        self.config.cancellation_deadline = None
        self.config.save(update_fields=["registration_open_at", "registration_close_at", "cancellation_deadline"])

        window = effective_registration_window(event=self.event, config=self.config)
        self.assertTrue(window.opening_requires_publication)
        self.assertEqual(window.closing_at, self.event.start_at)
        self.assertEqual(window.cancellation_deadline, self.event.start_at)
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer, now=now)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(ticket.is_current)

    def test_unpublished_event_with_null_opening_remains_closed(self):
        self.config.registration_open_at = None
        self.config.registration_close_at = None
        self.config.cancellation_deadline = None
        self.config.save(update_fields=["registration_open_at", "registration_close_at", "cancellation_deadline"])
        with self.assertRaisesMessage(ValidationError, "Registration has not opened."):
            validate_registration_config(event=self.event, config=self.config, now=timezone.now())

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_publication_preserves_confirmed_and_pending_registrations(self):
        self.event.format = Event.Format.ONLINE
        self.event.online_join_url = "https://meet.example.invalid/event"
        self.event.save(update_fields=["format", "online_join_url"])
        confirmed, confirmed_ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=confirmed.pk, actor=self.user)
        confirmed.refresh_from_db()
        original_deadline = confirmed.reconfirmation_deadline
        original_version = confirmed.reconfirmation_version

        second_person = Person.objects.create(first_name="Second", last_name="Member", primary_email="second@example.com")
        second_user = User.objects.create_user(email="second@example.com", password="password", person=second_person)
        Membership.objects.create(person=second_person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        self.config.registration_open_at = timezone.now() - timedelta(hours=1)
        self.config.capacity = 2
        self.config.save(update_fields=["registration_open_at", "capacity"])
        pending, pending_ticket = register_native(event_id=self.event.pk, user_id=second_user.pk, credential_issuer=self.issuer)

        transition_event(event=self.event, actor=self.user, transition="publish")

        confirmed.refresh_from_db()
        pending.refresh_from_db()
        confirmed_ticket.refresh_from_db()
        pending_ticket.refresh_from_db()
        self.assertEqual(confirmed.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertEqual(confirmed.reconfirmation_deadline, original_deadline)
        self.assertEqual(confirmed.reconfirmation_version, original_version)
        self.assertEqual(pending.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(confirmed_ticket.is_current)
        self.assertTrue(pending_ticket.is_current)

        transition_event(event=self.event, actor=self.user, transition="unpublish")
        confirmed.refresh_from_db()
        pending.refresh_from_db()
        self.assertEqual(confirmed.reconfirmation_deadline, original_deadline)
        self.assertEqual(pending.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_registration_on_unpublished_event_requires_explicit_opening_window(self, _has_capability):
        now = timezone.now()
        self.config.registration_open_at = now - timedelta(minutes=1)
        self.config.registration_close_at = now + timedelta(days=1)
        self.config.cancellation_deadline = now + timedelta(days=1)
        self.config.save(update_fields=["registration_open_at", "registration_close_at", "cancellation_deadline"])
        participation, ticket = register_staff_participation(
            event_id=self.event.pk,
            person_id=self.person.pk,
            actor=self.user,
            justification="Approved staff registration.",
            credential_issuer=self.issuer,
            now=now,
        )
        self.assertEqual(participation.registration_method, EventParticipation.RegistrationMethod.STAFF)
        self.assertTrue(ticket.is_current)
        self.event.refresh_from_db()
        self.assertEqual(self.event.publication_status, Event.PublicationStatus.UNPUBLISHED)

    def test_event_start_is_the_hard_registration_and_cancellation_cutoff(self):
        self.config.registration_open_at = self.event.start_at - timedelta(days=1)
        self.config.registration_close_at = None
        self.config.cancellation_deadline = None
        self.config.save(update_fields=["registration_open_at", "registration_close_at", "cancellation_deadline"])
        with self.assertRaisesMessage(ValidationError, "Registration is unavailable after the Event has started."):
            validate_registration_config(event=self.event, config=self.config, now=self.event.start_at)
        window = effective_registration_window(event=self.event, config=self.config)
        self.assertEqual(window.closing_at, self.event.start_at)
        self.assertEqual(window.cancellation_deadline, self.event.start_at)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_updates_preserve_confirmed_participation_and_ticket(self, _has_capability):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        original_registered_at = participation.registered_at
        original_reconfirmation_version = participation.reconfirmation_version

        update_registration_config(
            event_id=self.event.pk,
            actor=self.user,
            expected_revision=self.config.revision,
            registration_open_at=None,
            registration_close_at=None,
            cancellation_deadline=None,
            capacity=10,
            is_paused=True,
            eligibility_policy={"require_active_membership": True},
        )

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertEqual(participation.reconfirmation_version, original_reconfirmation_version)
        self.assertIsNone(participation.reconfirmation_deadline)
        self.assertEqual(participation.registered_at, original_registered_at)
        self.assertTrue(ticket.is_current)
        self.assertTrue(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_updates_preserve_pending_reconfirmation_state(self, _has_capability):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        original_deadline = participation.reconfirmation_deadline
        original_reconfirmation_version = participation.reconfirmation_version

        update_registration_config(
            event_id=self.event.pk,
            actor=self.user,
            expected_revision=self.config.revision,
            registration_close_at=self.event.start_at,
        )

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertEqual(participation.reconfirmation_version, original_reconfirmation_version)
        self.assertEqual(participation.reconfirmation_deadline, original_deadline)
        self.assertFalse(evaluate_ticket_validity(ticket=ticket)["valid"])
        self.assertTrue(ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_rejects_capacity_below_confirmed_and_pending_occupancy(self, _has_capability):
        self.config.capacity = 2
        self.config.save(update_fields=["capacity"])
        confirmed, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=confirmed.pk, actor=self.user)

        other_person = Person.objects.create(first_name="Second", last_name="Participant", primary_email="second@example.com")
        other_user = User.objects.create_user(email="second@example.com", password="password", person=other_person)
        Membership.objects.create(person=other_person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        register_native(event_id=self.event.pk, user_id=other_user.pk, credential_issuer=self.issuer)

        with self.assertRaisesMessage(ValidationError, "Capacity cannot be lower than the 2 currently occupied places."):
            update_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                expected_revision=self.config.revision,
                capacity=1,
            )

        self.config.refresh_from_db()
        self.assertEqual(self.config.capacity, 2)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_allows_capacity_equal_to_occupied_capacity(self, _has_capability):
        participation, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        self.config.capacity = 2
        self.config.save(update_fields=["capacity"])

        updated = update_registration_config(
            event_id=self.event.pk,
            actor=self.user,
            expected_revision=self.config.revision,
            capacity=1,
        )

        self.assertEqual(updated.capacity, 1)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_cancellation_permanently_invalidates_current_ticket(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        cancel_registration(participation_id=participation.pk, actor=self.user)
        ticket.refresh_from_db()
        self.assertFalse(ticket.is_current)
        self.assertEqual(ticket.status, Ticket.Status.REVOKED)
        self.assertFalse(evaluate_ticket_validity(ticket=ticket)["valid"])

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_cancellation_after_deadline_requires_explicit_override(self, _has_capability):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        after_deadline = self.config.cancellation_deadline + timedelta(seconds=1)

        with self.assertRaisesMessage(ValidationError, "cancellation deadline has passed"):
            cancel_staff_participation(participation_id=participation.pk, actor=self.user, now=after_deadline)

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(ticket.is_current)

        override_registration_lifecycle(
            participation_id=participation.pk,
            target_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            actor=self.user,
            justification="Approved operational cancellation after the deadline.",
            now=after_deadline,
        )
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(ticket.is_current)
        audit = AuditEvent.objects.get(
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
        )
        self.assertEqual(audit.actor_user_id, self.user.pk)
        self.assertEqual(audit.metadata["operation_type"], "PARTICIPATION_LIFECYCLE_OVERRIDE")
        self.assertEqual(audit.metadata["event_id"], self.event.pk)
        self.assertEqual(audit.metadata["previous_lifecycle"], EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertEqual(audit.metadata["new_lifecycle"], EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertEqual(audit.metadata["previous_registration_status"], EventParticipation.Status.REGISTERED)
        self.assertEqual(audit.metadata["new_registration_status"], EventParticipation.Status.CANCELLED)
        self.assertEqual(audit.metadata["overridden_restriction"], "CANCELLATION_DEADLINE")
        self.assertEqual(audit.metadata["effective_cancellation_deadline"], self.config.cancellation_deadline.isoformat())
        self.assertEqual(audit.metadata["capacity_reservations_released"], 1)
        self.assertEqual(audit.metadata["ticket_public_id"], str(ticket.public_id))
        self.assertEqual(audit.metadata["justification"], "Approved operational cancellation after the deadline.")
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE, entity_type="EventParticipation", entity_id=str(participation.pk)).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_TICKET_INVALIDATED, entity_type="EventParticipation", entity_id=str(participation.pk)).count(), 1)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_override_records_restriction_values_and_effective_deadline(self, _has_capability):
        new_opening = self.event.start_at - timedelta(days=2)
        override_registration_config(
            event_id=self.event.pk,
            actor=self.user,
            expected_revision=self.config.revision,
            registration_open_at=new_opening,
            is_paused=True,
            justification="Approved temporary registration restriction.",
        )
        audit = AuditEvent.objects.get(
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventRegistrationConfig",
            entity_id=str(self.config.pk),
        )
        self.assertEqual(audit.metadata["operation_type"], "REGISTRATION_CONFIG_OVERRIDE")
        self.assertEqual(audit.metadata["event_id"], self.event.pk)
        self.assertEqual(audit.metadata["overridden_restrictions"], ["is_paused", "registration_open_at"])
        self.assertEqual(audit.metadata["previous_values"]["registration_open_at"], self.config.registration_open_at.isoformat())
        self.assertEqual(audit.metadata["new_values"]["registration_open_at"], new_opening.isoformat())
        self.assertEqual(audit.metadata["effective_cancellation_deadline"], self.config.cancellation_deadline.isoformat())
        self.assertEqual(audit.metadata["justification"], "Approved temporary registration restriction.")

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_override_rejects_normalized_no_op_without_audit(self, _has_capability):
        equivalent_opening = self.config.registration_open_at.astimezone(datetime_timezone.utc)
        with self.assertRaisesMessage(ValidationError, "does not change"):
            override_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                expected_revision=self.config.revision,
                registration_open_at=equivalent_opening,
                justification="No-op configuration check.",
            )
        self.config.refresh_from_db()
        self.assertEqual(self.config.revision, 1)
        self.assertFalse(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE).exists())

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_registration_config_override_rejects_punctuation_only_justification(self, _has_capability):
        with self.assertRaisesMessage(ValidationError, "at least one letter or number"):
            override_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                expected_revision=self.config.revision,
                is_paused=True,
                justification=".",
            )
        self.assertFalse(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE).exists())

    @patch("events.registration_services.user_has_capability", return_value=False)
    def test_rejected_registration_override_writes_no_success_audit(self, _has_capability):
        with self.assertRaises(PermissionDenied):
            override_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                expected_revision=self.config.revision,
                is_paused=True,
                justification="Unauthorized attempt.",
            )
        self.assertFalse(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE).exists())

    @patch("events.registration_services.record_authorization_denial")
    @patch("events.registration_services.user_has_capability", return_value=False)
    def test_direct_staff_denial_uses_centralized_privacy_safe_audit_boundary(self, _has_capability, record_denial):
        with self.assertRaises(PermissionDenied):
            cancel_staff_participation(participation_id=999999, actor=self.user)

        record_denial.assert_called_once()
        self.assertEqual(record_denial.call_args.kwargs["entity_type"], "EventParticipation")
        self.assertEqual(record_denial.call_args.kwargs["entity_id"], 999999)
        self.assertEqual(record_denial.call_args.kwargs["operation"], "cancel_staff_participation")

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_lifecycle_override_rolls_back_when_audit_persistence_fails(self, _has_capability):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        with patch("events.registration_services.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                override_registration_lifecycle(
                    participation_id=participation.pk,
                    target_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
                    actor=self.user,
                    justification="Approved operational cancellation.",
                    now=self.config.cancellation_deadline + timedelta(seconds=1),
                )
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_reconfirmation_deadline_is_capped_at_event_start_and_stale_versions_rejected(self):
        participation, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, expected_registration_version=participation.registration_version, actor=self.user)
        participation.refresh_from_db()
        self.assertLessEqual(participation.reconfirmation_deadline, self.event.start_at)
        with self.assertRaises(ValidationError):
            request_reconfirmation(participation_id=participation.pk, expected_registration_version=1, actor=self.user)
        reconfirm_registration(participation_id=participation.pk, expected_reconfirmation_version=participation.reconfirmation_version, actor=self.user)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_significant_event_schedule_change_requests_reconfirmation_without_replacing_ticket(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        registered_at = participation.registered_at
        revised_start = self.event.start_at + timedelta(hours=1)

        update_event(event=self.event, actor=self.user, start_at=revised_start)

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertIsNotNone(participation.reconfirmation_deadline)
        self.assertLessEqual(participation.reconfirmation_deadline, revised_start)
        self.assertEqual(participation.registered_at, registered_at)
        self.assertTrue(ticket.is_current)
        self.assertFalse(evaluate_ticket_validity(ticket=ticket)["valid"])
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=participation, notification_kind="EVENT_CHANGED").exists())

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_significant_event_change_materializes_overdue_reconfirmation_without_reviving_it(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        overdue_at = participation.reconfirmation_deadline

        with transaction.atomic():
            locked_event = type(self.event).objects.select_for_update().get(pk=self.event.pk)
            apply_significant_event_change_reconfirmation(
                event=locked_event,
                actor=self.user,
                now=overdue_at,
                changed_fields={"start_at"},
            )

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.EXPIRED)
        self.assertIsNone(participation.reconfirmation_deadline)
        self.assertFalse(ticket.is_current)
        self.assertEqual(ticket.status, Ticket.Status.REVOKED)
        self.assertEqual(AuditEvent.objects.filter(
            action=AuditEvent.Action.EVENT_REGISTRATION_EXPIRED,
            entity_id=participation.pk,
        ).count(), 1)
        self.assertFalse(TransactionalEmailJob.objects.filter(
            participation=participation,
            notification_kind="EVENT_CHANGED",
        ).exists())

        with transaction.atomic():
            locked_event = type(self.event).objects.select_for_update().get(pk=self.event.pk)
            self.assertEqual(apply_significant_event_change_reconfirmation(
                event=locked_event,
                actor=self.user,
                now=overdue_at + timedelta(minutes=1),
                changed_fields={"start_at"},
            ), 0)
        self.assertEqual(AuditEvent.objects.filter(
            action=AuditEvent.Action.EVENT_REGISTRATION_EXPIRED,
            entity_id=participation.pk,
        ).count(), 1)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_significant_event_change_preserves_non_expired_deadline_behavior(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        original_deadline = participation.reconfirmation_deadline

        update_event(event=self.event, actor=self.user, start_at=self.event.start_at + timedelta(hours=1))

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertGreater(participation.reconfirmation_deadline, original_deadline)
        self.assertTrue(ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_expired_reconfirmation_is_persisted_when_reconfirmation_is_rejected(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        expired_at = participation.reconfirmation_deadline + timedelta(seconds=1)

        with self.assertRaisesMessage(ValidationError, "has expired and can no longer be reconfirmed"):
            reconfirm_registration(
                participation_id=participation.pk,
                expected_reconfirmation_version=participation.reconfirmation_version,
                actor=self.user,
                now=expired_at,
            )

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.EXPIRED)
        self.assertFalse(ticket.is_current)
        self.assertEqual(ticket.status, Ticket.Status.REVOKED)
        self.assertEqual(registration_metrics(event_id=self.event.pk)["occupied_capacity"], 0)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_new_registration_consumes_capacity_released_by_expiry(self):
        participation, _ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        expired_at = participation.reconfirmation_deadline + timedelta(seconds=1)
        with self.assertRaises(ValidationError):
            reconfirm_registration(
                participation_id=participation.pk,
                expected_reconfirmation_version=participation.reconfirmation_version,
                actor=self.user,
                now=expired_at,
            )

        person = Person.objects.create(first_name="Replacement", last_name="Member", primary_email="replacement@example.com")
        user = User.objects.create_user(email="replacement@example.com", password="password", person=person)
        Membership.objects.create(person=person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        replacement, replacement_ticket = register_native(event_id=self.event.pk, user_id=user.pk, credential_issuer=self.issuer)
        self.assertEqual(replacement.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(replacement_ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_new_registration_materializes_other_due_reconfirmation(self):
        self.config.registration_close_at = self.event.start_at
        self.config.save(update_fields=["registration_close_at", "updated_at"])
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user, now=timezone.now())
        participation.refresh_from_db()
        registration_now = participation.reconfirmation_deadline + timedelta(seconds=1)

        person = Person.objects.create(first_name="Second", last_name="Member", primary_email="second@example.com")
        user = User.objects.create_user(email="second@example.com", password="password", person=person)
        Membership.objects.create(person=person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        replacement, replacement_ticket = register_native(
            event_id=self.event.pk,
            user_id=user.pk,
            credential_issuer=self.issuer,
            now=registration_now,
        )

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.EXPIRED)
        self.assertEqual(ticket.status, Ticket.Status.REVOKED)
        self.assertEqual(replacement.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(replacement_ticket.is_current)

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_expired_registration_rejects_cancellation_after_persisting_expiry(self):
        participation, ticket = register_native(event_id=self.event.pk, user_id=self.user.pk, credential_issuer=self.issuer)
        request_reconfirmation(participation_id=participation.pk, actor=self.user)
        participation.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "Expired registrations cannot be cancelled"):
            cancel_registration(participation_id=participation.pk, actor=self.user, now=participation.reconfirmation_deadline + timedelta(seconds=1))
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.EXPIRED)
        self.assertEqual(participation.status, EventParticipation.Status.REGISTERED)
        self.assertFalse(ticket.is_current)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_cancelled_event_rejects_registration_config_override(self, _has_capability):
        self.event.status = Event.Status.CANCELLED
        self.event.save(update_fields=["status"])
        with self.assertRaisesMessage(ValidationError, "Cancelled Events do not allow registration changes"):
            override_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                justification="Test cancelled Event protection.",
                is_paused=True,
            )

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_cancelled_event_rejects_ordinary_registration_config_update(self, _has_capability):
        self.event.status = Event.Status.CANCELLED
        self.event.save(update_fields=["status"])
        revision = self.config.revision
        with self.assertRaisesMessage(ValidationError, "Cancelled Events do not allow registration changes"):
            update_registration_config(
                event_id=self.event.pk,
                actor=self.user,
                expected_revision=revision,
                is_paused=True,
            )
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_paused)
        self.assertEqual(self.config.revision, revision)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_configuration_method_locks_after_established_registration(self, _has_capability):
        self.config.registration_method = EventRegistrationConfig.RegistrationMethod.EXTERNAL
        self.config.save(update_fields=["registration_method"])
        participation = EventParticipation.objects.create(event=self.event, person=self.person, registration_method=EventParticipation.RegistrationMethod.EXTERNAL, registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED)
        with self.assertRaises(ValidationError):
            update_registration_config(event_id=self.event.pk, actor=self.user, registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE)
        participation.refresh_from_db()
        self.assertEqual(participation.registration_method, EventParticipation.RegistrationMethod.EXTERNAL)

    def test_contact_email_validation_is_independent_and_explicit(self):
        self.person.primary_email = ""
        self.person.save(update_fields=["primary_email"])
        with self.assertRaises(ValidationError):
            validate_contact_email(person=self.person)


@skipUnless(connection.vendor == "postgresql", "Row-lock ordering requires PostgreSQL")
class ReconfirmationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @patch("events.registration_services.record_audit_event")
    def test_reconfirmation_and_event_change_serialize_on_event_then_participation(self, _record_audit_event):
        now = timezone.now()
        person = Person.objects.create(first_name="Concurrent", last_name="Reconfirm", primary_email="concurrent-reconfirm@example.com")
        user = User.objects.create_user(email="concurrent-reconfirm@example.com", password="password", person=person)
        Membership.objects.create(person=person, status=Membership.Status.ACTIVE, joined_at=date.today(), membership_source=Membership.Source.STAFF)
        event = Event.objects.create(name="Concurrent Reconfirmation Event", start_at=now + timedelta(days=3), timezone="Europe/London")
        EventRegistrationConfig.objects.create(event=event, capacity=1, eligibility_policy={"require_active_membership": True})
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            reconfirmation_deadline=now + timedelta(hours=2),
            reconfirmation_version=1,
        )
        Ticket.objects.create(participation=participation)
        barrier = threading.Barrier(2)
        outcomes = []

        def reconfirm_worker():
            connection.close()
            try:
                barrier.wait(timeout=5)
                reconfirm_registration(
                    participation_id=participation.pk,
                    expected_reconfirmation_version=1,
                    actor=user,
                    now=now,
                )
                outcomes.append("reconfirmed")
            except ValidationError:
                outcomes.append("stale")
            finally:
                connection.close()

        def event_change_worker():
            connection.close()
            try:
                barrier.wait(timeout=5)
                with transaction.atomic():
                    locked_event = Event.objects.select_for_update().get(pk=event.pk)
                    apply_significant_event_change_reconfirmation(
                        event=locked_event,
                        actor=user,
                        now=now,
                        changed_fields={"start_at"},
                    )
                outcomes.append("event_changed")
            finally:
                connection.close()

        threads = [threading.Thread(target=reconfirm_worker), threading.Thread(target=event_change_worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(len(outcomes), 2)
        participation.refresh_from_db()
        self.assertIn(participation.registration_lifecycle, {
            EventParticipation.RegistrationLifecycle.CONFIRMED,
            EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        })
        if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
            self.assertGreater(participation.reconfirmation_deadline, now)
