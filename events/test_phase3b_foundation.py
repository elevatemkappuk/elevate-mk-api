from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone

from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import update_registration_config
from events.services import create_event
from unittest.mock import patch
from people.models import Person


class Phase3BFoundationTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(
            name="Phase 3B event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
        )
        self.person = Person.objects.create(first_name="Test", last_name="Participant")
        self.participation = EventParticipation.objects.create(event=self.event, person=self.person)

    def test_registration_config_is_one_to_one_and_additive(self):
        config = EventRegistrationConfig.objects.create(event=self.event, capacity=10)
        self.assertEqual(self.event.registration_config, config)
        self.assertEqual(self.participation.status, EventParticipation.Status.REGISTERED)
        self.assertIsNone(self.participation.registration_lifecycle)
        self.assertIsNone(self.participation.ticket_quantity)

    def test_new_first_party_event_starts_with_native_registration_config(self):
        event = create_event(
            actor=None,
            name="New native event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
        )
        config = EventRegistrationConfig.objects.get(event=event)
        self.assertEqual(config.registration_method, EventRegistrationConfig.RegistrationMethod.NATIVE)

    @patch("events.registration_services.record_audit_event")
    @patch("events.registration_services._require_capability")
    def test_explicit_initialization_uses_native_default_for_existing_upcoming_event(self, _require_capability, _record_audit_event):
        event = Event.objects.create(
            name="Existing upcoming event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
        )
        config = update_registration_config(event_id=event.pk, actor=object())
        self.assertEqual(config.registration_method, EventRegistrationConfig.RegistrationMethod.NATIVE)

    @patch("events.registration_services.record_audit_event")
    @patch("events.registration_services._require_capability")
    def test_explicit_initialization_does_not_replace_established_external_registration(self, _require_capability, _record_audit_event):
        event = Event.objects.create(
            name="External event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
        )
        EventParticipation.objects.create(
            event=event,
            person=Person.objects.create(first_name="External", last_name="Registrant"),
            registration_method=EventParticipation.RegistrationMethod.EXTERNAL,
        )
        with self.assertRaises(ValidationError):
            update_registration_config(event_id=event.pk, actor=object())
        self.assertFalse(EventRegistrationConfig.objects.filter(event=event).exists())

    def test_current_ticket_is_unique_per_participation(self):
        Ticket.objects.create(participation=self.participation)
        with self.assertRaises(IntegrityError):
            Ticket.objects.create(participation=self.participation)

    def test_replaced_history_row_does_not_allow_second_current_ticket(self):
        first = Ticket.objects.create(participation=self.participation, is_current=False, status=Ticket.Status.REPLACED)
        second = Ticket.objects.create(participation=self.participation)
        self.assertFalse(first.is_current)
        self.assertTrue(second.is_current)
