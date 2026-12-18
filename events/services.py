import re
import calendar
import hashlib
import json
import uuid
import warnings
import logging
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta
from html import escape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify
from PIL import Image

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.pdf_validation import PDF_MIME, PDF_MAX_BYTES, validate_pdf_upload
from audit.models import LegalHold
from events.agenda_services import apply_coordinated_reschedule_locked, cleanup_event_agenda_locked, require_event_agenda_writable, validate_event_schedule_for_agenda
from events.catalogue_services import _audit as catalogue_audit, _impact_token, _trusted_admin, _version_matches, require_reason
from events.models import Event, EventAgenda, EventAttendeeDiscoveryConfig, EventCategory, EventDeletionEvidence, EventMedia, EventParticipation, EventPublicationSchedule, EventRegistrationConfig, EventSeries, EventSeriesExcludedOccurrence, EventSeriesRecovery, EventTag, ExternalEventReference, Venue, VenueSpace
from events.registration_services import apply_significant_event_change_reconfirmation
from events.storage_consistency import cleanup_new_object, save_new_object
from events.location_contract import (
    LOCATION_AUDIT_REDACTED_FIELDS,
    SERVER_MANAGED_LOCATION_FIELDS,
    redact_location_audit_payload,
    project_location_snapshot,
)
from events.location_contract import LocationSource, RESTRICTED_LOCATION_FIELDS, SNAPSHOT_SCHEMA_VERSION, STRUCTURED_LOCATION_FIELDS
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability
from notifications.event_notifications import enqueue_event_notification


logger = logging.getLogger(__name__)


ALLOWED_RICH_TEXT_TAGS = {"p", "br", "strong", "em", "ul", "ol", "li", "a", "h2", "h3", "blockquote"}


def sanitize_description_html(value):
    """Apply a deliberately small, attribute-safe HTML allowlist.

    Rich text is presentation content only; links are restricted to http(s)
    and mailto schemes and all event-handler/style attributes are discarded.
    """
    if not value:
        return ""

    class SafeRichTextParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.output = []
            self.skip_depth = 0

        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag in {"script", "style", "iframe", "object", "embed", "svg", "math"}:
                self.skip_depth += 1
                return
            if self.skip_depth or tag not in ALLOWED_RICH_TEXT_TAGS:
                return
            if tag == "br":
                self.output.append("<br>")
            elif tag == "a":
                href = next((value for name, value in attrs if name.lower() == "href" and value), "")
                if re.match(r"^(https?://|mailto:)", href, flags=re.I):
                    self.output.append(f'<a href="{escape(href, quote=True)}" rel="noopener noreferrer">')
                else:
                    self.output.append("<a>")
            else:
                self.output.append(f"<{tag}>")

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)
            if tag.lower() != "br":
                self.handle_endtag(tag)

        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in {"script", "style", "iframe", "object", "embed", "svg", "math"}:
                self.skip_depth = max(0, self.skip_depth - 1)
                return
            if not self.skip_depth and tag in ALLOWED_RICH_TEXT_TAGS and tag != "br":
                self.output.append(f"</{tag}>")

        def handle_data(self, data):
            if not self.skip_depth:
                self.output.append(escape(data))

    parser = SafeRichTextParser()
    parser.feed(str(value))
    parser.close()
    return "".join(parser.output)


def _audit(*, action, event, actor, changes=None, metadata=None):
    record_audit_event(
        action=action,
        actor_user=actor,
        entity_type="Event",
        entity_id=event.pk,
        changes=redact_location_audit_payload(changes or {}),
        metadata=metadata or {},
    )


def _require_consumer_content_capability(actor, request=None, event=None):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_CONSUMER_CONTENT_MANAGE, request=request):
        try:
            record_audit_event(
                action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
                actor_user=actor if getattr(actor, "is_authenticated", False) else None,
                entity_type="EventAuthorization",
                entity_id=hashlib.sha256(f"event:{getattr(event, 'pk', None) or 'new'}".encode()).hexdigest()[:24],
                metadata={"operation": "CONSUMER_CONTENT_MANAGE", "outcome": "DENIED"},
                request_id=getattr(request, "request_id", None),
            )
        except Exception:
            logger.exception("Unable to persist Event consumer-content authorization denial audit event.")
        raise PermissionDenied("You do not have the required consumer content capability.")


def _validate_promotional_values(*, event, values):
    if "promotional_summary" in values:
        values["promotional_summary"] = sanitize_description_html(values["promotional_summary"]).strip()
        if len(values["promotional_summary"]) > 500:
            raise ValidationError({"promotional_summary": "A promotional summary must be 500 characters or fewer."})
    if values.get("public_promotion_enabled"):
        visibility = values.get("visibility", event.visibility)
        if visibility != Event.Visibility.MEMBERS_ONLY:
            raise ValidationError({"public_promotion_enabled": "Promotion is only available for members-only Events."})
        summary = values.get("promotional_summary", event.promotional_summary)
        if not str(summary or "").strip():
            raise ValidationError({"promotional_summary": "A promotional summary is required when promotion is enabled."})
        if values.get("promotional_cover_media", event.promotional_cover_media) is None:
            raise ValidationError({"promotional_cover_media": "An approved promotional cover is required when promotion is enabled."})
    cover = values.get("promotional_cover_media", event.promotional_cover_media)
    if cover is not None:
        if cover.event_id != event.pk:
            raise ValidationError({"promotional_cover_media": "The promotional cover must belong to this Event."})
        if (
            not cover.is_active
            or cover.purpose != EventMedia.Purpose.COVER
            or cover.media_kind != EventMedia.Kind.IMAGE
            or cover.access_mode not in {EventMedia.AccessMode.PUBLIC, EventMedia.AccessMode.MEMBERS_ONLY}
        ):
            raise ValidationError({"promotional_cover_media": "The promotional cover must be an active eligible Event cover image."})
    return values


def _location_source(values, current=None):
    if "location_source" in values and values["location_source"] not in (None, ""):
        return values["location_source"]
    if values.get("format", getattr(current, "format", None)) == Event.Format.ONLINE:
        return LocationSource.ONLINE
    if current and current.location_source:
        return current.location_source
    if values.get("venue", getattr(current, "venue", None)) is not None:
        return LocationSource.REUSABLE_VENUE
    if values.get("location_name", getattr(current, "location_name", "")):
        return LocationSource.LEGACY_UNSTRUCTURED
    return None


def _validate_location_details(details, *, actor, request=None, source):
    if details in (None, ""):
        details = {}
    if not isinstance(details, dict):
        raise ValidationError({"location_details": "Location details must be an object."})
    details = dict(details)
    unknown = set(details) - STRUCTURED_LOCATION_FIELDS
    if unknown:
        raise ValidationError({field: "Unsupported location detail." for field in sorted(unknown)})
    if RESTRICTED_LOCATION_FIELDS.intersection(details) and not user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE, request=request):
        raise PermissionDenied("Restricted location management capability is required.")
    if source != LocationSource.ONE_OFF_STRUCTURED and any(field in details for field in {"address_line_1", "address_line_2", "town", "region", "postcode", "country_code", "latitude", "longitude"}):
        raise ValidationError({"location_details": "Structured address fields require ONE_OFF_STRUCTURED."})
    country = details.get("country_code")
    if source == LocationSource.ONE_OFF_STRUCTURED and country in (None, ""):
        country = "GB"
        details["country_code"] = country
    if country is not None:
        country = str(country).upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ValidationError({"country_code": "Country code must be a two-letter ISO code."})
        details["country_code"] = country
    latitude, longitude = details.get("latitude"), details.get("longitude")
    for field in ("latitude", "longitude"):
        if field not in details:
            continue
        value = details[field]
        if value is None or (isinstance(value, str) and not value.strip()):
            details[field] = None
    latitude, longitude = details.get("latitude"), details.get("longitude")
    if (latitude is None) != (longitude is None):
        raise ValidationError({"latitude": "Latitude and longitude must be supplied together."})
    for field, lower, upper, label in (
        ("latitude", Decimal("-90"), Decimal("90"), "Latitude"),
        ("longitude", Decimal("-180"), Decimal("180"), "Longitude"),
    ):
        value = details.get(field)
        if value is None:
            continue
        try:
            coordinate = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError({field: f"{label} must be a valid decimal."}) from exc
        if not coordinate.is_finite() or not lower <= coordinate <= upper:
            raise ValidationError({field: f"{label} must be between {lower} and {upper}."})
    return details


def _capture_location_snapshot(*, source, venue=None, space=None, details=None, display_name=""):
    details = dict(details or {})
    revision_material = {
        "source": source,
        "venue_id": getattr(venue, "pk", None),
        "venue_updated_at": str(getattr(venue, "updated_at", "")),
        "space_id": getattr(space, "pk", None),
        "space_updated_at": str(getattr(space, "updated_at", "")),
        "details": details,
        "display_name": display_name,
    }
    snapshot = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "captured_at": timezone.now().isoformat(),
        "revision": hashlib.sha256(json.dumps(revision_material, sort_keys=True, default=str).encode("utf-8")).hexdigest(),
        "location_source": source,
        "venue": {"id": venue.pk, "name": venue.name} if venue else None,
        "space": {"id": space.pk, "name": space.name, "floor": space.floor, "room_number": space.room_number} if space else None,
        "display_name": display_name or details.get("display_name", ""),
    }
    if source == LocationSource.REUSABLE_VENUE and venue:
        snapshot.update({field: getattr(venue, field) for field in ("address_line_1", "address_line_2", "town", "postcode", "country_code", "latitude", "longitude", "directions", "parking", "accessibility_information")})
        if space:
            snapshot["accessibility_information"] = space.accessibility_information or snapshot["accessibility_information"]
        snapshot["arrival_instructions"] = space.arrival_instructions if space else ""
        snapshot["restricted_arrival_instructions"] = (space.restricted_arrival_instructions if space else venue.restricted_arrival_instructions)
    elif source == LocationSource.ONE_OFF_STRUCTURED:
        snapshot.update({key: details.get(key, "") for key in STRUCTURED_LOCATION_FIELDS if key != "display_name"})
    snapshot["overrides"] = {key: details[key] for key in ("directions", "parking", "accessibility_information", "arrival_instructions", "restricted_arrival_instructions", "display_name") if key in details}
    for key in snapshot["overrides"]:
        if key != "display_name":
            snapshot[key] = snapshot["overrides"][key]
        else:
            snapshot["display_name"] = snapshot["overrides"][key]
    return snapshot


