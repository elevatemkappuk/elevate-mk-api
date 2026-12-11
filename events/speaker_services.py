import hashlib
import logging
import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.core import signing
from django.db import connection, transaction

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.models import Speaker, SpeakerSkill
from events.services import sanitize_description_html
from professional_profiles.models import Industry
from skills.models import Skill
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


logger = logging.getLogger(__name__)

PROFILE_FIELDS = frozenset({
    "first_name", "last_name", "professional_headline", "job_title",
    "company_or_organisation", "industry", "areas_of_expertise", "biography",
    "linkedin_url", "website_url",
})
TEXT_FIELDS = frozenset({
    "first_name", "last_name", "professional_headline", "job_title",
    "company_or_organisation", "biography", "linkedin_url", "website_url",
})
MAX_JUSTIFICATION_LENGTH = 4000
DUPLICATE_CONFIRMATION_SALT = "events.speaker-duplicate-confirmation"


def _require_capability(actor, capability, request=None):
    if not user_has_capability(actor, capability, request=request):
        raise PermissionDenied("You do not have the required capability.")


def _require_revision(speaker, expected_revision):
    if expected_revision in (None, ""):
        raise ValidationError({"expected_revision": "The current Speaker revision is required."})
    if isinstance(expected_revision, bool) or (isinstance(expected_revision, float) and not expected_revision.is_integer()):
        raise ValidationError({"expected_revision": "A valid Speaker revision is required."})
    try:
        expected_revision = int(expected_revision)
    except (TypeError, ValueError):
        raise ValidationError({"expected_revision": "A valid Speaker revision is required."})
    if expected_revision != speaker.revision:
        raise ValidationError({"expected_revision": "The Speaker changed; refresh and retry."})


def _resolve_industry(industry):
    if industry is None:
        return None
    industry_id = getattr(industry, "pk", industry)
    resolved = Industry.objects.filter(pk=industry_id, is_active=True).first()
    if resolved is None:
        raise ValidationError({"industry": "Only active industries may be assigned."})
    return resolved


def _resolve_skills(skills):
    if skills is None:
        return None
    skill_ids = [getattr(skill, "pk", skill) for skill in skills]
    if len(skill_ids) != len(set(skill_ids)):
        raise ValidationError({"areas_of_expertise": "Each skill may be selected only once."})
    resolved = list(Skill.objects.filter(pk__in=skill_ids, is_active=True))
    if len(resolved) != len(skill_ids):
        raise ValidationError({"areas_of_expertise": "Only active skills may be assigned."})
    by_id = {skill.pk: skill for skill in resolved}
    return [by_id[skill_id] for skill_id in skill_ids]


def _prepare_profile_values(values):
    unknown = set(values) - PROFILE_FIELDS
    if unknown:
        raise ValidationError({field: "This field is not editable through the Speaker profile service." for field in sorted(unknown)})
    prepared = dict(values)
    for field in TEXT_FIELDS.intersection(prepared):
        prepared[field] = str(prepared[field] or "").strip()
    if "biography" in prepared:
        prepared["biography"] = sanitize_description_html(prepared["biography"])
    if "industry" in prepared:
        prepared["industry"] = _resolve_industry(prepared["industry"])
    if "areas_of_expertise" in prepared:
        prepared["areas_of_expertise"] = _resolve_skills(prepared["areas_of_expertise"])
    return prepared


def _audit(*, action, speaker, actor, request=None, changes=None, metadata=None, privacy=False):
    payload = dict(metadata or {})
    payload.setdefault("outcome", "SUCCEEDED")
    record_audit_event(
        action=action,
        actor_user=actor if getattr(actor, "is_authenticated", False) else None,
        entity_type="Speaker",
        entity_id=speaker.pk,
        changes=changes or {},
        metadata=payload,
        audit_domain=AuditEvent.Domain.PRIVACY if privacy else AuditEvent.Domain.OPERATIONAL,
        retention_class="PRIVACY_AUDIT" if privacy else None,
        request_id=getattr(request, "request_id", None),
    )


