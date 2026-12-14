from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
import hashlib
from drf_spectacular.utils import extend_schema, extend_schema_view, OpenApiResponse
from rest_framework import generics, serializers, status
from rest_framework.exceptions import PermissionDenied as DrfPermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView
from audit.models import AuditEvent

from accounts.authentication import AuthenticatedSessionAuthentication, CRM_SESSION_AUTHENTICATION_CLASSES
from staff_access.models import (
    CAPABILITY_POLICY_STATE_KEY,
    CapabilityPolicyState,
    CapabilityDefinition,
    CapabilityProposal,
    CapabilityProposalDecision,
    RoleCapabilityDefault,
    StaffCapabilityAssignment,
    StaffCapabilityRestriction,
    StaffEmailChangeRequest,
    StaffInvitation,
    StaffRole,
    StaffRoleAssignment,
    StaffAdministratorProposal,
)
from staff_access.permissions import (
    CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST,
    HasActiveStaffRoleCodes,
    HasCrmOperationalAccess,
    get_effective_capability_codes_for_user,
    get_privacy_capability_projection,
    can_read_privacy_administration,
    is_eligible_privacy_superuser,
    record_governance_authorization_failure,
    user_has_any_active_staff_role,
    HasStaffManagementAccess,
)
from staff_access.serializers import (
    StaffEmailChangeConfirmSerializer,
    StaffEmailChangeCancelSerializer,
    StaffEmailChangeRequestSerializer,
    StaffInvitationCreateSerializer,
    StaffInvitationRedeemSerializer,
    StaffInvitationRoleUpdateSerializer,
    StaffLifecycleSerializer,
    StaffRoleChangeSerializer,
    StaffReactivationSerializer,
    StaffPasswordResetSerializer,
    EffectiveAccessSerializer,
    CapabilityGovernanceMutationSerializer,
    CapabilityProposalDecisionSerializer,
    StaffDirectoryQuerySerializer,
    StaffDirectorySerializer,
    StaffInvitationDirectoryQuerySerializer,
    StaffInvitationDirectorySerializer,
    StaffDirectoryDetailSerializer,
    StaffRolePreviewSerializer,
    StaffActivitySerializer,
    StaffOnboardingValidationSerializer,
    StaffOnboardingSubmissionSerializer,
    StaffInvitationInspectionSerializer,
    StaffInvitationAcceptanceSerializer,
    StaffInvitationReasonSerializer,
    StaffAdministratorProposalSerializer,
    StaffAdministratorDecisionSerializer,
)
from staff_access.onboarding import validate_onboarding_request, submit_onboarding_request
from staff_access.administrator_governance import (
    can_propose_existing_administrator,
    create_administrator_proposal,
    approve_administrator_proposal,
    resolve_administrator_proposal,
)
from staff_access.services import (
    cancel_staff_invitation,
    create_staff_invitation,
    redeem_staff_invitation,
    inspect_staff_invitation,
    confirm_staff_email_change,
    request_staff_email_change,
    resend_staff_invitation,
    update_pending_staff_invitation_roles,
    offboard_staff_user,
    deactivate_staff_access,
    reactivate_staff_user,
    has_prior_operational_staff_access,
    replace_staff_role,
    disable_user_account,
    enable_user_account,
    request_administrative_password_reset,
    inspect_staff_email_change,
    cancel_staff_email_change,
)
from staff_access.authorization import record_staff_route_authorization_failure
from staff_access.governance import (
    apply_capability_proposal,
    apply_individual_capability_change,
    apply_superuser_capability_change,
    approve_capability_proposal,
    cancel_capability_proposal,
    create_capability_proposal,
    reject_capability_proposal,
)
from staff_access.permissions import user_has_capability
from people.models import Person
from accounts.models import User


class StaffAdminPermission(HasStaffManagementAccess):
    def has_permission(self, request, view):
        allowed = super().has_permission(request, view)
        if not allowed:
            record_staff_route_authorization_failure(request=request)
        return allowed


class StaffOnboardingRoleOptionsView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def get(self, request):
        roles = StaffRole.objects.filter(
            code__in=StaffRole.canonical_codes(),
            family=StaffRole.CRM_ROLE_FAMILY,
            is_active=True,
        ).order_by("code")
        return Response({
            "results": [
                {
                    "code": role.code,
                    "name": role.name,
                    "administrator_approval_required": role.code == StaffRole.CRM_ADMIN,
                }
                for role in roles
            ],
        })


class StaffOnboardingValidationView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def post(self, request):
        serializer = StaffOnboardingValidationSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(validate_onboarding_request(attrs=serializer.validated_data, request=request))


class StaffOnboardingSubmissionView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_invitation_issue"

    def post(self, request):
        serializer = StaffOnboardingSubmissionSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            invitation = submit_onboarding_request(attrs=serializer.validated_data, actor_user=request.user, request=request)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        if isinstance(invitation, StaffAdministratorProposal):
            return Response(administrator_proposal_response(invitation, request.user), status=status.HTTP_201_CREATED)
        return Response(invitation_response(invitation), status=status.HTTP_201_CREATED)


def administrator_proposal_response(proposal, actor=None):
    decision = getattr(proposal, "decision", None)
    actions = []
    if proposal.status == StaffAdministratorProposal.Status.PENDING and actor is not None:
        if proposal.proposed_by_id == actor.pk:
            actions.append("cancel")
        else:
            actions.extend(["approve", "reject"])
    invitation = getattr(proposal, "resulting_invitation", None)
    return {
        "public_id": str(proposal.public_id),
        "operation": proposal.operation,
        "status": proposal.status,
        "requested_role": proposal.requested_role.code,
        "target_user_id": proposal.target_user_id,
        "target_name": proposal.target_user.get_full_name(),
        "proposed_by_id": proposal.proposed_by_id,
        "approved_by_id": proposal.approved_by_id,
        "reason": proposal.reason,
        "created_at": proposal.created_at,
        "expires_at": proposal.expires_at,
        "decided_at": proposal.decided_at,
        "effected_at": proposal.effected_at,
        "permitted_actions": actions,
        "decision": None if decision is None else {"outcome": decision.outcome, "decided_by_id": decision.decided_by_id, "reason": decision.reason, "created_at": decision.created_at},
        "invitation": None if invitation is None else {"public_id": str(invitation.public_id), "expires_at": invitation.expires_at, "accepted_at": invitation.accepted_at, "revoked_at": invitation.revoked_at},
    }


class StaffDirectoryPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


@extend_schema_view(get=extend_schema(operation_id="staff_administrator_proposals_list"))
class AdministratorProposalListView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]
    pagination_class = StaffDirectoryPagination

    def get(self, request):
        queryset = StaffAdministratorProposal.objects.select_related("requested_role", "target_user__person", "proposed_by", "approved_by").order_by("-created_at", "-pk")
        status_filter = request.query_params.get("status")
        operation = request.query_params.get("operation")
        search = request.query_params.get("q", "").strip()
        if status_filter in dict(StaffAdministratorProposal.Status.choices): queryset = queryset.filter(status=status_filter)
        if operation in dict(StaffAdministratorProposal.Operation.choices): queryset = queryset.filter(operation=operation)
        if search: queryset = queryset.filter(Q(target_user__person__first_name__icontains=search) | Q(target_user__person__last_name__icontains=search))
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([administrator_proposal_response(item, request.user) for item in page])


@extend_schema_view(get=extend_schema(operation_id="staff_administrator_proposals_retrieve"))
class AdministratorProposalDetailView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def get(self, request, proposal_id):
        proposal = StaffAdministratorProposal.objects.select_related("requested_role", "target_user__person", "proposed_by", "approved_by").filter(public_id=proposal_id).first()
        if proposal is None: return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(administrator_proposal_response(proposal, request.user))


class AdministratorProposalCreateView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def post(self, request):
        serializer = StaffAdministratorProposalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["target_user_id"])
            proposal = create_administrator_proposal(actor_user=request.user, target_user=target, request=request, **{key: serializer.validated_data[key] for key in ("operation", "reason")})
        except (DjangoValidationError, PermissionError) as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else str(error))
        except User.DoesNotExist: return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(administrator_proposal_response(proposal, request.user), status=status.HTTP_201_CREATED)


