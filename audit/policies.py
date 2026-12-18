from django.db.models import Q
import hashlib
import logging

from audit.models import AuditEvent
from staff_access.models import StaffRole
from staff_access.permissions import get_active_staff_role_codes_for_user, user_has_any_active_staff_role
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability

logger = logging.getLogger(__name__)

PERSON_AUDIT_RESTRICTED_ENTITY_TYPES = frozenset({"InternalNote"})
PERSON_AUDIT_RESTRICTED_ACTIONS = frozenset(
    {
        AuditEvent.Action.NOTE_CREATED,
        AuditEvent.Action.NOTE_UPDATED,
        AuditEvent.Action.NOTE_ARCHIVED,
        AuditEvent.Action.NOTE_RESTORED,
    }
)
PERSON_AUDIT_ADMIN_ONLY_ENTITY_TYPES = frozenset({"CommunityAttendanceVisibilityRestriction"})
PERSON_AUDIT_ADMIN_ONLY_ACTIONS = frozenset({
    AuditEvent.Action.ATTENDANCE_RESTRICTION_IMPOSED,
    AuditEvent.Action.ATTENDANCE_RESTRICTION_REMOVED,
})
PERSON_AUDIT_SENSITIVE_DOMAIN_ROLE_CODES = frozenset(
    {
        StaffRole.CRM_ADMIN,
        StaffRole.CRM_MANAGER,
    }
)
PERSON_AUDIT_DESCRIPTION_OVERRIDES = {
    AuditEvent.Action.PERSON_CREATED: "Person created",
    AuditEvent.Action.PERSON_UPDATED: "Person updated",
    AuditEvent.Action.PERSON_ARCHIVED: "Person archived",
    AuditEvent.Action.PERSON_RESTORED: "Person restored",
    AuditEvent.Action.PRIVACY_PERSON_DISCLOSED: "Protected Person data disclosed",
    AuditEvent.Action.MEMBERSHIP_CREATED: "Membership created",
    AuditEvent.Action.MEMBERSHIP_ENDED: "Membership ended",
    AuditEvent.Action.PROFESSIONAL_PROFILE_CREATED: "Professional profile created",
    AuditEvent.Action.PROFESSIONAL_PROFILE_UPDATED: "Professional profile updated",
    AuditEvent.Action.SKILL_ASSIGNED: "Skill assigned",
    AuditEvent.Action.SKILL_REMOVED: "Skill removed",
    AuditEvent.Action.INTEREST_ASSIGNED: "Interest assigned",
    AuditEvent.Action.INTEREST_REMOVED: "Interest removed",
    AuditEvent.Action.TAG_ASSIGNED: "Tag assigned",
    AuditEvent.Action.TAG_REACTIVATED: "Tag reactivated",
    AuditEvent.Action.TAG_REMOVED: "Tag removed",
    AuditEvent.Action.NOTE_CREATED: "Internal note created",
    AuditEvent.Action.NOTE_UPDATED: "Internal note updated",
    AuditEvent.Action.NOTE_ARCHIVED: "Internal note archived",
    AuditEvent.Action.NOTE_RESTORED: "Internal note restored",
    AuditEvent.Action.MARKETING_PREFERENCE_OPTED_IN: "Marketing preference opted in",
    AuditEvent.Action.MARKETING_PREFERENCE_OPTED_OUT: "Marketing preference opted out",
    AuditEvent.Action.ATTENDANCE_RESTRICTION_IMPOSED: "Attendance visibility restriction imposed",
    AuditEvent.Action.ATTENDANCE_RESTRICTION_REMOVED: "Attendance visibility restriction removed",
}
PERSON_AUDIT_ALLOWED_CHANGE_FIELDS_BY_ENTITY_TYPE = {
    "Membership": frozenset({"status", "joined_at", "ended_at", "membership_source"}),
    "ProfessionalProfile": frozenset({"job_title", "company", "industry_id", "career_stage", "linkedin_url"}),
    "PersonSkill": frozenset({"assigned"}),
    "PersonInterest": frozenset({"assigned"}),
    "PersonTag": frozenset({"is_active"}),
    "InternalNote": frozenset({"created", "archived"}),
    "Person": frozenset({"created", "archived", "first_name", "last_name", "primary_email", "mobile", "location", "age_range", "gender"}),
    "MarketingPreference": frozenset({"state", "source"}),
    "CommunityAttendanceVisibilityRestriction": frozenset({"scope", "reason"}),
}


