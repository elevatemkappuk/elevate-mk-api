from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from unittest import skipUnless

from events.models import Event, EventAgenda, EventAgendaItem, EventAgendaItemSpeaker, EventSpeaker, Speaker


class EventAgendaModelTests(TransactionTestCase):
    def setUp(self):
        self.start = timezone.now().replace(microsecond=0)
        self.event = Event.objects.create(
            name="Agenda test event",
            start_at=self.start,
            end_at=self.start + timedelta(hours=4),
            timezone="UTC",
        )

    def test_agenda_defaults_to_draft_and_revision_one(self):
        agenda = EventAgenda.objects.create(event=self.event)

        self.assertEqual(agenda.publication_status, EventAgenda.PublicationStatus.DRAFT)
        self.assertEqual(agenda.revision, 1)

    def test_only_one_agenda_is_allowed_per_event(self):
        EventAgenda.objects.create(event=self.event)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                EventAgenda.objects.create(event=self.event)

    def test_item_defaults_to_revision_one_and_description_is_bounded(self):
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Doors open", start_at=self.start)

        self.assertEqual(item.revision, 1)
        self.assertEqual(item.description, "")
        self.assertEqual(EventAgendaItem._meta.get_field("description").max_length, 4000)

    def test_duplicate_item_start_time_is_rejected(self):
        agenda = EventAgenda.objects.create(event=self.event)
        EventAgendaItem.objects.create(agenda=agenda, title="First", start_at=self.start)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                EventAgendaItem.objects.create(agenda=agenda, title="Duplicate", start_at=self.start)

    def test_duplicate_item_speaker_association_is_rejected(self):
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)
        speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        assignment = EventSpeaker.objects.create(event=self.event, speaker=speaker)
        EventAgendaItemSpeaker.objects.create(agenda_item=item, event_speaker=assignment)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                EventAgendaItemSpeaker.objects.create(agenda_item=item, event_speaker=assignment)

    def test_association_deletion_preserves_speaker_and_event_assignment(self):
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)
        speaker = Speaker.objects.create(first_name="Mary", last_name="Jackson")
        assignment = EventSpeaker.objects.create(event=self.event, speaker=speaker)
        link = EventAgendaItemSpeaker.objects.create(agenda_item=item, event_speaker=assignment)

        link.delete()

        self.assertTrue(Speaker.objects.filter(pk=speaker.pk).exists())
        self.assertTrue(EventSpeaker.objects.filter(pk=assignment.pk).exists())

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL constraint behavior.")
    def test_cross_event_association_is_rejected_by_database_trigger(self):
        other_event = Event.objects.create(
            name="Other agenda test event",
            start_at=self.start + timedelta(days=1),
            end_at=self.start + timedelta(days=1, hours=4),
            timezone="UTC",
        )
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)
        speaker = Speaker.objects.create(first_name="Grace", last_name="Hopper")
        assignment = EventSpeaker.objects.create(event=other_event, speaker=speaker)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                EventAgendaItemSpeaker.objects.create(agenda_item=item, event_speaker=assignment)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL constraint behavior.")
    def test_cross_event_association_update_is_rejected_by_database_trigger(self):
        other_event = Event.objects.create(
            name="Other agenda test event",
            start_at=self.start + timedelta(days=1),
            end_at=self.start + timedelta(days=1, hours=4),
            timezone="UTC",
        )
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)
        first_speaker = Speaker.objects.create(first_name="Grace", last_name="Hopper")
        second_speaker = Speaker.objects.create(first_name="Katherine", last_name="Johnson")
        first_assignment = EventSpeaker.objects.create(event=self.event, speaker=first_speaker)
        second_assignment = EventSpeaker.objects.create(event=other_event, speaker=second_speaker)
        link = EventAgendaItemSpeaker.objects.create(agenda_item=item, event_speaker=first_assignment)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                link.event_speaker = second_assignment
                link.save(update_fields=["event_speaker"])

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL deferrable uniqueness.")
    def test_valid_timestamp_swap_succeeds_when_constraint_is_deferred(self):
        agenda = EventAgenda.objects.create(event=self.event)
        first = EventAgendaItem.objects.create(agenda=agenda, title="First", start_at=self.start)
        second_time = self.start + timedelta(hours=1)
        second = EventAgendaItem.objects.create(agenda=agenda, title="Second", start_at=second_time)

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS event_agenda_item_start_unique DEFERRED")
            first.start_at = second_time
            first.save(update_fields=["start_at", "updated_at"])
            second.start_at = self.start
            second.save(update_fields=["start_at", "updated_at"])

        self.assertEqual(EventAgendaItem.objects.get(pk=first.pk).start_at, second_time)
        self.assertEqual(EventAgendaItem.objects.get(pk=second.pk).start_at, self.start)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL deferrable uniqueness.")
    def test_invalid_deferred_final_timestamp_rolls_back(self):
        agenda = EventAgenda.objects.create(event=self.event)
        first = EventAgendaItem.objects.create(agenda=agenda, title="First", start_at=self.start)
        second_time = self.start + timedelta(hours=1)
        EventAgendaItem.objects.create(agenda=agenda, title="Second", start_at=second_time)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS event_agenda_item_start_unique DEFERRED")
                first.start_at = second_time
                first.save(update_fields=["start_at", "updated_at"])

        self.assertEqual(EventAgendaItem.objects.get(pk=first.pk).start_at, self.start)

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL ownership triggers.")
    def test_agenda_item_ownership_reassignment_is_rejected(self):
        other_event = Event.objects.create(
            name="Other agenda test event",
            start_at=self.start + timedelta(days=1),
            end_at=self.start + timedelta(days=1, hours=4),
            timezone="UTC",
        )
        agenda = EventAgenda.objects.create(event=self.event)
        other_agenda = EventAgenda.objects.create(event=other_event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)

        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                item.agenda = other_agenda
                item.save(update_fields=["agenda"])

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL ownership triggers.")
    def test_agenda_ownership_reassignment_is_rejected(self):
        other_event = Event.objects.create(
            name="Other agenda test event",
            start_at=self.start + timedelta(days=1),
            end_at=self.start + timedelta(days=1, hours=4),
            timezone="UTC",
        )
        agenda = EventAgenda.objects.create(event=self.event)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                agenda.event = other_event
                agenda.save(update_fields=["event"])

    @skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL ownership triggers.")
    def test_event_speaker_ownership_reassignment_is_rejected(self):
        other_event = Event.objects.create(
            name="Other agenda test event",
            start_at=self.start + timedelta(days=1),
            end_at=self.start + timedelta(days=1, hours=4),
            timezone="UTC",
        )
        speaker = Speaker.objects.create(first_name="Katherine", last_name="Johnson")
        assignment = EventSpeaker.objects.create(event=self.event, speaker=speaker)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                assignment.event = other_event
                assignment.save(update_fields=["event"])

