"""Audience policy for the read-only consumer Event API."""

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


def consumer_event_queryset(*, user=None):
    """Return only Events the current anonymous/member consumer may see.

    Promotional members-only fields do not exist yet, so anonymous requests
    receive public Events only. Invitation-only and archived Events are never
    consumer-visible in Phase 2.1. Publication is intentionally evaluated by
    the backend rather than by a client filter.
    """
    queryset = Event.objects.filter(
        publication_status=Event.PublicationStatus.PUBLISHED,
        is_archived=False,
    ).exclude(visibility=Event.Visibility.INVITATION_ONLY)
    if not is_active_consumer_member(user):
        queryset = queryset.filter(visibility=Event.Visibility.PUBLIC)
    return queryset


def consumer_event_queryset_with_related(*, user=None):
    return consumer_event_queryset(user=user).select_related(
        "series", "venue", "venue_space", "category"
    ).prefetch_related("tags")
