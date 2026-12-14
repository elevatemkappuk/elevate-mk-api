"""Repository-owned Event email templates and rendering context.

The builder is deliberately side-effect free and does not change the active
transactional worker. It is the seam for a future Django-rendered Event
delivery integration.
"""

from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.template.loader import render_to_string
from django.utils import timezone

EVENT_TEMPLATE_NAMES = {
    "registration_confirmation": "notifications/events/registration_confirmation.html",
    "ticket_resend": "notifications/events/ticket_resend.html",
    "ticket_replacement": "notifications/events/ticket_replacement.html",
    "reconfirmation_required": "notifications/events/reconfirmation_required.html",
    "registration_cancelled": "notifications/events/registration_cancelled.html",
    "event_cancelled": "notifications/events/event_cancelled.html",
}

EVENT_NOTIFICATION_TEMPLATE_MAP = {
    "REGISTRATION_CONFIRMED": "registration_confirmation",
    "REGISTRATION_STAFF_CREATED": "registration_confirmation",
    "REGISTRATION_REJOINED": "registration_confirmation",
    "RECONFIRMED": "registration_confirmation",
    "TICKET_RESEND": "ticket_resend",
    "TICKET_REPLACED": "ticket_replacement",
    "EVENT_CHANGED": "reconfirmation_required",
    "RECONFIRMATION_REQUESTED": "reconfirmation_required",
    "EVENT_REINSTATED": "reconfirmation_required",
    "REGISTRATION_CANCELLED": "registration_cancelled",
    "EVENT_CANCELLED": "event_cancelled",
}

# Proposed context contract for the future renderer.  These names are
# intentionally descriptive and separate from the current Brevo parameter
# contract.  The runtime context builder is deferred to the next step.
EVENT_TEMPLATE_CONTEXT_CONTRACT = {
    "common": {
        "recipient.first_name": "string, required",
        "event.name": "string, required",
        "event.start_at": "localized display string, required",
        "event.timezone": "IANA timezone label, required",
        "event.format_label": "human-readable delivery format, required",
        "event.venue_name": "string, optional",
        "event.venue_space_name": "string, optional",
        "event.online_platform": "string, optional and authorized",
        "event.online_join_url": "URL, optional and authorized",
        "event.url": "same-tab Event URL, optional",
        "ticket.reference": "opaque public ticket reference, optional",
        "ticket.qr_available": "boolean, optional",
        "action.url": "authorized URL, optional",
        "action.label": "string, optional",
    },
    "reconfirmation_required": {
        "reconfirmation.deadline": "localized display string, required",
        "reconfirmation.url": "authorized action URL, optional",
        "changes": "list of label/old_value/new_value records, optional",
    },
    "registration_cancelled": {
        "cancellation.scope": "registration, required",
        "cancellation.reason": "participant-facing string, optional",
        "cancellation.occurred_at": "localized display string, optional",
    },
    "event_cancelled": {
        "cancellation.scope": "event, required",
        "cancellation.reason": "participant-facing string, optional",
        "cancellation.occurred_at": "localized display string, optional",
    },
}

EVENT_SUBJECTS = {
    "REGISTRATION_CONFIRMED": "Your Event registration is confirmed: {event_name}",
    "REGISTRATION_STAFF_CREATED": "Your Event registration is confirmed: {event_name}",
    "REGISTRATION_REJOINED": "Your Event registration is confirmed again: {event_name}",
    "RECONFIRMED": "Your Event registration is reconfirmed: {event_name}",
    "TICKET_RESEND": "Your Event ticket: {event_name}",
    "TICKET_REPLACED": "Your replacement Event ticket: {event_name}",
    "EVENT_CHANGED": "Event update — reconfirmation required: {event_name}",
    "RECONFIRMATION_REQUESTED": "Please reconfirm your Event registration: {event_name}",
    "EVENT_REINSTATED": "Event reinstated — reconfirmation required: {event_name}",
    "REGISTRATION_CANCELLED": "Your Event registration was cancelled: {event_name}",
    "EVENT_CANCELLED": "Event cancelled: {event_name}",
}

