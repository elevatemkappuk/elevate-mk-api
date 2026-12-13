from datetime import datetime, timezone as datetime_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import get_template, render_to_string
from django.test import SimpleTestCase

from notifications.event_templates import (
    EVENT_NOTIFICATION_TEMPLATE_MAP,
    EVENT_SUBJECTS,
    EVENT_TEMPLATE_NAMES,
    build_event_rendering_context,
    event_template_name,
    render_event_notification,
)
from events.models import Event, EventParticipation, Ticket


class EventTemplateFoundationTests(SimpleTestCase):
    def synthetic_context(self):
        return {
            "recipient": {"first_name": "Alex <Test>"},
            "event": {
                "name": "Example Showcase & Demo",
                "start_at": "15 January 2027, 6:00 PM",
                "start_date": "Friday 15 January 2027",
                "start_time": "18:00",
                "end_date": "Friday 15 January 2027",
                "end_time": "20:00",
                "timezone": "Europe/London",
                "format_label": "In person",
                "venue_name": "Example Hall",
                "venue_space_name": "Room A",
                "online_platform": "",
                "online_join_url": "",
                "url": "https://example.invalid/events/1",
            },
            "ticket": {"reference": "TICKET-EXAMPLE-001", "qr_available": True},
            "reconfirmation": {"deadline": "16 January 2027, 6:00 PM", "url": ""},
            "changes": [{"label": "Start time", "old_value": "5:00 PM", "new_value": "6:00 PM"}],
            "cancellation": {"scope": "registration", "reason": "Schedule change"},
            "action": {"url": "", "label": ""},
        }

    def test_all_repository_templates_are_discoverable(self):
        for template_name in EVENT_TEMPLATE_NAMES.values():
            self.assertIsNotNone(get_template(template_name))

    def test_notification_mapping_covers_implemented_event_kinds(self):
        expected = {
            "REGISTRATION_CONFIRMED", "REGISTRATION_STAFF_CREATED", "REGISTRATION_REJOINED",
            "RECONFIRMED", "TICKET_RESEND", "TICKET_REPLACED", "EVENT_CHANGED",
            "RECONFIRMATION_REQUESTED", "EVENT_REINSTATED", "REGISTRATION_CANCELLED", "EVENT_CANCELLED",
        }
        self.assertEqual(set(EVENT_NOTIFICATION_TEMPLATE_MAP), expected)
        self.assertEqual(event_template_name("EVENT_CANCELLED"), "event_cancelled")

    def test_templates_render_shared_layout_and_escape_html(self):
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["registration_confirmation"], self.synthetic_context())
        self.assertIn("ELEVATE MK", rendered)
        self.assertIn("Example Showcase &amp; Demo", rendered)
        self.assertIn("Alex &lt;Test&gt;", rendered)
        self.assertIn("TICKET-EXAMPLE-001", rendered)

    def test_interim_design_uses_participant_language_and_removes_internal_terminology(self):
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["registration_confirmation"], self.synthetic_context())
        self.assertIn("You're confirmed!", rendered)
        self.assertIn("Hi Alex &lt;Test&gt;,", rendered)
        self.assertIn("EVENT DETAILS", rendered)
        self.assertIn("Date:", rendered)
        self.assertIn("Time:", rendered)
        self.assertNotIn("Staff CRM Events", rendered)

    def test_interim_design_preserves_ticket_and_status_wording(self):
        context = self.synthetic_context()
        context["event"]["format_label"] = "In person"
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["ticket_resend"], context)
        self.assertIn("Here's your ticket", rendered)
        self.assertIn("Please have it ready when you arrive for check-in.", rendered)
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["registration_cancelled"], context)
        self.assertIn("Your registration has been cancelled", rendered)
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["event_cancelled"], context)
        self.assertIn("This event has been cancelled", rendered)

    def test_optional_sections_do_not_render_empty_labels(self):
        context = self.synthetic_context()
        context["event"]["venue_name"] = ""
        context["event"]["venue_space_name"] = ""
        context["ticket"] = {}
        context["reconfirmation"] = {}
        rendered = render_to_string(EVENT_TEMPLATE_NAMES["reconfirmation_required"], context)
        self.assertNotIn("Reference:", rendered)
        self.assertNotIn("Reconfirmation deadline", rendered)
        self.assertNotIn("Online:", rendered)

    def participation(self, **event_overrides):
        event_values = {
            "name": "Summer Showcase",
            "start_at": datetime(2027, 3, 28, 0, 30, tzinfo=datetime_timezone.utc),
            "end_at": datetime(2027, 3, 28, 2, 30, tzinfo=datetime_timezone.utc),
            "timezone": "Europe/London",
            "format": "HYBRID",
            "venue_snapshot": {"name": "Hall", "address_line_1": "1 Main Street"},
            "venue": None,
            "venue_space": None,
            "location_name": "",
            "online_platform": "Teams",
            "online_join_url": "https://meet.example.invalid/event",
            "public_id": "event-public-id",
            "status": Event.Status.SCHEDULED,
            "is_archived": False,
            "cancelled_at": None,
        }
        event_values.update(event_overrides)
        event = SimpleNamespace(**event_values)
        person = SimpleNamespace(first_name="Alex <Test>", primary_email="alex@example.invalid", archived_at=None)
        return SimpleNamespace(
            pk=7,
            event=event,
            person=person,
            registration_version=4,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            reconfirmation_deadline=None,
            registration_lifecycle_changed_at=None,
        )

    def test_builder_returns_dynamic_subject_and_explicit_context(self):
        result = build_event_rendering_context(
            participation=self.participation(), notification_kind="RECONFIRMED", resource_version=4,
        )
        self.assertEqual(result["template_name"], EVENT_TEMPLATE_NAMES["registration_confirmation"])
        self.assertIn("Summer Showcase", result["subject"])
        self.assertEqual(result["context"]["event"]["online_join_url"], "")
        self.assertEqual(result["context"]["event"]["start_date"], "Sunday 28 March 2027")
        self.assertEqual(result["context"]["event"]["start_time"], "00:30")
        self.assertNotIn("primary_email", str(result["context"]))

    def test_all_subjects_are_dynamic_and_header_safe(self):
        participation = self.participation()
        participation.event.name = "Event\r\nInjected"
        for kind in EVENT_NOTIFICATION_TEMPLATE_MAP:
            result = build_event_rendering_context(participation=participation, notification_kind=kind)
            self.assertIn("Event", result["subject"])
            self.assertNotRegex(result["subject"], r"[\r\n]")
            self.assertEqual(result["subject"], result["subject"][:998])
        self.assertEqual(set(EVENT_SUBJECTS), set(EVENT_NOTIFICATION_TEMPLATE_MAP))

    def test_builder_fails_for_unsupported_kind_or_stale_version(self):
        participation = self.participation()
        with self.assertRaises(ValueError):
            build_event_rendering_context(participation=participation, notification_kind="UNKNOWN")
        with self.assertRaises(ValueError):
            build_event_rendering_context(participation=participation, notification_kind="RECONFIRMED", resource_version=3)

    def test_online_details_require_explicit_authorization_and_unsafe_urls_are_omitted(self):
        participation = self.participation(online_join_url="javascript:alert(1)")
        result = build_event_rendering_context(
            participation=participation, notification_kind="EVENT_CHANGED", allow_online_access=True,
        )
        self.assertEqual(result["context"]["event"]["online_join_url"], "")
        participation = self.participation()
        result = build_event_rendering_context(
            participation=participation, notification_kind="EVENT_CHANGED", allow_online_access=True,
        )
        self.assertEqual(result["context"]["event"]["online_join_url"], "https://meet.example.invalid/event")

    def test_reinstatement_and_reconfirmation_render_distinct_safe_wording(self):
        participation = self.participation(
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            reconfirmation_deadline=datetime(2027, 3, 27, 12, tzinfo=datetime_timezone.utc),
        )
        result = render_event_notification(participation=participation, notification_kind="EVENT_REINSTATED")
        self.assertIn("reinstated", result["html"])
        self.assertIn("reserved place", result["html"])
        self.assertNotIn("qr_available", result["html"])

        result = render_event_notification(participation=self.participation(), notification_kind="RECONFIRMED")
        self.assertIn("successfully reconfirmed", result["html"])

    @patch("events.registration_services.evaluate_ticket_validity", return_value={"valid": True})
    def test_ticket_context_is_opaque_and_invalid_tickets_are_not_attachment_eligible(self, validity):
        participation = self.participation()
        ticket = SimpleNamespace(
            participation_id=7, public_id="ticket-public-id", is_current=True, status=Ticket.Status.ISSUED, Status=Ticket.Status,
        )
        result = build_event_rendering_context(participation=participation, notification_kind="TICKET_RESEND", ticket=ticket)
        self.assertEqual(result["context"]["ticket"], {"reference": "ticket-public-id", "qr_available": True})
        self.assertNotIn("credential", str(result["context"]))
        ticket.is_current = False
        result = build_event_rendering_context(participation=participation, notification_kind="TICKET_RESEND", ticket=ticket)
        self.assertFalse(result["context"]["ticket"]["qr_available"])

    def test_cancellation_reason_is_only_taken_from_explicit_participant_facing_input(self):
        participation = self.participation()
        participation.event.cancellation_reason = "Internal administrative note"
        result = build_event_rendering_context(participation=participation, notification_kind="EVENT_CANCELLED")
        self.assertEqual(result["context"]["cancellation"]["reason"], "")
        result = build_event_rendering_context(
            participation=participation, notification_kind="REGISTRATION_CANCELLED",
            participant_facing_reason="The registration window has closed.",
        )
        self.assertIn("registration window", result["context"]["cancellation"]["reason"])
