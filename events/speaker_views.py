import hashlib
import logging

from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Count, Q
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from audit.models import AuditEvent
from audit.services import record_audit_event
from audit.policies import get_speaker_privacy_audit_queryset_for_user
from events.models import Speaker
from events.speaker_serializers import (
    SpeakerActivitySerializer, SpeakerCreateSerializer, SpeakerDirectoryQuerySerializer,
    SpeakerConsumerVisibilitySerializer, SpeakerLifecycleSerializer, SpeakerPrivacyAuditSerializer, SpeakerPrivacySerializer,
    SpeakerRepresentationSerializer, SpeakerUpdateSerializer,
)
from events.speaker_services import (
    archive_speaker, create_speaker, duplicate_candidate_summary, find_duplicate_candidates,
    remove_speaker_privacy_restriction, restrict_speaker, restore_speaker, set_speaker_consumer_visibility, update_speaker,
)
from events.assignment_services import upcoming_speaker_assignment_warnings
from staff_access.models import CapabilityDefinition
from staff_access.permissions import CRM_OPERATIONAL_ROLE_CODES, user_has_any_active_staff_role, user_has_capability


logger = logging.getLogger(__name__)


def _record_speaker_denial(request, *, speaker_id=None):
    if not getattr(getattr(request, "user", None), "is_authenticated", False):
        return
    try:
        speaker_id = speaker_id or getattr(getattr(request, "resolver_match", None), "kwargs", {}).get("pk")
        entity_id = hashlib.sha256(f"speaker:{speaker_id or 'unknown'}".encode()).hexdigest()[:24]
        is_privacy = "/privacy/" in request.path_info
        record_audit_event(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            actor_user=request.user if getattr(request.user, "is_authenticated", False) else None,
            entity_type="SpeakerAuthorization",
            entity_id=entity_id,
            metadata={
                "event_type": "SPEAKER_AUTHORIZATION_DENIED",
                "operation": f"API_{request.method}_{request.path_info}",
                "outcome": "DENIED",
            },
            audit_domain=AuditEvent.Domain.PRIVACY if is_privacy else AuditEvent.Domain.OPERATIONAL,
            retention_class="PRIVACY_AUDIT" if is_privacy else None,
            request_id=getattr(request, "request_id", None),
        )
    except Exception:
        logger.exception("Unable to persist Speaker API authorization-denial audit event.")


class SpeakerAdmissionPermission(permissions.BasePermission):
    message = "You do not have an active operational staff role."

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not getattr(user, "is_authenticated", False) or not user_has_any_active_staff_role(
            user, allowed_role_codes=CRM_OPERATIONAL_ROLE_CODES
        ):
            _record_speaker_denial(request)
            return False
        return True


class SpeakerBaseView(APIView):
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [SpeakerAdmissionPermission]

    def allowed(self, request, capability):
        return user_has_capability(request.user, capability, request=request)

    def allowed_all(self, request, *capabilities):
        return all(self.allowed(request, capability) for capability in capabilities)

    def deny(self):
        request = getattr(self, "request", None)
        if request is not None and not getattr(request, "_speaker_denial_audited", False):
            _record_speaker_denial(request, speaker_id=self.kwargs.get("pk"))
        return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)

    @staticmethod
    def validation_error(exc):
        return Response(getattr(exc, "message_dict", {"detail": exc.messages}), status=status.HTTP_400_BAD_REQUEST)


class SpeakerPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _speaker_queryset():
    return Speaker.objects.select_related("industry", "photo").prefetch_related("areas_of_expertise").annotate(
        event_assignment_count=Count("event_assignments", filter=Q(event_assignments__removed_at__isnull=True), distinct=True),
        event_series_assignment_count=Count("series_assignments", filter=Q(series_assignments__removed_at__isnull=True), distinct=True),
    )


