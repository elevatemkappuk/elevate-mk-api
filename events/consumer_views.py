"""Read-only consumer Event endpoints."""

import logging

from django.utils import timezone
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from rest_framework import generics, permissions, status
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.consumer_access import consumer_event_queryset_with_related, consumer_next_event_queryset, is_active_consumer_member
from events.models import EventAgendaItem, EventAgendaItemSpeaker, EventMedia, EventSpeaker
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
from events.consumer_participation import CommunityParticipationUnavailable, build_community_participation_projection
from events.consumer_participation_serializers import CommunityParticipationProjectionSerializer


logger = logging.getLogger(__name__)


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
    def get(self, request, event_id):
        try:
            data = build_community_participation_projection(event_id=event_id, user=request.user)
        except DjangoPermissionDenied:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=None, operation="community_event_participation")
            return Response({"detail": "Community access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        except CommunityParticipationUnavailable:
            record_authorization_denial(request=request, actor=request.user, entity_type="EventParticipation", entity_id=event_id, operation="community_event_participation")
            return Response({"detail": "The Event is not available."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CommunityParticipationProjectionSerializer(data).data)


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