def _prepare_location(values, *, current=None, actor, request=None, assignment_changed=False):
    source = _location_source(values, current)
    event_format = values.get("format", getattr(current, "format", Event.Format.IN_PERSON))
    if event_format == Event.Format.ONLINE and source != LocationSource.ONLINE:
        raise ValidationError({"location_source": "Online Events require the ONLINE location source."})
    if event_format != Event.Format.ONLINE and source == LocationSource.ONLINE:
        raise ValidationError({"location_source": "Physical Events cannot use the ONLINE location source."})
    venue = values.get("venue", getattr(current, "venue", None))
    space = values.get("venue_space", getattr(current, "venue_space", None))
    if "location_details" in values:
        submitted_details = values["location_details"]
    elif current is not None and source != getattr(current, "location_source", None):
        # A source transition must not carry structured details from the
        # previous source into the new source's validation. Omitted details
        # still mean unchanged when the source itself is unchanged.
        submitted_details = {}
    else:
        submitted_details = getattr(current, "location_details", {})
    if source == LocationSource.ONLINE and "location_details" not in values:
        submitted_details = {}
    preserved_restricted = {}
    current_details = getattr(current, "location_details", None)
    if source != LocationSource.ONLINE and isinstance(current_details, dict):
        submitted_restricted = submitted_details.keys() if isinstance(submitted_details, dict) else ()
        missing_restricted = RESTRICTED_LOCATION_FIELDS.difference(submitted_restricted)
        if missing_restricted and any(field in current_details for field in missing_restricted) and not user_has_capability(
            actor,
            CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE,
            request=request,
        ):
            preserved_restricted = {
                field: current_details[field]
                for field in missing_restricted
                if field in current_details
            }
            if isinstance(submitted_details, dict):
                submitted_details = {
                    field: value
                    for field, value in submitted_details.items()
                    if field not in preserved_restricted
                }
            elif submitted_details in (None, ""):
                submitted_details = {}
    details = _validate_location_details(submitted_details, actor=actor, request=request, source=source)
    details.update(preserved_restricted)
    if source == LocationSource.ONLINE:
        if venue or space or details:
            raise ValidationError({"location_source": "Online locations cannot include a Venue, Space, or physical location details."})
        venue = space = None
    elif source == LocationSource.REUSABLE_VENUE:
        if venue is None:
            raise ValidationError({"venue": "Reusable venue locations require a Venue."})
        same_existing_venue = current is not None and getattr(current, "venue_id", None) == getattr(venue, "pk", None)
        venue = _require_active_venue(venue) if assignment_changed or not same_existing_venue else Venue.objects.select_for_update().get(pk=venue.pk)
        space = _validate_venue_space(venue, space, require_active=assignment_changed)
    elif source == LocationSource.ONE_OFF_STRUCTURED:
        if venue or space:
            raise ValidationError({"venue": "Structured one-off locations cannot reference a reusable Venue or Space."})
    elif source == LocationSource.LEGACY_UNSTRUCTURED:
        venue = space = None
    if assignment_changed or source != getattr(current, "location_source", None) or ("location_details" in values and details != getattr(current, "location_details", {})):
        values["venue_snapshot"] = _capture_location_snapshot(source=source, venue=venue, space=space, details=details, display_name=values.get("location_name", getattr(current, "location_name", ""))) if source else {}
    values["location_source"] = source
    values["location_details"] = details
    values["venue"] = venue
    values["venue_space"] = space
    return values


def _location_assignment_changed(values, current):
    """Return whether an update changes either persisted location association."""
    if current is None:
        return True
    for field in ("venue", "venue_space"):
        if field not in values:
            continue
        candidate = getattr(values[field], "pk", values[field])
        if candidate != getattr(current, f"{field}_id"):
            return True
    return False


def _require_publishable_location(event):
    source = event.location_source or _location_source({}, event)
    if source == LocationSource.ONLINE:
        return
    if source == LocationSource.REUSABLE_VENUE:
        snapshot = event.venue_snapshot or {}
    elif source == LocationSource.ONE_OFF_STRUCTURED:
        snapshot = event.location_details or {}
    else:
        raise ValidationError({"location_source": "A structured location is required before publication."})
    missing = [field for field in ("address_line_1", "town", "country_code") if not str(snapshot.get(field, "")).strip()]
    if missing:
        raise ValidationError({"location": "Physical publication requires address line 1, town or city, and country."})
    if not str(snapshot.get("postcode", "")).strip():
        raise ValidationError({"postcode": "A postcode is required for physical publication."})


def _lock_event_location(record):
    venue = Venue.objects.select_for_update().get(pk=record.venue_id) if record.venue_id else None
    space = VenueSpace.objects.select_for_update().get(pk=record.venue_space_id) if record.venue_space_id else None
    if space and (venue is None or space.venue_id != venue.pk):
        raise ValidationError({"venue_space": "The selected space must belong to the selected venue."})
    return venue, space


def _require_active_superuser(actor):
    lifecycle_state = getattr(actor, "account_lifecycle_state", "ACTIVE")
    active_state = getattr(getattr(actor, "AccountLifecycleState", None), "ACTIVE", "ACTIVE")
    if not getattr(actor, "is_authenticated", False) or not getattr(actor, "is_active", False) or not getattr(actor, "is_superuser", False) or lifecycle_state != active_state:
        raise PermissionDenied("Only an active authenticated Django superuser may use an administrative override.")


def _resolve_event_taxonomy(*, category=None, tags=None):
    """Resolve classification through the active backend-owned taxonomy."""
    if category is not None:
        category_id = getattr(category, "pk", category)
        category = EventCategory.objects.filter(pk=category_id, is_active=True).first()
        if category is None:
            raise ValidationError({"category": "Only active categories may be assigned."})

    if tags is None:
        return category, tags

    tag_ids = [getattr(tag, "pk", tag) for tag in tags]
    if len(tag_ids) != len(set(tag_ids)):
        raise ValidationError({"tags": "Each tag may be selected only once."})
    resolved_tags = list(EventTag.objects.filter(pk__in=tag_ids, is_active=True))
    if len(resolved_tags) != len(tag_ids):
        raise ValidationError({"tags": "Only active tags may be assigned."})
    tags_by_id = {tag.pk: tag for tag in resolved_tags}
    return category, [tags_by_id[tag_id] for tag_id in tag_ids]


def _ensure_native_registration_config(event):
    """Give newly created first-party occurrences the current native default."""
    EventRegistrationConfig.objects.get_or_create(
        event=event,
        defaults={"registration_method": EventRegistrationConfig.RegistrationMethod.NATIVE},
    )


def _ensure_event_attendee_discovery_config(event):
    """Create the default discovery config on supported Event write paths only."""
    return EventAttendeeDiscoveryConfig.objects.get_or_create(
        event=event,
        defaults={"is_enabled": True, "revision": 1},
    )[0]


def event_attendee_discovery_config_payload(*, event, config=None):
    """Return the CRM-safe Event attendee discovery configuration projection."""
    config = config or EventAttendeeDiscoveryConfig.objects.filter(event_id=event.pk).first()
    return {
        "event_id": event.pk,
        "is_enabled": config.is_enabled if config is not None else True,
        "revision": config.revision if config is not None else 1,
        "updated_at": config.updated_at if config is not None else event.updated_at,
    }


@transaction.atomic
def update_event_attendee_discovery_config(*, event_id, actor, is_enabled, expected_revision, request=None):
    """Update Event attendee discovery without affecting participation state."""
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request):
        raise PermissionDenied("You do not have the required capability.")
    event = Event.objects.select_for_update().get(pk=event_id)
    config, _created = EventAttendeeDiscoveryConfig.objects.select_for_update().get_or_create(
        event_id=event.pk,
        defaults={"is_enabled": True, "revision": 1},
    )
    if expected_revision != config.revision:
        raise ValidationError({"revision": "The attendee discovery configuration changed; refresh and retry."})
    if config.is_enabled == is_enabled:
        return event, config
    previous_enabled = config.is_enabled
    config.is_enabled = is_enabled
    config.revision += 1
    config.updated_by = actor
    config.save(update_fields=["is_enabled", "revision", "updated_by", "updated_at"])
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventAttendeeDiscoveryConfig",
        entity_id=config.pk,
        metadata={
            "operation": "ATTENDEE_DISCOVERY_CONFIG_UPDATED",
            "event_id": event.pk,
            "previous_is_enabled": previous_enabled,
            "is_enabled": config.is_enabled,
            "revision": config.revision,
        },
        subject_person=None,
        request_id=(request.headers.get("X-Request-ID") if request else None),
        ip_address=(request.META.get("REMOTE_ADDR") if request else None),
    )
    return event, config


@transaction.atomic
def create_event(*, actor, request=None, **values):
    values.pop("expected_updated_at", None)
    governance_fields = {"public_promotion_enabled", "promotional_summary", "promotional_cover_media"}
    if governance_fields.intersection(values):
        _require_consumer_content_capability(actor, request=request)
        values = _validate_promotional_values(event=Event(), values=values)
    tags = values.pop("tags", None)
    values["category"], tags = _resolve_event_taxonomy(category=values.get("category"), tags=tags)
    values["description_html"] = sanitize_description_html(values.get("description_html", ""))
    values.setdefault("created_by", actor)
    values.setdefault("updated_by", actor)
    managed_fields = SERVER_MANAGED_LOCATION_FIELDS.intersection(values)
    if managed_fields:
        raise ValidationError({field: "This field is server-managed." for field in sorted(managed_fields)})
    values = _prepare_location(values, actor=actor, request=request, assignment_changed=True)
    if not values.get("slug"):
        base_slug = slugify(values["name"]) or "event"
        values["slug"] = base_slug
        suffix = 2
        while Event.objects.filter(slug=values["slug"]).exists():
            values["slug"] = f"{base_slug}-{suffix}"
            suffix += 1
    event = Event(**values)
    event.full_clean()
    event.save()
    _ensure_native_registration_config(event)
    _ensure_event_attendee_discovery_config(event)
    if tags is not None:
        event.tags.set(tags)
    _audit(action=AuditEvent.Action.EVENT_CREATED, event=event, actor=actor)
    return event


@transaction.atomic
def update_event(*, event, actor, request=None, **values):
    event = Event.objects.select_for_update().get(pk=event.pk)
    expected_updated_at = values.pop("expected_updated_at", None)
    governance_fields = {"public_promotion_enabled", "promotional_summary", "promotional_cover_media"}
    if "visibility" in values and values["visibility"] != Event.Visibility.MEMBERS_ONLY and event.public_promotion_enabled:
        governance_fields = governance_fields | {"visibility"}
    if governance_fields.intersection(values):
        _require_consumer_content_capability(actor, request=request, event=event)
        if expected_updated_at is None:
            raise ValidationError({"expected_updated_at": "The current Event timestamp is required for governance changes."})
        if expected_updated_at != event.updated_at:
            raise ValidationError({"expected_updated_at": "The Event changed; refresh and retry."})
        values = _validate_promotional_values(event=event, values=values)
    if "visibility" in values and values["visibility"] != Event.Visibility.MEMBERS_ONLY:
        if event.public_promotion_enabled and "public_promotion_enabled" not in values:
            values["public_promotion_enabled"] = False
            values["promotional_cover_media"] = None
    if {"start_at", "end_at", "timezone"}.intersection(values):
        require_event_agenda_writable(event)
        validate_event_schedule_for_agenda(
            event,
            start_at=values.get("start_at", event.start_at),
            end_at=values.get("end_at", event.end_at),
        )
    if event.status == Event.Status.POSTPONED and {"start_at", "end_at", "timezone"}.intersection(values):
        raise ValidationError({"event": "Postponed events must be rescheduled through the reschedule workflow."})
    tags = values.pop("tags", None)
    if "category" in values or tags is not None:
        category = values.get("category") if "category" in values else None
        resolved_category, tags = _resolve_event_taxonomy(category=category, tags=tags)
        if "category" in values:
            values["category"] = resolved_category
    if "description_html" in values:
        values["description_html"] = sanitize_description_html(values["description_html"])
    managed_fields = SERVER_MANAGED_LOCATION_FIELDS.intersection(values)
    if managed_fields:
        raise ValidationError({field: "This field is server-managed." for field in sorted(managed_fields)})
    location_keys = {"location_source", "location_details", "venue", "venue_space", "location_name", "format"}
    if location_keys.intersection(values):
        values = _prepare_location(values, current=event, actor=actor, request=request, assignment_changed=_location_assignment_changed(values, event))
    values["updated_by"] = actor
    venue_changed = "venue" in values and (event.venue_id != getattr(values["venue"], "pk", None))
    changed = {}
    previous_governance = {
        field: getattr(event, field)
        for field in ("public_promotion_enabled", "promotional_summary", "promotional_cover_media_id")
    }
    for key, value in values.items():
        if key == "updated_by":
            continue
        if hasattr(event, key) and getattr(event, key) != value:
            if key not in LOCATION_AUDIT_REDACTED_FIELDS:
                changed[key] = {"updated": True} if key == "promotional_summary" else {"from": _audit_value(getattr(event, key)), "to": _audit_value(value)}
            setattr(event, key, value)
    event.full_clean()
    event.save()
    if tags is not None:
        event.tags.set(tags)
    _audit(action=AuditEvent.Action.EVENT_UPDATED, event=event, actor=actor, changes=changed)
    significant_event_fields = {"start_at", "timezone", "venue", "venue_space", "format"}
    if significant_event_fields.intersection(changed):
        apply_significant_event_change_reconfirmation(event=event, actor=actor, request=request, changed_fields=changed.keys())
    if "public_promotion_enabled" in values and previous_governance["public_promotion_enabled"] != event.public_promotion_enabled:
        _audit(
            action=AuditEvent.Action.EVENT_UPDATED,
            event=event,
            actor=actor,
            metadata={"operation": "consumer_promotion_enabled" if event.public_promotion_enabled else "consumer_promotion_disabled", "outcome": "SUCCEEDED"},
        )
    if "promotional_summary" in values and previous_governance["promotional_summary"] != event.promotional_summary:
        _audit(action=AuditEvent.Action.EVENT_UPDATED, event=event, actor=actor, metadata={"operation": "promotional_summary_updated", "outcome": "SUCCEEDED"})
    if "promotional_cover_media" in values and previous_governance["promotional_cover_media_id"] != event.promotional_cover_media_id:
        _audit(
            action=AuditEvent.Action.EVENT_UPDATED,
            event=event,
            actor=actor,
            metadata={"operation": "promotional_cover_approved" if event.promotional_cover_media_id else "promotional_cover_withdrawn", "outcome": "SUCCEEDED"},
        )
    return event


