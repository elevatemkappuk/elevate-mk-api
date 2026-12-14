from django.db import transaction
import logging
import hashlib
from rest_framework.permissions import BasePermission

from audit.models import AuditEvent
from audit.services import record_audit_event
from staff_access.models import (
    CapabilityDefinition,
    RoleCapabilityDefault,
    StaffCapabilityAssignment,
    StaffCapabilityRestriction,
    StaffRole,
    StaffRoleAssignment,
)


PRIVACY_CAPABILITY_CODES = frozenset(CapabilityDefinition.canonical_codes())
CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST = frozenset({
    CapabilityDefinition.STAFF_CAPABILITY_ADMIN,
    CapabilityDefinition.PRIVACY_AUDIT_READ,
    CapabilityDefinition.SPEAKER_PRIVACY_MANAGE,
    CapabilityDefinition.LEGAL_HOLD_ADMIN,
    CapabilityDefinition.PERSON_CONTACT_READ,
    CapabilityDefinition.PERSON_DEMOGRAPHIC_READ,
    CapabilityDefinition.PERSON_EXPORT,
    CapabilityDefinition.EVENTS_READ,
    CapabilityDefinition.EVENTS_CREATE,
    CapabilityDefinition.EVENTS_EDIT,
    CapabilityDefinition.EVENTS_SERIES_MANAGE,
    CapabilityDefinition.EVENTS_MEDIA_MANAGE,
    CapabilityDefinition.EVENTS_CONSUMER_CONTENT_MANAGE,
    CapabilityDefinition.EVENTS_VENUE_MANAGE,
    CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ,
    CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE,
    CapabilityDefinition.EVENTS_VENUE_CONTACT_READ,
    CapabilityDefinition.EVENTS_VENUE_CONTACT_MANAGE,
    CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ,
    CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE,
    CapabilityDefinition.EVENTS_LOCATION_SNAPSHOT_REFRESH,
    CapabilityDefinition.EVENTS_VENUE_ARCHIVE,
    CapabilityDefinition.EVENTS_VENUE_RESTORE,
    CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ,
    CapabilityDefinition.EVENTS_TAXONOMY_MANAGE,
    CapabilityDefinition.EVENTS_CATEGORY_MANAGE,
    CapabilityDefinition.EVENTS_TAG_MANAGE,
    CapabilityDefinition.EVENTS_PUBLISH,
    CapabilityDefinition.EVENTS_CANCEL,
    CapabilityDefinition.EVENTS_ARCHIVE,
    CapabilityDefinition.EVENTS_RESTORE,
    CapabilityDefinition.EVENTS_DELETE,
    CapabilityDefinition.EVENTS_FACILITY_CATALOGUE_MANAGE,
    CapabilityDefinition.EVENTS_LAYOUT_CATALOGUE_MANAGE,
    CapabilityDefinition.EVENTS_PARTICIPATION_READ,
    CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE,
    CapabilityDefinition.EVENTS_TICKET_RESEND,
    CapabilityDefinition.EVENTS_TICKET_REPLACE,
    CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE,
})
CRM_VIEWER_MUTATION_CAPABILITIES = frozenset({
    CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE,
    CapabilityDefinition.EVENTS_TICKET_RESEND,
    CapabilityDefinition.EVENTS_TICKET_REPLACE,
    CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE,
})
CRM_OPERATIONAL_ROLE_CODES = tuple(code for code, _name in StaffRole.CANONICAL_ROLES)
GOVERNANCE_DENIAL_ACTION = AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED
logger = logging.getLogger(__name__)


def _governance_target_reference(request):
    data = getattr(request, "data", {}) or {}
    for key in ("target_user_id", "role_id", "proposal_id"):
        value = data.get(key)
        if value not in (None, ""):
            return hashlib.sha256(f"governance:{key}:{value}".encode()).hexdigest()[:24]
    return "governance"


def record_governance_authorization_failure(*, request, denial_code, operation=None):
    allowed_operations = {
        "ROLE_DEFAULT_ENABLE", "ROLE_DEFAULT_DISABLE", "INDIVIDUAL_GRANT",
        "INDIVIDUAL_RESTORE", "INDIVIDUAL_SUSPEND", "INDIVIDUAL_REVOKE",
        "INDIVIDUAL_RESTRICT", "INDIVIDUAL_UNRESTRICT", "approve", "reject", "cancel",
    }
    actor = getattr(request, "user", None)
    if not getattr(actor, "is_authenticated", False):
        actor = None
    normalized_operation = operation if isinstance(operation, str) and operation in allowed_operations else "UNKNOWN"
    try:
        record_audit_event(
            action=GOVERNANCE_DENIAL_ACTION,
            actor_user=actor,
            entity_type="GovernanceAuthorization",
            entity_id=_governance_target_reference(request),
            metadata={
                "event_type": "GOVERNANCE_AUTHORIZATION_DENIED",
                "denial_code": str(denial_code),
                "operation": normalized_operation,
                "outcome": "DENIED",
            },
        )
    except Exception:
        # Preserve the original authorization response if audit persistence is unavailable;
        # the denied operation has not entered a governance mutation transaction.
        logger.exception("Failed to persist governance authorization denial audit event.")