class AdministratorProposalActionView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def post(self, request, proposal_id, action):
        proposal = StaffAdministratorProposal.objects.filter(public_id=proposal_id).first()
        if proposal is None: return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = StaffAdministratorDecisionSerializer(data=request.data, context={"action": action})
        serializer.is_valid(raise_exception=True)
        try:
            if action == "approve": result = approve_administrator_proposal(proposal=proposal, actor_user=request.user, request=request)
            elif action in ("reject", "cancel"):
                outcome = {
                    "reject": StaffAdministratorProposal.Status.REJECTED,
                    "cancel": StaffAdministratorProposal.Status.CANCELLED,
                }[action]
                result = resolve_administrator_proposal(proposal=proposal, actor_user=request.user, outcome=outcome, reason=serializer.validated_data.get("reason"), request=request)
            else: return Response({"detail": "Unknown proposal action."}, status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, PermissionError) as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else str(error))
        return Response(administrator_proposal_response(result, request.user))


class StaffInvitationInspectView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_invitation_inspect"

    def get(self, request):
        serializer = StaffInvitationInspectionSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        try:
            return Response(
                inspect_staff_invitation(
                    public_id=serializer.validated_data["invitation"],
                    raw_token=serializer.validated_data["token"],
                )
            )
        except DjangoValidationError:
            raise serializers.ValidationError({"detail": "This invitation is invalid or has expired."})


class StaffInvitationAcceptView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_invitation_accept"
    serializer_class = StaffInvitationAcceptanceSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invitation_id = request.data.get("invitation")
        token = request.data.get("token")
        try:
            user = redeem_staff_invitation(
                public_id=invitation_id,
                raw_token=token,
                password=serializer.validated_data.get("password"),
                authenticated_user=request.user if request.user.is_authenticated else None,
            )
        except (StaffInvitation.DoesNotExist, DjangoValidationError):
            raise serializers.ValidationError({"detail": "This invitation is invalid or cannot be accepted by this account."})
        return Response({"detail": "Staff invitation accepted.", "user_id": user.pk})


STAFF_ACTIVITY_ACTIONS = {
    AuditEvent.Action.STAFF_ROLE_ASSIGNED,
    AuditEvent.Action.STAFF_ROLE_REACTIVATED,
    AuditEvent.Action.STAFF_ROLE_REVOKED,
    AuditEvent.Action.ACCOUNT_DISABLED,
    AuditEvent.Action.ACCOUNT_REENABLED,
    AuditEvent.Action.CREDENTIALS_REVOKED,
    AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
}


def _staff_email(user, request):
    from staff_access.permissions import user_has_capability

    if getattr(request.user, "is_superuser", False) or user_has_capability(
        request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request,
    ):
        return user.email
    return _mask_email(user.email)


def _mask_email(email):
    local, _, domain = email.partition("@")
    return f"{(local[:1] or '*')}***@{domain[:1] or '*'}***"


def _staff_users_queryset():
    return User.objects.select_related("person").filter(
        Q(person__record_type=Person.RecordType.STAFF)
        | Q(staff_role_assignments__isnull=False)
        | Q(staff_administrator_proposals_targeted__isnull=False)
    ).distinct()


def _staff_invitation_for_user(user):
    return StaffInvitation.objects.filter(
        Q(target_user=user) | Q(intended_email=user.email),
    ).order_by("-created_at").first()


def _staff_access_state(*, user, assignments, invitation, proposal, now, has_historical_assignment=None):
    """Derive the directory state from authoritative lifecycle records."""
    if user.account_lifecycle_state == User.AccountLifecycleState.DISABLED:
        return "DISABLED"
    if assignments:
        return "ACTIVE"
    if (
        proposal
        and proposal.operation == StaffAdministratorProposal.Operation.ONBOARD
        and proposal.status == StaffAdministratorProposal.Status.PENDING
        and proposal.expires_at > now
    ):
        return "AWAITING_APPROVAL"
    if invitation:
        invitation_state = _staff_invitation_status(invitation, now)
        if invitation_state == "PENDING":
            return "PENDING_INVITATION"
        if invitation_state in {"EXPIRED", "CANCELLED"}:
            return invitation_state
    if has_historical_assignment is None:
        has_historical_assignment = StaffRoleAssignment.objects.filter(user=user).exists()
    if has_historical_assignment:
        return "FORMER"
    return "NO_ACCESS"


def _staff_row(user, request):
    assignments = getattr(user, "_directory_active_assignments", None)
    if assignments is None:
        assignments = list(
            StaffRoleAssignment.objects.active().select_related("role").filter(user=user).order_by("role__code")
        )
    else:
        assignments = list(assignments)
    current_role = assignments[0].role.code if assignments else None
    invitations = getattr(user, "_directory_invitations", None)
    invitation = invitations[0] if invitations else None
    proposals = getattr(user, "_directory_proposals", None)
    proposal = proposals[0] if proposals else None
    historical_assignments = getattr(user, "_directory_all_assignments", None)
    now = timezone.now()
    staff_state = _staff_access_state(
        user=user,
        assignments=assignments,
        invitation=invitation,
        proposal=proposal,
        now=now,
        has_historical_assignment=(None if historical_assignments is None else bool(historical_assignments)),
    )
    return {
        "user_id": user.pk,
        "person_id": getattr(user, "person_id", None),
        "display_name": f"{user.person.first_name} {user.person.last_name}".strip(),
        "login_email": _staff_email(user, request),
        "crm_role": current_role,
        "staff_access_state": staff_state,
        "account_state": user.account_lifecycle_state,
        "invitation_state": _staff_invitation_status(invitation, now) if invitation else None,
        "administrator_approval_state": proposal.status if proposal else None,
        "protected_account": bool(user.is_staff or user.is_superuser),
        "updated_at": getattr(user.person, "updated_at", user.date_joined),
    }


