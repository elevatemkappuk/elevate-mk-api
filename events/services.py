import re
import calendar
import hashlib
import json
from datetime import timedelta
from html import escape
from pathlib import PurePosixPath
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Event, EventDeletionEvidence, EventMedia, EventParticipation, EventPublicationSchedule, EventSeries, EventSeriesExcludedOccurrence, ExternalEventReference


ALLOWED_RICH_TEXT_TAGS = {"p", "br", "strong", "em", "ul", "ol", "li", "a", "h2", "h3", "blockquote"}


def sanitize_description_html(value):
    """Apply a deliberately small, attribute-safe HTML allowlist.

    Rich text is presentation content only; links are restricted to http(s)
    and mailto schemes and all event-handler/style attributes are discarded.
    """
    if not value:
        return ""
    value = re.sub(r"<\s*(script|style|iframe|object|embed)[^>]*>.*?<\s*/\s*\1\s*>", "", value, flags=re.I | re.S)

    def clean_tag(match):
        closing, tag, attrs = match.groups()
        tag = tag.lower()
        if tag not in ALLOWED_RICH_TEXT_TAGS:
            return ""
        if closing:
            return f"</{tag}>"
        if tag == "br":
            return "<br>"
        if tag != "a":
            return f"<{tag}>"
        href = re.search(r"href\s*=\s*(['\"])(.*?)\1", attrs, flags=re.I | re.S)
        if not href or not re.match(r"^(https?://|mailto:)", href.group(2), flags=re.I):
            return "<a>"
        return f'<a href="{escape(href.group(2), quote=True)}" rel="noopener noreferrer">'

    return re.sub(r"<\s*(/?)\s*([a-z0-9]+)([^>]*)>", clean_tag, value, flags=re.I)


def _audit(*, action, event, actor, changes=None):
    record_audit_event(
        action=action,
        actor_user=actor,
        entity_type="Event",
        entity_id=event.pk,
        changes=changes or {},
    )


@transaction.atomic
def create_event(*, actor, **values):
    tags = values.pop("tags", None)
    values["description_html"] = sanitize_description_html(values.get("description_html", ""))
    values.setdefault("created_by", actor)
    values.setdefault("updated_by", actor)
    if not values.get("slug"):
        values["slug"] = slugify(values["name"])
    event = Event.objects.create(**values)
    if tags is not None:
        event.tags.set(tags)
    _audit(action=AuditEvent.Action.EVENT_CREATED, event=event, actor=actor)
    return event


@transaction.atomic
def update_event(*, event, actor, **values):
    tags = values.pop("tags", None)
    if "description_html" in values:
        values["description_html"] = sanitize_description_html(values["description_html"])
    values["updated_by"] = actor
    changed = {}
    for key, value in values.items():
        if key == "updated_by":
            continue
        if hasattr(event, key) and getattr(event, key) != value:
            changed[key] = {"from": getattr(event, key), "to": value}
            setattr(event, key, value)
    event.full_clean()
    event.save()
    if tags is not None:
        event.tags.set(tags)
    _audit(action=AuditEvent.Action.EVENT_UPDATED, event=event, actor=actor, changes=changed)
    return event


@transaction.atomic
def transition_event(*, event, actor, transition, reason=""):
    if transition == "publish":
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
    _audit(action=action, event=event, actor=actor, changes={"transition": transition})
    return event


@transaction.atomic
def schedule_publication(*, event, actor, action, execute_at, idempotency_key):
    if action not in EventPublicationSchedule.Action.values:
        raise ValidationError({"action": "Unsupported publication action."})
    if not idempotency_key or not parse_datetime(str(execute_at)):
        raise ValidationError({"execute_at": "A valid ISO datetime and idempotency key are required."})
    schedule, _ = EventPublicationSchedule.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={"event": event, "action": action, "execute_at": execute_at},
    )
    if schedule.event_id != event.id or schedule.action != action:
        raise ValidationError({"idempotency_key": "The idempotency key belongs to another publication action."})
    return schedule