def _audit_denial(*, speaker, actor, operation, request=None, privacy=False):
    if request is not None:
        setattr(request, "_speaker_denial_audited", True)
    try:
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor if getattr(actor, "is_authenticated", False) else None,
            entity_type="SpeakerAuthorization",
            entity_id=hashlib.sha256(f"speaker:{getattr(speaker, 'pk', 'new')}".encode()).hexdigest()[:24],
            metadata={
                "event_type": "SPEAKER_AUTHORIZATION_DENIED",
                "operation": operation,
                "outcome": "DENIED",
            },
            audit_domain=AuditEvent.Domain.PRIVACY if privacy else AuditEvent.Domain.OPERATIONAL,
            retention_class="PRIVACY_AUDIT" if privacy else None,
            request_id=getattr(request, "request_id", None),
        )
    except Exception:
        logger.exception("Unable to persist Speaker privacy authorization-denial audit event.")


def _require_privacy_capability(*, speaker, actor, request, operation):
    if user_has_capability(actor, CapabilityDefinition.SPEAKER_PRIVACY_MANAGE, request=request):
        return
    raise PermissionDenied("You do not have the required Speaker privacy capability.")


@transaction.atomic
def set_speaker_consumer_visibility(*, speaker, actor, enabled, expected_revision, request=None):
    if not user_has_capability(actor, CapabilityDefinition.EVENTS_CONSUMER_CONTENT_MANAGE, request=request):
        _audit_denial(speaker=speaker, actor=actor, operation="SPEAKER_CONSUMER_VISIBILITY", request=request)
        raise PermissionDenied("You do not have the required consumer content capability.")
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require_revision(locked, expected_revision)
    if locked.is_archived and enabled:
        raise ValidationError({"consumer_visibility_enabled": "Archived Speakers cannot be approved for consumer visibility."})
    if locked.privacy_restricted and enabled:
        raise ValidationError({"consumer_visibility_enabled": "Privacy-restricted Speakers cannot be approved for consumer visibility."})
    if locked.consumer_visibility_enabled == enabled:
        return locked
    locked.consumer_visibility_enabled = enabled
    locked.revision += 1
    locked.updated_by = actor
    locked.save(update_fields=["consumer_visibility_enabled", "revision", "updated_by", "updated_at"])
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="Speaker",
        entity_id=locked.pk,
        changes={"consumer_visibility_enabled": {"from": not enabled, "to": enabled}},
        metadata={"operation": "speaker_consumer_visibility_changed", "outcome": "SUCCEEDED"},
        request_id=getattr(request, "request_id", None),
    )
    return locked


def _normalize_justification(justification):
    normalized = str(justification or "").strip()
    if not normalized:
        raise ValidationError({"justification": "A justification is required."})
    if len(normalized) > MAX_JUSTIFICATION_LENGTH:
        raise ValidationError({"justification": f"A justification must be {MAX_JUSTIFICATION_LENGTH} characters or fewer."})
    return normalized


def _duplicate_normalize(value):
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _duplicate_url_normalize(value):
    return str(value or "").strip().rstrip("/").casefold()


def _duplicate_payload(*, first_name, last_name, linkedin_url=""):
    return {
        "first_name": _duplicate_normalize(first_name),
        "last_name": _duplicate_normalize(last_name),
        "linkedin_url": _duplicate_url_normalize(linkedin_url),
    }


def _duplicate_candidates_for_payload(payload, *, exclude_id=None):
    from django.db.models import Q

    queryset = Speaker.objects.select_related("industry").all()
    if exclude_id is not None:
        queryset = queryset.exclude(pk=exclude_id)
    name_q = Q(first_name__iexact=payload["first_name"], last_name__iexact=payload["last_name"])
    linkedin_q = Q(linkedin_url__iexact=payload["linkedin_url"]) if payload["linkedin_url"] else Q(pk__in=[])
    matches = queryset.filter(name_q | linkedin_q).order_by("last_name", "first_name", "id")
    return list(matches)


def duplicate_candidate_summary(speaker, *, payload):
    return {
        "id": speaker.pk,
        "first_name": speaker.first_name,
        "last_name": speaker.last_name,
        "company_or_organisation": speaker.company_or_organisation,
        "job_title": speaker.job_title,
        "is_archived": speaker.is_archived,
        "match_basis": [
            basis for basis, matched in (
                ("name", _duplicate_normalize(speaker.first_name) == payload["first_name"] and _duplicate_normalize(speaker.last_name) == payload["last_name"]),
                ("linkedin_url", bool(payload["linkedin_url"]) and _duplicate_url_normalize(speaker.linkedin_url) == payload["linkedin_url"]),
            ) if matched
        ],
    }


