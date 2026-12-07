from django.conf import settings
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.db.models import Q
from zoneinfo import ZoneInfo
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from events.models import Event, EventSeries
from sponsors.models import (
    ArrangementScope, ArrangementStatus, EventRecognitionSuppression,
    EventSponsorshipExclusion, HistoricalEventSponsorRecognition, Sponsor,
    SponsorBranding, SponsorshipArrangement,
)
from sponsors.public_serializers import PublicSponsorRecognitionSerializer


PUBLIC_CACHE_CONTROL = "no-store"


class PublicRecognitionAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def dispatch(self, request, *args, **kwargs):
        if not settings.PUBLIC_SPONSOR_RECOGNITION_API_ENABLED:
            raise Http404
        return super().dispatch(request, *args, **kwargs)


def _public_event(event):
    return (
        not event.is_archived
        and event.visibility == Event.Visibility.PUBLIC
        and event.publication_status == Event.PublicationStatus.PUBLISHED
        and event.status != Event.Status.CANCELLED
    )


def _public_series(series):
    return series.is_active and series.visibility == Event.Visibility.PUBLIC


def _arrangement_is_effective(arrangement, local_date):
    return (
        arrangement.status == ArrangementStatus.CONFIRMED
        and bool(arrangement.publication_authorized)
        and (arrangement.start_date is None or arrangement.start_date <= local_date)
        and (arrangement.end_date is None or arrangement.end_date >= local_date)
        and not arrangement.sponsor.is_archived
    )


def _logo_url(request, route_name, **kwargs):
    return request.build_absolute_uri(reverse(route_name, kwargs=kwargs))


def _current_logo_url(request, sponsor_id, *, route_name, logo_kwargs):
    branding = SponsorBranding.objects.filter(sponsor_id=sponsor_id, is_active=True).order_by("-id").first()
    if not branding:
        return None
    return _logo_url(request, route_name, **logo_kwargs(sponsor_id))


def _public_row(request, arrangement, order, route_name, logo_kwargs):
    sponsor = arrangement.sponsor
    return {
        "sponsor_id": sponsor.pk,
        "display_name": sponsor.display_name,
        "description": sponsor.description or "",
        "website_url": sponsor.website_url or "",
        "linkedin_url": sponsor.linkedin_url or None,
        "recognition_order": order,
        "logo_url": _current_logo_url(request, sponsor.pk, route_name=route_name, logo_kwargs=logo_kwargs),
    }


def _eligible_arrangements(arrangements, *, event=None):
    event_date = timezone.localdate() if event is None else timezone.localtime(event.start_at, timezone=ZoneInfo(event.timezone)).date()
    queryset = arrangements.filter(
        status=ArrangementStatus.CONFIRMED,
        publication_authorized=True,
    ).filter(
        Q(start_date__isnull=True) | Q(start_date__lte=event_date),
        Q(end_date__isnull=True) | Q(end_date__gte=event_date),
        sponsor__is_archived=False,
    )
    if event is not None:
        excluded = EventSponsorshipExclusion.objects.filter(event=event, is_active=True).values("arrangement_id")
        suppressed = EventRecognitionSuppression.objects.filter(event=event, is_active=True).values("arrangement_id")
        queryset = queryset.exclude(pk__in=excluded).exclude(pk__in=suppressed)
    # PostgreSQL is the supported production database. DISTINCT ON keeps one
    # deterministic eligible source per Sponsor before pagination and media URL
    # generation, rather than materializing the entire public result set.
    return queryset.order_by("sponsor_id", "id").distinct("sponsor_id")


def _deduplicated_public_rows(request, arrangements, *, event=None, route_name, logo_kwargs):
    queryset = _eligible_arrangements(arrangements, event=event)
    paginator = PublicRecognitionPagination()
    page = paginator.paginate_queryset(queryset, request, view=None)
    rows = [
        _public_row(request, arrangement, index, route_name, logo_kwargs)
        for index, arrangement in enumerate(page, start=paginator.page.start_index())
    ]
    response = paginator.get_paginated_response(PublicSponsorRecognitionSerializer(rows, many=True).data)
    response["Cache-Control"] = PUBLIC_CACHE_CONTROL
    response["Vary"] = "Accept-Encoding"
    return response


class PublicRecognitionPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class PublicOrganizationRecognitionView(PublicRecognitionAPIView):
    def get(self, request):
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(
            scope=ArrangementScope.ORGANIZATION_WIDE,
        ).order_by("sponsor_id", "id")
        rows = _deduplicated_public_rows(
            request, arrangements, route_name="public-organization-sponsor-logo",
            logo_kwargs=lambda sponsor_id: {"sponsor_id": sponsor_id},
        )
        return rows


class PublicEventRecognitionView(PublicRecognitionAPIView):
    def get(self, request, public_id):
        event = get_object_or_404(Event, public_id=public_id)
        if not _public_event(event):
            raise Http404
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(
            Q(scope=ArrangementScope.EVENT, event=event)
            | Q(scope=ArrangementScope.ORGANIZATION_WIDE)
            | Q(scope=ArrangementScope.EVENT_SERIES, event_series_id=event.series_id)
        ).order_by("sponsor_id", "id")
        rows = _deduplicated_public_rows(
            request, arrangements, event=event, route_name="public-event-sponsor-logo",
            logo_kwargs=lambda sponsor_id: {"public_id": event.public_id, "sponsor_id": sponsor_id},
        )
        return rows


class PublicEventSeriesRecognitionView(PublicRecognitionAPIView):
    def get(self, request, public_id):
        series = get_object_or_404(EventSeries, public_id=public_id)
        if not _public_series(series):
            raise Http404
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(
            Q(scope=ArrangementScope.ORGANIZATION_WIDE) | Q(scope=ArrangementScope.EVENT_SERIES, event_series=series)
        ).order_by("sponsor_id", "id")
        rows = _deduplicated_public_rows(
            request, arrangements, route_name="public-event-series-sponsor-logo",
            logo_kwargs=lambda sponsor_id: {"public_id": series.public_id, "sponsor_id": sponsor_id},
        )
        return rows


def _historical_record_or_404(public_id, recognition_id):
    event = get_object_or_404(Event, public_id=public_id)
    if not _public_event(event) or event.status != Event.Status.COMPLETED:
        raise Http404
    return get_object_or_404(
        HistoricalEventSponsorRecognition.objects.select_related("sponsor", "event"),
        event=event, pk=recognition_id, public_recognition_authorized=True, recognition_withdrawn=False,
    )


class PublicHistoricalRecognitionView(PublicRecognitionAPIView):
    def get(self, request, public_id):
        event = get_object_or_404(Event, public_id=public_id)
        if not _public_event(event) or event.status != Event.Status.COMPLETED:
            raise Http404
        records = HistoricalEventSponsorRecognition.objects.select_related("sponsor").filter(
            event=event, public_recognition_authorized=True, recognition_withdrawn=False,
        ).order_by("recognition_order", "id")
        paginator = PublicRecognitionPagination()
        page = paginator.paginate_queryset(records, request, view=None)
        rows = []
        for index, record in enumerate(page, start=paginator.page.start_index()):
            rows.append({
                "sponsor_id": record.sponsor_id,
                "display_name": record.historical_display_name,
                "description": record.sponsor.description or "",
                "website_url": record.sponsor.website_url or "",
                "linkedin_url": record.sponsor.linkedin_url or None,
                "recognition_order": record.recognition_order or index,
                "logo_url": (_logo_url(request, "public-historical-sponsor-logo", public_id=event.public_id, recognition_id=record.pk)
                             if record.historical_branding_storage_object_key else None),
            })
        response = paginator.get_paginated_response(PublicSponsorRecognitionSerializer(rows, many=True).data)
        response["Cache-Control"] = PUBLIC_CACHE_CONTROL
        response["Vary"] = "Accept-Encoding"
        return response


