"""Generate local, synthetic previews of repository-owned Event emails."""

from contextlib import contextmanager
from datetime import datetime, timezone as datetime_timezone
from html import escape
from pathlib import Path
import re
from types import SimpleNamespace

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from notifications.event_templates import render_event_notification


PREVIEW_DIR = Path(settings.BASE_DIR) / ".local" / "event-email-previews"


def _slug(value):
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return value or "preview"


def _event(*, name, start_at, event_format, timezone_name="Europe/London",
           venue_name="Example Hall", venue_space_name="Room A",
           online_platform="", online_join_url="", status="SCHEDULED"):
    return SimpleNamespace(
        name=name,
        start_at=start_at,
        end_at=start_at.replace(hour=(start_at.hour + 2) % 24),
        timezone=timezone_name,
        format=event_format,
        venue_snapshot={
            "name": venue_name,
            "space_name": venue_space_name,
            "address_line_1": "1 Synthetic Street",
            "town": "Example Town",
            "postcode": "EX1 2MP",
            "country_code": "GB",
        } if venue_name else {},
        venue=None,
        venue_space=None,
        location_name="",
        online_platform=online_platform,
        online_join_url=online_join_url,
        status=status,
        Status=SimpleNamespace(CANCELLED="CANCELLED", COMPLETED="COMPLETED"),
        is_archived=False,
        cancelled_at=None,
        public_id="synthetic-event-public-id",
    )


def _participation(event, *, first_name, lifecycle="CONFIRMED", pk=7001):
    person = SimpleNamespace(first_name=first_name, primary_email="preview@example.invalid", archived_at=None, pk=9001)
    return SimpleNamespace(
        pk=pk,
        event=event,
        person=person,
        person_id=person.pk,
        status="REGISTERED",
        registration_version=4,
        registration_lifecycle=lifecycle,
        reconfirmation_deadline=datetime(2027, 3, 29, 17, tzinfo=datetime_timezone.utc) if lifecycle == "PENDING_RECONFIRMATION" else None,
        registration_lifecycle_changed_at=datetime(2027, 3, 20, 12, tzinfo=datetime_timezone.utc),
        registration_expires_at=None,
    )


def _ticket(participation):
    return SimpleNamespace(
        participation=participation,
        participation_id=participation.pk,
        public_id="synthetic-ticket-0001",
        is_current=True,
        status="ISSUED",
        Status=SimpleNamespace(ISSUED="ISSUED"),
    )


def _scenarios():
    base_time = datetime(2027, 3, 28, 18, 30, tzinfo=datetime_timezone.utc)
    in_person = _event(name="Synthetic In-Person Showcase", start_at=base_time, event_format="IN_PERSON")
    online = _event(
        name="Synthetic Online Workshop", start_at=base_time, event_format="ONLINE",
        venue_name="", venue_space_name="", online_platform="Synthetic Meet",
        online_join_url="https://preview.example.invalid/join/synthetic-workshop",
    )
    hybrid = _event(
        name="Synthetic Hybrid Forum", start_at=base_time, event_format="HYBRID",
        online_platform="Synthetic Stream", online_join_url="https://preview.example.invalid/join/synthetic-forum",
    )
    return [
        {"key": "registration-in-person", "title": "Registration confirmation — in person", "kind": "REGISTRATION_CONFIRMED", "event": in_person, "online": False, "ticket": True, "note": "In-person venue and timezone presentation."},
        {"key": "registration-online", "title": "Registration confirmation — online", "kind": "REGISTRATION_CONFIRMED", "event": online, "online": True, "ticket": True, "note": "Synthetic authorized online joining section; URL is non-production."},
        {"key": "registration-hybrid", "title": "Registration confirmation — hybrid", "kind": "REGISTRATION_CONFIRMED", "event": hybrid, "online": True, "ticket": True, "note": "Hybrid venue and synthetic online joining section."},
        {"key": "registration-staff-created", "title": "Staff-created registration", "kind": "REGISTRATION_STAFF_CREATED", "event": in_person, "online": False, "ticket": True, "note": "Staff-assisted registration scenario."},
        {"key": "registration-rejoined", "title": "Registration rejoined", "kind": "REGISTRATION_REJOINED", "event": in_person, "online": False, "ticket": True, "note": "Rejoined registration with a current synthetic ticket."},
        {"key": "registration-reconfirmed", "title": "Registration reconfirmed", "kind": "RECONFIRMED", "event": hybrid, "online": True, "ticket": True, "note": "Successful reconfirmation for a hybrid Event."},
        {"key": "ticket-resend", "title": "Ticket resend", "kind": "TICKET_RESEND", "event": in_person, "online": False, "ticket": True, "note": "Current synthetic ticket and separate QR attachment preview."},
        {"key": "ticket-replaced", "title": "Ticket replacement", "kind": "TICKET_REPLACED", "event": in_person, "online": False, "ticket": True, "note": "Replacement ticket with non-redeemable synthetic QR attachment."},
        {"key": "event-changed", "title": "Event changed — previous details available", "kind": "EVENT_CHANGED", "event": hybrid, "previous": in_person, "online": True, "ticket": False, "note": "Authoritative previous and revised Event details are compared."},
        {"key": "event-changed-no-previous", "title": "Event changed — previous details unavailable", "kind": "EVENT_CHANGED", "event": online, "online": True, "ticket": False, "note": "Unavailable previous details are omitted; joining URL is synthetic."},
        {"key": "reconfirmation-requested", "title": "Reconfirmation requested — staff assistance", "kind": "RECONFIRMATION_REQUESTED", "event": in_person, "online": False, "ticket": False, "pending": True, "note": "No Community action URL; staff assistance instructions are shown."},
        {"key": "event-reinstated", "title": "Event reinstated — reconfirmation required", "kind": "EVENT_REINSTATED", "event": hybrid, "online": True, "ticket": False, "pending": True, "note": "Reinstatement does not include a QR attachment."},
        {"key": "registration-cancelled-no-reason", "title": "Registration cancelled — no reason", "kind": "REGISTRATION_CANCELLED", "event": in_person, "online": False, "ticket": False, "note": "Optional participant-facing cancellation reason is omitted."},
        {"key": "registration-cancelled-reason", "title": "Registration cancelled — participant reason", "kind": "REGISTRATION_CANCELLED", "event": in_person, "online": False, "ticket": False, "reason": "The registration window has closed.", "note": "Explicit participant-facing cancellation reason."},
        {"key": "event-cancelled-no-reason", "title": "Event cancelled — no reason", "kind": "EVENT_CANCELLED", "event": _event(name="Synthetic Cancelled Event", start_at=base_time, event_format="IN_PERSON", status="CANCELLED"), "online": False, "ticket": False, "note": "Optional participant-facing Event cancellation reason is omitted."},
        {"key": "event-cancelled-reason", "title": "Event cancelled — participant reason", "kind": "EVENT_CANCELLED", "event": _event(name="Synthetic Cancelled Event", start_at=base_time, event_format="IN_PERSON", status="CANCELLED"), "online": False, "ticket": False, "reason": "The Event has been cancelled by the organiser.", "note": "Explicit participant-facing Event cancellation reason."},
    ]


