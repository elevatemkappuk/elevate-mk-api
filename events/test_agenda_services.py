from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from audit.models import AuditEvent
from audit.services import build_http_provenance, reset_audit_provenance, set_audit_provenance

from events.agenda_services import (
    create_agenda_item,
    delete_agenda_item,
    get_event_agenda,
    preview_coordinated_reschedule,
    publish_agenda,
    unpublish_agenda,
    update_agenda_item,
)
from events.assignment_services import remove_event_speaker
from events.models import Event, EventAgenda, EventAgendaItem, EventParticipation, EventSpeaker, Speaker
from events.services import reschedule_event, transition_event, update_event
from people.models import Person


class EventAgendaServiceTests(TestCase):
    def setUp(self):
        self.start = timezone.now().replace(microsecond=0) + timedelta(days=2)
        self.event = Event.objects.create(
            name="Agenda service event",
            start_at=self.start,
            end_at=self.start + timedelta(hours=4),
            timezone="UTC",
        )

    def test_retrieval_of_missing_agenda_has_no_side_effect(self):
        self.assertIsNone(get_event_agenda(self.event.pk))
        self.assertFalse(EventAgenda.objects.filter(event=self.event).exists())

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_first_item_creation_lazily_creates_agenda_and_revisions(self, _allowed):
        item = create_agenda_item(event_id=self.event.pk, title="Doors open", start_at=self.start, actor=None)

        agenda = EventAgenda.objects.get(event=self.event)
        self.assertEqual(agenda.revision, 2)
        self.assertEqual(item.revision, 1)

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_failed_first_item_creation_does_not_leave_an_agenda(self, _allowed):
        with self.assertRaises(ValidationError):
            create_agenda_item(
                event_id=self.event.pk,
                title="Outside",
                start_at=self.event.end_at,
                actor=None,
            )

        self.assertFalse(EventAgenda.objects.filter(event=self.event).exists())

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_item_update_noop_does_not_increment_revisions(self, _allowed):
        item = create_agenda_item(event_id=self.event.pk, title="Doors open", start_at=self.start, actor=None)
        agenda = EventAgenda.objects.get(event=self.event)

        updated = update_agenda_item(
            event_id=self.event.pk,
            item_id=item.pk,
            expected_revision=item.revision,
            title=item.title,
            description=item.description,
            start_at=item.start_at,
            actor=None,
        )

        self.assertEqual(updated.revision, 1)
        self.assertEqual(EventAgenda.objects.get(pk=agenda.pk).revision, 2)

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_published_final_item_deletion_returns_agenda_to_draft(self, _allowed):
        item = create_agenda_item(event_id=self.event.pk, title="Doors open", start_at=self.start, actor=None)
        agenda = EventAgenda.objects.get(event=self.event)
        publish_agenda(event_id=self.event.pk, expected_agenda_revision=agenda.revision, actor=None)
        agenda.refresh_from_db()

        delete_agenda_item(
            event_id=self.event.pk,
            item_id=item.pk,
            expected_revision=item.revision,
            expected_agenda_revision=agenda.revision,
            expected_agenda_publication_status=agenda.publication_status,
            expected_agenda_item_count=1,
            actor=None,
        )

        agenda.refresh_from_db()
        self.assertEqual(agenda.publication_status, EventAgenda.PublicationStatus.DRAFT)
        self.assertEqual(agenda.items.count(), 0)

    @patch("events.assignment_services.user_has_capability", return_value=True)
    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_referenced_event_speaker_cannot_be_removed(self, _agenda_allowed, _assignment_allowed):
        speaker = Speaker.objects.create(first_name="Alan", last_name="Turing")
        assignment = EventSpeaker.objects.create(event=self.event, speaker=speaker)
        create_agenda_item(
            event_id=self.event.pk,
            title="Keynote",
            start_at=self.start,
            event_speaker_ids=[assignment.pk],
            actor=None,
        )

        with self.assertRaises(ValidationError) as exc:
            remove_event_speaker(
                event_id=self.event.pk,
                assignment_id=assignment.pk,
                expected_revision=assignment.revision,
                actor=None,
            )

        self.assertIn("affected_item_ids", exc.exception.message_dict["assignment"])
        assignment.refresh_from_db()
        self.assertIsNone(assignment.removed_at)

    def test_ordinary_event_schedule_change_rejects_affected_items(self):
        agenda = EventAgenda.objects.create(event=self.event)
        EventAgendaItem.objects.create(agenda=agenda, title="Doors open", start_at=self.start)

        with self.assertRaises(ValidationError):
            update_event(event=self.event, actor=None, start_at=self.start + timedelta(hours=1))

    def test_coordinated_reschedule_preserves_elapsed_offset(self):
        agenda = EventAgenda.objects.create(event=self.event)
        item = EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start + timedelta(hours=1))
        self.event.status = Event.Status.POSTPONED
        self.event.save(update_fields=["status", "updated_at"])
        new_start = self.start + timedelta(days=1)
        new_end = new_start + timedelta(hours=4)

        reschedule_event(
            event=self.event,
            actor=None,
            start_at=new_start,
            end_at=new_end,
            timezone_name="UTC",
            reason="Move Event",
            agenda_mode="SHIFT_AGENDA",
            expected_event_schedule={"start_at": self.start.isoformat(), "end_at": self.event.end_at.isoformat(), "timezone": "UTC"},
            expected_agenda_revision=agenda.revision,
        )

        item.refresh_from_db()
        self.assertEqual(item.start_at, new_start + timedelta(hours=1))

    def test_reschedule_propagates_http_audit_request_context(self):
        person = Person.objects.create(first_name="Reschedule", last_name="Recipient", primary_email="reschedule@example.com")
        EventParticipation.objects.create(
            event=self.event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        self.event.status = Event.Status.POSTPONED
        self.event.save(update_fields=["status", "updated_at"])
        request = SimpleNamespace(headers={"X-Request-ID": "reschedule-request-123"}, META={})
        provenance = build_http_provenance(request)
        token = set_audit_provenance(provenance)

        try:
            reschedule_event(
                event=self.event,
                actor=None,
                start_at=self.start + timedelta(days=1),
                end_at=self.start + timedelta(days=1, hours=4),
                timezone_name="UTC",
                reason="Move the postponed Event",
                request=request,
            )
        finally:
            reset_audit_provenance(token)

        audit = AuditEvent.objects.filter(
            action=AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMATION_REQUESTED,
        ).order_by("-id").first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.request_id, provenance.request_id)
        self.assertEqual(audit.provenance_source, AuditEvent.ProvenanceSource.HTTP_REQUEST)

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_archived_agenda_is_historical_read_only_across_mutation_paths(self, _allowed):
        item = create_agenda_item(
            event_id=self.event.pk,
            title="Panel",
            start_at=self.start,
            actor=None,
        )
        agenda = EventAgenda.objects.get(event=self.event)
        publish_agenda(event_id=self.event.pk, expected_agenda_revision=agenda.revision, actor=None)
        agenda.refresh_from_db()
        transition_event(event=self.event, actor=None, transition="archive")
        self.event.refresh_from_db()

        with self.assertRaises(ValidationError):
            create_agenda_item(event_id=self.event.pk, title="Doors", start_at=self.start + timedelta(hours=1), actor=None)
        with self.assertRaises(ValidationError):
            update_agenda_item(event_id=self.event.pk, item_id=item.pk, expected_revision=item.revision, title="Changed", actor=None)
        with self.assertRaises(ValidationError):
            delete_agenda_item(
                event_id=self.event.pk,
                item_id=item.pk,
                expected_revision=item.revision,
                expected_agenda_revision=agenda.revision,
                expected_agenda_publication_status=agenda.publication_status,
                expected_agenda_item_count=1,
                actor=None,
            )
        with self.assertRaises(ValidationError):
            unpublish_agenda(event_id=self.event.pk, expected_agenda_revision=agenda.revision, actor=None)
        with self.assertRaises(ValidationError):
            preview_coordinated_reschedule(
                event=self.event,
                start_at=self.start + timedelta(days=1),
                end_at=self.start + timedelta(days=1, hours=4),
                timezone_name="UTC",
            )
        with self.assertRaises(ValidationError):
            update_event(event=self.event, actor=None, start_at=self.start + timedelta(hours=1))

        self.assertIsNotNone(get_event_agenda(self.event.pk))
        item.refresh_from_db()
        agenda.refresh_from_db()
        self.assertEqual(item.title, "Panel")
        self.assertEqual(agenda.publication_status, EventAgenda.PublicationStatus.PUBLISHED)

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_restored_event_can_mutate_agenda_again(self, _allowed):
        item = create_agenda_item(event_id=self.event.pk, title="Panel", start_at=self.start, actor=None)
        transition_event(event=self.event, actor=None, transition="archive")
        transition_event(event=self.event, actor=None, transition="restore")

        updated = update_agenda_item(
            event_id=self.event.pk,
            item_id=item.pk,
            expected_revision=item.revision,
            title="Updated panel",
            actor=None,
        )

        self.assertEqual(updated.title, "Updated panel")

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_archived_postponed_event_cannot_reschedule_agenda(self, _allowed):
        agenda = EventAgenda.objects.create(event=self.event)
        EventAgendaItem.objects.create(agenda=agenda, title="Panel", start_at=self.start)
        self.event.status = Event.Status.POSTPONED
        self.event.save(update_fields=["status", "updated_at"])
        transition_event(event=self.event, actor=None, transition="archive")

        with self.assertRaises(ValidationError):
            reschedule_event(
                event=self.event,
                actor=None,
                start_at=self.start + timedelta(days=1),
                end_at=self.start + timedelta(days=1, hours=4),
                timezone_name="UTC",
                reason="Move Event",
                agenda_mode="SHIFT_AGENDA",
                expected_agenda_revision=agenda.revision,
            )

        agenda.refresh_from_db()
        self.assertEqual(agenda.revision, 1)

    @patch("events.agenda_services.user_has_capability", return_value=True)
    def test_archived_event_rejects_timezone_only_schedule_update(self, _allowed):
        create_agenda_item(event_id=self.event.pk, title="Panel", start_at=self.start, actor=None)
        transition_event(event=self.event, actor=None, transition="archive")

        with self.assertRaises(ValidationError):
            update_event(event=self.event, actor=None, timezone="Europe/London")