@extend_schema_view(get=extend_schema(operation_id="staff_directory_list"))
class StaffDirectoryView(generics.ListAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]
    pagination_class = StaffDirectoryPagination

    def get_queryset(self):
        params = StaffDirectoryQuerySerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)
        self.query = params.validated_data
        queryset = _staff_users_queryset().prefetch_related(
            Prefetch(
                "staff_role_assignments",
                queryset=StaffRoleAssignment.objects.active().select_related("role").order_by("role__code"),
                to_attr="_directory_active_assignments",
            ),
            Prefetch(
                "staff_role_assignments",
                queryset=StaffRoleAssignment.objects.all().only("id", "user_id"),
                to_attr="_directory_all_assignments",
            ),
            Prefetch(
                "staff_administrator_proposals_targeted",
                queryset=StaffAdministratorProposal.objects.filter(
                    status__in=(StaffAdministratorProposal.Status.PENDING, StaffAdministratorProposal.Status.APPROVED),
                ).order_by("-created_at"),
                to_attr="_directory_proposals",
            ),
        )
        q = self.query.get("q", "").strip()
        if q:
            name_query = Q(person__first_name__icontains=q) | Q(person__last_name__icontains=q)
            from staff_access.permissions import user_has_capability
            if user_has_capability(self.request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=self.request):
                name_query |= Q(email__icontains=q)
            queryset = queryset.filter(name_query)
        if self.query.get("role"):
            queryset = queryset.filter(staff_role_assignments__role__code=self.query["role"], staff_role_assignments__is_active=True, staff_role_assignments__revoked_at__isnull=True)
        ordering = self.query.get("ordering", "name")
        if ordering in ("name", "-name"):
            queryset = queryset.order_by(f"{'' if ordering == 'name' else '-'}person__last_name", f"{'' if ordering == 'name' else '-'}person__first_name", "pk")
        else:
            queryset = queryset.order_by(ordering, "pk")
        return queryset

    def list(self, request, *args, **kwargs):
        users = list(self.filter_queryset(self.get_queryset()))
        if users:
            user_ids = [user.pk for user in users]
            user_emails = [user.email for user in users]
            invitations_by_user_id = {}
            invitations_by_email = {}
            invitations = StaffInvitation.objects.filter(
                Q(target_user_id__in=user_ids) | Q(intended_email__in=user_emails),
            ).order_by("-created_at")
            for invitation in invitations:
                if invitation.target_user_id and invitation.target_user_id not in invitations_by_user_id:
                    invitations_by_user_id[invitation.target_user_id] = invitation
                if invitation.intended_email not in invitations_by_email:
                    invitations_by_email[invitation.intended_email] = invitation
            for user in users:
                candidates = [
                    invitation
                    for invitation in (
                        invitations_by_user_id.get(user.pk),
                        invitations_by_email.get(user.email),
                    )
                    if invitation is not None
                ]
                user._directory_invitations = [max(candidates, key=lambda item: item.created_at)] if candidates else []
        rows = [_staff_row(user, request) for user in users]
        known_emails = {user.email for user in users}
        from staff_access.permissions import user_has_capability
        email_search_allowed = bool(request.user.is_superuser) or user_has_capability(
            request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request,
        )
        for invitation in StaffInvitation.objects.filter(accepted_at__isnull=True).order_by("-created_at"):
            if invitation.intended_email in known_emails:
                continue
            rows.append({
                "user_id": None,
                "person_id": None,
                "display_name": f"{invitation.first_name} {invitation.last_name}".strip(),
                "login_email": invitation.intended_email if email_search_allowed else _mask_email(invitation.intended_email),
                "crm_role": (invitation.pending_role_codes or [None])[0],
                "staff_access_state": "PENDING_INVITATION" if _staff_invitation_status(invitation) == "PENDING" else _staff_invitation_status(invitation),
                "account_state": None,
                "invitation_state": _staff_invitation_status(invitation),
                "administrator_approval_state": None,
                "protected_account": False,
                "updated_at": invitation.updated_at,
            })
        q = self.query.get("q", "").strip().lower()
        if q:
            rows = [row for row in rows if q in row["display_name"].lower() or (email_search_allowed and row["login_email"] and q in row["login_email"].lower())]
        if self.query.get("role"):
            rows = [row for row in rows if row["crm_role"] == self.query["role"]]
        staff_state = self.query.get("staff_state")
        account_state = self.query.get("account_state")
        if staff_state:
            rows = [row for row in rows if row["staff_access_state"] == staff_state]
        if account_state:
            rows = [row for row in rows if row["account_state"] == account_state]
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(rows, request, view=self)
        serializer = StaffDirectorySerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


def _staff_invitation_status(invitation, now=None):
    now = now or timezone.now()
    if invitation.accepted_at:
        return "ACCEPTED"
    if invitation.revoked_at:
        return "CANCELLED"
    if invitation.superseded_at:
        return "SUPERSEDED"
    if invitation.expires_at <= now:
        return "EXPIRED"
    return "PENDING"


def _staff_invitation_actions(invitation, actor):
    actionable = not any((invitation.accepted_at, invitation.revoked_at, invitation.superseded_at))
    protected_target = bool(
        invitation.target_user_id
        and (
            invitation.target_user_id == actor.pk
            or invitation.target_user.is_staff
            or invitation.target_user.is_superuser
        )
    )
    return actionable and not protected_target, actionable and not protected_target


def _staff_invitation_row(invitation, request, now=None):
    can_disclose_email = bool(
        request.user.is_superuser
        or user_has_capability(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request)
    )
    target = invitation.target_user
    person = getattr(target, "person", None) if target else None
    display_name = (
        f"{person.first_name} {person.last_name}".strip()
        if person else f"{invitation.first_name} {invitation.last_name}".strip()
    )
    try:
        delivery_job = invitation.transactional_email_job
    except TransactionalEmailJob.DoesNotExist:
        delivery_job = None
    can_resend, can_cancel = _staff_invitation_actions(invitation, request.user)
    return {
        "public_id": invitation.public_id,
        "target_user_id": invitation.target_user_id,
        "display_name": display_name,
        "login_email": invitation.intended_email if can_disclose_email else _mask_email(invitation.intended_email),
        "requested_role": (invitation.pending_role_codes or [None])[0],
        "status": _staff_invitation_status(invitation, now),
        "delivery_status": delivery_job.status if delivery_job else None,
        "created_at": invitation.created_at,
        "expires_at": invitation.expires_at,
        "accepted_at": invitation.accepted_at,
        "can_resend": can_resend,
        "can_cancel": can_cancel,
    }


class StaffInvitationDirectoryView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]
    pagination_class = StaffDirectoryPagination

    def get(self, request):
        params = StaffInvitationDirectoryQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        query = params.validated_data
        can_search_email = bool(
            request.user.is_superuser
            or user_has_capability(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request)
        )
        queryset = StaffInvitation.objects.select_related("target_user__person").prefetch_related("transactional_email_job").order_by("-created_at", "-pk")
        search = query.get("q", "").strip()
        if search:
            name_query = Q(first_name__icontains=search) | Q(last_name__icontains=search)
            if can_search_email:
                name_query |= Q(intended_email__icontains=search)
            queryset = queryset.filter(name_query)
        if query.get("role"):
            queryset = queryset.filter(pending_role_codes__contains=[query["role"]])
        if query.get("delivery_status"):
            queryset = queryset.filter(transactional_email_job__status=query["delivery_status"])
        now = timezone.now()
        rows = [_staff_invitation_row(invitation, request, now) for invitation in queryset]
        if query.get("status"):
            rows = [row for row in rows if row["status"] == query["status"]]
        if query.get("delivery_status"):
            rows = [row for row in rows if row["delivery_status"] == query["delivery_status"]]
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(StaffInvitationDirectorySerializer(page, many=True).data)

    def post(self, request):
        # Preserve the historical create endpoint while GET serves the directory.
        input_serializer = StaffInvitationCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation = create_staff_invitation(actor_user=request.user, **input_serializer.validated_data)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        return Response(invitation_response(invitation), status=status.HTTP_201_CREATED)


def _staff_detail(user, request):
    row = _staff_row(user, request)
    row["person"] = {
        "id": user.person_id,
        "first_name": user.person.first_name,
        "last_name": user.person.last_name,
        "primary_email": (
            user.person.primary_email
            if getattr(request.user, "is_superuser", False)
            or user_has_capability(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request)
            else _mask_email(user.person.primary_email)
        ) if user.person.primary_email else None,
    }
    row["role_assignments"] = list(StaffRoleAssignment.objects.filter(user=user).select_related("role").order_by("-assigned_at").values(
        "id", "role__code", "role_family", "is_active", "assigned_at", "revoked_at",
    ))
    from notifications.models import TransactionalEmailJob
    invitations = []
    for invitation in StaffInvitation.objects.filter(intended_email=user.email).order_by("-created_at")[:20]:
        job = TransactionalEmailJob.objects.filter(staff_invitation=invitation).first()
        invitations.append({
            "public_id": invitation.public_id,
            "expires_at": invitation.expires_at,
            "accepted_at": invitation.accepted_at,
            "revoked_at": invitation.revoked_at,
            "superseded_at": invitation.superseded_at,
            "created_at": invitation.created_at,
            "requested_role": (invitation.pending_role_codes or [None])[0],
            "delivery_status": job.status if job else None,
            "can_resend": not any((invitation.accepted_at, invitation.revoked_at, invitation.superseded_at)) and invitation.target_user_id != user.pk and not user.is_staff and not user.is_superuser,
            "can_cancel": not any((invitation.accepted_at, invitation.revoked_at, invitation.superseded_at)) and invitation.target_user_id != user.pk and not user.is_staff and not user.is_superuser,
        })
    row["invitations"] = invitations
    row["administrator_proposals"] = list(StaffAdministratorProposal.objects.filter(target_user=user).order_by("-created_at").values(
        "public_id", "operation", "status", "expires_at", "created_at", "decided_at", "effected_at",
    )[:20])
    safe_target = user.pk != request.user.pk and not user.is_staff and not user.is_superuser
    email_changes = []
    for change in StaffEmailChangeRequest.objects.filter(user=user).select_related("created_by").order_by("-created_at")[:20]:
        if change.verified_at:
            state = "COMPLETED"
        elif change.cancelled_at:
            state = "CANCELLED"
        elif change.superseded_at:
            state = "SUPERSEDED"
        elif change.expires_at <= timezone.now():
            state = "EXPIRED"
        else:
            state = "PENDING"
        email_changes.append({
            "request_id": change.pk,
            "requested_email": change.requested_email if user_has_capability(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request=request) else _mask_email(change.requested_email),
            "status": state,
            "created_at": change.created_at,
            "expires_at": change.expires_at,
            "created_by_id": change.created_by_id,
            "can_cancel": state == "PENDING" and safe_target,
        })
    row["email_change_requests"] = email_changes
    active_crm_role = bool(row["crm_role"])
    row["can_change_role"] = active_crm_role and safe_target
    row["can_deactivate"] = active_crm_role and safe_target
    row["can_reactivate"] = (
        not active_crm_role
        and safe_target
        and user.is_active
        and user.has_usable_password()
        and user.account_lifecycle_state == User.AccountLifecycleState.ACTIVE
        and has_prior_operational_staff_access(user)
    )
    row["can_disable_account"] = safe_target and user.account_lifecycle_state == User.AccountLifecycleState.ACTIVE
    row["can_enable_account"] = safe_target and user.account_lifecycle_state == User.AccountLifecycleState.DISABLED
    row["can_send_password_reset"] = (
        safe_target
        and user.person.record_type == Person.RecordType.STAFF
        and user.account_lifecycle_state == User.AccountLifecycleState.ACTIVE
        and user.has_usable_password()
    )
    row["can_propose_administrator_promotion"] = can_propose_existing_administrator(
        actor_user=request.user,
        target_user=user,
    )
    row["can_change_login_email"] = safe_target and user.person.record_type == Person.RecordType.STAFF and user.account_lifecycle_state == User.AccountLifecycleState.ACTIVE
    if can_read_privacy_administration(request.user):
        row["privacy_summary"] = {"status": "AVAILABLE", **get_privacy_capability_projection(user)}
    else:
        row["privacy_summary"] = {
            "status": "UNAVAILABLE",
            "reason": "PRIVACY_AUTHORIZATION_REQUIRED",
        }
    return row


