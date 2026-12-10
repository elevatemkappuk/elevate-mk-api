import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.db.models.functions import Lower
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.agenda_services import lock_agenda_references_for_event_speaker_removal
from events.models import Event, EventAgenda, EventSeries, EventSeriesSpeaker, EventSpeaker, Speaker, SpeakerAssignmentRole
from events.speaker_services import create_speaker
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


logger = logging.getLogger(__name__)

ROLE_PRIORITY = {
    SpeakerAssignmentRole.KEYNOTE_SPEAKER: 1,
    SpeakerAssignmentRole.HOST: 2,
    SpeakerAssignmentRole.MC: 3,
    SpeakerAssignmentRole.GUEST_SPEAKER: 4,
    SpeakerAssignmentRole.SPEAKER: 5,
    SpeakerAssignmentRole.MODERATOR: 6,
    SpeakerAssignmentRole.PANELLIST: 7,
    SpeakerAssignmentRole.WORKSHOP_LEADER: 8,
    SpeakerAssignmentRole.FACILITATOR: 9,
    SpeakerAssignmentRole.INTERVIEWER: 10,
    SpeakerAssignmentRole.INTERVIEWEE: 11,
}


def assignment_ordering():
    priority = Case(
        *[When(primary_role=role, then=Value(value)) for role, value in ROLE_PRIORITY.items()],
        default=Value(99),
        output_field=IntegerField(),
    )
    return [priority, Lower("speaker__last_name"), Lower("speaker__first_name"), "speaker_id", "id"]


def _require_capability(actor, capability, request=None):
    if not user_has_capability(actor, capability, request=request):
        raise PermissionDenied("You do not have the required capability.")


def _require_revision(assignment, expected_revision):
    if expected_revision in (None, ""):
        raise ValidationError({"expected_revision": "The current assignment revision is required."})
    try:
        expected_revision = int(expected_revision)
    except (TypeError, ValueError):
        raise ValidationError({"expected_revision": "A valid assignment revision is required."})
    if expected_revision != assignment.revision:
        raise ValidationError({"expected_revision": "The assignment changed; refresh and retry."})


def _validate_role(role):
    if role not in SpeakerAssignmentRole.values:
        raise ValidationError({"primary_role": "Unsupported Speaker role."})
    return role


def _audit_assignment(*, assignment, actor, operation, changes=None, request=None):
    if isinstance(assignment, EventSpeaker):
        entity_type = "EventSpeaker"
        parent_id = assignment.event_id
        parent_key = "event_id"
    else:
        entity_type = "EventSeriesSpeaker"
        parent_id = assignment.series_id
        parent_key = "series_id"
    metadata = {
        "operation": operation,
        "speaker_id": assignment.speaker_id,
        parent_key: parent_id,
        "outcome": "SUCCEEDED",
    }
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor if getattr(actor, "is_authenticated", False) else None,
        entity_type=entity_type,
        entity_id=assignment.pk,
        changes=changes or {},
        metadata=metadata,
        request_id=getattr(request, "request_id", None),
    )


def _audit_denial(*, actor, operation, request=None):
    if not getattr(actor, "is_authenticated", False):
        return
    try:
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor,
            entity_type="SpeakerAssignmentAuthorization",
            entity_id="speaker-assignment",
            metadata={"operation": operation, "outcome": "DENIED"},
            request_id=getattr(request, "request_id", None),
        )
    except Exception:
        logger.exception("Unable to persist Speaker assignment authorization-denial audit event.")


def _run(operation, callback, *, actor, request=None):
    try:
        return callback()
    except PermissionDenied:
        _audit_denial(actor=actor, operation=operation, request=request)
        raise


def _lock_parent(parent_model, parent_id):
    try:
        parent = parent_model.objects.select_for_update().get(pk=parent_id)
    except parent_model.DoesNotExist as exc:
        raise ValidationError({"parent": "The requested Event or Event Series does not exist."}) from exc
    if isinstance(parent, Event) and parent.is_archived:
        raise ValidationError({"parent": "Archived Events cannot receive Speaker assignments."})
    if isinstance(parent, EventSeries) and not parent.is_active:
        raise ValidationError({"parent": "Inactive Event Series cannot receive Speaker assignments."})
    return parent


