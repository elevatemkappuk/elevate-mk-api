from copy import copy

from interests.models import PersonInterest
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import generics, serializers, status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from audit.models import AuditEvent
from audit.policies import build_person_audit_scope_q, filter_person_audit_visibility_for_user
from audit.services import record_audit_event, record_authorization_denial
from brevo_marketing.jobs import PERSON_EMAIL_MIGRATION_SYNC, PERSON_PROFILE_SYNC
from brevo_marketing.inspection import inspect_person_brevo_integration
from audit.serializers import (
    PaginatedPersonAuditHistorySerializer,
    PersonAuditHistoryEventSerializer,
    PersonAuditHistoryQuerySerializer,
)
from people.models import Person
from people.serializers import (
    DuplicatePersonMatchSerializer,
    EmptyPersonLifecycleSerializer,
    IdentityCollisionResponseSerializer,
    PaginatedPersonListSerializer,
    PersonCreateSerializer,
    PersonClassificationCorrectionSerializer,
    PersonDirectoryListSerializer,
    PersonListQuerySerializer,
    PersonListSerializer,
    PersonMemberCreateSerializer,
    PersonOverviewSerializer,
    PersonBrevoIntegrationSerializer,
    PersonUpdateSerializer,
)
from people.services import CreateNewIdentityCollision, correct_person_classification, evaluate_create_new_identity
from external_references.services import enqueue_coalesced_person_sync_job, enqueue_person_sync_job
from people.querying import PeopleDirectoryQuery
from people.privacy import person_privacy_capabilities, record_person_privacy_disclosure
from memberships.models import Membership
from community.models import CommunityAccountInvitation
from community.serializers import (
    AttendanceRestrictionCreateSerializer,
    AttendanceRestrictionQuerySerializer,
    AttendanceRestrictionRemovalSerializer,
    AttendanceRestrictionSerializer,
)
from community.services import (
    AttendanceRestrictionConflict,
    attendance_restriction_payload,
    create_attendance_restriction,
    get_attendance_restrictions,
    remove_attendance_restriction,
)
from staff_access.models import CapabilityDefinition, StaffRole
from staff_access.permissions import HasActiveStaffRoleCodes, get_effective_capability_codes_for_user, user_has_any_active_staff_role
from skills.models import PersonSkill
from tags.models import PersonTag
from people.export import build_people_export, export_columns, record_export_audit


class PeoplePagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request):
        params = getattr(request, "_validated_people_query_params", {})
        return params.get("page_size", self.page_size)


class HasPeopleAccess(HasActiveStaffRoleCodes):
    required_role_codes = (
        StaffRole.CRM_ADMIN,
        StaffRole.CRM_MANAGER,
        StaffRole.CRM_VIEWER,
    )


class HasPeopleWriteAccess(HasActiveStaffRoleCodes):
    required_role_codes = (
        StaffRole.CRM_ADMIN,
        StaffRole.CRM_MANAGER,
    )


class ClassificationAdminOnlyPermission(BasePermission):
    """Keep the legacy API route non-mutating; correction is Django Admin-only."""

    message = "Person classification changes are available only through Django Admin."

    def has_permission(self, request, view):
        return False


class PersonLifecycleConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Person lifecycle action cannot be completed."
    default_code = "person_lifecycle_conflict"


class DuplicatePersonConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "duplicate_person"

    def __init__(self, policy):
        response_detail = {
                "detail": "Another Person already uses this mobile number.",
                "code": self.default_code,
                "severity": policy.severity,
                "match_reasons": list(policy.match_reasons),
                "matches": DuplicatePersonMatchSerializer(
                    Person.objects.business().filter(pk__in=policy.matched_person_ids).order_by("last_name", "first_name", "id"),
                    many=True,
                ).data,
        }
        super().__init__(response_detail)
        self.detail = response_detail


class IdentityCollisionConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "IDENTITY_COLLISION"

    def __init__(self, policy, *, stale=False):
        candidates = Person.objects.business().filter(pk__in=policy.matched_person_ids).order_by("last_name", "first_name", "id")
        detail = (
            "The possible CRM matches have changed. Review the existing People again before creating a separate Person."
            if stale
            else "A possible existing CRM Person was found."
        )
        response_detail = {
            "detail": detail,
            "code": "IDENTITY_COLLISION_STALE" if stale else self.default_code,
            "severity": policy.severity,
            "match_reasons": list(policy.match_reasons),
            "collision": {
                "collision": policy.collision.value,
                "person_ids": list(policy.matched_person_ids),
            },
            "candidates": DuplicatePersonMatchSerializer(candidates, many=True).data,
        }
        super().__init__(response_detail)
        # APIException stringifies nested values as ErrorDetail objects. Keep
        # the documented typed collision payload, including integer Person IDs.
        self.detail = response_detail