def _stream_public_logo(storage_key, mime_type):
    try:
        stream = default_storage.open(storage_key, "rb")
    except (FileNotFoundError, OSError):
        raise Http404("Logo is unavailable.")
    response = FileResponse(stream, content_type=mime_type or "application/octet-stream")
    response["Content-Disposition"] = "inline"
    response["Cache-Control"] = PUBLIC_CACHE_CONTROL
    response["X-Content-Type-Options"] = "nosniff"
    response["Referrer-Policy"] = "no-referrer"
    return response


class PublicOrganizationLogoView(PublicRecognitionAPIView):
    def get(self, request, sponsor_id):
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(
            sponsor_id=sponsor_id, scope=ArrangementScope.ORGANIZATION_WIDE,
        )
        if not any(_arrangement_is_effective(item, timezone.localdate()) for item in arrangements):
            raise Http404
        branding = SponsorBranding.objects.filter(sponsor_id=sponsor_id, is_active=True).order_by("-id").first()
        if not branding:
            raise Http404
        return _stream_public_logo(branding.storage_object_key, branding.mime_type)


class PublicEventLogoView(PublicRecognitionAPIView):
    def get(self, request, public_id, sponsor_id):
        event = get_object_or_404(Event, public_id=public_id)
        if not _public_event(event):
            raise Http404
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(sponsor_id=sponsor_id).filter(
            (Q(scope=ArrangementScope.EVENT, event=event) | Q(scope=ArrangementScope.EVENT_SERIES, event_series_id=event.series_id) | Q(scope=ArrangementScope.ORGANIZATION_WIDE))
        )
        event_date = timezone.localtime(event.start_at, timezone=ZoneInfo(event.timezone)).date()
        if not any(_arrangement_is_effective(item, event_date) for item in arrangements):
            raise Http404
        if EventSponsorshipExclusion.objects.filter(event=event, arrangement__in=arrangements, is_active=True).exists() or EventRecognitionSuppression.objects.filter(event=event, arrangement__in=arrangements, is_active=True).exists():
            eligible = [item for item in arrangements if _arrangement_is_effective(item, event_date) and not EventSponsorshipExclusion.objects.filter(event=event, arrangement=item, is_active=True).exists() and not EventRecognitionSuppression.objects.filter(event=event, arrangement=item, is_active=True).exists()]
            if not eligible:
                raise Http404
        branding = SponsorBranding.objects.filter(sponsor_id=sponsor_id, is_active=True).order_by("-id").first()
        if not branding:
            raise Http404
        return _stream_public_logo(branding.storage_object_key, branding.mime_type)


class PublicEventSeriesLogoView(PublicRecognitionAPIView):
    def get(self, request, public_id, sponsor_id):
        series = get_object_or_404(EventSeries, public_id=public_id)
        if not _public_series(series):
            raise Http404
        arrangements = SponsorshipArrangement.objects.select_related("sponsor").filter(
            sponsor_id=sponsor_id, scope__in=[ArrangementScope.EVENT_SERIES, ArrangementScope.ORGANIZATION_WIDE],
        ).filter(Q(scope=ArrangementScope.EVENT_SERIES, event_series=series) | Q(scope=ArrangementScope.ORGANIZATION_WIDE))
        if not any(_arrangement_is_effective(item, timezone.localdate()) for item in arrangements):
            raise Http404
        branding = SponsorBranding.objects.filter(sponsor_id=sponsor_id, is_active=True).order_by("-id").first()
        if not branding:
            raise Http404
        return _stream_public_logo(branding.storage_object_key, branding.mime_type)


class PublicHistoricalLogoView(PublicRecognitionAPIView):
    def get(self, request, public_id, recognition_id):
        record = _historical_record_or_404(public_id, recognition_id)
        key = record.historical_branding_storage_object_key
        if not key.startswith("sponsor-branding:"):
            raise Http404
        try:
            branding_id = int(key.split(":", 1)[1])
        except (IndexError, TypeError, ValueError):
            raise Http404
        branding = SponsorBranding.objects.filter(pk=branding_id, sponsor_id=record.sponsor_id).first()
        if not branding:
            raise Http404
        return _stream_public_logo(branding.storage_object_key, branding.mime_type)