def _audit_value(value):
    if hasattr(value, "pk"):
        return value.pk
    if isinstance(value, (datetime,)):
        return value.isoformat()
    return value


def _require_active_venue(venue):
    if venue is None:
        return None
    locked = Venue.objects.select_for_update().get(pk=venue.pk)
    if not locked.is_active:
        raise ValidationError({"venue": "Only active venues may be assigned."})
    return locked


def _validate_venue_space(venue, space, *, require_active=False):
    if space is None:
        return None
    locked = VenueSpace.objects.select_for_update().get(pk=space.pk)
    if venue is None or locked.venue_id != venue.pk:
        raise ValidationError({"venue_space": "The selected space must belong to the selected venue."})
    if require_active and not locked.is_active:
        raise ValidationError({"venue_space": "Only active venue spaces may be assigned."})
    return locked


@transaction.atomic
def create_event_series(*, actor, request=None, **values):
    tags = values.pop("tags", None)
    values["category"], tags = _resolve_event_taxonomy(category=values.get("category"), tags=tags)
    values["description_html"] = sanitize_description_html(values.get("description_html", ""))
    values.setdefault("created_by", actor)
    values.setdefault("updated_by", actor)
    managed_fields = SERVER_MANAGED_LOCATION_FIELDS.intersection(values)
    if managed_fields:
        raise ValidationError({field: "This field is server-managed." for field in sorted(managed_fields)})
    values = _prepare_location(values, actor=actor, request=request, assignment_changed=True)
    series = EventSeries(**values)
    series.full_clean()
    series.save()
    if tags is not None:
        series.tags.set(tags)
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventSeries",
        entity_id=series.pk,
        metadata={"operation": "created"},
    )
    return series


@transaction.atomic
def update_event_series(*, series, actor, request=None, **values):
    tags = values.pop("tags", None)
    if "category" in values or tags is not None:
        category = values.get("category") if "category" in values else None
        resolved_category, tags = _resolve_event_taxonomy(category=category, tags=tags)
        if "category" in values:
            values["category"] = resolved_category
    if "description_html" in values:
        values["description_html"] = sanitize_description_html(values["description_html"])
    if "venue_snapshot" in values:
        raise ValidationError({"venue_snapshot": "This field is server-managed."})
    location_keys = {"location_source", "location_details", "venue", "venue_space", "format"}
    if location_keys.intersection(values):
        values = _prepare_location(values, current=series, actor=actor, request=request, assignment_changed=_location_assignment_changed(values, series))
    changed = {}
    for key, value in values.items():
        if key == "updated_by":
            continue
        if hasattr(series, key) and getattr(series, key) != value:
            if key not in LOCATION_AUDIT_REDACTED_FIELDS:
                changed[key] = {"from": _audit_value(getattr(series, key)), "to": _audit_value(value)}
            setattr(series, key, value)
    series.updated_by = actor
    series.full_clean()
    series.save()
    if tags is not None:
        series.tags.set(tags)
        changed["tags"] = {"updated": True}
    if changed:
        record_audit_event(
            action=AuditEvent.Action.EVENT_UPDATED,
            actor_user=actor,
            entity_type="EventSeries",
            entity_id=series.pk,
            changes=redact_location_audit_payload(changed),
        )
    return series


def _location_refresh_eligible(event=None, series=None):
    if event is not None:
        return event.start_at > timezone.now() and not event.is_archived and event.status not in {Event.Status.CANCELLED, Event.Status.COMPLETED} and not event.is_customized_occurrence
    return bool(series and series.is_active)


def _snapshot_source_values(record):
    return {
        "location_source": record.location_source or _location_source({}, record),
        "venue": record.venue,
        "venue_space": record.venue_space,
        "location_details": record.location_details,
        "location_name": getattr(record, "location_name", record.location_details.get("display_name", "") if isinstance(record.location_details, dict) else ""),
    }


def _general_snapshot(value):
    result = dict(value or {})
    result.pop("restricted_arrival_instructions", None)
    if isinstance(result.get("overrides"), dict):
        result["overrides"] = {key: child for key, child in result["overrides"].items() if key not in RESTRICTED_LOCATION_FIELDS}
    return result


@transaction.atomic
def location_snapshot_preview(*, record, actor, request=None):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_SNAPSHOT_REFRESH, request=request):
        raise PermissionDenied("Location snapshot refresh capability is required.")
    locked = (Event.objects.select_for_update().get(pk=record.pk)
              if isinstance(record, Event) else EventSeries.objects.select_for_update().get(pk=record.pk))
    if not _location_refresh_eligible(event=locked if isinstance(locked, Event) else None, series=locked if isinstance(locked, EventSeries) else None):
        raise ValidationError({"record": "This record is not eligible for location snapshot refresh."})
    values = _snapshot_source_values(locked)
    values["venue"], values["venue_space"] = _lock_event_location(locked)
    candidate = _capture_location_snapshot(source=values["location_source"], venue=values["venue"], space=values["venue_space"], details=values["location_details"], display_name=values["location_name"])
    current = locked.venue_snapshot or {}
    restricted_changed = current.get("restricted_arrival_instructions") != candidate.get("restricted_arrival_instructions")
    if restricted_changed and not user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ, request=request):
        raise PermissionDenied("Restricted location read capability is required to inspect this difference.")
    restricted_allowed = user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ, request=request)
    return {"record_id": locked.pk, "revision": current.get("revision"), "candidate_revision": candidate.get("revision"), "changed": current != candidate, "restricted_changed": restricted_changed, "snapshot": project_location_snapshot(candidate, restricted_allowed=restricted_allowed), "_candidate_snapshot": candidate}


@transaction.atomic
def location_snapshot_refresh(*, record, actor, reason, confirm, expected_revision=None, expected_candidate_revision=None, request=None):
    if not reason or confirm is not True:
        raise ValidationError({"reason": "A reason and explicit confirmation are required."})
    preview = location_snapshot_preview(record=record, actor=actor, request=request)
    if preview["restricted_changed"] and not user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE, request=request):
        raise PermissionDenied("Restricted location management capability is required to apply this refresh.")
    if expected_revision is not None and expected_revision != preview["revision"]:
        raise ValidationError({"revision": "The record changed since preview."})
    if expected_candidate_revision is None or expected_candidate_revision != preview["candidate_revision"]:
        raise ValidationError({"candidate_revision": "The Venue or Space changed since preview; refresh the preview before applying."})
    model = Event if isinstance(record, Event) else EventSeries
    locked = model.objects.select_for_update().get(pk=record.pk)
    locked.venue_snapshot = preview["_candidate_snapshot"]
    locked.updated_by = actor
    locked.save(update_fields=["venue_snapshot", "updated_by", "updated_at"])
    record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor, entity_type=model.__name__, entity_id=locked.pk, metadata={"operation": "LOCATION_SNAPSHOT_REFRESHED", "reason_provided": True, "changed": preview["changed"], "restricted_changed": preview["restricted_changed"]})
    return locked


@transaction.atomic
def location_freshness(*, record, actor, request=None):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_SNAPSHOT_REFRESH, request=request):
        raise PermissionDenied("Location snapshot refresh capability is required.")
    model = Event if isinstance(record, Event) else EventSeries
    locked = model.objects.select_for_update().get(pk=record.pk)
    if not _location_refresh_eligible(event=locked if isinstance(locked, Event) else None, series=locked if isinstance(locked, EventSeries) else None):
        raise ValidationError({"record": "This record is not eligible for location freshness inspection."})
    values = _snapshot_source_values(locked)
    values["venue"], values["venue_space"] = _lock_event_location(locked)
    candidate = _capture_location_snapshot(source=values["location_source"], venue=values["venue"], space=values["venue_space"], details=values["location_details"], display_name=values["location_name"])
    current = locked.venue_snapshot or {}
    restricted_changed = current.get("restricted_arrival_instructions") != candidate.get("restricted_arrival_instructions")
    restricted_allowed = user_has_capability(actor, CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ, request=request)
    general_current = _general_snapshot(current)
    general_candidate = _general_snapshot(candidate)
    return {"record_id": locked.pk, "eligible": True, "changed": general_current != general_candidate or (restricted_allowed and restricted_changed), "general_changed": general_current != general_candidate, "restricted_changed": restricted_changed if restricted_allowed else None}


def location_navigation_payload(record):
    snapshot = record.venue_snapshot if isinstance(record.venue_snapshot, dict) else {}
    latitude, longitude = snapshot.get("latitude"), snapshot.get("longitude")
    if latitude is not None and longitude is not None:
        query = f"{latitude},{longitude}"
    else:
        query = ", ".join(str(snapshot.get(field, "")).strip() for field in ("address_line_1", "town", "region", "postcode", "country_code") if snapshot.get(field))
    if not query:
        return {"available": False, "url": None, "source": "snapshot"}
    from urllib.parse import quote
    return {"available": True, "url": f"https://www.google.com/maps/search/?api=1&query={quote(query)}", "source": "coordinates" if latitude is not None and longitude is not None else "address"}


@transaction.atomic
def bulk_location_snapshot_refresh(*, model, ids, actor, reason, confirm, expected_revisions=None, request=None):
    if not reason or confirm is not True or not ids:
        raise ValidationError({"records": "At least one record, a reason, and confirmation are required."})
    records = list(model.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    if len(records) != len(set(ids)):
        raise ValidationError({"records": "All selected records must exist."})
    previews = [location_snapshot_preview(record=record, actor=actor, request=request) for record in records]
    expected_revisions = expected_revisions or {}
    for preview in previews:
        if str(preview["record_id"]) in expected_revisions and expected_revisions[str(preview["record_id"])] != preview["candidate_revision"]:
            raise ValidationError({"revision": "A selected source changed since preview."})
        if str(preview["record_id"]) not in expected_revisions:
            raise ValidationError({"revision": "Every selected record requires its preview source revision."})
    for record, preview in zip(records, previews):
        record.venue_snapshot = preview["_candidate_snapshot"]
        record.updated_by = actor
        record.save(update_fields=["venue_snapshot", "updated_by", "updated_at"])
        record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor, entity_type=model.__name__, entity_id=record.pk, metadata={"operation": "LOCATION_SNAPSHOT_BULK_REFRESHED", "reason_provided": True})
    return records


