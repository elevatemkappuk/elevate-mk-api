import re
from html import escape

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Event, EventParticipation, EventPublicationSchedule, ExternalEventReference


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
    schedule, _ = EventPublicationSchedule.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={"event": event, "action": action, "execute_at": execute_at},
    )
    if schedule.event_id != event.id or schedule.action != action:
        raise ValidationError({"idempotency_key": "The idempotency key belongs to another publication action."})
    return schedule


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
