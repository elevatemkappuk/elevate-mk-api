import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.db.models import Q
from drf_spectacular.utils import extend_schema, OpenApiResponse
from rest_framework import generics, permissions, serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser, JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils.http import content_disposition_header

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.media_access import can_read_media, media_access_payload
from events.models import Event, EventCategory, EventMedia, EventPublicationSchedule, EventSeries, EventTag, Venue
from audit.models import AuditEvent
from events.serializers import (EventCategorySerializer, EventMediaAccessSerializer, EventMediaCreateSerializer, EventMediaSerializer, EventMediaUpdateSerializer,
    EventPublicationScheduleRequestSerializer, EventSeriesFutureUpdateSerializer, EventSeriesSerializer, EventSerializer, EventTagSerializer, VenueSerializer)
from events.services import (apply_series_future_update, create_event, create_event_series, create_event_taxonomy, create_media, delete_event,
    recurrence_preview, remove_media, schedule_publication, transition_event, update_event, update_event_series, update_media)
from staff_access.models import CapabilityDefinition
from staff_access.permissions import HasCrmOperationalAccess


logger = logging.getLogger(__name__)


class EventsBaseView:
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated, HasCrmOperationalAccess]


def permitted(user, capability, request):
    from staff_access.permissions import user_has_capability
    return user_has_capability(user, capability, request=request)


def _create_media_from_request(*, request, owner):
    """Validate parsed multipart data without copying uploaded file handles."""
    serializer = EventMediaCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    values = serializer.validated_data
    try:
        return create_media(
            actor=request.user,
            **owner,
            uploaded_file=values.get("file"),
            purpose=values["purpose"],
            media_kind=values["media_kind"],
            title=values.get("title", ""),
            caption=values.get("caption", ""),
            alt_text=values.get("alt_text", ""),
            access_mode=values.get("access_mode", EventMedia.AccessMode.STAFF_ONLY),
            provider=values.get("external_provider", ""),
            video_id=values.get("external_video_id", ""),
        )
    except DjangoValidationError as exc:
        detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
        raise serializers.ValidationError(detail) from exc


def media_preview_response(*, request, media):
    delivery = media_access_payload(media=media, preview_url="")
    if delivery["delivery"] == "signed-url":
        response = redirect(delivery["url"])
        response["Cache-Control"] = "private, no-store"
        return response
    try:
        stream = default_storage.open(media.storage_object_key, mode="rb")
    except (FileNotFoundError, OSError):
        raise Http404("Media file is unavailable.")
    response = FileResponse(stream, content_type=media.mime_type or "application/octet-stream")
    response["Content-Disposition"] = content_disposition_header(False, media.original_filename or "media")
    response["Cache-Control"] = "private, no-store"
    return response


class EventListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = Event.objects.select_related("series", "venue", "category").prefetch_related("tags")
    serializer_class = EventSerializer
    class Pagination(PageNumberPagination):
        page_size = 25
        page_size_query_param = "page_size"
        max_page_size = 100

    pagination_class = Pagination

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params
        if params.get("q"):
            query = params["q"].strip()
            queryset = queryset.filter(Q(name__icontains=query) | Q(short_description__icontains=query))
        for field in ("status", "publication_status", "format", "visibility"):
            value = params.get(field)
            if value:
                queryset = queryset.filter(**{field: value})
        if params.get("category"):
            queryset = queryset.filter(category_id=params["category"])
        if params.get("series"):
            queryset = queryset.filter(series_id=params["series"])
        if params.get("from_date"):
            queryset = queryset.filter(start_at__date__gte=params["from_date"])
        if params.get("to_date"):
            queryset = queryset.filter(start_at__date__lte=params["to_date"])
        ordering = params.get("ordering", "-start_at")
        allowed_ordering = {"name", "-name", "start_at", "-start_at", "updated_at", "-updated_at"}
        return queryset.order_by(ordering if ordering in allowed_ordering else "-start_at")
    def list(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        # Preserve the established internal client contract for callers that do
        # not request directory controls; the CRM directory sends query params
        # and receives the paginated contract below.
        if not request.query_params:
            return Response(self.get_serializer(self.get_queryset(), many=True, context={"request": request}).data)
        return super().list(request, *args, **kwargs)
    def create(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_CREATE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = self.get_serializer(data=request.data, context={"request": request}); serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(create_event(actor=request.user, **serializer.validated_data), context={"request": request}).data, status=201)


class EventDetailView(EventsBaseView, generics.RetrieveUpdateAPIView):
    queryset = Event.objects.all(); serializer_class = EventSerializer
    def retrieve(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().retrieve(request, *args, **kwargs)
    def update(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request): return Response({"detail": "You do not have the required capability."}, status=403)
        obj = self.get_object(); serializer = self.get_serializer(obj, data=request.data, partial=kwargs.pop("partial", False), context={"request": request}); serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(update_event(event=obj, actor=request.user, **serializer.validated_data), context={"request": request}).data)


class EventActivityView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        events = AuditEvent.objects.filter(entity_type="Event", entity_id=str(pk)).select_related("actor_user").order_by("-occurred_at", "-id")[:100]
        return Response([{
            "id": item.id,
            "action": item.action,
            "occurred_at": item.occurred_at,
            "actor_name": item.actor_user.get_full_name() or item.actor_user.email if item.actor_user else "System",
            "changes": item.changes,
        } for item in events])


class EventTransitionView(EventsBaseView, APIView):
    def post(self, request, pk, transition):
        caps = {"publish": CapabilityDefinition.EVENTS_PUBLISH, "unpublish": CapabilityDefinition.EVENTS_PUBLISH, "cancel": CapabilityDefinition.EVENTS_CANCEL, "postpone": CapabilityDefinition.EVENTS_CANCEL, "archive": CapabilityDefinition.EVENTS_ARCHIVE, "restore": CapabilityDefinition.EVENTS_RESTORE}
        if transition not in caps or not permitted(request.user, caps[transition], request): return Response({"detail": "You do not have the required capability."}, status=403)
        event = transition_event(event=get_object_or_404(Event, pk=pk), actor=request.user, transition=transition, reason=request.data.get("reason", ""))
        return Response(EventSerializer(event, context={"request": request}).data)


class EventPublicationScheduleView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PUBLISH, request): return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventPublicationScheduleRequestSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        schedule = schedule_publication(event=get_object_or_404(Event, pk=pk), actor=request.user, **serializer.validated_data)
        return Response({"id": schedule.id, "status": schedule.status, "action": schedule.action, "execute_at": schedule.execute_at}, status=201)
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(list(EventPublicationSchedule.objects.filter(event_id=pk).values("id", "action", "execute_at", "status", "attempts", "processed_at", "last_error_code")))


class EventPublicationScheduleCancelView(EventsBaseView, APIView):
    def post(self, request, pk, schedule_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_PUBLISH, request): return Response({"detail": "You do not have the required capability."}, status=403)
        from events.services import cancel_publication_schedule
        schedule = cancel_publication_schedule(schedule=get_object_or_404(EventPublicationSchedule, pk=schedule_id, event_id=pk), actor=request.user)
        return Response({"id": schedule.id, "status": schedule.status})


class EventRecurrencePreviewView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(recurrence_preview(series=get_object_or_404(EventSeries, pk=pk)))


class EventRecurrenceGenerateView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        from events.services import generate_series_occurrences
        raw_limit = request.data.get("limit", 100)
        try:
            limit = min(max(int(raw_limit), 1), 100)
        except (TypeError, ValueError):
            return Response({"limit": "Enter a whole number between 1 and 100."}, status=400)
        events = generate_series_occurrences(series=get_object_or_404(EventSeries, pk=pk), actor=request.user, limit=limit)
        return Response(EventSerializer(events, many=True, context={"request": request}).data, status=201)


