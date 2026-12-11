"""Read-only consumer Event endpoints."""

import logging

from django.utils import timezone
from rest_framework import generics
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.pagination import PageNumberPagination

from events.consumer_access import consumer_event_queryset_with_related, consumer_next_event_queryset
from events.consumer_serializers import ConsumerEventQuerySerializer, ConsumerEventSerializer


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
    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["lifecycle_now"] = getattr(self, "_consumer_now", timezone.now())
        return context

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Vary"] = "Authorization, Cookie"
        return response


class ConsumerEventPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 50


class ConsumerEventListView(ConsumerEventBaseView, generics.ListAPIView):
    authentication_classes = (ConsumerEventAuthentication,)
    serializer_class = ConsumerEventSerializer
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
        )
