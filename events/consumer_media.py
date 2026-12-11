"""Backend-streamed, audience-aware media delivery for consumer Events."""

import logging

from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.urls import reverse
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from events.consumer_access import consumer_event_queryset, consumer_series_queryset, is_active_consumer_member
from events.models import Event, EventMedia, EventSeries, Speaker, SpeakerPhoto
from sponsors.models import Sponsor, SponsorBranding
from sponsors.recognition_services import resolve_event_recognition
from events.consumer_views import ConsumerEventAuthentication

logger = logging.getLogger(__name__)


def _media_response(media, request):
    if not media.storage_object_key or media.source_type != EventMedia.SourceType.UPLOAD:
        raise Http404
    try:
        stream = default_storage.open(media.storage_object_key, "rb")
    except (FileNotFoundError, OSError) as exc:
        logger.warning("Consumer media unavailable", extra={"media_id": str(media.public_id), "media_error": type(exc).__name__})
        raise Http404 from exc
    content_type = media.mime_type if media.mime_type in {"image/jpeg", "image/png", "image/webp", "image/gif", "video/mp4", "video/webm"} else "application/octet-stream"
    response = FileResponse(stream, content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["Vary"] = "Authorization, Cookie"
    response["Content-Disposition"] = "inline"
    return response


def _authorized_event_media(event, media_id, user, *, purpose=None):
    event = consumer_event_queryset(user=user, filters={"lifecycle": "all"}, include_promotional=True).filter(pk=event.pk).first()
    if event is None:
        raise NotFound()
    member = is_active_consumer_member(user)
    allowed_modes = [EventMedia.AccessMode.PUBLIC]
    if member:
        allowed_modes.append(EventMedia.AccessMode.MEMBERS_ONLY)
    media = event.media.filter(public_id=media_id, is_active=True, access_mode__in=allowed_modes, source_type=EventMedia.SourceType.UPLOAD).first()
    if media is None or media.media_kind == EventMedia.Kind.DOCUMENT or (purpose and media.purpose != purpose):
        raise NotFound()
    if not member and event.visibility == Event.Visibility.MEMBERS_ONLY and media.pk != event.promotional_cover_media_id:
        raise NotFound()
    return media


def event_media_preview(request, event_public_id, media_public_id):
    event = Event.objects.filter(public_id=event_public_id).first()
    if event is None:
        raise NotFound()
    return _media_response(_authorized_event_media(event, media_public_id, request.user), request)


def series_media_preview(request, series_public_id, media_public_id):
    series = consumer_series_queryset(user=request.user).filter(public_id=series_public_id).first()
    if series is None:
        raise NotFound()
    member = is_active_consumer_member(request.user)
    modes = [EventMedia.AccessMode.PUBLIC] + ([EventMedia.AccessMode.MEMBERS_ONLY] if member else [])
    media = series.media.filter(public_id=media_public_id, is_active=True, source_type=EventMedia.SourceType.UPLOAD, access_mode__in=modes).exclude(media_kind=EventMedia.Kind.DOCUMENT).first()
    if media is None:
        raise NotFound()
    return _media_response(media, request)


def speaker_photo_preview(request, speaker_public_id):
    speaker = Speaker.objects.filter(public_id=speaker_public_id, consumer_visibility_enabled=True, is_archived=False, privacy_restricted=False).first()
    if speaker is None or not consumer_event_queryset(user=request.user, filters={"lifecycle": "all"}).filter(speaker_assignments__speaker=speaker, speaker_assignments__removed_at__isnull=True).exists():
        raise NotFound()
    photo = SpeakerPhoto.objects.filter(speaker=speaker, is_active=True).first()
    if photo is None or not photo.storage_object_key:
        raise NotFound()
    try:
        stream = default_storage.open(photo.storage_object_key, "rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404 from exc
    response = FileResponse(stream, content_type=photo.mime_type if photo.mime_type.startswith("image/") else "application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["Vary"] = "Authorization, Cookie"
    return response


def sponsor_logo_preview(request, sponsor_public_id):
    sponsor = Sponsor.objects.filter(public_id=sponsor_public_id, is_archived=False).first()
    if sponsor is None:
        raise NotFound()
    eligible = False
    for event in consumer_event_queryset(user=request.user, filters={"lifecycle": "all"}):
        for resolved in resolve_event_recognition(event):
            if resolved["sponsor"].pk == sponsor.pk and not resolved.get("suppressed") and any(row.publication_authorized for row in resolved["arrangements"]):
                eligible = True
                break
        if eligible:
            break
    branding = SponsorBranding.objects.filter(sponsor=sponsor, is_active=True).first() if eligible else None
    if branding is None:
        raise NotFound()
    try:
        stream = default_storage.open(branding.storage_object_key, "rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404 from exc
    response = FileResponse(stream, content_type=branding.mime_type if branding.mime_type.startswith("image/") else "application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["Vary"] = "Authorization, Cookie"
    return response


class ConsumerMediaView(APIView):
    authentication_classes = (ConsumerEventAuthentication,)

    def get(self, request, event_public_id, media_public_id):
        return event_media_preview(request, event_public_id, media_public_id)


class ConsumerSeriesMediaView(APIView):
    authentication_classes = (ConsumerEventAuthentication,)

    def get(self, request, series_public_id, media_public_id):
        return series_media_preview(request, series_public_id, media_public_id)


class ConsumerSpeakerPhotoView(APIView):
    authentication_classes = (ConsumerEventAuthentication,)

    def get(self, request, speaker_public_id):
        return speaker_photo_preview(request, speaker_public_id)


class ConsumerSponsorLogoView(APIView):
    authentication_classes = (ConsumerEventAuthentication,)

    def get(self, request, sponsor_public_id):
        return sponsor_logo_preview(request, sponsor_public_id)
