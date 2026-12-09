import hashlib
import logging
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Event, EventSeries
from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ElevateCommitment,
    HistoricalEventSponsorRecognition,
    HistoricalEventSponsorshipSource,
    Sponsor,
    SponsorshipArrangement,
    SponsorshipContribution,
)
from sponsors.services import can_manage


logger = logging.getLogger(__name__)


def record_arrangement_denial(*, request, operation, arrangement_id=None, reason_code="CAPABILITY_REQUIRED"):
    """Record a denial without including arrangement content or client payload."""
    if getattr(request, "_sponsor_arrangement_denial_audited", False):
        return
    actor = getattr(request, "user", None)
    if not getattr(actor, "is_authenticated", False):
        return
    setattr(request, "_sponsor_arrangement_denial_audited", True)
    safe_id = None
    if arrangement_id not in (None, ""):
        safe_id = hashlib.sha256(f"sponsorship-arrangement:{arrangement_id}".encode()).hexdigest()[:24]
    try:
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor,
            entity_type="SponsorshipArrangementAuthorization",
            entity_id=safe_id,
            metadata={
                "event_type": "SPONSOR_ARRANGEMENT_AUTHORIZATION_DENIED",
                "operation": operation,
                "outcome": "DENIED",
                "reason_code": reason_code,
            },
            audit_domain=AuditEvent.Domain.OPERATIONAL,
            request_id=getattr(request, "request_id", None),
        )
    except Exception:
        # Audit availability must never turn a denial into an authorization grant.
        logger.exception("Unable to persist Sponsor arrangement authorization-denial audit event.")


def _require_manager(actor):
    if not can_manage(actor):
        raise PermissionDenied


def _require_revision(instance, expected_revision, field="expected_revision"):
    try:
        expected = int(expected_revision)
    except (TypeError, ValueError):
        raise ValidationError({field: "A valid current revision is required."})
    if expected != instance.revision:
        raise ValidationError({field: "The record changed; refresh and retry."})


def _audit_value(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _audit(*, entity_type, entity_id, actor, operation, request=None, fields=(), changes=None, reason=None, sponsor_id=None, arrangement_id=None, **metadata):
    audit_metadata = {
        "operation": operation,
        "outcome": "SUCCEEDED",
        "fields": sorted(set(fields)),
    }
    if sponsor_id is not None:
        audit_metadata["sponsor_id"] = sponsor_id
    if arrangement_id is not None:
        audit_metadata["arrangement_id"] = arrangement_id
    if reason is not None:
        audit_metadata["reason"] = reason
    audit_metadata.update(metadata)
    normalized_changes = changes or {field: {"changed": True} for field in sorted(set(fields))}
    return record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=audit_metadata,
        changes=normalized_changes,
        request_id=getattr(request, "request_id", None),
    )


def _lock_arrangement(arrangement_id):
    try:
        # PostgreSQL rejects FOR UPDATE on nullable sides of the outer joins
        # produced by select_related(event/event_series). Lock the aggregate
        # row first; related objects are loaded lazily when needed.
        return SponsorshipArrangement.objects.select_for_update().get(pk=arrangement_id)
    except SponsorshipArrangement.DoesNotExist as exc:
        raise ValidationError({"arrangement": "The requested arrangement does not exist."}) from exc


def _lock_sponsor(sponsor_id, *, allow_archived=False):
    try:
        sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    except Sponsor.DoesNotExist as exc:
        raise ValidationError({"sponsor_id": "The requested Sponsor does not exist."}) from exc
    if sponsor.is_archived and not allow_archived:
        raise ValidationError({"sponsor_id": "Archived Sponsors cannot receive arrangements."})
    return sponsor


def renewal_eligible(arrangement, *, sponsor=None):
    """Return the shared backend-authoritative renewal eligibility predicate."""
    sponsor = sponsor or arrangement.sponsor
    return (
        arrangement.status == ArrangementStatus.CONFIRMED
        and arrangement.effective_status in {"ACTIVE", "ENDED"}
        and not sponsor.is_archived
    )


