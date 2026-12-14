from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Q
from django.http import Http404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from events.assignment_serializers import (
    EventSeriesSpeakerAssignmentSerializer, EventSpeakerAssignmentSerializer,
    SpeakerAssignmentCreateSerializer, SpeakerAssignmentHistorySerializer,
    SpeakerAssignmentLifecycleSerializer, SpeakerAssignmentPatchSerializer,
)
from events.assignment_services import (
    assign_event_series_speaker_inline, assign_event_speaker_inline,
    assignment_ordering, remove_event_series_speaker, remove_event_speaker,
    reinstate_event_series_speaker, reinstate_event_speaker,
    update_event_series_speaker_role, update_event_speaker_role,
)
from events.models import Event, EventSeries, EventSeriesSpeaker, EventSpeaker, Speaker
from events.speaker_views import SpeakerBaseView
from staff_access.models import CapabilityDefinition


def _validation_response(exc):
    return Response(getattr(exc, "message_dict", {"detail": exc.messages}), status=status.HTTP_400_BAD_REQUEST)


class _AssignmentParentView(SpeakerBaseView):
    parent_model = None
    assignment_model = None
    output_serializer = None
    capability = None
    parent_kwarg = None
    parent_field = None

    def _parent(self, parent_id):
        try:
            return self.parent_model.objects.get(pk=parent_id)
        except self.parent_model.DoesNotExist:
            raise Http404

    def _queryset(self, parent_id, include_removed=False):
        filters = {f"{self.parent_field}_id": parent_id}
        if not include_removed:
            filters["removed_at__isnull"] = True
        return self.assignment_model.objects.filter(**filters).select_related("speaker", self.parent_field).order_by(*assignment_ordering())

    def _create(self, request, parent_id):
        if not self.allowed_all(request, CapabilityDefinition.EVENTS_READ, self.capability):
            return self.deny()
        serializer = SpeakerAssignmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        if values.get("speaker") is not None and not self.allowed(request, CapabilityDefinition.EVENTS_CREATE):
            return self.deny()
        try:
            if self.parent_model is Event:
                assignment = assign_event_speaker_inline(
                    event_id=parent_id, actor=request.user, request=request,
                    role=values["primary_role"], speaker_id=values.get("speaker_id"),
                    speaker_values=values.get("speaker"),
                )
            else:
                assignment = assign_event_series_speaker_inline(
                    series_id=parent_id, actor=request.user, request=request,
                    role=values["primary_role"], speaker_id=values.get("speaker_id"),
                    speaker_values=values.get("speaker"),
                )
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(self.output_serializer(assignment, context={"request": request}).data, status=status.HTTP_201_CREATED)

    def get(self, request, parent_id):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        self._parent(parent_id)
        include_removed = request.query_params.get("include_removed", "false").lower() in {"1", "true", "yes"}
        assignments = self._queryset(parent_id, include_removed=include_removed)
        return Response(self.output_serializer(assignments, many=True, context={"request": request}).data)

    def post(self, request, parent_id):
        self._parent(parent_id)
        return self._create(request, parent_id)


@extend_schema_view(
    get=extend_schema(operation_id="event_speakers_list"),
    post=extend_schema(operation_id="event_speakers_create"),
)
class EventSpeakerAssignmentListView(_AssignmentParentView):
    parent_model = Event
    assignment_model = EventSpeaker
    output_serializer = EventSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_EDIT
    parent_field = "event"


@extend_schema_view(
    get=extend_schema(operation_id="event_series_speakers_list"),
    post=extend_schema(operation_id="event_series_speakers_create"),
)
class EventSeriesSpeakerAssignmentListView(_AssignmentParentView):
    parent_model = EventSeries
    assignment_model = EventSeriesSpeaker
    output_serializer = EventSeriesSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_SERIES_MANAGE
    parent_field = "series"


