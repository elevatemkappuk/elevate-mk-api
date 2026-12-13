from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from events.staff_registration_views import _notification_history_payload
from notifications.models import TransactionalEmailJob


class EventNotificationHistoryProjectionTests(SimpleTestCase):
    def job(self, **overrides):
        values = {
            "pk": 41,
            "notification_kind": "TICKET_RESEND",
            "status": TransactionalEmailJob.Status.SENT,
            "resource_version": 3,
            "ticket_id": 9,
            "ticket": SimpleNamespace(public_id="ticket-public-reference"),
            "created_at": datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
            "locked_at": None,
            "processing_started_at": None,
            "sent_at": datetime(2026, 12, 1, 10, 1, tzinfo=timezone.utc),
            "completed_at": datetime(2026, 12, 1, 10, 1, tzinfo=timezone.utc),
            "available_at": datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
            "attempts": 1,
            "max_attempts": 5,
            "last_error_code": "",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_projection_exposes_provider_acceptance_without_claiming_delivery(self):
        participation = SimpleNamespace(event_notification_jobs=[self.job()])
        row = _notification_history_payload(participation)[0][0]
        self.assertEqual(row["status"], TransactionalEmailJob.Status.SENT)
        self.assertEqual(row["provider_accepted_at"].minute, 1)
        self.assertEqual(row["ticket_reference"], "ticket-public-reference")
        self.assertNotIn("recipient_email", row)
        self.assertNotIn("last_error_message", row)
        self.assertNotIn("provider_message_id", row)

    def test_projection_maps_uncertain_and_unknown_failures_to_safe_categories(self):
        uncertain = self.job(status=TransactionalEmailJob.Status.DELIVERY_UNCERTAIN, last_error_code="TRANSACTIONAL_EMAIL_OUTCOME_UNCERTAIN")
        unknown = self.job(pk=42, status=TransactionalEmailJob.Status.FAILED, last_error_code="PRIVATE_PROVIDER_DETAIL")
        rows = _notification_history_payload(SimpleNamespace(event_notification_jobs=[uncertain, unknown]))[0]
        self.assertEqual(rows[0]["failure_category"], "delivery_uncertain")
        self.assertEqual(rows[1]["failure_category"], "delivery_failed")
