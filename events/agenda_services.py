from datetime import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Event, EventAgenda, EventAgendaItem, EventAgendaItemSpeaker, EventSpeaker, Speaker
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class AgendaValidationError(ValidationError):
    """Django-compatible exception preserving structured Agenda error payloads."""

    def __init__(self, detail):
        self._agenda_detail = detail
        super().__init__("Agenda validation failed.")

    @property
    def message_dict(self):
        return self._agenda_detail


def _require_edit(actor, request=None):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request):
        raise PermissionDenied("You do not have the required Event capability.")


def require_event_agenda_writable(event):
    """Reject agenda-affecting writes while preserving historical reads."""
    if event.is_archived:
        raise ValidationError({"event": "Archived Events are read-only. Restore the Event before changing its agenda."})


def _audit(*, operation, event, actor, agenda=None, item=None, changes=None, metadata=None):
    payload = {"operation": operation, "event_id": event.pk}
    if agenda is not None:
        payload["agenda_id"] = agenda.pk
    if item is not None:
        payload["item_id"] = item.pk
    if metadata:
        payload.update(metadata)
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventAgendaItem" if item is not None else "EventAgenda",
        entity_id=item.pk if item is not None else agenda.pk if agenda is not None else event.pk,
        changes=changes or {},
        metadata=payload,
    )


def _validate_text(title, description):
    title = str(title or "").strip()
    description = "" if description in (None, "") else str(description)
    if not title:
        raise ValidationError({"title": "A nonblank title is required."})
    if len(title) > 255:
        raise ValidationError({"title": "Titles must be 255 characters or fewer."})
    if len(description) > 4000:
        raise ValidationError({"description": "Descriptions must be 4,000 characters or fewer."})
    if any(mark in title for mark in ("<", ">")):
        raise ValidationError({"title": "Titles must be plain text."})
    if "<" in description or ">" in description:
        raise ValidationError({"description": "Descriptions must be plain text."})
    return title, description


def _validate_item_time(event, start_at):
    if not isinstance(start_at, datetime) or timezone.is_naive(start_at):
        raise ValidationError({"start_at": "A timezone-aware start time is required."})
    if event.end_at is None:
        raise ValidationError({"event": "An Event end time is required before adding agenda items."})
    if start_at < event.start_at or start_at >= event.end_at:
        raise ValidationError({"start_at": "Agenda items must start within the Event schedule."})


def _agenda_items_error(message, affected_item_ids=None):
    return AgendaValidationError({
        "agenda_items": {
            "affected_item_ids": sorted(set(affected_item_ids or [])),
            "detail": message,
        },
    })


def _lock_event(event_id):
    try:
        return Event.objects.select_for_update().get(pk=event_id)
    except Event.DoesNotExist as exc:
        raise ValidationError({"event": "The requested Event does not exist."}) from exc


def _lock_agenda(event):
    return EventAgenda.objects.select_for_update().filter(event_id=event.pk).first()


def _require_agenda_revision(agenda, expected_revision):
    if agenda is None:
        if expected_revision is not None:
            raise ValidationError({"expected_agenda_revision": "The agenda is still absent; refresh and retry."})
        return
    if expected_revision is None:
        raise ValidationError({"expected_agenda_revision": "The current agenda revision is required."})
    try:
        expected_revision = int(expected_revision)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"expected_agenda_revision": "A valid agenda revision is required."}) from exc
    if expected_revision != agenda.revision:
        raise ValidationError({"expected_agenda_revision": "The agenda changed; refresh and retry."})


def _lock_assignments(event, assignment_ids):
    try:
        ids = sorted({int(value) for value in assignment_ids})
    except (TypeError, ValueError) as exc:
        raise ValidationError({"event_speaker_ids": "Speaker assignment identifiers must be valid."}) from exc
    if not ids:
        return {}
    assignments = list(EventSpeaker.objects.filter(event_id=event.pk, pk__in=ids).order_by("speaker_id", "pk"))
    if len(assignments) != len(ids):
        raise ValidationError({"event_speaker_ids": "All Speaker assignments must belong to this Event."})
    speaker_ids = sorted({assignment.speaker_id for assignment in assignments})
    speakers = {
        speaker.pk: speaker
        for speaker in Speaker.objects.select_for_update().filter(pk__in=speaker_ids).order_by("pk")
    }
    locked = {
        assignment.pk: EventSpeaker.objects.select_for_update().get(pk=assignment.pk, event_id=event.pk)
        for assignment in sorted(assignments, key=lambda row: (row.speaker_id, row.pk))
    }
    for assignment in locked.values():
        speaker = speakers[assignment.speaker_id]
        if assignment.removed_at is not None:
            raise ValidationError({"event_speaker_ids": "Removed Speaker assignments cannot be associated."})
        if speaker.is_archived or speaker.privacy_restricted:
            raise ValidationError({"event_speaker_ids": "Archived or privacy-restricted Speakers cannot be associated."})
    return locked


