from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.http import Http404
from django.urls import reverse
from rest_framework import status
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.pagination import PageNumberPagination
from django.db.models import F, Q
from django.utils import timezone
from zoneinfo import ZoneInfo

from sponsors.recognition_serializers import (ContextualRecognitionSerializer,
    HistoricalRecognitionCorrectionSerializer, HistoricalRecognitionSerializer,
    RecognitionRelationshipSerializer, RetrospectiveRecognitionSerializer)
from sponsors.recognition_services import (resolve_event_recognition,
    retrospectively_authorize_recognition, set_inheritance_exclusion,
    set_recognition_suppression, update_historical_recognition)
from sponsors.views import SponsorBaseView
from sponsors.models import (ArrangementScope, ArrangementStatus,
    EventRecognitionSuppression, EventSponsorshipExclusion,
    HistoricalEventSponsorRecognition, SponsorshipArrangement)
from events.models import Event, EventSeries
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability
from sponsors.services import can_archive, can_manage, classification


def _event_read_allowed(request):
    return user_has_capability(request.user, CapabilityDefinition.EVENTS_READ, request=request)


def _contextual_rows_for_series(series):
    arrangements = SponsorshipArrangement.objects.select_related("sponsor", "event_series").filter(
        status__in=(ArrangementStatus.DRAFT, ArrangementStatus.CONFIRMED),
    ).filter(Q(scope=ArrangementScope.EVENT_SERIES, event_series_id=series.pk)) \
        .exclude(sponsor__is_archived=True).order_by("sponsor_id", "id")
    rows = {}
    for arrangement in arrangements:
        row = rows.setdefault(arrangement.sponsor_id, {"sponsor": arrangement.sponsor, "arrangements": [], "suppressed": False})
        row["arrangements"].append(arrangement)
    return list(rows.values())


def _contextual_rows_for_event(event):
    local_date = timezone.localtime(event.start_at, timezone=ZoneInfo(event.timezone)).date()
    arrangements = SponsorshipArrangement.objects.select_related("sponsor", "event_series").filter(
        status__in=(ArrangementStatus.DRAFT, ArrangementStatus.CONFIRMED),
    ).filter(
        Q(scope=ArrangementScope.EVENT, event_id=event.pk)
        | Q(scope=ArrangementScope.EVENT_SERIES, event_series_id=event.series_id)
    ).filter(
        Q(status=ArrangementStatus.DRAFT)
        | (
            Q(status=ArrangementStatus.CONFIRMED, start_date__lte=local_date)
            & (Q(end_date__isnull=True) | Q(end_date__gte=local_date))
        )
    ).exclude(sponsor__is_archived=True).order_by("sponsor_id", "id")
    exclusion_records = dict(EventSponsorshipExclusion.objects.filter(event=event).values_list("arrangement_id", "revision"))
    suppression_records = dict(EventRecognitionSuppression.objects.filter(event=event).values_list("arrangement_id", "revision"))
    exclusions = set(EventSponsorshipExclusion.objects.filter(event=event, is_active=True).values_list("arrangement_id", flat=True))
    suppressions = set(EventRecognitionSuppression.objects.filter(event=event, is_active=True).values_list("arrangement_id", flat=True))
    rows = {}
    for arrangement in arrangements:
        row = rows.setdefault(arrangement.sponsor_id, {"sponsor": arrangement.sponsor, "arrangements": [], "suppressed": False})
        row["arrangements"].append({
            "item": arrangement,
            "excluded": arrangement.pk in exclusions,
            "exclusion_revision": exclusion_records.get(arrangement.pk),
            "suppressed": arrangement.pk in suppressions,
            "suppression_revision": suppression_records.get(arrangement.pk),
        })
        row["suppressed"] = row["suppressed"] or arrangement.pk in suppressions
    return list(rows.values())


