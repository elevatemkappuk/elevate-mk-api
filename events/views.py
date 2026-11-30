from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import FormParser, MultiPartParser, JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.models import Event, EventMedia, EventSeries, EventPublicationSchedule
from events.serializers import EventMediaSerializer, EventSerializer, EventSeriesSerializer
from events.services import create_event, create_media, delete_event, process_due_publication_schedules, recurrence_preview, remove_media, schedule_publication, transition_event, update_event, update_media
from staff_access.models import CapabilityDefinition
from staff_access.permissions import HasCapability


class EventsBaseView:
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated]


class EventListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = Event.objects.select_related("series", "venue", "category").prefetch_related("tags")
    serializer_class = EventSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if not self.request.user.is_superuser and not __import__("staff_access.permissions", fromlist=["user_has_capability"]).user_has_capability(self.request.user, CapabilityDefinition.EVENTS_READ, request=self.request):
            return queryset.none()
        return queryset

    def list(self, request, *args, **kwargs):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        return super().list(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        if not __import__("staff_access.permissions", fromlist=["user_has_capability"]).user_has_capability(request.user, CapabilityDefinition.EVENTS_CREATE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = create_event(actor=request.user, **serializer.validated_data)
        return Response(self.get_serializer(event).data, status=status.HTTP_201_CREATED)


class EventDetailView(EventsBaseView, generics.RetrieveUpdateAPIView):
    queryset = Event.objects.all()
    serializer_class = EventSerializer

    def retrieve(self, request, *args, **kwargs):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        return super().retrieve(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        if not __import__("staff_access.permissions", fromlist=["user_has_capability"]).user_has_capability(request.user, CapabilityDefinition.EVENTS_EDIT, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        event = self.get_object()
        serializer = self.get_serializer(event, data=request.data, partial=kwargs.pop("partial", False))
        serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(update_event(event=event, actor=request.user, **serializer.validated_data), context={"request": request}).data)


class EventTransitionView(EventsBaseView, APIView):
    def post(self, request, pk, transition):
        capability_by_transition = {
            "publish": CapabilityDefinition.EVENTS_PUBLISH,
            "unpublish": CapabilityDefinition.EVENTS_PUBLISH,
            "cancel": CapabilityDefinition.EVENTS_CANCEL,
            "postpone": CapabilityDefinition.EVENTS_CANCEL,
            "archive": CapabilityDefinition.EVENTS_ARCHIVE,
            "restore": CapabilityDefinition.EVENTS_RESTORE,
        }
        from staff_access.permissions import user_has_capability
        capability = capability_by_transition.get(transition)
        if capability is None or not user_has_capability(request.user, capability, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        event = get_object_or_404(Event, pk=pk)
        event = transition_event(event=event, actor=request.user, transition=transition, reason=request.data.get("reason", ""))
        return Response(EventSerializer(event, context={"request": request}).data)


class EventPublicationScheduleView(EventsBaseView, APIView):
    def post(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_PUBLISH, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        event = get_object_or_404(Event, pk=pk)
        schedule = schedule_publication(event=event, actor=request.user, action=request.data.get("action"), execute_at=request.data.get("execute_at"), idempotency_key=request.data.get("idempotency_key", ""))
        return Response({"id": schedule.id, "status": schedule.status}, status=status.HTTP_201_CREATED)

    def get(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        schedules = EventPublicationSchedule.objects.filter(event_id=pk).values("id", "action", "execute_at", "status", "attempts", "processed_at", "last_error_code")
        return Response(list(schedules))


class EventPublicationScheduleCancelView(EventsBaseView, APIView):
    def post(self, request, pk, schedule_id):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_PUBLISH, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        from events.services import cancel_publication_schedule
        schedule = cancel_publication_schedule(schedule=get_object_or_404(EventPublicationSchedule, pk=schedule_id, event_id=pk), actor=request.user)
        return Response({"id": schedule.id, "status": schedule.status})


class EventRecurrencePreviewView(EventsBaseView, APIView):
    def get(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        return Response(recurrence_preview(series=get_object_or_404(EventSeries, pk=pk)))


class EventRecurrenceGenerateView(EventsBaseView, APIView):
    def post(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        from events.services import generate_series_occurrences
        events = generate_series_occurrences(series=get_object_or_404(EventSeries, pk=pk), actor=request.user, limit=min(int(request.data.get("limit", 100)), 100))
        return Response(EventSerializer(events, many=True, context={"request": request}).data, status=status.HTTP_201_CREATED)


class EventDeleteView(EventsBaseView, APIView):
    def delete(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_DELETE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        evidence = delete_event(event=get_object_or_404(Event, pk=pk), actor=request.user, confirmation_text=request.data.get("confirmation_text", ""))
        return Response({"deleted": True, "evidence_id": evidence.pk}, status=status.HTTP_200_OK)


class EventMediaListCreateView(EventsBaseView, APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        return Response(EventMediaSerializer(EventMedia.objects.filter(event_id=pk, is_active=True), many=True).data)

    def post(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        media = create_media(actor=request.user, event=get_object_or_404(Event, pk=pk), uploaded_file=request.FILES.get("file"), purpose=request.data.get("purpose"), media_kind=request.data.get("media_kind"), title=request.data.get("title", ""), caption=request.data.get("caption", ""), alt_text=request.data.get("alt_text", ""), access_mode=request.data.get("access_mode", EventMedia.AccessMode.STAFF_ONLY), provider=request.data.get("external_provider", ""), video_id=request.data.get("external_video_id", ""))
        return Response(EventMediaSerializer(media).data, status=status.HTTP_201_CREATED)


class EventMediaDetailView(EventsBaseView, APIView):
    def patch(self, request, pk, media_id):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        media = get_object_or_404(EventMedia, pk=media_id, event_id=pk)
        media = update_media(media=media, actor=request.user, **{key: request.data[key] for key in ("title", "caption", "alt_text", "access_mode", "display_order", "is_active") if key in request.data})
        return Response(EventMediaSerializer(media).data)

    def delete(self, request, pk, media_id):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        remove_media(media=get_object_or_404(EventMedia, pk=media_id, event_id=pk), actor=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class EventSeriesListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = EventSeries.objects.all()
    serializer_class = EventSeriesSerializer

    def get_queryset(self):
        from staff_access.permissions import user_has_capability
        return super().get_queryset() if user_has_capability(self.request.user, CapabilityDefinition.EVENTS_READ, request=self.request) else self.queryset.none()

    def list(self, request, *args, **kwargs):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(self.request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request=self.request):
            self.permission_denied(self.request)
        tags = serializer.validated_data.pop("tags", None)
        series = EventSeries(created_by=self.request.user, updated_by=self.request.user, **serializer.validated_data)
        series.full_clean()
        series.save()
        if tags is not None:
            series.tags.set(tags)