def renewal_available(arrangement, *, sponsor=None):
    if not renewal_eligible(arrangement, sponsor=sponsor):
        return False
    return not AuditEvent.objects.filter(
        entity_type="SponsorshipArrangement",
        metadata__operation="SPONSOR_ARRANGEMENT_RENEWED",
    ).filter(
        Q(metadata__renewed_from_arrangement_id=arrangement.pk)
        | Q(metadata__renewed_from_arrangement_id=str(arrangement.pk))
    ).exists()


def _lock_target(*, scope, event_id=None, event_series_id=None):
    if scope == ArrangementScope.EVENT:
        if not event_id or event_series_id:
            raise ValidationError({"scope": "Event arrangements require exactly one Event target."})
        try:
            event = Event.objects.select_for_update().get(pk=event_id)
        except Event.DoesNotExist as exc:
            raise ValidationError({"event_id": "The requested Event does not exist."}) from exc
        if event.is_archived:
            raise ValidationError({"event_id": "Archived Events cannot receive arrangements."})
        return {"event": event, "event_series": None}
    if scope == ArrangementScope.EVENT_SERIES:
        if not event_series_id or event_id:
            raise ValidationError({"scope": "Event Series arrangements require exactly one Event Series target."})
        try:
            series = EventSeries.objects.select_for_update().get(pk=event_series_id)
        except EventSeries.DoesNotExist as exc:
            raise ValidationError({"event_series_id": "The requested Event Series does not exist."}) from exc
        if not series.is_active:
            raise ValidationError({"event_series_id": "Inactive Event Series cannot receive arrangements."})
        return {"event": None, "event_series": series}
    if scope == ArrangementScope.ORGANIZATION_WIDE and (event_id or event_series_id):
        raise ValidationError({"scope": "Organization-wide arrangements have no target."})
    if scope != ArrangementScope.ORGANIZATION_WIDE:
        raise ValidationError({"scope": "Choose a valid arrangement scope."})
    return {"event": None, "event_series": None}


def _validate_arrangement_target(arrangement):
    if arrangement.scope == ArrangementScope.EVENT and arrangement.event_id:
        if arrangement.event.is_archived:
            raise ValidationError({"event_id": "Archived Events cannot receive arrangements."})
    if arrangement.scope == ArrangementScope.EVENT_SERIES and arrangement.event_series_id:
        if not arrangement.event_series.is_active:
            raise ValidationError({"event_series_id": "Inactive Event Series cannot receive arrangements."})


def _save_arrangement(arrangement, *, actor, fields):
    arrangement.updated_by = actor
    arrangement.revision += 1
    arrangement.full_clean()
    arrangement.save(update_fields=sorted(set(fields) | {"updated_by", "revision", "updated_at"}))
    return arrangement


@transaction.atomic
def create_arrangement(*, actor, request=None, **values):
    _require_manager(actor)
    sponsor_id = values.pop("sponsor_id")
    scope = values.pop("scope")
    event_id = values.pop("event_id", None)
    event_series_id = values.pop("event_series_id", None)
    target = _lock_target(scope=scope, event_id=event_id, event_series_id=event_series_id)
    sponsor = _lock_sponsor(sponsor_id)
    arrangement = SponsorshipArrangement(
        sponsor=sponsor,
        scope=scope,
        **target,
        created_by=actor,
        updated_by=actor,
        **values,
    )
    arrangement.full_clean()
    arrangement.save()
    _audit(
        entity_type="SponsorshipArrangement",
        entity_id=arrangement.pk,
        actor=actor,
        operation="SPONSOR_ARRANGEMENT_CREATED",
        request=request,
        fields=values.keys() | {"sponsor", "scope", "target"},
        sponsor_id=sponsor.pk,
    )
    return arrangement


def _apply_target(arrangement, values):
    if not any(key in values for key in ("scope", "event_id", "event_series_id")):
        return set()
    scope = values.get("scope", arrangement.scope)
    event_id = values.get("event_id", arrangement.event_id)
    event_series_id = values.get("event_series_id", arrangement.event_series_id)
    target = _lock_target(scope=scope, event_id=event_id, event_series_id=event_series_id)
    arrangement.scope = scope
    arrangement.event = target["event"]
    arrangement.event_series = target["event_series"]
    for key in ("scope", "event_id", "event_series_id"):
        values.pop(key, None)
    return {"scope", "event", "event_series"}