def get_active_staff_role_codes_for_user(user):
    if not getattr(user, "is_authenticated", False):
        return []
    person = getattr(user, "person", None)
    if getattr(person, "record_type", None) != "STAFF" and not getattr(user, "is_superuser", False):
        return []

    return list(
        StaffRoleAssignment.objects.active()
        .filter(user=user)
        .order_by("role__code")
        .values_list("role__code", flat=True)
    )


def user_has_any_active_staff_role(user, allowed_role_codes=None):
    role_codes = get_active_staff_role_codes_for_user(user)
    if not role_codes:
        return False
    if allowed_role_codes is None:
        return True

    allowed_role_codes = set(allowed_role_codes)
    return any(role_code in allowed_role_codes for role_code in role_codes)


def is_eligible_privacy_superuser(user):
    """Return whether the audited technical-superuser privacy bypass is usable."""
    person = getattr(user, "person", None)
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_superuser", False)
        and getattr(user, "account_lifecycle_state", None) == "ACTIVE"
        and person is not None
        and getattr(person, "archived_at", None) is None
    )


def _privacy_eligibility(user, role_codes):
    person = getattr(user, "person", None)
    account_eligible = bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "account_lifecycle_state", None) == "ACTIVE"
    )
    staff_eligible = bool(
        person is not None
        and getattr(person, "record_type", None) == "STAFF"
        and getattr(person, "archived_at", None) is None
    )
    return {
        "account_eligible": account_eligible,
        "staff_eligible": staff_eligible,
        # A CRM role family must resolve to exactly one active role. Treat any
        # conflicting active assignments as ineligible rather than combining
        # their defaults into an effective privacy projection.
        "active_role": len(set(role_codes)) == 1,
        "superuser_eligible": is_eligible_privacy_superuser(user),
    }


def get_privacy_capability_projection(user, *, role_codes=None, suspend_active_grant_codes=None):
    """Return a non-mutating, source-aware privacy projection for one User."""
    requested_role_codes = (
        set(role_codes)
        if role_codes is not None
        else set(get_active_staff_role_codes_for_user(user))
    )
    requested_role_codes.intersection_update(StaffRole.canonical_codes())
    simulated_suspensions = set(suspend_active_grant_codes or ())
    eligibility = _privacy_eligibility(user, requested_role_codes)
    ordinary_eligible = all(
        eligibility[key] for key in ("account_eligible", "staff_eligible", "active_role")
    )
    bypass = eligibility["superuser_eligible"]
    eligible = ordinary_eligible or bypass
    superuser_access_state = (
        "ELIGIBLE" if bypass
        else "INELIGIBLE" if getattr(user, "is_superuser", False)
        else "NOT_APPLICABLE"
    )

    defaults = set(
        RoleCapabilityDefault.objects.filter(
            role__code__in=requested_role_codes,
            role__is_active=True,
            capability__is_active=True,
            is_enabled=True,
        ).values_list("capability__code", flat=True)
    )
    viewer_only = requested_role_codes == {StaffRole.CRM_VIEWER}
    assignments = {}
    for assignment in StaffCapabilityAssignment.objects.filter(
            user=user,
            state__in=StaffCapabilityAssignment.current_states() + [StaffCapabilityAssignment.State.REVOKED],
        ).select_related("capability").order_by("capability_id", "-created_at", "-id"):
        assignments.setdefault(assignment.capability_id, assignment)
    restrictions = {
        restriction.capability_id: restriction
        for restriction in StaffCapabilityRestriction.objects.active().filter(user=user).select_related("capability")
    }
    capabilities = []
    for capability in CapabilityDefinition.objects.filter(is_active=True).order_by("code"):
        assignment = assignments.get(capability.pk)
        restriction = restrictions.get(capability.pk)
        simulated_suspended = assignment is not None and assignment.state == StaffCapabilityAssignment.State.ACTIVE and capability.code in simulated_suspensions
        sources = []
        if bypass:
            effective = True
            sources = ["SUPERUSER_BYPASS"]
        elif not eligibility["account_eligible"]:
            effective = False
            sources = ["ACCOUNT_INELIGIBLE"]
        elif not ordinary_eligible:
            effective = False
            sources = ["STAFF_ROLE_INELIGIBLE"]
        elif restriction is not None:
            effective = False
            sources = ["INDIVIDUAL_RESTRICTION"]
        else:
            if capability.code in defaults:
                sources.append("ROLE_DEFAULT")
            if (
                assignment is not None
                and assignment.state == StaffCapabilityAssignment.State.ACTIVE
                and not simulated_suspended
                and not (viewer_only and capability.code in CRM_VIEWER_MUTATION_CAPABILITIES)
            ):
                sources.append("INDIVIDUAL_GRANT")
            effective = bool(sources)
            if not effective and assignment is not None:
                sources = [assignment.state]
        capabilities.append({
            "code": capability.code,
            "name": capability.name,
            "effective": effective,
            "sources": sources,
            "role_default": capability.code in defaults,
            "individual_grant_state": StaffCapabilityAssignment.State.SUSPENDED if simulated_suspended else (None if assignment is None else assignment.state),
            "individual_restriction_active": restriction is not None,
            "suspended_grant": bool(assignment is not None and (assignment.state == StaffCapabilityAssignment.State.SUSPENDED or simulated_suspended)),
        })
    return {
        "eligible": eligible,
        "account_eligible": eligibility["account_eligible"],
        "staff_eligible": eligibility["staff_eligible"],
        "active_role": eligibility["active_role"],
        "superuser_bypass_eligible": bypass,
        "superuser_access_state": superuser_access_state,
        "role_codes": sorted(requested_role_codes),
        "capabilities": capabilities,
    }