TICKET_NOTIFICATION_KINDS = frozenset({
    "REGISTRATION_CONFIRMED", "REGISTRATION_STAFF_CREATED", "REGISTRATION_REJOINED",
    "RECONFIRMED", "TICKET_RESEND", "TICKET_REPLACED", "EVENT_REINSTATED",
})
RECONFIRMATION_KINDS = frozenset({"EVENT_CHANGED", "RECONFIRMATION_REQUESTED", "EVENT_REINSTATED"})


def _safe_url(value):
    value = str(value or "").strip()
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return ""
    return value


def _display_datetime(value, timezone_name):
    if value is None:
        return ""
    try:
        local = value.astimezone(ZoneInfo(timezone_name))
    except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
        local = value
    return f"{local:%A %d %B %Y, %H:%M}"


def _localized_datetime_parts(value, timezone_name):
    if value is None:
        return {"date": "", "time": ""}
    try:
        local = value.astimezone(ZoneInfo(timezone_name))
    except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
        local = value
    return {"date": f"{local:%A %d %B %Y}", "time": f"{local:%H:%M}"}


def _event_details(event):
    timezone_name = str(getattr(event, "timezone", "") or "UTC")
    snapshot = getattr(event, "venue_snapshot", None) or {}
    venue = getattr(event, "venue", None)
    venue_name = getattr(venue, "name", "") or snapshot.get("name", "") or getattr(event, "location_name", "")
    address_parts = [snapshot.get(key, "") for key in ("address_line_1", "address_line_2", "town", "postcode", "country_code")]
    address = ", ".join(str(part).strip() for part in address_parts if str(part).strip())
    if not address and venue is not None:
        address_parts = [getattr(venue, key, "") for key in ("address_line_1", "address_line_2", "town", "postcode", "country_code")]
        address = ", ".join(str(part).strip() for part in address_parts if str(part).strip())
    space = getattr(getattr(event, "venue_space", None), "name", "")
    format_value = getattr(event, "format", "")
    format_label = {"IN_PERSON": "In person", "ONLINE": "Online", "HYBRID": "Hybrid"}.get(format_value, format_value or "")
    start_parts = _localized_datetime_parts(getattr(event, "start_at", None), timezone_name)
    end_parts = _localized_datetime_parts(getattr(event, "end_at", None), timezone_name)
    return {
        "name": str(getattr(event, "name", "") or ""),
        "start_at": _display_datetime(getattr(event, "start_at", None), timezone_name),
        "end_at": _display_datetime(getattr(event, "end_at", None), timezone_name),
        "start_date": start_parts["date"],
        "start_time": start_parts["time"],
        "end_date": end_parts["date"],
        "end_time": end_parts["time"],
        "timezone": timezone_name,
        "format_label": format_label,
        "venue_name": str(venue_name or ""),
        "venue_space_name": str(space or snapshot.get("space_name", "") or ""),
        "venue_address": address,
    }


def _safe_change_list(previous, revised):
    if previous is None or revised is None:
        return []
    old = _event_details(previous)
    new = _event_details(revised)
    labels = (("start_at", "Start time"), ("end_at", "End time"), ("timezone", "Timezone"),
              ("format_label", "Format"), ("venue_name", "Venue"), ("venue_address", "Address"))
    return [{"label": label, "old_value": old[key], "new_value": new[key]} for key, label in labels if old[key] != new[key]]