def _lock_speaker(speaker_id):
    try:
        speaker = Speaker.objects.select_for_update().get(pk=speaker_id)
    except Speaker.DoesNotExist as exc:
        raise ValidationError({"speaker_id": "The requested Speaker does not exist."}) from exc
    if speaker.is_archived:
        raise ValidationError({"speaker_id": "Archived Speakers cannot be assigned."})
    if speaker.privacy_restricted:
        raise ValidationError({"speaker_id": "Privacy-restricted Speakers cannot be assigned."})
    return speaker


def _assignment_model(parent):
    return EventSpeaker if isinstance(parent, Event) else EventSeriesSpeaker


def _parent_field(parent):
    return "event" if isinstance(parent, Event) else "series"


def _assign_locked(*, parent, speaker, role, actor, request=None):
    role = _validate_role(role or SpeakerAssignmentRole.SPEAKER)
    model = _assignment_model(parent)
    parent_field = _parent_field(parent)
    filters = {f"{parent_field}_id": parent.pk, "speaker_id": speaker.pk}
    existing = model.objects.select_for_update().filter(**filters).first()
    if existing is not None:
        if existing.removed_at is not None:
            raise ValidationError({"assignment": "This Speaker assignment was removed; use reinstatement."})
        raise ValidationError({"assignment": "This Speaker is already assigned."})
    values = {parent_field: parent, "speaker": speaker, "primary_role": role, "created_by": actor, "updated_by": actor}
    assignment = model(**values)
    assignment.full_clean()
    assignment.save()
    _audit_assignment(assignment=assignment, actor=actor, operation="SPEAKER_ASSIGNED", request=request)
    return assignment


def _assign(*, parent_model, parent_id, speaker_id, role, actor, capability, request=None):
    with transaction.atomic():
        parent = _lock_parent(parent_model, parent_id)
        _require_capability(actor, capability, request=request)
        _require_capability(actor, capability, request=request)
        speaker = _lock_speaker(speaker_id)
        return _assign_locked(parent=parent, speaker=speaker, role=role, actor=actor, request=request)


def assign_event_speaker(*, event_id, speaker_id, role=SpeakerAssignmentRole.SPEAKER, actor, request=None):
    return _run("EVENT_SPEAKER_ASSIGN", lambda: _assign(
        parent_model=Event, parent_id=event_id, speaker_id=speaker_id, role=role,
        actor=actor, capability=CapabilityDefinition.EVENTS_EDIT, request=request,
    ), actor=actor, request=request)


def assign_event_series_speaker(*, series_id, speaker_id, role=SpeakerAssignmentRole.SPEAKER, actor, request=None):
    return _run("EVENT_SERIES_SPEAKER_ASSIGN", lambda: _assign(
        parent_model=EventSeries, parent_id=series_id, speaker_id=speaker_id, role=role,
        actor=actor, capability=CapabilityDefinition.EVENTS_SERIES_MANAGE, request=request,
    ), actor=actor, request=request)


def _assign_inline(*, parent_model, parent_id, role, actor, capability, request=None, speaker_values=None, speaker_id=None):
    with transaction.atomic():
        parent = _lock_parent(parent_model, parent_id)
        _require_capability(actor, capability, request=request)
        if speaker_id is not None:
            speaker = _lock_speaker(speaker_id)
        else:
            _require_capability(actor, CapabilityDefinition.EVENTS_CREATE, request=request)
            if not speaker_values:
                raise ValidationError({"speaker": "Provide an existing speaker_id or a new Speaker profile."})
            speaker = create_speaker(actor=actor, request=request, **speaker_values)
            speaker = Speaker.objects.select_for_update().get(pk=speaker.pk)
        return _assign_locked(parent=parent, speaker=speaker, role=role, actor=actor, request=request)


