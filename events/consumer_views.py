"""Read-only consumer Event endpoints."""

import logging

from django.utils import timezone
from django.http import HttpResponse
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from rest_framework import generics, permissions, status
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.consumer_access import consumer_event_queryset_with_related, consumer_next_event_queryset, is_active_consumer_member
from events.models import Event, EventAgendaItem, EventAgendaItemSpeaker, EventMedia, EventSpeaker
from events.consumer_serializers import ConsumerEventDiscoverySerializer, ConsumerEventQuerySerializer, ConsumerEventSerializer
from events.consumer_content import (
    ConsumerEventDetailSerializer,
    ConsumerSeriesSerializer,
    ConsumerSpeakerSerializer,
    ConsumerSponsorSerializer,
    eligible_speaker,
    eligible_sponsor,
    event_content_projection,
    series_content_projection,
    speaker_content_projection,
    sponsor_content_projection,
)
from events.consumer_access import consumer_series_queryset
from accounts.authentication import CommunitySessionAuthentication
from audit.services import record_authorization_denial
from community.services import is_community_eligible_user
from community.serializers import CommunityEventAttendanceVisibilityResponseSerializer, CommunityEventAttendanceVisibilitySerializer
from community.services import get_community_event_attendance_visibility, update_community_event_attendance_visibility
from community.throttles import CommunityAttendanceReadThrottle, CommunityAttendanceWriteThrottle
from events.consumer_participation import CommunityParticipationUnavailable, build_community_participation_projection
from events.consumer_participation_serializers import CommunityParticipationProjectionSerializer
from events.consumer_my_events import build_my_events_projection
from events.consumer_my_events_serializers import CommunityMyEventsResponseSerializer, CommunityMyEventsSerializer
from events.consumer_attendee_serializers import (
    CommunityAttendeeListSerializer,
    CommunityAttendeePreviewSerializer,
    CommunityAttendeeQuerySerializer,
)
from events.attendee_services import (
    attendee_discovery_context,
    attendee_projection,
    community_confirmed_attendee_count,
    confirmed_attendee_count,
    search_attendee_queryset,
    visible_attendee_queryset,
)
from community.profile_photo_delivery import private_photo_error, private_photo_headers, stream_attendee_profile_photo
from events.consumer_participation_command_serializers import CommunityReconfirmSerializer
from events.consumer_participation_commands import (
    community_cancel,
    community_join,
    community_reconfirm,
    community_rejoin,
)
from events.consumer_ticket import (
    build_community_ticket_projection,
    render_community_ticket_pdf,
    render_community_ticket_qr,
    queue_community_ticket_resend,
    _safe_ticket_filename,
)
from events.credentials import CredentialInfrastructureUnavailable


logger = logging.getLogger(__name__)


def _resolve_community_event_id(event_public_id):
    return Event.objects.filter(public_id=event_public_id).values_list("pk", flat=True).first()


def _authentication_failure(request, detail):
    logger.warning(
        "Consumer Event authentication denied",
        extra={
            "request_id": request.headers.get("X-Request-ID") or request.META.get("HTTP_X_REQUEST_ID"),
            "authentication_failure": detail,
        },
    )
    raise AuthenticationFailed(detail)


def _content_denial(request, resource):
    logger.warning(
        "Consumer related content unavailable",
        extra={
            "request_id": request.headers.get("X-Request-ID") or request.META.get("HTTP_X_REQUEST_ID"),
            "resource_type": resource,
            "authorization_failure": "ineligible_or_missing",
        },
    )