def _contextual_data(rows):
    result = []
    for row in rows:
        arrangements = []
        for value in row["arrangements"]:
            item = value.get("item", value) if isinstance(value, dict) else value
            arrangements.append({
                "id": item.pk, "scope": item.scope, "revision": item.revision,
                "status": item.status,
                "publication_authorized": bool(item.publication_authorized),
                "provenance": "DIRECT" if item.scope == ArrangementScope.EVENT else "INHERITED",
                "excluded": bool(value.get("excluded", False)) if isinstance(value, dict) else False,
                "suppressed": bool(value.get("suppressed", False)) if isinstance(value, dict) else False,
                "exclusion_revision": value.get("exclusion_revision") if isinstance(value, dict) else None,
                "suppression_revision": value.get("suppression_revision") if isinstance(value, dict) else None,
            })
        result.append({"sponsor": row["sponsor"], "sponsor_id": row["sponsor"].pk,
                       "arrangements": arrangements,
                       "recognition_authorized": any(
                           item["status"] == ArrangementStatus.CONFIRMED
                           and item["publication_authorized"]
                           and not item["excluded"] and not item["suppressed"]
                           for item in arrangements
                       ),
                       "suppressed": bool(row.get("suppressed"))})
    return result


class ContextualEventRecognitionView(SponsorBaseView):
    def get(self, request, event_id):
        if not _event_read_allowed(request):
            return self.deny(operation="API_GET_EVENT_SPONSORSHIPS", reason_code="EVENTS_READ_REQUIRED")
        try:
            event = Event.objects.select_related("series").get(pk=event_id)
        except Event.DoesNotExist:
            raise Http404
        data = _contextual_data(_contextual_rows_for_event(event))
        return Response(ContextualRecognitionSerializer(data, many=True, context={"request": request, "private_projection": can_manage(request.user), "classification_getter": classification}).data)


class ContextualEventSeriesRecognitionView(SponsorBaseView):
    def get(self, request, event_series_id):
        if not _event_read_allowed(request):
            return self.deny(operation="API_GET_EVENT_SERIES_SPONSORSHIPS", reason_code="EVENTS_READ_REQUIRED")
        try:
            series = EventSeries.objects.get(pk=event_series_id)
        except EventSeries.DoesNotExist:
            raise Http404
        data = _contextual_data(_contextual_rows_for_series(series))
        return Response(ContextualRecognitionSerializer(data, many=True, context={"request": request, "private_projection": can_manage(request.user), "classification_getter": classification}).data)


def _historical_data(record, request):
    branding_preview_url = None
    branding_key = record.historical_branding_storage_object_key
    if branding_key.startswith("sponsor-branding:") and _event_read_allowed(request):
        branding_preview_url = request.build_absolute_uri(
            reverse("historical-sponsor-recognition-branding-preview", kwargs={"recognition_id": record.pk})
        )
    return {
        "id": record.pk, "event_id": record.event_id, "event_name": record.event.name,
        "event_end_at": record.snapshot.source_event_end_at,
        "event_timezone": record.event.timezone or "",
        "completion_recorded_at": record.event.completed_at,
        "sponsor_id": record.sponsor_id, "historical_display_name": record.historical_display_name,
        "historical_branding_available": bool(branding_key),
        "historical_branding_preview_url": branding_preview_url,
        "recognition_order": record.recognition_order,
        "public_recognition_authorized": record.public_recognition_authorized,
        "recognition_withdrawn": record.recognition_withdrawn,
        "effective_at": record.effective_at, "recorded_at": record.recorded_at,
        "revision": record.revision, "corrected_at": record.corrected_at,
        "source_arrangements": [{"id": source.arrangement_id, "provenance": source.provenance,
                                 "source_revision": source.source_revision}
                                for source in record.source_arrangements.all()],
        "available_actions": ((["withdraw"] if can_manage(request.user) and not record.recognition_withdrawn else [])
                              + (["retrospective"] if can_manage(request.user) and (not record.public_recognition_authorized or record.recognition_withdrawn) else [])
                              + (["correct"] if can_archive(request.user) and (record.public_recognition_authorized or record.recognition_withdrawn) else [])),
    }


@extend_schema_view(get=extend_schema(operation_id="historical_sponsor_recognitions_list"))
class HistoricalRecognitionListView(SponsorBaseView):
    def get(self, request):
        if not _event_read_allowed(request):
            return self.deny(operation="API_GET_HISTORICAL_SPONSOR_RECOGNITIONS", reason_code="EVENTS_READ_REQUIRED")
        queryset = HistoricalEventSponsorRecognition.objects.select_related("event", "snapshot").prefetch_related("source_arrangements").order_by(
            F("snapshot__source_event_end_at").desc(nulls_last=True), "event_id", "recognition_order", "id"
        )
        if request.query_params.get("event_id"):
            queryset = queryset.filter(event_id=request.query_params["event_id"])
        if request.query_params.get("sponsor_id"):
            queryset = queryset.filter(sponsor_id=request.query_params["sponsor_id"])
        paginator = PageNumberPagination()
        paginator.page_size = 25
        paginator.page_size_query_param = "page_size"
        paginator.max_page_size = 100
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(HistoricalRecognitionSerializer([_historical_data(item, request) for item in page], many=True).data)


