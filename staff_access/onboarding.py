from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from datetime import timedelta

from accounts.models import User
from people.models import Person
from people.privacy import mask_email
from people.services import evaluate_create_new_identity
from staff_access.models import CapabilityDefinition, StaffInvitation, StaffRole, StaffAdministratorProposal
from staff_access.permissions import user_has_capability
from audit.models import AuditEvent
from audit.services import record_audit_event


def _email_for_requester(email, request):
    if not email:
        return None
    if user_has_capability(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request):
        return email
    return mask_email(email)


def _conflict(code, detail, *, matches=None):
    payload = {"code": code, "detail": detail}
    if matches is not None:
        payload["matches"] = matches
    return payload


def validate_onboarding_request(*, attrs, request):
    if attrs.get("person_id") is not None:
        raise ValidationError({"person_id": "Existing Person selection is not supported for new Staff onboarding."})
    role_code = attrs["role_code"]
    role = StaffRole.objects.filter(
        code=role_code, family=StaffRole.CRM_ROLE_FAMILY, is_active=True,
    ).first()
    if role is None:
        return {"eligible": False, "conflict": _conflict("ROLE_UNAVAILABLE", "The requested CRM role is unavailable.")}

    onboarding_email = str(attrs.get("email") or "").strip().lower()
    if not onboarding_email:
        return {"eligible": False, "conflict": _conflict("EMAIL_REQUIRED", "An email address is required when preparing a new account.")}
    existing_user = User.objects.select_related("person").filter(email=onboarding_email).first()
    if existing_user is not None:
        return {"eligible": False, "conflict": _conflict("EMAIL_CONFLICT", "This email is already associated with an account.")}
    identity_policy = evaluate_create_new_identity(
        primary_email=onboarding_email,
        mobile=attrs.get("mobile") or "",
        record_type=Person.RecordType.STAFF,
    )
    if identity_policy.requires_review:
        matches = [
            {"person_id": person_id, "match_reasons": list(identity_policy.match_reasons)}
            for person_id in identity_policy.matched_person_ids
        ]
        return {"eligible": False, "conflict": _conflict("IDENTITY_COLLISION", "A possible existing Person matches the supplied identity details.", matches=matches)}
    return {
        "eligible": True,
        "person": {
            "person_id": None,
            "display_name": f"{attrs['first_name']} {attrs['last_name']}".strip(),
            "primary_email": _email_for_requester(onboarding_email, request),
            "account_state": "NOT_PROVISIONED",
            "staff_role": None,
            "onboarding_eligibility": "ELIGIBLE_FOR_VALIDATION",
        },
        "user": {
            "user_id": None,
            "account_resolution": "NEW_PENDING_ACCOUNT",
            "login_email": _email_for_requester(onboarding_email, request),
            "credentials_preserved": False,
        },
        "requested_role": role_code,
        "administrator_approval_required": role_code == StaffRole.CRM_ADMIN,
        "submission_available": False,
        "unavailable_reason": "Secure invitation issuance is a separate authorized lifecycle operation; no Person or User is created during validation.",
    }


def submit_onboarding_request(*, attrs, actor_user, request=None):
    """Persist a Manager/Viewer onboarding request and its delivery obligation."""
    from django.conf import settings
    from staff_access.authorization import StaffOperation, authorize_staff_operation
    from staff_access.services import _queue_staff_invitation_email, _normalize_invitation_email

    authorize_staff_operation(actor=actor_user, operation=StaffOperation.ACCESS, request=request)
    if attrs.get("person_id") is not None:
        raise ValidationError({"person_id": "Existing Person selection is not supported for new Staff onboarding."})
    role_code = attrs["role_code"]
    reason = str(attrs.get("reason") or "").strip()
    if role_code == StaffRole.CRM_ADMIN and not reason:
        raise ValidationError({"reason": "An Administrator onboarding reason is required."})
    onboarding_email = _normalize_invitation_email(attrs.get("email"))
    if not onboarding_email:
        raise ValidationError({"email": "An email address is required."})
    with transaction.atomic():
        role = StaffRole.objects.select_for_update().filter(code=role_code, family=StaffRole.CRM_ROLE_FAMILY, is_active=True).first()
        if role is None:
            raise ValidationError({"role_code": "The requested role is unavailable."})
        existing_identity = evaluate_create_new_identity(
            primary_email=onboarding_email,
            mobile=attrs.get("mobile") or "",
            record_type=Person.RecordType.STAFF,
        )
        if existing_identity.requires_review:
            raise ValidationError({"identity": "A possible duplicate Staff Person requires review before onboarding."})
        person = Person.objects.create(
            record_type=Person.RecordType.STAFF,
            first_name=attrs["first_name"].strip(),
            last_name=attrs["last_name"].strip(),
            primary_email=onboarding_email,
            mobile=attrs.get("mobile") or "",
            age_range=attrs.get("age_range") or "",
            gender=attrs.get("gender") or "",
            location=attrs.get("location") or "",
        )
        email_user = User.objects.select_for_update().filter(email=onboarding_email).first()
        if email_user is not None:
            raise ValidationError({"email": "This email is already associated with another account."})
        try:
            user = User.objects.create_user(
                email=onboarding_email, password=None, person=person, is_active=False,
                account_lifecycle_state=User.AccountLifecycleState.PENDING_ACTIVATION,
            )
        except IntegrityError as error:
            raise ValidationError({"email": "This email is already associated with another account."}) from error
        user.set_unusable_password()
        user.save(update_fields=["password", "is_active", "account_lifecycle_state"])
        if role_code == StaffRole.CRM_ADMIN:
            from staff_access.administrator_governance import create_administrator_proposal
            pending = StaffAdministratorProposal.objects.filter(
                target_user=user,
                operation=StaffAdministratorProposal.Operation.ONBOARD,
                status=StaffAdministratorProposal.Status.PENDING,
            ).exists()
            if pending:
                raise ValidationError({"proposal": "An actionable Administrator onboarding proposal already exists."})
            proposal = create_administrator_proposal(
                actor_user=actor_user,
                operation=StaffAdministratorProposal.Operation.ONBOARD,
                target_user=user,
                reason=reason,
                request=request,
            )
            return proposal
        current = StaffInvitation.objects.select_for_update().filter(
            target_user=user, accepted_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True,
        ).first()
        if current and current.expires_at > timezone.now():
            raise ValidationError({"invitation": "A current invitation already exists for this account."})
        StaffInvitation.objects.filter(target_user=user, accepted_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True).update(superseded_at=timezone.now())
        invitation = StaffInvitation.objects.create(
            intended_email=user.email,
            first_name=person.first_name,
            last_name=person.last_name,
            pending_role_codes=[role.code],
            target_user=user,
            operation="ONBOARD",
            reason=reason,
            expires_at=timezone.now() + timedelta(hours=settings.STAFF_INVITATION_EXPIRY_HOURS),
            created_by=actor_user,
        )
        _queue_staff_invitation_email(invitation)
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=actor_user,
            entity_type="User",
            entity_id=user.pk,
            metadata={"event_type": "STAFF_ONBOARDING_SUBMITTED", "invitation_id": str(invitation.public_id), "requested_role": role.code, "reason": reason},
            request_id=(request.headers.get("X-Request-ID") if request else None),
        )
    return invitation
