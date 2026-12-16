"""Community-session participation commands with owner-scoped boundaries."""

from django.core.exceptions import PermissionDenied, ValidationError
from community.services import is_community_eligible_user
from events.consumer_participation import CommunityParticipationUnavailable
from events.models import Event, EventParticipation
from events.registration_services import (
    cancel_registration,
    reconfirm_registration,
    register_native,
)


def _discoverable(event):
    return (
        event.publication_status == Event.PublicationStatus.PUBLISHED
        and not event.is_archived
        and event.visibility != Event.Visibility.INVITATION_ONLY
    )


def _resolve_owner_event(*, event_id, user, require_participation=False):
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    event = Event.objects.filter(pk=event_id).first()
    if event is None:
        raise CommunityParticipationUnavailable
    participation = EventParticipation.objects.filter(
        event_id=event.pk,
        person_id=user.person_id,
        registration_method__in=(
            EventParticipation.RegistrationMethod.NATIVE,
            EventParticipation.RegistrationMethod.STAFF,
        ),
    ).first()
    if require_participation and participation is None:
        raise CommunityParticipationUnavailable
    if participation is None and not _discoverable(event):
        raise CommunityParticipationUnavailable
    return event, participation


def community_join(*, event_id, user, request=None, now=None):
    _resolve_owner_event(event_id=event_id, user=user)
    return register_native(
        event_id=event_id,
        user_id=user.pk,
        request=request,
        now=now,
        allow_rejoin=False,
    )


def community_rejoin(*, event_id, user, request=None, now=None):
    _event, participation = _resolve_owner_event(event_id=event_id, user=user, require_participation=True)
    if participation.registration_lifecycle not in {
        EventParticipation.RegistrationLifecycle.CANCELLED,
        EventParticipation.RegistrationLifecycle.EXPIRED,
    }:
        raise ValidationError({"registration": "Only a cancelled or expired registration can rejoin."})
    return register_native(
        event_id=event_id,
        user_id=user.pk,
        request=request,
        now=now,
        allow_rejoin=True,
    )


def community_cancel(*, event_id, user, request=None, now=None):
    _event, participation = _resolve_owner_event(event_id=event_id, user=user, require_participation=True)
    return cancel_registration(
        participation_id=participation.pk,
        actor=user,
        request=request,
        now=now,
        community_owner=True,
    )


def community_reconfirm(*, event_id, user, expected_reconfirmation_version, request=None, now=None):
    _event, participation = _resolve_owner_event(event_id=event_id, user=user, require_participation=True)
    if participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
        raise ValidationError({"reconfirmation": "This registration is not awaiting reconfirmation."})
    return reconfirm_registration(
        participation_id=participation.pk,
        expected_reconfirmation_version=expected_reconfirmation_version,
        actor=user,
        request=request,
        now=now,
    )
