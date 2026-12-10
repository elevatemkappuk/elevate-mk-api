import hashlib
import logging
import re
from urllib.parse import urlsplit

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from sponsors.models import ArrangementStatus, Sponsor, SponsorType
from staff_access.models import StaffRole
from staff_access.permissions import get_active_staff_role_codes_for_user

logger = logging.getLogger(__name__)
DUPLICATE_SALT = "sponsors.duplicate-confirmation"


def record_sponsor_denial(*, request, operation, sponsor_id=None, reason_code="CAPABILITY_REQUIRED"):
    """Persist a privacy-safe denial outside the denied mutation transaction."""
    if getattr(request, "_sponsor_denial_audited", False):
        return
    actor = getattr(request, "user", None)
    if not getattr(actor, "is_authenticated", False):
        return
    setattr(request, "_sponsor_denial_audited", True)
    safe_id = None if sponsor_id in (None, "") else hashlib.sha256(f"sponsor:{sponsor_id}".encode()).hexdigest()[:24]
    try:
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor,
            entity_type="SponsorAuthorization",
            entity_id=safe_id,
            metadata={
                "event_type": "SPONSOR_AUTHORIZATION_DENIED",
                "operation": operation,
                "outcome": "DENIED",
                "reason_code": reason_code,
            },
            audit_domain=AuditEvent.Domain.OPERATIONAL,
            request_id=getattr(request, "request_id", None),
        )
    except Exception:
        # A denial must never become an authorization grant when audit storage is unavailable.
        logger.exception("Unable to persist Sponsor authorization-denial audit event.")


def is_crm_user(user):
    return bool(get_active_staff_role_codes_for_user(user))


def can_manage(user):
    return bool(set(get_active_staff_role_codes_for_user(user)) & {StaffRole.CRM_ADMIN, StaffRole.CRM_MANAGER})


def can_archive(user):
    return StaffRole.CRM_ADMIN in get_active_staff_role_codes_for_user(user)


def private_projection(user):
    return can_manage(user)


def _norm(value):
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _phone(value):
    return re.sub(r"[^0-9+]", "", str(value or ""))


def _domain(value):
    parsed = urlsplit(str(value or "").strip().casefold())
    return (parsed.hostname or "").removeprefix("www.")


def duplicate_payload(values):
    return {
        "sponsor_type": values.get("sponsor_type"),
        "first_name": _norm(values.get("first_name")),
        "last_name": _norm(values.get("last_name")),
        "organization_name": _norm(values.get("organization_name")),
        "website_domain": _domain(values.get("website_url")),
        "individual_email": _norm(values.get("individual_email")),
        "individual_phone": _phone(values.get("individual_phone")),
        "organization_contact_email": _norm(values.get("organization_contact_email")),
    }


def find_duplicate_candidates(values, *, exclude_id=None):
    payload = duplicate_payload(values)
    queryset = Sponsor.objects.all()
    if exclude_id is not None:
        queryset = queryset.exclude(pk=exclude_id)
    matches = []
    for sponsor in queryset.order_by("organization_name", "last_name", "first_name", "id"):
        bases = []
        if payload["sponsor_type"] == SponsorType.ORGANIZATION and payload["organization_name"] and _norm(sponsor.organization_name) == payload["organization_name"]:
            bases.append("organization_name")
        if payload["sponsor_type"] == SponsorType.ORGANIZATION and payload["website_domain"] and _domain(sponsor.website_url) == payload["website_domain"]:
            bases.append("website_domain")
        if payload["sponsor_type"] == SponsorType.INDIVIDUAL:
            if payload["first_name"] and payload["last_name"] and _norm(sponsor.first_name) == payload["first_name"] and _norm(sponsor.last_name) == payload["last_name"]:
                bases.append("name")
            if payload["individual_email"] and _norm(sponsor.individual_email) == payload["individual_email"]:
                bases.append("individual_email")
            if payload["individual_phone"] and _phone(sponsor.individual_phone) == payload["individual_phone"]:
                bases.append("individual_phone")
        if payload["organization_contact_email"] and _norm(sponsor.organization_contact_email) == payload["organization_contact_email"]:
            bases.append("organization_email")
        if bases:
            matches.append((sponsor, sorted(set(bases))))
    token = signing.dumps({"payload": payload, "candidate_ids": [s.pk for s, _ in matches]}, salt=DUPLICATE_SALT)
    return matches, token


def duplicate_summaries(matches):
    return [{"id": sponsor.pk, "display_name": sponsor.display_name, "sponsor_type": sponsor.sponsor_type,
             "is_archived": sponsor.is_archived, "match_basis": bases} for sponsor, bases in matches]


def _verify_confirmation(token, values, matches):
    try:
        signed = signing.loads(token or "", salt=DUPLICATE_SALT, max_age=900)
    except signing.BadSignature:
        raise ValidationError({"confirm_distinct": "The duplicate review has expired; review candidates again."})
    if signed.get("payload") != duplicate_payload(values) or signed.get("candidate_ids") != [s.pk for s, _ in matches]:
        raise ValidationError({"confirm_distinct": "The duplicate review is stale; review candidates again."})


