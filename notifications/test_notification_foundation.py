from django.test import SimpleTestCase

from notifications.models import TransactionalEmailJob


class Phase3BNotificationFoundationTests(SimpleTestCase):
    def test_event_job_types_are_reserved_without_worker_activation(self):
        self.assertIn("EVENT_PARTICIPATION", TransactionalEmailJob.JobType.values)
        self.assertIn("EVENT_TICKET", TransactionalEmailJob.JobType.values)