def can_read_privacy_administration(user):
    """Check existing governed privacy-read authority without auditing a preview."""
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    if is_eligible_privacy_superuser(user):
        return user_has_any_active_staff_role(user, StaffRole.canonical_codes())
    if getattr(getattr(user, "person", None), "record_type", None) != "STAFF":
        return False
    return CapabilityDefinition.STAFF_CAPABILITY_ADMIN in get_effective_capability_codes_for_user(user, requested_codes={CapabilityDefinition.STAFF_CAPABILITY_ADMIN})


def get_effective_capability_codes_for_user(user, *, requested_codes=None, request=None):
    """Return backend-authoritative effective capability codes.

    Role defaults and active individual grants are additive. An active explicit
    restriction has precedence over both. Suspended and revoked grants are not
    effective, and removing a restriction does not change their stored state.
    Django superusers receive the approved full privacy-capability bypass, which
    is transactionally audited before the result is returned.
    """
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or getattr(user, "account_lifecycle_state", None) != "ACTIVE"
    ):
        return set()

    requested = (
        set(CapabilityDefinition.canonical_codes())
        if requested_codes is None
        else set(requested_codes)
    )
    invalid = requested.difference(CapabilityDefinition.canonical_codes())
    if invalid:
        raise ValueError(f"Unknown capability code(s): {', '.join(sorted(invalid))}")

    if is_eligible_privacy_superuser(user):
        request_id = None
        ip_address = None
        if request is not None:
            request_id = request.headers.get("X-Request-ID") or request.META.get("HTTP_X_REQUEST_ID")
            ip_address = request.META.get("REMOTE_ADDR")
        with transaction.atomic():
            record_audit_event(
                action=AuditEvent.Action.PRIVACY_SUPERUSER_BYPASS,
                actor_user=user,
                entity_type="PrivacyCapabilityEvaluation",
                entity_id=str(user.pk),
                metadata={
                    "capability_codes": sorted(requested),
                    "evaluator": "django_superuser_bypass",
                },
                request_id=request_id,
                ip_address=ip_address,
            )
        return requested

    projection = get_privacy_capability_projection(user)
    return {
        item["code"]
        for item in projection["capabilities"]
        if item["effective"] and item["code"] in requested
    }


def user_has_capability(user, capability_code, *, request=None):
    return capability_code in get_effective_capability_codes_for_user(
        user,
        requested_codes={capability_code},
        request=request,
    )


class HasAnyActiveStaffRole(BasePermission):
    message = "You do not have an active staff role."

    def has_permission(self, request, view):
        return user_has_any_active_staff_role(request.user)


class HasActiveStaffRoleCodes(BasePermission):
    message = "You do not have a permitted active staff role."
    required_role_codes = ()

    def has_permission(self, request, view):
        return user_has_any_active_staff_role(
            request.user,
            allowed_role_codes=self.required_role_codes,
        )


class HasCrmOperationalAccess(HasActiveStaffRoleCodes):
    required_role_codes = CRM_OPERATIONAL_ROLE_CODES


class HasStaffManagementAccess(BasePermission):
    message = "You do not have Staff Management authority."

    def has_permission(self, request, view):
        from staff_access.authorization import can_access_staff_management

        return can_access_staff_management(request.user)


class HasCapability(BasePermission):
    message = "You do not have the required capability."
    required_capability = None

    def has_permission(self, request, view):
        capability = getattr(view, "required_capability", self.required_capability)
        return bool(capability) and user_has_capability(request.user, capability, request=request)