@transaction.atomic
def set_event_series_active(*, series, actor, is_active):
    series = EventSeries.objects.select_for_update().get(pk=series.pk)
    if series.is_active == is_active:
        return series
    series.is_active = is_active
    series.updated_by = actor
    series.save(update_fields=["is_active", "updated_by", "updated_at"])
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventSeries",
        entity_id=series.pk,
        changes={"is_active": {"to": is_active}},
    )
    return series


@transaction.atomic
def delete_event_series(*, series, actor):
    series = EventSeries.objects.select_for_update().get(pk=series.pk)
    if series.events.exists():
        raise ValidationError({"series": "A series with generated events cannot be deleted; deactivate it instead."})
    series_id = series.pk
    series.delete()
    record_audit_event(action=AuditEvent.Action.EVENT_DELETED, actor_user=actor, entity_type="EventSeries", entity_id=series_id)


def event_taxonomy_impact(instance, *, lock_references=False):
    """Return reference counts and a mutation-bound token for one taxonomy row."""
    entity_type = instance.__class__.__name__
    if entity_type == "EventCategory":
        events = Event.objects.filter(category_id=instance.pk)
        series = EventSeries.objects.filter(category_id=instance.pk)
        through_rows = []
        operation = "event_category_mutation"
    elif entity_type == "EventTag":
        events = Event.objects.filter(tags=instance).distinct()
        series = EventSeries.objects.filter(tags=instance).distinct()
        event_through = Event.tags.through.objects.filter(eventtag_id=instance.pk)
        series_through = EventSeries.tags.through.objects.filter(eventtag_id=instance.pk)
        if lock_references:
            event_through = event_through.select_for_update()
            series_through = series_through.select_for_update()
        through_rows = [
            ("event_tag_link", row_id, True, None)
            for row_id in event_through.values_list("id", flat=True)
        ] + [
            ("series_tag_link", row_id, True, None)
            for row_id in series_through.values_list("id", flat=True)
        ]
        operation = "event_tag_mutation"
    else:
        raise ValidationError({"taxonomy": "Unsupported event taxonomy model."})

    if lock_references:
        events = events.select_for_update()
        series = series.select_for_update()
    event_rows = list(events.values_list("pk", "is_archived", "updated_at"))
    series_rows = list(series.values_list("pk", "is_active", "updated_at"))
    payload = {
        "event_count": len(event_rows),
        "active_event_count": sum(not archived for _pk, archived, _updated in event_rows),
        "series_count": len(series_rows),
        "active_series_count": sum(active for _pk, active, _updated in series_rows),
    }
    payload["impact_token"] = _impact_token(
        entity_type=entity_type,
        entity_id=instance.pk,
        operation=operation,
        rows=[
            *[("event", pk, not archived, updated) for pk, archived, updated in event_rows],
            *[("series", pk, active, updated) for pk, active, updated in series_rows],
            *through_rows,
        ],
    )
    return payload


def _taxonomy_integrity_error(exc):
    message = str(exc).lower()
    if "normalized_name" in message:
        return ValidationError({"name": "A taxonomy entry with this normalized name already exists."})
    return ValidationError({"slug": "A taxonomy entry with this slug already exists."})


@transaction.atomic
def create_event_taxonomy(*, model, actor, request=None, **values):
    values["is_active"] = values.get("is_active", True)
    if "name" in values:
        values["name"] = values["name"].strip()
    if "slug" in values:
        values["slug"] = slugify(values["slug"])
    instance = model(**values)
    if hasattr(instance, "created_by"):
        instance.created_by = actor
        instance.updated_by = actor
    try:
        instance.full_clean()
        instance.save()
    except IntegrityError as exc:
        raise _taxonomy_integrity_error(exc) from exc
    record_audit_event(
        action=AuditEvent.Action.CATALOGUE_CREATED,
        actor_user=actor,
        entity_type=model.__name__,
        entity_id=instance.pk,
        metadata={"operation": "created"},
    )
    return instance


@transaction.atomic
def update_event_taxonomy(
    *,
    instance,
    actor,
    request=None,
    reason=None,
    confirm=False,
    expected_updated_at=None,
    impact_token=None,
    **values,
):
    instance = instance.__class__.objects.select_for_update().get(pk=instance.pk)
    _version_matches(instance, expected_updated_at)
    impact = event_taxonomy_impact(instance, lock_references=True)
    if "name" in values:
        values["name"] = values["name"].strip()
    if "slug" in values:
        values["slug"] = slugify(values["slug"])
    changes = {field: value for field, value in values.items() if getattr(instance, field) != value}
    lifecycle_change = "is_active" in changes and changes["is_active"] != instance.is_active
    if (lifecycle_change or ("name" in changes and (impact["event_count"] or impact["series_count"]))) and not _trusted_admin(request):
        require_reason(reason, confirm)
        if impact_token != impact["impact_token"]:
            raise ValidationError({"impact_token": "The impact changed; refresh the impact preview and retry."})
    for key, value in values.items():
        setattr(instance, key, value)
    if hasattr(instance, "updated_by"):
        instance.updated_by = actor
    try:
        instance.full_clean()
        instance.save()
    except IntegrityError as exc:
        raise _taxonomy_integrity_error(exc) from exc
    action = (
        AuditEvent.Action.CATALOGUE_REACTIVATED
        if lifecycle_change and instance.is_active
        else AuditEvent.Action.CATALOGUE_DEACTIVATED
        if lifecycle_change
        else AuditEvent.Action.CATALOGUE_UPDATED
    )
    catalogue_audit(
        actor=actor,
        action=action,
        entity_type=instance.__class__.__name__,
        entity_id=instance.pk,
        changes={field: {"changed": True} for field in changes},
        reason=reason,
        metadata={"operation": "updated", "impact": impact},
    )
    return instance


def _canonical_occurrence_key(series, occurrence_key):
    parsed = parse_datetime(str(occurrence_key))
    if parsed is None or timezone.is_naive(parsed):
        raise ValidationError({"occurrence_key": "Occurrence keys must be timezone-aware ISO datetimes."})
    return parsed.astimezone(ZoneInfo(series.timezone)).isoformat()


@transaction.atomic
def exclude_series_occurrence(*, series, actor, occurrence_key, reason=""):
    series = EventSeries.objects.select_for_update().get(pk=series.pk)
    key = _canonical_occurrence_key(series, occurrence_key)
    exclusion, created = EventSeriesExcludedOccurrence.objects.get_or_create(
        series=series,
        occurrence_key=key,
        defaults={"reason": reason.strip(), "created_by": actor},
    )
    if not created and reason.strip() and exclusion.reason != reason.strip():
        exclusion.reason = reason.strip()
        exclusion.save(update_fields=["reason"])
    return exclusion


@transaction.atomic
def remove_series_exclusion(*, series, occurrence_key):
    series = EventSeries.objects.get(pk=series.pk)
    key = _canonical_occurrence_key(series, occurrence_key)
    exclusion = EventSeriesExcludedOccurrence.objects.get(series=series, occurrence_key=key)
    exclusion.delete()


@transaction.atomic
def apply_series_future_update(*, series, actor, from_occurrence_key, changes, include_customized=False):
    series = EventSeries.objects.select_for_update().get(pk=series.pk)
    previous_venue_id = series.venue_id
    boundary = parse_datetime(str(from_occurrence_key))
    if boundary is None or timezone.is_naive(boundary):
        raise ValidationError({"from_occurrence_key": "The start occurrence must be a timezone-aware ISO datetime."})
    boundary = boundary.astimezone(ZoneInfo(series.timezone))
    allowed = {
        "title", "short_description", "description_html", "format", "online_platform",
        "online_join_url", "online_access_instructions", "visibility", "venue", "category",
        "tags", "default_duration_minutes",
    }
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError({field: "This field cannot be applied to future occurrences." for field in unknown})
    if not changes:
        raise ValidationError({"changes": "At least one future-series change is required."})

    normalized = dict(changes)
    if "venue" in normalized:
        venue_id = normalized["venue"]
        normalized["venue"] = None if venue_id in (None, "") else Venue.objects.filter(pk=venue_id, is_active=True).first()
        if venue_id not in (None, "") and normalized["venue"] is None:
            raise ValidationError({"venue": "The selected venue does not exist or is inactive."})
    if "venue_space" in normalized:
        space_id = normalized["venue_space"]
        parent_id = getattr(normalized.get("venue", series.venue), "pk", None)
        normalized["venue_space"] = None if space_id in (None, "") else VenueSpace.objects.filter(pk=space_id, venue_id=parent_id, is_active=True).first()
        if space_id not in (None, "") and normalized["venue_space"] is None:
            raise ValidationError({"venue_space": "The selected space does not exist, belong to the Venue, or is inactive."})
    if "category" in normalized:
        category_id = normalized["category"]
        normalized["category"] = None if category_id in (None, "") else EventCategory.objects.filter(pk=category_id, is_active=True).first()
        if category_id not in (None, "") and normalized["category"] is None:
            raise ValidationError({"category": "The selected category does not exist or is inactive."})
    if "tags" in normalized:
        tag_ids = normalized["tags"] or []
        if len(tag_ids) != len(set(tag_ids)):
            raise ValidationError({"tags": "Each tag may be selected only once."})
        normalized["tags"] = list(EventTag.objects.filter(pk__in=tag_ids, is_active=True))
        if len(normalized["tags"]) != len(set(tag_ids)):
            raise ValidationError({"tags": "All selected tags must exist and be active."})
    if "description_html" in normalized:
        normalized["description_html"] = sanitize_description_html(normalized["description_html"])

    series_values = {key: value for key, value in normalized.items() if key != "title"}
    if "title" in normalized:
        series_values["title"] = normalized["title"]
    update_event_series(series=series, actor=actor, **series_values)
    event_fields = {
        "title": "name", "short_description": "short_description", "description_html": "description_html",
        "format": "format", "online_platform": "online_platform", "online_join_url": "online_join_url",
        "online_access_instructions": "online_access_instructions", "visibility": "visibility",
        "venue": "venue", "venue_space": "venue_space", "location_source": "location_source", "location_details": "location_details", "category": "category",
    }
    event_values = {event_key: normalized[series_key] for series_key, event_key in event_fields.items() if series_key in normalized}
    if "venue" in event_values and previous_venue_id != getattr(event_values["venue"], "pk", None):
        event_values["venue_snapshot"] = normalized["venue"].snapshot() if normalized["venue"] is not None else {}
    updated_ids = []
    events = series.events.select_for_update().filter(start_at__gte=boundary)
    if not include_customized:
        events = events.filter(is_customized_occurrence=False)
    for event in events:
        if "default_duration_minutes" in normalized:
            require_event_agenda_writable(event)
        for key, value in event_values.items():
            setattr(event, key, value)
        if "default_duration_minutes" in normalized:
            event.end_at = event.start_at + timedelta(minutes=normalized["default_duration_minutes"])
        validate_event_schedule_for_agenda(event, start_at=event.start_at, end_at=event.end_at)
        event.updated_by = actor
        event.full_clean()
        event.save()
        if "tags" in normalized:
            event.tags.set(normalized["tags"])
        _audit(action=AuditEvent.Action.EVENT_UPDATED, event=event, actor=actor, changes={"future_series_update": True})
        updated_ids.append(event.pk)
    return {"series": series, "updated_event_ids": updated_ids, "updated_count": len(updated_ids)}