class SpeakerDirectoryView(SpeakerBaseView):
    @extend_schema(responses=SpeakerRepresentationSerializer(many=True))
    def get(self, request):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        query_serializer = SpeakerDirectoryQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        params = query_serializer.validated_data
        queryset = _speaker_queryset()
        if params["lifecycle"] == "active":
            queryset = queryset.filter(is_archived=False)
        elif params["lifecycle"] == "archived":
            queryset = queryset.filter(is_archived=True)
        if params["privacy"] == "restricted":
            queryset = queryset.filter(privacy_restricted=True)
        elif params["privacy"] == "unrestricted":
            queryset = queryset.filter(privacy_restricted=False)
        if params.get("industry"):
            queryset = queryset.filter(industry_id=params["industry"])
        if params.get("skill"):
            queryset = queryset.filter(areas_of_expertise__id=params["skill"]).distinct()
        if params.get("event"):
            queryset = queryset.filter(event_assignments__event_id=params["event"], event_assignments__removed_at__isnull=True).distinct()
        if params.get("event_series"):
            queryset = queryset.filter(series_assignments__series_id=params["event_series"], series_assignments__removed_at__isnull=True).distinct()
        if params.get("q"):
            q = params["q"].strip()
            queryset = queryset.filter(
                Q(first_name__icontains=q) | Q(last_name__icontains=q) |
                Q(professional_headline__icontains=q) | Q(job_title__icontains=q) |
                Q(company_or_organisation__icontains=q) |
                Q(first_name__icontains=q.split(" ")[0], last_name__icontains=q.split(" ")[-1])
            )
        ordering = params["ordering"]
        if ordering == "name":
            queryset = queryset.order_by("last_name", "first_name", "id")
        elif ordering == "-name":
            queryset = queryset.order_by("-last_name", "-first_name", "-id")
        elif ordering == "created":
            queryset = queryset.order_by("created_at", "id")
        else:
            queryset = queryset.order_by("-created_at", "-id")
        paginator = SpeakerPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(SpeakerRepresentationSerializer(page, many=True).data)

    @extend_schema(request=SpeakerCreateSerializer, responses=SpeakerRepresentationSerializer)
    def post(self, request):
        if not self.allowed_all(request, CapabilityDefinition.EVENTS_READ, CapabilityDefinition.EVENTS_CREATE):
            return self.deny()
        serializer = SpeakerCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        confirm = values.pop("confirm_distinct", False)
        token = values.pop("duplicate_confirmation", None)
        candidates, review_token = find_duplicate_candidates(
            first_name=values.get("first_name"), last_name=values.get("last_name"), linkedin_url=values.get("linkedin_url", "")
        )
        if candidates and not confirm:
            return Response({"code": "DUPLICATE_REVIEW_REQUIRED", "detail": "Review possible duplicate Speakers before creating.", "candidates": candidates, "confirmation_token": review_token}, status=status.HTTP_409_CONFLICT)
        try:
            speaker = create_speaker(actor=request.user, request=request, confirm_distinct=confirm, duplicate_confirmation=token, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(SpeakerRepresentationSerializer(speaker).data, status=status.HTTP_201_CREATED)


class SpeakerDetailView(SpeakerBaseView):
    def get_object(self, pk):
        try:
            return _speaker_queryset().get(pk=pk)
        except Speaker.DoesNotExist:
            raise Http404

    @extend_schema(responses=SpeakerRepresentationSerializer)
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        return Response(SpeakerRepresentationSerializer(self.get_object(pk)).data)

    @extend_schema(request=SpeakerUpdateSerializer, responses=SpeakerRepresentationSerializer)
    def patch(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_EDIT):
            return self.deny()
        speaker = self.get_object(pk)
        serializer = SpeakerUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        revision = values.pop("expected_revision", None)
        try:
            speaker = update_speaker(speaker=speaker, actor=request.user, request=request, expected_revision=revision, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(SpeakerRepresentationSerializer(speaker).data)


class SpeakerLifecycleView(SpeakerBaseView):
    @extend_schema(request=SpeakerLifecycleSerializer, responses=SpeakerRepresentationSerializer)
    def post(self, request, pk):
        serializer = SpeakerLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            speaker = Speaker.objects.get(pk=pk)
        except Speaker.DoesNotExist:
            raise Http404
        values = serializer.validated_data
        assignment_warnings = []
        try:
            if values["action"] == "archive":
                if not self.allowed(request, CapabilityDefinition.EVENTS_ARCHIVE):
                    return self.deny()
                assignment_warnings = upcoming_speaker_assignment_warnings(speaker)
                speaker = archive_speaker(speaker=speaker, actor=request.user, request=request, expected_revision=values["expected_revision"])
            else:
                if not self.allowed(request, CapabilityDefinition.EVENTS_RESTORE):
                    return self.deny()
                speaker = restore_speaker(speaker=speaker, actor=request.user, request=request, expected_revision=values["expected_revision"])
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        response_data = SpeakerRepresentationSerializer(speaker, context={"request": request}).data
        if values["action"] == "archive":
            response_data["assignment_warnings"] = assignment_warnings
        return Response(response_data)


class SpeakerPrivacyView(SpeakerBaseView):
    @extend_schema(request=SpeakerPrivacySerializer, responses=SpeakerRepresentationSerializer)
    def post(self, request, pk, action):
        if action not in {"restrict", "restore"}:
            raise Http404
        if not self.allowed(request, CapabilityDefinition.SPEAKER_PRIVACY_MANAGE):
            return self.deny()
        serializer = SpeakerPrivacySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            speaker = Speaker.objects.get(pk=pk)
        except Speaker.DoesNotExist:
            raise Http404
        values = serializer.validated_data
        try:
            if action == "restrict":
                speaker = restrict_speaker(speaker=speaker, actor=request.user, request=request, **values)
            else:
                speaker = remove_speaker_privacy_restriction(speaker=speaker, actor=request.user, request=request, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(SpeakerRepresentationSerializer(speaker).data)


class SpeakerConsumerVisibilityView(SpeakerBaseView):
    @extend_schema(request=SpeakerConsumerVisibilitySerializer, responses=SpeakerRepresentationSerializer)
    def post(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_CONSUMER_CONTENT_MANAGE):
            return self.deny()
        serializer = SpeakerConsumerVisibilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            speaker = Speaker.objects.get(pk=pk)
            speaker = set_speaker_consumer_visibility(
                speaker=speaker,
                actor=request.user,
                enabled=serializer.validated_data["enabled"],
                expected_revision=serializer.validated_data["expected_revision"],
                request=request,
            )
        except Speaker.DoesNotExist:
            raise Http404
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return self.validation_error(exc)
        return Response(SpeakerRepresentationSerializer(speaker).data)


def _ordinary_speaker_activity_queryset(pk):
    return AuditEvent.objects.operational().filter(
        Q(entity_type="Speaker", entity_id=str(pk))
        | Q(entity_type__in=("EventSpeaker", "EventSeriesSpeaker"), metadata__speaker_id=pk)
    ).select_related("actor_user").order_by("-occurred_at", "-id")


class SpeakerActivityView(SpeakerBaseView):
    @extend_schema(responses=SpeakerActivitySerializer(many=True))
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not Speaker.objects.filter(pk=pk).exists():
            raise Http404
        paginator = SpeakerPagination()
        page = paginator.paginate_queryset(_ordinary_speaker_activity_queryset(pk), request, view=self)
        return paginator.get_paginated_response(SpeakerActivitySerializer(page, many=True, context={"request": request}).data)


class SpeakerPrivacyActivityView(SpeakerBaseView):
    @extend_schema(responses=SpeakerPrivacyAuditSerializer(many=True))
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.PRIVACY_AUDIT_READ):
            return self.deny()
        if not Speaker.objects.filter(pk=pk).exists():
            raise Http404
        queryset = get_speaker_privacy_audit_queryset_for_user(request.user, speaker_id=pk)
        paginator = SpeakerPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = SpeakerPrivacyAuditSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)
