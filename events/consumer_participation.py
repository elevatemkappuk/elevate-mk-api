"""Privacy-safe, owner-scoped Community participation projections."""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from community.services import is_community_eligible_user
from events.consumer_access import classify_event_lifecycle
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import (
    cancellation_action_eligibility,
    effective_registration_lifecycle,
    effective_registration_window,
    evaluate_native_registration_eligibility,
    evaluate_ticket_validity,
    registration_metrics,
    staff_rejoin_action_eligibility,
)
from memberships.models import Membership


class CommunityParticipationUnavailable(Exception):
    """The Event is not available in the caller's personal scope."""


def _registration_availability(*, event, config, now):
    if not getattr(settings, "EVENTS_NATIVE_REGISTRATION_ENABLED", False):
        return "DISABLED"
    if config is None or config.registration_method != EventRegistrationConfig.RegistrationMethod.NATIVE:
        return "NOT_CONFIGURED"
    if event.is_archived or event.status != Event.Status.SCHEDULED:
        return "EVENT_UNAVAILABLE"
    if config.is_paused:
        return "PAUSED"
    if event.start_at <= now:
        return "CLOSED"
    window = effective_registration_window(event=event, config=config)
    if window.opening_requires_publication and event.publication_status != Event.PublicationStatus.PUBLISHED:
        return "NOT_OPEN"
    if window.opening_at is not None and now < window.opening_at:
        return "NOT_OPEN"
    if now >= window.closing_at:
        return "CLOSED"
    if config.capacity is not None and registration_metrics(event_id=event.pk, now=now)["occupied_capacity"] >= config.capacity:
        return "FULL"
    return "AVAILABLE"


def _native_eligibility(*, person, user, membership, config, now):
    if config is None:
        return False
    return evaluate_native_registration_eligibility(
        person=person, user=user, membership=membership,
        policy=config.eligibility_policy, now=now,
    )["eligible"]


def _event_is_discoverable(*, event):
    return event.publication_status == Event.PublicationStatus.PUBLISHED and not event.is_archived and event.visibility != Event.Visibility.INVITATION_ONLY


def _ticket_projection(*, ticket, now, membership=None, policy=None, user=None):
    if ticket is None:
        return None, False
    validity = evaluate_ticket_validity(ticket=ticket, membership=membership, policy=policy, user=user, now=now)
    return {"reference": str(ticket.public_id), "status": ticket.status, "effective_valid": validity["valid"]}, validity["valid"]


def build_community_participation_projection(*, event_id, user, now=None):
    """Build a read-only projection; this function never persists lifecycle state."""
    now = now or timezone.now()
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    person = user.person
    membership = Membership.objects.filter(person_id=person.pk, status=Membership.Status.ACTIVE).first()
    event = Event.objects.select_related("registration_config").filter(pk=event_id).first()
    if event is None:
        raise CommunityParticipationUnavailable
    participation = EventParticipation.objects.filter(
        event_id=event.pk, person_id=person.pk,
        registration_method__in=(EventParticipation.RegistrationMethod.NATIVE, EventParticipation.RegistrationMethod.STAFF),
    ).select_related("event", "person").first()
    if participation is None and not _event_is_discoverable(event=event):
        raise CommunityParticipationUnavailable

    config = getattr(event, "registration_config", None)
    availability = _registration_availability(event=event, config=config, now=now)
    eligible = _native_eligibility(person=person, user=user, membership=membership, config=config, now=now)
    lifecycle = effective_registration_lifecycle(participation=participation, now=now) if participation else None
    current_ticket = Ticket.objects.filter(participation_id=participation.pk, is_current=True).first() if participation else None
    ticket, ticket_valid = _ticket_projection(ticket=current_ticket, now=now)

    can_join = participation is None and availability == "AVAILABLE" and eligible
    can_rejoin = can_cancel = can_reconfirm = False
    if participation is not None:
        if lifecycle in {
            EventParticipation.RegistrationLifecycle.CANCELLED,
            EventParticipation.RegistrationLifecycle.EXPIRED,
        } and availability == "AVAILABLE" and eligible:
            can_rejoin = staff_rejoin_action_eligibility(participation=participation, now=now)["allowed"]
        if lifecycle in {EventParticipation.RegistrationLifecycle.CONFIRMED, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION} and eligible:
            can_cancel = cancellation_action_eligibility(participation=participation, now=now)["ordinary_allowed"]
        can_reconfirm = (
            lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
            and participation.reconfirmation_deadline is not None and now < participation.reconfirmation_deadline
            and event.status == Event.Status.SCHEDULED and not event.is_archived and eligible
        )

    can_view_ticket = bool(ticket_valid)
    can_resend = False
    if can_view_ticket and person.primary_email:
        try:
            validate_email(person.primary_email)
            can_resend = True
        except ValidationError:
            pass
    return {
        "event": {
            "public_id": str(event.public_id), "name": event.name,
            "start_at": event.start_at, "end_at": event.end_at,
            "timezone": event.timezone, "format": event.format,
            "location": event.location_name or None, "status": event.status,
            "lifecycle": classify_event_lifecycle(event, now=now),
        },
        "participation_state": lifecycle or "NONE",
        "participation": None if participation is None else {
            "status": participation.status, "registration_lifecycle": lifecycle,
            "registration_method": participation.registration_method,
            "reconfirmation_required": lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            "reconfirmation_deadline": participation.reconfirmation_deadline if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION else None,
            "reconfirmation_version": participation.reconfirmation_version if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION else None,
            "ticket": ticket,
        },
        "registration": {"availability": availability},
        "actions": {
            "can_join": can_join, "can_cancel": can_cancel, "can_rejoin": can_rejoin,
            "can_reconfirm": can_reconfirm, "can_view_ticket": can_view_ticket,
            "can_download_ticket": can_view_ticket, "can_resend": can_resend,
        },
    }
