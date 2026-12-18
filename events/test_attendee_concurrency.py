import threading
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from audit.models import AuditEvent
from community.models import CommunityAttendanceVisibilityRestriction, CommunityProfile
from community.services import (
    AttendanceRestrictionConflict,
    create_attendance_restriction,
    remove_attendance_restriction,
    update_community_attendance_visibility,
    update_community_event_attendance_visibility,
)
from config.test_utils import test_actor
from events.attendee_services import community_confirmed_attendee_queryset, visible_attendee_queryset
from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import cancel_registration, register_native, registration_metrics
from events.services import update_event_attendee_discovery_config
from memberships.models import Membership
from people.models import Person


class Phase3HConcurrencyAndRollbackTests(TransactionTestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(
            email="phase3h-concurrency-admin@example.com",
            password="Strong-password-123!",
            person_first_name="Phase",
            person_last_name="Administrator",
            person_record_type=Person.RecordType.STAFF,
        )
        self.person = Person.objects.create(
            first_name="Visible",
            last_name="Member",
            record_type=Person.RecordType.BUSINESS,
        )
        self.member_user = get_user_model().objects.create_user(
            email="phase3h-concurrency-member@example.com",
            password="Strong-password-123!",
            person=self.person,
        )
        Membership.objects.create(
            person=self.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        CommunityProfile.objects.create(person=self.person, directory_visible=True, attendance_visible=True)
        self.request = SimpleNamespace(user=self.member_user, headers={}, META={})
        self.event = Event.objects.create(
            name="Phase 3H concurrency Event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        EventAttendeeDiscoveryConfig.objects.create(event=self.event)

    @staticmethod
    def _run_concurrently(*workers):
        barrier = threading.Barrier(len(workers))
        outcomes = []

        def run(worker):
            from django.db import close_old_connections, connection

            close_old_connections()
            try:
                barrier.wait(timeout=10)
                outcomes.append(worker())
            except Exception as exc:  # Asserted by each caller after joining.
                outcomes.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(worker,)) for worker in workers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            if thread.is_alive():
                raise AssertionError("Concurrent worker did not complete")
        return outcomes

    @patch("events.services.record_audit_event")
    @patch("events.services.user_has_capability", return_value=True)
    def test_concurrent_discovery_revision_updates_have_one_winner(self, _capability, _record_audit):
        outcomes = self._run_concurrently(
            lambda: update_event_attendee_discovery_config(
                event_id=self.event.pk,
                actor=self.actor,
                is_enabled=False,
                expected_revision=1,
            ),
            lambda: update_event_attendee_discovery_config(
                event_id=self.event.pk,
                actor=self.actor,
                is_enabled=False,
                expected_revision=1,
            ),
        )

        self.assertEqual(sum(isinstance(outcome, tuple) for outcome in outcomes), 1, repr(outcomes))
        self.assertEqual(sum(isinstance(outcome, ValidationError) for outcome in outcomes), 1, repr(outcomes))
        config = EventAttendeeDiscoveryConfig.objects.get(event=self.event)
        self.assertFalse(config.is_enabled)
        self.assertEqual(config.revision, 2)

    def test_concurrent_duplicate_restrictions_have_one_winner(self):
        outcomes = self._run_concurrently(
            lambda: create_attendance_restriction(
                person_id=self.person.pk,
                event_id=None,
                reason="Concurrent safeguarding restriction",
                actor=self.actor,
            ),
            lambda: create_attendance_restriction(
                person_id=self.person.pk,
                event_id=None,
                reason="Concurrent safeguarding restriction",
                actor=self.actor,
            ),
        )

        self.assertEqual(sum(hasattr(outcome, "pk") for outcome in outcomes), 1)
        self.assertEqual(sum(isinstance(outcome, AttendanceRestrictionConflict) for outcome in outcomes), 1)
        self.assertEqual(
            CommunityAttendanceVisibilityRestriction.objects.filter(
                person=self.person,
                removed_at__isnull=True,
            ).count(),
            1,
        )

    def test_concurrent_restriction_removal_has_one_winner(self):
        restriction = CommunityAttendanceVisibilityRestriction.objects.create(
            person=self.person,
            reason="Concurrent safeguarding restriction",
            imposed_by=self.actor,
        )
        outcomes = self._run_concurrently(
            lambda: remove_attendance_restriction(
                person_id=self.person.pk,
                restriction_id=restriction.pk,
                reason="Restriction no longer required",
                actor=self.actor,
            ),
            lambda: remove_attendance_restriction(
                person_id=self.person.pk,
                restriction_id=restriction.pk,
                reason="Restriction no longer required",
                actor=self.actor,
            ),
        )

        self.assertEqual(sum(hasattr(outcome, "pk") for outcome in outcomes), 1)
        self.assertEqual(sum(isinstance(outcome, AttendanceRestrictionConflict) for outcome in outcomes), 1)
        restriction.refresh_from_db()
        self.assertIsNotNone(restriction.removed_at)
        self.assertEqual(restriction.removal_reason, "Restriction no longer required")

    @patch("events.services.user_has_capability", return_value=True)
    def test_event_restriction_removal_serializes_with_event_configuration_update(self, _capability):
        restriction = CommunityAttendanceVisibilityRestriction.objects.create(
            person=self.person,
            event=self.event,
            reason="Concurrent safeguarding restriction",
            imposed_by=self.actor,
        )
        outcomes = self._run_concurrently(
            lambda: remove_attendance_restriction(
                person_id=self.person.pk,
                restriction_id=restriction.pk,
                reason="Restriction no longer required",
                actor=self.actor,
            ),
            lambda: update_event_attendee_discovery_config(
                event_id=self.event.pk,
                actor=self.actor,
                is_enabled=False,
                expected_revision=1,
            ),
        )

        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes), repr(outcomes))
        restriction.refresh_from_db()
        discovery = EventAttendeeDiscoveryConfig.objects.get(event=self.event)
        self.assertIsNotNone(restriction.removed_at)
        self.assertFalse(discovery.is_enabled)
        self.assertEqual(discovery.revision, 2)

    def test_preference_and_restriction_updates_serialize_and_restriction_wins(self):
        outcomes = self._run_concurrently(
            lambda: update_community_attendance_visibility(
                person_id=self.person.pk,
                user_id=self.member_user.pk,
                attendance_visible=True,
                request=self.request,
            ),
            lambda: create_attendance_restriction(
                person_id=self.person.pk,
                event_id=self.event.pk,
                reason="Concurrent safeguarding restriction",
                actor=self.actor,
            ),
        )

        self.assertEqual(len(outcomes), 2)
        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes))
        visible = visible_attendee_queryset(event_id=self.event.pk, user=self.member_user)
        self.assertFalse(visible.filter(person_id=self.person.pk).exists())

    def test_concurrent_global_and_event_preferences_serialize(self):
        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
        )
        outcomes = self._run_concurrently(
            lambda: update_community_attendance_visibility(
                person_id=self.person.pk,
                user_id=self.member_user.pk,
                attendance_visible=False,
                request=self.request,
            ),
            lambda: update_community_event_attendance_visibility(
                person_id=self.person.pk,
                event_public_id=str(self.event.public_id),
                attendance_visible=True,
                request=self.request,
            ),
        )

        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes), repr(outcomes))
        self.person.community_profile.refresh_from_db()
        participation.refresh_from_db()
        self.assertFalse(self.person.community_profile.attendance_visible)
        self.assertTrue(participation.attendance_visible)

    def _create_registered_participation(self, *, attendance_visible=None, lifecycle=None):
        EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            eligibility_policy={"require_active_membership": True},
            capacity=1,
        )
        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=lifecycle or EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
            attendance_visible=attendance_visible,
            registered_at=timezone.now(),
        )
        ticket = Ticket.objects.create(participation=participation)
        return participation, ticket

    def test_global_preference_update_overlapping_cancellation_preserves_integrity(self):
        participation, ticket = self._create_registered_participation()
        outcomes = self._run_concurrently(
            lambda: update_community_attendance_visibility(
                person_id=self.person.pk,
                user_id=self.member_user.pk,
                attendance_visible=False,
                request=self.request,
            ),
            lambda: cancel_registration(
                participation_id=participation.pk,
                actor=self.member_user,
                community_owner=True,
            ),
        )

        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes), repr(outcomes))
        self.person.community_profile.refresh_from_db()
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertFalse(self.person.community_profile.attendance_visible)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(ticket.is_current)
        self.assertEqual(registration_metrics(event_id=self.event.pk)["occupied_capacity"], 0)
        self.assertEqual(community_confirmed_attendee_queryset(event_id=self.event.pk).count(), 0)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED, entity_id=str(participation.pk)).exists())

    def test_event_preference_update_overlapping_cancellation_preserves_override(self):
        participation, ticket = self._create_registered_participation()
        outcomes = self._run_concurrently(
            lambda: update_community_event_attendance_visibility(
                person_id=self.person.pk,
                event_public_id=str(self.event.public_id),
                attendance_visible=True,
                request=self.request,
            ),
            lambda: cancel_registration(
                participation_id=participation.pk,
                actor=self.member_user,
                community_owner=True,
            ),
        )

        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes), repr(outcomes))
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertTrue(participation.attendance_visible)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(ticket.is_current)
        self.assertEqual(registration_metrics(event_id=self.event.pk)["occupied_capacity"], 0)
        self.assertEqual(community_confirmed_attendee_queryset(event_id=self.event.pk).count(), 0)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED, entity_id=str(participation.pk)).exists())

    @patch("events.registration_services.SecureTicketCredentialService")
    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    def test_event_preference_update_overlapping_rejoin_preserves_explicit_override(self, issuer_class):
        issuer_class.return_value.issue.return_value = {
            "credential": "concurrency-test-credential",
            "credential_digest": "a" * 64,
            "credential_ciphertext": b"encrypted",
            "credential_nonce": b"0123456789ab",
            "credential_key_version": "test-v1",
        }
        participation, original_ticket = self._create_registered_participation(
            attendance_visible=False,
            lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
        )
        original_ticket.status = Ticket.Status.REVOKED
        original_ticket.is_current = False
        original_ticket.revoked_at = timezone.now()
        original_ticket.save(update_fields=["status", "is_current", "revoked_at", "updated_at"])
        outcomes = self._run_concurrently(
            lambda: update_community_event_attendance_visibility(
                person_id=self.person.pk,
                event_public_id=str(self.event.public_id),
                attendance_visible=False,
                request=self.request,
            ),
            lambda: register_native(
                event_id=self.event.pk,
                user_id=self.member_user.pk,
                allow_rejoin=True,
            ),
        )

        self.assertFalse(any(isinstance(outcome, Exception) for outcome in outcomes), repr(outcomes))
        participation.refresh_from_db()
        current_tickets = list(Ticket.objects.filter(participation=participation, is_current=True))
        self.assertFalse(participation.attendance_visible)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertEqual(participation.registration_method, EventParticipation.RegistrationMethod.NATIVE)
        self.assertEqual(len(current_tickets), 1)
        self.assertFalse(original_ticket.is_current)
        self.assertEqual(registration_metrics(event_id=self.event.pk)["occupied_capacity"], 1)
        self.assertEqual(community_confirmed_attendee_queryset(event_id=self.event.pk).count(), 1)
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.EVENT_REGISTRATION_REJOINED, entity_id=str(participation.pk)).exists())

    @patch("community.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_preference_audit_failure_rolls_back_global_and_event_updates(self, _record_audit):
        with self.assertRaises(RuntimeError):
            update_community_attendance_visibility(
                person_id=self.person.pk,
                user_id=self.member_user.pk,
                attendance_visible=False,
                request=self.request,
            )
        self.person.community_profile.refresh_from_db()
        self.assertTrue(self.person.community_profile.attendance_visible)

        participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
        )
        with self.assertRaises(RuntimeError):
            update_community_event_attendance_visibility(
                person_id=self.person.pk,
                event_public_id=str(self.event.public_id),
                attendance_visible=False,
                request=self.request,
            )
        participation.refresh_from_db()
        self.assertIsNone(participation.attendance_visible)
