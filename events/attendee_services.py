"""Shared, privacy-safe policy for Community attendee discovery."""

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from community.models import CommunityAttendanceVisibilityRestriction

from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation


DISCOVERABLE_METHODS = (
    EventParticipation.RegistrationMethod.NATIVE,
    EventParticipation.RegistrationMethod.STAFF,
)
CONFIRMED_STATUSES = (
    EventParticipation.Status.REGISTERED,
    EventParticipation.Status.ATTENDED,
)


def effective_attendance_visibility(*, participation, global_visible):
    """Calculate member preference visibility without exposing restrictions."""
    if participation is None:
        return bool(global_visible)
    if CommunityAttendanceVisibilityRestriction.objects.filter(
        person_id=participation.person_id,
        event_id=participation.event_id,
        removed_at__isnull=True,
    ).exists() or CommunityAttendanceVisibilityRestriction.objects.filter(
        person_id=participation.person_id,
        event__isnull=True,
        removed_at__isnull=True,
    ).exists():
        return False
    return participation.attendance_visible if participation.attendance_visible is not None else bool(global_visible)


def attendee_discovery_context(*, event_id):
    """Return an available Event and its effective discovery switch.

    This is deliberately read-only. Missing legacy configuration is treated as
    the approved enabled default without creating a row during a request.
    """
    event = Event.objects.filter(pk=event_id).only(
        "status", "publication_status", "visibility", "is_archived"
    ).first()
    if (
        event is None
        or event.is_archived
        or event.status == Event.Status.CANCELLED
        or event.publication_status != Event.PublicationStatus.PUBLISHED
        or event.visibility == Event.Visibility.INVITATION_ONLY
    ):
        return None
    enabled = EventAttendeeDiscoveryConfig.objects.filter(
        event_id=event_id
    ).values_list("is_enabled", flat=True).first()
    return event, enabled is not False


def _discoverable_event(event_id):
    """Return whether an Event is eligible for discovery without creating state."""
    context = attendee_discovery_context(event_id=event_id)
    return context is not None and context[1]


def confirmed_attendee_queryset(*, event_id):
    """Return confirmed native/Staff participation eligible for counting."""
    if not _discoverable_event(event_id):
        return EventParticipation.objects.none()
    return (
        EventParticipation.objects.filter(
            event_id=event_id,
            registration_method__in=DISCOVERABLE_METHODS,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status__in=CONFIRMED_STATUSES,
            person__archived_at__isnull=True,
        )
        .filter(Q(person__user__isnull=True) | Q(person__user__is_active=True))
        .select_related(
            "person",
            "person__community_profile",
            "person__professional_profile",
            "person__professional_profile__industry",
            "person__user",
            "event",
        )
        .order_by("person__first_name", "person__last_name", "person_id", "id")
    )


def confirmed_attendee_count(*, event_id):
    """Count confirmed eligible participation, independent of consent."""
    return confirmed_attendee_queryset(event_id=event_id).count()


def community_confirmed_attendee_queryset(*, event_id):
    """Return confirmed participation belonging to eligible Community members.

    The broader confirmed attendee queryset remains the compatibility contract
    for operational/native counts. This narrower projection reuses the shared
    Community identity policy and deliberately ignores visibility preferences,
    directory visibility and attendance restrictions.
    """
    from community.services import community_eligible_person_queryset

    eligible_people = community_eligible_person_queryset(require_community_profile=True)
    return confirmed_attendee_queryset(event_id=event_id).filter(
        person_id__in=eligible_people.values("id"),
    )


def community_confirmed_attendee_count(*, event_id):
    """Count confirmed native/Staff participation for eligible Community members."""
    return community_confirmed_attendee_queryset(event_id=event_id).count()


def search_attendee_queryset(queryset, query):
    """Search only a queryset already filtered by attendee privacy policy."""
    if not query:
        return queryset
    return queryset.filter(
        Q(person__first_name__icontains=query)
        | Q(person__last_name__icontains=query)
        | Q(person__professional_profile__job_title__icontains=query)
        | Q(person__professional_profile__company__icontains=query)
    )


def visible_attendee_queryset(*, event_id, user):
    """Return only attendee identities visible to an eligible Community user."""
    from community.services import is_community_eligible_user
    from community.models import CommunityAttendanceVisibilityRestriction

    if not is_community_eligible_user(user):
        raise PermissionDenied("Community authentication is required.")

    active_global_restriction = CommunityAttendanceVisibilityRestriction.objects.filter(
        person_id=OuterRef("person_id"),
        event__isnull=True,
        removed_at__isnull=True,
    )
    active_event_restriction = CommunityAttendanceVisibilityRestriction.objects.filter(
        person_id=OuterRef("person_id"),
        event_id=event_id,
        removed_at__isnull=True,
    )
    return (
        community_confirmed_attendee_queryset(event_id=event_id)
        .filter(
            Q(attendance_visible=True)
            | Q(
                attendance_visible__isnull=True,
                person__community_profile__attendance_visible=True,
            ),
            person__community_profile__directory_visible=True,
        )
        .annotate(
            has_active_global_restriction=Exists(active_global_restriction),
            has_active_event_restriction=Exists(active_event_restriction),
        )
        .filter(
            has_active_global_restriction=False,
            has_active_event_restriction=False,
        )
    )


def attendee_projection(participation):
    """Build the intentionally limited attendee card projection."""
    from community.profile_photo_delivery import attendee_profile_photo_delivery_url

    person = participation.person
    profile = getattr(person, "community_profile", None)
    professional = getattr(person, "professional_profile", None)
    return {
        "directory_id": profile.directory_id if profile else None,
        "profile_url": f"/api/v1/community/directory/{profile.directory_id}/" if profile else None,
        "first_name": person.first_name,
        "last_name": person.last_name,
        "photo_url": attendee_profile_photo_delivery_url(participation.event.public_id, profile.directory_id) if profile and profile.photo else None,
        "professional": {
            "job_title": professional.job_title if professional else "",
            "company": professional.company if professional else "",
        },
    }