@transaction.atomic
def update_draft(*, arrangement_id, actor, expected_revision, request=None, **values):
    _require_manager(actor)
    reference = SponsorshipArrangement.objects.get(pk=arrangement_id)
    target = _lock_target(scope=values.get("scope", reference.scope), event_id=values.get("event_id", reference.event_id), event_series_id=values.get("event_series_id", reference.event_series_id))
    sponsor = _lock_sponsor(reference.sponsor_id)
    arrangement = _lock_arrangement(arrangement_id)
    _require_revision(arrangement, expected_revision)
    if arrangement.status != ArrangementStatus.DRAFT:
        raise ValidationError({"status": "Only draft arrangements can be edited directly; use amendment for confirmed arrangements."})
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors cannot have arrangements edited."})
    fields = _apply_target(arrangement, values)
    for field, value in values.items():
        setattr(arrangement, field, value)
        fields.add(field)
    if not fields:
        return arrangement
    _save_arrangement(arrangement, actor=actor, fields=fields)
    _audit(entity_type="SponsorshipArrangement", entity_id=arrangement.pk, actor=actor,
           operation="SPONSOR_ARRANGEMENT_DRAFT_UPDATED", request=request, fields=fields,
           sponsor_id=arrangement.sponsor_id)
    return arrangement


@transaction.atomic
def confirm_arrangement(*, arrangement_id, actor, expected_revision, request=None):
    _require_manager(actor)
    reference = SponsorshipArrangement.objects.get(pk=arrangement_id)
    _lock_target(scope=reference.scope, event_id=reference.event_id, event_series_id=reference.event_series_id)
    _lock_sponsor(reference.sponsor_id)
    arrangement = _lock_arrangement(arrangement_id)
    _require_revision(arrangement, expected_revision)
    if arrangement.status != ArrangementStatus.DRAFT:
        raise ValidationError({"status": "Only draft arrangements can be confirmed."})
    if arrangement.sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors cannot be confirmed."})
    _validate_arrangement_target(arrangement)
    previous_status = arrangement.status
    arrangement.status = ArrangementStatus.CONFIRMED
    arrangement.full_clean()
    arrangement.updated_by = actor
    arrangement.revision += 1
    arrangement.save(update_fields=["status", "updated_by", "revision", "updated_at"])
    _audit(entity_type="SponsorshipArrangement", entity_id=arrangement.pk, actor=actor,
           operation="SPONSOR_ARRANGEMENT_CONFIRMED", request=request, fields={"status"},
           changes={"status": {"from": previous_status, "to": arrangement.status}},
           status_before=previous_status, status_after=arrangement.status,
           sponsor_id=arrangement.sponsor_id)
    return arrangement


