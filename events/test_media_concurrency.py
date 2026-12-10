from threading import Barrier, Thread
from unittest import skipUnless
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from django.utils import timezone

from events.models import Event, EventMedia
from events.services import remove_media, update_media


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row-level locking semantics.")
class EventMediaConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.event = Event.objects.create(
            name="Concurrent media event",
            start_at=timezone.now(),
            timezone="UTC",
        )
        self.media = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.GALLERY,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="events/concurrent-media.png",
            title="Initial",
        )

    def _run_same_revision(self, first, second):
        barrier = Barrier(2)
        errors = []
        results = []

        def worker(operation):
            close_old_connections()
            try:
                snapshot = EventMedia.objects.get(pk=self.media.pk)
                barrier.wait(timeout=10)
                results.append(operation(snapshot))
            except Exception as error:
                errors.append(error)
            finally:
                close_old_connections()

        with patch("events.services.record_audit_event"), patch("events.services.default_storage.delete"):
            threads = [Thread(target=worker, args=(first,)), Thread(target=worker, args=(second,))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(results), 1, results)
        self.assertEqual(len(errors), 1, errors)
        self.media.refresh_from_db()
        return errors[0]

    def test_concurrent_metadata_updates_allow_one_revision_and_reject_stale_writer(self):
        revision = self.media.revision
        error = self._run_same_revision(
            lambda media: update_media(media=media, actor=None, expected_revision=revision, title="First"),
            lambda media: update_media(media=media, actor=None, expected_revision=revision, title="Second"),
        )
        self.assertIn("has changed", str(error))
        self.assertEqual(self.media.revision, revision + 1)
        self.assertIn(self.media.title, {"First", "Second"})

    def test_concurrent_update_and_remove_cannot_delete_newer_authoritative_state(self):
        revision = self.media.revision
        error = self._run_same_revision(
            lambda media: update_media(media=media, actor=None, expected_revision=revision, title="Retained"),
            lambda media: remove_media(media=media, actor=None, expected_revision=revision),
        )
        self.assertIn("has changed", str(error))
        self.assertEqual(self.media.revision, revision + 1)
        self.assertTrue((self.media.is_active and self.media.title == "Retained") or not self.media.is_active)