class EventDeleteView(EventsBaseView, APIView):
    def delete(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_DELETE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        evidence = delete_event(event=get_object_or_404(Event, pk=pk), actor=request.user, confirmation_text=request.data.get("confirmation_text", ""))
        return Response({"deleted": True, "evidence_id": evidence.pk})


class EventMediaListCreateView(EventsBaseView, APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(EventMediaSerializer(EventMedia.objects.filter(event_id=pk, is_active=True), many=True).data)
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event media upload denied: status=403 event_id=%s actor_id=%s", pk, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        event = get_object_or_404(Event, pk=pk)
        media = _create_media_from_request(request=request, owner={"event": event})
        return Response(EventMediaSerializer(media).data, status=201)


class EventMediaDetailView(EventsBaseView, APIView):
    def patch(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event media update denied: status=403 event_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventMediaUpdateSerializer(data=request.data, partial=True); serializer.is_valid(raise_exception=True)
        media = EventMedia.objects.filter(pk=media_id, event_id=pk).first()
        if media is None:
            logger.warning("Event media update unavailable: status=404 event_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            raise Http404
        media = update_media(media=media, actor=request.user, **serializer.validated_data)
        return Response(EventMediaSerializer(media).data)
    def delete(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        remove_media(media=get_object_or_404(EventMedia, pk=media_id, event_id=pk), actor=request.user); return Response(status=204)


class ProtectedMediaReadView(EventsBaseView, APIView):
    """Protect success and DRF authentication/permission/error responses alike."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        if response.status_code in (401, 403, 404, 503):
            logger.warning(
                "Protected event media request denied: operation=%s status=%s resource=%s parent_id=%s media_id=%s",
                self.media_operation,
                response.status_code,
                self.media_owner_field,
                kwargs.get("pk"),
                kwargs.get("media_id"),
            )
        return response

    media_owner_field = "event_id"
    preview_route = "event-media-preview"
    media_operation = "EVENT_MEDIA_ACCESS"

    def get_media(self, *, pk, media_id):
        return get_object_or_404(
            EventMedia, pk=media_id, is_active=True, **{self.media_owner_field: pk}
        )


class EventMediaAccessView(ProtectedMediaReadView):
    @extend_schema(
        auth=[{"sessionAuth": []}],
        responses={
            200: EventMediaAccessSerializer,
            401: OpenApiResponse(description="A current CRM session is required."),
            403: OpenApiResponse(description="Active CRM role and EVENTS_READ are required; no superuser bypass."),
            404: OpenApiResponse(description="Active owned uploaded media is unavailable."),
            503: OpenApiResponse(description="Private signed media delivery is temporarily unavailable."),
        },
        description=(
            "Resolve active uploaded media owned by this parent after CRM session and EVENTS_READ checks. "
            "Returns exactly delivery, url and expires_in. Local delivery uses the relative authorized API "
            "preview URL with null expiry; S3 delivery uses a storage-signed URL valid for at most 300 "
            "seconds, honoring shorter configured expiry. Issued S3 URLs remain valid until expiry. "
            "All responses use private, no-store and no-referrer. External media is unavailable."
        ),
        tags=["events"],
    )
    def get(self, request, pk, media_id):
        if not can_read_media(request=request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        media = self.get_media(pk=pk, media_id=media_id)
        payload = media_access_payload(
            media=media,
            preview_url=reverse(self.preview_route, kwargs={"pk": pk, "media_id": media_id}),
        )
        return Response(EventMediaAccessSerializer(payload).data)


class EventSeriesMediaAccessView(EventMediaAccessView):
    media_owner_field = "series_id"
    preview_route = "event-series-media-preview"
    media_operation = "EVENT_SERIES_MEDIA_ACCESS"


class EventMediaPreviewView(ProtectedMediaReadView):
    media_operation = "EVENT_MEDIA_PREVIEW"

    def get(self, request, pk, media_id):
        if not can_read_media(request=request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        media = self.get_media(pk=pk, media_id=media_id)
        return media_preview_response(request=request, media=media)


class EventSeriesMediaListCreateView(EventsBaseView, APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(EventMediaSerializer(EventMedia.objects.filter(series_id=pk, is_active=True), many=True).data)

    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event Series media upload denied: status=403 series_id=%s actor_id=%s", pk, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        series = get_object_or_404(EventSeries, pk=pk)
        media = _create_media_from_request(request=request, owner={"series": series})
        return Response(EventMediaSerializer(media).data, status=201)


class EventSeriesMediaDetailView(EventsBaseView, APIView):
    def patch(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event Series media update denied: status=403 series_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventMediaUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        media = EventMedia.objects.filter(pk=media_id, series_id=pk).first()
        if media is None:
            logger.warning("Event Series media update unavailable: status=404 series_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            raise Http404
        media = update_media(
            media=media,
            actor=request.user,
            **serializer.validated_data,
        )
        return Response(EventMediaSerializer(media).data)

    def delete(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        remove_media(media=get_object_or_404(EventMedia, pk=media_id, series_id=pk), actor=request.user)
        return Response(status=204)


class EventSeriesMediaPreviewView(EventMediaPreviewView):
    media_owner_field = "series_id"
    media_operation = "EVENT_SERIES_MEDIA_PREVIEW"


class EventSeriesListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = EventSeries.objects.all(); serializer_class = EventSeriesSerializer
    def list(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().list(request, *args, **kwargs)
    def get_queryset(self): return super().get_queryset() if permitted(self.request.user, CapabilityDefinition.EVENTS_READ, self.request) else self.queryset.none()
    def perform_create(self, serializer):
        if not permitted(self.request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, self.request): self.permission_denied(self.request)
        self._created_series = create_event_series(actor=self.request.user, **serializer.validated_data)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, context={"request": request}); serializer.is_valid(raise_exception=True); self.perform_create(serializer)
        return Response(self.get_serializer(self._created_series, context={"request": request}).data, status=201)


class EventSeriesDetailView(EventsBaseView, generics.RetrieveUpdateAPIView):
    queryset = EventSeries.objects.all(); serializer_class = EventSeriesSerializer
    def retrieve(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().retrieve(request, *args, **kwargs)
    def update(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=kwargs.pop("partial", False), context={"request": request}); serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(update_event_series(series=serializer.instance, actor=request.user, **serializer.validated_data), context={"request": request}).data)


class EventSeriesFutureUpdateView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        changes = request.data.get("changes", {})
        if any(field in changes for field in ("online_join_url", "online_access_instructions", "online_platform")) and not permitted(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request):
            return Response({"detail": "Online joining information requires the Events online-access capability."}, status=403)
        serializer = EventSeriesFutureUpdateSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        result = apply_series_future_update(series=get_object_or_404(EventSeries, pk=pk), actor=request.user, **serializer.validated_data)
        return Response({"updated_count": result["updated_count"], "updated_event_ids": result["updated_event_ids"]})


class EventTaxonomyView(EventsBaseView, APIView):
    model = EventCategory; serializer_class = EventCategorySerializer; capability = CapabilityDefinition.EVENTS_TAXONOMY_MANAGE
    def get(self, request):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(self.serializer_class(self.model.objects.filter(is_active=True), many=True).data)
    def post(self, request):
        if not permitted(request.user, self.capability, request): return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = self.serializer_class(data=request.data); serializer.is_valid(raise_exception=True)
        return Response(self.serializer_class(create_event_taxonomy(model=self.model, actor=request.user, **serializer.validated_data)).data, status=201)


class EventTagView(EventTaxonomyView):
    model = EventTag; serializer_class = EventTagSerializer


class VenueView(EventTaxonomyView):
    model = Venue; serializer_class = VenueSerializer; capability = CapabilityDefinition.EVENTS_VENUE_MANAGE