@extend_schema_view(get=extend_schema(operation_id="staff_directory_retrieve"))
class StaffDirectoryDetailView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]

    def get(self, request, user_id):
        user = _staff_users_queryset().filter(pk=user_id).first()
        if user is None:
            return Response({"detail": "Staff record not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(StaffDirectoryDetailSerializer(_staff_detail(user, request)).data)


class StaffRolePreviewView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffRolePreviewSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            requested_role = StaffRole.objects.get(
                code=serializer.validated_data["role_code"],
                family=StaffRole.CRM_ROLE_FAMILY,
                is_active=True,
            )
            from staff_access.authorization import authorize_staff_operation, StaffOperation
            authorize_staff_operation(
                actor=request.user,
                target=target,
                operation=StaffOperation.ROLE_CHANGE,
                request=request,
            )
            if not can_read_privacy_administration(request.user):
                raise DrfPermissionDenied("An authorized privacy administrator is required.")
            if target.person.record_type != Person.RecordType.STAFF or not target.is_active:
                raise DjangoValidationError("Role previews require an active STAFF user.")
            if not any(
                assignment.is_active
                and assignment.revoked_at is None
                and assignment.role.is_active
                and assignment.role.family == StaffRole.CRM_ROLE_FAMILY
                for assignment in target.staff_role_assignments.select_related("role")
            ):
                raise DjangoValidationError("Role previews require an existing active CRM role.")
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except StaffRole.DoesNotExist:
            raise serializers.ValidationError({"role_code": "Only an active canonical CRM role is valid."})
        current = get_privacy_capability_projection(target)
        active_grant_codes = {
            item["code"] for item in current["capabilities"]
            if item["individual_grant_state"] == StaffCapabilityAssignment.State.ACTIVE
        }
        proposed = get_privacy_capability_projection(
            target,
            role_codes={requested_role.code},
            suspend_active_grant_codes=active_grant_codes,
        )
        current_by_code = {item["code"]: item for item in current["capabilities"]}
        proposed_by_code = {item["code"]: item for item in proposed["capabilities"]}
        return Response({
            "status": "HYPOTHETICAL",
            "target_user_id": target.pk,
            "current_role_codes": current["role_codes"],
            "proposed_role_code": requested_role.code,
            "current": current,
            "proposed": proposed,
            "gained": sorted(code for code in proposed_by_code if proposed_by_code[code]["effective"] and not current_by_code[code]["effective"]),
            "lost": sorted(code for code in current_by_code if current_by_code[code]["effective"] and not proposed_by_code[code]["effective"]),
            "retained_restrictions": sorted(item["code"] for item in proposed["capabilities"] if item["individual_restriction_active"]),
            "suspended_grants": sorted(item["code"] for item in proposed["capabilities"] if item["suspended_grant"]),
            "grants_to_suspend": sorted(active_grant_codes),
        })


class StaffActivityHistoryView(generics.ListAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [StaffAdminPermission]
    pagination_class = StaffDirectoryPagination

    def get_queryset(self):
        user = _staff_users_queryset().filter(pk=self.kwargs["user_id"]).first()
        if user is None:
            from rest_framework.exceptions import NotFound
            raise NotFound("Staff record not found.")
        staff_actions = STAFF_ACTIVITY_ACTIONS - {AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED}
        return AuditEvent.objects.filter(
            (Q(action__in=staff_actions) | Q(metadata__event_type__startswith="STAFF_") | Q(metadata__event_type__startswith="ADMINISTRATIVE_")),
        ).filter(Q(entity_id=str(user.pk)) | Q(metadata__target_user_id=str(user.pk))).select_related("actor_user__person").order_by("-occurred_at", "-pk")

    def list(self, request, *args, **kwargs):
        events = self.filter_queryset(self.get_queryset())
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(events, request, view=self)
        capability_ids = {
            event.metadata.get("capability_id")
            for event in page
            if isinstance(event.metadata, dict) and event.metadata.get("capability_id") is not None
        }
        capability_codes = {
            str(capability_id): code
            for capability_id, code in CapabilityDefinition.objects.filter(pk__in=capability_ids).values_list("pk", "code")
        }
        data = [{
            "id": event.pk,
            "event_type": event.action,
            "event_code": event.metadata.get("event_type") if isinstance(event.metadata, dict) else None,
            "operation": event.metadata.get("operation") if isinstance(event.metadata, dict) else None,
            "occurred_at": event.occurred_at,
            "actor": ({
                "id": event.actor_user_id,
                "email": event.actor_user.email,
                "display_name": event.actor_user.get_full_name() or None,
            } if event.actor_user else None),
            "outcome": event.metadata.get("outcome") if isinstance(event.metadata, dict) else None,
            "reason": event.metadata.get("reason") if isinstance(event.metadata, dict) else None,
            "previous_role": event.metadata.get("previous_role_code") if isinstance(event.metadata, dict) else None,
            "new_role": event.metadata.get("new_role_code") if isinstance(event.metadata, dict) else None,
            "capability_code": capability_codes.get(str(event.metadata.get("capability_id"))) if isinstance(event.metadata, dict) else None,
        } for event in page]
        return paginator.get_paginated_response(StaffActivitySerializer(data, many=True).data)


class OrdinaryGovernancePermission(IsAuthenticated):
    message = "An active, non-superuser privacy administrator is required."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            record_governance_authorization_failure(request=request, denial_code="AUTHENTICATION_REQUIRED")
            return False
        if request.user.is_superuser:
            record_governance_authorization_failure(request=request, denial_code="SUPERUSER_WRONG_EXECUTION_PATH")
            return False
        allowed = user_has_capability(request.user, CapabilityDefinition.STAFF_CAPABILITY_ADMIN, request=request)
        if not allowed:
            record_governance_authorization_failure(request=request, denial_code="STAFF_CAPABILITY_ADMIN_REQUIRED", operation=request.data.get("operation"))
        return allowed


class SuperuserGovernancePermission(IsAuthenticated):
    message = "An active Django superuser with CRM access is required."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            record_governance_authorization_failure(request=request, denial_code="AUTHENTICATION_REQUIRED")
            return False
        if not request.user.is_active or not request.user.is_superuser:
            record_governance_authorization_failure(request=request, denial_code="SUPERUSER_REQUIRED")
            return False
        allowed = user_has_any_active_staff_role(request.user, StaffRole.canonical_codes())
        if not allowed:
            record_governance_authorization_failure(request=request, denial_code="CRM_ROLE_REQUIRED")
        return allowed


class GovernanceReadPermission(IsAuthenticated):
    """Allow governed reads to ordinary privacy admins or CRM superusers."""

    message = "An authorized privacy administrator is required."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            record_governance_authorization_failure(request=request, denial_code="AUTHENTICATION_REQUIRED")
            return False
        if not request.user.is_active:
            record_governance_authorization_failure(request=request, denial_code="INACTIVE_ACCOUNT")
            return False
        if request.user.is_superuser:
            allowed = is_eligible_privacy_superuser(request.user) and user_has_any_active_staff_role(
                request.user,
                StaffRole.canonical_codes(),
            )
            if not allowed:
                record_governance_authorization_failure(request=request, denial_code="CRM_ROLE_REQUIRED")
            return allowed
        if getattr(request.user.person, "record_type", None) != Person.RecordType.STAFF:
            record_governance_authorization_failure(request=request, denial_code="STAFF_PERSON_REQUIRED")
            return False
        allowed = user_has_capability(
            request.user,
            CapabilityDefinition.STAFF_CAPABILITY_ADMIN,
            request=request,
        )
        if not allowed:
            record_governance_authorization_failure(request=request, denial_code="STAFF_CAPABILITY_ADMIN_REQUIRED")
        return allowed


def _governance_error(error):
    if isinstance(error, DjangoValidationError):
        return serializers.ValidationError(
            error.message_dict if hasattr(error, "message_dict") else error.messages
        )
    if isinstance(error, PermissionError):
        from rest_framework.exceptions import PermissionDenied

        return PermissionDenied(str(error))
    if isinstance(error, (CapabilityDefinition.DoesNotExist, StaffRole.DoesNotExist, User.DoesNotExist)):
        return serializers.ValidationError("The requested governance target was not found.")
    return serializers.ValidationError(str(error))


def _governance_denial_code(error):
    message = str(error).lower()
    if "proposer" in message and "approve" in message:
        return "SELF_APPROVAL_PROHIBITED"
    if "self" in message:
        return "SELF_ADMINISTRATION_PROHIBITED"
    if "target" in message and "eligible" in message:
        return "TARGET_INELIGIBLE"
    if "policy" in message and "stale" in message:
        return "STALE_POLICY"
    if "restricted" in message:
        return "ACTIVE_RESTRICTION"
    if "superuser" in message:
        return "SUPERUSER_AUTHORITY_REQUIRED"
    return "GOVERNANCE_POLICY_DENIED"


def _is_security_relevant_validation(error):
    message = str(error).lower()
    return any(token in message for token in (
        "acting user", "active staff", "canonical crm role", "eligible",
        "restricted", "self-approval", "self administration",
    ))


def _pending_proposal_conflict(*, target_user=None, role=None, capability=None):
    filters = {"status": CapabilityProposal.Status.PENDING, "capability": capability}
    filters["target_user" if target_user is not None else "role"] = target_user or role
    proposal = CapabilityProposal.objects.filter(**filters).order_by("pk").first()
    payload = {
        "code": "PENDING_PROPOSAL_EXISTS",
        "detail": "A pending governance proposal already exists for this target and capability.",
    }
    if proposal is not None:
        payload["proposal_id"] = str(proposal.public_id)
    return Response(payload, status=status.HTTP_409_CONFLICT)


def _safe_state_summary(snapshot):
    snapshot = snapshot or {}
    if snapshot.get("target_kind") == "role_default":
        role_default = snapshot.get("role_default") or {}
        return {
            "target_kind": "role_default",
            "role_active": bool(snapshot.get("role_active")),
            "enabled": role_default.get("enabled"),
        }
    assignment = snapshot.get("assignment") or {}
    restriction = snapshot.get("restriction") or {}
    return {
        "target_kind": "individual",
        "target_active": bool(snapshot.get("target_user_is_active")),
        "active_role_codes": list(snapshot.get("target_active_role_codes") or []),
        "assignment_state": assignment.get("state"),
        "restriction_active": bool(restriction.get("active")),
    }


def _proposal_payload(proposal, *, actor=None):
    decision = getattr(proposal, "decision", None)
    permitted_actions = []
    if proposal.status == CapabilityProposal.Status.PENDING and actor is not None:
        if not actor.is_superuser:
            permitted_actions = ["cancel"] if proposal.proposed_by_id == actor.pk else ["approve", "reject"]
    return {
        "public_id": str(proposal.public_id),
        "operation": proposal.operation,
        "status": proposal.status,
        "role_id": proposal.role_id,
        "role_code": proposal.role.code if proposal.role_id else None,
        "target_user_id": proposal.target_user_id,
        "capability": proposal.capability.code,
        "proposed_by_id": proposal.proposed_by_id,
        "reason": proposal.reason,
        "policy_version": proposal.policy_version,
        "expected_target_state": _safe_state_summary(proposal.expected_target_state),
        "expires_at": proposal.expires_at,
        "created_at": proposal.created_at,
        "resolved_at": proposal.resolved_at,
        "resolution_reason": proposal.resolution_reason,
        "decision": None if decision is None else {
            "outcome": decision.outcome,
            "decided_by_id": decision.decided_by_id,
            "reason": decision.reason,
            "policy_version": decision.policy_version,
            "created_at": decision.created_at,
        },
        "permitted_actions": permitted_actions,
        "history_entry_type": "proposal",
        "actor_user_id": proposal.proposed_by_id,
        "timestamp": proposal.created_at,
        "target_label": f"Role {proposal.role.code}" if proposal.role_id else f"User {proposal.target_user_id}",
        "proposed_state": _safe_state_summary(proposal.expected_target_state),
        "superuser_operation": False,
    }


def _direct_audit_history_payload(event):
    metadata = event.metadata or {}
    changes = event.changes or {}
    capability_id = metadata.get("capability_id")
    capability = CapabilityDefinition.objects.filter(pk=capability_id).values_list("code", flat=True).first()
    role_id = metadata.get("target_role_id")
    target_user_id = metadata.get("target_user_id")
    return {
        "public_id": f"audit-{hashlib.sha256(f'audit:{event.pk}'.encode()).hexdigest()[:24]}",
        "history_entry_type": "audit",
        "operation": metadata.get("operation", "GOVERNANCE_MUTATION"),
        "status": "APPROVED",
        "role_id": role_id,
        "role_code": StaffRole.objects.filter(pk=role_id).values_list("code", flat=True).first() if role_id else None,
        "target_user_id": target_user_id,
        "target_label": f"Role {StaffRole.objects.filter(pk=role_id).values_list('code', flat=True).first()}" if role_id else f"User {target_user_id}",
        "capability": capability or "UNKNOWN",
        "actor_user_id": event.actor_user_id,
        "timestamp": event.occurred_at,
        "reason": metadata.get("reason"),
        "proposed_state": changes.get("before") if "before" in changes else _safe_state_summary(changes.get("before_state")),
        "resulting_state": changes.get("after") if "after" in changes else _safe_state_summary(changes.get("after_state")),
        "decision": {"outcome": "APPLIED", "decided_by_id": event.actor_user_id, "created_at": event.occurred_at},
        "superuser_operation": metadata.get("superuser_authority") is True,
        "permitted_actions": [],
    }


def _governance_objects(data):
    capability = CapabilityDefinition.objects.get(code=data["capability"], is_active=True)
    role = None
    target = None
    if data["operation"] in CapabilityProposal.ROLE_DEFAULT_OPERATIONS:
        role = StaffRole.objects.get(pk=data["role_id"])
    else:
        target = User.objects.select_related("person").get(pk=data["target_user_id"])
    return capability, role, target


def _action_execution_mode(*, actor, capability, operation):
    if actor.is_superuser:
        return "DIRECT_SUPERUSER"
    if (
        capability.code == CapabilityDefinition.STAFF_CAPABILITY_ADMIN
        and operation in {
            CapabilityProposal.Operation.INDIVIDUAL_GRANT,
            CapabilityProposal.Operation.INDIVIDUAL_RESTORE,
            CapabilityProposal.Operation.INDIVIDUAL_UNRESTRICT,
        }
    ):
        return "PROPOSAL"
    return "DIRECT"


class StaffEffectiveAccessView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, HasCrmOperationalAccess]

    @extend_schema(
        operation_id="staff_effective_access_me",
        summary="Get the current CRM access projection",
        description=(
            "Returns the backend-evaluated CRM access projection for the authenticated Staff CRM session. "
            "Only the approved CRM capability projection is disclosed to the session-authenticated CRM."
        ),
        responses={
            200: EffectiveAccessSerializer,
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have an active operational CRM role."),
        },
        tags=["Staff Access"],
    )
    def get(self, request):
        with transaction.atomic():
            policy_state = CapabilityPolicyState.objects.select_for_update().get(
                singleton_key=1,
                key=CAPABILITY_POLICY_STATE_KEY,
            )
            capability_codes = get_effective_capability_codes_for_user(
                request.user,
                requested_codes=CRM_EFFECTIVE_ACCESS_DISCLOSURE_ALLOWLIST,
                request=request,
            )
            data = {
                "capability_codes": sorted(capability_codes),
                "policy_version": policy_state.version,
            }

        response = Response(EffectiveAccessSerializer(data).data)
        response["Cache-Control"] = "private, no-store"
        return response


@extend_schema_view(get=extend_schema(operation_id="staff_governance_targets_retrieve"))
class GovernanceTargetDetailView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [GovernanceReadPermission]

    def get(self, request, user_id):
        try:
            target = User.objects.select_related("person").get(pk=user_id)
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if target.person.record_type != Person.RecordType.STAFF:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        assignments = StaffCapabilityAssignment.objects.filter(
            user=target,
            state__in=(
                StaffCapabilityAssignment.State.ACTIVE,
                StaffCapabilityAssignment.State.SUSPENDED,
                StaffCapabilityAssignment.State.REVOKED,
            ),
        ).select_related("capability")
        restrictions = StaffCapabilityRestriction.objects.active().filter(user=target).select_related("capability")
        role_assignments = target.staff_role_assignments.select_related("role").order_by("role__code")
        active_role_codes = {
            item.role.code for item in role_assignments
            if item.is_active and item.role.is_active and item.role.code in StaffRole.canonical_codes()
        }
        projection = get_privacy_capability_projection(target)
        projection_by_code = {item["code"]: item for item in projection["capabilities"]}
        pending_target_proposals = {
            item.capability_id: item for item in CapabilityProposal.objects.filter(
                target_user=target,
                status=CapabilityProposal.Status.PENDING,
            ).order_by("-created_at")
        }
        target_is_eligible = (
            (request.user.is_superuser or target.pk != request.user.pk)
            and target.is_active
            and target.person.record_type == Person.RecordType.STAFF
            and any(item.is_active and item.role.is_active and item.role.code in StaffRole.canonical_codes() for item in role_assignments)
        )
        capability_state = {}
        for capability in CapabilityDefinition.objects.filter(is_active=True).order_by("code"):
            assignment = next((item for item in assignments if item.capability_id == capability.pk), None)
            restriction = next((item for item in restrictions if item.capability_id == capability.pk and item.is_active), None)
            pending = pending_target_proposals.get(capability.pk)
            projected = projection_by_code[capability.code]
            effective = projected["effective"]
            effective_sources = projected["sources"]
            effective_reason = "Effective through the centralized privacy evaluator."
            if "INDIVIDUAL_RESTRICTION" in effective_sources:
                effective_reason = "Explicit restriction overrides grants and role defaults."
            elif not projection["account_eligible"]:
                effective_reason = "The target account is not eligible for ordinary privacy permissions."
            elif not projection["staff_eligible"] or not projection["active_role"]:
                effective_reason = "The target is not an eligible active Staff user."
            elif projected["suspended_grant"]:
                effective_reason = "The individual assignment is suspended and remains ineffective."
            explanation = {
                "effective": effective,
                "sources": effective_sources,
                "reason": effective_reason,
                "pending_change": None if pending is None else {"operation": pending.operation, "status": pending.status},
            }
            actions = []
            if not target_is_eligible:
                capability_state[capability.code] = {
                    "assignment_state": None if assignment is None else assignment.state,
                    "restriction_active": restriction is not None,
                    "permitted_actions": [],
                    "permitted_action_modes": {},
                    "effective": effective,
                    "effective_explanation": explanation,
                }
                continue
            if (assignment is None or assignment.state == StaffCapabilityAssignment.State.REVOKED) and restriction is None:
                actions.append(CapabilityProposal.Operation.INDIVIDUAL_GRANT)
            elif assignment is not None and assignment.state == StaffCapabilityAssignment.State.SUSPENDED and restriction is None:
                actions.append(CapabilityProposal.Operation.INDIVIDUAL_RESTORE)
            if assignment is not None and assignment.state == StaffCapabilityAssignment.State.ACTIVE:
                if capability.code == CapabilityDefinition.STAFF_CAPABILITY_ADMIN:
                    actions.append(CapabilityProposal.Operation.INDIVIDUAL_SUSPEND)
                actions.append(CapabilityProposal.Operation.INDIVIDUAL_REVOKE)
            if restriction is None:
                actions.append(CapabilityProposal.Operation.INDIVIDUAL_RESTRICT)
            else:
                actions.append(CapabilityProposal.Operation.INDIVIDUAL_UNRESTRICT)
            action_modes = {
                action: _action_execution_mode(
                    actor=request.user,
                    capability=capability,
                    operation=action,
                )
                for action in actions
            }
            capability_state[capability.code] = {
                "assignment_state": None if assignment is None else assignment.state,
                "restriction_active": restriction is not None,
                "permitted_actions": sorted(set(actions)),
                "permitted_action_modes": action_modes,
                "effective": effective,
                "effective_explanation": explanation,
            }

        return Response({
            "target_user_id": target.pk,
            "person_id": target.person_id,
            "is_active": target.is_active,
            "record_type": target.person.record_type,
            "staff_roles": [
                {"id": item.role_id, "code": item.role.code, "is_active": item.is_active and item.role.is_active}
                for item in role_assignments
                if item.is_active and item.revoked_at is None and item.role.is_active and item.role.code in StaffRole.canonical_codes()
            ],
            "capabilities": capability_state,
        })


@extend_schema_view(get=extend_schema(operation_id="staff_governance_targets_list"))
class GovernanceStaffDirectoryView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [GovernanceReadPermission]

    def get(self, request):
        query = str(request.query_params.get("q", "")).strip()
        try:
            page = max(1, int(request.query_params.get("page", 1)))
            page_size = min(50, max(1, int(request.query_params.get("page_size", 25))))
        except (TypeError, ValueError):
            raise serializers.ValidationError("Invalid pagination parameters.")
        users = User.objects.select_related("person").filter(
            person__record_type=Person.RecordType.STAFF,
        ).order_by("person__last_name", "person__first_name", "pk")
        if query:
            users = users.filter(
                Q(person__first_name__icontains=query)
                | Q(person__last_name__icontains=query)
            )
        total = users.count()
        rows = []
        for target in users[(page - 1) * page_size : page * page_size]:
            role_rows = list(target.staff_role_assignments.select_related("role").order_by("role__code"))
            active_roles = [
                row.role.code for row in role_rows
                if row.is_active and row.role.is_active and row.role.code in StaffRole.canonical_codes()
            ]
            rows.append({
                "user_id": target.pk,
                "display_name": f"{target.person.first_name} {target.person.last_name}".strip(),
                "record_type": target.person.record_type,
                "is_active": target.is_active,
                "role_codes": active_roles,
                "eligible": bool(target.is_active and len(active_roles) == 1),
                "can_manage_privacy_permissions": (request.user.is_superuser or target.pk != request.user.pk) and bool(target.is_active and len(active_roles) == 1),
            })
        return Response({"count": total, "page": page, "page_size": page_size, "results": rows})


class GovernanceRoleDefaultsView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [GovernanceReadPermission]

    def get(self, request):
        defaults = {
            (row.role_id, row.capability_id): row
            for row in RoleCapabilityDefault.objects.select_related("role", "capability")
        }
        pending_keys = set(
            CapabilityProposal.objects.filter(
                status=CapabilityProposal.Status.PENDING,
                role__isnull=False,
            ).values_list("role_id", "capability_id")
        )
        roles = StaffRole.objects.filter(
            code__in=StaffRole.canonical_codes(),
            is_active=True,
        ).order_by("code")
        capabilities = CapabilityDefinition.objects.filter(is_active=True).order_by("code")
        rows = []
        for role in roles:
            for capability in capabilities:
                row = defaults.get((role.pk, capability.pk))
                is_enabled = False if row is None else row.is_enabled
                rows.append({
                    "id": None if row is None else row.pk,
                    "role_id": role.pk,
                    "role_code": role.code,
                    "capability": capability.code,
                    "is_enabled": is_enabled,
                    "permitted_actions": [] if (role.pk, capability.pk) in pending_keys and not request.user.is_superuser else [
                        CapabilityProposal.Operation.ROLE_DEFAULT_DISABLE
                        if is_enabled
                        else CapabilityProposal.Operation.ROLE_DEFAULT_ENABLE
                    ],
                    "execution_mode": "DIRECT_SUPERUSER" if request.user.is_superuser else "PROPOSAL",
                })
        return Response({
            "policy_version": CapabilityPolicyState.objects.get(
                singleton_key=1, key=CAPABILITY_POLICY_STATE_KEY
            ).version,
            "role_defaults": rows,
        })


@extend_schema_view(post=extend_schema(operation_id="staff_governance_proposals_create"))
class GovernanceProposalCreateView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [OrdinaryGovernancePermission]

    def post(self, request):
        serializer = CapabilityGovernanceMutationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            capability, role, target = _governance_objects(serializer.validated_data)
            operation = serializer.validated_data["operation"]
            if operation not in CapabilityProposal.ROLE_DEFAULT_OPERATIONS and not (
                capability.code == "STAFF_CAPABILITY_ADMIN"
                and operation in {
                    CapabilityProposal.Operation.INDIVIDUAL_GRANT,
                    CapabilityProposal.Operation.INDIVIDUAL_RESTORE,
                    CapabilityProposal.Operation.INDIVIDUAL_UNRESTRICT,
                }
            ):
                record_governance_authorization_failure(
                    request=request,
                    denial_code="INVALID_EXECUTION_MODE",
                    operation=operation,
                )
                raise serializers.ValidationError(
                    "This operation is not available through the proposal workflow."
                )
            proposal = create_capability_proposal(
                actor_user=request.user,
                operation=operation,
                capability=capability,
                reason=serializer.validated_data["reason"],
                role=role,
                target_user=target,
                request=request,
            )
        except IntegrityError:
            return _pending_proposal_conflict(target_user=target, role=role, capability=capability)
        except (DjangoValidationError, PermissionError, CapabilityDefinition.DoesNotExist, StaffRole.DoesNotExist, User.DoesNotExist) as error:
            if isinstance(error, PermissionError) or _is_security_relevant_validation(error):
                record_governance_authorization_failure(request=request, denial_code=_governance_denial_code(error), operation=serializer.validated_data.get("operation"))
            raise _governance_error(error)
        return Response(_proposal_payload(proposal, actor=request.user), status=status.HTTP_201_CREATED)


class GovernanceIndividualChangeView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [OrdinaryGovernancePermission]

    def post(self, request):
        serializer = CapabilityGovernanceMutationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["operation"] in CapabilityProposal.ROLE_DEFAULT_OPERATIONS:
            record_governance_authorization_failure(
                request=request,
                denial_code="INVALID_EXECUTION_MODE",
                operation=data.get("operation"),
            )
            raise serializers.ValidationError("Role-default changes must use the proposal workflow.")
        try:
            capability, _role, target = _governance_objects(data)
            proposal = apply_individual_capability_change(
                actor_user=request.user,
                target_user=target,
                capability=capability,
                operation=data["operation"],
                reason=data["reason"],
                request=request,
            )
        except IntegrityError:
            return _pending_proposal_conflict(target_user=target, capability=capability)
        except (DjangoValidationError, PermissionError, CapabilityDefinition.DoesNotExist, User.DoesNotExist) as error:
            if isinstance(error, PermissionError) or _is_security_relevant_validation(error):
                record_governance_authorization_failure(request=request, denial_code=_governance_denial_code(error), operation=data.get("operation"))
            raise _governance_error(error)
        return Response(_proposal_payload(proposal, actor=request.user))


@extend_schema_view(post=extend_schema(operation_id="staff_governance_proposals_action"))
class GovernanceProposalActionView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [OrdinaryGovernancePermission]

    def post(self, request, proposal_id, action):
        serializer = CapabilityProposalDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            proposal = CapabilityProposal.objects.get(public_id=proposal_id)
        except CapabilityProposal.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            if action == "approve":
                result = approve_capability_proposal(proposal=proposal, actor_user=request.user, request=request)
            elif action == "reject":
                if not serializer.validated_data.get("reason"):
                    raise serializers.ValidationError({"reason": "A rejection reason is required."})
                result = reject_capability_proposal(proposal=proposal, actor_user=request.user, reason=serializer.validated_data["reason"], request=request)
            elif action == "cancel":
                if not serializer.validated_data.get("reason"):
                    raise serializers.ValidationError({"reason": "A cancellation reason is required."})
                result = cancel_capability_proposal(proposal=proposal, actor_user=request.user, reason=serializer.validated_data["reason"], request=request)
            else:
                return Response({"detail": "Unknown proposal action."}, status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, PermissionError) as error:
            if isinstance(error, PermissionError):
                record_governance_authorization_failure(request=request, denial_code=_governance_denial_code(error), operation=action)
            raise _governance_error(error)
        return Response(_proposal_payload(result, actor=request.user))


class GovernanceHistoryView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [GovernanceReadPermission]

    def get(self, request, history_type):
        proposals = CapabilityProposal.objects.select_related("role", "target_user", "capability", "proposed_by").prefetch_related("decision")
        if history_type == "individual":
            proposals = proposals.filter(target_user__isnull=False)
        elif history_type == "role-defaults":
            proposals = proposals.filter(role__isnull=False)
        elif history_type == "decisions":
            proposals = proposals.filter(decision__isnull=False)
        else:
            return Response({"detail": "Unknown history type."}, status=status.HTTP_404_NOT_FOUND)
        results = [_proposal_payload(item, actor=request.user) for item in proposals[:200]]
        audit_events = AuditEvent.objects.filter(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            metadata__mutation_phase="AFTER",
            metadata__superuser_authority=True,
        ).order_by("-occurred_at")[:200]
        for event in audit_events:
            metadata = event.metadata or {}
            if history_type == "individual" and not metadata.get("target_user_id"):
                continue
            if history_type == "role-defaults" and not metadata.get("target_role_id"):
                continue
            if history_type == "decisions":
                continue
            results.append(_direct_audit_history_payload(event))
        results.sort(key=lambda item: item.get("timestamp") or "", reverse=True)
        return Response({"results": results[:200]})


class GovernanceSuperuserActionView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [SuperuserGovernancePermission]

    def post(self, request):
        serializer = CapabilityGovernanceMutationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            capability, role, target = _governance_objects(data)
            result = apply_superuser_capability_change(
                actor_user=request.user,
                capability=capability,
                operation=data["operation"],
                reason=data["reason"],
                role=role,
                target_user=target,
                request=request,
            )
        except (DjangoValidationError, PermissionError, CapabilityDefinition.DoesNotExist, StaffRole.DoesNotExist, User.DoesNotExist) as error:
            if isinstance(error, PermissionError):
                record_governance_authorization_failure(request=request, denial_code=_governance_denial_code(error), operation=data.get("operation"))
            raise _governance_error(error)
        return Response({
            "status": "APPLIED",
            "operation": data["operation"],
            "capability": capability.code,
            "role_id": None if role is None else role.pk,
            "target_user_id": None if target is None else target.pk,
            "state": result,
        })


def invitation_response(invitation):
    return {
        "public_id": invitation.public_id,
        "intended_email": invitation.intended_email,
        "expires_at": invitation.expires_at,
        "delivery": "queued",
    }


class StaffInvitationCreateView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffInvitationCreateSerializer

    def post(self, request):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation = create_staff_invitation(
                actor_user=request.user,
                **input_serializer.validated_data,
            )
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        return Response(invitation_response(invitation), status=status.HTTP_201_CREATED)


class StaffInvitationResendView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_invitation_resend"
    serializer_class = StaffInvitationReasonSerializer

    def post(self, request, invitation_id):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation = StaffInvitation.objects.get(public_id=invitation_id)
            replacement = resend_staff_invitation(invitation=invitation, actor_user=request.user, **input_serializer.validated_data)
        except StaffInvitation.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        return Response(invitation_response(replacement), status=status.HTTP_201_CREATED)


class StaffInvitationRoleUpdateView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffInvitationRoleUpdateSerializer

    def post(self, request, invitation_id):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation = StaffInvitation.objects.get(public_id=invitation_id)
            update_pending_staff_invitation_roles(invitation=invitation, actor_user=request.user, **input_serializer.validated_data)
        except StaffInvitation.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        return Response(invitation_response(invitation))


class StaffInvitationCancelView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffInvitationReasonSerializer

    def post(self, request, invitation_id):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation = StaffInvitation.objects.get(public_id=invitation_id)
            cancel_staff_invitation(invitation=invitation, actor_user=request.user, **input_serializer.validated_data)
        except StaffInvitation.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"detail": "Invitation cancelled."})