@transaction.atomic
def transition_event(*, event, actor, transition, reason="", administrative_override=False):
    event = Event.objects.select_for_update().get(pk=event.pk)
    venue, space = _lock_event_location(event)
    if event.status == Event.Status.COMPLETED and transition in {"cancel", "postpone"}:
        raise ValidationError({"event": "Completed Events cannot be cancelled or postponed."})
    before = {
        "status": event.status,
        "publication_status": event.publication_status,
        "is_archived": event.is_archived,
        "publication_at": event.publication_at.isoformat() if event.publication_at else None,
    }
    if administrative_override:
        _require_active_superuser(actor)
    if administrative_override and not reason.strip():
        raise ValidationError({"reason": "An administrative reason is required for an override."})
    if administrative_override and len(reason.strip()) > 4000:
        raise ValidationError({"reason": "The administrative reason must be 4,000 characters or fewer."})
    if transition == "publish":
        _require_publishable_location(event)
        if venue and not venue.is_active:
            raise ValidationError({"event": "Events cannot be published while their venue is inactive."})
        if space and not space.is_active:
            raise ValidationError({"event": "Events cannot be published while their venue space is inactive."})
        if not administrative_override and (event.is_archived or event.status in {Event.Status.CANCELLED, Event.Status.COMPLETED, Event.Status.POSTPONED}):
            raise ValidationError({"event": "Archived, cancelled, completed, or postponed events cannot be published."})
        event.publication_status = Event.PublicationStatus.PUBLISHED
        event.publication_at = None
        event.first_published_at = event.first_published_at or timezone.now()
        action = AuditEvent.Action.EVENT_PUBLISHED
    elif transition == "unpublish":
        event.publication_status = Event.PublicationStatus.UNPUBLISHED
        action = AuditEvent.Action.EVENT_UNPUBLISHED
    elif transition == "cancel":
        if not reason.strip():
            raise ValidationError({"reason": "A cancellation reason is required."})
        event.status = Event.Status.CANCELLED
        event.cancelled_at = timezone.now()
        event.cancellation_reason = reason.strip()
        action = AuditEvent.Action.EVENT_CANCELLED
    elif transition == "postpone":
        if event.status != Event.Status.SCHEDULED:
            raise ValidationError({"event": "Only scheduled events can be postponed."})
        if not reason.strip():
            raise ValidationError({"reason": "A postponement reason is required."})
        if len(reason.strip()) > 4000:
            raise ValidationError({"reason": "The postponement reason must be 4,000 characters or fewer."})
        event.status = Event.Status.POSTPONED
        action = AuditEvent.Action.EVENT_POSTPONED
    elif transition == "archive":
        event.is_archived = True
        action = AuditEvent.Action.EVENT_ARCHIVED
    elif transition == "restore":
        event.is_archived = False
        action = AuditEvent.Action.EVENT_RESTORED
    else:
        raise ValidationError({"transition": "Unsupported event transition."})
    event.updated_by = actor
    event.full_clean()
    event.save()
    if transition == "cancel":
        now = timezone.now()
        for participation in EventParticipation.objects.select_related("person").filter(
            Q(event_id=event.pk)
            & (
                Q(registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED)
                | Q(
                    registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
                    reconfirmation_deadline__gt=now,
                )
            )
        ).order_by("pk"):
            enqueue_event_notification(participation=participation, kind="EVENT_CANCELLED")
    changes = {"transition": transition}
    if administrative_override:
        changes.update({
            "administrative_override": True,
            "override_reason": reason.strip(),
            "before": before,
            "after": {
                "status": event.status,
                "publication_status": event.publication_status,
                "is_archived": event.is_archived,
                "publication_at": event.publication_at.isoformat() if event.publication_at else None,
            },
        })
    metadata = {"operation": "POSTPONED", "reason": reason.strip()} if transition == "postpone" else None
    if transition == "postpone":
        for schedule in EventPublicationSchedule.objects.select_for_update().filter(
            event_id=event.pk,
            action=EventPublicationSchedule.Action.PUBLISH,
            status=EventPublicationSchedule.Status.PENDING,
        ):
            schedule.status = EventPublicationSchedule.Status.CANCELLED
            schedule.save(update_fields=["status", "updated_at"])
            record_audit_event(
                action=AuditEvent.Action.EVENT_PUBLICATION_CANCELLED,
                actor_user=actor,
                entity_type="EventPublicationSchedule",
                entity_id=schedule.pk,
                metadata={"event_id": event.pk, "operation": "POSTPONEMENT_AUTO_CANCEL"},
            )
    _audit(action=action, event=event, actor=actor, changes=changes, metadata=metadata)
    return event


@transaction.atomic
def reschedule_event(*, event, actor, start_at, end_at=None, timezone_name=None, reason="", agenda_mode="REJECT_INVALID", expected_event_schedule=None, expected_agenda_revision=None, request=None):
    event = Event.objects.select_for_update().get(pk=event.pk)
    require_event_agenda_writable(event)
    reason = reason.strip()
    if event.status != Event.Status.POSTPONED:
        raise ValidationError({"event": "Only postponed events can be rescheduled."})
    if not reason:
        raise ValidationError({"reason": "A rescheduling reason is required."})
    if len(reason) > 4000:
        raise ValidationError({"reason": "The rescheduling reason must be 4,000 characters or fewer."})
    if timezone.is_naive(start_at) or (end_at is not None and timezone.is_naive(end_at)):
        raise ValidationError({"start_at": "Timezone-aware datetimes are required."})
    if start_at <= timezone.now():
        raise ValidationError({"start_at": "The replacement start must be in the future."})
    if start_at == event.start_at:
        raise ValidationError({"start_at": "The replacement start must differ from the original schedule."})
    if end_at is not None and end_at <= start_at:
        raise ValidationError({"end_at": "The replacement end must be after the replacement start."})
    timezone_name = (timezone_name or event.timezone).strip()
    try:
        ZoneInfo(timezone_name)
    except (KeyError, TypeError, ValueError):
        raise ValidationError({"timezone": "Enter a valid IANA timezone."})
    venue, space = _lock_event_location(event)
    if venue and not venue.is_active:
        raise ValidationError({"venue": "Only active venues may be assigned."})
    if space and not space.is_active:
        raise ValidationError({"venue_space": "Only active venue spaces may be assigned."})
    agenda = EventAgenda.objects.select_for_update().filter(event_id=event.pk).first()
    if expected_event_schedule is not None:
        reviewed_schedule = {
            "start_at": event.start_at.isoformat(),
            "end_at": event.end_at.isoformat() if event.end_at else None,
            "timezone": event.timezone,
        }
        if expected_event_schedule != reviewed_schedule:
            raise ValidationError({"conflict": "The Event schedule changed; refresh and retry."})
    if agenda_mode == "SHIFT_AGENDA":
        apply_coordinated_reschedule_locked(
            event=event,
            start_at=start_at,
            end_at=end_at,
            timezone_name=timezone_name,
            agenda=agenda,
            expected_agenda_revision=expected_agenda_revision,
            actor=actor,
            reason=reason,
        )
    elif agenda_mode == "REJECT_INVALID":
        validate_event_schedule_for_agenda(event, start_at=start_at, end_at=end_at)
    else:
        raise ValidationError({"agenda_mode": "Unsupported agenda rescheduling mode."})
    old_schedule = {"start_at": _audit_value(event.start_at), "end_at": _audit_value(event.end_at), "timezone": event.timezone}
    event.start_at = start_at
    event.end_at = end_at
    event.timezone = timezone_name
    event.status = Event.Status.SCHEDULED
    event.updated_by = actor
    event.full_clean()
    event.save(update_fields=["start_at", "end_at", "timezone", "status", "updated_by", "updated_at"])
    apply_significant_event_change_reconfirmation(
        event=event,
        actor=actor,
        request=request,
        reason="event_rescheduled",
        changed_fields={"start_at", "timezone", "venue", "venue_space", "format"},
    )
    _audit(
        action=AuditEvent.Action.EVENT_UPDATED,
        event=event,
        actor=actor,
        changes={"start_at": {"from": old_schedule["start_at"], "to": _audit_value(start_at)}, "end_at": {"from": old_schedule["end_at"], "to": _audit_value(end_at)}, "timezone": {"from": old_schedule["timezone"], "to": timezone_name}, "status": {"from": Event.Status.POSTPONED, "to": Event.Status.SCHEDULED}},
        metadata={"operation": "RESCHEDULED", "reason": reason},
    )
    return event


@transaction.atomic
def schedule_publication(*, event, actor, action, execute_at, idempotency_key):
    if action not in EventPublicationSchedule.Action.values:
        raise ValidationError({"action": "Unsupported publication action."})
    parsed_execute_at = execute_at if isinstance(execute_at, datetime) else parse_datetime(str(execute_at))
    if not idempotency_key or parsed_execute_at is None or timezone.is_naive(parsed_execute_at):
        raise ValidationError({"execute_at": "A valid ISO datetime and idempotency key are required."})
    if parsed_execute_at <= timezone.now():
        raise ValidationError({"execute_at": "Publication actions must be scheduled for a future time."})
    event = Event.objects.select_for_update().get(pk=event.pk)
    venue, space = _lock_event_location(event)
    if action == EventPublicationSchedule.Action.PUBLISH and venue and not venue.is_active:
        raise ValidationError({"event": "Events cannot be scheduled for publication while their venue is inactive."})
    if action == EventPublicationSchedule.Action.PUBLISH and space and not space.is_active:
        raise ValidationError({"event": "Events cannot be scheduled for publication while their venue space is inactive."})
    if action == EventPublicationSchedule.Action.PUBLISH:
        _require_publishable_location(event)
    if event.is_archived or event.status in {Event.Status.CANCELLED, Event.Status.COMPLETED} or (action == EventPublicationSchedule.Action.PUBLISH and event.status == Event.Status.POSTPONED):
        raise ValidationError({"event": "Archived, cancelled, or completed events cannot be scheduled."})
    schedule, created = EventPublicationSchedule.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={"event": event, "action": action, "execute_at": parsed_execute_at},
    )
    if schedule.event_id != event.id or schedule.action != action:
        raise ValidationError({"idempotency_key": "The idempotency key belongs to another publication action."})
    if schedule.status == EventPublicationSchedule.Status.CANCELLED:
        raise ValidationError({"idempotency_key": "A cancelled publication schedule cannot be reused."})
    if not created:
        return schedule
    if action == EventPublicationSchedule.Action.PUBLISH:
        event.publication_status = Event.PublicationStatus.SCHEDULED
        event.publication_at = parsed_execute_at
        event.updated_by = actor
        event.save(update_fields=["publication_status", "publication_at", "updated_by", "updated_at"])
    _audit(action=AuditEvent.Action.EVENT_PUBLICATION_SCHEDULED, event=event, actor=actor, changes={"action": action, "execute_at": parsed_execute_at.isoformat(), "idempotency_key": idempotency_key})
    return schedule


@transaction.atomic
def cancel_publication_schedule(*, schedule, actor):
    # Keep the publication lock order consistent with lifecycle transitions,
    # scheduling and the worker: Event first, then its schedule row.
    schedule_ref = EventPublicationSchedule.objects.only("event_id").get(pk=schedule.pk)
    event = Event.objects.select_for_update().get(pk=schedule_ref.event_id)
    schedule = EventPublicationSchedule.objects.select_for_update().get(pk=schedule.pk)
    if schedule.status not in {EventPublicationSchedule.Status.PENDING, EventPublicationSchedule.Status.FAILED}:
        raise ValidationError({"status": "Only pending or failed schedules can be cancelled."})
    schedule.status = EventPublicationSchedule.Status.CANCELLED
    schedule.save(update_fields=["status", "updated_at"])
    if schedule.action == EventPublicationSchedule.Action.PUBLISH:
        if not event.publication_schedules.filter(action=EventPublicationSchedule.Action.PUBLISH, status=EventPublicationSchedule.Status.PENDING).exclude(pk=schedule.pk).exists():
            event.publication_status = Event.PublicationStatus.UNPUBLISHED
            event.publication_at = None
            event.updated_by = actor
            event.save(update_fields=["publication_status", "publication_at", "updated_by", "updated_at"])
    record_audit_event(
        action=AuditEvent.Action.EVENT_PUBLICATION_CANCELLED,
        actor_user=actor,
        entity_type="EventPublicationSchedule",
        entity_id=schedule.pk,
        metadata={"event_id": schedule.event_id},
    )
    return schedule