def identity_override_metadata(validated_data):
    if not validated_data.get("confirm_identity_override"):
        return None
    reviewed_collision = validated_data["reviewed_collision"]
    return {
        "identity_override": True,
        "identity_collision": reviewed_collision["collision"],
        "identity_collision_person_ids": [str(person_id) for person_id in reviewed_collision["person_ids"]],
    }


class BusinessPersonQuerysetMixin:
    def get_business_people_queryset(self):
        queryset = Person.objects.filter(
            record_type__in=(Person.RecordType.COMMUNITY.value, Person.RecordType.STAFF.value)
        )
        if not user_has_any_active_staff_role(self.request.user, (StaffRole.CRM_ADMIN,)):
            queryset = queryset.filter(record_type=Person.RecordType.COMMUNITY.value)
        return queryset

    def get_business_person_or_404(self):
        person = self.get_business_people_queryset().filter(pk=self.kwargs["person_id"]).first()
        if person is None:
            raise NotFound("Not found.")
        return person


class PersonExportContentNegotiation(DefaultContentNegotiation):
    """Keep the export format query parameter out of DRF renderer selection."""

    def select_renderer(self, request, renderers, format_suffix=None):
        export_format = request.query_params.get(self.settings.URL_FORMAT_OVERRIDE)
        if export_format in {"csv", "xlsx"}:
            request = copy(request)
            request._request = copy(request._request)
            request._request.GET = request._request.GET.copy()
            request._request.GET.pop(self.settings.URL_FORMAT_OVERRIDE, None)
        return super().select_renderer(request, renderers, format_suffix)


