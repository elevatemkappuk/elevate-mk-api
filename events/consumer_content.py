"""Explicit consumer Event content projections and related-resource selectors."""

from django.db.models import Prefetch, Q
from django.utils import timezone
from django.urls import reverse
from rest_framework import serializers

from events.consumer_access import (
    classify_event_lifecycle,
    consumer_event_queryset,
    consumer_series_queryset,
    is_active_consumer_member,
)
from events.models import (
    Event,
    EventAgenda,
    EventAgendaItem,
    EventMedia,
    EventSeries,
    EventSeriesSpeaker,
    EventSpeaker,
    Speaker,
)
from sponsors.models import Sponsor
from sponsors.recognition_services import resolve_event_recognition


def _event_media(event, member, request=None):
    allowed = {EventMedia.AccessMode.PUBLIC}
    if member:
        allowed.add(EventMedia.AccessMode.MEMBERS_ONLY)
    rows = getattr(event, "_consumer_media", None)
    if rows is None:
        rows = event.media.filter(is_active=True, access_mode__in=allowed).order_by("display_order", "id")
    return [{
        "public_id": media.public_id,
        "purpose": media.purpose,
        "media_kind": media.media_kind,
        "title": media.title,
        "caption": media.caption,
        "alt_text": media.alt_text,
        "duration_seconds": media.duration_seconds,
        "width": media.width,
        "height": media.height,
        "preview_url": request.build_absolute_uri(reverse("consumer-event-media-preview", kwargs={"event_public_id": event.public_id, "media_public_id": media.public_id})) if request else None,
    } for media in rows if media.is_active and media.access_mode in allowed]


def _speaker_projection(speaker, role=None):
    return {
        "public_id": str(speaker.public_id),
        "display_name": f"{speaker.first_name} {speaker.last_name}".strip(),
        "professional_headline": speaker.professional_headline,
        "job_title": speaker.job_title,
        "company_or_organisation": speaker.company_or_organisation,
        "biography": speaker.biography,
        "linkedin_url": speaker.linkedin_url or None,
        "website_url": speaker.website_url or None,
        "role": role,
    }


def _eligible_speakers(event):
    rows = getattr(event, "_consumer_speaker_assignments", None)
    if rows is None:
        rows = event.speaker_assignments.select_related("speaker").filter(
            removed_at__isnull=True,
            speaker__consumer_visibility_enabled=True,
            speaker__is_archived=False,
            speaker__privacy_restricted=False,
        )
    return [_speaker_projection(row.speaker, row.primary_role) for row in rows]


def _eligible_sponsors(event):
    results = []
    for resolved in resolve_event_recognition(event):
        sponsor = resolved["sponsor"]
        arrangements = [row for row in resolved["arrangements"] if row.publication_authorized]
        if sponsor.is_archived or resolved.get("suppressed") or not arrangements:
            continue
        results.append({
            "public_id": sponsor.public_id,
            "display_name": sponsor.display_name,
            "description": sponsor.description,
            "website_url": sponsor.website_url or None,
            "linkedin_url": sponsor.linkedin_url or None,
            "recognition_order": min(
                (getattr(row, "recognition_order", None) for row in arrangements),
                default=None,
            ),
            "logo": None,
        })
    return results


def _agenda_projection(event):
    agenda = getattr(event, "agenda", None)
    if agenda is None or agenda.publication_status != EventAgenda.PublicationStatus.PUBLISHED:
        return None
    items = []
    items = getattr(agenda, "_consumer_items", agenda.items.all())
    for item in sorted(items, key=lambda row: (row.start_at, row.pk)):
        speakers = []
        links = getattr(item, "_consumer_speaker_links", item.speaker_links.select_related("event_speaker__speaker").all())
        for link in links:
            assignment = link.event_speaker
            speaker = assignment.speaker
            if assignment.event_id != event.pk or assignment.removed_at or not speaker.consumer_visibility_enabled or speaker.is_archived or speaker.privacy_restricted:
                continue
            speakers.append({"public_id": speaker.public_id, "display_name": f"{speaker.first_name} {speaker.last_name}".strip(), "primary_role": assignment.primary_role})
        items.append({"title": item.title, "description": item.description, "start_at": item.start_at, "speakers": speakers})
    return {"items": items}


