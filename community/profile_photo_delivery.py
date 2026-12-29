"""Authorization-checked delivery for Community profile photos."""

import logging
import uuid
from urllib.parse import urlencode

from django.http import FileResponse, HttpResponse

from community.models import CommunityConnection, CommunityPost, CommunityPostReply
from community.services import community_eligible_person_queryset, is_community_eligible_user


logger = logging.getLogger(__name__)

PROFILE_PHOTO_CONTEXTS = {"profile", "directory", "connection", "feed"}
PROFILE_PHOTO_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def profile_photo_delivery_url(directory_id, *, context, source_id=None):
    """Return an API-only URL; it never contains a storage key or credential."""
    query = {"context": context}
    if source_id is not None:
        query["source_id"] = str(source_id)
    return f"/api/v1/community/profile-photos/{directory_id}/?{urlencode(query)}"


def attendee_profile_photo_delivery_url(event_public_id, directory_id):
    return f"/api/v1/community/events/{event_public_id}/attendees/{directory_id}/photo/"


def _safe_uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _eligible_profile(directory_id):
    person = (
        community_eligible_person_queryset(require_community_profile=True)
        .select_related("community_profile")
        .filter(community_profile__directory_id=directory_id)
        .first()
    )
    return person.community_profile if person is not None else None


def _accepted_connection(viewer_person_id, target_person_id):
    return CommunityConnection.objects.filter(
        status=CommunityConnection.Status.ACCEPTED,
    ).filter(
        person_low_id=viewer_person_id,
        person_high_id=target_person_id,
    ).exists() or CommunityConnection.objects.filter(
        status=CommunityConnection.Status.ACCEPTED,
        person_low_id=target_person_id,
        person_high_id=viewer_person_id,
    ).exists()


def authorize_profile_photo(*, user, directory_id, context, source_id=None):
    """Resolve the current photo only after rechecking its owning context."""
    if not is_community_eligible_user(user) or context not in PROFILE_PHOTO_CONTEXTS:
        return None

    profile = _eligible_profile(directory_id)
    if profile is None:
        return None

    if context == "profile":
        allowed = profile.person_id == getattr(user, "person_id", None)
    elif context == "directory":
        allowed = profile.directory_visible or _accepted_connection(user.person_id, profile.person_id)
    elif context == "connection":
        allowed = _accepted_connection(user.person_id, profile.person_id)
    else:
        post_id = _safe_uuid(source_id)
        if post_id is None:
            return None
        from community.feed import visible_community_posts

        allowed = visible_community_posts(viewer=user).filter(
            public_id=post_id,
            author_id=profile.person_id,
        ).exists()
        if not allowed:
            allowed = CommunityPostReply.objects.filter(
                public_id=post_id,
                author_id=profile.person_id,
                status=CommunityPostReply.Status.ACTIVE,
                post__in=visible_community_posts(viewer=user).values("pk"),
            ).exists()

    return profile if allowed and profile.photo else None


def private_photo_headers(response):
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["Vary"] = "Authorization, Cookie, Origin"
    return response


def private_photo_error(status=404):
    return private_photo_headers(HttpResponse(status=status))


def stream_profile_photo(profile):
    """Stream a normalized JPEG/PNG through Django without redirecting."""
    name = profile.photo.name if profile and profile.photo else ""
    extension = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    mime_type = PROFILE_PHOTO_MIME_TYPES.get(extension)
    if mime_type is None:
        logger.warning("Community profile photo has unsupported stored format", extra={"profile_id": profile.pk})
        return private_photo_error()
    try:
        stored_file = profile.photo.storage.open(name, "rb")
    except (FileNotFoundError, OSError):
        logger.warning("Community profile photo object is unavailable", extra={"profile_id": profile.pk})
        return private_photo_error()
    return private_photo_headers(FileResponse(stored_file, content_type=mime_type))


def stream_attendee_profile_photo(*, user, event_id, directory_id):
    from events.attendee_services import visible_attendee_queryset

    if not is_community_eligible_user(user):
        return None
    participation = visible_attendee_queryset(event_id=event_id, user=user).filter(
        person__community_profile__directory_id=directory_id,
    ).select_related("person__community_profile").first()
    if participation is None or not participation.person.community_profile.photo:
        return None
    return stream_profile_photo(participation.person.community_profile)
