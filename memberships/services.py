from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from audit.services import record_audit_event, record_authorization_denial
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from memberships.models import Membership
from notifications.event_notifications import enqueue_event_notification
from notifications.models import TransactionalEmailJob
from people.models import Person
from staff_access.models import StaffRole
from staff_access.permissions import user_has_any_active_staff_role


class MembershipEndingConflict(Exception):
    """A governed Membership-ending operation cannot be applied."""


def _require_membership_ending_authority(*, actor, request=None):
    if not user_has_any_active_staff_role(
        actor,
        allowed_role_codes=(StaffRole.CRM_ADMIN, StaffRole.CRM_MANAGER),
    ):
        record_authorization_denial(
            actor=actor,
            request=request,
            entity_type="Membership",
            operation="end_membership",
        )
        raise MembershipEndingConflict("You do not have authority to end Memberships.")


def _audit_request_kwargs(request):
    if request is None:
        return {}
    return {
        "request_id": request.headers.get("X-Request-ID") or request.META.get("HTTP_X_REQUEST_ID"),
        "ip_address": request.META.get("REMOTE_ADDR"),
    }


def _lock_membership_subjects(*, person_ids):
    """Acquire User -> Person -> Membership locks in deterministic order."""
    people = list(Person.objects.filter(pk__in=person_ids).order_by("pk"))
    if len(people) != len(set(person_ids)):
        raise MembershipEndingConflict("The requested Person does not exist.")
    if any(person.record_type != Person.RecordType.COMMUNITY for person in people):
        raise MembershipEndingConflict("Only Community Persons may have Memberships ended.")

    list(User.objects.select_for_update().filter(person_id__in=person_ids).order_by("pk"))
    locked_people = list(Person.objects.select_for_update().filter(pk__in=person_ids).order_by("pk"))
    memberships = list(Membership.objects.select_for_update().filter(person_id__in=person_ids).order_by("pk"))
    membership_by_person = {membership.person_id: membership for membership in memberships}
    for person in locked_people:
        membership = membership_by_person.get(person.pk)
        if membership is None or membership.status != Membership.Status.ACTIVE:
            raise MembershipEndingConflict("There is no eligible active membership to end for this person.")
        if person.archived_at is not None:
            raise MembershipEndingConflict("Archived people cannot receive membership lifecycle changes.")
    return locked_people, membership_by_person


