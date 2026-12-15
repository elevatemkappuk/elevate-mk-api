"""Privacy-safe, owner-scoped My Events projections."""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q, Prefetch
from django.utils import timezone

from community.services import is_community_eligible_user
from events.consumer_participation import _native_eligibility, _ticket_projection
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from events.registration_services import (
    cancellation_action_eligibility,
    effective_registration_lifecycle,
    effective_registration_window,
)
from memberships.models import Membership


CATEGORIES = frozenset(("upcoming", "past", "cancelled"))


def _effective_cancelled(participation, *, now):
    lifecycle = effective_registration_lifecycle(participation=participation, now=now)
    return lifecycle in {
        EventParticipation.RegistrationLifecycle.CANCELLED,
        EventParticipation.RegistrationLifecycle.EXPIRED,
    } or (
        lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        and participation.reconfirmation_deadline is not None
        and now >= participation.reconfirmation_deadline
    )


def _category_q(category, *, now):
    active = Q(
        registration_lifecycle__in=(
            EventParticipation.RegistrationLifecycle.CONFIRMED,
            EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        )
    )
    overdue = Q(
        registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        reconfirmation_deadline__isnull=False,
        reconfirmation_deadline__lte=now,
    )
    cancelled_participation = Q(
        registration_lifecycle__in=(
            EventParticipation.RegistrationLifecycle.CANCELLED,
            EventParticipation.RegistrationLifecycle.EXPIRED,
        )
    ) | overdue
    event_cancelled_past = Q(event__status=Event.Status.CANCELLED, event__start_at__lte=now)
    event_cancelled_upcoming = Q(event__status=Event.Status.CANCELLED, event__start_at__gt=now)
    if category == "cancelled":
        return cancelled_participation | event_cancelled_past
    if category == "upcoming":
        return (
            (active & ~overdue & (Q(event__start_at__gt=now) | event_cancelled_upcoming))
            & ~cancelled_participation
        )
    if category == "past":
        past_event = Q(event__end_at__isnull=False, event__end_at__lte=now) | Q(event__end_at__isnull=True, event__start_at__lte=now)
        return active & ~overdue & past_event & ~event_cancelled_past & ~event_cancelled_upcoming
    raise ValidationError({"category": "Category must be upcoming, past or cancelled."})


def _availability(*, event, config, occupied, now):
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
    if config.capacity is not None and occupied >= config.capacity:
        return "FULL"
    return "AVAILABLE"


def _my_event_lifecycle(event, *, now):
    if event.start_at > now:
        return "upcoming"
    if event.end_at is None or event.end_at <= now:
        return "past"
    return "ongoing"


def _action_projection(*, event, config, participation, lifecycle, ticket_valid, eligible, availability, category, now):
    can_cancel = False
    if lifecycle in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    } and eligible:
        can_cancel = cancellation_action_eligibility(participation=participation, now=now)["ordinary_allowed"]
        if event.start_at <= now:
            can_cancel = False
    can_reconfirm = (
        lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        and participation.reconfirmation_deadline is not None
        and now < participation.reconfirmation_deadline
        and eligible
        and event.status == Event.Status.SCHEDULED
        and not event.is_archived
    )
    can_rejoin = (
        lifecycle in {EventParticipation.RegistrationLifecycle.CANCELLED, EventParticipation.RegistrationLifecycle.EXPIRED}
        and availability == "AVAILABLE"
        and eligible
        and category == "cancelled"
    )
    if category != "upcoming":
        ticket_valid = False
        can_cancel = False
        can_reconfirm = False
        can_rejoin = False
    return {
        "can_join": False,
        "can_cancel": can_cancel,
        "can_rejoin": can_rejoin,
        "can_reconfirm": can_reconfirm,
        "can_view_ticket": bool(ticket_valid),
        "can_download_ticket": False,
        "can_resend": False,
    }


def build_my_events_projection(*, user, category="upcoming", page=1, page_size=20, now=None):
    now = now or timezone.now()
    if not is_community_eligible_user(user):
        raise PermissionDenied("Community access is unavailable.")
    if category not in CATEGORIES:
        raise ValidationError({"category": "Category must be upcoming, past or cancelled."})
    page_size = min(max(int(page_size), 1), 50)
    page = max(int(page), 1)
    base = EventParticipation.objects.filter(
        person_id=user.person_id,
        registration_method__in=(EventParticipation.RegistrationMethod.NATIVE, EventParticipation.RegistrationMethod.STAFF),
    ).select_related("event", "event__registration_config").prefetch_related(
        # Never select credential columns for a My Events read.
        Prefetch(
            "tickets",
            queryset=Ticket.objects.filter(is_current=True).select_related("participation__event", "participation__person").only(
                "id", "participation_id", "public_id", "status", "is_current", "revoked_at", "replaced_at", "created_at",
                "participation__id", "participation__event__id", "participation__event__status", "participation__event__is_archived",
                "participation__person__id", "participation__person__archived_at",
            ),
            to_attr="current_tickets",
        )
    ).filter(_category_q(category, now=now)).order_by("event__start_at", "event_id", "pk")
    total = base.count()
    rows = list(base[(page - 1) * page_size:page * page_size])
    event_ids = [row.event_id for row in rows]
    occupied = {
        item["event_id"]: item["count"]
        for item in EventParticipation.objects.filter(
            event_id__in=event_ids,
        ).filter(
            Q(registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED)
            | Q(
                registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
                reconfirmation_deadline__gt=now,
            )
        ).values("event_id").annotate(count=Count("id"))
    }
    membership = Membership.objects.filter(person_id=user.person_id).first()
    results = []
    for participation in rows:
        event = participation.event
        config = getattr(event, "registration_config", None)
        lifecycle = effective_registration_lifecycle(participation=participation, now=now)
        current_tickets = getattr(participation, "current_tickets", None) or []
        ticket_model = current_tickets[0] if current_tickets else None
        ticket, ticket_valid = _ticket_projection(
            ticket=ticket_model, now=now, membership=membership,
            policy=config.eligibility_policy if config is not None else None,
            user=user,
        )
        eligible = _native_eligibility(person=user.person, user=user, membership=membership, config=config, now=now)
        availability = _availability(event=event, config=config, occupied=occupied.get(event.pk, 0), now=now)
        results.append({
            "category": category,
            "event": {
                "public_id": str(event.public_id),
                "name": event.name,
                "start_at": event.start_at,
                "end_at": event.end_at,
                "timezone": event.timezone,
                "format": event.format,
                "location": event.location_name or None,
                "status": event.status,
                "lifecycle": _my_event_lifecycle(event, now=now),
            },
            "participation_state": lifecycle,
            "participation": {
                "status": participation.status,
                "registration_lifecycle": lifecycle,
                "registration_method": participation.registration_method,
                "reconfirmation_required": lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
                "reconfirmation_deadline": participation.reconfirmation_deadline if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION else None,
                "reconfirmation_version": participation.reconfirmation_version if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION else None,
                "ticket": ticket,
            },
            "registration": {"availability": availability},
            "actions": _action_projection(
                event=event, config=config, participation=participation,
                lifecycle=lifecycle, ticket_valid=ticket_valid, eligible=eligible,
                availability=availability, category=category, now=now,
            ),
        })
    return {"count": total, "page": page, "page_size": page_size, "results": results}
