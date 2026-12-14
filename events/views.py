import logging
import re

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.db.models import CharField, Q, Subquery
from django.db.models.functions import Cast
from drf_spectacular.utils import extend_schema, extend_schema_view, OpenApiResponse
from rest_framework import generics, permissions, serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser, JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils.http import content_disposition_header

from accounts.authentication import CRM_SESSION_AUTHENTICATION_CLASSES
from events.media_access import can_read_media, media_access_payload
from events.agenda_serializers import EventDeletionAgendaReviewSerializer
from events.models import Event, EventCategory, EventMedia, EventParticipation, EventPublicationSchedule, EventRegistrationConfig, EventSeries, EventTag, Venue
from people.models import Person
from people.querying import person_search_condition
from audit.models import AuditEvent
from events.serializers import (EventCategorySerializer, EventMediaAccessSerializer, EventMediaCreateSerializer, EventMediaRemovalSerializer, EventMediaSerializer, EventMediaUpdateSerializer,
    EventActivityEntrySerializer, EventPublicationScheduleRequestSerializer, EventRescheduleSerializer, EventCompletionSerializer, EventSeriesFutureUpdateSerializer, EventSeriesRecurrencePreviewSerializer, EventSeriesSerializer, EventSerializer, EventTagSerializer, EventTaxonomyMutationSerializer, VenueSerializer, LocationRefreshSerializer, LocationBulkRefreshSerializer, SeriesRecoverySerializer)
from events.services import (apply_series_future_update, create_event, create_event_series, create_event_taxonomy, create_media, delete_event,
    event_taxonomy_impact, recurrence_preview, recurrence_preview_from_configuration, remove_media, reschedule_event, schedule_publication, transition_event, update_event, update_event_series, update_event_taxonomy, update_media, location_snapshot_preview, location_snapshot_refresh, location_navigation_payload, bulk_location_snapshot_refresh, location_freshness, series_recovery_preview, series_recovery_apply)
from events.registration_services import reinstate_cancelled_event
from staff_access.models import CapabilityDefinition
from staff_access.permissions import HasCrmOperationalAccess
from sponsors.recognition_services import complete_event


logger = logging.getLogger(__name__)


class EventsBaseView:
    authentication_classes = CRM_SESSION_AUTHENTICATION_CLASSES
    permission_classes = [permissions.IsAuthenticated, HasCrmOperationalAccess]


def permitted(user, capability, request):
    from staff_access.permissions import user_has_capability
    return user_has_capability(user, capability, request=request)


def _taxonomy_capability(model):
    if model is EventCategory:
        return CapabilityDefinition.EVENTS_CATEGORY_MANAGE
    if model is EventTag:
        return CapabilityDefinition.EVENTS_TAG_MANAGE
    raise ValueError("Unsupported event taxonomy model.")


def _taxonomy_allowed(user, model, request):
    """Allow the new least-privilege capability and the legacy combined grant."""
    return any(
        permitted(user, capability, request)
        for capability in (_taxonomy_capability(model), CapabilityDefinition.EVENTS_TAXONOMY_MANAGE)
    )


def _taxonomy_denial(request, operation):
    try:
        from audit.services import record_audit_event

        record_audit_event(
            action=AuditEvent.Action.CATALOGUE_AUTHORIZATION_DENIED,
            actor_user=request.user if getattr(request.user, "is_authenticated", False) else None,
            entity_type="EventTaxonomyAuthorization",
            entity_id=None,
            metadata={"operation": operation, "outcome": "DENIED"},
        )
    except Exception:
        logger.exception("Failed to persist event taxonomy authorization denial audit event.")
    return Response({"detail": "You do not have the required capability."}, status=status.HTTP_403_FORBIDDEN)


def _positive_query_ids(params, *names):
    """Read repeated positive integer filters without silently widening scope."""
    named_values = []
    for name in names:
        named_values.extend((name, raw) for raw in params.getlist(name))
    result = []
    for name, raw in named_values:
        raw_value = str(raw).strip()
        if not raw_value:
            continue
        for value in raw_value.split(","):
            value = value.strip()
            if not value:
                raise serializers.ValidationError({name: "Use one or more positive integer IDs."})
            try:
                identifier = int(value)
            except (TypeError, ValueError):
                identifier = 0
            if identifier <= 0:
                raise serializers.ValidationError({name: "Use one or more positive integer IDs."})
            if identifier not in result:
                result.append(identifier)
    return result


def _apply_event_taxonomy_filters(queryset, params):
    """Apply OR-within-group and AND-between-group event taxonomy filters."""
    category_ids = _positive_query_ids(params, "category", "categories")
    tag_ids = _positive_query_ids(params, "tag", "tags")
    if category_ids:
        queryset = queryset.filter(category_id__in=category_ids)
    if tag_ids:
        queryset = queryset.filter(tags__id__in=tag_ids).distinct()
    return queryset


def _safe_taxonomy_activity_value(value):
    if isinstance(value, dict):
        return {
            key: _safe_taxonomy_activity_value(item)
            for key, item in value.items()
            if key != "impact_token"
        }
    if isinstance(value, list):
        return [_safe_taxonomy_activity_value(item) for item in value]
    return value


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


def _update_media_from_request(*, media, actor, values):
    try:
        return update_media(media=media, actor=actor, **values)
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
        queryset = _apply_event_taxonomy_filters(queryset, params)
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
        try:
            event = create_event(actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.get_serializer(event, context={"request": request}).data, status=201)