@extend_schema_view(get=extend_schema(operation_id="historical_sponsor_recognitions_retrieve"))
class HistoricalRecognitionDetailView(SponsorBaseView):
    def get(self, request, recognition_id):
        if not _event_read_allowed(request):
            return self.deny(operation="API_GET_HISTORICAL_SPONSOR_RECOGNITION", reason_code="EVENTS_READ_REQUIRED")
        try:
            record = HistoricalEventSponsorRecognition.objects.select_related("event", "snapshot").prefetch_related("source_arrangements").get(pk=recognition_id)
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        return Response(HistoricalRecognitionSerializer(_historical_data(record, request)).data)


class RecognitionMutationView(SponsorBaseView):
    mode = "exclusion"
    active = True

    def post(self, request, event_id, arrangement_id):
        if not _event_read_allowed(request):
            return self.deny(operation=f"API_{self.mode.upper()}", reason_code="EVENTS_READ_REQUIRED")
        if not can_manage(request.user):
            return self.deny(operation=f"API_{self.mode.upper()}", reason_code="SPONSOR_MANAGEMENT_REQUIRED")
        serializer = RecognitionRelationshipSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        service = set_inheritance_exclusion if self.mode == "exclusion" else set_recognition_suppression
        try:
            record = service(event_id=event_id, arrangement_id=arrangement_id, actor=request.user,
                             active=self.active, request=request, **values)
        except (EventSponsorshipExclusion.DoesNotExist, EventRecognitionSuppression.DoesNotExist):
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation=f"API_{self.mode.upper()}")
        return Response({"id": record.pk, "revision": record.revision, "is_active": record.is_active})


class RestoreInheritanceExclusionView(RecognitionMutationView):
    mode = "exclusion"
    active = False


class RecognitionSuppressionMutationView(RecognitionMutationView):
    mode = "suppression"


class RestoreRecognitionSuppressionView(RecognitionMutationView):
    mode = "suppression"
    active = False


class HistoricalRecognitionCorrectionView(SponsorBaseView):
    def post(self, request, recognition_id):
        if not can_archive(request.user):
            return self.deny(operation="API_HISTORICAL_RECOGNITION_CORRECTION", reason_code="CRM_ADMIN_REQUIRED")
        serializer = HistoricalRecognitionCorrectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            record = update_historical_recognition(recognition_id=recognition_id, actor=request.user, request=request, **serializer.validated_data)
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation="API_HISTORICAL_RECOGNITION_CORRECTION", reason_code="CRM_ADMIN_REQUIRED")
        return Response({"id": record.pk, "revision": record.revision, "public_recognition_authorized": record.public_recognition_authorized, "recognition_withdrawn": record.recognition_withdrawn})


class RetrospectiveRecognitionView(SponsorBaseView):
    authorize = True

    def post(self, request, recognition_id):
        if not can_manage(request.user):
            return self.deny(operation="API_HISTORICAL_RECOGNITION_RETROSPECTIVE", reason_code="SPONSOR_MANAGEMENT_REQUIRED")
        serializer = RetrospectiveRecognitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            record = retrospectively_authorize_recognition(
                recognition_id=recognition_id, actor=request.user, request=request,
                authorize=self.authorize, **serializer.validated_data,
            )
        except HistoricalEventSponsorRecognition.DoesNotExist:
            raise Http404
        except DjangoValidationError as exc:
            if "expected_revision" in getattr(exc, "message_dict", {}):
                return Response(exc.message_dict, status=status.HTTP_409_CONFLICT)
            return self.error(exc)
        except PermissionDenied:
            return self.deny(operation="API_HISTORICAL_RECOGNITION_RETROSPECTIVE")
        return Response({"id": record.pk, "revision": record.revision, "public_recognition_authorized": record.public_recognition_authorized, "recognition_withdrawn": record.recognition_withdrawn})


class HistoricalRecognitionWithdrawalView(RetrospectiveRecognitionView):
    authorize = False