def _recurrence_rule(series):
    try:
        rule = json.loads(series.recurrence_rule)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationError({"recurrence_rule": "Recurrence must be valid JSON."}) from exc
    if not isinstance(rule, dict) or rule.get("frequency") not in {"WEEKLY", "MONTHLY", "ANNUALLY"}:
        raise ValidationError({"recurrence_rule": "Frequency must be WEEKLY, MONTHLY or ANNUALLY."})
    raw_interval = rule.get("interval", 1)
    if isinstance(raw_interval, bool):
        raise ValidationError({"recurrence_rule": "Interval must be between 1 and 52."})
    try:
        interval = int(raw_interval)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"recurrence_rule": "Interval must be between 1 and 52."}) from exc
    if interval < 1 or interval > 52:
        raise ValidationError({"recurrence_rule": "Interval must be between 1 and 52."})
    return rule, interval


def _advance_occurrence(value, frequency, interval):
    if frequency == "WEEKLY":
        return value + timedelta(weeks=interval)
    if frequency == "ANNUALLY":
        year = value.year + interval
        day = min(value.day, calendar.monthrange(year, value.month)[1])
        return value.replace(year=year, day=day)
    month = value.month - 1 + interval
    year = value.year + month // 12
    month = month % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def recurrence_preview(*, series, horizon=None, limit=100):
    return _recurrence_preview_values(
        timezone_name=series.timezone,
        first_start_at=series.first_start_at,
        default_duration_minutes=series.default_duration_minutes,
        recurrence_rule=series.recurrence_rule,
        generation_until=series.generation_until,
        rolling_horizon_days=series.rolling_horizon_days,
        horizon=horizon,
        limit=limit,
        excluded=series.excluded_occurrences.values_list("occurrence_key", flat=True),
    )["occurrences"]


def recurrence_preview_from_configuration(*, timezone_name, first_start_at, default_duration_minutes, frequency, interval, generation_mode, generation_until=None, rolling_horizon_days=180, limit=100):
    return _recurrence_preview_values(
        timezone_name=timezone_name,
        first_start_at=first_start_at,
        default_duration_minutes=default_duration_minutes,
        recurrence_rule=json.dumps({"frequency": frequency, "interval": interval}),
        generation_until=generation_until if generation_mode == "FINITE" else None,
        rolling_horizon_days=rolling_horizon_days,
        limit=limit,
        excluded=(),
    )


def _recurrence_preview_values(*, timezone_name, first_start_at, default_duration_minutes, recurrence_rule, generation_until, rolling_horizon_days, horizon=None, limit=100, excluded=()):
    class RecurrenceConfiguration:
        pass

    configuration = RecurrenceConfiguration()
    configuration.recurrence_rule = recurrence_rule
    rule, interval = _recurrence_rule(configuration)
    tz = ZoneInfo(timezone_name)
    current = first_start_at.astimezone(tz)
    if limit < 1:
        return {"occurrences": [], "total_count": 0}
    if isinstance(horizon, str):
        horizon = parse_datetime(horizon)
    if horizon is not None and timezone.is_naive(horizon):
        raise ValidationError({"horizon": "The preview horizon must be timezone-aware."})
    boundary = horizon or generation_until or (timezone.now() + timedelta(days=rolling_horizon_days))
    boundary = boundary.astimezone(tz)
    excluded = set(excluded)
    values = []
    total_count = 0
    while current <= boundary:
        key = current.isoformat()
        if key not in excluded:
            total_count += 1
            if len(values) < min(limit, 500):
                values.append({"occurrence_key": key, "start_at": current.isoformat(), "end_at": (current + timedelta(minutes=default_duration_minutes)).isoformat()})
        current = _advance_occurrence(current, rule["frequency"], interval)
    return {"occurrences": values, "total_count": total_count}


@transaction.atomic
def generate_series_occurrences(*, series, actor=None, limit=100):
    series = EventSeries.objects.select_for_update().get(pk=series.pk)
    recovery, _ = EventSeriesRecovery.objects.select_for_update().get_or_create(series=series, defaults={"reason_code": "INITIALIZED", "status": EventSeriesRecovery.Status.RESOLVED})
    if recovery.status == EventSeriesRecovery.Status.REQUIRED:
        raise ValidationError({"recovery": "Explicit series recovery is required before occurrence generation can resume."})
    venue, space = _lock_event_location(series)
    if venue and not venue.is_active:
        EventSeriesRecovery.objects.update_or_create(series=series, defaults={"status": EventSeriesRecovery.Status.REQUIRED, "reason_code": "VENUE_UNAVAILABLE", "source_revision": _source_revision(venue, space)})
        raise ValidationError({"venue": "Occurrences cannot be generated while the series venue is inactive."})
    if space and not space.is_active:
        EventSeriesRecovery.objects.update_or_create(series=series, defaults={"status": EventSeriesRecovery.Status.REQUIRED, "reason_code": "SPACE_UNAVAILABLE", "source_revision": _source_revision(venue, space)})
        raise ValidationError({"venue_space": "Occurrences cannot be generated while the series venue space is inactive."})
    preview = recurrence_preview(series=series, limit=limit)
    created = []
    for item in preview:
        event, was_created = Event.objects.get_or_create(
            series=series,
            series_occurrence_key=item["occurrence_key"],
            defaults={
                "name": series.title,
                "short_description": series.short_description,
                "description_html": sanitize_description_html(series.description_html),
                "start_at": parse_datetime(item["start_at"]),
                "end_at": parse_datetime(item["end_at"]),
                "timezone": series.timezone,
                "format": series.format,
                "venue": series.venue,
                "venue_space": series.venue_space,
                "location_source": series.location_source,
                "location_details": series.location_details,
                "venue_snapshot": series.venue_snapshot or (series.venue.snapshot() if series.venue_id else {}),
                "online_platform": series.online_platform,
                "online_join_url": series.online_join_url,
                "online_access_instructions": series.online_access_instructions,
                "visibility": series.visibility,
                "category": series.category,
                "created_by": actor,
                "updated_by": actor,
            },
        )
        if was_created:
            _ensure_native_registration_config(event)
            _ensure_event_attendee_discovery_config(event)
            event.tags.set(series.tags.all())
            _audit(action=AuditEvent.Action.EVENT_CREATED, event=event, actor=actor)
            created.append(event)
    return created


def _source_revision(venue, space):
    return hashlib.sha256(json.dumps({"venue": getattr(venue, "pk", None), "venue_updated": str(getattr(venue, "updated_at", "")), "space": getattr(space, "pk", None), "space_updated": str(getattr(space, "updated_at", ""))}, sort_keys=True).encode("utf-8")).hexdigest()


def _recovery_source_revision(series, venue, space):
    return hashlib.sha256(json.dumps({
        "source": _source_revision(venue, space), "series_updated": str(series.updated_at),
        "recurrence_rule": series.recurrence_rule, "first_start_at": str(series.first_start_at),
        "generation_until": str(series.generation_until), "generation_mode": series.generation_mode,
        "rolling_horizon_days": series.rolling_horizon_days, "location_source": series.location_source,
        "location_details": series.location_details, "venue_snapshot": series.venue_snapshot,
    }, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _recovery_occurrence_preview(series, limit=100):
    candidates = recurrence_preview(series=series, limit=limit)
    existing = set(Event.objects.filter(series=series, series_occurrence_key__in=[item["occurrence_key"] for item in candidates]).values_list("series_occurrence_key", flat=True))
    return [item for item in candidates if item["occurrence_key"] not in existing and parse_datetime(item["start_at"]) > timezone.now()]


@transaction.atomic
def series_recovery_preview(*, series, actor, request=None, limit=100):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_SERIES_MANAGE, request=request):
        raise PermissionDenied("Series management capability is required.")
    locked = EventSeries.objects.select_for_update().select_related("venue", "venue_space").get(pk=series.pk)
    venue, space = _lock_event_location(locked)
    if (venue and not venue.is_active) or (space and not space.is_active):
        raise ValidationError({"recovery": "The current Venue and Space must be active before recovery."})
    recovery, _ = EventSeriesRecovery.objects.select_for_update().get_or_create(series=locked, defaults={"reason_code": "INITIALIZED", "status": EventSeriesRecovery.Status.REQUIRED})
    revision = _recovery_source_revision(locked, venue, space)
    recovery.last_preview_revision = revision
    recovery.save(update_fields=["last_preview_revision", "updated_at"])
    return {"series_id": locked.pk, "recovery_status": recovery.status, "source_revision": revision, "occurrences": _recovery_occurrence_preview(locked, limit=limit)}


@transaction.atomic
def series_recovery_apply(*, series, actor, reason, confirm, expected_revision, request=None, limit=100):
    if not reason or confirm is not True:
        raise ValidationError({"reason": "A reason and explicit confirmation are required."})
    preview = series_recovery_preview(series=series, actor=actor, request=request, limit=limit)
    if expected_revision != preview["source_revision"]:
        raise ValidationError({"revision": "The series source changed since recovery preview."})
    locked = EventSeries.objects.select_for_update().get(pk=series.pk)
    recovery = EventSeriesRecovery.objects.select_for_update().get(series=locked)
    created = []
    for item in preview["occurrences"]:
        event, was_created = Event.objects.get_or_create(series=locked, series_occurrence_key=item["occurrence_key"], defaults={
            "name": locked.title, "short_description": locked.short_description, "description_html": sanitize_description_html(locked.description_html),
            "start_at": parse_datetime(item["start_at"]), "end_at": parse_datetime(item["end_at"]), "timezone": locked.timezone,
            "format": locked.format, "venue": locked.venue, "venue_space": locked.venue_space, "location_source": locked.location_source,
            "location_details": locked.location_details, "venue_snapshot": locked.venue_snapshot, "online_platform": locked.online_platform,
            "online_join_url": locked.online_join_url, "online_access_instructions": locked.online_access_instructions, "visibility": locked.visibility,
            "category": locked.category, "created_by": actor, "updated_by": actor,
        })
        if was_created:
            _ensure_native_registration_config(event)
            _ensure_event_attendee_discovery_config(event)
            event.tags.set(locked.tags.all())
            created.append(event)
    recovery.status = EventSeriesRecovery.Status.RESOLVED
    recovery.reason_code = "EXPLICIT_RECOVERY_APPLIED"
    recovery.resolved_at = timezone.now()
    recovery.resolved_by = actor
    recovery.save(update_fields=["status", "reason_code", "resolved_at", "resolved_by", "updated_at"])
    record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor, entity_type="EventSeries", entity_id=locked.pk, metadata={"operation": "SERIES_RECOVERY_APPLIED", "reason_provided": True, "created_count": len(created)})
    return created