class EventDetailView(EventsBaseView, generics.RetrieveUpdateAPIView):
    queryset = Event.objects.all(); serializer_class = EventSerializer
    def retrieve(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().retrieve(request, *args, **kwargs)
    def update(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request): return Response({"detail": "You do not have the required capability."}, status=403)
        obj = self.get_object(); serializer = self.get_serializer(obj, data=request.data, partial=kwargs.pop("partial", False), context={"request": request}); serializer.is_valid(raise_exception=True)
        try:
            event = update_event(event=obj, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.get_serializer(event, context={"request": request}).data)


class EventLocationNavigationView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(location_navigation_payload(get_object_or_404(Event, pk=pk)))


class EventLocationFreshnessView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        try:
            result = location_freshness(record=get_object_or_404(Event, pk=pk), actor=request.user, request=request)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(result)


class EventLocationRefreshView(EventsBaseView, APIView):
    def post(self, request, pk, action):
        if action not in {"preview", "apply"}:
            return Response({"detail": "Unsupported refresh action."}, status=400)
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        record = get_object_or_404(Event, pk=pk)
        if action == "preview":
            result = location_snapshot_preview(record=record, actor=request.user, request=request)
            result.pop("_candidate_snapshot", None)
            return Response(result)
        serializer = LocationRefreshSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        if not serializer.validated_data.get("expected_candidate_revision"):
            return Response({"expected_candidate_revision": ["The preview source revision is required for apply."]}, status=400)
        return Response(EventSerializer(location_snapshot_refresh(record=record, actor=request.user, request=request, **serializer.validated_data), context={"request": request}).data)


class EventSeriesLocationNavigationView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(location_navigation_payload(get_object_or_404(EventSeries, pk=pk)))


class EventSeriesLocationFreshnessView(EventsBaseView, APIView):
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        try:
            result = location_freshness(record=get_object_or_404(EventSeries, pk=pk), actor=request.user, request=request)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(result)


class EventSeriesRecoveryView(EventsBaseView, APIView):
    def post(self, request, pk, action):
        if action not in {"preview", "apply"}:
            return Response({"detail": "Unsupported recovery action."}, status=400)
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        series = get_object_or_404(EventSeries, pk=pk)
        if action == "preview":
            serializer = SeriesRecoverySerializer(data=request.data); serializer.is_valid(raise_exception=True)
            values = serializer.validated_data
            return Response(series_recovery_preview(series=series, actor=request.user, request=request, limit=values.get("limit", 100)))
        serializer = SeriesRecoverySerializer(data=request.data); serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        if not values.get("expected_revision"):
            return Response({"expected_revision": ["A preview revision is required for recovery apply."]}, status=400)
        return Response({"created_event_ids": [event.pk for event in series_recovery_apply(series=series, actor=request.user, request=request, **values)]})


class EventSeriesLocationRefreshView(EventsBaseView, APIView):
    def post(self, request, pk, action):
        if action not in {"preview", "apply"}:
            return Response({"detail": "Unsupported refresh action."}, status=400)
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        record = get_object_or_404(EventSeries, pk=pk)
        if action == "preview":
            result = location_snapshot_preview(record=record, actor=request.user, request=request)
            result.pop("_candidate_snapshot", None)
            return Response(result)
        serializer = LocationRefreshSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        if not serializer.validated_data.get("expected_candidate_revision"):
            return Response({"expected_candidate_revision": ["The preview source revision is required for apply."]}, status=400)
        return Response(EventSeriesSerializer(location_snapshot_refresh(record=record, actor=request.user, request=request, **serializer.validated_data), context={"request": request}).data)


class LocationBulkRefreshView(EventsBaseView, APIView):
    def post(self, request, record_type):
        if record_type not in {"events", "event-series"}:
            return Response({"detail": "Unsupported record type."}, status=400)
        capability = CapabilityDefinition.EVENTS_EDIT if record_type == "events" else CapabilityDefinition.EVENTS_SERIES_MANAGE
        if not permitted(request.user, capability, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = LocationBulkRefreshSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        model = Event if record_type == "events" else EventSeries
        records = bulk_location_snapshot_refresh(model=model, actor=request.user, request=request, **serializer.validated_data)
        output = EventSerializer if model is Event else EventSeriesSerializer
        return Response(output(records, many=True, context={"request": request}).data)


_EVENT_ACTIVITY_FIELDS = frozenset({
    "name", "short_description", "format", "start_at", "end_at", "timezone",
    "location_name", "visibility", "status", "publication_status", "is_archived",
    "first_published_at", "publication_at", "category", "venue", "tags",
    "public_promotion_enabled", "promotional_summary", "promotional_cover_media",
})
_SERIES_ACTIVITY_FIELDS = frozenset({
    "title", "short_description", "format", "visibility", "timezone", "first_start_at",
    "default_duration_minutes", "generation_mode", "generation_until", "rolling_horizon_days",
    "is_active", "category", "venue", "tags",
})
_MEDIA_ACTIVITY_FIELDS = frozenset({
    "title", "caption", "access_mode", "display_order", "is_active", "alternative_text", "cover",
})
_ASSIGNMENT_ACTIVITY_FIELDS = frozenset({"primary_role", "removed_at"})
_AGENDA_ACTIVITY_FIELDS = frozenset({"start_at", "publication_status"})
_EVENT_ACTIVITY_CATEGORIES = frozenset({"EVENT_MANAGEMENT", "REGISTRATION_SETTINGS", "PARTICIPATION", "TICKET_OPERATIONS", "ADMINISTRATIVE_OVERRIDES"})
_PARTICIPATION_ACTIONS = frozenset({AuditEvent.Action.EVENT_REGISTRATION_CONFIRMED, AuditEvent.Action.EVENT_REGISTRATION_REJOINED, AuditEvent.Action.EVENT_REGISTRATION_CANCELLED, AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMATION_REQUESTED, AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMED, AuditEvent.Action.EVENT_REGISTRATION_EXPIRED})
_TICKET_ACTIONS = frozenset({AuditEvent.Action.EVENT_TICKET_INVALIDATED, AuditEvent.Action.EVENT_TICKET_REPLACED, AuditEvent.Action.EVENT_TICKET_RESENT})
_CONFIGURATION_FIELDS = frozenset({"registration_method", "eligibility_policy", "capacity", "registration_open_at", "registration_close_at", "cancellation_deadline", "is_paused"})
_ACTIVITY_TITLES = {
    AuditEvent.Action.EVENT_CREATED: "Event created", AuditEvent.Action.EVENT_UPDATED: "Event updated",
    AuditEvent.Action.EVENT_PUBLISHED: "Event published", AuditEvent.Action.EVENT_UNPUBLISHED: "Event unpublished",
    AuditEvent.Action.EVENT_CANCELLED: "Event cancelled", AuditEvent.Action.EVENT_POSTPONED: "Event postponed",
    AuditEvent.Action.EVENT_ARCHIVED: "Event archived", AuditEvent.Action.EVENT_RESTORED: "Event reinstated",
    AuditEvent.Action.EVENT_DELETED: "Event deleted", AuditEvent.Action.EVENT_PUBLICATION_SCHEDULED: "Publication scheduled",
    AuditEvent.Action.EVENT_PUBLICATION_CANCELLED: "Publication schedule cancelled",
    AuditEvent.Action.EVENT_REGISTRATION_CONFIRMED: "Registration confirmed", AuditEvent.Action.EVENT_REGISTRATION_REJOINED: "Registration rejoined",
    AuditEvent.Action.EVENT_REGISTRATION_CANCELLED: "Registration cancelled", AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMATION_REQUESTED: "Reconfirmation requested",
    AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMED: "Participation reconfirmed", AuditEvent.Action.EVENT_REGISTRATION_EXPIRED: "Registration expired",
    AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE: "Administrative override", AuditEvent.Action.EVENT_TICKET_INVALIDATED: "Ticket invalidated",
    AuditEvent.Action.EVENT_TICKET_REPLACED: "Ticket replaced", AuditEvent.Action.EVENT_TICKET_RESENT: "Ticket resent",
}


def _activity_text(value):
    if not isinstance(value, str):
        return value
    # Audit projections are text, never navigable links or credential-bearing URLs.
    return re.sub(r"(?:https?|s3)://\S+", "[link omitted]", value, flags=re.IGNORECASE)[:1000]


def _media_activity_summary(value):
    if not isinstance(value, dict):
        return None
    def text_field(name):
        raw = value.get(name)
        return _activity_text(raw[:255]) if isinstance(raw, str) else ""

    def choice_field(name, choices):
        raw = value.get(name)
        return raw if isinstance(raw, str) and raw in choices else ""

    filename = text_field("filename").replace("\\", "/").rsplit("/", 1)[-1]
    position = value.get("display_order")
    return {
        "title": text_field("title"),
        "filename": filename,
        "media_kind": choice_field("media_kind", EventMedia.Kind.values),
        "purpose": choice_field("purpose", EventMedia.Purpose.values),
        "source_type": choice_field("source_type", EventMedia.SourceType.values),
        "external_provider": choice_field("external_provider", {"YOUTUBE", "VIMEO"}),
        "access_mode": choice_field("access_mode", EventMedia.AccessMode.values),
        "display_order": position if isinstance(position, int) and not isinstance(position, bool) else None,
    }


def _activity_changes(changes, *, allowed_fields):
    if not isinstance(changes, dict):
        return {}
    projected = {}
    for field, value in changes.items():
        if field not in allowed_fields or not isinstance(value, dict):
            continue
        if field == "cover":
            pair = {}
            for side in ("from", "to"):
                summary = _media_activity_summary(value.get(side))
                if summary:
                    pair[side] = _activity_text(summary["title"] or summary["filename"])
            if pair:
                projected[field] = pair
            continue
        pair = {}
        for side in ("from", "to"):
            scalar = value.get(side)
            if isinstance(scalar, (str, int, float, bool)) or scalar is None:
                pair[side] = _activity_text(scalar)
        if value.get("updated") is True:
            pair["updated"] = True
        if pair:
            projected[field] = pair
    return projected


def _media_owner_ids(*, owner_field, owner_id):
    return Subquery(
        EventMedia.objects.filter(**{owner_field: owner_id})
        .annotate(audit_entity_id=Cast("pk", output_field=CharField()))
        .values("audit_entity_id")
    )


def _activity_category(item):
    if item.action in _TICKET_ACTIONS:
        return "TICKET_OPERATIONS"
    if item.action in _PARTICIPATION_ACTIONS:
        return "PARTICIPATION"
    if item.action == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE:
        return "ADMINISTRATIVE_OVERRIDES"
    if item.entity_type == "EventRegistrationConfig":
        return "REGISTRATION_SETTINGS"
    return "EVENT_MANAGEMENT"


def _safe_activity_values(values):
    if not isinstance(values, dict):
        return {}
    return {
        key: _activity_text(value)
        for key, value in values.items()
        if key in _CONFIGURATION_FIELDS and (isinstance(value, (str, int, float, bool)) or value is None)
    }


def _registration_override_title(metadata):
    restrictions = metadata.get("overridden_restrictions")
    if not isinstance(restrictions, list):
        restriction = metadata.get("overridden_restriction")
        restrictions = [restriction] if isinstance(restriction, str) else []
    restrictions = [value for value in restrictions if isinstance(value, str)]
    if len(restrictions) != 1:
        return None
    return {
        "registration_open_at": "Registration opening date overridden",
        "REGISTRATION_OPEN_AT": "Registration opening date overridden",
        "registration_close_at": "Registration closing date overridden",
        "REGISTRATION_CLOSE_AT": "Registration closing date overridden",
        "is_paused": "Registration pause overridden",
        "IS_PAUSED": "Registration pause overridden",
        "cancellation_deadline": "Cancellation deadline overridden",
        "CANCELLATION_DEADLINE": "Cancellation deadline overridden",
    }.get(restrictions[0])


def _activity_structured_fields(item, *, participant, can_view_override_reason):
    metadata = item.metadata if isinstance(item.metadata, dict) else {}
    category = _activity_category(item)
    previous_values = _safe_activity_values(metadata.get("previous_values"))
    resulting_values = _safe_activity_values(metadata.get("new_values"))
    if item.action == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE:
        previous_values.update({key: metadata[key] for key in ("previous_lifecycle", "previous_registration_status") if metadata.get(key) is not None})
        resulting_values.update({key: metadata[key] for key in ("new_lifecycle", "new_registration_status") if metadata.get(key) is not None})
    title = _ACTIVITY_TITLES.get(item.action, item.action.replace("_", " ").title())
    if item.action == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE:
        title = _registration_override_title(metadata) or title
    if item.entity_type == "EventRegistrationConfig" and metadata.get("operation", metadata.get("operation_type")) == "REGISTRATION_CONFIG_UPDATED":
        title = "Registration settings updated"
        category = "REGISTRATION_SETTINGS"
    override_justification = None
    if item.action == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE and can_view_override_reason:
        for key in ("justification", "override_justification", "reason"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                override_justification = value
                break
    return {
        "category": category,
        "operation_title": title,
        "participant": participant,
        "summary": title,
        "previous_values": previous_values or None,
        "resulting_values": resulting_values or None,
        "overridden_restriction": (
            metadata.get("overridden_restriction")
            if isinstance(metadata.get("overridden_restriction"), str)
            else (metadata.get("overridden_restrictions")[0] if isinstance(metadata.get("overridden_restrictions"), list) and len(metadata.get("overridden_restrictions")) == 1 else None)
        ),
        "effective_cancellation_deadline": metadata.get("effective_cancellation_deadline") if isinstance(metadata.get("effective_cancellation_deadline"), str) else None,
        "capacity_reservations_released": metadata.get("capacity_reservations_released") if isinstance(metadata.get("capacity_reservations_released"), int) else None,
        "ticket_public_id": metadata.get("ticket_public_id") if isinstance(metadata.get("ticket_public_id"), str) else None,
        "override_justification": override_justification,
    }


def _activity_response(*, owner_type, owner_id, request=None, include_participation=False, can_view_override_reason=False):
    owner_field = "event_id" if owner_type == "event" else "series_id"
    entity_type = "Event" if owner_type == "event" else "EventSeries"
    assignment_entity_type = "EventSpeaker" if owner_type == "event" else "EventSeriesSpeaker"
    assignment_metadata_key = "event_id" if owner_type == "event" else "series_id"
    scope = (
        Q(entity_type=entity_type, entity_id=str(owner_id))
        | Q(entity_type="EventMedia", entity_id__in=_media_owner_ids(owner_field=owner_field, owner_id=owner_id))
        | Q(entity_type=assignment_entity_type, **{f"metadata__{assignment_metadata_key}": owner_id})
        | Q(entity_type="EventAgenda", metadata__event_id=owner_id)
        | Q(entity_type="EventAgendaItem", metadata__event_id=owner_id)
    )
    if owner_type == "event" and include_participation:
        participation_ids = EventParticipation.objects.filter(event_id=owner_id).annotate(audit_entity_id=Cast("pk", output_field=CharField())).values("audit_entity_id")
        config_ids = EventRegistrationConfig.objects.filter(event_id=owner_id).annotate(audit_entity_id=Cast("pk", output_field=CharField())).values("audit_entity_id")
        scope |= Q(entity_type="EventParticipation", entity_id__in=Subquery(participation_ids))
        scope |= Q(entity_type="EventRegistrationConfig", entity_id__in=Subquery(config_ids))
    query = AuditEvent.objects.filter(audit_domain=AuditEvent.Domain.OPERATIONAL).filter(scope)
    if request is not None and owner_type == "event":
        category = request.query_params.get("category")
        category_queries = {
            "EVENT_MANAGEMENT": Q(entity_type__in={"Event", "EventMedia", "EventSpeaker", "EventAgenda", "EventAgendaItem"}),
            "REGISTRATION_SETTINGS": Q(entity_type="EventRegistrationConfig", action=AuditEvent.Action.EVENT_UPDATED),
            "PARTICIPATION": Q(entity_type="EventParticipation", action__in=_PARTICIPATION_ACTIONS),
            "TICKET_OPERATIONS": Q(entity_type="EventParticipation", action__in=_TICKET_ACTIONS),
            "ADMINISTRATIVE_OVERRIDES": Q(action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE),
        }
        if category in _EVENT_ACTIVITY_CATEGORIES:
            query = query.filter(category_queries[category])
        search = request.query_params.get("q", "").strip()
        if search:
            matching_person_ids = Person.objects.filter(
                person_search_condition(
                    search,
                    allow_contact_search=permitted(request.user, CapabilityDefinition.PERSON_CONTACT_READ, request),
                )
            ).values("pk")
            participant_search = EventParticipation.objects.filter(
                event_id=owner_id, person_id__in=Subquery(matching_person_ids)
            ).annotate(audit_entity_id=Cast("pk", output_field=CharField())).values("audit_entity_id")
            query = query.filter(Q(action__icontains=search) | Q(actor_user__person__first_name__icontains=search) | Q(actor_user__person__last_name__icontains=search) | Q(entity_id__in=Subquery(participant_search)))
    query = query.select_related("actor_user").order_by("-occurred_at", "-id")
    paginator = None
    if request is not None and request.query_params:
        paginator = PageNumberPagination()
        paginator.page_size = 25
        paginator.page_size_query_param = "page_size"
        paginator.max_page_size = 100
        records = list(paginator.paginate_queryset(query, request))
    else:
        records = list(query[:100])
    participation_map = {}
    if owner_type == "event" and include_participation:
        participation_map = {str(row.pk): {"id": row.person_id, "name": str(row.person)} for row in EventParticipation.objects.filter(event_id=owner_id).select_related("person")}
    result = []
    for item in records:
        is_media = item.entity_type == "EventMedia"
        is_assignment = item.entity_type in {"EventSpeaker", "EventSeriesSpeaker"}
        is_agenda = item.entity_type in {"EventAgenda", "EventAgendaItem"}
        metadata = item.metadata if isinstance(item.metadata, dict) else {}
        snapshot = _media_activity_summary(metadata.get("media")) if is_media else None
        previous = _media_activity_summary(metadata.get("previous_media")) if is_media else None
        operation = metadata.get("operation", "") if (is_media or is_assignment or is_agenda or owner_type == "series") else ""
        if operation == "created":
            operation = "added" if is_media else "series_created"
        elif operation == "updated":
            operation = "details_updated" if is_media else "series_updated"
        row = {
            "id": item.id,
            "action": item.action,
            "entity_type": item.entity_type,
            "occurred_at": item.occurred_at,
            "actor_name": item.actor_user.get_full_name() or item.actor_user.email if item.actor_user else "System",
            "changes": _activity_changes(item.changes, allowed_fields=_MEDIA_ACTIVITY_FIELDS if is_media else (_ASSIGNMENT_ACTIVITY_FIELDS if is_assignment else (_AGENDA_ACTIVITY_FIELDS if is_agenda else (_EVENT_ACTIVITY_FIELDS if owner_type == "event" else _SERIES_ACTIVITY_FIELDS)))),
            "operation": operation or None,
            "media": snapshot,
            "previous_media": previous,
            "reason": metadata.get("reason") if (
                (item.entity_type == "Event" or item.action in _TICKET_ACTIONS)
                and isinstance(metadata.get("reason"), str)
            ) else None,
        }
        if owner_type == "event":
            row.update(_activity_structured_fields(item, participant=participation_map.get(str(item.entity_id)) if item.entity_type == "EventParticipation" else None, can_view_override_reason=can_view_override_reason))
        result.append(row)
    return (result, paginator) if paginator is not None else result


class ActivityDenialLoggingMixin:
    activity_owner_label = "parent"

    def permission_denied(self, request, message=None, code=None):
        user = request.user if getattr(request.user, "is_authenticated", False) else None
        logger.warning(
            "Events activity access denied: owner_type=%s owner_id=%s actor_id=%s",
            self.activity_owner_label,
            self.kwargs.get("pk"),
            getattr(user, "pk", None),
        )
        return super().permission_denied(request, message=message, code=code)


class EventActivityView(EventsBaseView, ActivityDenialLoggingMixin, APIView):
    activity_owner_label = "event"

    @extend_schema(responses={200: EventActivityEntrySerializer(many=True)}, tags=["events"])
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            self.permission_denied(request, message="You do not have the required capability.")
        can_read_participation = permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request)
        data = _activity_response(
            owner_type="event",
            owner_id=pk,
            request=request,
            include_participation=can_read_participation,
            can_view_override_reason=permitted(request.user, CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE, request),
        )
        if request.query_params:
            rows, paginator = data
            return paginator.get_paginated_response(EventActivityEntrySerializer(rows, many=True).data)
        return Response(EventActivityEntrySerializer(data, many=True).data)


class EventSeriesActivityView(EventsBaseView, ActivityDenialLoggingMixin, APIView):
    activity_owner_label = "series"

    @extend_schema(responses={200: EventActivityEntrySerializer(many=True)}, tags=["events"])
    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            self.permission_denied(request, message="You do not have the required capability.")
        return Response(_activity_response(owner_type="series", owner_id=pk))


@extend_schema_view(post=extend_schema(operation_id="events_transition"))
class EventTransitionView(EventsBaseView, APIView):
    def post(self, request, pk, transition):
        caps = {"publish": CapabilityDefinition.EVENTS_PUBLISH, "unpublish": CapabilityDefinition.EVENTS_PUBLISH, "cancel": CapabilityDefinition.EVENTS_CANCEL, "postpone": CapabilityDefinition.EVENTS_CANCEL, "reinstate": CapabilityDefinition.EVENTS_CANCEL, "archive": CapabilityDefinition.EVENTS_ARCHIVE, "restore": CapabilityDefinition.EVENTS_RESTORE}
        if transition not in caps or not permitted(request.user, caps[transition], request): return Response({"detail": "You do not have the required capability."}, status=403)
        try:
            if transition == "reinstate":
                event = reinstate_cancelled_event(event_id=pk, actor=request.user, request=request, reason=request.data.get("reason", ""))
            else:
                event = transition_event(event=get_object_or_404(Event, pk=pk), actor=request.user, transition=transition, reason=request.data.get("reason", ""))
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(EventSerializer(event, context={"request": request}).data)


class EventRescheduleView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request) or not permitted(request.user, CapabilityDefinition.EVENTS_CANCEL, request):
            return Response({"detail": "You do not have the required capabilities."}, status=403)
        serializer = EventRescheduleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            event = reschedule_event(event=get_object_or_404(Event, pk=pk), actor=request.user, request=request, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            if isinstance(detail, dict) and any(key in detail for key in ("expected_agenda_revision", "conflict", "agenda_items")):
                return Response(detail, status=status.HTTP_409_CONFLICT)
            raise serializers.ValidationError(detail) from exc
        return Response(EventSerializer(event, context={"request": request}).data)


class EventCompletionView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_EDIT, request):
            try:
                from audit.services import record_audit_event
                record_audit_event(
                    action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
                    actor_user=request.user if getattr(request.user, "is_authenticated", False) else None,
                    entity_type="EventAuthorization",
                    entity_id=str(pk),
                    metadata={"operation": "EVENT_COMPLETE", "outcome": "DENIED", "reason_code": "EVENTS_EDIT_REQUIRED"},
                    request_id=getattr(request, "request_id", None),
                )
            except Exception:
                logger.exception("Unable to persist Event completion denial audit event.")
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventCompletionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            event = complete_event(event=get_object_or_404(Event, pk=pk), actor=request.user, request=request, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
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


class EventSeriesPrecreationRecurrencePreviewView(EventsBaseView, APIView):
    def post(self, request):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventSeriesRecurrencePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        configuration = serializer.validated_data
        try:
            result = recurrence_preview_from_configuration(
                timezone_name=configuration["timezone"],
                first_start_at=configuration["first_start_at"],
                default_duration_minutes=configuration["default_duration_minutes"],
                frequency=configuration["frequency"],
                interval=configuration["interval"],
                generation_mode=configuration["generation_mode"],
                generation_until=configuration.get("generation_until"),
                rolling_horizon_days=configuration["rolling_horizon_days"],
                limit=100,
            )
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        occurrences = result["occurrences"]
        return Response({
            "occurrences": occurrences,
            "total_count": result["total_count"],
            "returned_count": len(occurrences),
            "truncated": result["total_count"] > len(occurrences),
            "timezone": serializer.validated_data["timezone"],
            "duration_minutes": serializer.validated_data["default_duration_minutes"],
            "generated_events_unpublished": True,
        })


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
        event = get_object_or_404(Event, pk=pk)
        serializer = EventDeletionAgendaReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if hasattr(event, "agenda"):
            required = ("expected_agenda_revision", "expected_agenda_publication_status", "expected_agenda_item_count")
            if any(field not in serializer.validated_data for field in required):
                raise serializers.ValidationError({"agenda": "Review the current agenda state before deleting this Event."})
        try:
            evidence = delete_event(event=event, actor=request.user, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            if isinstance(detail, dict) and "agenda" in detail:
                return Response(detail, status=status.HTTP_409_CONFLICT)
            raise serializers.ValidationError(detail) from exc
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
        try:
            media = _update_media_from_request(media=media, actor=request.user, values=serializer.validated_data)
        except serializers.ValidationError as exc:
            if isinstance(exc.detail, dict) and "expected_revision" in exc.detail:
                return Response(exc.detail, status=status.HTTP_409_CONFLICT)
            raise
        return Response(EventMediaSerializer(media).data)
    def delete(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event media delete denied: status=403 event_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventMediaRemovalSerializer(data=request.data or {}, partial=False)
        serializer.is_valid(raise_exception=True)
        try:
            remove_media(media=get_object_or_404(EventMedia, pk=media_id, event_id=pk), actor=request.user, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            if isinstance(detail, dict) and "expected_revision" in detail:
                return Response(detail, status=status.HTTP_409_CONFLICT)
            raise serializers.ValidationError(detail) from exc
        return Response(status=204)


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
        try:
            media = _update_media_from_request(media=media, actor=request.user, values=serializer.validated_data)
        except serializers.ValidationError as exc:
            if isinstance(exc.detail, dict) and "expected_revision" in exc.detail:
                return Response(exc.detail, status=status.HTTP_409_CONFLICT)
            raise
        return Response(EventMediaSerializer(media).data)

    def delete(self, request, pk, media_id):
        if not permitted(request.user, CapabilityDefinition.EVENTS_MEDIA_MANAGE, request):
            logger.warning("Event Series media delete denied: status=403 series_id=%s media_id=%s actor_id=%s", pk, media_id, request.user.pk)
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = EventMediaRemovalSerializer(data=request.data or {}, partial=False)
        serializer.is_valid(raise_exception=True)
        try:
            remove_media(media=get_object_or_404(EventMedia, pk=media_id, series_id=pk), actor=request.user, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            if isinstance(detail, dict) and "expected_revision" in detail:
                return Response(detail, status=status.HTTP_409_CONFLICT)
            raise serializers.ValidationError(detail) from exc
        return Response(status=204)


class EventSeriesMediaPreviewView(EventMediaPreviewView):
    media_owner_field = "series_id"
    media_operation = "EVENT_SERIES_MEDIA_PREVIEW"


class EventSeriesListCreateView(EventsBaseView, generics.ListCreateAPIView):
    queryset = EventSeries.objects.all(); serializer_class = EventSeriesSerializer
    class Pagination(PageNumberPagination):
        page_size = 25
        page_size_query_param = "page_size"
        max_page_size = 100

    pagination_class = Pagination

    def list(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().list(request, *args, **kwargs)
    def get_queryset(self):
        queryset = super().get_queryset() if permitted(self.request.user, CapabilityDefinition.EVENTS_READ, self.request) else self.queryset.none()
        return _apply_event_taxonomy_filters(queryset, self.request.query_params)
    def perform_create(self, serializer):
        if not permitted(self.request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, self.request): self.permission_denied(self.request)
        self._created_series = create_event_series(actor=self.request.user, request=self.request, **serializer.validated_data)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, context={"request": request}); serializer.is_valid(raise_exception=True)
        try:
            self.perform_create(serializer)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.get_serializer(self._created_series, context={"request": request}).data, status=201)


class EventSeriesDetailView(EventsBaseView, generics.RetrieveUpdateAPIView):
    queryset = EventSeries.objects.all(); serializer_class = EventSeriesSerializer
    def retrieve(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request): return Response({"detail": "You do not have the required capability."}, status=403)
        return super().retrieve(request, *args, **kwargs)
    def update(self, request, *args, **kwargs):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=kwargs.pop("partial", False), context={"request": request}); serializer.is_valid(raise_exception=True)
        try:
            series = update_event_series(series=serializer.instance, actor=request.user, request=request, **serializer.validated_data)
        except DjangoPermissionDenied as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.get_serializer(series, context={"request": request}).data)


class EventSeriesFutureUpdateView(EventsBaseView, APIView):
    def post(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_SERIES_MANAGE, request): return Response({"detail": "You do not have the required capability."}, status=403)
        changes = request.data.get("changes", {})
        if any(field in changes for field in ("online_join_url", "online_access_instructions", "online_platform")) and not permitted(request.user, CapabilityDefinition.EVENTS_ONLINE_ACCESS_READ, request):
            return Response({"detail": "Online joining information requires the Events online-access capability."}, status=403)
        serializer = EventSeriesFutureUpdateSerializer(data=request.data); serializer.is_valid(raise_exception=True)
        result = apply_series_future_update(series=get_object_or_404(EventSeries, pk=pk), actor=request.user, **serializer.validated_data)
        return Response({"updated_count": result["updated_count"], "updated_event_ids": result["updated_event_ids"]})


@extend_schema_view(
    get=extend_schema(operation_id="event_categories_list"),
    post=extend_schema(operation_id="event_categories_create"),
)
class EventTaxonomyView(EventsBaseView, APIView):
    model = EventCategory; serializer_class = EventCategorySerializer; capability = CapabilityDefinition.EVENTS_TAXONOMY_MANAGE

    def _management_allowed(self, request):
        if self.model in (EventCategory, EventTag):
            return _taxonomy_allowed(request.user, self.model, request)
        return permitted(request.user, self.capability, request)

    def get(self, request):
        has_read = permitted(request.user, CapabilityDefinition.EVENTS_READ, request)
        has_management = self._management_allowed(request)
        if not has_read and not has_management:
            if self.model in (EventCategory, EventTag):
                return _taxonomy_denial(request, "taxonomy_list")
            return Response({"detail": "You do not have the required capability."}, status=403)
        params = request.query_params
        state = params.get("is_active", params.get("active"))
        if state is None:
            queryset = self.model.objects.filter(is_active=True)
        else:
            normalized_state = state.strip().lower()
            if normalized_state in {"true", "1", "yes", "active"}:
                queryset = self.model.objects.filter(is_active=True)
            elif normalized_state in {"false", "0", "no", "inactive"}:
                if not has_management:
                    return _taxonomy_denial(request, "taxonomy_list_inactive")
                queryset = self.model.objects.filter(is_active=False)
            elif normalized_state in {"all", "any"}:
                if not has_management:
                    return _taxonomy_denial(request, "taxonomy_list_all")
                queryset = self.model.objects.all()
            else:
                raise serializers.ValidationError({"is_active": "Use true, false, or all."})

        search = params.get("search", params.get("q", "")).strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search)
                | Q(slug__icontains=search)
                | Q(description__icontains=search)
            )
        ordering = params.get("ordering", "name")
        allowed_ordering = {
            "name", "-name", "slug", "-slug", "description", "-description",
            "is_active", "-is_active", "created_at", "-created_at", "updated_at", "-updated_at",
        }
        queryset = queryset.order_by(ordering if ordering in allowed_ordering else "name", "id")
        if "page" in params or "page_size" in params:
            paginator = PageNumberPagination()
            paginator.page_size = 25
            paginator.page_size_query_param = "page_size"
            paginator.max_page_size = 100
            page = paginator.paginate_queryset(queryset, request, view=self)
            return paginator.get_paginated_response(self.serializer_class(page, many=True).data)
        return Response(self.serializer_class(queryset, many=True).data)
    def post(self, request):
        if not self._management_allowed(request):
            if self.model in (EventCategory, EventTag):
                return _taxonomy_denial(request, "taxonomy_create")
            return Response({"detail": "You do not have the required capability."}, status=403)
        serializer = self.serializer_class(data=request.data); serializer.is_valid(raise_exception=True)
        try:
            instance = create_event_taxonomy(model=self.model, actor=request.user, **serializer.validated_data)
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.serializer_class(instance).data, status=201)