def build_event_rendering_context(*, participation, notification_kind, ticket=None,
                                  resource_version=None, previous_event=None,
                                  revised_event=None, allow_online_access=False,
                                  action_url=None, action_label=None,
                                  participant_facing_reason=None, now=None):
    """Build an allowlisted, presentation-safe Event email context.

    This function performs no writes, queue transitions, audit operations or
    provider calls. Online details and action URLs require explicit, already
    authorized inputs; they are never inferred from identity or membership.
    """
    if notification_kind not in EVENT_NOTIFICATION_TEMPLATE_MAP:
        raise ValueError("Unsupported Event notification kind.")
    if participation is None or getattr(participation, "event", None) is None or getattr(participation, "person", None) is None:
        raise ValueError("An Event participation with Event and Person is required.")
    if resource_version is not None and int(resource_version) != participation.registration_version:
        raise ValueError("The notification version does not match the participation.")
    if ticket is not None and ticket.participation_id != participation.pk:
        raise ValueError("The ticket does not belong to the Event participation.")
    event = participation.event
    revised_event = revised_event or event
    details = _event_details(revised_event)
    online_url = _safe_url(getattr(revised_event, "online_join_url", "")) if allow_online_access else ""
    online_platform = str(getattr(revised_event, "online_platform", "") or "") if online_url else ""
    details.update({"online_platform": online_platform, "online_join_url": online_url, "url": ""})
    person = participation.person
    context = {
        "notification_kind": notification_kind,
        "recipient": {"first_name": str(getattr(person, "first_name", "") or "")},
        "event": details,
        "ticket": {},
        "reconfirmation": {},
        "changes": _safe_change_list(previous_event, revised_event) if notification_kind in RECONFIRMATION_KINDS else [],
        "cancellation": {},
        "action": {"url": _safe_url(action_url), "label": str(action_label or "")[:200],
                   "instructions": "Please contact the Elevate MK team for staff assistance." if not action_url and notification_kind in RECONFIRMATION_KINDS else ""},
    }
    if notification_kind in RECONFIRMATION_KINDS:
        pending_reconfirmation = getattr(participation, "registration_lifecycle", "") == "PENDING_RECONFIRMATION"
        context["reconfirmation"] = {
            "deadline": _display_datetime(getattr(participation, "reconfirmation_deadline", None), details["timezone"]),
            "url": _safe_url(action_url),
            "reserved_place": pending_reconfirmation,
            "ticket_suspended": pending_reconfirmation,
            "expires_if_not_confirmed": True,
        }
    if notification_kind == "REGISTRATION_CANCELLED":
        context["cancellation"] = {"scope": "registration", "reason": str(participant_facing_reason or ""), "occurred_at": _display_datetime(getattr(participation, "registration_lifecycle_changed_at", None), details["timezone"])}
    elif notification_kind == "EVENT_CANCELLED":
        context["cancellation"] = {"scope": "event", "reason": str(participant_facing_reason or ""), "occurred_at": _display_datetime(getattr(event, "cancelled_at", None), details["timezone"])}
    if notification_kind in TICKET_NOTIFICATION_KINDS and ticket is not None:
        from events.registration_services import evaluate_ticket_validity
        validity = evaluate_ticket_validity(ticket=ticket, now=now or timezone.now())
        eligible = bool(validity["valid"] and ticket.is_current and ticket.status == ticket.Status.ISSUED and notification_kind != "EVENT_REINSTATED")
        context["ticket"] = {"reference": str(ticket.public_id), "qr_available": eligible}
    subject = EVENT_SUBJECTS[notification_kind].format(event_name=details["name"]).replace("\r", " ").replace("\n", " ")[:998]
    return {"template_name": EVENT_TEMPLATE_NAMES[event_template_name(notification_kind)], "subject": subject, "context": context}


def render_event_notification(**kwargs):
    """Render an Event notification in memory for preview or later delivery."""
    prepared = build_event_rendering_context(**kwargs)
    return {**prepared, "html": render_to_string(prepared["template_name"], prepared["context"])}


def event_template_name(notification_kind):
    """Return the repository template key without activating delivery."""

    return EVENT_NOTIFICATION_TEMPLATE_MAP[notification_kind]