class StaffInvitationRedeemView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    serializer_class = StaffInvitationRedeemSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_invitation_accept"

    def post(self, request, invitation_id, token):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            user = redeem_staff_invitation(
                public_id=invitation_id,
                raw_token=token,
                password=input_serializer.validated_data["password"],
                authenticated_user=request.user if request.user.is_authenticated else None,
            )
        except (StaffInvitation.DoesNotExist, DjangoValidationError):
            raise serializers.ValidationError({"detail": "This invitation is invalid or has expired."})
        return Response({"detail": "Staff account activated.", "user_id": user.pk})


class StaffEmailChangeRequestView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffEmailChangeRequestSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_email_change"

    def post(self, request):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            change = request_staff_email_change(
                actor_user=request.user,
                **input_serializer.validated_data,
                request=request,
            )
        except (DjangoValidationError, StaffEmailChangeRequest.DoesNotExist) as error:
            raise serializers.ValidationError(getattr(error, "message_dict", error.messages if hasattr(error, "messages") else str(error)))
        return Response({"request_id": change.pk, "expires_at": change.expires_at, "delivery": "queued"}, status=status.HTTP_201_CREATED)


class StaffEmailChangeInspectView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_email_change_inspect"

    def get(self, request, request_id, token):
        try:
            result = inspect_staff_email_change(request_id=request_id, raw_token=token)
        except DjangoValidationError:
            raise serializers.ValidationError({"detail": "This email change request is invalid or has expired."})
        return Response(result)