@extend_schema_view(
    get=extend_schema(operation_id="event_tags_list"),
    post=extend_schema(operation_id="event_tags_create"),
)
class EventTagView(EventTaxonomyView):
    model = EventTag; serializer_class = EventTagSerializer


@extend_schema_view(
    get=extend_schema(operation_id="event_categories_retrieve"),
    patch=extend_schema(operation_id="event_categories_update"),
)
class EventTaxonomyDetailView(EventsBaseView, APIView):
    model = EventCategory
    serializer_class = EventCategorySerializer

    def _get(self, request, pk):
        queryset = self.model.objects.all()
        if not _taxonomy_allowed(request.user, self.model, request):
            queryset = queryset.filter(is_active=True)
        return get_object_or_404(queryset, pk=pk)

    def get(self, request, pk):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request) and not _taxonomy_allowed(request.user, self.model, request):
            return _taxonomy_denial(request, "taxonomy_detail")
        return Response(self.serializer_class(self._get(request, pk)).data)

    def patch(self, request, pk):
        if not _taxonomy_allowed(request.user, self.model, request):
            return _taxonomy_denial(request, "taxonomy_update")
        instance = self._get(request, pk)
        payload = dict(request.data)
        command_fields = {"reason", "confirm", "expected_updated_at", "impact_token"}
        metadata = {key: payload.pop(key) for key in list(payload) if key in command_fields}
        serializer = self.serializer_class(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            result = update_event_taxonomy(
                instance=instance,
                actor=request.user,
                request=request,
                **metadata,
                **serializer.validated_data,
            )
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.serializer_class(result).data)


