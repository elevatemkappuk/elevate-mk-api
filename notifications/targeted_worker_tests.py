from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from community.models import CommunityAccountInvitation
from events.models import Event, EventParticipation
from notifications.jobs import TransactionalEmailJobResult, process_targeted_transactional_email_job
from notifications.models import TransactionalEmailJob
from people.models import Person


@override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=True)
class TargetedTransactionalEmailJobTests(TestCase):
    def setUp(self):
        self.person = Person.objects.create(first_name="Synthetic", last_name="Recipient", primary_email="synthetic@example.com")
        self.event = Event.objects.create(
            name="Synthetic Acceptance Event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
        )
        self.participation = EventParticipation.objects.create(
            event=self.event,
            person=self.person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )

    def event_job(self, **overrides):
        values = {
            "participation": self.participation,
            "notification_kind": "EVENT_CANCELLED",
            "job_type": TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
            "resource_version": self.participation.registration_version,
            "template_id": "",
            "recipient_email": self.person.primary_email,
            "first_name": self.person.first_name,
            "expires_in_hours": 0,
            "available_at": timezone.now(),
        }
        values.update(overrides)
        return TransactionalEmailJob.objects.create(**values)

    def non_event_job(self, **overrides):
        invitation = CommunityAccountInvitation.objects.create(
            person=self.person,
            intended_email="other@example.com",
            expires_at=timezone.now() + timedelta(days=2),
        )
        values = {
            "invitation": invitation,
            "job_type": TransactionalEmailJob.JobType.COMMUNITY_ACTIVATION,
            "template_id": "42",
            "recipient_email": "other@example.com",
            "first_name": "Other",
            "expires_in_hours": 72,
            "available_at": timezone.now(),
        }
        values.update(overrides)
        return TransactionalEmailJob.objects.create(**values)

    @patch("notifications.jobs._process_claimed_transactional_email_job")
    def test_targeted_processing_claims_only_requested_event_job(self, process_claimed):
        requested = self.event_job()
        other = self.event_job(notification_kind="REGISTRATION_CANCELLED")
        process_claimed.return_value = TransactionalEmailJobResult(requested.pk, TransactionalEmailJob.Status.SENT)

        result = process_targeted_transactional_email_job(job_id=requested.pk)

        self.assertEqual(result.job_id, requested.pk)
        process_claimed.assert_called_once()
        requested.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(requested.status, TransactionalEmailJob.Status.PROCESSING)
        self.assertEqual(other.status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(other.attempts, 0)

    @patch("notifications.jobs._process_claimed_transactional_email_job")
    def test_targeted_processing_never_falls_back_when_requested_job_is_missing(self, process_claimed):
        other = self.event_job()

        result = process_targeted_transactional_email_job(job_id=999999)

        self.assertEqual(result.status, "REFUSED")
        self.assertEqual(result.error_code, "JOB_NOT_FOUND")
        process_claimed.assert_not_called()
        other.refresh_from_db()
        self.assertEqual(other.status, TransactionalEmailJob.Status.PENDING)

    def test_targeted_processing_refuses_non_event_and_non_pending_jobs(self):
        non_event = self.non_event_job()
        sent = self.event_job(status=TransactionalEmailJob.Status.SENT)

        non_event_result = process_targeted_transactional_email_job(job_id=non_event.pk)
        sent_result = process_targeted_transactional_email_job(job_id=sent.pk)

        self.assertEqual(non_event_result.error_code, "JOB_NOT_EVENT_OWNED")
        self.assertEqual(sent_result.error_code, "JOB_NOT_PENDING")
        non_event.refresh_from_db()
        sent.refresh_from_db()
        self.assertEqual(non_event.status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(sent.status, TransactionalEmailJob.Status.SENT)

    def test_targeted_processing_refuses_unavailable_and_locked_jobs(self):
        unavailable = self.event_job(available_at=timezone.now() + timedelta(minutes=5))
        locked = self.event_job(status=TransactionalEmailJob.Status.PROCESSING, locked_at=timezone.now())

        unavailable_result = process_targeted_transactional_email_job(job_id=unavailable.pk)
        locked_result = process_targeted_transactional_email_job(job_id=locked.pk)

        self.assertEqual(unavailable_result.error_code, "JOB_NOT_AVAILABLE")
        self.assertEqual(locked_result.error_code, "JOB_NOT_PENDING")
        unavailable.refresh_from_db()
        locked.refresh_from_db()
        self.assertEqual(unavailable.attempts, 0)
        self.assertEqual(locked.attempts, 0)

    @override_settings(EVENTS_NOTIFICATION_DELIVERY_ENABLED=False)
    def test_disabled_delivery_refuses_before_mutating_target(self):
        job = self.event_job()

        result = process_targeted_transactional_email_job(job_id=job.pk)

        self.assertEqual(result.error_code, "EVENT_NOTIFICATION_NOT_ACTIVE")
        job.refresh_from_db()
        self.assertEqual(job.status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(job.attempts, 0)

    def test_command_rejects_targeted_incompatible_arguments(self):
        with self.assertRaises(CommandError):
            call_command("process_transactional_email_jobs", "--job-id", "1", "--limit", "1")

    @patch("notifications.management.commands.process_transactional_email_jobs.process_targeted_transactional_email_job")
    def test_command_output_is_safe_and_identifies_refusal(self, process_targeted):
        process_targeted.return_value = TransactionalEmailJobResult(17, "REFUSED", error_code="JOB_NOT_FOUND")
        output = StringIO()

        call_command("process_transactional_email_jobs", "--job-id", "17", stdout=output)

        rendered = output.getvalue()
        self.assertIn("Requested job ID: 17", rendered)
        self.assertIn("Claimed: no", rendered)
        self.assertIn("JOB_NOT_FOUND", rendered)
        self.assertNotIn("synthetic@example.com", rendered)
        self.assertNotIn("<html", rendered.lower())