class StaffEmailChangeConfirmView(generics.GenericAPIView):
    authentication_classes = (AuthenticatedSessionAuthentication,)
    permission_classes = [IsAuthenticated]
    serializer_class = StaffEmailChangeConfirmSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_email_change_confirm"

    def post(self, request, request_id):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            user = confirm_staff_email_change(
                request_id=request_id,
                raw_token=input_serializer.validated_data["token"],
                current_password=input_serializer.validated_data["current_password"],
                authenticated_user=request.user,
            )
        except (StaffEmailChangeRequest.DoesNotExist, DjangoValidationError):
            raise serializers.ValidationError({"detail": "This email change request is invalid or has expired."})
        return Response({"detail": "Staff email changed and credentials revoked.", "user_id": user.pk})


class StaffEmailChangeCancelView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffEmailChangeCancelSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_email_change_cancel"

    def post(self, request, request_id):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            change = cancel_staff_email_change(request_id=request_id, actor_user=request.user, reason=serializer.validated_data["reason"], request=request)
        except (StaffEmailChangeRequest.DoesNotExist, DjangoValidationError) as error:
            raise serializers.ValidationError(getattr(error, "message_dict", error.messages if hasattr(error, "messages") else str(error)))
        return Response({"detail": "Login-email change cancelled.", "request_id": change.pk})