class _AssignmentDetailView(_AssignmentParentView):
    def _assignment(self, parent_id, assignment_id):
        try:
            return self.assignment_model.objects.select_related("speaker", self.parent_field).get(pk=assignment_id, **{f"{self.parent_field}_id": parent_id})
        except self.assignment_model.DoesNotExist:
            raise Http404

    def get(self, request, parent_id, assignment_id):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        assignment = self._assignment(parent_id, assignment_id)
        return Response(self.output_serializer(assignment, context={"request": request}).data)

    def patch(self, request, parent_id, assignment_id):
        if not self.allowed(request, self.capability):
            return self.deny()
        serializer = SpeakerAssignmentPatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            if self.parent_model is Event:
                assignment = update_event_speaker_role(event_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **values)
            else:
                assignment = update_event_series_speaker_role(series_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **values)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(self.output_serializer(assignment, context={"request": request}).data)

    def delete(self, request, parent_id, assignment_id):
        if not self.allowed(request, self.capability):
            return self.deny()
        serializer = SpeakerAssignmentLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            if self.parent_model is Event:
                assignment = remove_event_speaker(event_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **serializer.validated_data)
            else:
                assignment = remove_event_series_speaker(series_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(self.output_serializer(assignment, context={"request": request}).data)

class _AssignmentReinstateView(_AssignmentParentView):
    def post(self, request, parent_id, assignment_id):
        if not self.allowed(request, self.capability):
            return self.deny()
        serializer = SpeakerAssignmentLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            if self.parent_model is Event:
                assignment = reinstate_event_speaker(event_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **serializer.validated_data)
            else:
                assignment = reinstate_event_series_speaker(series_id=parent_id, assignment_id=assignment_id, actor=request.user, request=request, **serializer.validated_data)
        except PermissionDenied:
            return self.deny()
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(self.output_serializer(assignment, context={"request": request}).data)


@extend_schema_view(
    get=extend_schema(operation_id="event_speakers_retrieve"),
    patch=extend_schema(operation_id="event_speakers_update"),
    delete=extend_schema(operation_id="event_speakers_delete"),
)
class EventSpeakerAssignmentDetailView(_AssignmentDetailView):
    parent_model = Event
    assignment_model = EventSpeaker
    output_serializer = EventSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_EDIT
    parent_field = "event"


@extend_schema_view(
    get=extend_schema(operation_id="event_series_speakers_retrieve"),
    patch=extend_schema(operation_id="event_series_speakers_update"),
    delete=extend_schema(operation_id="event_series_speakers_delete"),
)
class EventSeriesSpeakerAssignmentDetailView(_AssignmentDetailView):
    parent_model = EventSeries
    assignment_model = EventSeriesSpeaker
    output_serializer = EventSeriesSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_SERIES_MANAGE
    parent_field = "series"


class EventSpeakerAssignmentReinstateView(_AssignmentReinstateView):
    parent_model = Event
    assignment_model = EventSpeaker
    output_serializer = EventSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_EDIT
    parent_field = "event"


class EventSeriesSpeakerAssignmentReinstateView(_AssignmentReinstateView):
    parent_model = EventSeries
    assignment_model = EventSeriesSpeaker
    output_serializer = EventSeriesSpeakerAssignmentSerializer
    capability = CapabilityDefinition.EVENTS_SERIES_MANAGE
    parent_field = "series"


class SpeakerAssignmentHistoryView(SpeakerBaseView):
    def get(self, request, pk):
        if not self.allowed(request, CapabilityDefinition.EVENTS_READ):
            return self.deny()
        if not Speaker.objects.filter(pk=pk).exists():
            raise Http404
        event_rows = EventSpeaker.objects.filter(speaker_id=pk).select_related("event")
        series_rows = EventSeriesSpeaker.objects.filter(speaker_id=pk).select_related("series")
        rows = [
            {"id": row.pk, "assignment_type": "EVENT", "parent_id": row.event_id, "parent_name": row.event.name, "primary_role": row.primary_role, "revision": row.revision, "active": row.removed_at is None, "removed_at": row.removed_at, "start_at": row.event.start_at, "end_at": row.event.end_at, "timezone": row.event.timezone, "status": row.event.status, "publication_status": row.event.publication_status}
            for row in event_rows
        ] + [
            {"id": row.pk, "assignment_type": "EVENT_SERIES", "parent_id": row.series_id, "parent_name": row.series.title, "primary_role": row.primary_role, "revision": row.revision, "active": row.removed_at is None, "removed_at": row.removed_at, "start_at": row.series.first_start_at, "end_at": None, "timezone": row.series.timezone, "status": "ACTIVE" if row.series.is_active else "INACTIVE", "publication_status": None}
            for row in series_rows
        ]
        rows.sort(key=lambda row: (row["start_at"] is None, row["start_at"], row["id"]))
        return Response(SpeakerAssignmentHistorySerializer(rows, many=True).data)