@transaction.atomic
def set_arrangement_public_recognition(*, arrangement_id, actor, expected_revision,
                                       justification, authorize=True, request=None):
    """Toggle authorization for already-captured historical recognition facts."""
    _require_manager(actor)
    if not str(justification or "").strip():
        raise ValidationError({"justification": "A justification is required."})
    try:
        reference = SponsorshipArrangement.objects.only(
            "pk", "scope", "event_id", "event_series_id", "sponsor_id"
        ).get(pk=arrangement_id)
    except SponsorshipArrangement.DoesNotExist as exc:
        raise ValidationError({"arrangement": "The requested arrangement does not exist."}) from exc

    # Existing target-scoped arrangement mutations use target -> Sponsor -> arrangement.
    _lock_target(scope=reference.scope, event_id=reference.event_id, event_series_id=reference.event_series_id)
    sponsor = _lock_sponsor(reference.sponsor_id)
    related_arrangement_ids = set(
        HistoricalEventSponsorshipSource.objects.filter(arrangement_id=arrangement_id)
        .values_list("recognition__source_arrangements__pk", flat=True)
    )
    related_arrangement_ids.add(arrangement_id)
    locked_arrangements = list(
        SponsorshipArrangement.objects.select_for_update()
        .filter(pk__in=related_arrangement_ids)
        .order_by("pk")
    )
    arrangement = next((item for item in locked_arrangements if item.pk == arrangement_id), None)
    if arrangement is None:
        raise ValidationError({"arrangement": "The requested arrangement does not exist."})
    _require_revision(arrangement, expected_revision)
    if arrangement.status != ArrangementStatus.CONFIRMED:
        raise ValidationError({"status": "Only confirmed arrangements can manage public recognition."})
    _validate_arrangement_target(arrangement)

    sources = list(
        HistoricalEventSponsorshipSource.objects.select_for_update()
        .filter(arrangement_id=arrangement.pk)
        .order_by("recognition_id", "pk")
    )
    recognition_ids = sorted({source.recognition_id for source in sources})

    recognitions = []
    for recognition_id in recognition_ids:
        try:
            recognition = HistoricalEventSponsorRecognition.objects.select_for_update().select_related(
                "event", "snapshot"
            ).get(pk=recognition_id)
        except HistoricalEventSponsorRecognition.DoesNotExist as exc:
            raise ValidationError({"recognition": "The captured historical recognition is unavailable."}) from exc
        if not recognition.snapshot_id or recognition.snapshot.event_id != recognition.event_id:
            raise ValidationError({"recognition": "The historical relationship is invalid."})
        if not recognition.historical_display_name.strip():
            raise ValidationError({"recognition": "Reliable historical display facts are unavailable."})
        if recognition.event.is_archived or recognition.event.status == Event.Status.CANCELLED:
            raise ValidationError({"event": "Recognition cannot be changed for an archived or cancelled Event."})
        recognitions.append(recognition)

    # When a completed recognition has multiple independent arrangement
    # sources, lock all source arrangements in deterministic order before
    # recalculating its public state. This keeps one source withdrawal from
    # invalidating another authorised source.
    source_arrangement_ids = list(
        HistoricalEventSponsorshipSource.objects
        .filter(recognition_id__in=recognition_ids)
        .values_list("arrangement_id", flat=True)
        .distinct()
    ) if recognition_ids else []
    # PostgreSQL does not allow FOR UPDATE on a DISTINCT query. Resolve the
    # distinct IDs first, then lock the aggregate rows in deterministic order.
    source_arrangements = list(
        SponsorshipArrangement.objects.select_for_update()
        .filter(pk__in=source_arrangement_ids)
        .order_by("pk")
    ) if source_arrangement_ids else []
    locked_current = next((item for item in source_arrangements if item.pk == arrangement.pk), arrangement)
    if locked_current.pk != arrangement.pk:
        locked_current = _lock_arrangement(arrangement_id)
    arrangement = locked_current
    _require_revision(arrangement, expected_revision)

    authorized = bool(authorize)
    for recognition in recognitions:
        source_rows = [item for item in source_arrangements if item.historical_recognition_sources.filter(recognition_id=recognition.pk).exists()]
        other_authorized = any(item.publication_authorized for item in source_rows if item.pk != arrangement.pk)
        next_authorized = authorized or other_authorized
        next_withdrawn = not next_authorized
        if (recognition.public_recognition_authorized, recognition.recognition_withdrawn) != (next_authorized, next_withdrawn):
            recognition.public_recognition_authorized = next_authorized
            recognition.recognition_withdrawn = next_withdrawn
            recognition.revision += 1
            recognition.save(update_fields=["public_recognition_authorized", "recognition_withdrawn", "revision"])

    arrangement.publication_authorized = authorized
    arrangement.updated_by = actor
    arrangement.revision += 1
    arrangement.save(update_fields=["publication_authorized", "updated_by", "revision", "updated_at"])
    operation = (
        "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED"
        if authorized else "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_WITHDRAWN"
    )
    _audit(
        entity_type="SponsorshipArrangement", entity_id=arrangement.pk, actor=actor,
        operation=operation, request=request,
        fields={"public_recognition_authorized", "recognition_withdrawn"},
        sponsor_id=sponsor.pk, arrangement_id=arrangement.pk,
        recognition_count=len(recognitions), justification_provided=True,
    )
    return arrangement, recognitions, operation