def _location_projection(event, member):
    if event.format == Event.Format.ONLINE:
        return None
    snapshot = event.venue_snapshot or {}
    if not member and event.visibility == Event.Visibility.MEMBERS_ONLY:
        return {"general_location": event.location_name or None}
    allowed = {"name", "address_line_1", "address_line_2", "town", "postcode", "country_code", "directions", "accessibility_information"}
    result = {key: snapshot[key] for key in allowed if snapshot.get(key)}
    if event.venue_space_id:
        result["space_name"] = event.venue_space.name
    return result or ({"general_location": event.location_name} if event.location_name else None)


def event_content_projection(event, *, user=None, promotional=False, request=None):
    from events.consumer_utilities import canonical_event_url

    member = is_active_consumer_member(user)
    if promotional:
        # The projection is intentionally reusable but not routable before Phase 2.5.
        return {
            "public_id": event.public_id,
            "slug": event.slug,
            "name": event.name,
            "start_at": event.start_at,
            "end_at": event.end_at,
            "timezone": event.timezone,
            "status": event.status,
            "lifecycle": classify_event_lifecycle(event),
            "promotional_summary": event.promotional_summary,
            "category": event.category.name if event.category else None,
            "location": event.location_name or None,
            "membership_required": True,
            "canonical_url": canonical_event_url(event),
            "media": [{"public_id": event.promotional_cover_media.public_id, "purpose": event.promotional_cover_media.purpose, "media_kind": event.promotional_cover_media.media_kind, "preview_url": request.build_absolute_uri(reverse("consumer-event-media-preview", kwargs={"event_public_id": event.public_id, "media_public_id": event.promotional_cover_media.public_id})) if request and event.promotional_cover_media else None}] if event.promotional_cover_media else [],
        }
    return {
        "media": _event_media(event, member, request),
        "speakers": _eligible_speakers(event),
        "sponsors": _eligible_sponsors(event),
        "agenda": _agenda_projection(event),
        "venue_details": _location_projection(event, member),
        "series": ({"public_id": event.series.public_id, "title": event.series.title} if event.series and event.series.is_active else None),
        "canonical_url": canonical_event_url(event),
        # No explicit consumer approval exists for online access; fail closed.
        "online": None,
    }


def _occurrence_projection(event):
    return {
        "public_id": event.public_id,
        "slug": event.slug,
        "name": event.name,
        "start_at": event.start_at,
        "end_at": event.end_at,
        "timezone": event.timezone,
        "status": event.status,
        "lifecycle": classify_event_lifecycle(event),
    }


def series_content_projection(series, *, user=None):
    events = consumer_event_queryset(user=user, filters={"lifecycle": "all", "series": series.public_id}).order_by("start_at", "public_id")[:150]
    return {
        "public_id": series.public_id,
        "title": series.title,
        "short_description": series.short_description,
        "description_html": series.description_html,
        "category": series.category.name if series.category else None,
        "format": series.format,
        "timezone": series.timezone,
        "occurrences": [_occurrence_projection(event) for event in events],
    }


def speaker_content_projection(speaker, *, user=None):
    events = consumer_event_queryset(user=user, filters={"lifecycle": "all"}).filter(
        Q(speaker_assignments__speaker=speaker, speaker_assignments__removed_at__isnull=True)
        | Q(series__speaker_assignments__speaker=speaker, series__speaker_assignments__removed_at__isnull=True)
    ).distinct().order_by("start_at", "public_id")[:150]
    engagements = []
    for event in events:
        role = event.speaker_assignments.filter(speaker=speaker, removed_at__isnull=True).values_list("primary_role", flat=True).first()
        if role is None and event.series_id:
            role = event.series.speaker_assignments.filter(speaker=speaker, removed_at__isnull=True).values_list("primary_role", flat=True).first()
        engagements.append({**_occurrence_projection(event), "role": role})
    return {**_speaker_projection(speaker), "engagements": engagements}