def get_event_agenda(event_id):
    agenda = EventAgenda.objects.filter(event_id=event_id).prefetch_related(
        "items__speaker_links__event_speaker__speaker"
    ).first()
    return agenda


@transaction.atomic
def create_agenda_item(*, event_id, title, start_at, description="", event_speaker_ids=None, expected_agenda_revision=None, actor, request=None):
    event = _lock_event(event_id)
    require_event_agenda_writable(event)
    _require_edit(actor, request=request)
    agenda = _lock_agenda(event)
    _require_agenda_revision(agenda, expected_agenda_revision)
    _validate_item_time(event, start_at)
    title, description = _validate_text(title, description)
    if agenda is None:
        agenda = EventAgenda.objects.create(event=event, created_by=actor, updated_by=actor)
    assignments = _lock_assignments(event, event_speaker_ids or [])
    try:
        with transaction.atomic():
            item = EventAgendaItem.objects.create(
                agenda=agenda, title=title, description=description, start_at=start_at,
                created_by=actor, updated_by=actor,
            )
            EventAgendaItemSpeaker.objects.bulk_create([
                EventAgendaItemSpeaker(agenda_item=item, event_speaker=assignment, created_by=actor)
                for assignment in assignments.values()
            ])
    except IntegrityError as exc:
        raise ValidationError({"start_at": "An agenda item already uses this start time."}) from exc
    agenda.revision += 1
    agenda.updated_by = actor
    agenda.save(update_fields=["revision", "updated_by", "updated_at"])
    _audit(operation="AGENDA_ITEM_CREATED", event=event, agenda=agenda, item=item, actor=actor, metadata={"revision": item.revision})
    return item


@transaction.atomic
def update_agenda_item(*, event_id, item_id, expected_revision, actor, request=None, title=None, description=None, start_at=None, event_speaker_ids=None):
    event = _lock_event(event_id)
    require_event_agenda_writable(event)
    _require_edit(actor, request=request)
    agenda = _lock_agenda(event)
    if agenda is None:
        raise ValidationError({"agenda": "The requested agenda does not exist."})
    item_ref = EventAgendaItem.objects.filter(pk=item_id, agenda_id=agenda.pk).first()
    if item_ref is None:
        raise ValidationError({"item": "The item does not belong to this Event agenda."})
    existing_ids = set(EventAgendaItemSpeaker.objects.filter(agenda_item_id=item_ref.pk).values_list("event_speaker_id", flat=True))
    try:
        requested_ids = existing_ids if event_speaker_ids is None else {int(value) for value in event_speaker_ids}
    except (TypeError, ValueError) as exc:
        raise ValidationError({"event_speaker_ids": "Speaker assignment identifiers must be valid."}) from exc
    assignments = _lock_assignments(event, requested_ids)
    item = EventAgendaItem.objects.select_for_update().filter(pk=item_ref.pk, agenda_id=agenda.pk).first()
    if item is None:
        raise ValidationError({"item": "The agenda item is no longer available; refresh and retry."})
    try:
        expected_revision = int(expected_revision)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"expected_revision": "A valid agenda item revision is required."}) from exc
    if expected_revision != item.revision:
        raise ValidationError({"expected_revision": "The agenda item changed; refresh and retry."})
    new_title = item.title if title is None else title
    new_description = item.description if description is None else description
    new_title, new_description = _validate_text(new_title, new_description)
    new_start = item.start_at if start_at is None else start_at
    _validate_item_time(event, new_start)
    existing_ids = set(item.speaker_links.values_list("event_speaker_id", flat=True))
    changed = new_title != item.title or new_description != item.description or new_start != item.start_at or requested_ids != existing_ids
    if not changed:
        return item
    item.title = new_title
    item.description = new_description
    item.start_at = new_start
    item.revision += 1
    item.updated_by = actor
    item.save(update_fields=["title", "description", "start_at", "revision", "updated_by", "updated_at"])
    if requested_ids != existing_ids:
        item.speaker_links.exclude(event_speaker_id__in=requested_ids).delete()
        EventAgendaItemSpeaker.objects.bulk_create([
            EventAgendaItemSpeaker(agenda_item=item, event_speaker=assignment, created_by=actor)
            for assignment in assignments.values() if assignment.pk not in existing_ids
        ])
    agenda.revision += 1
    agenda.updated_by = actor
    agenda.save(update_fields=["revision", "updated_by", "updated_at"])
    _audit(operation="AGENDA_ITEM_UPDATED", event=event, agenda=agenda, item=item, actor=actor, metadata={"revision": item.revision})
    return item