def build_person_audit_scope_q(person_id):
    normalized_person_id = str(person_id)
    return Q(subjects__subject_type="PERSON", subjects__person_id=normalized_person_id) | Q(
        metadata__person_id=normalized_person_id
    ) | Q(
        entity_type="Person",
        entity_id=normalized_person_id,
    )


def filter_person_audit_visibility_for_user(queryset, user):
    if not user_can_view_restricted_person_audit_domains(user):
        queryset = queryset.exclude(build_restricted_person_audit_q())
    if not user_has_any_active_staff_role(user, (StaffRole.CRM_ADMIN,)):
        queryset = queryset.exclude(
            Q(entity_type__in=PERSON_AUDIT_ADMIN_ONLY_ENTITY_TYPES)
            | Q(action__in=PERSON_AUDIT_ADMIN_ONLY_ACTIONS)
        )
    return queryset


def user_can_view_restricted_person_audit_domains(user):
    role_codes = set(get_active_staff_role_codes_for_user(user))
    return bool(role_codes.intersection(PERSON_AUDIT_SENSITIVE_DOMAIN_ROLE_CODES))


def build_restricted_person_audit_q():
    return Q(entity_type__in=PERSON_AUDIT_RESTRICTED_ENTITY_TYPES) | Q(
        action__in=PERSON_AUDIT_RESTRICTED_ACTIONS
    )


def get_person_audit_description(action, *, entity_type=None, metadata=None):
    # Older attendance-restriction rows used PERSON_UPDATED while their
    # metadata retained the governed operation. Keep those immutable records
    # readable with the same descriptive labels as newer rows.
    if entity_type == "CommunityAttendanceVisibilityRestriction":
        operation = (metadata or {}).get("operation")
        if operation == "ATTENDANCE_RESTRICTION_IMPOSED":
            return PERSON_AUDIT_DESCRIPTION_OVERRIDES[AuditEvent.Action.ATTENDANCE_RESTRICTION_IMPOSED]
        if operation == "ATTENDANCE_RESTRICTION_REMOVED":
            return PERSON_AUDIT_DESCRIPTION_OVERRIDES[AuditEvent.Action.ATTENDANCE_RESTRICTION_REMOVED]

    if action in PERSON_AUDIT_DESCRIPTION_OVERRIDES:
        return PERSON_AUDIT_DESCRIPTION_OVERRIDES[action]

    try:
        return AuditEvent.Action(action).label
    except ValueError:
        return action.replace("_", " ").strip().capitalize()


def project_person_audit_changes(event):
    changes = event.changes if isinstance(event.changes, dict) else {}

    allowed_fields = PERSON_AUDIT_ALLOWED_CHANGE_FIELDS_BY_ENTITY_TYPE.get(event.entity_type, frozenset())
    projected_changes = {}

    for key, value in changes.items():
        if key not in allowed_fields:
            continue

        projected_value = project_safe_change_value(value)
        if projected_value is not None:
            projected_changes[key] = projected_value

    if projected_changes or event.entity_type != "CommunityAttendanceVisibilityRestriction":
        return projected_changes

    # Legacy restriction rows did not populate ``changes`` but did retain a
    # safe operation/reason/scope representation in metadata. Project only the
    # approved audit fields; do not expose raw metadata or rewrite history.
    metadata = event.metadata if isinstance(event.metadata, dict) else {}
    scope = "All Events" if metadata.get("event_id") is None else "Event-specific restriction"
    projected_changes["scope"] = {"from": None, "to": scope}
    reason = metadata.get("removal_reason") or metadata.get("reason")
    if isinstance(reason, str) and reason.strip():
        projected_changes["reason"] = {"from": None, "to": reason}
    return projected_changes