def assign_event_speaker_inline(*, event_id, actor, role=SpeakerAssignmentRole.SPEAKER, speaker_id=None, speaker_values=None, request=None):
    return _run("EVENT_SPEAKER_ASSIGN", lambda: _assign_inline(
        parent_model=Event, parent_id=event_id, role=role, actor=actor,
        capability=CapabilityDefinition.EVENTS_EDIT, speaker_id=speaker_id,
        speaker_values=speaker_values, request=request,
    ), actor=actor, request=request)


def assign_event_series_speaker_inline(*, series_id, actor, role=SpeakerAssignmentRole.SPEAKER, speaker_id=None, speaker_values=None, request=None):
    return _run("EVENT_SERIES_SPEAKER_ASSIGN", lambda: _assign_inline(
        parent_model=EventSeries, parent_id=series_id, role=role, actor=actor,
        capability=CapabilityDefinition.EVENTS_SERIES_MANAGE, speaker_id=speaker_id,
        speaker_values=speaker_values, request=request,
    ), actor=actor, request=request)


def _lock_assignment(*, parent_model, parent_id, assignment_id):
    parent = _lock_parent(parent_model, parent_id)
    model = _assignment_model(parent)
    try:
        candidate = model.objects.get(pk=assignment_id, **{_parent_field(parent): parent})
    except model.DoesNotExist as exc:
        raise ValidationError({"assignment": "The assignment does not belong to this parent resource."}) from exc
    if isinstance(parent, Event):
        EventAgenda.objects.select_for_update().filter(event_id=parent.pk).first()
    try:
        speaker = Speaker.objects.select_for_update().get(pk=candidate.speaker_id)
        assignment = model.objects.select_for_update().get(pk=candidate.pk, **{_parent_field(parent): parent})
    except (Speaker.DoesNotExist, model.DoesNotExist) as exc:
        raise ValidationError({"assignment": "The assignment is no longer available."}) from exc
    assignment.speaker = speaker
    if isinstance(parent, Event):
        lock_agenda_references_for_event_speaker_removal(parent.pk, assignment_id)
    return parent, assignment


def _update_role(*, parent_model, parent_id, assignment_id, role, expected_revision, actor, capability, request=None):
    with transaction.atomic():
        parent, assignment = _lock_assignment(parent_model=parent_model, parent_id=parent_id, assignment_id=assignment_id)
        _require_capability(actor, capability, request=request)
        _require_capability(actor, capability, request=request)
        _require_revision(assignment, expected_revision)
        if assignment.removed_at is not None:
            raise ValidationError({"assignment": "Removed assignments cannot be edited; reinstate first."})
        role = _validate_role(role)
        if assignment.primary_role == role:
            return assignment
        previous = assignment.primary_role
        assignment.primary_role = role
        assignment.updated_by = actor
        assignment.revision += 1
        assignment.save(update_fields=["primary_role", "updated_by", "revision", "updated_at"])
        _audit_assignment(assignment=assignment, actor=actor, operation="SPEAKER_ASSIGNMENT_ROLE_CHANGED", request=request, changes={"primary_role": {"from": previous, "to": role}})
        return assignment


def update_event_speaker_role(*, event_id, assignment_id, primary_role, expected_revision, actor, request=None):
    return _run(
        "EVENT_SPEAKER_ROLE_UPDATE",
        lambda: _update_role(
            parent_model=Event, parent_id=event_id, assignment_id=assignment_id,
            role=primary_role, expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_EDIT, request=request,
        ),
        actor=actor, request=request,
    )


def update_event_series_speaker_role(*, series_id, assignment_id, primary_role, expected_revision, actor, request=None):
    return _run(
        "EVENT_SERIES_SPEAKER_ROLE_UPDATE",
        lambda: _update_role(
            parent_model=EventSeries, parent_id=series_id, assignment_id=assignment_id,
            role=primary_role, expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_SERIES_MANAGE, request=request,
        ),
        actor=actor, request=request,
    )