def sponsor_content_projection(sponsor, *, user=None):
    events = consumer_event_queryset(user=user, filters={"lifecycle": "all"}).order_by("start_at", "public_id")
    recognitions = []
    for event in events:
        for resolved in resolve_event_recognition(event):
            if resolved["sponsor"].pk != sponsor.pk or resolved.get("suppressed"):
                continue
            arrangements = [row for row in resolved["arrangements"] if row.publication_authorized]
            if not arrangements:
                continue
            orders = [row.recognition_order for row in arrangements if getattr(row, "recognition_order", None) is not None]
            recognitions.append({**_occurrence_projection(event), "recognition_order": min(orders) if orders else None})
    if not recognitions:
        return None
    return {"public_id": sponsor.public_id, "display_name": sponsor.display_name, "description": sponsor.description, "website_url": sponsor.website_url or None, "linkedin_url": sponsor.linkedin_url or None, "recognitions": recognitions[:150]}


def eligible_speaker(*, speaker_public_id, user=None):
    speaker = Speaker.objects.filter(public_id=speaker_public_id, consumer_visibility_enabled=True, is_archived=False, privacy_restricted=False).first()
    if speaker is None:
        return None
    events = consumer_event_queryset(user=user, filters={"lifecycle": "all"}).filter(
        Q(speaker_assignments__speaker=speaker, speaker_assignments__removed_at__isnull=True)
        | Q(series__speaker_assignments__speaker=speaker, series__speaker_assignments__removed_at__isnull=True)
    )
    return speaker if events.exists() else None


def eligible_sponsor(*, sponsor_public_id, user=None):
    sponsor = Sponsor.objects.filter(public_id=sponsor_public_id, is_archived=False).first()
    if sponsor is None:
        return None
    return sponsor if sponsor_content_projection(sponsor, user=user) else None


class ConsumerMediaProjectionSerializer(serializers.Serializer):
    public_id = serializers.UUIDField()
    purpose = serializers.CharField()
    media_kind = serializers.CharField()
    title = serializers.CharField(allow_blank=True)
    caption = serializers.CharField(allow_blank=True)
    alt_text = serializers.CharField(allow_blank=True)
    duration_seconds = serializers.IntegerField(allow_null=True)
    width = serializers.IntegerField(allow_null=True)
    height = serializers.IntegerField(allow_null=True)
    preview_url = serializers.URLField(allow_null=True, required=False)


class ConsumerEventDetailSerializer(serializers.Serializer):
    public_id = serializers.UUIDField()
    slug = serializers.CharField(allow_null=True)
    name = serializers.CharField()
    short_description = serializers.CharField(allow_blank=True)
    description_html = serializers.CharField(allow_blank=True)
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField(allow_null=True)
    timezone = serializers.CharField()
    format = serializers.CharField()
    location_name = serializers.CharField(allow_blank=True)
    category = serializers.CharField(allow_null=True)
    status = serializers.CharField()
    lifecycle = serializers.CharField()
    media = ConsumerMediaProjectionSerializer(many=True)
    speakers = serializers.ListField()
    sponsors = serializers.ListField()
    agenda = serializers.JSONField(allow_null=True)
    venue_details = serializers.JSONField(allow_null=True)
    series = serializers.JSONField(allow_null=True)
    online = serializers.JSONField(allow_null=True)
    canonical_url = serializers.URLField(allow_null=True, required=False)


class ConsumerSeriesSerializer(serializers.Serializer):
    public_id = serializers.UUIDField()
    title = serializers.CharField()
    short_description = serializers.CharField(allow_blank=True)
    description_html = serializers.CharField(allow_blank=True)
    category = serializers.CharField(allow_null=True)
    format = serializers.CharField()
    timezone = serializers.CharField()
    occurrences = serializers.ListField()


class ConsumerSpeakerSerializer(serializers.Serializer):
    public_id = serializers.UUIDField()
    display_name = serializers.CharField()
    professional_headline = serializers.CharField(allow_blank=True)
    job_title = serializers.CharField(allow_blank=True)
    company_or_organisation = serializers.CharField(allow_blank=True)
    biography = serializers.CharField(allow_blank=True)
    linkedin_url = serializers.URLField(allow_null=True)
    website_url = serializers.URLField(allow_null=True)
    engagements = serializers.ListField()


class ConsumerSponsorSerializer(serializers.Serializer):
    public_id = serializers.UUIDField()
    display_name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    website_url = serializers.URLField(allow_null=True)
    linkedin_url = serializers.URLField(allow_null=True)
    recognitions = serializers.ListField()