class PersonExportView(BusinessPersonQuerysetMixin, generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    content_negotiation_class = PersonExportContentNegotiation

    def get(self, request, *args, **kwargs):
        query_serializer = PersonListQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        export_format = request.query_params.get("format", "csv").lower()
        if export_format not in {"csv", "xlsx"}:
            raise serializers.ValidationError({"format": "format must be csv or xlsx."})

        capabilities = person_privacy_capabilities(request=request)
        export_capability = get_effective_capability_codes_for_user(
            request.user,
            requested_codes={CapabilityDefinition.PERSON_EXPORT},
            request=request,
        )
        if CapabilityDefinition.PERSON_EXPORT not in export_capability:
            record_export_audit(
                request=request,
                export_format=export_format,
                fields=export_columns(capabilities),
                record_count=0,
                outcome="DENIED",
                reason_code="PERSON_EXPORT_REQUIRED",
            )
            raise PermissionDenied("PERSON_EXPORT is required for People exports.")

        params = dict(query_serializer.validated_data)
        if not user_has_any_active_staff_role(request.user, (StaffRole.CRM_ADMIN,)):
            params["record_type"] = [Person.RecordType.COMMUNITY.value]
        queryset = PeopleDirectoryQuery(
            self.get_business_people_queryset(),
            params,
            allow_contact_search=CapabilityDefinition.PERSON_CONTACT_READ in capabilities,
        ).apply().select_related("professional_profile", "membership")
        rows = list(queryset.order_by("last_name", "first_name", "pk"))
        columns = export_columns(capabilities)
        payload = build_people_export(rows, capabilities=capabilities, export_format=export_format)
        record_export_audit(
            request=request,
            export_format=export_format,
            fields=columns,
            record_count=len(rows),
            outcome="SUCCESS",
            reason_code=None,
        )
        response = HttpResponse(payload["content"], content_type=payload["content_type"])
        response["Content-Disposition"] = f'attachment; filename="{payload["filename"]}"'
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        response["Expires"] = "0"
        return response


class PeopleListView(BusinessPersonQuerysetMixin, generics.ListAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    serializer_class = PersonDirectoryListSerializer
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    pagination_class = PeoplePagination

    @extend_schema(
        operation_id="people_list",
        summary="List CRM People",
        description=(
            "Returns BUSINESS Person records for the Staff CRM People directory. "
            "Includes read-only job_title from ProfessionalProfile and relationship from Membership. "
            "Includes the read-only backend-derived community_account_status lifecycle state. "
            "TECHNICAL persons are excluded for all record_state values. "
            "Supports repeated relationship, location, industry, career_stage, interest, skill, and tag filters: "
            "values are ORed within a category and categories combine with AND. "
            "Interest, Skill, and Tag filters use current active assignments only. "
            "Active CRM staff roles CRM_ADMIN, CRM_MANAGER, and CRM_VIEWER are allowed. "
            "Session authentication is required."
        ),
        parameters=[PersonListQuerySerializer],
        responses={
            200: PaginatedPersonListSerializer,
            400: OpenApiResponse(description="Invalid query parameter value."),
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
        },
        tags=["People"],
        examples=[
            OpenApiExample(
                "Active people list",
                value={
                    "count": 1,
                    "next": None,
                    "previous": None,
                    "results": [
                        {
                            "id": 1,
                            "first_name": "Amina",
                            "last_name": "Johnson",
                            "primary_email": "amina@example.com",
                            "mobile": "+265991234567",
                            "job_title": "Programme Manager",
                            "relationship": "ACTIVE_MEMBER",
                            "location": "Lilongwe",
                            "age_range": "",
                            "gender": "",
                            "archived_at": None,
                            "created_at": "2026-08-29T12:00:00Z",
                            "updated_at": "2026-08-29T12:00:00Z",
                            "community_account_status": "ACTIVE",
                        }
                    ],
                },
                response_only=True,
            )
        ],
    )
    def get(self, request, *args, **kwargs):
        self.validated_query_params = self.get_validated_query_params()
        request._validated_people_query_params = self.validated_query_params
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        params = getattr(self, "validated_query_params", self.get_validated_query_params())
        current_community_invitations = CommunityAccountInvitation.objects.filter(
            used_at__isnull=True,
            revoked_at__isnull=True,
            superseded_at__isnull=True,
        ).select_related("transactional_email_job").order_by("-created_at", "-id")
        if not user_has_any_active_staff_role(self.request.user, (StaffRole.CRM_ADMIN,)):
            params = {**params, "record_type": [Person.RecordType.COMMUNITY.value]}
        return PeopleDirectoryQuery(
            self.get_business_people_queryset(),
            params,
            allow_contact_search=CapabilityDefinition.PERSON_CONTACT_READ in person_privacy_capabilities(request=self.request),
        ).apply().select_related(
            "user", "professional_profile", "membership", "community_profile",
        ).prefetch_related(
            Prefetch(
                "community_account_invitations",
                queryset=current_community_invitations,
                to_attr="current_community_invitations",
            ),
        )

    def get_validated_query_params(self):
        serializer = PersonListQuerySerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def get_permissions(self):
        permission_classes = [IsAuthenticated, HasPeopleAccess]
        if self.request.method == "POST":
            permission_classes = [IsAuthenticated, HasPeopleWriteAccess]
        return [permission() for permission in permission_classes]

    @extend_schema(
        operation_id="people_create",
        summary="Create CRM Contact",
        description=(
            "Creates an active BUSINESS Person with no Membership. Only CRM_ADMIN and CRM_MANAGER "
            "may create People. Identity collisions, including archived BUSINESS records, require an explicit reviewed override."
        ),
        request=PersonCreateSerializer,
        responses={
            201: PersonListSerializer,
            400: OpenApiResponse(description="Invalid or server-managed request field."),
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            409: OpenApiResponse(response=IdentityCollisionResponseSerializer, description="A possible existing BUSINESS Person was found, or reviewed evidence is stale."),
        },
        tags=["People"],
    )
    def post(self, request, *args, **kwargs):
        input_serializer = PersonCreateSerializer(data=request.data, context={"request": request})
        input_serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            self.resolve_create_identity_collision(input_serializer.validated_data)
            person = self.create_person(self.person_data(input_serializer.validated_data))
            self.record_person_audit(AuditEvent.Action.PERSON_CREATED, request.user, person, {
                "created": {"from": False, "to": True},
            }, identity_override_metadata(input_serializer.validated_data))

        return Response(PersonListSerializer(person, context={"request": request}).data, status=status.HTTP_201_CREATED)

    @staticmethod
    def create_person(validated_data):
        person = Person(record_type=Person.RecordType.BUSINESS, **validated_data)
        try:
            person.full_clean()
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict)
        person.save()
        return person

    @staticmethod
    def person_data(validated_data):
        return {
            field: validated_data[field]
            for field in ("first_name", "last_name", "primary_email", "mobile", "location", "age_range", "gender")
            if field in validated_data
        }

    @staticmethod
    def resolve_create_identity_collision(validated_data):
        policy = evaluate_create_new_identity(
            primary_email=validated_data.get("primary_email", ""),
            mobile=validated_data.get("mobile", ""),
            mobile_only_override=True,
        )
        if validated_data.get("confirm_identity_override"):
            reviewed_collision = validated_data.get("reviewed_collision", {})
            reviewed_evidence = {
                "collision": reviewed_collision.get("collision"),
                "matched_person_ids": reviewed_collision.get("person_ids"),
            }
            if not policy.matches_reviewed_evidence(reviewed_evidence):
                raise IdentityCollisionConflict(policy, stale=True)
            if policy.collision != CreateNewIdentityCollision.MOBILE_COLLISION:
                raise IdentityCollisionConflict(policy)
            return

        if policy.requires_review:
            raise IdentityCollisionConflict(policy)

    @staticmethod
    def raise_if_duplicate(*, primary_email="", mobile="", exclude_person_id=None, allow_duplicate_mobile=False, **_unused):
        policy = evaluate_create_new_identity(
            primary_email=primary_email,
            mobile=mobile,
            exclude_person_id=exclude_person_id,
        )
        if policy.collision == CreateNewIdentityCollision.NO_BLOCKING_COLLISION:
            return policy
        if policy.collision == CreateNewIdentityCollision.MOBILE_COLLISION and allow_duplicate_mobile:
            return policy
        if policy.collision == CreateNewIdentityCollision.MOBILE_COLLISION:
            raise DuplicatePersonConflict(policy)
        raise IdentityCollisionConflict(policy)

    @staticmethod
    def record_person_audit(action, actor_user, person, changes, metadata=None):
        audit_metadata = {"person_id": str(person.id)}
        if metadata:
            audit_metadata.update(metadata)
        return record_audit_event(
            action=action,
            actor_user=actor_user,
            entity_type="Person",
            entity_id=person.id,
            changes=changes,
            metadata=audit_metadata,
        )


class PersonMemberCreateView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, HasPeopleWriteAccess]

    @extend_schema(
        operation_id="people_members_create",
        summary="Create CRM Member",
        description=(
            "Creates an active BUSINESS Person and its first ACTIVE Membership in one transaction. "
            "Both PERSON_CREATED and MEMBERSHIP_CREATED audit events must persist or all new state rolls back."
        ),
        request=PersonMemberCreateSerializer,
        responses={
            201: PersonListSerializer,
            400: OpenApiResponse(description="Invalid or server-managed request field."),
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            409: OpenApiResponse(response=IdentityCollisionResponseSerializer, description="A possible existing BUSINESS Person was found, or reviewed evidence is stale."),
        },
        tags=["People", "Membership"],
    )
    def post(self, request, *args, **kwargs):
        input_serializer = PersonMemberCreateSerializer(data=request.data, context={"request": request})
        input_serializer.is_valid(raise_exception=True)
        person_data = PeopleListView.person_data(input_serializer.validated_data)

        with transaction.atomic():
            PeopleListView.resolve_create_identity_collision(input_serializer.validated_data)
            person = PeopleListView.create_person(person_data)
            membership = Membership(
                person=person,
                status=Membership.Status.ACTIVE,
                ended_at=None,
                joined_at=input_serializer.validated_data["joined_at"],
                membership_source=input_serializer.validated_data["membership_source"],
            )
            try:
                membership.full_clean()
            except DjangoValidationError as error:
                raise serializers.ValidationError(error.message_dict)
            membership.save()
            PeopleListView.record_person_audit(
                AuditEvent.Action.PERSON_CREATED,
                request.user,
                person,
                {"created": {"from": False, "to": True}},
                identity_override_metadata(input_serializer.validated_data),
            )
            record_audit_event(
                action=AuditEvent.Action.MEMBERSHIP_CREATED,
                actor_user=request.user,
                entity_type="Membership",
                entity_id=membership.id,
                changes={
                    "status": {"from": None, "to": Membership.Status.ACTIVE},
                    "joined_at": {"from": None, "to": membership.joined_at.isoformat()},
                    "membership_source": {"from": None, "to": membership.membership_source},
                },
                metadata={"person_id": str(person.id)},
            )

        return Response(PersonListSerializer(person, context={"request": request}).data, status=status.HTTP_201_CREATED)