class ConsumerEventAuthentication(BaseAuthentication):
    """Allow anonymous, Community-session, or Mobile-JWT requests only.

    This wrapper is intentionally local to consumer Events. It rejects an
    Authorization header that cannot be a bearer credential and rejects a
    recognized session/bearer combination before either identity is selected.
    """

    def authenticate(self, request):
        authorization = request.headers.get("Authorization", "").strip()
        from django.conf import settings
        session_cookie = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
        session_context = request.session.get("elevate_auth_context") if session_cookie else None
        session_user_id = request.session.get("_auth_user_id") if session_cookie else None
        recognized_session = bool(session_cookie and session_context in {"community", "crm"} and session_user_id)

        if authorization:
            if not authorization.lower().startswith("bearer "):
                _authentication_failure(request, "invalid_scheme")
            if recognized_session:
                _authentication_failure(request, "conflicting_credentials")
            from accounts.authentication import MobileJWTAuthentication
            try:
                return MobileJWTAuthentication().authenticate(request)
            except AuthenticationFailed:
                _authentication_failure(request, "invalid_bearer")

        if session_context == "crm" and recognized_session:
            return None
        if session_context == "community" and recognized_session:
            from accounts.authentication import CommunitySessionAuthentication
            try:
                result = CommunitySessionAuthentication().authenticate(request)
            except AuthenticationFailed:
                _authentication_failure(request, "invalid_session")
            if result is None:
                _authentication_failure(request, "invalid_session")
            return result
        return None

    def authenticate_header(self, request):
        return "Bearer"


class ConsumerEventBaseView:
    def perform_content_negotiation(self, request, force=False):
        # ``format`` is an Event discovery filter, but DRF normally reserves
        # that query parameter for renderer selection. Temporarily hide only
        # this filter during negotiation so the documented API filter does
        # not produce a misleading 404, while retaining renderer overrides
        # for every other endpoint.
        original_query = request._request.GET
        if "format" not in original_query:
            return super().perform_content_negotiation(request, force=force)
        filtered_query = original_query.copy()
        filtered_query.pop("format", None)
        request._request.GET = filtered_query
        try:
            return super().perform_content_negotiation(request, force=force)
        finally:
            request._request.GET = original_query

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["lifecycle_now"] = getattr(self, "_consumer_now", timezone.now())
        return context

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        response["Vary"] = "Authorization, Cookie"
        return response


class CommunityEventParticipationView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only owner projection for one Event participation."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_event_participation",
        responses={
            200: CommunityParticipationProjectionSerializer,
            401: OpenApiResponse(description="A valid Community session is required."),
            403: OpenApiResponse(description="Community access is unavailable."),
            404: OpenApiResponse(description="The Event is not available in this personal scope."),
        },
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation="community_event_participation")
            return Response({"detail": "The Event is not available."}, status=status.HTTP_404_NOT_FOUND)
        try:
            data = build_community_participation_projection(event_id=event_id, user=request.user)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation="community_event_participation")
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=event_id, operation="community_event_participation")
            return Response({"detail": "The Event is not available."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CommunityParticipationProjectionSerializer(data).data)


class CommunityEventParticipationCommandView(CommunityEventParticipationView):
    """Owner-scoped Community participation mutations."""

    action = None

    @extend_schema(
        operation_id="community_event_participation_command",
        request=CommunityReconfirmSerializer,
        responses={
            200: CommunityParticipationProjectionSerializer,
            201: CommunityParticipationProjectionSerializer,
            400: OpenApiResponse(description="The participation command is invalid."),
            401: OpenApiResponse(description="A valid Community session is required."),
            403: OpenApiResponse(description="Community access is unavailable."),
            404: OpenApiResponse(description="The Event is not available in this personal scope."),
            409: OpenApiResponse(description="The participation state is stale or conflicts with this command."),
            503: OpenApiResponse(description="Ticket credential infrastructure is unavailable."),
        },
        tags=["Community"],
    )
    def post(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation=f"community_participation_{self.action}")
            return Response({"detail": "The Event is not available.", "code": "event_unavailable"}, status=status.HTTP_404_NOT_FOUND)
        values = {}
        if self.action == "reconfirm":
            serializer = CommunityReconfirmSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            values = serializer.validated_data
        try:
            if self.action == "join":
                community_join(event_id=event_id, user=request.user, request=request)
                response_status = status.HTTP_201_CREATED
            elif self.action == "cancel":
                community_cancel(event_id=event_id, user=request.user, request=request)
                response_status = status.HTTP_200_OK
            elif self.action == "rejoin":
                community_rejoin(event_id=event_id, user=request.user, request=request)
                response_status = status.HTTP_200_OK
            elif self.action == "reconfirm":
                community_reconfirm(
                    event_id=event_id,
                    user=request.user,
                    expected_reconfirmation_version=values["reconfirmation_version"],
                    request=request,
                )
                response_status = status.HTTP_200_OK
            else:
                return Response({"detail": "Unsupported participation command."}, status=status.HTTP_404_NOT_FOUND)
            data = build_community_participation_projection(event_id=event_id, user=request.user)
            return Response(CommunityParticipationProjectionSerializer(data).data, status=response_status)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=event_id, operation=f"community_participation_{self.action}")
            return Response({"detail": "Community access is unavailable.", "code": "community_access_unavailable"}, status=status.HTTP_403_FORBIDDEN)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=event_id, operation=f"community_participation_{self.action}")
            return Response({"detail": "The Event is not available.", "code": "event_unavailable"}, status=status.HTTP_404_NOT_FOUND)
        except CredentialInfrastructureUnavailable:
            return Response({"detail": "Ticket issuance is temporarily unavailable.", "code": "ticket_infrastructure_unavailable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DjangoValidationError as exc:
            messages = exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages}
            flattened = " ".join(str(item) for values in messages.values() for item in (values if isinstance(values, list) else [values]))
            if "already registered" in flattened.lower():
                return Response({"detail": "This Event already has an active registration.", "code": "already_registered"}, status=status.HTTP_409_CONFLICT)
            if "changed" in flattened.lower() or "stale" in flattened.lower():
                code = "stale_reconfirmation" if self.action == "reconfirm" else "stale_participation"
                return Response({"detail": "The participation state changed; refresh and retry.", "code": code}, status=status.HTTP_409_CONFLICT)
            if "expired" in flattened.lower() and self.action == "reconfirm":
                return Response({"detail": "This reconfirmation has expired.", "code": "reconfirmation_expired"}, status=status.HTTP_409_CONFLICT)
            return Response({"detail": flattened or "The participation command is invalid.", "code": "invalid_participation_command"}, status=status.HTTP_400_BAD_REQUEST)


class CommunityMyEventsView(ConsumerEventBaseView, generics.GenericAPIView):
    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_my_events",
        responses={200: CommunityMyEventsResponseSerializer},
        tags=["Community"],
    )
    def get(self, request):
        category = request.query_params.get("category", "upcoming").lower()
        try:
            page = int(request.query_params.get("page", 1))
            page_size = int(request.query_params.get("page_size", 20))
            payload = build_my_events_projection(user=request.user, category=category, page=page, page_size=page_size)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation="community_my_events")
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        except (DjangoValidationError, ValueError) as exc:
            if isinstance(exc, ValueError):
                return Response({"detail": "page and page_size must be integers."}, status=status.HTTP_400_BAD_REQUEST)
            detail = exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages}
            return Response(detail, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            "count": payload["count"],
            "page": payload["page"],
            "page_size": payload["page_size"],
            "results": CommunityMyEventsSerializer(payload["results"], many=True).data,
        })


class CommunityAttendeePagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class CommunityEventAttendeeBaseView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only Event attendee discovery boundary."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "community_directory"

    def _context(self, request, event_public_id, operation):
        if not is_community_eligible_user(request.user):
            record_authorization_denial(
                request=request,
                actor=request.user,
                entity_type="EventAttendeeDiscovery",
                entity_id=None,
                operation=operation,
            )
            return None, Response(
                {"detail": "Community access is unavailable."},
                status=status.HTTP_403_FORBIDDEN,
            )
        event_id = _resolve_community_event_id(event_public_id)
        context = attendee_discovery_context(event_id=event_id) if event_id is not None else None
        if context is None:
            record_authorization_denial(
                request=request,
                actor=request.user,
                entity_type="EventAttendeeDiscovery",
                entity_id=event_id,
                operation=operation,
            )
            return None, Response(
                {"detail": "The Event is not available."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return (event_id, context), None


class CommunityEventAttendeeProfilePhotoView(CommunityEventAttendeeBaseView):
    """Stream an attendee photo only while attendee visibility still permits it."""

    def get(self, request, event_public_id, directory_id):
        context, error = self._context(request, event_public_id, "community_event_attendee_photo")
        if error is not None:
            return private_photo_error(error.status_code)
        event_id, (_, discovery_enabled) = context
        if not discovery_enabled:
            return private_photo_error()
        response = stream_attendee_profile_photo(
            user=request.user,
            event_id=event_id,
            directory_id=directory_id,
        )
        return response or private_photo_error()

    def finalize_response(self, request, response, *args, **kwargs):
        return private_photo_headers(super().finalize_response(request, response, *args, **kwargs))


class CommunityEventAttendanceVisibilityView(ConsumerEventBaseView, generics.GenericAPIView):
    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [CommunityAttendanceReadThrottle]
    throttle_scope = "community_attendance_read"

    def get_throttles(self):
        throttle_class = CommunityAttendanceWriteThrottle if self.request.method not in {"GET", "HEAD", "OPTIONS"} else CommunityAttendanceReadThrottle
        return [throttle_class()]

    def _eligible(self, request):
        if is_community_eligible_user(request.user):
            return True
        record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation="community_event_attendance_visibility")
        return False

    @extend_schema(operation_id="community_event_attendance_visibility", request=CommunityEventAttendanceVisibilitySerializer, responses={200: CommunityEventAttendanceVisibilityResponseSerializer, 400: OpenApiResponse(description="Invalid attendance visibility preference."), 403: OpenApiResponse(description="Community access is unavailable."), 404: OpenApiResponse(description="The Event or participation is unavailable.")}, tags=["Community"])
    def get(self, request, event_public_id):
        if not self._eligible(request):
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        payload = get_community_event_attendance_visibility(person_id=request.user.person_id, event_public_id=event_public_id)
        if payload is None:
            return Response({"detail": "The Event or participation is unavailable."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CommunityEventAttendanceVisibilityResponseSerializer(payload).data, status=status.HTTP_200_OK)

    def patch(self, request, event_public_id):
        if not self._eligible(request):
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        serializer = CommunityEventAttendanceVisibilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payload = update_community_event_attendance_visibility(person_id=request.user.person_id, event_public_id=event_public_id, attendance_visible=serializer.validated_data["attendance_visible"], request=request)
        except DjangoPermissionDenied:
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        if payload is None:
            return Response({"detail": "The Event or participation is unavailable."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CommunityEventAttendanceVisibilityResponseSerializer(payload).data, status=status.HTTP_200_OK)


class CommunityEventAttendeePreviewView(CommunityEventAttendeeBaseView):
    @extend_schema(
        operation_id="community_event_attendee_preview",
        responses={
            200: CommunityAttendeePreviewSerializer,
            400: OpenApiResponse(description="Invalid preview query."),
            401: OpenApiResponse(description="A valid Community session is required."),
            403: OpenApiResponse(description="Community access is unavailable."),
            404: OpenApiResponse(description="The Event is not available."),
        },
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        context, error = self._context(request, event_public_id, "community_event_attendee_preview")
        if error is not None:
            return error
        if request.query_params:
            return Response(
                {"detail": "The attendee preview does not accept query parameters."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        event_id, (_, discovery_enabled) = context
        if not discovery_enabled:
            return Response({
                "discovery_enabled": False,
                "confirmed_count": None,
                "community_confirmed_count": None,
                "attendees": [],
                "has_more": False,
            })
        queryset = visible_attendee_queryset(event_id=event_id, user=request.user)
        attendees = list(queryset[:5])
        has_more = queryset.values("pk")[5:6].exists()
        payload = {
            "discovery_enabled": True,
            "confirmed_count": confirmed_attendee_count(event_id=event_id),
            "community_confirmed_count": community_confirmed_attendee_count(event_id=event_id),
            "attendees": [attendee_projection(item) for item in attendees],
            "has_more": has_more,
        }
        return Response(CommunityAttendeePreviewSerializer(payload).data)


class CommunityEventAttendeeListView(CommunityEventAttendeeBaseView):
    @extend_schema(
        operation_id="community_event_attendee_list",
        parameters=[CommunityAttendeeQuerySerializer],
        responses={
            200: CommunityAttendeeListSerializer,
            400: OpenApiResponse(description="Invalid attendee query."),
            401: OpenApiResponse(description="A valid Community session is required."),
            403: OpenApiResponse(description="Community access is unavailable."),
            404: OpenApiResponse(description="The Event or page is not available."),
        },
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        context, error = self._context(request, event_public_id, "community_event_attendee_list")
        if error is not None:
            return error
        query_serializer = CommunityAttendeeQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        values = query_serializer.validated_data
        event_id, (_, discovery_enabled) = context
        if not discovery_enabled:
            return Response({
                "discovery_enabled": False,
                "confirmed_count": None,
                "community_confirmed_count": None,
                "count": 0,
                "next": None,
                "previous": None,
                "results": [],
            })
        queryset = search_attendee_queryset(
            visible_attendee_queryset(event_id=event_id, user=request.user),
            values.get("q", ""),
        )
        paginator = CommunityAttendeePagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        payload = {
            "discovery_enabled": True,
            "confirmed_count": confirmed_attendee_count(event_id=event_id),
            "community_confirmed_count": community_confirmed_attendee_count(event_id=event_id),
            "count": paginator.page.paginator.count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": [attendee_projection(item) for item in page],
        }
        return Response(CommunityAttendeeListSerializer(payload).data)


class CommunityEventTicketView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only metadata for the owner's current ticket."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_event_ticket",
        responses={200: OpenApiResponse(description="Current ticket metadata.")},
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket")
            return Response({"detail": "The ticket is not available."}, status=status.HTTP_404_NOT_FOUND)
        try:
            data = build_community_ticket_projection(event_id=event_id, user=request.user)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket")
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=event_id, operation="community_event_ticket")
            return Response({"detail": "The ticket is not available."}, status=status.HTTP_404_NOT_FOUND)
        response = Response(data)
        return response


class CommunityEventTicketQrView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only in-memory QR rendering for the current ticket."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_event_ticket_qr",
        responses={200: OpenApiResponse(description="Current ticket QR PNG.")},
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_qr")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        try:
            rendered = render_community_ticket_qr(event_id=event_id, user=request.user, request=request)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_qr")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=event_id, operation="community_event_ticket_qr")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        except CredentialInfrastructureUnavailable:
            return Response({"detail": "Ticket rendering is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        response = HttpResponse(rendered, content_type="image/png")
        return response


class CommunityEventTicketDownloadView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only in-memory PDF for the owner's current ticket."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_event_ticket_download",
        responses={200: OpenApiResponse(description="Current ticket PDF.")},
        tags=["Community"],
    )
    def get(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_download")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        try:
            data = render_community_ticket_pdf(event_id=event_id, user=request.user, request=request)
            projection = build_community_ticket_projection(event_id=event_id, user=request.user)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_download")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=event_id, operation="community_event_ticket_download")
            return Response({"detail": "The ticket is not currently available."}, status=status.HTTP_404_NOT_FOUND)
        except CredentialInfrastructureUnavailable:
            return Response({"detail": "Ticket rendering is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        response = HttpResponse(data, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{_safe_ticket_filename(projection["event"]["name"])}"'
        return response


class CommunityEventTicketResendView(ConsumerEventBaseView, generics.GenericAPIView):
    """Community-session-only current-ticket resend command."""

    authentication_classes = (CommunitySessionAuthentication,)
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        operation_id="community_event_ticket_resend",
        responses={202: OpenApiResponse(description="Ticket delivery request queued.")},
        tags=["Community"],
    )
    def post(self, request, event_public_id):
        event_id = _resolve_community_event_id(event_public_id)
        if event_id is None:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_resend")
            return Response({"detail": "The ticket is not available."}, status=status.HTTP_404_NOT_FOUND)
        try:
            queue_community_ticket_resend(event_id=event_id, user=request.user, request=request)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=None, operation="community_event_ticket_resend")
            return Response({"detail": "The ticket is not available."}, status=status.HTTP_404_NOT_FOUND)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="Ticket", entity_id=event_id, operation="community_event_ticket_resend")
            return Response({"detail": "The ticket is not available."}, status=status.HTTP_404_NOT_FOUND)
        except DjangoValidationError as exc:
            messages = exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages}
            flattened = " ".join(str(item) for values in messages.values() for item in (values if isinstance(values, list) else [values]))
            if "rate limited" in flattened.lower():
                return Response({"detail": "Ticket delivery was requested recently. Please try again later.", "code": "ticket_resend_rate_limited"}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            return Response({"detail": "The current ticket cannot be resent.", "code": "ticket_resend_unavailable"}, status=status.HTTP_409_CONFLICT)
        return Response({"detail": "Ticket delivery has been queued for request processing.", "code": "ticket_resend_queued"}, status=status.HTTP_202_ACCEPTED)


class ConsumerEventPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 50


class ConsumerEventListView(ConsumerEventBaseView, generics.ListAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    serializer_class = ConsumerEventDiscoverySerializer
    pagination_class = ConsumerEventPagination

    def get_queryset(self):
        query = ConsumerEventQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        self._next_event = params["next_event"]
        self._consumer_now = timezone.now()
        if params["next_event"]:
            return consumer_next_event_queryset(
                user=self.request.user,
                filters=params,
                now=self._consumer_now,
            )
        queryset = consumer_event_queryset_with_related(
            user=self.request.user,
            filters=params,
            now=self._consumer_now,
            include_promotional=not getattr(self.request.user, "is_authenticated", False) or not getattr(self.request.user, "person_id", None),
        )
        if params["lifecycle"] == "past":
            return queryset.order_by("-start_at", "-public_id")
        return queryset.order_by("start_at", "public_id")

    def paginate_queryset(self, queryset):
        if getattr(self, "_next_event", False):
            self.paginator.page_size = 1
        return super().paginate_queryset(queryset)


class ConsumerEventDetailView(ConsumerEventBaseView, generics.RetrieveAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    serializer_class = ConsumerEventSerializer
    lookup_field = "public_id"
    lookup_url_kwarg = "event_public_id"

    def get_queryset(self):
        # Discovery defaults to upcoming, but an explicitly addressed,
        # published Event remains readable across its derived lifecycle.
        return consumer_event_queryset_with_related(
            user=self.request.user,
            filters={"lifecycle": "all"},
            include_promotional=True,
        ).prefetch_related(
            Prefetch("media", queryset=EventMedia.objects.filter(is_active=True), to_attr="_consumer_media"),
            Prefetch("speaker_assignments", queryset=EventSpeaker.objects.select_related("speaker").filter(removed_at__isnull=True, speaker__consumer_visibility_enabled=True, speaker__is_archived=False, speaker__privacy_restricted=False), to_attr="_consumer_speaker_assignments"),
            Prefetch("agenda__items", queryset=EventAgendaItem.objects.select_related("agenda").prefetch_related(Prefetch("speaker_links", queryset=EventAgendaItemSpeaker.objects.select_related("event_speaker__speaker"), to_attr="_consumer_speaker_links")), to_attr="_consumer_items"),
        )

    def retrieve(self, request, *args, **kwargs):
        event = self.get_object()
        if event.visibility == event.Visibility.MEMBERS_ONLY and not is_active_consumer_member(request.user):
            data = event_content_projection(event, user=request.user, promotional=True, request=request)
            return Response(data)
        else:
            data = ConsumerEventSerializer(event, context=self.get_serializer_context()).data
            data.update(event_content_projection(event, user=request.user, request=request))
        return Response(ConsumerEventDetailSerializer(data).data)


class ConsumerSeriesDetailView(ConsumerEventBaseView, generics.RetrieveAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    lookup_field = "public_id"
    lookup_url_kwarg = "series_public_id"

    def get_queryset(self):
        return consumer_series_queryset(user=self.request.user)

    def retrieve(self, request, *args, **kwargs):
        data = series_content_projection(self.get_object(), user=request.user)
        return Response(ConsumerSeriesSerializer(data).data)


class ConsumerSpeakerDetailView(ConsumerEventBaseView, generics.RetrieveAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    lookup_url_kwarg = "speaker_id"

    def get_object(self):
        speaker = eligible_speaker(speaker_public_id=self.kwargs["speaker_public_id"], user=self.request.user)
        if speaker is None:
            _content_denial(self.request, "Speaker")
            raise NotFound()
        return speaker

    def retrieve(self, request, *args, **kwargs):
        data = speaker_content_projection(self.get_object(), user=request.user)
        return Response(ConsumerSpeakerSerializer(data).data)


class ConsumerSponsorDetailView(ConsumerEventBaseView, generics.RetrieveAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    lookup_url_kwarg = "sponsor_id"

    def get_object(self):
        sponsor = eligible_sponsor(sponsor_public_id=self.kwargs["sponsor_public_id"], user=self.request.user)
        if sponsor is None:
            _content_denial(self.request, "Sponsor")
            raise NotFound()
        return sponsor

    def retrieve(self, request, *args, **kwargs):
        data = sponsor_content_projection(self.get_object(), user=request.user)
        return Response(ConsumerSponsorSerializer(data).data)
