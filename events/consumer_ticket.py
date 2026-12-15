"""Owner-scoped Community ticket metadata and QR projections."""

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from community.services import is_community_eligible_user
from events.consumer_participation import (
    CommunityParticipationUnavailable,
    build_community_participation_projection,
)
from events.models import EventParticipation, Ticket
from events.registration_services import render_ticket_qr


def _owned_current_ticket(*, event_id, user):
    """Return the owner's current native ticket without loading credentials."""
    return (
        Ticket.objects.select_related("participation", "participation__event")
        .filter(
            participation__event_id=event_id,
            participation__person_id=user.person_id,
            participation__registration_method__in=(
                EventParticipation.RegistrationMethod.NATIVE,
                EventParticipation.RegistrationMethod.STAFF,
            ),
            is_current=True,
        )
        .first()
    )


def build_community_ticket_projection(*, event_id, user, now=None):
    """Build current ticket metadata without exposing credential material."""
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    now = now or timezone.now()
    participation_projection = build_community_participation_projection(
        event_id=event_id, user=user, now=now
    )
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None or participation_projection["participation"] is None:
        raise CommunityParticipationUnavailable
    ticket_projection = participation_projection["participation"]["ticket"]
    if ticket_projection is None:
        raise CommunityParticipationUnavailable
    return {
        "event": participation_projection["event"],
        "participation": {
            "status": participation_projection["participation"]["status"],
            "registration_lifecycle": participation_projection["participation"]["registration_lifecycle"],
            "registration_method": participation_projection["participation"]["registration_method"],
            "reconfirmation_required": participation_projection["participation"]["reconfirmation_required"],
            "reconfirmation_deadline": participation_projection["participation"]["reconfirmation_deadline"],
        },
        "ticket": ticket_projection,
    }


def render_community_ticket_qr(*, event_id, user, request=None, now=None):
    """Render the current owned ticket QR in memory after service revalidation."""
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    now = now or timezone.now()
    projection = build_community_ticket_projection(event_id=event_id, user=user, now=now)
    if not projection["ticket"]["effective_valid"]:
        raise PermissionDenied("The ticket is not currently valid.")
    ticket = _owned_current_ticket(event_id=event_id, user=user)
    if ticket is None:
        raise CommunityParticipationUnavailable
    return render_ticket_qr(
        ticket_public_id=ticket.public_id,
        actor=user,
        request=request,
        now=now,
        materialize_expiry=False,
    )