def _recurrence_rule(series):
    try:
        rule = json.loads(series.recurrence_rule)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationError({"recurrence_rule": "Recurrence must be valid JSON."}) from exc
    if rule.get("frequency") not in {"WEEKLY", "MONTHLY", "ANNUALLY"}:
        raise ValidationError({"recurrence_rule": "Frequency must be WEEKLY, MONTHLY or ANNUALLY."})
    interval = int(rule.get("interval", 1))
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
    rule, interval = _recurrence_rule(series)
    tz = ZoneInfo(series.timezone)
    current = series.first_start_at.astimezone(tz)
    boundary = series.generation_until or (timezone.now() + timedelta(days=series.rolling_horizon_days))
    boundary = boundary.astimezone(tz)
    values = []
    while current <= boundary and len(values) < min(limit, 500):
        key = current.isoformat()
        if not series.excluded_occurrences.filter(occurrence_key=key).exists():
            values.append({"occurrence_key": key, "start_at": current.isoformat(), "end_at": (current + timedelta(minutes=series.default_duration_minutes)).isoformat()})
        current = _advance_occurrence(current, rule["frequency"], interval)
    return values


@transaction.atomic
def generate_series_occurrences(*, series, actor=None, limit=100):
    preview = recurrence_preview(series=series, limit=limit)
    created = []
    for item in preview:
        event, was_created = Event.objects.get_or_create(
            series=series,
            series_occurrence_key=item["occurrence_key"],
            defaults={
                "name": series.title,
                "short_description": series.short_description,
                "description_html": series.description_html,
                "start_at": item["start_at"],
                "end_at": item["end_at"],
                "timezone": series.timezone,
                "format": series.format,
                "venue": series.venue,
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
            event.tags.set(series.tags.all())
            created.append(event)
    return created


@transaction.atomic
def process_due_publication_schedules(*, now=None, limit=50):
    now = now or timezone.now()
    schedules = list(EventPublicationSchedule.objects.select_for_update().filter(status=EventPublicationSchedule.Status.PENDING, execute_at__lte=now).order_by("execute_at", "id")[:limit])
    processed = []
    for schedule in schedules:
        schedule.status = EventPublicationSchedule.Status.PROCESSING
        schedule.attempts += 1
        schedule.save(update_fields=["status", "attempts", "updated_at"])
        try:
            transition = "publish" if schedule.action == EventPublicationSchedule.Action.PUBLISH else "unpublish"
            transition_event(event=schedule.event, actor=None, transition=transition)
            schedule.status = EventPublicationSchedule.Status.COMPLETED
            schedule.processed_at = now
            schedule.last_error_code = ""
        except Exception as exc:
            schedule.status = EventPublicationSchedule.Status.FAILED if schedule.attempts >= 3 else EventPublicationSchedule.Status.PENDING
            schedule.last_error_code = type(exc).__name__[:80]
        schedule.save(update_fields=["status", "processed_at", "last_error_code", "updated_at"])
        processed.append(schedule)
    return processed


@transaction.atomic
def delete_event(*, event, actor, confirmation_text):
    if confirmation_text != "DELETE EVENT":
        raise ValidationError({"confirmation_text": "Explicit confirmation is required."})
    if event.first_published_at or event.publication_status != Event.PublicationStatus.UNPUBLISHED:
        raise ValidationError({"event": "Only never-published events can be deleted."})
    if event.status != Event.Status.SCHEDULED or event.is_archived:
        raise ValidationError({"event": "Only active draft events can be deleted."})
    if event.participations.exists() or event.publication_schedules.filter(status__in=[EventPublicationSchedule.Status.PENDING, EventPublicationSchedule.Status.PROCESSING]).exists():
        raise ValidationError({"event": "Operational history or pending publication prevents deletion."})
    evidence = EventDeletionEvidence.objects.create(event_public_id=event.public_id, event_name=event.name, actor=actor, confirmation_text=confirmation_text, eligibility={"never_published": True, "no_participation": True, "no_pending_schedule": True})
    record_audit_event(action=AuditEvent.Action.EVENT_DELETED, actor_user=actor, entity_type="EventDeletion", entity_id=str(evidence.event_public_id), metadata={"evidence_id": evidence.pk, "event_name": evidence.event_name})
    for media in event.media.filter(storage_object_key__gt=""):
        default_storage.delete(media.storage_object_key)
    event.delete()
    return evidence


def validate_external_video(*, provider, video_id):
    provider = (provider or "").upper()
    if provider not in {"YOUTUBE", "VIMEO"} or not re.match(r"^[A-Za-z0-9_-]{3,128}$", video_id or ""):
        raise ValidationError({"external_video_id": "Use a valid YouTube or Vimeo video reference."})
    return provider, video_id


@transaction.atomic
def create_media(*, actor, uploaded_file=None, event=None, series=None, purpose, media_kind, title="", caption="", alt_text="", access_mode=EventMedia.AccessMode.STAFF_ONLY, provider="", video_id=""):
    if bool(event) == bool(series):
        raise ValidationError({"owner": "Media must belong to exactly one event or series."})
    owner_media = event.media if event else series.media
    if purpose == EventMedia.Purpose.GALLERY and owner_media.filter(purpose=purpose, is_active=True).count() >= 50:
        raise ValidationError({"purpose": "The gallery limit is 50 active items."})
    if purpose == EventMedia.Purpose.COVER:
        owner_media.filter(purpose=purpose, is_active=True).update(is_active=False)
    if uploaded_file:
        allowed = {"image/jpeg", "image/png", "image/webp", "video/mp4", "application/pdf"}
        if uploaded_file.content_type not in allowed:
            raise ValidationError({"file": "Unsupported media type."})
        if media_kind == EventMedia.Kind.IMAGE and not uploaded_file.content_type.startswith("image/"):
            raise ValidationError({"media_kind": "Image media requires an image upload."})
        if media_kind == EventMedia.Kind.VIDEO and uploaded_file.content_type != "video/mp4":
            raise ValidationError({"media_kind": "Video media requires an MP4 upload."})
        if media_kind == EventMedia.Kind.DOCUMENT and uploaded_file.content_type != "application/pdf":
            raise ValidationError({"media_kind": "Resource media requires a PDF upload."})
        limit = 10 * 1024 * 1024 if uploaded_file.content_type.startswith("image/") else 100 * 1024 * 1024
        if uploaded_file.size > limit:
            raise ValidationError({"file": "The uploaded file exceeds the configured size limit."})
        key = default_storage.save(f"events/{event.public_id if event else series.public_id}/{hashlib.sha256(uploaded_file.name.encode()).hexdigest()[:16]}-{PurePosixPath(uploaded_file.name).name}", uploaded_file)
        source_type = EventMedia.SourceType.UPLOAD
        external_provider = external_video_id = ""
        mime_type = uploaded_file.content_type
    else:
        external_provider, external_video_id = validate_external_video(provider=provider, video_id=video_id)
        key = ""
        source_type = EventMedia.SourceType.EXTERNAL
        mime_type = ""
    media = EventMedia(event=event, series=series, purpose=purpose, media_kind=media_kind, source_type=source_type, storage_object_key=key, external_provider=external_provider, external_video_id=external_video_id, original_filename=getattr(uploaded_file, "name", ""), mime_type=mime_type, title=title, caption=caption, alt_text=alt_text, access_mode=access_mode, uploaded_by=actor)
    media.full_clean()
    media.save()
    return media


@transaction.atomic
def update_media(*, media, actor, **values):
    for field in ("title", "caption", "alt_text", "access_mode", "display_order", "is_active"):
        if field in values:
            setattr(media, field, values[field])
    media.full_clean()
    media.save()
    return media


@transaction.atomic
def remove_media(*, media, actor):
    media.is_active = False
    media.save(update_fields=["is_active", "updated_at"])
    if media.storage_object_key and not EventMedia.objects.filter(storage_object_key=media.storage_object_key, is_active=True).exclude(pk=media.pk).exists():
        default_storage.delete(media.storage_object_key)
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
