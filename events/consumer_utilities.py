"""Safe Event sharing and calendar projections."""

from datetime import timezone as dt_timezone
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from events.consumer_access import consumer_event_queryset, is_active_consumer_member
from events.consumer_views import ConsumerEventAuthentication
from events.models import Event


def canonical_event_url(event):
    origin = getattr(settings, "CANONICAL_EVENT_ORIGIN", "").rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.netloc or parsed.path not in {"", "/"}:
        return None
    return f"{origin}/community/events/{event.public_id}/"


def _ical_escape(value):
    return str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _ical_dt(value):
    return value.astimezone(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class ConsumerEventCalendarView(APIView):
    authentication_classes = (ConsumerEventAuthentication,)

    def get(self, request, event_public_id):
        event = consumer_event_queryset(user=request.user, filters={"lifecycle": "all"}, include_promotional=True).filter(public_id=event_public_id).first()
        now = timezone.now()
        if event is None or event.status in {Event.Status.CANCELLED, Event.Status.POSTPONED} or (event.end_at and event.end_at <= now):
            raise NotFound()
        member = is_active_consumer_member(request.user)
        description = event.description_html if member or event.visibility == Event.Visibility.PUBLIC else event.promotional_summary
        location = event.location_name if not member and event.visibility == Event.Visibility.MEMBERS_ONLY else (event.location_name or (event.venue_snapshot or {}).get("name", ""))
        origin = getattr(settings, "CANONICAL_EVENT_ORIGIN", "").rstrip("/")
        host = urlsplit(origin).netloc or "events.invalid"
        lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Elevate MK//Events//EN", "CALSCALE:GREGORIAN", "BEGIN:VEVENT",
            f"UID:{event.public_id}@{host}", f"DTSTAMP:{_ical_dt(now)}", f"DTSTART:{_ical_dt(event.start_at)}",
        ]
        if event.end_at:
            lines.append(f"DTEND:{_ical_dt(event.end_at)}")
        lines += [f"SUMMARY:{_ical_escape(event.name)}", f"DESCRIPTION:{_ical_escape(description)}"]
        if location:
            lines.append(f"LOCATION:{_ical_escape(location)}")
        if canonical_event_url(event):
            lines.append(f"URL:{canonical_event_url(event)}")
        lines += ["END:VEVENT", "END:VCALENDAR", ""]
        response = HttpResponse("\r\n".join(lines), content_type="text/calendar; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="event-{event.public_id}.ics"'
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization, Cookie"
        return response
