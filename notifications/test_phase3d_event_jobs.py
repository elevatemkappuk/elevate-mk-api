from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from events.credentials import SecureTicketCredentialService
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from notifications.event_notifications import enqueue_event_notification
from notifications.jobs import process_next_transactional_email_job
from notifications.models import TransactionalEmailJob
from django.core.exceptions import ValidationError
from people.models import Person


class Phase3DEventNotificationTests(TestCase):
    def setUp(self):
        self.person = Person.objects.create(first_name="Notify", last_name="Member", primary_email="notify@example.com")
        self.event = Event.objects.create(name="Notification Event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London")
        EventRegistrationConfig.objects.create(event=self.event)
        self.participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    @patch("notifications.jobs.send_transactional_email")
    def test_disabled_event_delivery_cancels_job_without_provider_call(self, send):
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED")
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.CANCELLED)
        send.assert_not_called()

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    @patch("notifications.jobs.send_transactional_html_email")
    @patch("notifications.jobs.send_transactional_email")
    def test_disabled_event_delivery_blocks_both_delivery_methods(self, legacy_send, html_send):
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.CANCELLED)
        legacy_send.assert_not_called()
        html_send.assert_not_called()

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
    @patch("notifications.jobs.send_transactional_html_email")
    def test_explicit_event_html_path_uses_rendered_subject_and_content(self, send_html):
        send_html.return_value = type("Result", (), {"provider_message_id": "html-provider-id"})()
        job = enqueue_event_notification(participation=self.participation, kind="EVENT_CHANGED")
        process_next_transactional_email_job()
        kwargs = send_html.call_args.kwargs
        self.assertEqual(job.refresh_from_db(), None)
        self.assertIn("Notification Event", kwargs["subject"])
        self.assertIn("Notification Event", kwargs["html_content"])
        self.assertNotIn("template_id", kwargs)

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

    @override_settings(
        EVENTS_NOTIFICATION_DELIVERY_ENABLED=True,
        EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID="42",
        EVENTS_TICKET_ACTIVE_KEY_VERSION="v1",
        EVENTS_TICKET_ACTIVE_KEY="AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=",
        EVENTS_TICKET_PREVIOUS_KEYS="{}",
    )
    @patch("notifications.jobs.send_transactional_html_email")
    def test_event_delivery_prepares_an_in_memory_qr_attachment(self, send):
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