@transaction.atomic
def delete_agenda_item(*, event_id, item_id, expected_revision, expected_agenda_revision, expected_agenda_publication_status, expected_agenda_item_count, actor, request=None):
    event = _lock_event(event_id)
    require_event_agenda_writable(event)
    _require_edit(actor, request=request)
    agenda = _lock_agenda(event)
    if agenda is None:
        raise ValidationError({"agenda": "The requested agenda does not exist."})
    if (
        expected_agenda_revision != agenda.revision
        or expected_agenda_publication_status != agenda.publication_status
        or expected_agenda_item_count != agenda.items.count()
    ):
        raise ValidationError({"agenda": "The reviewed agenda state is stale; refresh and retry."})
    item = EventAgendaItem.objects.select_for_update().filter(pk=item_id, agenda_id=agenda.pk).first()
    if item is None:
        raise ValidationError({"item": "The item does not belong to this Event agenda."})
    if int(expected_revision) != item.revision:
        raise ValidationError({"expected_revision": "The agenda item changed; refresh and retry."})
    was_published = agenda.publication_status == EventAgenda.PublicationStatus.PUBLISHED
    item.speaker_links.all().delete()
    item.delete()
    agenda.revision += 1
    if was_published and not agenda.items.exists():
        agenda.publication_status = EventAgenda.PublicationStatus.DRAFT
    agenda.updated_by = actor
    agenda.save(update_fields=["revision", "publication_status", "updated_by", "updated_at"])
    _audit(operation="AGENDA_ITEM_DELETED", event=event, agenda=agenda, item=item, actor=actor, metadata={"revision": expected_revision})
    if was_published and agenda.publication_status == EventAgenda.PublicationStatus.DRAFT:
        _audit(operation="AGENDA_RETURNED_TO_DRAFT", event=event, agenda=agenda, actor=actor, metadata={"revision": agenda.revision})
    return agenda


@transaction.atomic
def publish_agenda(*, event_id, expected_agenda_revision, actor, request=None):
    event = _lock_event(event_id)
    require_event_agenda_writable(event)
    _require_edit(actor, request=request)
    agenda = _lock_agenda(event)
    if agenda is None:
        raise ValidationError({"agenda": "An empty agenda cannot be published."})
    _require_agenda_revision(agenda, expected_agenda_revision)
    if not agenda.items.exists():
        raise ValidationError({"agenda": "An empty agenda cannot be published."})
    if event.end_at is None:
        raise ValidationError({"event": "An Event end time is required before publishing an agenda."})
    for item in agenda.items.all():
        _validate_item_time(event, item.start_at)
    if agenda.publication_status == EventAgenda.PublicationStatus.PUBLISHED:
        return agenda
    agenda.publication_status = EventAgenda.PublicationStatus.PUBLISHED
    agenda.revision += 1
    agenda.updated_by = actor
    agenda.save(update_fields=["publication_status", "revision", "updated_by", "updated_at"])
    _audit(operation="AGENDA_PUBLISHED", event=event, agenda=agenda, actor=actor, metadata={"revision": agenda.revision})
    return agenda


@transaction.atomic
def unpublish_agenda(*, event_id, expected_agenda_revision, actor, request=None):
    event = _lock_event(event_id)
    require_event_agenda_writable(event)
    _require_edit(actor, request=request)
    agenda = _lock_agenda(event)
    if agenda is None:
        raise ValidationError({"agenda": "The requested agenda does not exist."})
    _require_agenda_revision(agenda, expected_agenda_revision)
    if agenda.publication_status == EventAgenda.PublicationStatus.DRAFT:
        return agenda
    agenda.publication_status = EventAgenda.PublicationStatus.DRAFT
    agenda.revision += 1
    agenda.updated_by = actor
    agenda.save(update_fields=["publication_status", "revision", "updated_by", "updated_at"])
    _audit(operation="AGENDA_UNPUBLISHED", event=event, agenda=agenda, actor=actor, metadata={"revision": agenda.revision})
    return agenda


def validate_event_schedule_for_agenda(event, *, start_at, end_at):
    agenda = EventAgenda.objects.select_for_update().filter(event_id=event.pk).first()
    if agenda is None or not agenda.items.exists():
        return
    if end_at is None:
        raise ValidationError({"end_at": "An Event with agenda items must have an end time."})
    affected = list(agenda.items.select_for_update().filter(start_at__lt=start_at).values_list("id", flat=True))
    affected += list(agenda.items.select_for_update().filter(start_at__gte=end_at).values_list("id", flat=True))
    if affected:
        raise _agenda_items_error("The proposed Event schedule would invalidate agenda items.", affected)


