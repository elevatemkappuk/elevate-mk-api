"""Transactional Sponsor recognition resolution and Event completion capture."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from zoneinfo import ZoneInfo

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Event, EventPublicationSchedule, EventSeries
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability
from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    EventRecognitionSuppression,
    EventSponsorRecognitionSnapshot,
    EventSponsorshipExclusion,
    HistoricalEventSponsorRecognition,
    HistoricalEventSponsorshipSource,
    HistoricalSourceProvenance,
    Sponsor,
    SponsorBranding,
    SponsorshipArrangement,
)
from sponsors.services import can_archive, can_manage


def _event_local_date(event):
    return timezone.localtime(event.start_at, timezone=ZoneInfo(event.timezone)).date()


def _arrangement_authorized_at(arrangement, cutoff):
    """Resolve arrangement recognition state at a historical cutoff."""
    change = AuditEvent.objects.filter(
        entity_type="SponsorshipArrangement",
        entity_id=str(arrangement.pk),
        metadata__operation__in=(
            "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED",
            "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_WITHDRAWN",
        ),
        occurred_at__lte=cutoff,
    ).order_by("-occurred_at", "-id").values("metadata").first()
    if change:
        return change["metadata"].get("operation") == "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED"
    # Existing records created before the dedicated workflow have no
    # recognition audit event. A value already present at the cutoff remains
    # usable; a later update must not be projected backwards.
    return bool(arrangement.publication_authorized and arrangement.updated_at <= cutoff)


_ARRANGEMENT_MUTATIONS = {
    "SPONSOR_ARRANGEMENT_CREATED",
    "SPONSOR_ARRANGEMENT_DRAFT_UPDATED",
    "SPONSOR_ARRANGEMENT_CONFIRMED",
    "SPONSOR_ARRANGEMENT_AMENDED",
    "SPONSOR_ARRANGEMENT_TERMINATED",
    "SPONSOR_ARRANGEMENT_CANCELLED",
    "SPONSOR_ARRANGEMENT_RENEWED",
}
_SAFE_POST_CUTOFF_LIFECYCLE_CHANGES = {
    "SPONSOR_ARRANGEMENT_TERMINATED",
    "SPONSOR_ARRANGEMENT_CANCELLED",
}
_CHILD_MUTATIONS = {
    "SPONSOR_ARRANGEMENT_CONTRIBUTION_CREATED",
    "SPONSOR_ARRANGEMENT_CONTRIBUTION_UPDATED",
    "SPONSOR_ARRANGEMENT_COMMITMENT_CREATED",
    "SPONSOR_ARRANGEMENT_COMMITMENT_UPDATED",
    "SPONSOR_AGREEMENT_DOCUMENT_UPLOADED",
    "SPONSOR_AGREEMENT_DOCUMENT_UPDATED",
    "SPONSOR_AGREEMENT_DOCUMENT_METADATA_UPDATED",
    "SPONSOR_AGREEMENT_DOCUMENT_REPLACED",
    "SPONSOR_AGREEMENT_DOCUMENT_REMOVED",
    "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_AUTHORIZED",
    "SPONSOR_ARRANGEMENT_PUBLIC_RECOGNITION_WITHDRAWN",
}


def _historical_arrangement_revision(arrangement, cutoff):
    """Resolve the source revision without projecting a later revision back."""
    rows = AuditEvent.objects.filter(
        occurred_at__gt=cutoff,
    ).filter(
        Q(entity_type="SponsorshipArrangement", entity_id=str(arrangement.pk))
        | Q(metadata__arrangement_id=arrangement.pk)
    ).values("metadata")
    revision_mutations = 0
    for row in rows:
        operation = (row["metadata"] or {}).get("operation")
        if operation in _ARRANGEMENT_MUTATIONS or operation in _CHILD_MUTATIONS:
            revision_mutations += 1
    historical_revision = arrangement.revision - revision_mutations
    if historical_revision < 1:
        raise ValidationError({
            "historical_recognition":
            "Reliable historical arrangement revision facts are unavailable for this Event."
        })
    return historical_revision


def _historical_arrangement_state(arrangement, cutoff):
    """Return whether commercial eligibility is evidenced at ``cutoff``.

    Arrangement audit history does not contain full before/after snapshots.
    Therefore later commercial edits are treated as unavailable evidence,
    rather than projecting today's fields backwards. A later termination or
    cancellation is safe to resolve because it does not change the prior
    confirmed relationship or its agreed dates.
    """
    if arrangement.created_at > cutoff:
        return False
    rows = list(
        AuditEvent.objects.filter(
            entity_type="SponsorshipArrangement",
            entity_id=str(arrangement.pk),
            metadata__operation__in=_ARRANGEMENT_MUTATIONS,
        ).order_by("occurred_at", "id").values("occurred_at", "metadata")
    )
    before = [row for row in rows if row["occurred_at"] <= cutoff]
    after = [row for row in rows if row["occurred_at"] > cutoff]
    for row in after:
        operation = (row["metadata"] or {}).get("operation")
        if operation not in _SAFE_POST_CUTOFF_LIFECYCLE_CHANGES:
            if operation == "SPONSOR_ARRANGEMENT_CONFIRMED":
                return False
            raise ValidationError({
                "historical_recognition":
                "Reliable historical sponsorship facts are unavailable for this Event. "
                "Complete the Event after an authorised historical correction or reconciliation."
            })
    if before:
        state = None
        for row in before:
            operation = (row["metadata"] or {}).get("operation")
            if operation == "SPONSOR_ARRANGEMENT_CONFIRMED":
                state = ArrangementStatus.CONFIRMED
            elif operation in {"SPONSOR_ARRANGEMENT_TERMINATED", "SPONSOR_ARRANGEMENT_CANCELLED"}:
                state = operation.rsplit("_", 1)[-1]
        if state != ArrangementStatus.CONFIRMED:
            return False
    elif arrangement.updated_at > cutoff:
        # No trusted historical operation explains the later update.
        raise ValidationError({
            "historical_recognition":
            "Reliable historical sponsorship facts are unavailable for this Event. "
            "Complete the Event after an authorised historical correction or reconciliation."
        })
    elif arrangement.status != ArrangementStatus.CONFIRMED:
        return False
    if any((row["metadata"] or {}).get("operation") == "SPONSOR_ARRANGEMENT_CONFIRMED" for row in after):
        return False
    return True


def _historical_relation_active(model, *, event, arrangement, cutoff):
    relation = model.objects.filter(event=event, arrangement=arrangement).first()
    if relation is None or relation.created_at > cutoff:
        return False
    if relation.updated_at <= cutoff:
        return bool(relation.is_active)
    row = AuditEvent.objects.filter(
        entity_type=model.__name__,
        entity_id=str(relation.pk),
        occurred_at__lte=cutoff,
    ).order_by("-occurred_at", "-id").values("metadata").first()
    if row is None:
        raise ValidationError({
            "historical_recognition":
            "Reliable historical recognition controls are unavailable for this Event."
        })
    return bool((row["metadata"] or {}).get("active", False))


def _historical_sponsor_identity(sponsor, cutoff):
    """Return current identity only when no later identity evidence is needed."""
    if sponsor.created_at > cutoff:
        return None
    if AuditEvent.objects.filter(
        entity_type="Sponsor", entity_id=str(sponsor.pk), occurred_at__gt=cutoff
    ).exists():
        raise ValidationError({
            "historical_recognition":
            "Reliable historical Sponsor identity facts are unavailable for this Event."
        })
    branding = None
    for candidate in SponsorBranding.objects.filter(
        sponsor=sponsor, created_at__lte=cutoff
    ).order_by("-created_at", "-id"):
        before = AuditEvent.objects.filter(
            entity_type="SponsorBranding", entity_id=str(candidate.pk), occurred_at__lte=cutoff
        ).order_by("-occurred_at", "-id").values("metadata").first()
        if before:
            operation = (before["metadata"] or {}).get("operation")
            active_at_cutoff = operation != "SPONSOR_BRANDING_REMOVED"
        elif candidate.updated_at <= cutoff:
            active_at_cutoff = candidate.is_active
        else:
            raise ValidationError({
                "historical_recognition":
                "Reliable historical Sponsor branding facts are unavailable for this Event."
            })
        if active_at_cutoff:
            branding = candidate
            break
    return branding


def resolve_event_recognition(event, *, lock=False, cutoff=None, historical=False):
    """Resolve eligible arrangements using the Event's local scheduled date.

    This is intentionally read-only. It does not expose financial or private
    Sponsor fields and does not infer recognition from current date-derived
    arrangement status.
    """
    cutoff = cutoff or timezone.now()
    local_date = _event_local_date(event)
    manager = SponsorshipArrangement.objects.select_for_update() if lock else SponsorshipArrangement.objects
    arrangements = manager.select_related("sponsor").filter(
        Q(scope=ArrangementScope.EVENT, event_id=event.pk)
        | Q(scope=ArrangementScope.EVENT_SERIES, event_series_id=event.series_id)
    )
    if not historical:
        arrangements = arrangements.filter(start_date__lte=local_date).filter(
            Q(end_date__isnull=True) | Q(end_date__gte=local_date)
        )
    if not historical:
        arrangements = arrangements.exclude(sponsor__is_archived=True)
    arrangements = arrangements.order_by("sponsor_id", "id")
    exclusion_manager = EventSponsorshipExclusion.objects.select_for_update() if lock else EventSponsorshipExclusion.objects
    suppression_manager = EventRecognitionSuppression.objects.select_for_update() if lock else EventRecognitionSuppression.objects
    excluded = set(exclusion_manager.filter(event=event, is_active=True).values_list("arrangement_id", flat=True))
    suppressed = set(suppression_manager.filter(event=event, is_active=True).values_list("arrangement_id", flat=True))
    resolved = {}
    for arrangement in arrangements:
        if historical:
            if not _historical_arrangement_state(arrangement, cutoff):
                continue
            arrangement._historical_revision = _historical_arrangement_revision(arrangement, cutoff)
            if arrangement.start_date and arrangement.start_date > local_date:
                continue
            if arrangement.end_date and arrangement.end_date < local_date:
                continue
        elif arrangement.status != ArrangementStatus.CONFIRMED:
            continue
        if not historical and arrangement.pk in excluded:
            continue
        if historical and _historical_relation_active(
            EventSponsorshipExclusion, event=event, arrangement=arrangement, cutoff=cutoff
        ):
            continue
        row = resolved.setdefault(arrangement.sponsor_id, {"sponsor": arrangement.sponsor, "arrangements": [], "suppressed": False})
        row["arrangements"].append(arrangement)
        row["suppressed"] = row["suppressed"] or (
            _historical_relation_active(EventRecognitionSuppression, event=event, arrangement=arrangement, cutoff=cutoff)
            if historical else arrangement.pk in suppressed
        )
    return list(resolved.values())


def _require_manager(actor):
    if not can_manage(actor):
        raise PermissionDenied("Sponsor management is required.")


def _require_admin(actor):
    if not can_archive(actor):
        raise PermissionDenied("CRM administrator access is required.")


def _require_reason(reason, field="reason"):
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError({field: "A justification is required."})
    return reason


def _historical_recognition_status(*, public_recognition_authorized, recognition_withdrawn):
    if public_recognition_authorized and recognition_withdrawn:
        raise ValidationError({"changes": "Historical recognition cannot be both authorised and withdrawn."})
    if recognition_withdrawn:
        return "WITHDRAWN"
    if public_recognition_authorized:
        return "AUTHORISED"
    return "PRIVATE"


def _event_arrangement_context(event_id, arrangement_id, *, require_inherited):
    try:
        event_ref = Event.objects.only("pk", "series_id").get(pk=event_id)
        arrangement_ref = SponsorshipArrangement.objects.only("pk", "scope", "event_id", "event_series_id", "sponsor_id").get(pk=arrangement_id)
    except (Event.DoesNotExist, SponsorshipArrangement.DoesNotExist) as exc:
        raise ValidationError({"resource": "The requested Event or arrangement does not exist."}) from exc
    is_inherited = arrangement_ref.scope == ArrangementScope.EVENT_SERIES and arrangement_ref.event_series_id == event_ref.series_id and event_ref.series_id is not None
    is_direct = arrangement_ref.scope == ArrangementScope.EVENT and arrangement_ref.event_id == event_ref.pk
    if require_inherited and not is_inherited:
        raise ValidationError({"arrangement": "The arrangement is not inherited by this Event."})
    if not require_inherited and not (is_direct or is_inherited):
        raise ValidationError({"arrangement": "The arrangement is not associated with this Event."})
    if event_ref.series_id:
        EventSeries.objects.select_for_update().get(pk=event_ref.series_id)
    event = Event.objects.select_for_update().get(pk=event_id)
    Sponsor.objects.select_for_update().get(pk=arrangement_ref.sponsor_id)
    arrangement = SponsorshipArrangement.objects.select_for_update().get(pk=arrangement_id)
    return event, arrangement


@transaction.atomic
def set_inheritance_exclusion(*, event_id, arrangement_id, actor, expected_revision, reason, active=True, request=None):
    _require_manager(actor)
    reason = _require_reason(reason)
    event, arrangement = _event_arrangement_context(event_id, arrangement_id, require_inherited=True)
    exclusion = EventSponsorshipExclusion.objects.select_for_update().filter(event=event, arrangement=arrangement).first()
    previous_active = exclusion.is_active if exclusion is not None else False
    if exclusion is None and not active:
        raise ValidationError({"exclusion": "No excluded relationship exists to restore."})
    if exclusion is None:
        exclusion = EventSponsorshipExclusion.objects.create(event=event, arrangement=arrangement, reason=reason, is_active=True)
        created = True
    else:
        created = False
    if not created:
        if expected_revision != exclusion.revision:
            raise ValidationError({"expected_revision": "The exclusion changed; refresh and retry."})
        exclusion.reason = reason
        exclusion.is_active = bool(active)
        exclusion.revision += 1
        exclusion.save(update_fields=["reason", "is_active", "revision", "updated_at"])
    record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor,
                       entity_type="EventSponsorshipExclusion", entity_id=exclusion.pk,
                       metadata={"operation": "INHERITANCE_EXCLUSION_UPDATED", "event_id": event.pk,
                                 "arrangement_id": arrangement.pk, "active": exclusion.is_active,
                                 "reason": reason, "status_before": "EXCLUDED" if previous_active else "INCLUDED",
                                 "status_after": "EXCLUDED" if exclusion.is_active else "INCLUDED"}, request_id=getattr(request, "request_id", None))
    return exclusion


@transaction.atomic
def set_recognition_suppression(*, event_id, arrangement_id, actor, expected_revision, reason, active=True, request=None):
    _require_manager(actor)
    reason = _require_reason(reason)
    event, arrangement = _event_arrangement_context(event_id, arrangement_id, require_inherited=False)
    suppression = EventRecognitionSuppression.objects.select_for_update().filter(event=event, arrangement=arrangement).first()
    previous_active = suppression.is_active if suppression is not None else False
    if suppression is None and not active:
        raise ValidationError({"suppression": "No suppressed relationship exists to restore."})
    if suppression is None:
        suppression = EventRecognitionSuppression.objects.create(event=event, arrangement=arrangement, reason=reason, is_active=True)
        created = True
    else:
        created = False
    if not created:
        if expected_revision != suppression.revision:
            raise ValidationError({"expected_revision": "The suppression changed; refresh and retry."})
        suppression.reason = reason
        suppression.is_active = bool(active)
        suppression.revision += 1
        suppression.save(update_fields=["reason", "is_active", "revision", "updated_at"])
    record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor,
                       entity_type="EventRecognitionSuppression", entity_id=suppression.pk,
                       metadata={"operation": "RECOGNITION_SUPPRESSION_UPDATED", "event_id": event.pk,
                                 "arrangement_id": arrangement.pk, "active": suppression.is_active,
                                 "reason": reason, "status_before": "HIDDEN" if previous_active else "VISIBLE",
                                 "status_after": "HIDDEN" if suppression.is_active else "VISIBLE"}, request_id=getattr(request, "request_id", None))
    return suppression


@transaction.atomic
def update_historical_recognition(*, recognition_id, actor, expected_revision, justification,
                                  public_recognition_authorized=None, recognition_withdrawn=None, request=None):
    _require_admin(actor)
    justification = _require_reason(justification, "justification")
    recognition = HistoricalEventSponsorRecognition.objects.select_for_update().select_related("event", "snapshot").get(pk=recognition_id)
    if expected_revision != recognition.revision:
        raise ValidationError({"expected_revision": "The historical recognition changed; refresh and retry."})
    if not recognition.snapshot_id or recognition.snapshot.event_id != recognition.event_id:
        raise ValidationError({"recognition": "The historical relationship is invalid."})
    if public_recognition_authorized is None and recognition_withdrawn is None:
        raise ValidationError({"changes": "At least one historical field must be supplied."})
    previous_authorized = recognition.public_recognition_authorized
    previous_withdrawn = recognition.recognition_withdrawn
    if public_recognition_authorized is not None:
        recognition.public_recognition_authorized = bool(public_recognition_authorized)
    if recognition_withdrawn is not None:
        recognition.recognition_withdrawn = bool(recognition_withdrawn)
    previous_status = _historical_recognition_status(
        public_recognition_authorized=previous_authorized,
        recognition_withdrawn=previous_withdrawn,
    )
    resulting_status = _historical_recognition_status(
        public_recognition_authorized=recognition.public_recognition_authorized,
        recognition_withdrawn=recognition.recognition_withdrawn,
    )
    if resulting_status == previous_status:
        raise ValidationError({"changes": "The correction must change the historical recognition status."})
    if previous_status == "PRIVATE" and resulting_status == "WITHDRAWN":
        raise ValidationError({"recognition_withdrawn": "Use the dedicated withdrawal workflow for public recognition."})
    if previous_status in ("PRIVATE", "WITHDRAWN") and resulting_status == "AUTHORISED":
        raise ValidationError({"public_recognition_authorized": "Use the dedicated retrospective authorisation workflow for public recognition."})
    if previous_status == "AUTHORISED" and resulting_status == "WITHDRAWN":
        raise ValidationError({"recognition_withdrawn": "Use the dedicated withdrawal workflow for public recognition."})
    recognition.corrected_at = timezone.now()
    recognition.corrected_by = actor
    recognition.correction_reason = justification
    recognition.revision += 1
    recognition.save(update_fields=["public_recognition_authorized", "recognition_withdrawn", "corrected_at", "corrected_by", "correction_reason", "revision"])
    record_audit_event(action=AuditEvent.Action.EVENT_UPDATED, actor_user=actor,
                       entity_type="HistoricalEventSponsorRecognition", entity_id=recognition.pk,
                       metadata={"operation": "HISTORICAL_RECOGNITION_CORRECTED", "justification": justification,
                                 "event_id": recognition.event_id, "arrangement_id": recognition.source_arrangements.first().arrangement_id if recognition.source_arrangements.exists() else None,
                                 "status_before": previous_status,
                                 "status_after": resulting_status},
                       request_id=getattr(request, "request_id", None))
    return recognition


@transaction.atomic
def retrospectively_authorize_recognition(*, recognition_id, actor, expected_revision, justification,
                                          authorize=True, request=None):
    """Authorize or withdraw an existing evidence-backed historical projection.

    This deliberately does not reconstruct history from current Sponsor data.
    The historical row, snapshot facts and source arrangements must already
    exist and remain internally consistent.
    """
    _require_manager(actor)
    justification = _require_reason(justification, "justification")
    recognition = HistoricalEventSponsorRecognition.objects.select_for_update().select_related("event", "snapshot").get(pk=recognition_id)
    if expected_revision != recognition.revision:
        raise ValidationError({"expected_revision": "The historical recognition changed; refresh and retry."})
    if recognition.event.is_archived or recognition.event.status == Event.Status.CANCELLED:
        raise ValidationError({"event": "Recognition cannot be published for an archived or cancelled Event."})
    if not recognition.snapshot_id or not recognition.historical_display_name.strip():
        raise ValidationError({"recognition": "Reliable historical facts are unavailable; retrospective publication is rejected."})
    if not recognition.source_arrangements.exists():
        raise ValidationError({"recognition": "Historical source provenance is unavailable; retrospective publication is rejected."})
    previous_status = "WITHDRAWN" if recognition.recognition_withdrawn else "AUTHORISED" if recognition.public_recognition_authorized else "PRIVATE"
    recognition.public_recognition_authorized = bool(authorize)
    recognition.recognition_withdrawn = not bool(authorize)
    recognition.revision += 1
    recognition.save(update_fields=["public_recognition_authorized", "recognition_withdrawn", "revision"])
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="HistoricalEventSponsorRecognition",
        entity_id=recognition.pk,
        metadata={
            "operation": "HISTORICAL_RECOGNITION_PUBLISHED" if authorize else "HISTORICAL_RECOGNITION_WITHDRAWN",
            "justification": justification,
            "snapshot_id": recognition.snapshot_id,
            "event_id": recognition.event_id,
            "arrangement_id": recognition.source_arrangements.first().arrangement_id if recognition.source_arrangements.exists() else None,
            "status_before": previous_status,
            "status_after": "AUTHORISED" if authorize else "WITHDRAWN",
        },
        request_id=getattr(request, "request_id", None),
    )
    return recognition


@transaction.atomic
def complete_event(*, event, actor, confirm_completion, justification, actual_end_at=None, request=None):
    if not getattr(actor, "is_authenticated", False) or not user_has_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request):
        raise PermissionDenied("The Events edit capability is required.")
    if not confirm_completion:
        raise ValidationError({"confirm_completion": "Explicit completion confirmation is required."})
    justification = str(justification or "").strip()
    if not justification:
        raise ValidationError({"justification": "A completion justification is required."})
    # Series is the parent coordination lock for inherited arrangements.
    if event.series_id:
        EventSeries.objects.select_for_update().get(pk=event.series_id)
    locked = Event.objects.select_for_update().get(pk=event.pk)
    if locked.status == Event.Status.COMPLETED and EventSponsorRecognitionSnapshot.objects.filter(event=locked).exists():
        return locked
    if locked.is_archived:
        raise ValidationError({"event": "Archived Events cannot be completed."})
    if locked.status != Event.Status.SCHEDULED and locked.status != Event.Status.COMPLETED:
        raise ValidationError({"event": "Only scheduled Events can be completed."})
    now = timezone.now()
    if locked.end_at is not None and actual_end_at is not None:
        raise ValidationError({
            "actual_end_at":
            "This Event already has a scheduled end time; complete it using the stored Event end."
        })
    if locked.end_at is None and actual_end_at is None:
        raise ValidationError({
            "actual_end_at":
            "Enter the validated actual end time before completing an Event without a scheduled end."
        })
    effective_end = locked.end_at or actual_end_at
    if timezone.is_naive(effective_end) or effective_end <= locked.start_at or effective_end > now:
        raise ValidationError({"actual_end_at": "The completion time must be after the start and no later than now."})
    if locked.end_at is None:
        locked.end_at = effective_end
    locked.status = Event.Status.COMPLETED
    locked.completed_at = now
    locked.completed_by = actor
    locked.updated_by = actor
    locked.full_clean()
    locked.save(update_fields=["status", "end_at", "completed_at", "completed_by", "updated_by", "updated_at"])

    # Completion owns the Event-first publication lock. No pending worker
    # action may execute against a finalized Event.
    for schedule in locked.publication_schedules.select_for_update().filter(
        status=EventPublicationSchedule.Status.PENDING
    ):
        schedule.status = "CANCELLED"
        schedule.save(update_fields=["status", "updated_at"])
        record_audit_event(
            action=AuditEvent.Action.EVENT_PUBLICATION_CANCELLED,
            actor_user=actor,
            entity_type="EventPublicationSchedule",
            entity_id=schedule.pk,
            metadata={"event_id": locked.pk, "operation": "COMPLETION_AUTO_CANCEL"},
            request_id=getattr(request, "request_id", None),
        )
    if locked.publication_status == Event.PublicationStatus.SCHEDULED:
        locked.publication_status = Event.PublicationStatus.UNPUBLISHED
        locked.publication_at = None
        locked.save(update_fields=["publication_status", "publication_at", "updated_at"])

    # Lock the complete Sponsor coordination set. This also serializes
    # organization-wide arrangement creation/confirmation, which has no
    # Event FK on which the completion transaction could otherwise lock.
    sponsors = {s.pk: s for s in Sponsor.objects.select_for_update().order_by("pk")}
    cutoff = effective_end
    resolved = resolve_event_recognition(locked, lock=True, cutoff=cutoff, historical=True)
    snapshot, created = EventSponsorRecognitionSnapshot.objects.select_for_update().get_or_create(
        event=locked,
        defaults={
            "historical_cutoff_at": cutoff,
            "source_event_start_at": locked.start_at,
            "source_event_end_at": locked.end_at,
            "source_event_status": locked.status,
            "source_event_updated_at": locked.updated_at,
            "capture_reason": "COMPLETION",
            "historical_facts": {
                "justification": justification,
                "completion_actor_id": actor.pk if actor else None,
                "cutoff_basis": "STORED_EVENT_END" if locked.end_at == effective_end and actual_end_at is None else "VALIDATED_ACTUAL_END",
                "completion_recorded_at": now.isoformat(),
            },
        },
    )
    if not created:
        return locked
    for order, row in enumerate(resolved, start=1):
        sponsor = sponsors.get(row["sponsor"].pk, row["sponsor"])
        branding = _historical_sponsor_identity(sponsor, cutoff)
        recognition = HistoricalEventSponsorRecognition.objects.create(
            snapshot=snapshot,
            event=locked,
            sponsor=sponsor,
            historical_display_name=sponsor.display_name,
            # Keep the historical media reference opaque; raw storage keys are
            # never copied into historical projections.
            historical_branding_storage_object_key=f"sponsor-branding:{branding.pk}" if branding else "",
            recognition_order=order,
            public_recognition_authorized=any(_arrangement_authorized_at(a, cutoff) for a in row["arrangements"]) and not row["suppressed"],
            recognition_withdrawn=row["suppressed"],
            effective_at=cutoff,
        )
        for arrangement in row["arrangements"]:
            HistoricalEventSponsorshipSource.objects.create(
                recognition=recognition,
                arrangement=arrangement,
                provenance=HistoricalSourceProvenance.DIRECT if arrangement.scope == ArrangementScope.EVENT else HistoricalSourceProvenance.INHERITED,
                source_revision=getattr(arrangement, "_historical_revision", arrangement.revision),
            )
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="Event",
        entity_id=locked.pk,
        metadata={"operation": "EVENT_COMPLETED", "justification": justification, "snapshot_id": snapshot.pk},
        request_id=getattr(request, "request_id", None),
    )
    return locked
