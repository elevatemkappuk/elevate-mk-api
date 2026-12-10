from datetime import timedelta
from threading import Barrier, Thread
from unittest import skipUnless

from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from unittest.mock import patch

from events.agenda_services import (
    create_agenda_item,
    delete_agenda_item,
    publish_agenda,
    unpublish_agenda,
    update_agenda_item,
)
from events.models import Event, EventAgenda, EventAgendaItem
from events.services import reschedule_event, transition_event


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row-level locking semantics.")
class AgendaArchiveConcurrencyTests(TransactionTestCase):
    """Verify archive revalidation against genuine concurrent Agenda writes."""

    reset_sequences = True

    def setUp(self):
        self.start = timezone.now().replace(microsecond=0) + timedelta(days=2)
        self.event = Event.objects.create(
            name="Concurrent Agenda event",
            start_at=self.start,
            end_at=self.start + timedelta(hours=4),
            timezone="UTC",
        )
        self.agenda = EventAgenda.objects.create(event=self.event)
        self.item = EventAgendaItem.objects.create(
            agenda=self.agenda,
            title="Existing item",
            start_at=self.start + timedelta(hours=1),
        )

    def _archive_after_lock(self, barrier, errors):
        close_old_connections()
        try:
            with transaction.atomic():
                locked = Event.objects.select_for_update().get(pk=self.event.pk)
                barrier.wait(timeout=10)
                transition_event(event=locked, actor=None, transition="archive")
        except Exception as error:  # surfaced by the assertion in the caller
            errors.append(error)
        finally:
            close_old_connections()

    def _run_against_archive(self, mutation):
        barrier = Barrier(2)
        archive_errors = []
        mutation_errors = []

        def mutate():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                mutation()
            except Exception as error:
                mutation_errors.append(error)
            finally:
                close_old_connections()

        archive_thread = Thread(target=self._archive_after_lock, args=(barrier, archive_errors))
        mutation_thread = Thread(target=mutate)
        with patch("events.agenda_services.user_has_capability", return_value=True), patch(
            "events.agenda_services.record_audit_event"
        ), patch("events.services.record_audit_event"):
            archive_thread.start()
            mutation_thread.start()
            archive_thread.join(timeout=15)
            mutation_thread.join(timeout=15)

        self.assertFalse(archive_thread.is_alive(), "archive worker did not finish")
        self.assertFalse(mutation_thread.is_alive(), "mutation worker did not finish")
        self.assertEqual(archive_errors, [])
        self.assertEqual(len(mutation_errors), 1, mutation_errors)
        self.assertTrue(Event.objects.get(pk=self.event.pk).is_archived)
        return mutation_errors[0]

    def test_archive_rejects_concurrent_item_creation_after_lock_revalidation(self):
        error = self._run_against_archive(
            lambda: create_agenda_item(
                event_id=self.event.pk,
                title="Blocked item",
                start_at=self.start + timedelta(hours=2),
                expected_agenda_revision=self.agenda.revision,
                actor=None,
            )
        )
        self.assertIn("Archived Events are read-only", str(error))
        self.assertFalse(EventAgendaItem.objects.filter(title="Blocked item").exists())

    def test_archive_rejects_concurrent_item_edit_after_lock_revalidation(self):
        error = self._run_against_archive(
            lambda: update_agenda_item(
                event_id=self.event.pk,
                item_id=self.item.pk,
                expected_revision=self.item.revision,
                title="Blocked edit",
                actor=None,
            )
        )
        self.assertIn("Archived Events are read-only", str(error))
        self.assertEqual(EventAgendaItem.objects.get(pk=self.item.pk).title, "Existing item")

    def test_archive_rejects_concurrent_item_removal_after_lock_revalidation(self):
        error = self._run_against_archive(
            lambda: delete_agenda_item(
                event_id=self.event.pk,
                item_id=self.item.pk,
                expected_revision=self.item.revision,
                expected_agenda_revision=self.agenda.revision,
                expected_agenda_publication_status=self.agenda.publication_status,
                expected_agenda_item_count=1,
                actor=None,
            )
        )
        self.assertIn("Archived Events are read-only", str(error))
        self.assertTrue(EventAgendaItem.objects.filter(pk=self.item.pk).exists())

    def test_archive_rejects_concurrent_publication_changes_after_lock_revalidation(self):
        publish_error = self._run_against_archive(
            lambda: publish_agenda(
                event_id=self.event.pk,
                expected_agenda_revision=self.agenda.revision,
                actor=None,
            )
        )
        self.assertIn("Archived Events are read-only", str(publish_error))

        self.agenda.refresh_from_db()
        unpublish_error = self._run_against_archive(
            lambda: unpublish_agenda(
                event_id=self.event.pk,
                expected_agenda_revision=self.agenda.revision,
                actor=None,
            )
        )
        self.assertIn("Archived Events are read-only", str(unpublish_error))

    def test_archive_rejects_concurrent_schedule_change_after_lock_revalidation(self):
        self.event.status = Event.Status.POSTPONED
        self.event.save(update_fields=["status", "updated_at"])
        error = self._run_against_archive(
            lambda: reschedule_event(
                event=Event.objects.get(pk=self.event.pk),
                actor=None,
                start_at=self.start + timedelta(minutes=30),
                end_at=self.start + timedelta(hours=4, minutes=30),
                timezone_name="UTC",
                reason="Concurrent schedule test",
                agenda_mode="REJECT_INVALID",
            )
        )
        self.assertIn("Archived Events are read-only", str(error))
        self.assertEqual(Event.objects.get(pk=self.event.pk).status, Event.Status.POSTPONED)