@transaction.atomic
def process_due_publication_schedules(*, now=None, limit=50):
    now = now or timezone.now()
    stale_before = now - timedelta(minutes=15)
    EventPublicationSchedule.objects.filter(status=EventPublicationSchedule.Status.PROCESSING, updated_at__lt=stale_before).update(status=EventPublicationSchedule.Status.PENDING)
    schedule_ids = list(EventPublicationSchedule.objects.filter(status=EventPublicationSchedule.Status.PENDING, execute_at__lte=now).order_by("execute_at", "id").values_list("pk", flat=True)[:limit])
    processed = []
    for schedule_id in schedule_ids:
        event_id = EventPublicationSchedule.objects.filter(pk=schedule_id).values_list("event_id", flat=True).first()
        if not event_id:
            continue
        locked_event = Event.objects.select_for_update().get(pk=event_id)
        schedule = EventPublicationSchedule.objects.select_for_update().get(pk=schedule_id)
        if schedule.status != EventPublicationSchedule.Status.PENDING or schedule.execute_at > now:
            continue
        schedule.status = EventPublicationSchedule.Status.PROCESSING
        schedule.attempts += 1
        schedule.save(update_fields=["status", "attempts", "updated_at"])
        try:
            transition = "publish" if schedule.action == EventPublicationSchedule.Action.PUBLISH else "unpublish"
            transition_event(event=locked_event, actor=None, transition=transition)
            schedule.status = EventPublicationSchedule.Status.COMPLETED
            schedule.processed_at = now
            schedule.last_error_code = ""
        except Exception as exc:
            location_failure = isinstance(exc, ValidationError) and any(key in getattr(exc, "message_dict", {}) for key in ("location", "location_source", "venue", "venue_space", "postcode"))
            schedule.status = EventPublicationSchedule.Status.FAILED if location_failure or schedule.attempts >= 3 else EventPublicationSchedule.Status.PENDING
            schedule.last_error_code = ("LOCATION_VALIDATION_FAILED" if location_failure else type(exc).__name__)[:80]
        schedule.save(update_fields=["status", "processed_at", "last_error_code", "updated_at"])
        processed.append(schedule)
    return processed


def event_deletion_eligibility(event):
    """Return the authoritative non-administrative deletion eligibility."""
    if event._state.adding or not event.pk:
        return {"eligible": False, "reason": "Only saved events can be deleted."}
    if event.first_published_at or event.publication_status != Event.PublicationStatus.UNPUBLISHED:
        return {"eligible": False, "reason": "Only never-published events can be deleted."}
    if event.status != Event.Status.SCHEDULED or event.is_archived:
        return {"eligible": False, "reason": "Only active draft events can be deleted."}
    if event.participations.exists() or event.external_references.exists():
        return {"eligible": False, "reason": "Operational history or pending publication prevents deletion."}
    if event.sponsorship_arrangements.exists():
        return {"eligible": False, "reason": "A sponsorship arrangement protects this Event from deletion."}
    if LegalHold.objects.filter(status=LegalHold.Status.ACTIVE, scope=LegalHold.Scope.EVENT, audit_event__entity_type="Event", audit_event__entity_id=str(event.pk)).exists():
        return {"eligible": False, "reason": "An active legal hold prevents deletion."}
    if event.publication_schedules.filter(status=EventPublicationSchedule.Status.PROCESSING).exists():
        return {"eligible": False, "reason": "A publication schedule is currently processing and prevents deletion."}
    if event.publication_schedules.filter(status=EventPublicationSchedule.Status.PENDING).exists():
        return {"eligible": False, "reason": "Operational history or pending publication prevents deletion."}
    return {"eligible": True, "reason": None}


@transaction.atomic
def delete_event(*, event, actor, confirmation_text, administrative_override=False, reason="", expected_agenda_revision=None, expected_agenda_publication_status=None, expected_agenda_item_count=None):
    if confirmation_text != "DELETE EVENT":
        raise ValidationError({"confirmation_text": "Explicit confirmation is required."})
    if administrative_override:
        _require_active_superuser(actor)
    if administrative_override and not reason.strip():
        raise ValidationError({"reason": "An administrative reason is required for an override."})
    if administrative_override and len(reason.strip()) > 4000:
        raise ValidationError({"reason": "The administrative reason must be 4,000 characters or fewer."})
    event = Event.objects.select_for_update().get(pk=event.pk)
    agenda = EventAgenda.objects.select_for_update().filter(event_id=event.pk).first()
    if expected_agenda_revision is not None or expected_agenda_publication_status is not None or expected_agenda_item_count is not None:
        if agenda is None:
            if any(value is not None for value in (expected_agenda_revision, expected_agenda_publication_status, expected_agenda_item_count)):
                raise ValidationError({"agenda": "The reviewed agenda state is stale; refresh and retry."})
        else:
            actual_count = agenda.items.count()
            if (
                expected_agenda_revision != agenda.revision
                or expected_agenda_publication_status != agenda.publication_status
                or expected_agenda_item_count != actual_count
            ):
                raise ValidationError({"agenda": "The reviewed agenda state is stale; refresh and retry."})
    eligibility = event_deletion_eligibility(event)
    if not eligibility["eligible"] and (not administrative_override or "sponsorship arrangement" in eligibility["reason"]):
        raise ValidationError({"event": eligibility["reason"]})
    processing_schedules = event.publication_schedules.filter(status=EventPublicationSchedule.Status.PROCESSING)
    if processing_schedules.exists() and not administrative_override:
        raise ValidationError({"event": "A publication schedule is currently processing and prevents deletion."})
    pending_schedules = event.publication_schedules.filter(status=EventPublicationSchedule.Status.PENDING)
    had_pending_schedules = pending_schedules.exists()
    if had_pending_schedules and not administrative_override:
        raise ValidationError({"event": "Operational history or pending publication prevents deletion."})
    if had_pending_schedules:
        for schedule in pending_schedules.select_for_update():
            schedule.status = EventPublicationSchedule.Status.CANCELLED
            schedule.save(update_fields=["status", "updated_at"])
            record_audit_event(
                action=AuditEvent.Action.EVENT_PUBLICATION_CANCELLED,
                actor_user=actor,
                entity_type="EventPublicationSchedule",
                entity_id=schedule.pk,
                metadata={"event_id": event.pk, "administrative_override": True, "override_reason": reason.strip()},
            )
    storage_keys = list(event.media.exclude(storage_object_key="").values_list("storage_object_key", flat=True))
    evidence = EventDeletionEvidence.objects.create(
        event_public_id=event.public_id,
        event_name=event.name,
        actor=actor,
        confirmation_text=confirmation_text,
        eligibility={
            "never_published": not bool(event.first_published_at),
            "publication_status": event.publication_status,
            "status": event.status,
            "is_archived": event.is_archived,
            "participation_count": event.participations.count(),
            "external_reference_count": event.external_references.count(),
            "schedule_statuses": list(event.publication_schedules.values_list("status", flat=True)),
            "no_participation": not event.participations.exists(),
            "no_pending_schedule": not had_pending_schedules,
            "pending_schedules_cleared_by_override": bool(administrative_override and had_pending_schedules),
        },
    )
    metadata = {"evidence_id": evidence.pk, "event_name": evidence.event_name}
    if administrative_override:
        metadata.update({"administrative_override": True, "override_reason": reason.strip()})
    record_audit_event(action=AuditEvent.Action.EVENT_DELETED, actor_user=actor, entity_type="EventDeletion", entity_id=str(evidence.event_public_id), metadata=metadata)
    cleanup_event_agenda_locked(event=event, actor=actor)
    event.delete()
    for storage_key in storage_keys:
        transaction.on_commit(lambda key=storage_key: default_storage.delete(key))
    return evidence


def validate_external_video(*, provider, video_id):
    provider = (provider or "").upper()
    if provider not in {"YOUTUBE", "VIMEO"} or not re.match(r"^[A-Za-z0-9_-]{3,128}$", video_id or ""):
        raise ValidationError({"external_video_id": "Use a valid YouTube or Vimeo video reference."})
    return provider, video_id


def validate_media_upload(*, uploaded_file, media_kind):
    allowed = {"image/jpeg", "image/png", "image/webp", "video/mp4", "application/pdf"}
    verified_mime = _verified_media_mime(uploaded_file)
    if verified_mime not in allowed:
        raise ValidationError({"file": "Unsupported media type."})
    if media_kind == EventMedia.Kind.IMAGE and not verified_mime.startswith("image/"):
        raise ValidationError({"media_kind": "Image media requires an image upload."})
    if media_kind == EventMedia.Kind.VIDEO and verified_mime != "video/mp4":
        raise ValidationError({"media_kind": "Video media requires an MP4 upload."})
    if media_kind == EventMedia.Kind.DOCUMENT and verified_mime != PDF_MIME:
        raise ValidationError({"media_kind": "Resource media requires a PDF upload."})
    if media_kind == EventMedia.Kind.DOCUMENT:
        return verified_mime
    limit = 10 * 1024 * 1024 if verified_mime.startswith("image/") else 100 * 1024 * 1024
    if uploaded_file.size > limit:
        raise ValidationError({"file": "The uploaded file exceeds the configured size limit."})
    return verified_mime


def _verified_media_mime(uploaded_file):
    """Derive the accepted media type from file framing, not multipart metadata."""
    try:
        original_position = uploaded_file.tell()
        uploaded_file.seek(0)
        header = uploaded_file.read(32)
    except (AttributeError, OSError) as exc:
        raise ValidationError({"file": "The uploaded media could not be read safely."}) from exc
    try:
        if header.startswith(b"%PDF-"):
            validate_pdf_upload(uploaded_file, max_bytes=PDF_MAX_BYTES, label="resource PDF")
            return PDF_MIME
        if header.startswith(b"\xff\xd8\xff"):
            _verify_image_structure(uploaded_file, "image/jpeg")
            return "image/jpeg"
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            _verify_image_structure(uploaded_file, "image/png")
            return "image/png"
        if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
            _verify_image_structure(uploaded_file, "image/webp")
            return "image/webp"
        if len(header) >= 16 and header[4:8] == b"ftyp":
            return "video/mp4"
        return ""
    finally:
        try:
            uploaded_file.seek(original_position)
        except (AttributeError, OSError):
            pass


def _verify_image_structure(uploaded_file, expected_mime):
    """Parse images before storage and enforce safe dimensions and pixel counts."""
    try:
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(uploaded_file)
            image.verify()
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(uploaded_file)
            image.load()
            actual_format = image.format
            width, height = image.size
        format_mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}.get(actual_format)
        if format_mime != expected_mime or width <= 0 or height <= 0 or width > 8000 or height > 8000 or width * height > 40_000_000:
            raise ValueError("image constraints exceeded")
    except Exception as exc:
        raise ValidationError({"file": "The uploaded image is malformed or exceeds the safe image limits."}) from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError):
            pass


def _media_audit_snapshot(media):
    """Return a durable, deliberately small media identity for operational history."""
    return {
        "purpose": media.purpose,
        "media_kind": media.media_kind,
        "source_type": media.source_type,
        "title": media.title[:255],
        "filename": media.original_filename.replace("\\", "/").rsplit("/", 1)[-1][:255],
        "external_provider": media.external_provider,
        "access_mode": media.access_mode,
        "display_order": media.display_order,
    }


def _media_owner_audit_snapshot(*, event=None, series=None):
    owner = event or series
    return {
        "owner_type": "event" if event else "series",
        "owner_id": owner.pk,
        "owner_name": (event.name if event else series.title)[:255],
    }


def _record_media_audit(*, media, actor, operation, changes=None, previous_media=None):
    owner = _media_owner_audit_snapshot(event=media.event if media.event_id else None, series=media.series if media.series_id else None)
    metadata = {
        "operation": operation,
        **owner,
        "media": _media_audit_snapshot(media),
    }
    if previous_media is not None:
        metadata["previous_media"] = _media_audit_snapshot(previous_media)
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventMedia",
        entity_id=media.pk,
        changes=changes or {},
        metadata=metadata,
    )


def _require_media_revision(media, expected_revision):
    try:
        expected = int(expected_revision)
    except (TypeError, ValueError):
        raise ValidationError({"expected_revision": "A valid current media revision is required."})
    if expected != media.revision:
        raise ValidationError({"expected_revision": "The media item has changed. Refresh it and try again."})