@transaction.atomic
def amend_arrangement(*, arrangement_id, actor, expected_revision, request=None, **values):
    _require_manager(actor)
    reference = SponsorshipArrangement.objects.get(pk=arrangement_id)
    target = _lock_target(scope=reference.scope, event_id=reference.event_id, event_series_id=reference.event_series_id)
    sponsor = _lock_sponsor(reference.sponsor_id)
    arrangement = _lock_arrangement(arrangement_id)
    _require_revision(arrangement, expected_revision)
    if arrangement.status != ArrangementStatus.CONFIRMED:
        raise ValidationError({"status": "Only confirmed arrangements can be amended."})
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors cannot be amended."})
    reason = str(values.pop("reason", "")).strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required when recording an amendment."})
    changed_values = {}
    for field, value in values.items():
        previous = getattr(arrangement, field)
        if previous != value:
            changed_values[field] = (previous, value)
    if not changed_values:
        raise ValidationError({"changes": "The amendment must change at least one arrangement field."})
    for field, (_, value) in changed_values.items():
        setattr(arrangement, field, value)
    fields = set(changed_values)
    changes = {
        field: {"from": _audit_value(previous), "to": _audit_value(value)}
        for field, (previous, value) in changed_values.items()
    }
    # Approved amendments may reduce a confirmed financial arrangement to zero.
    arrangement._allow_zero_confirmed_amount = True
    _save_arrangement(arrangement, actor=actor, fields=fields)
    _audit(entity_type="SponsorshipArrangement", entity_id=arrangement.pk, actor=actor,
           operation="SPONSOR_ARRANGEMENT_AMENDED", request=request, fields=fields,
           changes=changes, reason=reason, sponsor_id=arrangement.sponsor_id)
    return arrangement


@transaction.atomic
def close_arrangement(*, arrangement_id, actor, expected_revision, action, reason, request=None):
    _require_manager(actor)
    if action not in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED}:
        raise ValidationError({"action": "Choose terminate or cancel."})
    if not str(reason or "").strip():
        raise ValidationError({"reason": "A reason is required."})
    arrangement = _lock_arrangement(arrangement_id)
    _require_revision(arrangement, expected_revision)
    if arrangement.status in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED}:
        raise ValidationError({"status": "The arrangement is already closed."})
    if action == ArrangementStatus.TERMINATED and arrangement.status != ArrangementStatus.CONFIRMED:
        raise ValidationError({"status": "Only confirmed arrangements can be terminated."})
    previous_status = arrangement.status
    arrangement.status = action
    _save_arrangement(arrangement, actor=actor, fields={"status"})
    _audit(entity_type="SponsorshipArrangement", entity_id=arrangement.pk, actor=actor,
           operation=f"SPONSOR_ARRANGEMENT_{action}", request=request, fields={"status", "reason"},
           changes={"status": {"from": previous_status, "to": arrangement.status}},
           reason=str(reason).strip(), status_before=previous_status, status_after=arrangement.status,
           sponsor_id=arrangement.sponsor_id)
    return arrangement


