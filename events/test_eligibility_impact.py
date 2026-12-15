import threading
from datetime import date, timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import (
    confirm_eligibility_policy_impact,
    preview_eligibility_policy_impact,
    update_registration_config,
)
from memberships.models import Membership
from notifications.models import TransactionalEmailJob
from people.models import Person


class EligibilityImpactServiceTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.person = Person.objects.create(first_name="Impact", last_name="Member", primary_email="impact@example.com")
        self.user = User.objects.create_user(email="impact@example.com", password="password", person=self.person)
        self.membership = Membership.objects.create(
            person=self.person,
            status=Membership.Status.FORMER,
            joined_at=date(2024, 1, 1),
            ended_at=date(2026, 1, 1),
            membership_source=Membership.Source.STAFF,
        )
        self.actor = User.objects.create_user(
            email="impact-admin@example.com",
            password="password",
            person_first_name="Impact",
            person_last_name="Administrator",
            person_primary_email="impact-admin@example.com",
        )
        self.event = Event.objects.create(name="Eligibility Impact Event", start_at=now + timedelta(days=3), timezone="Europe/London")
        self.config = EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            eligibility_policy={
                "require_community_access": True,
                "require_active_membership": False,
                "require_usable_email": False,
            },
            capacity=2,
        )
        self.participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registered_at=now,
        )
        self.ticket = Ticket.objects.create(participation=self.participation)
        self.proposed_policy = {
            "require_community_access": True,
            "require_active_membership": True,
            "require_usable_email": False,
        }

    def _preview(self):
        return preview_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=self.proposed_policy,
        )

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_preview_is_privacy_safe_and_deterministic(self, _has_capability):
        result = self._preview()

        self.assertEqual(result["affected_count"], 1)
        self.assertEqual(result["affected"][0]["participation_id"], self.participation.pk)
        self.assertEqual(result["affected"][0]["person"]["display_name"], str(self.person))
        self.assertNotIn("email", result["affected"][0]["person"])
        self.assertEqual(result["affected"][0]["ticket_status"], Ticket.Status.ISSUED)
        self.assertEqual(result["affected"][0]["cancellation_reasons"], ["ACTIVE_MEMBERSHIP_REQUIRED"])
        self.assertTrue(result["impact_token"])

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_ordinary_policy_update_requires_impact_confirmation(self, _has_capability):
        with self.assertRaisesMessage(ValidationError, "eligibility_impact_confirmation_required"):
            update_registration_config(
                event_id=self.event.pk,
                actor=self.actor,
                expected_revision=self.config.revision,
                eligibility_policy=self.proposed_policy,
            )
        self.config.refresh_from_db()
        self.assertEqual(self.config.revision, 1)
        self.assertFalse(EventParticipation.objects.filter(registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED).exists())

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_zero_impact_policy_update_remains_ordinary(self, _has_capability):
        policy = {
            "require_community_access": True,
            "require_active_membership": False,
            "require_usable_email": True,
        }
        updated = update_registration_config(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=policy,
        )
        self.assertEqual(updated.revision, 2)
        self.assertEqual(updated.eligibility_policy, policy)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_confirmation_cancels_registration_revokes_ticket_and_queues_notification(self, _has_capability):
        preview = self._preview()
        result = confirm_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=self.proposed_policy,
            impact_token=preview["impact_token"],
            confirm=True,
        )

        self.assertEqual(result["cancelled_count"], 1)
        self.participation.refresh_from_db()
        self.ticket.refresh_from_db()
        self.config.refresh_from_db()
        self.assertEqual(self.config.revision, 2)
        self.assertEqual(self.participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertFalse(self.ticket.is_current)
        self.assertEqual(self.ticket.status, Ticket.Status.REVOKED)
        self.assertTrue(TransactionalEmailJob.objects.filter(
            participation=self.participation,
            notification_kind="REGISTRATION_CANCELLED",
        ).exists())
        self.assertTrue(AuditEvent.objects.filter(
            action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED,
            entity_id=self.participation.pk,
        ).exists())

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_tampered_and_replayed_confirmations_are_rejected(self, _has_capability):
        preview = self._preview()
        with self.assertRaises(ValidationError):
            confirm_eligibility_policy_impact(
                event_id=self.event.pk,
                actor=self.actor,
                expected_revision=self.config.revision,
                eligibility_policy=self.proposed_policy,
                impact_token=preview["impact_token"] + "tampered",
                confirm=True,
            )

        confirm_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=self.proposed_policy,
            impact_token=preview["impact_token"],
            confirm=True,
        )
        with self.assertRaises(ValidationError):
            confirm_eligibility_policy_impact(
                event_id=self.event.pk,
                actor=self.actor,
                expected_revision=1,
                eligibility_policy=self.proposed_policy,
                impact_token=preview["impact_token"],
                confirm=True,
            )

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_external_participation_is_preserved(self, _has_capability):
        external_person = Person.objects.create(first_name="External", last_name="Guest", primary_email="external@example.com")
        external = EventParticipation.objects.create(
            event=self.event,
            person=external_person,
            registration_method=EventParticipation.RegistrationMethod.EXTERNAL,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
        )
        external_ticket = Ticket.objects.create(participation=external)
        preview = self._preview()
        confirm_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=self.proposed_policy,
            impact_token=preview["impact_token"],
            confirm=True,
        )
        external.refresh_from_db()
        external_ticket.refresh_from_db()
        self.assertEqual(external.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertTrue(external_ticket.is_current)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_overdue_pending_reconfirmation_is_not_reported_or_mutated_by_preview(self, _has_capability):
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        self.participation.reconfirmation_deadline = timezone.now() - timedelta(seconds=1)
        self.participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline", "updated_at"])
        result = self._preview()
        self.participation.refresh_from_db()
        self.assertEqual(result["affected_count"], 0)
        self.assertEqual(self.participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertTrue(self.ticket.is_current)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_stale_participant_state_rejects_confirmation_without_policy_mutation(self, _has_capability):
        preview = self._preview()
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_version", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "affected registrations changed"):
            confirm_eligibility_policy_impact(
                event_id=self.event.pk,
                actor=self.actor,
                expected_revision=self.config.revision,
                eligibility_policy=self.proposed_policy,
                impact_token=preview["impact_token"],
                confirm=True,
            )
        self.config.refresh_from_db()
        self.assertEqual(self.config.revision, 1)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_created_native_registration_is_included(self, _has_capability):
        self.config.eligibility_policy = {
            "require_active_membership": False,
        }
        self.config.save(update_fields=["eligibility_policy", "updated_at"])
        staff_person = Person.objects.create(first_name="Staff", last_name="Contact", primary_email="staff-contact@example.com")
        Membership.objects.create(
            person=staff_person,
            status=Membership.Status.FORMER,
            joined_at=date(2024, 1, 1),
            ended_at=date(2026, 1, 1),
            membership_source=Membership.Source.STAFF,
        )
        staff_participation = EventParticipation.objects.create(
            event=self.event,
            person=staff_person,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
        )
        Ticket.objects.create(participation=staff_participation)
        proposed = {
            "require_active_membership": True,
        }
        self.config.refresh_from_db()
        result = preview_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=proposed,
        )
        self.assertEqual(result["affected_count"], 2)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_contact_without_membership_requires_impact_confirmation_before_policy_update(self, _has_capability):
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
        self.participation.status = EventParticipation.Status.CANCELLED
        self.participation.save(update_fields=["registration_lifecycle", "status", "updated_at"])
        contact = Person.objects.create(
            first_name="Contact",
            last_name="Without Membership",
            primary_email="contact-without-membership@example.com",
            record_type=Person.RecordType.STAFF,
        )
        participation = EventParticipation.objects.create(
            event=self.event,
            person=contact,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
        )
        Ticket.objects.create(participation=participation)
        self.config.eligibility_policy = {
            "require_active_membership": False,
        }
        self.config.save(update_fields=["eligibility_policy", "updated_at"])
        proposed = {
            "require_active_membership": True,
        }

        with self.assertRaisesMessage(ValidationError, "eligibility_impact_confirmation_required"):
            update_registration_config(
                event_id=self.event.pk,
                actor=self.actor,
                expected_revision=self.config.revision,
                eligibility_policy=proposed,
            )
        self.config.refresh_from_db()
        participation.refresh_from_db()
        self.assertFalse(self.config.eligibility_policy["require_active_membership"])
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)

        preview = preview_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=proposed,
        )
        self.assertEqual(preview["affected_count"], 1)
        self.assertEqual(preview["affected"][0]["participation_id"], participation.pk)
        self.assertEqual(preview["affected"][0]["cancellation_reasons"], ["ACTIVE_MEMBERSHIP_REQUIRED"])

        result = confirm_eligibility_policy_impact(
            event_id=self.event.pk,
            actor=self.actor,
            expected_revision=self.config.revision,
            eligibility_policy=proposed,
            impact_token=preview["impact_token"],
            confirm=True,
        )
        self.assertEqual(result["cancelled_count"], 1)
        participation.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)

    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_persistence_failure_rolls_back_policy_and_participation(self, _has_capability):
        preview = self._preview()
        with patch("events.registration_services.enqueue_event_notification", side_effect=RuntimeError("notification unavailable")):
            with self.assertRaises(RuntimeError):
                confirm_eligibility_policy_impact(
                    event_id=self.event.pk,
                    actor=self.actor,
                    expected_revision=self.config.revision,
                    eligibility_policy=self.proposed_policy,
                    impact_token=preview["impact_token"],
                    confirm=True,
                )
        self.config.refresh_from_db()
        self.participation.refresh_from_db()
        self.assertEqual(self.config.revision, 1)
        self.assertEqual(self.participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)


