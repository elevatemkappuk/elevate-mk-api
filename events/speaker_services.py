import hashlib
import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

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


def _audit_denial(*, speaker, actor, operation, privacy=False):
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
        )
    except Exception:
        logger.exception("Unable to persist Speaker privacy authorization-denial audit event.")


def _require_privacy_capability(*, speaker, actor, request, operation):
    if user_has_capability(actor, CapabilityDefinition.SPEAKER_PRIVACY_MANAGE, request=request):
        return
    raise PermissionDenied("You do not have the required Speaker privacy capability.")


def _normalize_justification(justification):
    normalized = str(justification or "").strip()
    if not normalized:
        raise ValidationError({"justification": "A justification is required."})
    if len(normalized) > MAX_JUSTIFICATION_LENGTH:
        raise ValidationError({"justification": f"A justification must be {MAX_JUSTIFICATION_LENGTH} characters or fewer."})
    return normalized


@transaction.atomic
def _create_speaker(*, actor, request=None, **values):
    _require_capability(actor, CapabilityDefinition.EVENTS_CREATE, request=request)
    prepared = _prepare_profile_values(values)
    prepared.setdefault("created_by", actor)
    prepared.setdefault("updated_by", actor)
    skills = prepared.pop("areas_of_expertise", None)
    speaker = Speaker(**prepared)
    speaker.full_clean()
    speaker.save()
    if skills is not None:
        SpeakerSkill.objects.bulk_create([SpeakerSkill(speaker=speaker, skill=skill) for skill in skills])
    _audit(action=AuditEvent.Action.EVENT_CREATED, speaker=speaker, actor=actor, request=request)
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


def _run_with_denial_audit(operation, operation_callable, *, speaker=None, actor=None, privacy=False):
    try:
        return operation_callable()
    except PermissionDenied:
        _audit_denial(speaker=speaker, actor=actor, operation=operation, privacy=privacy)
        raise


def create_speaker(*, actor, request=None, **values):
    return _run_with_denial_audit(
        "SPEAKER_CREATE", lambda: _create_speaker(actor=actor, request=request, **values), actor=actor,
    )


def update_speaker(*, speaker, actor, request=None, expected_revision=None, **values):
    return _run_with_denial_audit(
        "SPEAKER_UPDATE", lambda: _update_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision, **values
        ), speaker=speaker, actor=actor,
    )


def archive_speaker(*, speaker, actor, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "SPEAKER_ARCHIVE", lambda: _archive_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision
        ), speaker=speaker, actor=actor,
    )


def restore_speaker(*, speaker, actor, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "SPEAKER_RESTORE", lambda: _restore_speaker(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision
        ), speaker=speaker, actor=actor,
    )


def restrict_speaker(*, speaker, actor, justification, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "PRIVACY_RESTRICT", lambda: _privacy_change(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision,
            restricted=True, justification=justification,
        ), speaker=speaker, actor=actor, privacy=True,
    )


def remove_speaker_privacy_restriction(*, speaker, actor, justification, request=None, expected_revision=None):
    return _run_with_denial_audit(
        "PRIVACY_UNRESTRICT", lambda: _privacy_change(
            speaker=speaker, actor=actor, request=request, expected_revision=expected_revision,
            restricted=False, justification=justification,
        ), speaker=speaker, actor=actor, privacy=True,
    )