@contextmanager
def _synthetic_ticket_account_lookup():
    """Prevent ticket validity's account lookup from touching the database."""
    from unittest.mock import patch

    empty_users = SimpleNamespace(first=lambda: None)
    with patch("events.registration_services.User.objects.filter", return_value=empty_users):
        yield


class Command(BaseCommand):
    help = "Generate synthetic local HTML previews of Event notification emails."

    def add_arguments(self, parser):
        parser.add_argument("--output-dir", type=Path, default=PREVIEW_DIR)

    def handle(self, *args, **options):
        output_dir = options["output_dir"]
        output_dir.mkdir(parents=True, exist_ok=True)
        generated = []
        try:
            with _synthetic_ticket_account_lookup():
                for scenario in _scenarios():
                    participation = _participation(
                        scenario["event"],
                        first_name="Alex Preview",
                        lifecycle="PENDING_RECONFIRMATION" if scenario.get("pending") else "CONFIRMED",
                    )
                    ticket = _ticket(participation) if scenario.get("ticket") else None
                    rendered = render_event_notification(
                        participation=participation,
                        notification_kind=scenario["kind"],
                        ticket=ticket,
                        resource_version=participation.registration_version,
                        previous_event=scenario.get("previous"),
                        revised_event=scenario["event"],
                        allow_online_access=scenario.get("online", False),
                        participant_facing_reason=scenario.get("reason"),
                    )
                    filename = f"{_slug(scenario['key'])}.html"
                    (output_dir / filename).write_text(rendered["html"], encoding="utf-8")
                    attachment = None
                    if rendered["context"].get("ticket", {}).get("qr_available"):
                        from events.registration_services import render_opaque_ticket_qr_png

                        attachment = f"{_slug(scenario['key'])}-synthetic-qr.png"
                        (output_dir / attachment).write_bytes(
                            render_opaque_ticket_qr_png("EMK-TICKET-1.synthetic-preview.non-redeemable")
                        )
                    generated.append({
                        **scenario,
                        "filename": filename,
                        "subject": rendered["subject"],
                        "attachment": attachment,
                        "template": rendered["template_name"],
                        "format_label": rendered["context"]["event"]["format_label"],
                    })
        except Exception as exc:
            raise CommandError(f"Could not render synthetic Event email previews: {exc}") from exc

        grouped_items = []
        current_template = None
        for item in generated:
            if item["template"] != current_template:
                current_template = item["template"]
                family_name = Path(current_template).stem.replace("_", " ").title()
                grouped_items.append(f"<h2>{escape(family_name)}</h2>")
            attachment = f' <a href="{escape(item["attachment"], quote=True)}">Synthetic QR attachment</a>' if item["attachment"] else "No QR attachment"
            grouped_items.append(
                "<article>"
                f"<h2>{escape(item['title'])}</h2>"
                f"<p><strong>Notification:</strong> {escape(item['kind'])}<br>"
                f"<strong>Template family:</strong> {escape(item['template'])}<br>"
                f"<strong>Event format:</strong> {escape(item['format_label'])}<br>"
                f"<strong>Recipient:</strong> Alex Preview (synthetic; no production Community access)<br>"
                f"<strong>Subject:</strong> {escape(item['subject'])}<br>"
                f"<strong>Attachment:</strong>{attachment}</p>"
                f"<p>{escape(item['note'])}</p>"
                f'<p><a href="{escape(item["filename"], quote=True)}">Open rendered email</a></p>'
                "</article>"
            )
        index = (
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Event email previews</title>"
            "<style>body{font:16px Arial,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#17324d}"
            "article{border:1px solid #d5e0e8;border-radius:8px;padding:1rem;margin:1rem 0}a{color:#075985}</style>"
            "</head><body><h1>Elevate MK Event email previews</h1>"
            "<p>Synthetic local previews only. No database, provider, worker, or production URL was used.</p>"
            + "".join(grouped_items)
            + "</body></html>"
        )
        index_path = output_dir / "index.html"
        index_path.write_text(index, encoding="utf-8")
        self.stdout.write(f"Generated {len(generated)} Event email previews.")
        self.stdout.write(f"Output directory: {output_dir.resolve()}")
        self.stdout.write(f"Gallery index: {index_path.resolve()}")