@skipUnless(connection.vendor == "postgresql", "Row-lock ordering requires PostgreSQL")
class EligibilityImpactConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @patch("events.registration_services.record_audit_event")
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_concurrent_confirmation_has_one_winner(self, _has_capability, _record_audit_event):
        now = timezone.now()
        person = Person.objects.create(first_name="Concurrent", last_name="Impact", primary_email="concurrent-impact@example.com")
        User.objects.create_user(email="concurrent-impact@example.com", password="password", person=person)
        Membership.objects.create(
            person=person,
            status=Membership.Status.FORMER,
            joined_at=date(2024, 1, 1),
            ended_at=date(2026, 1, 1),
            membership_source=Membership.Source.STAFF,
        )
        actor = User.objects.create_user(
            email="concurrent-impact-admin@example.com",
            password="password",
            person_first_name="Concurrent",
            person_last_name="Administrator",
            person_primary_email="concurrent-impact-admin@example.com",
        )
        event = Event.objects.create(name="Concurrent Impact Event", start_at=now + timedelta(days=3), timezone="Europe/London")
        config = EventRegistrationConfig.objects.create(event=event, eligibility_policy={"require_active_membership": False}, capacity=1)
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
        )
        Ticket.objects.create(participation=participation)
        proposed_policy = {"require_active_membership": True}
        preview = preview_eligibility_policy_impact(
            event_id=event.pk,
            actor=actor,
            expected_revision=config.revision,
            eligibility_policy=proposed_policy,
        )
        barrier = threading.Barrier(2)
        outcomes = []

        def worker():
            connection.close()
            try:
                barrier.wait(timeout=5)
                confirm_eligibility_policy_impact(
                    event_id=event.pk,
                    actor=actor,
                    expected_revision=1,
                    eligibility_policy=proposed_policy,
                    impact_token=preview["impact_token"],
                    confirm=True,
                )
                outcomes.append("applied")
            except ValidationError:
                outcomes.append("stale")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(outcomes), ["applied", "stale"])