@extend_schema_view(
    get=extend_schema(operation_id="event_tags_retrieve"),
    patch=extend_schema(operation_id="event_tags_update"),
)
class EventTagDetailView(EventTaxonomyDetailView):
    model = EventTag
    serializer_class = EventTagSerializer


class EventTaxonomyLifecycleView(EventsBaseView, APIView):
    model = EventCategory
    serializer_class = EventCategorySerializer

    def post(self, request, pk):
        if not _taxonomy_allowed(request.user, self.model, request):
            return _taxonomy_denial(request, "taxonomy_lifecycle")
        command = EventTaxonomyMutationSerializer(data=request.data)
        command.is_valid(raise_exception=True)
        action = command.validated_data.pop("action", None)
        if action not in {"deactivate", "reactivate"}:
            raise serializers.ValidationError({"action": "Use deactivate or reactivate."})
        instance = get_object_or_404(self.model, pk=pk)
        try:
            result = update_event_taxonomy(
                instance=instance,
                actor=request.user,
                request=request,
                is_active=action == "reactivate",
                **command.validated_data,
            )
        except DjangoValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc
        return Response(self.serializer_class(result).data)


class EventTagLifecycleView(EventTaxonomyLifecycleView):
    model = EventTag
    serializer_class = EventTagSerializer