class PersonDetailView(BusinessPersonQuerysetMixin, generics.RetrieveAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    serializer_class = PersonListSerializer
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    lookup_url_kwarg = "person_id"

    @extend_schema(
        operation_id="people_retrieve",
        summary="Retrieve CRM Person",
        description=(
            "Returns a single BUSINESS Person record for the Staff CRM People domain. "
            "Archived BUSINESS records remain retrievable by direct ID. "
            "TECHNICAL persons are outside the CRM People domain and return 404."
        ),
        responses={
            200: PersonListSerializer,
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            404: OpenApiResponse(
                description="No BUSINESS Person matches the supplied ID within the CRM People domain."
            ),
        },
        tags=["People"],
        examples=[
            OpenApiExample(
                "Person detail",
                value={
                    "id": 14,
                    "first_name": "Amina",
                    "last_name": "Zulu",
                    "primary_email": "amina@example.com",
                    "mobile": "991000001",
                    "location": "Lilongwe",
                    "age_range": "",
                    "gender": "",
                    "archived_at": None,
                    "created_at": "2026-08-29T12:00:00Z",
                    "updated_at": "2026-08-29T12:00:00Z",
                },
                response_only=True,
            )
        ],
    )
    def get(self, request, *args, **kwargs):
        person = self.get_object()
        if request.user.is_superuser:
            record_person_privacy_disclosure(
                request=request,
                person=person,
                capabilities=person_privacy_capabilities(request=request),
                operation="PERSON_DETAIL",
            )
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return self.get_business_people_queryset()

    def get_permissions(self):
        permission_classes = [IsAuthenticated, HasPeopleAccess]
        if self.request.method == "PATCH":
            permission_classes = [IsAuthenticated, HasPeopleWriteAccess]
        return [permission() for permission in permission_classes]

    @extend_schema(
        operation_id="people_partial_update",
        summary="Edit CRM Person",
        description=(
            "Edits authoritative Person-owned fields for an active BUSINESS Person. "
            "Only changed fields are audited; a no-op PATCH succeeds without a PERSON_UPDATED event."
        ),
        request=PersonUpdateSerializer,
        responses={
            200: PersonListSerializer,
            400: OpenApiResponse(description="Invalid or server-managed request field."),
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            404: OpenApiResponse(description="No CRM-visible BUSINESS Person matches the supplied ID."),
            409: OpenApiResponse(description="The person is archived or a duplicate candidate was found."),
        },
        tags=["People"],
    )
    def patch(self, request, *args, **kwargs):
        input_serializer = PersonUpdateSerializer(data=request.data, context={"request": request})
        input_serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            person = self.get_business_people_queryset().select_for_update().filter(
                pk=self.kwargs["person_id"]
            ).first()
            if person is None:
                raise NotFound("Not found.")
            if person.archived_at is not None:
                raise PersonLifecycleConflict("Archived people cannot be edited.")

            if "primary_email" in input_serializer.validated_data and hasattr(person, "user"):
                requested_email = input_serializer.validated_data["primary_email"] or ""
                if requested_email.strip().casefold() != (person.user.email or "").strip().casefold():
                    raise serializers.ValidationError({
                        "primary_email": "A Person linked to a User must change its authentication email through the verified account workflow."
                    })

            allow_duplicate_mobile = input_serializer.validated_data.pop("allow_duplicate_mobile", False)
            changes = {}
            duplicate_policy = None
            for field, new_value in input_serializer.validated_data.items():
                old_value = getattr(person, field)
                if old_value != new_value:
                    changes[field] = {"from": old_value, "to": new_value}

            if changes:
                changed_identity_fields = {"primary_email", "mobile"}.intersection(changes)
                if changed_identity_fields:
                    duplicate_policy = PeopleListView.raise_if_duplicate(
                        primary_email=person.primary_email if "primary_email" not in changes else changes["primary_email"]["to"],
                        mobile=person.mobile if "mobile" not in changes else changes["mobile"]["to"],
                        exclude_person_id=person.id,
                        allow_duplicate_mobile=allow_duplicate_mobile,
                    )
                for field, change in changes.items():
                    setattr(person, field, change["to"])
                try:
                    person.full_clean()
                except DjangoValidationError as error:
                    raise serializers.ValidationError(error.message_dict)
                person.save(update_fields=[*changes.keys(), "updated_at"])
                audit_metadata = None
                if allow_duplicate_mobile and duplicate_policy.collision == CreateNewIdentityCollision.MOBILE_COLLISION:
                    audit_metadata = {
                        "duplicate_mobile_override": True,
                        "duplicate_mobile_match_person_ids": [str(person_id) for person_id in duplicate_policy.matched_person_ids],
                    }
                audit_event = PeopleListView.record_person_audit(
                    AuditEvent.Action.PERSON_UPDATED, request.user, person, changes, audit_metadata
                )
                if "primary_email" in changes:
                    previous_email = (changes["primary_email"]["from"] or "").strip().casefold()
                    requested_email = (changes["primary_email"]["to"] or "").strip().casefold()
                if "primary_email" in changes and previous_email != requested_email:
                    enqueue_person_sync_job(
                        person=person,
                        provider="BREVO",
                        job_type=PERSON_EMAIL_MIGRATION_SYNC,
                        source_event_id=audit_event.id,
                        previous_email=previous_email,
                        requested_email=requested_email,
                    )
                if set(changes).intersection({"first_name", "last_name", "mobile"}):
                    enqueue_coalesced_person_sync_job(
                        person=person,
                        provider="BREVO",
                        job_type=PERSON_PROFILE_SYNC,
                        source_event_id=audit_event.id,
                    )

        return Response(PersonListSerializer(person, context={"request": request}).data)


class PersonClassificationCorrectionView(generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    # Retain the URL for compatibility, but do not expose a second mutation
    # pathway outside the audited Django Admin workflow.
    permission_classes = [IsAuthenticated, ClassificationAdminOnlyPermission]
    serializer_class = PersonClassificationCorrectionSerializer

    def post(self, request, person_id):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            person = correct_person_classification(
                person_id=person_id,
                target_record_type=input_serializer.validated_data["record_type"],
                actor_user=request.user,
                reason=input_serializer.validated_data["reason"],
                request=request,
            )
        except Person.DoesNotExist:
            raise NotFound("Not found.")
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict)
        return Response(PersonListSerializer(person, context={"request": request}).data)


class PersonArchiveView(BusinessPersonQuerysetMixin, generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, HasPeopleWriteAccess]

    @extend_schema(
        operation_id="people_archive",
        summary="Archive CRM Person",
        description=(
            "Archives an active BUSINESS Person. This does not alter Membership, User, Staff Access, "
            "or other related domain records, and emits PERSON_ARCHIVED."
        ),
        request=EmptyPersonLifecycleSerializer,
        responses={200: PersonListSerializer, 401: OpenApiResponse(description="Authentication credentials were not provided."), 403: OpenApiResponse(description="You do not have a permitted active staff role."), 404: OpenApiResponse(description="No CRM-visible BUSINESS Person matches the supplied ID."), 409: OpenApiResponse(description="The person is already archived.")},
        tags=["People"],
    )
    def post(self, request, *args, **kwargs):
        EmptyPersonLifecycleSerializer(data=request.data).is_valid(raise_exception=True)
        with transaction.atomic():
            person = self.get_locked_business_person()
            if person.archived_at is not None:
                raise PersonLifecycleConflict("This person is already archived.")
            person.archived_at = timezone.now()
            person.save(update_fields=["archived_at", "updated_at"])
            PeopleListView.record_person_audit(
                AuditEvent.Action.PERSON_ARCHIVED, request.user, person, {"archived": {"from": False, "to": True}}
            )
        return Response(PersonListSerializer(person, context={"request": request}).data)

    def get_locked_business_person(self):
        person = self.get_business_people_queryset().select_for_update().filter(
            pk=self.kwargs["person_id"]
        ).first()
        if person is None:
            raise NotFound("Not found.")
        return person


class PersonRestoreView(PersonArchiveView):
    @extend_schema(
        operation_id="people_restore",
        summary="Restore CRM Person",
        description=(
            "Restores an archived BUSINESS Person without changing Membership, User, Staff Access, "
            "or other related domain records, and emits PERSON_RESTORED."
        ),
        request=EmptyPersonLifecycleSerializer,
        responses={200: PersonListSerializer, 401: OpenApiResponse(description="Authentication credentials were not provided."), 403: OpenApiResponse(description="You do not have a permitted active staff role."), 404: OpenApiResponse(description="No CRM-visible BUSINESS Person matches the supplied ID."), 409: OpenApiResponse(description="The person is already active.")},
        tags=["People"],
    )
    def post(self, request, *args, **kwargs):
        EmptyPersonLifecycleSerializer(data=request.data).is_valid(raise_exception=True)
        with transaction.atomic():
            person = self.get_locked_business_person()
            if person.archived_at is None:
                raise PersonLifecycleConflict("This person is already active.")
            person.archived_at = None
            person.save(update_fields=["archived_at", "updated_at"])
            PeopleListView.record_person_audit(
                AuditEvent.Action.PERSON_RESTORED, request.user, person, {"archived": {"from": True, "to": False}}
            )
        return Response(PersonListSerializer(person, context={"request": request}).data)


class PersonOverviewDetailView(BusinessPersonQuerysetMixin, generics.RetrieveAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    serializer_class = PersonOverviewSerializer
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    lookup_url_kwarg = "person_id"

    @extend_schema(
        operation_id="people_overview_retrieve",
        summary="Retrieve CRM Person overview projection",
        description=(
            "Returns a read-only aggregate CRM projection for a single BUSINESS Person. "
            "The response composes the authoritative Person resource plus optional Membership, ProfessionalProfile, Skill, Interest, and Tag data. "
            "Archived BUSINESS records remain retrievable by direct ID. "
            "TECHNICAL persons are outside the CRM People domain and return 404. "
            "When no Membership exists, membership is null and relationship is derived as Contact. "
            "When no ProfessionalProfile exists, professional_profile is null. "
            "Only active Skill, Interest, and Tag definitions appear in the overview collections. "
            "Tags are internal CRM classification data and do not expose lifecycle metadata in this projection."
        ),
        parameters=[
            OpenApiParameter(
                name="person_id",
                type=int,
                location=OpenApiParameter.PATH,
                description="Primary key of a CRM-visible BUSINESS Person.",
                required=True,
            )
        ],
        responses={
            200: PersonOverviewSerializer,
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            404: OpenApiResponse(
                description="No BUSINESS Person matches the supplied ID within the CRM People domain."
            ),
        },
        tags=["People"],
        examples=[
            OpenApiExample(
                "Person overview active member",
                value={
                    "person": {
                        "id": 14,
                        "first_name": "Amina",
                        "last_name": "Zulu",
                        "primary_email": "amina@example.com",
                        "mobile": "991000001",
                        "location": "Lilongwe",
                        "age_range": "",
                        "gender": "",
                        "archived_at": None,
                        "created_at": "2026-08-29T12:00:00Z",
                        "updated_at": "2026-08-29T12:00:00Z",
                    },
                    "relationship": {
                        "type": "ACTIVE_MEMBER",
                        "label": "Active Member",
                    },
                    "membership": {
                        "id": 5,
                        "status": "ACTIVE",
                        "joined_at": "2024-04-12",
                        "ended_at": None,
                        "membership_source": "WEBSITE_FORM",
                        "created_at": "2026-08-30T11:00:00Z",
                        "updated_at": "2026-08-30T11:00:00Z",
                    },
                    "professional_profile": {
                        "id": 9,
                        "job_title": "Software Engineer",
                        "company": "Example Ltd",
                        "industry": {
                            "id": 3,
                            "name": "Technology",
                            "slug": "technology",
                        },
                        "career_stage": None,
                        "linkedin_url": "https://www.linkedin.com/in/example",
                        "created_at": "2026-08-30T11:30:00Z",
                        "updated_at": "2026-08-30T11:30:00Z",
                    },
                    "skills": [
                        {
                            "id": 21,
                            "name": "Software Development",
                            "slug": "software-development",
                        }
                    ],
                    "interests": [
                        {
                            "id": 5,
                            "name": "Technology",
                            "slug": "technology",
                        }
                    ],
                    "tags": [
                        {
                            "id": 8,
                            "name": "VIP",
                            "slug": "vip",
                        }
                    ],
                },
                response_only=True,
            )
        ],
    )
    def get(self, request, *args, **kwargs):
        person = self.get_object()
        if request.user.is_superuser:
            record_person_privacy_disclosure(
                request=request,
                person=person,
                capabilities=person_privacy_capabilities(request=request),
                operation="PERSON_OVERVIEW",
            )
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        active_person_skills = PersonSkill.objects.select_related("skill").filter(
            skill__is_active=True,
        ).order_by("skill__display_order", "skill__name", "skill__id")
        active_person_interests = PersonInterest.objects.select_related("interest").filter(
            interest__is_active=True,
        ).order_by("interest__display_order", "interest__name", "interest__id")
        active_person_tags = PersonTag.objects.select_related("tag").filter(
            is_active=True,
            tag__is_active=True,
        ).order_by("tag__display_order", "tag__name", "tag__id")
        current_community_invitations = CommunityAccountInvitation.objects.filter(
            used_at__isnull=True,
            revoked_at__isnull=True,
            superseded_at__isnull=True,
        ).select_related("transactional_email_job").order_by("-created_at", "-id")
        return self.get_business_people_queryset().select_related(
            "user",
            "membership",
            "professional_profile",
            "professional_profile__industry",
            "community_profile",
        ).prefetch_related(
            Prefetch(
                "community_account_invitations",
                queryset=current_community_invitations,
                to_attr="current_community_invitations",
            ),
            Prefetch("person_skills", queryset=active_person_skills, to_attr="active_person_skills"),
            Prefetch("person_interests", queryset=active_person_interests, to_attr="active_person_interests"),
            Prefetch("person_tags", queryset=active_person_tags, to_attr="active_person_tags"),
        )


class PersonBrevoIntegrationView(BusinessPersonQuerysetMixin, generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    serializer_class = PersonBrevoIntegrationSerializer

    @extend_schema(
        operation_id="person_brevo_integration_retrieve",
        summary="Inspect a Person's Brevo integration",
        description=(
            "Returns a safe, read-only Brevo integration projection. It never synchronizes a contact, changes consent, "
            "changes a reference, changes list membership, or creates provider work."
        ),
        responses={200: PersonBrevoIntegrationSerializer},
        tags=["People", "Brevo"],
    )
    def get(self, request, *args, **kwargs):
        person = self.get_business_person_or_404()
        inspection = inspect_person_brevo_integration(
            person=person,
            can_reconcile=user_has_any_active_staff_role(request.user, (StaffRole.CRM_ADMIN,)),
        )
        return Response(self.get_serializer({
            "provider": "BREVO",
            "marketing_preference": inspection.marketing_preference,
            "integration": inspection.integration,
        }).data)


def _attendance_restriction_denial(request, person_id, operation):
    record_authorization_denial(
        request=request,
        actor=getattr(request, "user", None),
        entity_type="CommunityAttendanceVisibilityRestriction",
        entity_id=person_id,
        operation=operation,
    )
    return Response({"detail": "You do not have the required CRM Admin authorization."}, status=status.HTTP_403_FORBIDDEN)


def _attendance_restriction_person(person_id):
    person = Person.objects.filter(pk=person_id, community_profile__isnull=False).first()
    if person is None:
        raise NotFound("Person not found.")
    return person


class AttendanceRestrictionPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request):
        params = getattr(request, "_validated_attendance_restriction_query_params", {})
        return params.get("page_size", self.page_size)


class PersonAttendanceRestrictionView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated]

    def _is_admin(self, request):
        return user_has_any_active_staff_role(request.user, (StaffRole.CRM_ADMIN,))

    def get(self, request, person_id):
        if not self._is_admin(request):
            return _attendance_restriction_denial(request, person_id, "attendance_restrictions_read")
        _attendance_restriction_person(person_id)
        query_serializer = AttendanceRestrictionQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        request._validated_attendance_restriction_query_params = query_serializer.validated_data
        paginator = AttendanceRestrictionPagination()
        page = paginator.paginate_queryset(
            get_attendance_restrictions(person_id=person_id, status=query_serializer.validated_data["status"]),
            request,
            view=self,
        )
        data = [attendance_restriction_payload(item) for item in page]
        return paginator.get_paginated_response(AttendanceRestrictionSerializer(data, many=True).data)

    def post(self, request, person_id):
        if not self._is_admin(request):
            return _attendance_restriction_denial(request, person_id, "attendance_restriction_create")
        serializer = AttendanceRestrictionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            restriction = create_attendance_restriction(
                person_id=person_id,
                event_id=serializer.validated_data["event_id"],
                reason=serializer.validated_data["reason"],
                actor=request.user,
                request=request,
            )
        except AttendanceRestrictionConflict as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        if restriction is None:
            raise NotFound("Person or Event not found.")
        return Response(AttendanceRestrictionSerializer(attendance_restriction_payload(restriction)).data, status=status.HTTP_201_CREATED)


class PersonAttendanceRestrictionRemovalView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [IsAuthenticated]

    def post(self, request, person_id, restriction_id):
        if not user_has_any_active_staff_role(request.user, (StaffRole.CRM_ADMIN,)):
            return _attendance_restriction_denial(request, person_id, "attendance_restriction_remove")
        serializer = AttendanceRestrictionRemovalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            restriction = remove_attendance_restriction(
                person_id=person_id,
                restriction_id=restriction_id,
                reason=serializer.validated_data["reason"],
                actor=request.user,
                request=request,
            )
        except AttendanceRestrictionConflict as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        if restriction is None:
            raise NotFound("Restriction not found.")
        return Response(AttendanceRestrictionSerializer(attendance_restriction_payload(restriction)).data, status=status.HTTP_200_OK)


class PersonAuditHistoryPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request):
        params = getattr(request, "_validated_person_audit_history_query_params", {})
        return params.get("page_size", self.page_size)