def preview_coordinated_reschedule(*, event, start_at, end_at, timezone_name=None):
    require_event_agenda_writable(event)
    if end_at is None or end_at <= start_at:
        raise ValidationError({"end_at": "The replacement end must be after the replacement start."})
    timezone_name = timezone_name or event.timezone
    agenda = get_event_agenda(event.pk)
    if agenda is None:
        return {
            "agenda_id": None,
            "agenda_revision": None,
            "publication_status": EventAgenda.PublicationStatus.DRAFT,
            "original_schedule": {"start_at": event.start_at.isoformat(), "end_at": event.end_at.isoformat() if event.end_at else None, "timezone": event.timezone},
            "proposed_schedule": {"start_at": start_at.isoformat(), "end_at": end_at.isoformat(), "timezone": timezone_name},
            "items": [],
        }
    proposed = []
    for item in agenda.items.order_by("start_at", "pk"):
        proposed_start = start_at + (item.start_at - event.start_at)
        if proposed_start < start_at or proposed_start >= end_at:
            raise ValidationError({"agenda_items": {"affected_item_ids": [item.pk], "detail": "The proposed Event duration cannot contain all agenda items."}})
        proposed.append({"id": item.pk, "start_at": proposed_start.isoformat()})
    return {
        "agenda_id": agenda.pk,
        "agenda_revision": agenda.revision,
        "publication_status": agenda.publication_status,
        "original_schedule": {"start_at": event.start_at.isoformat(), "end_at": event.end_at.isoformat() if event.end_at else None, "timezone": event.timezone},
        "proposed_schedule": {"start_at": start_at.isoformat(), "end_at": end_at.isoformat(), "timezone": timezone_name},
        "items": proposed,
    }


def apply_coordinated_reschedule_locked(*, event, start_at, end_at, timezone_name, agenda, expected_agenda_revision, actor, reason):
    require_event_agenda_writable(event)
    if agenda is None:
        return []
    _require_agenda_revision(agenda, expected_agenda_revision)
    if end_at is None or end_at <= start_at:
        raise ValidationError({"end_at": "The replacement end must be after the replacement start."})
    items = list(agenda.items.select_for_update().order_by("pk"))
    proposed = [(item, start_at + (item.start_at - event.start_at)) for item in items]
    if any(new_start < start_at or new_start >= end_at for _, new_start in proposed):
        affected = [item.pk for item, new_start in proposed if new_start < start_at or new_start >= end_at]
        raise _agenda_items_error("The proposed Event duration cannot contain all agenda items.", affected)
    if len({new_start for _, new_start in proposed}) != len(proposed):
        raise ValidationError({"agenda_items": "The proposed agenda contains duplicate start times."})
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS event_agenda_item_start_unique DEFERRED")
    changed = []
    for item, new_start in proposed:
        if item.start_at != new_start:
            item.start_at = new_start
            item.revision += 1
            item.updated_by = actor
            item.save(update_fields=["start_at", "revision", "updated_by", "updated_at"])
            changed.append(item.pk)
    if changed:
        agenda.revision += 1
        agenda.updated_by = actor
        agenda.save(update_fields=["revision", "updated_by", "updated_at"])
        _audit(operation="AGENDA_RESCHEDULED", event=event, agenda=agenda, actor=actor, metadata={"changed_item_ids": changed, "reason": reason})
    return changed


def lock_agenda_references_for_event_speaker_removal(event_id, assignment_id):
    links = list(EventAgendaItemSpeaker.objects.select_for_update().filter(event_speaker_id=assignment_id).values_list("agenda_item_id", flat=True))
    if links:
        raise AgendaValidationError({
            "assignment": {
                "detail": "This EventSpeaker is referenced by agenda items and cannot be removed.",
                "affected_item_ids": sorted(set(links)),
            },
        })


def cleanup_event_agenda_locked(*, event, actor):
    agenda = EventAgenda.objects.select_for_update().filter(event_id=event.pk).first()
    if agenda is None:
        return {"agenda_items": 0, "speaker_links": 0}
    items = list(EventAgendaItem.objects.select_for_update().filter(agenda_id=agenda.pk).values_list("pk", flat=True))
    links = EventAgendaItemSpeaker.objects.filter(agenda_item_id__in=items)
    link_count = links.count()
    links.delete()
    EventAgendaItem.objects.filter(pk__in=items).delete()
    agenda_id = agenda.pk
    agenda.delete()
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventAgenda",
        entity_id=agenda_id,
        metadata={"operation": "AGENDA_CLEANED_UP_FOR_EVENT_DELETION", "event_id": event.pk, "agenda_item_count": len(items), "speaker_link_count": link_count},
    )
    return {"agenda_items": len(items), "speaker_links": link_count}