class EventTaxonomyImpactView(EventsBaseView, APIView):
    model = EventCategory

    def get(self, request, pk):
        if not _taxonomy_allowed(request.user, self.model, request):
            return _taxonomy_denial(request, "taxonomy_impact")
        instance = get_object_or_404(self.model, pk=pk)
        return Response({
            "taxonomy_type": self.model.__name__,
            "id": instance.pk,
            "updated_at": instance.updated_at,
            "impact": event_taxonomy_impact(instance),
        })


class EventTagImpactView(EventTaxonomyImpactView):
    model = EventTag


class EventTaxonomyActivityView(EventsBaseView, APIView):
    model = EventCategory

    def get(self, request, pk):
        if not _taxonomy_allowed(request.user, self.model, request):
            return _taxonomy_denial(request, "taxonomy_activity")
        get_object_or_404(self.model, pk=pk)
        rows = AuditEvent.objects.filter(
            entity_type=self.model.__name__,
            entity_id=str(pk),
            action__startswith="CATALOGUE_",
        ).order_by("-occurred_at", "-id")[:100]
        return Response([{
            "id": row.id,
            "action": row.action,
            "occurred_at": row.occurred_at,
            "actor_id": row.actor_user_id,
            "provenance_source": row.provenance_source,
            "changes": {str(key): {"changed": True} for key in (row.changes or {})},
            "metadata": _safe_taxonomy_activity_value({
                key: row.metadata[key]
                for key in ("operation", "outcome", "reason_provided", "impact")
                if key in (row.metadata or {})
            }),
        } for row in rows])


class EventTagActivityView(EventTaxonomyActivityView):
    model = EventTag


class VenueView(EventTaxonomyView):
    model = Venue; serializer_class = VenueSerializer; capability = CapabilityDefinition.EVENTS_VENUE_MANAGE

    def get(self, request):
        if not permitted(request.user, CapabilityDefinition.EVENTS_READ, request):
            return Response({"detail": "You do not have the required capability."}, status=403)
        return Response(self.serializer_class(self.model.objects.filter(is_active=True), many=True).data)