def _cancel_membership_ineligible_participations(*, person_ids, membership_by_person, actor, request, ended_at):
    """Cancel eligible native participation while Event rows are held locked."""
    from events.registration_services import (
        _invalidate_ticket,
        evaluate_policy_membership_eligibility,
    )

    candidates = list(
        EventParticipation.objects.filter(
            person_id__in=person_ids,
            registration_method__in=[
                EventParticipation.RegistrationMethod.NATIVE,
                EventParticipation.RegistrationMethod.STAFF,
            ],
            registration_lifecycle__in=[
                EventParticipation.RegistrationLifecycle.CONFIRMED,
                EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            ],
        ).order_by("event_id", "pk")
    )
    if not candidates:
        return []

    event_ids = sorted({participation.event_id for participation in candidates})
    events = {
        event.pk: event
        for event in Event.objects.select_for_update().filter(pk__in=event_ids).order_by("pk")
    }
    configs = {
        config.event_id: config
        for config in EventRegistrationConfig.objects.select_for_update().filter(event_id__in=event_ids).order_by("pk")
    }
    participation_ids = [participation.pk for participation in candidates]
    locked_participations = {
        participation.pk: participation
        for participation in EventParticipation.objects.select_for_update().filter(pk__in=participation_ids).order_by("pk")
    }
    tickets = {
        ticket.participation_id: ticket
        for ticket in Ticket.objects.select_for_update().filter(
            participation_id__in=participation_ids,
            is_current=True,
        ).order_by("pk")
    }
    existing_cancellation_jobs = {
        (job.participation_id, job.resource_version)
        for job in TransactionalEmailJob.objects.select_for_update().filter(
            participation_id__in=participation_ids,
        ).order_by("pk")
        if job.notification_kind == "REGISTRATION_CANCELLED"
    }

    affected = []
    for candidate in candidates:
        participation = locked_participations[candidate.pk]
        if (
            participation.registration_method not in {
                EventParticipation.RegistrationMethod.NATIVE,
                EventParticipation.RegistrationMethod.STAFF,
            }
            or participation.registration_lifecycle not in {
                EventParticipation.RegistrationLifecycle.CONFIRMED,
                EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            }
            or participation.status == EventParticipation.Status.CANCELLED
        ):
            continue
        event = events[participation.event_id]
        config = configs.get(event.pk)
        membership = membership_by_person[participation.person_id]
        eligibility = evaluate_policy_membership_eligibility(
            membership=membership,
            policy=config.eligibility_policy if config is not None else None,
        )
        if eligibility["eligible"]:
            continue

        ticket = tickets.get(participation.pk)
        _invalidate_ticket(
            ticket=ticket,
            actor=actor,
            participation=participation,
            request=request,
            reason="membership_ended",
        )
        participation.status = EventParticipation.Status.CANCELLED
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
        participation.registration_lifecycle_changed_at = timezone.now()
        participation.registration_version += 1
        participation.reconfirmation_deadline = None
        participation.save(update_fields=[
            "status",
            "registration_lifecycle",
            "registration_lifecycle_changed_at",
            "registration_version",
            "reconfirmation_deadline",
            "updated_at",
        ])
        record_audit_event(
            action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED,
            actor_user=actor,
            entity_type="EventParticipation",
            entity_id=participation.pk,
            changes={"registration_lifecycle": {"from": candidate.registration_lifecycle, "to": participation.registration_lifecycle}},
            metadata={"reason": "membership_ended", "membership_ended_at": ended_at.isoformat(), "capacity_released": True},
            subject_person=participation.person_id,
            **_audit_request_kwargs(request),
        )
        cancellation_job_key = (participation.pk, participation.registration_version)
        if cancellation_job_key not in existing_cancellation_jobs:
            enqueue_event_notification(participation=participation, kind="REGISTRATION_CANCELLED")
            existing_cancellation_jobs.add(cancellation_job_key)
        affected.append(participation)
    return affected


def _end_memberships_transaction(*, person_ids, ended_at, actor, request=None):
    """Apply governed Membership and members-only Event consequences atomically."""
    person_ids = sorted({int(person_id) for person_id in person_ids})
    if not person_ids:
        raise MembershipEndingConflict("At least one Person is required.")
    people, membership_by_person = _lock_membership_subjects(person_ids=person_ids)
    for membership in membership_by_person.values():
        membership.status = Membership.Status.FORMER
        membership.ended_at = ended_at
        try:
            membership.full_clean()
        except ValidationError:
            raise
        membership.save(update_fields=["status", "ended_at", "updated_at"])
        record_audit_event(
            action=AuditEvent.Action.MEMBERSHIP_ENDED,
            actor_user=actor,
            entity_type="Membership",
            entity_id=membership.pk,
            changes={
                "status": {"from": Membership.Status.ACTIVE, "to": Membership.Status.FORMER},
                "ended_at": {"from": None, "to": ended_at.isoformat()},
            },
            metadata={"person_id": str(membership.person_id)},
            subject_person=membership.person_id,
            **_audit_request_kwargs(request),
        )
    affected = _cancel_membership_ineligible_participations(
        person_ids=[person.pk for person in people],
        membership_by_person=membership_by_person,
        actor=actor,
        request=request,
        ended_at=ended_at,
    )
    return list(membership_by_person.values()), affected


def end_memberships(*, person_ids, ended_at, actor, request=None):
    """Authorize, then atomically end Memberships and apply Event consequences."""
    _require_membership_ending_authority(actor=actor, request=request)
    with transaction.atomic():
        return _end_memberships_transaction(
            person_ids=person_ids,
            ended_at=ended_at,
            actor=actor,
            request=request,
        )


def end_membership(*, person_id, ended_at, actor, request=None):
    """Single-Person governed entry point used by the Staff CRM API."""
    memberships, _affected = end_memberships(
        person_ids=[person_id],
        ended_at=ended_at,
        actor=actor,
        request=request,
    )
    return memberships[0]
