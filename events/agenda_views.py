from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, OpenApiResponse
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from events.agenda_serializers import (
    AgendaItemCreateSerializer, AgendaItemRemoveSerializer, AgendaItemUpdateSerializer,
    AgendaReschedulePreviewSerializer, AgendaRevisionActionSerializer,
    AgendaItemSerializer, AgendaMutationResponseSerializer, AgendaSerializer,
)
from events.agenda_services import (
    create_agenda_item, delete_agenda_item, get_event_agenda, preview_coordinated_reschedule,
    publish_agenda, unpublish_agenda, update_agenda_item,
)
from events.models import Event, EventAgenda
from events.views import EventsBaseView, permitted
from staff_access.models import CapabilityDefinition


def _detail(exc):
    return exc.message_dict if hasattr(exc, "message_dict") else exc.messages


def _validation_response(exc):
    detail = _detail(exc)
    stale = isinstance(detail, dict) and any(key in detail for key in ("expected_revision", "expected_agenda_revision", "agenda", "conflict"))
    return Response(detail, status=status.HTTP_409_CONFLICT if stale else status.HTTP_400_BAD_REQUEST)


def _speaker_projection(link):
    speaker = link.event_speaker.speaker
    display_name = " ".join(part for part in (speaker.first_name, speaker.last_name) if part).strip()
    return {"event_speaker_id": link.event_speaker_id, "display_name": display_name, "primary_role": link.event_speaker.primary_role}


def _agenda_payload(event_id, agenda):
    if agenda is None:
        return {"agenda_id": None, "event_id": event_id, "publication_status": EventAgenda.PublicationStatus.DRAFT, "revision": None, "items": []}
    items = []
    for item in agenda.items.all():
        items.append({
            "id": item.pk,
            "title": item.title,
            "description": item.description,
            "start_at": item.start_at,
            "revision": item.revision,
            "speakers": [_speaker_projection(link) for link in item.speaker_links.all()],
        })
    return {"agenda_id": agenda.pk, "event_id": event_id, "publication_status": agenda.publication_status, "revision": agenda.revision, "items": items}


def _item_payload(item):
    return {
        "id": item.pk,
        "title": item.title,
        "description": item.description,
        "start_at": item.start_at,
        "revision": item.revision,
        "speakers": [
            _speaker_projection(link)
            for link in item.speaker_links.select_related("event_speaker__speaker").all()
        ],
    }


class EventAgendaView(EventsBaseView, APIView):
    @extend_schema(responses=AgendaSerializer, tags=["events-agenda"])
    def get(self, request, event_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        get_object_or_404(Event, pk=event_id)
        return Response(AgendaSerializer(_agenda_payload(event_id, get_event_agenda(event_id))).data)


class EventAgendaItemCreateView(EventsBaseView, APIView):
    @extend_schema(request=AgendaItemCreateSerializer, responses={201: AgendaMutationResponseSerializer}, tags=["events-agenda"])
    def post(self, request, event_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = AgendaItemCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            item = create_agenda_item(event_id=event_id, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation_response(exc)
        agenda = get_event_agenda(event_id)
        return Response({"item": _item_payload(item), "agenda": _agenda_payload(event_id, agenda)}, status=201)


class EventAgendaItemDetailView(EventsBaseView, APIView):
    @extend_schema(request=AgendaItemUpdateSerializer, responses=AgendaMutationResponseSerializer, tags=["events-agenda"])
    def patch(self, request, event_id, item_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = AgendaItemUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            item = update_agenda_item(event_id=event_id, item_id=item_id, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation_response(exc)
        agenda = get_event_agenda(event_id)
        return Response({"item": _item_payload(item), "agenda": _agenda_payload(event_id, agenda)})


class EventAgendaItemRemoveView(EventsBaseView, APIView):
    @extend_schema(request=AgendaItemRemoveSerializer, responses=AgendaSerializer, tags=["events-agenda"])
    def post(self, request, event_id, item_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = AgendaItemRemoveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            values = serializer.validated_data
            agenda = delete_agenda_item(
                event_id=event_id,
                item_id=item_id,
                actor=request.user,
                request=request,
                expected_revision=values["expected_revision"],
                expected_agenda_revision=values["expected_agenda_revision"],
                expected_agenda_publication_status=values["expected_agenda_publication_status"],
                expected_agenda_item_count=values["expected_agenda_item_count"],
            )
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(AgendaSerializer(_agenda_payload(event_id, get_event_agenda(event_id))).data)


class EventAgendaPublicationView(EventsBaseView, APIView):
    action = None

    def post(self, request, event_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = AgendaRevisionActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            agenda = (publish_agenda if self.action == "publish" else unpublish_agenda)(
                event_id=event_id, actor=request.user, request=request,
                expected_agenda_revision=serializer.validated_data["expected_agenda_revision"],
            )
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(AgendaSerializer(_agenda_payload(event_id, get_event_agenda(event_id))).data)


class EventAgendaPublishView(EventAgendaPublicationView):
    action = "publish"


class EventAgendaUnpublishView(EventAgendaPublicationView):
    action = "unpublish"


class EventReschedulePreviewView(EventsBaseView, APIView):
    @extend_schema(request=AgendaReschedulePreviewSerializer, responses=serializers.DictField(), tags=["events"])
    def post(self, request, event_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request) or not permitted(request.user, CapabilityDefinition.EVENTS_CANCEL, request):
            return Response({"detail": "You do not have the required capabilities."}, status=403)
        serializer = AgendaReschedulePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = get_object_or_404(Event, pk=event_id)
        try:
            payload = preview_coordinated_reschedule(event=event, **serializer.validated_data)
        except DjangoValidationError as exc:
            return _validation_response(exc)
        return Response(payload)