class StaffOffboardView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffLifecycleSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            offboard_staff_user(
                target_user=target,
                actor_user=request.user,
                reason=serializer.validated_data["reason"],
                request=request,
            )
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        return Response({"detail": "Staff account offboarded."})


class StaffDeactivateView(StaffOffboardView):
    """Explicit route for operational Staff access deactivation."""

    def post(self, request):
        response = super().post(request)
        if response.status_code < 400:
            response.data = {"detail": "Staff access deactivated."}
        return response


class StaffRoleChangeView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffRoleChangeSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            assignment = replace_staff_role(
                user=target,
                role=serializer.validated_data["role_code"],
                replaced_by=request.user,
                reason=serializer.validated_data["reason"],
                request=request,
            )
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, PermissionError) as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else str(error))
        return Response({"detail": "CRM role changed.", "user_id": target.pk, "role_code": assignment.role.code})


class StaffReactivateView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffReactivationSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            invitation = reactivate_staff_user(
                target_user=target,
                actor_user=request.user,
                role_code=serializer.validated_data["role_code"],
                reason=serializer.validated_data["reason"],
                request=request,
            )
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else error.messages)
        if isinstance(invitation, StaffAdministratorProposal):
            return Response(administrator_proposal_response(invitation, request.user), status=status.HTTP_201_CREATED)
        if isinstance(invitation, StaffRoleAssignment):
            return Response({
                "detail": "Staff access reactivated.",
                "user_id": invitation.user_id,
                "role_code": invitation.role.code,
                "invitation_issued": False,
                "fresh_authentication_required": True,
            }, status=status.HTTP_201_CREATED)
        legacy_response = invitation_response(invitation)
        legacy_response["invitation_issued"] = True
        legacy_response["fresh_authentication_required"] = True
        return Response(legacy_response, status=status.HTTP_201_CREATED)


