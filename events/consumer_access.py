"""Audience policy for the read-only consumer Event API."""

from django.db.models import Q, Subquery
from django.utils import timezone

from events.models import Event
from memberships.models import Membership


def is_active_consumer_member(user):
    """Return the current membership decision used by consumer projections."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    person_id = getattr(user, "person_id", None)
    if not person_id:
        return False
    return Membership.objects.filter(
        person_id=person_id,
        person__record_type="COMMUNITY",
        person__archived_at__isnull=True,
        status=Membership.Status.ACTIVE,
    ).exists()


def classify_event_lifecycle(event, *, now=None):
    """Classify from authoritative dates; Event.status remains independent."""
    now = now or timezone.now()
    if event.start_at > now:
        return "upcoming"
    if event.end_at is not None and event.end_at <= now:
        return "past"
    return "ongoing"


def consumer_event_queryset(*, user=None, filters=None, now=None):
    """Return only Events the current anonymous/member consumer may see.

    Publication, archive, invitation and membership checks are applied before
    any client-supplied discovery filters. Promotional governance fields do
    not grant anonymous access in this phase.
    """
    filters = filters or {}
    now = now or timezone.now()
    queryset = Event.objects.filter(
        publication_status=Event.PublicationStatus.PUBLISHED,
        is_archived=False,
    ).exclude(visibility=Event.Visibility.INVITATION_ONLY)
    member = is_active_consumer_member(user)
    if not member:
        queryset = queryset.filter(visibility=Event.Visibility.PUBLIC)
    audience = filters.get("audience")
    if audience:
        if audience == Event.Visibility.MEMBERS_ONLY and not member:
            return queryset.none()
        queryset = queryset.filter(visibility=audience)
    lifecycle = filters.get("lifecycle", "upcoming")
    if lifecycle == "upcoming":
        queryset = queryset.filter(start_at__gt=now)
    elif lifecycle == "ongoing":
        queryset = queryset.filter(start_at__lte=now).filter(
            Q(end_at__isnull=True) | Q(end_at__gt=now)
        )
    elif lifecycle == "past":
        queryset = queryset.filter(end_at__isnull=False, end_at__lte=now)
    if filters.get("next_event"):
        queryset = queryset.filter(start_at__gt=now, status=Event.Status.SCHEDULED)
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("format"):
        queryset = queryset.filter(format=filters["format"])
    if filters.get("category"):
        queryset = queryset.filter(category_id__in=filters["category"])
    if filters.get("series"):
        queryset = queryset.filter(series__public_id=filters["series"])
    if filters.get("from_date"):
        queryset = queryset.filter(start_at__date__gte=filters["from_date"])
    if filters.get("to_date"):
        queryset = queryset.filter(start_at__date__lte=filters["to_date"])
    if filters.get("q"):
        term = filters["q"].strip()
        if term:
            queryset = queryset.filter(
                Q(name__icontains=term)
                | Q(short_description__icontains=term)
                | Q(location_name__icontains=term)
                | Q(venue__name__icontains=term)
                | Q(category__name__icontains=term)
            )
    if filters.get("location"):
        location = filters["location"].strip()
        if location:
            queryset = queryset.filter(
                Q(location_name__icontains=location)
                | Q(venue__name__icontains=location)
            )
    return queryset


def consumer_event_queryset_with_related(*, user=None, filters=None, now=None):
    return consumer_event_queryset(user=user, filters=filters, now=now).select_related(
        "series", "venue", "venue_space", "category"
    )


def consumer_event_content_queryset(*, user=None, filters=None, now=None):
    """Content projection queryset with only independently eligible parents."""
    queryset = consumer_event_queryset_with_related(user=user, filters=filters, now=now)
    member = is_active_consumer_member(user)
    if not member:
        queryset = queryset.filter(visibility=Event.Visibility.PUBLIC)
    return queryset


def consumer_series_queryset(*, user=None, now=None):
    """Return Series that have at least one independently eligible occurrence."""
    from events.models import EventSeries

    now = now or timezone.now()
    member = is_active_consumer_member(user)
    occurrences = consumer_event_queryset(user=user, filters={"lifecycle": "all"}, now=now)
    queryset = EventSeries.objects.filter(is_active=True, events__in=occurrences)
    if not member:
        queryset = queryset.filter(visibility=Event.Visibility.PUBLIC)
    return queryset.select_related("category", "venue", "venue_space").distinct()


def consumer_next_event_queryset(*, user=None, filters=None, now=None):
    """Return the deterministic single-event Next Event candidate set."""
    now = now or timezone.now()
    next_filters = dict(filters or {})
    next_filters.update(lifecycle="all", next_event=True)
    candidates = consumer_event_queryset(user=user, filters=next_filters, now=now)
    earliest_id = candidates.order_by("start_at", "public_id").values("pk")[:1]
    return candidates.filter(pk=Subquery(earliest_id)).select_related(
        "series", "venue", "venue_space", "category"
    ).order_by("start_at", "public_id")
