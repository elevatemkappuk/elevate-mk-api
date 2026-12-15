import threading
from datetime import date, timedelta
from unittest import mock, skipUnless

from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from config.test_utils import test_actor
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import registration_metrics
from memberships.models import Membership
from memberships.services import MembershipEndingConflict, end_membership
from notifications.models import TransactionalEmailJob
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment


class GovernedMembershipEndingTests(TestCase):
    def setUp(self):
        self.person = Person.objects.create(first_name="Member", last_name="Ending", primary_email="ending@example.com")
        self.membership = Membership.objects.create(
            person=self.person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 1, 1),
            membership_source=Membership.Source.STAFF,
        )
        self.actor = User.objects.create_user(
            email="membership-admin@example.com",
            password="password",
            person_first_name="Membership",
            person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        role, _ = StaffRole.objects.get_or_create(
            code=StaffRole.CRM_MANAGER,
            defaults={"name": "CRM Manager", "family": StaffRole.CRM_ROLE_FAMILY, "is_active": True},
        )
        StaffRoleAssignment.objects.assign_role(user=self.actor, role=role, assigned_by=test_actor())

    def _participation(self, *, require_membership, capacity=None, lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED, method=EventParticipation.RegistrationMethod.NATIVE):
        event = Event.objects.create(name="Membership Event", start_at=timezone.now() + timedelta(days=3), timezone="Europe/London")
        EventRegistrationConfig.objects.create(event=event, capacity=capacity, eligibility_policy={"require_active_membership": require_membership})
        participation = EventParticipation.objects.create(
            event=event,
            person=self.person,
            registration_lifecycle=lifecycle,
            registration_method=method,
            registered_at=timezone.now(),
        )
        ticket = Ticket.objects.create(participation=participation)
        return participation, ticket

    def test_members_only_participation_ticket_notification_and_audit_are_governed(self):
        participation, ticket = self._participation(require_membership=True, capacity=1)
        self.assertEqual(registration_metrics(event_id=participation.event_id)["occupied_capacity"], 1)

        end_membership(person_id=self.person.pk, ended_at=date(2026, 8, 30), actor=self.actor)

        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(ticket.is_current)
        self.assertEqual(ticket.status, Ticket.Status.REVOKED)
        self.assertEqual(registration_metrics(event_id=participation.event_id)["occupied_capacity"], 0)
        self.assertTrue(TransactionalEmailJob.objects.filter(
            participation=participation,
            notification_kind="REGISTRATION_CANCELLED",
        ).exists())
        self.assertTrue(AuditEvent.objects.filter(
            action=AuditEvent.Action.MEMBERSHIP_ENDED,
            actor_user=self.actor,
        ).exists())

    def test_nonmember_event_and_external_history_are_preserved(self):
        nonmember_participation, nonmember_ticket = self._participation(require_membership=False)
        external_participation, external_ticket = self._participation(
            require_membership=True,
            method=EventParticipation.RegistrationMethod.EXTERNAL,
        )

        end_membership(person_id=self.person.pk, ended_at=date(2026, 8, 30), actor=self.actor)

        nonmember_participation.refresh_from_db()
        nonmember_ticket.refresh_from_db()
        external_participation.refresh_from_db()
        external_ticket.refresh_from_db()
        self.assertEqual(nonmember_participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(nonmember_ticket.is_current)
        self.assertEqual(external_participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(external_ticket.is_current)
        self.assertFalse(TransactionalEmailJob.objects.filter(
            participation=nonmember_participation,
            notification_kind="REGISTRATION_CANCELLED",
        ).exists())

    def test_pending_reconfirmation_is_cancelled_and_reactivation_does_not_restore_it(self):
        participation, ticket = self._participation(
            require_membership=True,
            lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        )
        participation.reconfirmation_deadline = timezone.now() + timedelta(hours=2)
        participation.save(update_fields=["reconfirmation_deadline", "updated_at"])

        end_membership(person_id=self.person.pk, ended_at=date(2026, 8, 30), actor=self.actor)
        self.membership.refresh_from_db()
        self.membership.status = Membership.Status.ACTIVE
        self.membership.ended_at = None
        self.membership.save(update_fields=["status", "ended_at", "updated_at"])
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(ticket.is_current)

    def test_notification_persistence_failure_rolls_back_membership_and_lifecycle(self):
        participation, _ticket = self._participation(require_membership=True)
        with mock.patch("memberships.services.enqueue_event_notification", side_effect=RuntimeError("notification unavailable")):
            with self.assertRaises(RuntimeError):
                end_membership(person_id=self.person.pk, ended_at=date(2026, 8, 30), actor=self.actor)
        self.membership.refresh_from_db()
        participation.refresh_from_db()
        self.assertEqual(self.membership.status, Membership.Status.ACTIVE)
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)

    def test_unauthorized_direct_service_call_is_rejected(self):
        outsider = User.objects.create_user(
            email="outsider@example.com",
            password="password",
            person_first_name="Outside",
            person_last_name="Operator",
            person_primary_email="outsider@example.com",
            person_record_type=Person.RecordType.STAFF,
        )
        with self.assertRaises(MembershipEndingConflict):
            end_membership(person_id=self.person.pk, ended_at=date(2026, 8, 30), actor=outsider)
        self.membership.refresh_from_db()
        self.assertEqual(self.membership.status, Membership.Status.ACTIVE)
        self.assertTrue(AuditEvent.objects.filter(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            metadata__event_type="AUTHORIZATION_DENIED",
        ).exists())

@skipUnless(connection.vendor == "postgresql", "Row-lock ordering requires PostgreSQL")
class GovernedMembershipEndingConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @mock.patch("events.registration_services.record_audit_event")
    @mock.patch("memberships.services.record_audit_event")
    @mock.patch("staff_access.services.record_audit_event")
    def test_concurrent_membership_ending_has_one_winner_and_one_cancellation(self, _staff_audit, _membership_audit, _event_audit):
        person = Person.objects.create(first_name="Concurrent", last_name="Ending", primary_email="concurrent-ending@example.com")
        Membership.objects.create(person=person, status=Membership.Status.ACTIVE, joined_at=date(2024, 1, 1), membership_source=Membership.Source.STAFF)
        actor = User.objects.create_user(
            email="concurrent-admin@example.com",
            password="password",
            person_first_name="Concurrent",
            person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        role, _ = StaffRole.objects.get_or_create(
            code=StaffRole.CRM_MANAGER,
            defaults={"name": "CRM Manager", "family": StaffRole.CRM_ROLE_FAMILY, "is_active": True},
        )
        StaffRole.objects.get_or_create(
            code=StaffRole.CRM_ADMIN,
            defaults={"name": "CRM Administrator", "family": StaffRole.CRM_ROLE_FAMILY, "is_active": True},
        )
        StaffRoleAssignment.objects.assign_role(user=actor, role=role, assigned_by=test_actor())
        event = Event.objects.create(name="Concurrent Membership Event", start_at=timezone.now() + timedelta(days=3), timezone="Europe/London")
        EventRegistrationConfig.objects.create(event=event, eligibility_policy={"require_active_membership": True})
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        Ticket.objects.create(participation=participation)

        barrier = threading.Barrier(2)
        outcomes = []

        def end_in_worker_connection():
            connection.close()
            try:
                barrier.wait(timeout=5)
                end_membership(person_id=person.pk, ended_at=date(2026, 8, 30), actor=actor)
                outcomes.append("ended")
            except MembershipEndingConflict:
                outcomes.append("conflict")
            finally:
                connection.close()

        threads = [threading.Thread(target=end_in_worker_connection) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(outcomes), ["conflict", "ended"])
        self.assertEqual(TransactionalEmailJob.objects.filter(
            participation=participation,
            notification_kind="REGISTRATION_CANCELLED",
        ).count(), 1)
