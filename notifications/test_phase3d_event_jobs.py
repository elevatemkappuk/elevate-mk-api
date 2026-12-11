from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from events.models import Event, EventParticipation, EventRegistrationConfig
from notifications.event_notifications import enqueue_event_notification
from notifications.jobs import process_next_transactional_email_job
from notifications.models import TransactionalEmailJob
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

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True, EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID="42")
    @patch("notifications.jobs.send_transactional_email")
    def test_obsolete_version_is_cancelled_before_provider_call(self, send):
        job = enqueue_event_notification(participation=self.participation, kind="REGISTRATION_STAFF_CREATED")
        self.participation.registration_version += 1
        self.participation.save(update_fields=["registration_version", "updated_at"])
        process_next_transactional_email_job()
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.CANCELLED)
        send.assert_not_called()