class PersonAuditHistoryView(BusinessPersonQuerysetMixin, generics.GenericAPIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    serializer_class = PersonAuditHistoryEventSerializer
    permission_classes = [IsAuthenticated, HasPeopleAccess]
    pagination_class = PersonAuditHistoryPagination

    @extend_schema(
        operation_id="people_audit_history_list",
        summary="List CRM Person audit history",
        description=(
            "Returns a paginated, newest-first audit history projection for a single CRM-visible BUSINESS Person. "
            "The endpoint reads existing immutable AuditEvent rows already scoped to that Person through metadata.person_id "
            "or direct Person entity linkage. Archived BUSINESS people remain readable by direct ID. "
            "CRM_ADMIN, CRM_MANAGER, and CRM_VIEWER may access the endpoint, but CRM_VIEWER receives a permission-filtered queryset: "
            "Internal Note audit events are excluded before count and pagination so note activity cannot be inferred from totals or page gaps. "
            "The response is a safe operational projection, not a raw AuditEvent dump, and it never exposes metadata, request_id, ip_address, note body, or archive_reason."
        ),
        parameters=[
            OpenApiParameter(
                name="person_id",
                type=int,
                location=OpenApiParameter.PATH,
                description="Primary key of a CRM-visible BUSINESS Person.",
                required=True,
            ),
            PersonAuditHistoryQuerySerializer,
        ],
        responses={
            200: PaginatedPersonAuditHistorySerializer,
            400: OpenApiResponse(description="Invalid pagination query parameter value."),
            401: OpenApiResponse(description="Authentication credentials were not provided."),
            403: OpenApiResponse(description="You do not have a permitted active staff role."),
            404: OpenApiResponse(
                description="No BUSINESS Person matches the supplied ID within the CRM People domain."
            ),
        },
        tags=["People", "Audit History"],
        examples=[
            OpenApiExample(
                "Person audit history page",
                value={
                    "count": 2,
                    "next": None,
                    "previous": None,
                    "results": [
                        {
                            "id": 19,
                            "action": "TAG_ASSIGNED",
                            "description": "Tag assigned",
                            "actor": {"id": 3, "email": "manager@example.com"},
                            "occurred_at": "2026-08-31T16:10:00Z",
                            "entity_type": "PersonTag",
                            "changes": {"is_active": {"from": None, "to": True}},
                        },
                        {
                            "id": 18,
                            "action": "MEMBERSHIP_CREATED",
                            "description": "Membership created",
                            "actor": {"id": 2, "email": "admin@example.com"},
                            "occurred_at": "2026-08-31T16:00:00Z",
                            "entity_type": "Membership",
                            "changes": {
                                "status": {"from": None, "to": "ACTIVE"},
                                "joined_at": {"from": None, "to": "2026-08-31"},
                                "membership_source": {"from": None, "to": "STAFF"},
                            },
                        },
                    ],
                },
                response_only=True,
            )
        ],
    )
    def get(self, request, *args, **kwargs):
        self.validated_query_params = self.get_validated_query_params()
        request._validated_person_audit_history_query_params = self.validated_query_params
        person = self.get_business_person_or_404()
        queryset = self.get_queryset_for_person(person.id)
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    def get_queryset_for_person(self, person_id):
        queryset = AuditEvent.objects.select_related("actor_user").operational().filter(
            build_person_audit_scope_q(person_id)
        )
        queryset = filter_person_audit_visibility_for_user(queryset, self.request.user)
        return queryset.order_by("-occurred_at", "-id")

    def get_validated_query_params(self):
        serializer = PersonAuditHistoryQuerySerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data
