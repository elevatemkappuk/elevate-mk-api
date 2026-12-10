from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from events.models import Event, EventAgenda
from events.services import transition_event
from events.serializers import EventRescheduleSerializer
from events.views import EventsBaseView


class EventAgendaApiContractTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="agenda-api@example.invalid",
            password="secret",
            person_first_name="Agenda",
            person_last_name="Tester",
        )
        self.client.force_authenticate(self.user)
        self.start = timezone.now().replace(microsecond=0) + timedelta(days=2)
        self.event = Event.objects.create(
            name="Agenda API event",
            start_at=self.start,
            end_at=self.start + timedelta(hours=2),
            timezone="UTC",
        )

    @patch.object(EventsBaseView, "permission_classes", [])
    @patch("events.agenda_views.permitted", return_value=True)
    def test_missing_agenda_is_read_without_creation(self, _allowed):
        response = self.client.get(f"/api/v1/events/{self.event.pk}/agenda/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["agenda_id"], None)
        self.assertEqual(response.data["publication_status"], EventAgenda.PublicationStatus.DRAFT)
        self.assertFalse(EventAgenda.objects.filter(event=self.event).exists())

    def test_reschedule_serializer_requires_aware_timestamps_and_preserves_timezone_contract(self):
        serializer = EventRescheduleSerializer(data={
            "start_at": (self.start + timedelta(days=1)).isoformat(),
            "end_at": (self.start + timedelta(days=1, hours=2)).isoformat(),
            "timezone": "UTC",
            "reason": "Move Event",
        })

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["timezone_name"], "UTC")

    def test_unknown_agenda_mutation_fields_are_not_accepted(self):
        from events.agenda_serializers import AgendaItemUpdateSerializer

        serializer = AgendaItemUpdateSerializer(data={"expected_revision": 1, "revision": 9}, partial=True)

        self.assertFalse(serializer.is_valid())
        self.assertIn("revision", serializer.errors)

    @patch.object(EventsBaseView, "permission_classes", [])
    @patch("events.agenda_views.permitted", return_value=True)
    def test_archived_event_rejects_direct_agenda_create_but_allows_historical_read(self, _allowed):
        transition_event(event=self.event, actor=self.user, transition="archive")

        response = self.client.post(
            f"/api/v1/events/{self.event.pk}/agenda/items/",
            {
                "title": "Panel",
                "start_at": self.start.isoformat(),
                "expected_agenda_revision": None,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("event", response.data)
        self.assertFalse(EventAgenda.objects.filter(event=self.event).exists())
        self.assertEqual(self.client.get(f"/api/v1/events/{self.event.pk}/agenda/").status_code, 200)