class StaffAccountLifecycleView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffLifecycleSerializer
    lifecycle_operation = None

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            if self.lifecycle_operation == "disable":
                disable_user_account(target_user=target, actor_user=request.user, reason=serializer.validated_data["reason"], request=request)
                detail = "Global account disabled."
            else:
                enable_user_account(target_user=target, actor_user=request.user, reason=serializer.validated_data["reason"], request=request)
                detail = "Global account enabled. Fresh authentication is required."
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, PermissionError) as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else str(error))
        return Response({"detail": detail, "user_id": target.pk, "account_state": target.account_lifecycle_state})


class StaffAccountDisableView(StaffAccountLifecycleView):
    lifecycle_operation = "disable"


class StaffAccountEnableView(StaffAccountLifecycleView):
    lifecycle_operation = "enable"


class StaffAdministrativePasswordResetView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, StaffAdminPermission]
    serializer_class = StaffPasswordResetSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "staff_administrative_password_reset"

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            target = User.objects.select_related("person").get(pk=serializer.validated_data["user_id"])
            job = request_administrative_password_reset(
                target_user=target,
                actor_user=request.user,
                reason=serializer.validated_data["reason"],
                request=request,
            )
        except User.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, PermissionError) as error:
            raise serializers.ValidationError(error.message_dict if hasattr(error, "message_dict") else str(error))
        return Response({
            "detail": "Password-reset email queued for the registered login address.",
            "request_id": job.pk,
            "delivery_status": "QUEUED",
        }, status=status.HTTP_202_ACCEPTED)