def _audit(*, action, sponsor, actor, request=None, changes=None, reason=None, status_before=None, status_after=None):
    metadata = {"operation": str(action), "outcome": "SUCCEEDED", "fields": sorted((changes or {}).keys())}
    if status_before is not None:
        metadata["status_before"] = str(status_before)
    if status_after is not None:
        metadata["status_after"] = str(status_after)
    if reason:
        metadata["reason"] = reason
        metadata["reason_provided"] = True
        metadata["justification_digest"] = hashlib.sha256(reason.encode()).hexdigest()
    return record_audit_event(action=action, actor_user=actor, entity_type="Sponsor", entity_id=sponsor.pk,
                              changes=changes or {}, metadata=metadata, request_id=getattr(request, "request_id", None))


def classification(sponsor):
    arrangements = list(sponsor.arrangements.all())
    if not arrangements:
        return "PROSPECTIVE"
    today = timezone.localdate()
    current = upcoming = False
    for arrangement in arrangements:
        if arrangement.status in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED}:
            continue
        if arrangement.status == ArrangementStatus.DRAFT and arrangement.start_date is None:
            continue
        if arrangement.start_date and arrangement.start_date > today:
            upcoming = True
        elif arrangement.start_date and (arrangement.end_date is None or arrangement.end_date >= today):
            current = True
    if current:
        return "CURRENT"
    if upcoming:
        return "UPCOMING"
    return "FORMER"


@transaction.atomic
def create_sponsor(*, actor, request=None, confirm_distinct=False, duplicate_confirmation=None, **values):
    if not can_manage(actor):
        raise PermissionDenied
    matches, _token = find_duplicate_candidates(values)
    if matches and not confirm_distinct:
        raise ValidationError({"duplicate_candidates": duplicate_summaries(matches)})
    if confirm_distinct:
        _verify_confirmation(duplicate_confirmation, values, matches)
    sponsor = Sponsor(created_by=actor, updated_by=actor, **values)
    sponsor.full_clean()
    sponsor.save()
    _audit(action=AuditEvent.Action.EVENT_CREATED, sponsor=sponsor, actor=actor, request=request)
    return sponsor


@transaction.atomic
def update_sponsor(*, sponsor, actor, expected_revision, request=None, confirm_distinct=False, duplicate_confirmation=None, **values):
    if not can_manage(actor):
        raise PermissionDenied
    locked = Sponsor.objects.select_for_update().get(pk=sponsor.pk)
    if locked.is_archived:
        raise ValidationError({"is_archived": "Restore the Sponsor before editing the profile."})
    if expected_revision != locked.revision:
        raise ValidationError({"expected_revision": "The Sponsor changed; refresh and retry."})
    duplicate_values = {field: getattr(locked, field) for field in (
        "sponsor_type", "first_name", "last_name", "organization_name", "individual_email",
        "individual_phone", "organization_contact_email",
        "website_url",
    )}
    duplicate_values.update(values)
    matches, _token = find_duplicate_candidates(duplicate_values, exclude_id=locked.pk)
    if matches and not confirm_distinct:
        raise ValidationError({"duplicate_candidates": duplicate_summaries(matches)})
    if confirm_distinct:
        _verify_confirmation(duplicate_confirmation, duplicate_values, matches)
    changes = {}
    for field, value in values.items():
        if getattr(locked, field) != value:
            changes[field] = {"changed": True}
            setattr(locked, field, value)
    if not changes:
        return locked
    locked.updated_by = actor
    locked.revision += 1
    locked.full_clean()
    locked.save()
    _audit(action=AuditEvent.Action.EVENT_UPDATED, sponsor=locked, actor=actor, request=request, changes=changes)
    return locked


@transaction.atomic
def change_lifecycle(*, sponsor, actor, expected_revision, action, justification, request=None):
    if not can_archive(actor):
        raise PermissionDenied
    locked = Sponsor.objects.select_for_update().get(pk=sponsor.pk)
    if expected_revision != locked.revision:
        raise ValidationError({"expected_revision": "The Sponsor changed; refresh and retry."})
    previous_status = "ARCHIVED" if locked.is_archived else "ACTIVE"
    if action == "archive":
        if locked.is_archived:
            raise ValidationError({"is_archived": "The Sponsor is already archived."})
        today = timezone.localdate()
        blocked = locked.arrangements.filter(
            Q(status=ArrangementStatus.DRAFT)
            | Q(status=ArrangementStatus.CONFIRMED, end_date__isnull=True)
            | Q(status=ArrangementStatus.CONFIRMED, end_date__gte=today)
        ).exists()
        if blocked:
            raise ValidationError({"is_archived": "The Sponsor has an agreement that must be completed or cancelled before archiving."})
        locked.is_archived = True
        audit_action = AuditEvent.Action.EVENT_ARCHIVED
    else:
        if not locked.is_archived:
            raise ValidationError({"is_archived": "The Sponsor is not archived."})
        locked.is_archived = False
        audit_action = AuditEvent.Action.EVENT_RESTORED
    locked.updated_by = actor
    locked.revision += 1
    locked.save(update_fields=["is_archived", "updated_by", "revision", "updated_at"])
    next_status = "ARCHIVED" if locked.is_archived else "ACTIVE"
    _audit(action=audit_action, sponsor=locked, actor=actor, request=request, reason=justification,
           changes={"is_archived": {"from": previous_status, "to": next_status}},
           status_before=previous_status, status_after=next_status)
    return locked

