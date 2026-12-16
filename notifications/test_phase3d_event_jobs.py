from datetime import timedelta
import threading
from uuid import uuid4
from unittest import skipUnless
from unittest.mock import patch

from django.db import IntegrityError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from events.credentials import SecureTicketCredentialService
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from notifications.event_notifications import enqueue_event_notification
from notifications.jobs import (
    _claim_next_job,
    _prepare_send,
    _process_claimed_transactional_email_job,
    _event_notification_eligibility_error,
    _revalidate_event_before_provider,
    process_next_transactional_email_job,
)
from notifications.models import TransactionalEmailJob
from django.core.exceptions import ValidationError
from memberships.models import Membership
from people.models import Person


@override_settings(
    EVENTS_TICKET_ACTIVE_KEY_VERSION="phase3d-notification-test",
    EVENTS_TICKET_ACTIVE_KEY="AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI=",
    EVENTS_TICKET_PREVIOUS_KEYS="{}",
)
class Phase3DEventNotificationTests(TestCase):
    def setUp(self):
        self.person = Person.objects.create(first_name="Notify", last_name="Member", primary_email="notify@example.com")
        self.event = Event.objects.create(name="Notification Event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London")
        EventRegistrationConfig.objects.create(
            event=self.event,
            eligibility_policy={"require_active_membership": False},
        )
        self.participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    @patch("notifications.jobs.send_transactional_email")
    def test_disabled_event_delivery_leaves_pending_job_without_provider_call(self, send):
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED")
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(job.attempts, 0)
        send.assert_not_called()

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    @patch("notifications.jobs.send_transactional_html_email")
    @patch("notifications.jobs.send_transactional_email")
    def test_disabled_event_delivery_blocks_both_delivery_methods(self, legacy_send, html_send):
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.PENDING)
        legacy_send.assert_not_called()
        html_send.assert_not_called()

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    def test_disabled_worker_does_not_stale_recover_event_job(self):
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        job.status = TransactionalEmailJob.Status.PROCESSING
        job.locked_at = timezone.now() - timedelta(hours=1)
        job.processing_started_at = job.locked_at
        job.save(update_fields=["status", "locked_at", "processing_started_at", "updated_at"])

        self.assertIsNone(_claim_next_job())

        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.PROCESSING)

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    @patch("notifications.jobs.send_transactional_html_email")
    def test_explicit_event_html_path_uses_rendered_subject_and_content(self, send_html):
        send_html.return_value = type("Result", (), {"provider_message_id": "html-provider-id"})()
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        self.participation.reconfirmation_deadline = timezone.now() + timedelta(hours=2)
        self.participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline", "updated_at"])
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        process_next_transactional_email_job()
        kwargs = send_html.call_args.kwargs
        self.assertEqual(job.refresh_from_db(), None)
        self.assertIn("Notification Event", kwargs["subject"])
        self.assertIn("Notification Event", kwargs["html_content"])
        self.assertNotIn("template_id", kwargs)

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    @patch("notifications.jobs.send_transactional_html_email")
    def test_event_reinstated_html_path_uses_no_qr_attachment(self, send_html):
        send_html.return_value = type("Result", (), {"provider_message_id": "html-provider-id"})()
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        self.participation.reconfirmation_deadline = timezone.now() + timedelta(hours=2)
        self.participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline", "updated_at"])
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_REINSTATED")

        process_next_transactional_email_job()

        kwargs = send_html.call_args.kwargs
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.SENT)
        self.assertIn("Event reinstated", kwargs["subject"])
        self.assertIn("EVENT REINSTATED", kwargs["html_content"])
        self.assertIsNone(kwargs["attachments"])

    @override_settings(
        EVENTS_NOTIFICATION_DELIVERY_ENABLED=True,
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY="AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("notifications.jobs.send_transactional_html_email")
    def test_explicit_event_html_path_builds_qr_in_memory_for_eligible_ticket(self, send_html):
        send_html.return_value = type("Result", (), {"provider_message_id": "html-provider-id"})()
        ticket_id = uuid4()
        material = SecureTicketCredentialService().issue(participation=self.participation, ticket_public_id=ticket_id)
        ticket = Ticket.objects.create(
            participation=self.participation,
            public_id=ticket_id,
            credential_digest=material.credential_digest,
            credential_ciphertext=material.credential_ciphertext,
            credential_nonce=material.credential_nonce,
            credential_key_version=material.credential_key_version,
        )
        enqueue_event_notification(participation=self.participation, kind="TICKET_RESEND", ticket=ticket)
        process_next_transactional_email_job()
        attachment = send_html.call_args.kwargs["attachments"][0]
        self.assertEqual(attachment["name"], "elevate-mk-ticket.png")
        self.assertTrue(attachment["content"].startswith(b"\x89PNG\r\n\x1a\n"))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True, EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID="42")
    @patch("notifications.jobs.send_transactional_html_email")
    def test_obsolete_version_is_cancelled_before_provider_call(self, send):
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED")
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_version", "updated_at"])
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.CANCELLED)
        send.assert_not_called()

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    @patch("notifications.jobs.send_transactional_html_email")
    def test_final_event_revalidation_suppresses_changed_recipient_without_substitution(self, send_html):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        claimed = _claim_next_job()
        original_prepare = _prepare_send

        def prepare_then_change_recipient(job_id):
            prepared = original_prepare(job_id)
            self.person.primary_email = "changed@example.com"
            self.person.save(update_fields=["primary_email", "updated_at"])
            return prepared

        with patch("notifications.jobs._prepare_send", side_effect=prepare_then_change_recipient):
            result = _process_claimed_transactional_email_job(claimed)

        job.refresh_from_db()
        self.assertEqual(result.status, TransactionalEmailJob.Status.CANCELLED)
        self.assertEqual(job.last_error_code, "EVENT_NOTIFICATION_OBSOLETE")
        self.assertEqual(job.recipient_email, "notify@example.com")
        send_html.assert_not_called()

    @override_settings(
        EVENTS_NOTIFICATION_DELIVERY_ENABLED=True,
        EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID="42",
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY="AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("notifications.jobs.send_transactional_html_email")
    def test_event_delivery_prepares_an_in_memory_qr_attachment(self, send):
        send.return_value = type("Result", (), {"provider_message_id": "qr-provider-id"})()
        ticket_id = uuid4()
        material = SecureTicketCredentialService().issue(participation=self.participation, ticket_public_id=ticket_id)
        ticket = Ticket.objects.create(
            participation=self.participation,
            public_id=ticket_id,
            credential_digest=material.credential_digest,
            credential_ciphertext=material.credential_ciphertext,
            credential_nonce=material.credential_nonce,
            credential_key_version=material.credential_key_version,
        )
        enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED", ticket=ticket)
        process_next_transactional_email_job()
        self.assertTrue(send.call_args.kwargs["attachments"][0]["content"].startswith(b"\x89PNG\r\n\x1a\n"))

    def test_ticket_event_job_owns_the_participation_and_ticket_as_one_resource(self):
        ticket = Ticket.objects.create(participation=self.participation)
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED", ticket=ticket)
        self.assertEqual(job.participation_id, self.participation.pk)
        self.assertEqual(job.ticket_id, ticket.pk)

    def test_event_job_rejects_a_ticket_from_another_participation(self):
        other_person = Person.objects.create(first_name="Other", last_name="Member", primary_email="other@example.com")
        other = EventParticipation.objects.create(event=self.event, person=other_person)
        ticket = Ticket.objects.create(participation=other)
        with self.assertRaises(ValidationError):
            enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED", ticket=ticket)

    def test_lifecycle_enqueue_is_idempotent_for_same_resource_version(self):
        first = enqueue_event_notification(participation=self.participation, kind="EVENT_CANCELLED")
        second = enqueue_event_notification(participation=self.participation, kind="EVENT_CANCELLED")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(TransactionalEmailJob.objects.filter(deduplication_key=first.deduplication_key).count(), 1)

    def test_unrelated_integrity_failure_is_not_treated_as_deduplication(self):
        with patch.object(TransactionalEmailJob.objects, "create", side_effect=IntegrityError("unexpected constraint")):
            with self.assertRaises(IntegrityError):
                enqueue_event_notification(participation=self.participation, kind="EVENT_CANCELLED")

    def test_ticket_resend_enqueue_has_distinct_attempt_identity(self):
        first = enqueue_event_notification(participation=self.participation, kind="TICKET_RESEND")
        second = enqueue_event_notification(participation=self.participation, kind="TICKET_RESEND")
        self.assertNotEqual(first.pk, second.pk)
        self.assertNotEqual(first.deduplication_key, second.deduplication_key)
        self.assertIn(":attempt:", first.deduplication_key)

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_final_event_revalidation_releases_when_delivery_is_disabled(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        _claim_next_job()
        _prepare_send(job.id)
        with override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False):
            self.assertFalse(_revalidate_event_before_provider(job.id))
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(job.attempts, 0)

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_final_event_revalidation_suppresses_a_superseded_version(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        _claim_next_job()
        _prepare_send(job.id)
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_version", "updated_at"])
        self.assertFalse(_revalidate_event_before_provider(job.id))
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.CANCELLED)
        self.assertEqual(job.last_error_code, "EVENT_NOTIFICATION_OBSOLETE")

    def _make_pending_reconfirmation(self):
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        self.participation.reconfirmation_deadline = timezone.now() + timedelta(hours=2)
        self.participation.save(update_fields=["registration_lifecycle", "reconfirmation_deadline", "updated_at"])

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_final_revalidation_rejects_expired_reconfirmation(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="RECONFIRMATION_REQUESTED")
        _claim_next_job()
        _prepare_send(job.id)
        self.participation.reconfirmation_deadline = timezone.now() - timedelta(seconds=1)
        self.participation.save(update_fields=["reconfirmation_deadline", "updated_at"])
        self.assertFalse(_revalidate_event_before_provider(job.id))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_final_revalidation_rejects_reconfirmed_notification(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        _claim_next_job()
        _prepare_send(job.id)
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_lifecycle", "registration_version", "updated_at"])
        self.assertFalse(_revalidate_event_before_provider(job.id))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_legitimate_reconfirmation_remains_eligible_at_final_revalidation(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="RECONFIRMATION_REQUESTED")
        _claim_next_job()
        prepared = _prepare_send(job.id)
        self.assertTrue(_revalidate_event_before_provider(job.id, prepared_recipient_email=prepared["recipient_email"]))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_obsolete_reinstatement_notification_is_suppressed_after_lifecycle_change(self):
        self._make_pending_reconfirmation()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_REINSTATED")
        _claim_next_job()
        _prepare_send(job.id)
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_lifecycle", "registration_version", "updated_at"])
        self.assertFalse(_revalidate_event_before_provider(job.id))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_final_revalidation_rejects_event_cancellation_after_reinstatement(self):
        self.event.status = Event.Status.CANCELLED
        self.event.cancellation_reason = "Synthetic cancellation"
        self.event.cancelled_at = timezone.now()
        self.event.save(update_fields=["status", "cancellation_reason", "cancelled_at", "updated_at"])
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CANCELLED")
        _claim_next_job()
        _prepare_send(job.id)
        self.event.status = Event.Status.SCHEDULED
        self.event.cancellation_reason = ""
        self.event.cancelled_at = None
        self.event.save(update_fields=["status", "cancellation_reason", "cancelled_at", "updated_at"])
        self.assertFalse(_revalidate_event_before_provider(job.id))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_legitimate_event_cancellation_remains_eligible(self):
        self.event.status = Event.Status.CANCELLED
        self.event.cancellation_reason = "Synthetic cancellation"
        self.event.cancelled_at = timezone.now()
        self.event.save(update_fields=["status", "cancellation_reason", "cancelled_at", "updated_at"])
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CANCELLED")
        _claim_next_job()
        _prepare_send(job.id)
        self.assertTrue(_revalidate_event_before_provider(job.id))

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_ticket_notification_is_suppressed_when_required_membership_ends(self):
        config = self.event.registration_config
        config.eligibility_policy = {"require_active_membership": True}
        config.save(update_fields=["eligibility_policy", "updated_at"])
        membership = Membership.objects.create(
            person=self.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.STAFF,
        )
        ticket_id = uuid4()
        material = SecureTicketCredentialService().issue(participation=self.participation, ticket_public_id=ticket_id)
        ticket = Ticket.objects.create(
            participation=self.participation,
            public_id=ticket_id,
            credential_digest=material.credential_digest,
            credential_ciphertext=material.credential_ciphertext,
            credential_nonce=material.credential_nonce,
            credential_key_version=material.credential_key_version,
        )
        job = enqueue_event_notification(participation=self.participation, kind="TICKET_RESEND", ticket=ticket)
        membership.status = Membership.Status.FORMER
        membership.ended_at = timezone.localdate()
        membership.save(update_fields=["status", "ended_at", "updated_at"])
        self.assertEqual(
            _event_notification_eligibility_error(job=job, participation=self.participation, ticket=ticket),
            "EVENT_NOTIFICATION_TICKET_NOT_CURRENT",
        )

    def test_cancellation_notification_remains_eligible_when_ticket_is_invalid(self):
        self.participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
        self.participation.status = EventParticipation.Status.CANCELLED
        self.participation.save(update_fields=["registration_lifecycle", "status", "updated_at"])
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_CANCELLED")
        self.assertIsNone(_event_notification_eligibility_error(job=job, participation=self.participation, ticket=None))


@skipUnless(connection.vendor == "postgresql", "Row-lock ordering requires PostgreSQL")
class Phase3FNotificationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    def test_concurrent_final_validation_uses_one_deterministic_lock_order(self):
        person = Person.objects.create(first_name="Concurrent", last_name="Member", primary_email="concurrent@example.com")
        event = Event.objects.create(name="Concurrent Event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London")
        EventRegistrationConfig.objects.create(event=event, eligibility_policy={"require_active_membership": False})
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            reconfirmation_deadline=timezone.now() + timedelta(hours=2),
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        job = enqueue_event_notification(participation=participation, kind="EVENT_CHANGED")
        job.status = TransactionalEmailJob.Status.PROCESSING
        job.save(update_fields=["status", "updated_at"])

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def validate_in_worker_connection():
            connection.close()
            try:
                barrier.wait(timeout=5)
                results.append(_revalidate_event_before_provider(job.pk))
            except Exception as exc:  # pragma: no cover - asserted by the parent thread
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=validate_in_worker_connection) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [True, True])