def _change_removal(*, parent_model, parent_id, assignment_id, expected_revision, actor, capability, reinstate, request=None):
    with transaction.atomic():
        parent, assignment = _lock_assignment(parent_model=parent_model, parent_id=parent_id, assignment_id=assignment_id)
        _require_capability(actor, capability, request=request)
        _require_capability(actor, capability, request=request)
        _require_revision(assignment, expected_revision)
        if reinstate:
            if assignment.removed_at is None:
                raise ValidationError({"assignment": "The assignment is already active."})
            if assignment.speaker.is_archived:
                raise ValidationError({"assignment": "Archived Speakers cannot be reinstated."})
            if assignment.speaker.privacy_restricted:
                raise ValidationError({"assignment": "Privacy-restricted Speakers cannot be reinstated."})
            assignment.removed_at = None
            assignment.removed_by = None
            operation = "SPEAKER_ASSIGNMENT_REINSTATED"
            changes = {"removed_at": {"from": "removed", "to": None}}
        else:
            if assignment.removed_at is not None:
                raise ValidationError({"assignment": "The assignment is already removed."})
            assignment.removed_at = timezone.now()
            assignment.removed_by = actor
            operation = "SPEAKER_ASSIGNMENT_REMOVED"
            changes = {"removed_at": {"from": None, "to": "removed"}}
        assignment.updated_by = actor
        assignment.revision += 1
        assignment.save(update_fields=["removed_at", "removed_by", "updated_by", "revision", "updated_at"])
        _audit_assignment(assignment=assignment, actor=actor, operation=operation, request=request, changes=changes)
        return assignment


def remove_event_speaker(*, event_id, assignment_id, expected_revision, actor, request=None):
    return _run(
        "EVENT_SPEAKER_REMOVE",
        lambda: _change_removal(
            parent_model=Event, parent_id=event_id, assignment_id=assignment_id,
            expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_EDIT, reinstate=False, request=request,
        ),
        actor=actor, request=request,
    )


def reinstate_event_speaker(*, event_id, assignment_id, expected_revision, actor, request=None):
    return _run(
        "EVENT_SPEAKER_REINSTATE",
        lambda: _change_removal(
            parent_model=Event, parent_id=event_id, assignment_id=assignment_id,
            expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_EDIT, reinstate=True, request=request,
        ),
        actor=actor, request=request,
    )


def remove_event_series_speaker(*, series_id, assignment_id, expected_revision, actor, request=None):
    return _run(
        "EVENT_SERIES_SPEAKER_REMOVE",
        lambda: _change_removal(
            parent_model=EventSeries, parent_id=series_id, assignment_id=assignment_id,
            expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_SERIES_MANAGE, reinstate=False, request=request,
        ),
        actor=actor, request=request,
    )


def reinstate_event_series_speaker(*, series_id, assignment_id, expected_revision, actor, request=None):
    return _run(
        "EVENT_SERIES_SPEAKER_REINSTATE",
        lambda: _change_removal(
            parent_model=EventSeries, parent_id=series_id, assignment_id=assignment_id,
            expected_revision=expected_revision, actor=actor,
            capability=CapabilityDefinition.EVENTS_SERIES_MANAGE, reinstate=True, request=request,
        ),
        actor=actor, request=request,
    )


def upcoming_speaker_assignment_warnings(speaker):
    now = timezone.now()
    event_assignments = EventSpeaker.objects.filter(
        speaker=speaker, removed_at__isnull=True, event__is_archived=False, event__start_at__gte=now,
    ).select_related("event")
    series_assignments = EventSeriesSpeaker.objects.filter(
        speaker=speaker, removed_at__isnull=True, series__is_active=True,
    ).select_related("series")
    return [
        {"type": "EVENT", "id": row.event_id, "name": row.event.name, "start_at": row.event.start_at, "role": row.primary_role}
        for row in event_assignments
    ] + [
        {"type": "EVENT_SERIES", "id": row.series_id, "name": row.series.title, "start_at": row.series.first_start_at, "role": row.primary_role}
        for row in series_assignments
    ]