def find_duplicate_candidates(*, first_name, last_name, linkedin_url="", exclude_id=None):
    payload = _duplicate_payload(first_name=first_name, last_name=last_name, linkedin_url=linkedin_url)
    candidates = _duplicate_candidates_for_payload(payload, exclude_id=exclude_id)
    summaries = [duplicate_candidate_summary(candidate, payload=payload) for candidate in candidates]
    token = signing.dumps({"payload": payload, "candidate_ids": [candidate.pk for candidate in candidates]}, salt=DUPLICATE_CONFIRMATION_SALT)
    return summaries, token


def _lock_speaker_creation_table():
    """Serialize duplicate matching so a missing candidate cannot be raced on PostgreSQL."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE events_speaker IN SHARE ROW EXCLUSIVE MODE")
    else:
        list(Speaker.objects.select_for_update().order_by("pk").values_list("pk", flat=True))


def _verify_duplicate_confirmation(*, token, payload, candidates):
    if not token:
        raise ValidationError({"confirm_distinct": "A valid duplicate confirmation is required."})
    try:
        signed = signing.loads(token, salt=DUPLICATE_CONFIRMATION_SALT, max_age=900)
    except signing.BadSignature:
        raise ValidationError({"confirm_distinct": "The duplicate review has expired; review candidates again."})
    if signed.get("payload") != payload or signed.get("candidate_ids") != [candidate.pk for candidate in candidates]:
        raise ValidationError({"confirm_distinct": "The duplicate review is stale; review candidates again."})


@transaction.atomic
def _create_speaker(*, actor, request=None, confirm_distinct=False, duplicate_confirmation=None, **values):
    _require_capability(actor, CapabilityDefinition.EVENTS_READ, request=request)
    _require_capability(actor, CapabilityDefinition.EVENTS_CREATE, request=request)
    _lock_speaker_creation_table()
    prepared = _prepare_profile_values(values)
    duplicate_payload = _duplicate_payload(
        first_name=prepared.get("first_name"), last_name=prepared.get("last_name"), linkedin_url=prepared.get("linkedin_url", "")
    )
    candidates = _duplicate_candidates_for_payload(duplicate_payload)
    if candidates and not confirm_distinct:
        raise ValidationError({"duplicate_candidates": [duplicate_candidate_summary(candidate, payload=duplicate_payload) for candidate in candidates]})
    if confirm_distinct:
        _verify_duplicate_confirmation(token=duplicate_confirmation, payload=duplicate_payload, candidates=candidates)
    prepared.setdefault("created_by", actor)
    prepared.setdefault("updated_by", actor)
    skills = prepared.pop("areas_of_expertise", None)
    speaker = Speaker(**prepared)
    speaker.full_clean()
    speaker.save()
    if skills is not None:
        SpeakerSkill.objects.bulk_create([SpeakerSkill(speaker=speaker, skill=skill) for skill in skills])
    _audit(
        action=AuditEvent.Action.EVENT_CREATED,
        speaker=speaker,
        actor=actor,
        request=request,
        metadata={"duplicate_override": bool(confirm_distinct)} if confirm_distinct else None,
    )
    return speaker


@transaction.atomic
def _update_speaker(*, speaker, actor, request=None, expected_revision=None, **values):
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request)
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request)
    _require_revision(locked, expected_revision)
    if locked.is_archived:
        raise ValidationError({"is_archived": "Restore the Speaker before editing the profile."})
    prepared = _prepare_profile_values(values)
    skills = prepared.pop("areas_of_expertise", None)
    changes = {}
    for field, value in prepared.items():
        if getattr(locked, field) != value:
            changes[field] = {"changed": True}
            setattr(locked, field, value)
    skills_changed = skills is not None and set(locked.areas_of_expertise.values_list("pk", flat=True)) != {skill.pk for skill in skills}
    if skills_changed:
        changes["areas_of_expertise"] = {"changed": True}
    if not changes:
        return locked
    locked.updated_by = actor
    locked.revision += 1
    locked.full_clean()
    locked.save()
    if skills is not None:
        if skills_changed:
            SpeakerSkill.objects.filter(speaker=locked).delete()
            SpeakerSkill.objects.bulk_create([SpeakerSkill(speaker=locked, skill=skill) for skill in skills])
    _audit(action=AuditEvent.Action.EVENT_UPDATED, speaker=locked, actor=actor, request=request, changes=changes)
    return locked


@transaction.atomic
def _archive_speaker(*, speaker, actor, request=None, expected_revision=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_ARCHIVE, request=request)
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require_capability(actor, CapabilityDefinition.EVENTS_ARCHIVE, request=request)
    _require_revision(locked, expected_revision)
    if locked.is_archived:
        raise ValidationError({"is_archived": "The Speaker is already archived."})
    locked.is_archived = True
    locked.updated_by = actor
    locked.revision += 1
    locked.save(update_fields=["is_archived", "updated_by", "revision", "updated_at"])
    _audit(action=AuditEvent.Action.EVENT_ARCHIVED, speaker=locked, actor=actor, request=request)
    return locked


@transaction.atomic
def _restore_speaker(*, speaker, actor, request=None, expected_revision=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_RESTORE, request=request)
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require_capability(actor, CapabilityDefinition.EVENTS_RESTORE, request=request)
    _require_revision(locked, expected_revision)
    if not locked.is_archived:
        raise ValidationError({"is_archived": "The Speaker is not archived."})
    locked.is_archived = False
    locked.updated_by = actor
    locked.revision += 1
    locked.save(update_fields=["is_archived", "updated_by", "revision", "updated_at"])
    _audit(action=AuditEvent.Action.EVENT_RESTORED, speaker=locked, actor=actor, request=request)
    return locked


def _privacy_change(*, speaker, actor, request, expected_revision, restricted, justification):
    operation = "PRIVACY_RESTRICT" if restricted else "PRIVACY_UNRESTRICT"
    _require_privacy_capability(speaker=speaker, actor=actor, request=request, operation=operation)
    justification = _normalize_justification(justification)
    with transaction.atomic():
        locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
        _require_privacy_capability(speaker=locked, actor=actor, request=request, operation=operation)
        _require_revision(locked, expected_revision)
        if locked.privacy_restricted == restricted:
            raise ValidationError({"privacy_restricted": "The Speaker already has this privacy state."})
        locked.privacy_restricted = restricted
        locked.updated_by = actor
        locked.revision += 1
        locked.save(update_fields=["privacy_restricted", "updated_by", "revision", "updated_at"])
        _audit(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            speaker=locked,
            actor=actor,
            request=request,
            metadata={
                "event_type": "SPEAKER_PRIVACY_CHANGED",
                "operation": operation,
                "justification_provided": True,
                "protected_justification": justification,
                "justification_digest": hashlib.sha256(justification.encode("utf-8")).hexdigest(),
            },
            privacy=True,
        )
        return locked


def _run_with_denial_audit(operation, operation_callable, *, speaker=None, actor=None, request=None, privacy=False):
    try:
        return operation_callable()
    except PermissionDenied:
        _audit_denial(speaker=speaker, actor=actor, operation=operation, request=request, privacy=privacy)
        raise


def create_speaker(*, actor, request=None, confirm_distinct=False, duplicate_confirmation=None, **values):
    return _run_with_denial_audit(
        "SPEAKER_CREATE", lambda: _create_speaker(
            actor=actor, request=request, confirm_distinct=confirm_distinct,
            duplicate_confirmation=duplicate_confirmation, **values
        ), actor=actor, request=request,
    )


def update_speaker(*, speaker, actor, request=None, expected_revision=None, **values):
    return _run_with_denial_audit(
        "SPEAKER_UPDATE", lambda: _update_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision, **values
        ), speaker=speaker, actor=actor, request=request,
    )


def archive_speaker(*, speaker, actor, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "SPEAKER_ARCHIVE", lambda: _archive_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision
        ), speaker=speaker, actor=actor, request=request,
    )


def restore_speaker(*, speaker, actor, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "SPEAKER_RESTORE", lambda: _restore_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision
        ), speaker=speaker, actor=actor, request=request,
    )


def restrict_speaker(*, speaker, actor, justification, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "PRIVACY_RESTRICT", lambda: _privacy_change(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision,
            restricted=True, justification=justification,
        ), speaker=speaker, actor=actor, request=request, privacy=True,
    )


def remove_speaker_privacy_restriction(*, speaker, actor, justification, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "PRIVACY_UNRESTRICT", lambda: _privacy_change(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision,
            restricted=False, justification=justification,
        ), speaker=speaker, actor=actor, request=request, privacy=True,
    )