@transaction.atomic
def create_media(*, actor, uploaded_file=None, event=None, series=None, purpose, media_kind, title="", caption="", alt_text="", access_mode=EventMedia.AccessMode.STAFF_ONLY, provider="", video_id=""):
    if bool(event) == bool(series):
        raise ValidationError({"owner": "Media must belong to exactly one event or series."})
    owner_media = event.media if event else series.media
    owner_model = Event if event else EventSeries
    owner_id = event.pk if event else series.pk
    owner_model.objects.select_for_update().get(pk=owner_id)
    if purpose == EventMedia.Purpose.GALLERY and owner_media.filter(purpose=purpose, is_active=True).count() >= 50:
        raise ValidationError({"purpose": "The gallery limit is 50 active items."})
    previous_cover = None
    if purpose == EventMedia.Purpose.COVER:
        previous_cover = owner_media.select_for_update().filter(purpose=purpose, is_active=True).first()
    if uploaded_file:
        verified_mime = validate_media_upload(uploaded_file=uploaded_file, media_kind=media_kind)
        filename = PurePosixPath((uploaded_file.name or "upload").replace("\\", "/")).name or "upload"
        try:
            original_position = uploaded_file.tell()
        except (AttributeError, OSError):
            original_position = 0
        try:
            uploaded_file.seek(0)
            key, marker_key = save_new_object(
                f"events/{event.public_id if event else series.public_id}/{uuid.uuid4().hex}-{filename}",
                uploaded_file,
                operation="EVENT_MEDIA_UPLOAD",
            )
        finally:
            try:
                uploaded_file.seek(original_position)
            except (AttributeError, OSError):
                pass
        source_type = EventMedia.SourceType.UPLOAD
        external_provider = external_video_id = ""
        mime_type = verified_mime
    else:
        external_provider, external_video_id = validate_external_video(provider=provider, video_id=video_id)
        key = ""
        source_type = EventMedia.SourceType.EXTERNAL
        mime_type = ""
    if previous_cover is not None:
        previous_cover.is_active = False
        previous_cover.revision += 1
        previous_cover.save(update_fields=["is_active", "revision", "updated_at"])
        if event and event.promotional_cover_media_id == previous_cover.pk:
            event.promotional_cover_media = None
            event.public_promotion_enabled = False
            event.save(update_fields=["promotional_cover_media", "public_promotion_enabled", "updated_at"])
    last_order = owner_media.filter(purpose=purpose, is_active=True).order_by("-display_order", "-id").values_list("display_order", flat=True).first()
    media = EventMedia(event=event, series=series, purpose=purpose, media_kind=media_kind, source_type=source_type, storage_object_key=key, external_provider=external_provider, external_video_id=external_video_id, original_filename=getattr(uploaded_file, "name", ""), mime_type=mime_type, file_size=getattr(uploaded_file, "size", None), title=title, caption=caption, alt_text=alt_text, access_mode=access_mode, uploaded_by=actor, display_order=(last_order + 1 if last_order is not None else 0))
    try:
        media.full_clean()
        media.save()
        _record_media_audit(
            media=media,
            actor=actor,
            operation="cover_replaced" if previous_cover is not None else "added",
            changes=(
                {"cover": {"from": _media_audit_snapshot(previous_cover), "to": _media_audit_snapshot(media)}}
                if previous_cover is not None else {}
            ),
            previous_media=previous_cover,
        )
    except Exception:
        if key:
            cleanup_new_object(key, marker_key, operation="EVENT_MEDIA_UPLOAD_COMPENSATION")
        raise
    return media


@transaction.atomic
def update_media(*, media, actor, expected_revision, **values):
    requested_order = values.pop("display_order", None)
    owner_model = Event if media.event_id else EventSeries
    owner_id = media.event_id or media.series_id
    owner_model.objects.select_for_update().get(pk=owner_id)
    media = EventMedia.objects.select_for_update().get(pk=media.pk)
    _require_media_revision(media, expected_revision)
    previous_cover = None
    if values.get("is_active") is True and not media.is_active and media.source_type == EventMedia.SourceType.UPLOAD and not default_storage.exists(media.storage_object_key):
        raise ValidationError({"is_active": "Removed uploaded media is no longer available for restoration."})
    if values.get("is_active") is True and media.purpose == EventMedia.Purpose.COVER:
        owner_media = media.event.media if media.event_id else media.series.media
        previous_cover = owner_media.select_for_update().filter(purpose=EventMedia.Purpose.COVER, is_active=True).exclude(pk=media.pk).first()
        if previous_cover is not None:
            previous_cover.is_active = False
            previous_cover.revision += 1
            previous_cover.save(update_fields=["is_active", "revision", "updated_at"])
    previous_values = {field: getattr(media, field) for field in ("title", "caption", "alt_text", "access_mode", "is_active")}
    for field in ("title", "caption", "alt_text", "access_mode", "is_active"):
        if field in values:
            setattr(media, field, values[field])
    changes = {}
    for field in ("title", "caption", "access_mode", "is_active"):
        if field in values and previous_values[field] != getattr(media, field):
            audit_field = "access_mode" if field == "access_mode" else field
            changes[audit_field] = {"from": previous_values[field], "to": getattr(media, field)}
    if "alt_text" in values and previous_values["alt_text"] != media.alt_text:
        # Record that this field changed without copying potentially personal
        # descriptive text into the operational activity projection.
        changes["alternative_text"] = {"updated": True}
    if previous_cover is not None:
        changes["cover"] = {"from": _media_audit_snapshot(previous_cover), "to": _media_audit_snapshot(media)}
        if media.event_id:
            event = media.event
            if event.promotional_cover_media_id == previous_cover.pk:
                event.promotional_cover_media = None
                event.public_promotion_enabled = False
                event.save(update_fields=["promotional_cover_media", "public_promotion_enabled", "updated_at"])
    if media.event_id and media.event.promotional_cover_media_id == media.pk and (
        ("is_active" in values and not values["is_active"])
        or ("access_mode" in values and values["access_mode"] not in {EventMedia.AccessMode.PUBLIC, EventMedia.AccessMode.MEMBERS_ONLY})
    ):
        event = media.event
        event.promotional_cover_media = None
        event.public_promotion_enabled = False
        event.save(update_fields=["promotional_cover_media", "public_promotion_enabled", "updated_at"])
    if changes:
        media.full_clean()
        media.revision += 1
        media.save()
    if requested_order is not None:
        media, order_delta = _reorder_media(media=media, display_order=requested_order)
        if order_delta:
            changes["display_order"] = order_delta
    if changes:
        operation = "reordered" if set(changes) == {"display_order"} else "access_level_changed" if set(changes) == {"access_mode"} else "details_updated"
        if previous_cover is not None:
            operation = "cover_replaced"
        elif changes.get("is_active") == {"from": False, "to": True}:
            operation = "restored"
        elif changes.get("is_active") == {"from": True, "to": False}:
            operation = "removed"
        # Keep deltas limited to explicitly supported display fields.
        _record_media_audit(media=media, actor=actor, operation=operation, changes=changes, previous_media=previous_cover)
        if operation == "removed" and media.storage_object_key and not EventMedia.objects.filter(storage_object_key=media.storage_object_key, is_active=True).exclude(pk=media.pk).exists():
            default_storage.delete(media.storage_object_key)
    if requested_order is not None:
        return media
    return media


@transaction.atomic
def reorder_media(*, media, display_order, actor):
    """Move active media to a zero-based position within its owner and purpose.

    Locking the owning record serializes concurrent reorder operations even
    when legacy rows have duplicate display_order values.
    """
    media, delta = _reorder_media(media=media, display_order=display_order)
    if delta:
        _record_media_audit(media=media, actor=actor, operation="reordered", changes={"display_order": delta})
    return media


def _reorder_media(*, media, display_order):
    if not media.is_active:
        raise ValidationError({"display_order": "Only active media can be reordered."})

    owner_field = "event_id" if media.event_id else "series_id"
    owner_id = media.event_id or media.series_id
    owner_model = Event if media.event_id else EventSeries
    owner_model.objects.select_for_update().get(pk=owner_id)
    siblings = list(
        EventMedia.objects.select_for_update()
        .filter(**{owner_field: owner_id}, purpose=media.purpose, is_active=True)
        .order_by("display_order", "id")
    )
    current_index = next((index for index, sibling in enumerate(siblings) if sibling.pk == media.pk), None)
    if current_index is None:
        raise ValidationError({"display_order": "Media is no longer available for reordering."})
    if display_order >= len(siblings):
        raise ValidationError({"display_order": "The requested media position is outside this collection."})
    if display_order == current_index:
        return media, None

    original_position = current_index

    moved = siblings.pop(current_index)
    siblings.insert(display_order, moved)
    for position, sibling in enumerate(siblings):
        previous_position = sibling.display_order
        if previous_position == position:
            continue
        sibling.display_order = position
        sibling.revision += 1
        sibling.save(update_fields=["display_order", "revision", "updated_at"])
    return moved, {"from": original_position, "to": moved.display_order}


@transaction.atomic
def remove_media(*, media, actor, expected_revision):
    owner_model = Event if media.event_id else EventSeries
    owner_id = media.event_id or media.series_id
    owner_model.objects.select_for_update().get(pk=owner_id)
    media = EventMedia.objects.select_for_update().get(pk=media.pk)
    _require_media_revision(media, expected_revision)
    if not media.is_active:
        return media
    storage_key = media.storage_object_key
    media.is_active = False
    media.revision += 1
    media.save(update_fields=["is_active", "revision", "updated_at"])
    if media.event_id and media.event.promotional_cover_media_id == media.pk:
        event = media.event
        event.promotional_cover_media = None
        event.public_promotion_enabled = False
        event.save(update_fields=["promotional_cover_media", "public_promotion_enabled", "updated_at"])
    _record_media_audit(media=media, actor=actor, operation="removed", changes={"is_active": {"from": True, "to": False}})
    if storage_key and not EventMedia.objects.filter(storage_object_key=storage_key, is_active=True).exclude(pk=media.pk).exists():
        transaction.on_commit(lambda key=storage_key: default_storage.delete(key))
    return media


@transaction.atomic
def get_or_create_event_from_reference(*, provider, external_event_id, event_defaults, import_record=None):
    """Reuse a provider event identity without putting provider data on Event."""
    reference = ExternalEventReference.objects.select_for_update().filter(
        provider=provider,
        reference_type=ExternalEventReference.ReferenceType.EVENT,
        external_id=external_event_id,
    ).first()
    if reference is not None:
        return reference.event, False

    try:
        with transaction.atomic():
            event = Event.objects.create(**event_defaults)
            _ensure_event_attendee_discovery_config(event)
            ExternalEventReference.objects.create(
                provider=provider,
                reference_type=ExternalEventReference.ReferenceType.EVENT,
                external_id=external_event_id,
                event=event,
                import_record=import_record,
            )
            return event, True
    except IntegrityError:
        reference = ExternalEventReference.objects.select_for_update().get(
            provider=provider,
            reference_type=ExternalEventReference.ReferenceType.EVENT,
            external_id=external_event_id,
        )
        return reference.event, False


@transaction.atomic
def get_or_create_event_participation(*, event, person, participation_defaults=None):
    """Return the single authoritative participation for a Person and Event."""
    try:
        with transaction.atomic():
            return EventParticipation.objects.get_or_create(
                event=event,
                person=person,
                defaults=participation_defaults or {},
            )
    except IntegrityError:
        # A concurrent provider import may have created the same Person/Event
        # participation after the initial lookup. Reuse that authoritative row.
        return (
            EventParticipation.objects.select_for_update().get(event=event, person=person),
            False,
        )


@transaction.atomic
def attach_participation_reference(*, provider, external_participation_id, event, participation, import_record=None):
    """Attach idempotent external registration/order provenance to a participation."""
    reference, created = ExternalEventReference.objects.select_for_update().get_or_create(
        provider=provider,
        reference_type=ExternalEventReference.ReferenceType.PARTICIPATION,
        external_id=external_participation_id,
        defaults={
            "event": event,
            "participation": participation,
            "import_record": import_record,
        },
    )
    if reference.event_id != event.id or reference.participation_id != participation.id:
        raise ValueError("External participation reference is already attached to a different authoritative record.")
    return reference, created