def project_safe_change_value(value):
    if not isinstance(value, dict):
        return None

    keys = set(value.keys())
    if keys.issubset({"from", "to"}):
        projected = {}
        if "from" in value and is_safe_change_scalar(value["from"]):
            projected["from"] = value["from"]
        if "to" in value and is_safe_change_scalar(value["to"]):
            projected["to"] = value["to"]
        return projected or None

    if keys == {"changed"} and isinstance(value.get("changed"), bool):
        return {"changed": value["changed"]}

    return None


def get_privacy_audit_queryset_for_user(user, *, person):
    """Return a privacy projection after capability and Person-scope checks."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return AuditEvent.objects.none()
    if not user_has_capability(user, CapabilityDefinition.PRIVACY_AUDIT_READ):
        return AuditEvent.objects.none()
    if person is None or getattr(person, "record_type", None) not in {"COMMUNITY", "STAFF"}:
        return AuditEvent.objects.none()
    if getattr(person, "record_type", None) != "COMMUNITY" and not user_has_any_active_staff_role(
        user, (StaffRole.CRM_ADMIN,)
    ):
        return AuditEvent.objects.none()
    return AuditEvent.objects.privacy().select_related("actor_user").only(
        "id",
        "action",
        "entity_type",
        "entity_id",
        "actor_user",
        "actor_user__email",
        "occurred_at",
        "changes",
        "metadata",
    ).filter(build_person_audit_scope_q(person.pk)).order_by("-occurred_at", "-id")


def get_speaker_privacy_audit_queryset_for_user(user, *, speaker_id=None):
    """Return protected Speaker privacy events for an authorized auditor.

    This is a policy/query foundation only; the Speaker privacy-history API is
    intentionally deferred to the approved future phase.
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return AuditEvent.objects.none()
    if not user_has_capability(user, CapabilityDefinition.PRIVACY_AUDIT_READ):
        return AuditEvent.objects.none()
    queryset = AuditEvent.objects.privacy().filter(
        entity_type__in={"Speaker", "SpeakerAuthorization"},
        retention_class="PRIVACY_AUDIT",
    )
    if speaker_id is not None:
        authorization_id = hashlib.sha256(f"speaker:{speaker_id}".encode()).hexdigest()[:24]
        queryset = queryset.filter(
            Q(entity_type="Speaker", entity_id=str(speaker_id)) |
            Q(entity_type="SpeakerAuthorization", entity_id=authorization_id)
        )
    return queryset.select_related("actor_user").only(
        "id", "action", "entity_type", "entity_id", "actor_user", "occurred_at", "changes", "metadata",
    ).order_by("-occurred_at", "-id")


def is_safe_change_scalar(value):
    return value is None or isinstance(value, (bool, int, float, str))


def record_privacy_authorization_failure(*, request, denial_code, person_id=None, operation="PRIVACY_READ"):
    """Persist a safe privacy denial without recording request data or identifiers."""
    from audit.services import record_audit_event

    actor = getattr(request, "user", None)
    if not getattr(actor, "is_authenticated", False):
        actor = None
    target = "privacy"
    if person_id is not None:
        target = hashlib.sha256(f"privacy-person:{person_id}".encode()).hexdigest()[:24]
    try:
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor,
            entity_type="PrivacyAuthorization",
            entity_id=target,
            metadata={
                "event_type": "PRIVACY_AUTHORIZATION_DENIED",
                "denial_code": str(denial_code),
                "operation": str(operation),
                "outcome": "DENIED",
            },
            audit_domain=AuditEvent.Domain.PRIVACY,
        )
    except Exception:
        logger.exception(
            "Unable to persist privacy authorization-denial audit event.",
            extra={"denial_code": str(denial_code), "operation": str(operation)},
        )
        return False
    return True