@transaction.atomic
def renew_arrangement(*, arrangement_id, actor, expected_revision, reason, request=None, **overrides):
    _require_manager(actor)
    reference = SponsorshipArrangement.objects.only(
        "pk", "scope", "event_id", "event_series_id", "sponsor_id"
    ).get(pk=arrangement_id)
    _lock_target(scope=reference.scope, event_id=reference.event_id, event_series_id=reference.event_series_id)
    sponsor = _lock_sponsor(reference.sponsor_id, allow_archived=True)
    source = _lock_arrangement(arrangement_id)
    _require_revision(source, expected_revision)
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors cannot be renewed."})
    if not renewal_available(source, sponsor=sponsor):
        raise ValidationError({"status": "Only active or ended confirmed arrangements can be renewed."})
    if not str(reason or "").strip():
        raise ValidationError({"reason": "A reason is required when recording a renewal."})
    values = {
        "scope": source.scope,
        "event": source.event,
        "event_series": source.event_series,
        "contribution_type": source.contribution_type,
        "agreement_summary": source.agreement_summary,
        "agreed_amount": source.agreed_amount,
        "received_amount": Decimal("0.00"),
        "payment_due_date": source.payment_due_date,
        "start_date": None,
        "end_date": None,
        "publication_authorized": False,
    }
    values.update(overrides)
    values["received_amount"] = Decimal("0.00")
    values["publication_authorized"] = False
    values.pop("event_id", None)
    values.pop("event_series_id", None)
    renewal = SponsorshipArrangement(
        sponsor=source.sponsor,
        created_by=actor,
        updated_by=actor,
        **values,
    )
    renewal.full_clean()
    renewal.save()
    _audit(entity_type="SponsorshipArrangement", entity_id=renewal.pk, actor=actor,
           operation="SPONSOR_ARRANGEMENT_RENEWED", request=request,
           fields=set(overrides) | {"renewal_of", "reason"}, reason=str(reason).strip(), sponsor_id=source.sponsor_id,
           arrangement_id=renewal.pk, renewed_from_arrangement_id=source.pk)
    return renewal


def _child_model(kind):
    if kind == "contribution":
        return SponsorshipContribution, "SponsorshipContribution"
    if kind == "commitment":
        return ElevateCommitment, "ElevateCommitment"
    raise ValueError("Unsupported arrangement child kind")


@transaction.atomic
def create_child(*, arrangement_id, kind, actor, expected_revision, request=None, **values):
    _require_manager(actor)
    arrangement = _lock_arrangement(arrangement_id)
    _require_revision(arrangement, expected_revision)
    if arrangement.sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors cannot receive new obligations."})
    if arrangement.status in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED} or arrangement.effective_status == "ENDED":
        raise ValidationError({"status": "Ended or closed arrangements cannot receive new obligations."})
    model, entity_type = _child_model(kind)
    child = model(arrangement=arrangement, **values)
    child.full_clean()
    child.save()
    arrangement.updated_by = actor
    arrangement.revision += 1
    arrangement.save(update_fields=["updated_by", "revision", "updated_at"])
    _audit(entity_type=entity_type, entity_id=child.pk, actor=actor,
           operation=f"SPONSOR_ARRANGEMENT_{kind.upper()}_CREATED", request=request,
           fields=values.keys(), sponsor_id=arrangement.sponsor_id, arrangement_id=arrangement.pk)
    return child


@transaction.atomic
def update_child(*, arrangement_id, child_id, kind, actor, expected_revision,
                 expected_arrangement_revision=None, request=None, **values):
    _require_manager(actor)
    arrangement = _lock_arrangement(arrangement_id)
    if expected_arrangement_revision is not None:
        _require_revision(arrangement, expected_arrangement_revision, "expected_arrangement_revision")
    model, entity_type = _child_model(kind)
    try:
        child = model.objects.select_for_update().get(pk=child_id, arrangement_id=arrangement.pk)
    except model.DoesNotExist as exc:
        raise ValidationError({kind: "The child record does not belong to this arrangement."}) from exc
    _require_revision(child, expected_revision)
    historical_only = arrangement.sponsor.is_archived or arrangement.status in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED} or arrangement.effective_status == "ENDED"
    if historical_only and set(values) - {"status"}:
        raise ValidationError({"status": "Only fulfilment status updates are permitted for historical obligations."})
    for field, value in values.items():
        setattr(child, field, value)
    if values:
        child.revision += 1
        child.full_clean()
        child.save(update_fields=sorted(set(values) | {"revision", "updated_at"}))
        arrangement.updated_by = actor
        arrangement.revision += 1
        arrangement.save(update_fields=["updated_by", "revision", "updated_at"])
        _audit(entity_type=entity_type, entity_id=child.pk, actor=actor,
               operation=f"SPONSOR_ARRANGEMENT_{kind.upper()}_UPDATED", request=request,
               fields=values.keys(), sponsor_id=arrangement.sponsor_id, arrangement_id=arrangement.pk)
    return child
