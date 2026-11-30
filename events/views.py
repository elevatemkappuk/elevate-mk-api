from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.models import Event, EventSeries
from events.serializers import EventSerializer, EventSeriesSerializer
from events.services import create_event, schedule_publication, transition_event, update_event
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

    def update(self, request, *args, **kwargs):
        if not __import__("staff_access.permissions", fromlist=["user_has_capability"]).user_has_capability(request.user, CapabilityDefinition.EVENTS_EDIT, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        event = self.get_object()
        serializer = self.get_serializer(event, data=request.data, partial=kwargs.pop("partial", False))
        serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(update_event(event=event, actor=request.user, **serializer.validated_data)).data)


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
        return Response(EventSerializer(event).data)


class EventPublicationScheduleView(EventsBaseView, APIView):
    def post(self, request, pk):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(request.user, CapabilityDefinition.EVENTS_PUBLISH, request=request):
            return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)
        event = get_object_or_404(Event, pk=pk)
        schedule = schedule_publication(event=event, actor=request.user, action=request.data.get("action"), execute_at=request.data.get("execute_at"), idempotency_key=request.data.get("idempotency_key", ""))
        return Response({"id": schedule.id, "status": schedule.status}, status=status.HTTP_201_CREATED)


class EventSeriesListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = EventSeries.objects.all()
    serializer_class = EventSeriesSerializer

    def get_queryset(self):
        from staff_access.permissions import user_has_capability
        return super().get_queryset() if user_has_capability(self.request.user, CapabilityDefinition.EVENTS_READ, request=self.request) else self.queryset.none()

    def perform_create(self, serializer):
        from staff_access.permissions import user_has_capability
        if not user_has_capability(self.request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request=self.request):
            self.permission_denied(self.request)
        tags = serializer.validated_data.pop("tags", None)
        series = EventSeries.objects.create(created_by=self.request.user, updated_by=self.request.user, **serializer.validated_data)
        if tags is not None:
            series.tags.set(tags)
