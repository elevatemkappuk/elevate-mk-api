"""Authoritative Phase 3C registration and ticket lifecycle services.

This module is intentionally service-only. No HTTP endpoint, QR scanning,
notification delivery or historical conversion is activated by Phase 3D.1.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as datetime_timezone
import hashlib
import json
from uuid import uuid4

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User
from audit.models import AuditEvent
from audit.services import record_audit_event, record_authorization_denial
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket
from memberships.models import Membership
from people.models import Person
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability
from events.credentials import CredentialInfrastructureUnavailable, SecureTicketCredentialService, credential_digest
from notifications.event_notifications import enqueue_event_notification
from notifications.models import TransactionalEmailJob


RECONFIRMATION_WINDOW = timedelta(hours=48)
NATIVE_REGISTRATION_DISABLED = "Native registration is not active."
ELIGIBILITY_IMPACT_TOKEN_SALT = "events.eligibility-impact-confirmation-v1"
ELIGIBILITY_IMPACT_TOKEN_MAX_AGE = 900
SUPPORTED_ELIGIBILITY_POLICY_KEYS = frozenset({
    "require_community_access",
    "require_active_membership",
    "require_usable_email",
})


@dataclass(frozen=True)
class TicketCredential:
    credential_digest: str
    credential_ciphertext: bytes
    credential_nonce: bytes
    credential_key_version: str
    credential: str | None = None


@dataclass(frozen=True)
class EffectiveRegistrationWindow:
    """Effective registration cutoffs without materializing nullable defaults."""

    opening_at: datetime | None
    closing_at: datetime
    cancellation_deadline: datetime
    opening_requires_publication: bool


def effective_registration_window(*, event, config):
    """Resolve nullable registration dates against the Event lifecycle.

    Event datetimes are stored as timezone-aware instants. The Event timezone is
    used when those values are entered and displayed; comparisons remain in the
    aware representation to avoid DST or local-time shifts.
    """
    if config is None:
        return None
    event_start = event.start_at
    return EffectiveRegistrationWindow(
        opening_at=config.registration_open_at,
        closing_at=min(config.registration_close_at or event_start, event_start),
        cancellation_deadline=min(config.cancellation_deadline or event_start, event_start),
        opening_requires_publication=config.registration_open_at is None,
    )


def _require_capability(actor, capability, request=None, *, entity_type="EventParticipation", entity_id=None, operation="capability_check"):
    if actor is None or not user_has_capability(actor, capability, request=request):
        # HTTP views retain their established boundary-level denial audit. For
        # direct service callers there is no view boundary, so record one
        # centrally without fabricating request provenance.
        if request is None:
            record_authorization_denial(
                actor=actor,
                entity_type=entity_type,
                entity_id=entity_id,
                operation=operation,
            )
        raise PermissionDenied("The required Events capability is not available.")


def _require_justification(justification):
    value = (justification or "").strip()
    if not value:
        raise ValidationError({"justification": "A justification is required."})
    if not any(character.isalnum() for character in value):
        raise ValidationError({"justification": "A justification must include at least one letter or number."})
    if len(value) > 4000:
        raise ValidationError({"justification": "The justification must be 4,000 characters or fewer."})
    return value


def _normalized_override_value(value):
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        return value.astimezone(datetime_timezone.utc)
    return value


def _audit_value(value):
    """Return a stable JSON-safe audit value without exposing sensitive material."""
    return value.isoformat() if hasattr(value, "isoformat") else value


def _capacity_reservation_units(lifecycle):
    """Mirror the derived capacity model: one active reservation per active participation."""
    return int(lifecycle in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    })


def _audit(*, action, actor, participation=None, event=None, metadata=None, request=None):
    subject = participation.person if participation is not None else None
    entity = participation or event
    entity_type = "EventParticipation" if participation is not None else "Event"
    entity_id = entity.pk if entity is not None else None
    request_id = None
    ip_address = None
    if request is not None:
        request_id = request.headers.get("X-Request-ID") or request.META.get("HTTP_X_REQUEST_ID")
        ip_address = request.META.get("REMOTE_ADDR")
    record_audit_event(
        action=action,
        actor_user=actor,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=metadata or {},
        subject_person=subject,
        request_id=request_id,
        ip_address=ip_address,
    )


def _lock_subject(*, person_id, user_id=None):
    """Lock identity in User -> Person -> Membership order and re-read state."""
    user = None
    if user_id is not None:
        user = User.objects.select_for_update().select_related(None).get(pk=user_id)
        person_id = user.person_id
    person = Person.objects.select_for_update().get(pk=person_id)
    membership = Membership.objects.select_for_update().filter(person_id=person.pk).first()
    if user is not None:
        user.refresh_from_db(fields=["is_active", "account_lifecycle_state", "auth_version", "person_id"])
    return user, person, membership


def _lock_event_context(*, event_id, person_id, now=None):
    now = now or timezone.now()
    event = Event.objects.select_for_update().get(pk=event_id)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    participation = EventParticipation.objects.select_for_update().filter(event_id=event.pk, person_id=person_id).first()
    ticket = None
    if participation is not None:
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        if _participation_expired(participation=participation, now=now):
            _expire_participation_locked(participation=participation, ticket=ticket, actor=None, now=now)
            ticket = None
    return event, config, participation, ticket


def _materialize_due_event_expiry_locked(*, event, actor=None, request=None, now=None, exclude_participation_id=None):
    """Materialize all due reservations while the Event row is locked.

    Registration mutations must release expired reservations before capacity is
    evaluated.  This keeps expiry persistence transactional without making GET
    projections mutate state.
    """
    now = now or timezone.now()
    due = EventParticipation.objects.select_for_update().filter(
        event_id=event.pk,
        registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        reconfirmation_deadline__isnull=False,
        reconfirmation_deadline__lte=now,
    ).order_by("pk")
    if exclude_participation_id is not None:
        due = due.exclude(pk=exclude_participation_id)
    for participation in due:
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)


def _participation_expired(*, participation, now):
    return (
        participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
        and participation.reconfirmation_deadline is not None
        and now >= participation.reconfirmation_deadline
    ) or (
        participation.registration_expires_at is not None
        and now >= participation.registration_expires_at
        and participation.registration_lifecycle not in {
            EventParticipation.RegistrationLifecycle.CANCELLED,
            EventParticipation.RegistrationLifecycle.EXPIRED,
        }
    )


def evaluate_policy_membership_eligibility(*, membership, policy=None, now=None):
    """Evaluate only the Event-policy Membership requirement.

    Community access, account state, Person state, and email usability are
    intentionally evaluated by their owning predicates.  This helper keeps
    the Event-specific Membership rule reusable for existing registrations,
    tickets, owner actions, and notification workers without turning ticket
    validity into an unconditional membership check.
    """
    now = now or timezone.now()
    policy = policy or {}
    if not isinstance(policy, dict):
        raise ValidationError({"eligibility_policy": "Eligibility policy must be an object."})
    if policy.get("require_active_membership", False) and (
        membership is None or membership.status != Membership.Status.ACTIVE
    ):
        return {
            "eligible": False,
            "reasons": ("ACTIVE_MEMBERSHIP_REQUIRED",),
            "evaluated_at": now,
        }
    return {"eligible": True, "reasons": (), "evaluated_at": now}


def evaluate_event_membership_eligibility(*, participation, membership=None, policy=None, now=None):
    """Evaluate the current Event policy against an existing participation."""
    now = now or timezone.now()
    if policy is None:
        event_id = getattr(participation, "event_id", None)
        config = (
            EventRegistrationConfig.objects.filter(event_id=event_id).first()
            if event_id is not None
            else None
        )
        policy = config.eligibility_policy if config is not None else None
    if membership is None and getattr(participation, "event_id", None) is not None:
        membership = Membership.objects.filter(person_id=participation.person_id).first()
    return evaluate_policy_membership_eligibility(membership=membership, policy=policy, now=now)


def _owner_event_eligibility_error(*, participation, actor, membership=None, policy=None, now=None):
    """Return a safe owner denial reason for personal Event operations."""
    if actor is None or getattr(actor, "person_id", None) != participation.person_id:
        return None
    if not actor.is_active or actor.account_lifecycle_state != User.AccountLifecycleState.ACTIVE:
        return "ACCOUNT_INACTIVE"
    if participation.person.archived_at is not None:
        return "PERSON_ARCHIVED"
    if not evaluate_event_membership_eligibility(
        participation=participation,
        membership=membership,
        policy=policy,
        now=now,
    )["eligible"]:
        return "ACTIVE_MEMBERSHIP_REQUIRED"
    return None


def _raise_owner_event_denial(*, participation, actor, request=None, operation):
    record_authorization_denial(
        actor=actor,
        request=request,
        entity_type="EventParticipation",
        entity_id=participation.pk,
        operation=operation,
    )
    raise PermissionDenied("The authenticated account is not eligible for this Event operation.")


def evaluate_native_registration_eligibility(*, person, user, membership, policy=None, now=None):
    """Centralized, backend-authoritative eligibility projection."""
    now = now or timezone.now()
    reasons = []
    policy = policy or {}
    if not isinstance(policy, dict):
        raise ValidationError({"eligibility_policy": "Eligibility policy must be an object."})
    supported_policy = {"require_community_access", "require_active_membership", "require_usable_email"}
    unknown_policy = set(policy).difference(supported_policy)
    if unknown_policy:
        raise ValidationError({"eligibility_policy": f"Unsupported eligibility rule(s): {', '.join(sorted(unknown_policy))}."})
    if person.record_type != Person.RecordType.COMMUNITY:
        reasons.append("PERSON_TYPE")
    if person.archived_at is not None:
        reasons.append("PERSON_ARCHIVED")
    if policy.get("require_community_access", False) and user is None:
        reasons.append("COMMUNITY_ACCESS_REQUIRED")
    elif user is not None:
        if not user.is_active or user.account_lifecycle_state != User.AccountLifecycleState.ACTIVE:
            reasons.append("ACCOUNT_INACTIVE")
        if user.person_id != person.pk:
            reasons.append("IDENTITY_MISMATCH")
    membership_eligibility = evaluate_policy_membership_eligibility(
        membership=membership,
        policy=policy,
        now=now,
    )
    reasons.extend(membership_eligibility["reasons"])
    if policy.get("require_usable_email", False) and not person.primary_email:
        reasons.append("USABLE_EMAIL_REQUIRED")
    elif policy.get("require_usable_email", False):
        try:
            validate_email(person.primary_email)
        except ValidationError:
            reasons.append("USABLE_EMAIL_REQUIRED")
    return {"eligible": not reasons, "reasons": tuple(reasons), "evaluated_at": now}


def effective_registration_lifecycle(*, participation, now=None):
    """Return the read-only lifecycle projection without mutating on GET.

    Event cancellation is an effective lifecycle boundary for every retained
    participation.  The stored registration lifecycle remains historical, but
    consumers must not present reconfirmation or other active participation
    affordances after the Event has been cancelled.
    """
    now = now or timezone.now()
    if participation.event.status == Event.Status.CANCELLED:
        return EventParticipation.RegistrationLifecycle.CANCELLED
    if _participation_expired(participation=participation, now=now):
        return EventParticipation.RegistrationLifecycle.EXPIRED
    return participation.registration_lifecycle


def staff_registration_eligibility(*, participation, now=None):
    """Project whether Add Participant may create a new staff registration."""
    if participation is None:
        return {"allowed": True, "lifecycle": None, "message": None}
    lifecycle = effective_registration_lifecycle(participation=participation, now=now)
    if lifecycle == EventParticipation.RegistrationLifecycle.CONFIRMED:
        return {
            "allowed": False,
            "lifecycle": lifecycle,
            "message": "Already registered. This person already has a confirmed registration for this Event.",
        }
    if lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
        return {
            "allowed": False,
            "lifecycle": lifecycle,
            "message": "This person has a pending reconfirmation. Use the existing reconfirmation workflow.",
        }
    return {"allowed": True, "lifecycle": lifecycle, "message": None}


def staff_rejoin_action_eligibility(*, participation, now=None):
    """Project whether an eligible owner may rejoin a cancelled participation.

    The projection evaluates the real Person record and deliberately does not
    depend on contact fields included in a privacy-filtered response.
    """
    now = now or timezone.now()
    lifecycle = effective_registration_lifecycle(participation=participation, now=now)
    if lifecycle not in {
        EventParticipation.RegistrationLifecycle.CANCELLED,
        EventParticipation.RegistrationLifecycle.EXPIRED,
    }:
        return {"allowed": False, "message": None}
    if participation.event.status == Event.Status.CANCELLED or participation.event.is_archived:
        return {"allowed": False, "message": None}
    try:
        config = participation.event.registration_config
    except EventRegistrationConfig.DoesNotExist:
        return {"allowed": False, "message": "Registration is not currently available for rejoining."}
    try:
        validate_registration_config(event=participation.event, config=config, now=now)
    except ValidationError as exc:
        detail = exc.message_dict if hasattr(exc, "message_dict") else {}
        message = next(iter(detail.values()), "Registration is not currently available for rejoining.")
        if isinstance(message, list):
            message = message[0]
        return {"allowed": False, "message": str(message)}
    try:
        validate_contact_email(person=participation.person)
    except ValidationError:
        return {"allowed": False, "message": "A usable email address is required before rejoining this Event."}
    if config.capacity is not None and registration_metrics(event_id=participation.event_id, now=now)["occupied_capacity"] >= config.capacity:
        return {"allowed": False, "message": "This event is fully booked."}
    return {"allowed": True, "message": None}


def staff_reconfirmation_action_eligibility(*, participation, now=None):
    """Project whether staff may reconfirm this Contact without exposing identity state."""
    now = now or timezone.now()
    lifecycle = effective_registration_lifecycle(participation=participation, now=now)
    if lifecycle != EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
        return {"allowed": False, "message": None}
    if participation.event.status == Event.Status.CANCELLED or participation.event.is_archived:
        return {"allowed": False, "message": None}
    if participation.reconfirmation_deadline is None or now >= participation.reconfirmation_deadline:
        return {"allowed": False, "message": None}
    try:
        linked_user = participation.person.user
    except User.DoesNotExist:
        linked_user = None
    if linked_user is not None:
        return {"allowed": False, "message": "This participant must reconfirm through Community."}
    try:
        validate_contact_email(person=participation.person)
    except ValidationError:
        return {"allowed": False, "message": "A usable email address is required before staff can reconfirm this participant."}
    return {"allowed": True, "message": None}


def cancellation_action_eligibility(*, participation, now=None):
    """Project ordinary versus explicit cancellation-override availability."""
    now = now or timezone.now()
    lifecycle = effective_registration_lifecycle(participation=participation, now=now)
    if lifecycle in {None, EventParticipation.RegistrationLifecycle.CANCELLED, EventParticipation.RegistrationLifecycle.EXPIRED}:
        return {"ordinary_allowed": False, "override_available": False, "message": None}
    if participation.event.status == Event.Status.CANCELLED or participation.event.is_archived:
        return {"ordinary_allowed": False, "override_available": False, "message": None}
    try:
        config = participation.event.registration_config
    except EventRegistrationConfig.DoesNotExist:
        config = None
    window = effective_registration_window(event=participation.event, config=config)
    if window is not None and now >= window.cancellation_deadline:
        if now >= participation.event.start_at:
            return {"ordinary_allowed": False, "override_available": False, "message": "Cancellation is unavailable after the Event has started."}
        return {"ordinary_allowed": False, "override_available": True, "message": "The cancellation deadline has passed. An authorized administrative override is required."}
    return {"ordinary_allowed": True, "override_available": False, "message": None}


def validate_registration_config(*, event, config, now=None):
    now = now or timezone.now()
    if config is None:
        raise ValidationError({"registration": "Registration is not configured for this Event."})
    if config.registration_method != EventRegistrationConfig.RegistrationMethod.NATIVE:
        raise ValidationError({"registration_method": "Native registration is not configured for this Event."})
    if config.is_paused:
        raise ValidationError({"registration": "Registration is paused."})
    if event.status != Event.Status.SCHEDULED or event.is_archived:
        raise ValidationError({"event": "Registration is unavailable for this Event state."})
    if event.start_at <= now:
        raise ValidationError({"registration": "Registration is unavailable after the Event has started."})
    window = effective_registration_window(event=event, config=config)
    if window.opening_requires_publication:
        if event.publication_status != Event.PublicationStatus.PUBLISHED:
            raise ValidationError({"registration": "Registration has not opened."})
    elif now < window.opening_at:
        raise ValidationError({"registration": "Registration has not opened."})
    if now >= window.closing_at:
        raise ValidationError({"registration": "Registration has closed."})
    return config


def validate_contact_email(*, person):
    if not person.primary_email:
        raise ValidationError({"email": "A usable email address is required before registration."})
    try:
        validate_email(person.primary_email)
    except ValidationError as exc:
        raise ValidationError({"email": "A usable email address is required before registration."}) from exc
    return person.primary_email.strip().lower()


def _normalize_eligibility_policy(policy):
    if not isinstance(policy, dict):
        raise ValidationError({"eligibility_policy": "Eligibility policy must be an object."})
    unknown = set(policy).difference(SUPPORTED_ELIGIBILITY_POLICY_KEYS)
    if unknown:
        raise ValidationError({"eligibility_policy": f"Unsupported eligibility rule(s): {', '.join(sorted(unknown))}."})
    if any(not isinstance(value, bool) for value in policy.values()):
        raise ValidationError({"eligibility_policy": "Eligibility policy values must be boolean."})
    return {key: policy[key] for key in sorted(policy)}


def _policy_participation_queryset(*, event_id):
    return EventParticipation.objects.filter(
        event_id=event_id,
        registration_method__in=(
            EventParticipation.RegistrationMethod.NATIVE,
            EventParticipation.RegistrationMethod.STAFF,
        ),
        registration_lifecycle__in=(
            EventParticipation.RegistrationLifecycle.CONFIRMED,
            EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        ),
    ).select_related("person").order_by("pk")


def _policy_participation_state(*, participation, policy, now, user=None, membership=None):
    if participation.registration_lifecycle not in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    }:
        return None
    if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION and (
        participation.reconfirmation_deadline is not None and now >= participation.reconfirmation_deadline
    ):
        return None
    if user is None:
        user = User.objects.filter(person_id=participation.person_id).first()
    if membership is None:
        membership = Membership.objects.filter(person_id=participation.person_id).first()
    # Staff-created registrations are governed native participation, but they
    # may intentionally belong to Contacts without Community accounts.  The
    # staff registration workflow does not require Community access, so impact
    # evaluation must not treat that existing participation as already
    # ineligible under the current policy.  Event-specific Membership and
    # other policy rules remain authoritative.
    evaluation_policy = dict(policy or {})
    if participation.registration_method == EventParticipation.RegistrationMethod.STAFF:
        evaluation_policy["require_community_access"] = False
    eligibility = evaluate_native_registration_eligibility(
        person=participation.person,
        user=user,
        membership=membership,
        policy=evaluation_policy,
        now=now,
    )
    if participation.registration_method == EventParticipation.RegistrationMethod.STAFF and "PERSON_TYPE" in eligibility["reasons"]:
        eligibility = {**eligibility, "reasons": tuple(reason for reason in eligibility["reasons"] if reason != "PERSON_TYPE")}
        eligibility["eligible"] = not eligibility["reasons"]
    return eligibility


def _eligibility_impact_entries(*, event_id, current_policy, proposed_policy, now=None, participations=None, users=None, memberships=None, tickets=None):
    now = now or timezone.now()
    current_policy = _normalize_eligibility_policy(current_policy or {})
    proposed_policy = _normalize_eligibility_policy(proposed_policy or {})
    participations = list(participations if participations is not None else _policy_participation_queryset(event_id=event_id))
    users = users or {}
    memberships = memberships or {}
    tickets = tickets or {}
    entries = []
    for participation in participations:
        current = _policy_participation_state(
            participation=participation,
            policy=current_policy,
            now=now,
            user=users.get(participation.person_id),
            membership=memberships.get(participation.person_id),
        )
        proposed = _policy_participation_state(
            participation=participation,
            policy=proposed_policy,
            now=now,
            user=users.get(participation.person_id),
            membership=memberships.get(participation.person_id),
        )
        if current is None or proposed is None or not current["eligible"] or proposed["eligible"]:
            continue
        ticket = tickets.get(participation.pk)
        entries.append({
            "participation_id": participation.pk,
            "registration_version": participation.registration_version,
            "reconfirmation_version": participation.reconfirmation_version,
            "ticket_id": ticket.pk if ticket is not None else None,
            "reasons": list(proposed["reasons"]),
        })
    return entries


def _impact_token_payload(*, actor, event, config, proposed_policy, entries, now):
    return {
        "purpose": "eligibility-impact-confirmation",
        "actor_binding": _impact_actor_binding(actor),
        "event_id": event.pk,
        "config_id": config.pk,
        "revision": config.revision,
        "policy": _normalize_eligibility_policy(proposed_policy),
        "impact_digest": _impact_digest(entries),
        "affected_count": len(entries),
        "issued_at": int(now.timestamp()),
    }


def _impact_actor_binding(actor):
    return hashlib.sha256(f"eligibility-impact:{settings.SECRET_KEY}:{actor.pk}".encode("utf-8")).hexdigest()


def _load_impact_token(*, token, actor, event, config, proposed_policy):
    try:
        payload = signing.loads(token, salt=ELIGIBILITY_IMPACT_TOKEN_SALT, max_age=ELIGIBILITY_IMPACT_TOKEN_MAX_AGE)
    except signing.SignatureExpired as exc:
        raise ValidationError({"eligibility_impact": "The eligibility impact preview has expired."}) from exc
    except signing.BadSignature as exc:
        raise ValidationError({"eligibility_impact": "The eligibility impact confirmation token is invalid."}) from exc
    if not isinstance(payload, dict):
        raise ValidationError({"eligibility_impact": "The eligibility impact confirmation token is invalid."})
    if (
        payload.get("purpose") != "eligibility-impact-confirmation"
        or payload.get("actor_binding") != _impact_actor_binding(actor)
        or payload.get("event_id") != event.pk
        or payload.get("config_id") != config.pk
        or payload.get("revision") != config.revision
        or payload.get("policy") != _normalize_eligibility_policy(proposed_policy)
    ):
        raise ValidationError({"eligibility_impact": "The eligibility impact preview is stale or does not match this request."})
    return payload


def _impact_entry_key(entry):
    return (
        entry["participation_id"],
        entry["registration_version"],
        entry["reconfirmation_version"],
        entry["ticket_id"],
    )


def _impact_digest(entries):
    canonical = [_impact_entry_key(entry) for entry in entries]
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def preview_eligibility_policy_impact(*, event_id, actor, expected_revision, eligibility_policy, request=None, now=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request, entity_type="Event", entity_id=event_id, operation="eligibility_impact_preview")
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request=request, entity_type="Event", entity_id=event_id, operation="eligibility_impact_preview")
    now = now or timezone.now()
    proposed_policy = _normalize_eligibility_policy(eligibility_policy)
    event = Event.objects.get(pk=event_id)
    config = EventRegistrationConfig.objects.filter(event_id=event.pk).first()
    if config is None:
        raise ValidationError({"configuration": "Registration settings are not configured for this Event."})
    if int(expected_revision) != config.revision:
        raise ValidationError({"revision": "The registration configuration changed; refresh and retry."})
    participations = list(_policy_participation_queryset(event_id=event.pk))
    tickets = {
        ticket.participation_id: ticket
        for ticket in Ticket.objects.filter(participation_id__in=[participation.pk for participation in participations], is_current=True).order_by("pk")
    }
    entries = _eligibility_impact_entries(
        event_id=event.pk,
        current_policy=config.eligibility_policy,
        proposed_policy=proposed_policy,
        now=now,
        participations=participations,
        tickets=tickets,
    )
    token = signing.dumps(
        _impact_token_payload(actor=actor, event=event, config=config, proposed_policy=proposed_policy, entries=entries, now=now),
        salt=ELIGIBILITY_IMPACT_TOKEN_SALT,
    )
    entry_map = {entry["participation_id"]: entry for entry in entries}
    return {
        "event_id": event.pk,
        "base_revision": config.revision,
        "proposed_policy": proposed_policy,
        "affected_count": len(entries),
        "affected": [
            {
                "participation_id": participation.pk,
                "person": {"id": participation.person_id, "display_name": str(participation.person)},
                "registration_method": participation.registration_method,
                "registration_status": participation.registration_lifecycle,
                "ticket_status": None if tickets.get(participation.pk) is None else tickets[participation.pk].status,
                "cancellation_reasons": entry_map[participation.pk]["reasons"],
            }
            for participation in participations
            if participation.pk in entry_map
        ],
        "impact_token": token,
        "expires_in": ELIGIBILITY_IMPACT_TOKEN_MAX_AGE,
    }


def _lock_impact_identity(*, person_ids):
    users = list(User.objects.select_for_update().filter(person_id__in=person_ids).order_by("pk"))
    people = list(Person.objects.select_for_update().filter(pk__in=person_ids).order_by("pk"))
    memberships = list(Membership.objects.select_for_update().filter(person_id__in=person_ids).order_by("pk"))
    return (
        {user.person_id: user for user in users},
        {person.pk: person for person in people},
        {membership.person_id: membership for membership in memberships},
    )


def _cancel_eligibility_impact_participation_locked(*, participation, ticket, actor, request=None, reasons=None):
    if participation.registration_lifecycle not in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    } or participation.status == EventParticipation.Status.CANCELLED:
        return False
    _invalidate_ticket(ticket=ticket, actor=actor, participation=participation, request=request, reason="eligibility_policy_changed")
    previous_lifecycle = participation.registration_lifecycle
    participation.status = EventParticipation.Status.CANCELLED
    participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
    participation.registration_lifecycle_changed_at = timezone.now()
    participation.registration_version += 1
    participation.reconfirmation_deadline = None
    participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "updated_at"])
    _audit(
        action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED,
        actor=actor,
        participation=participation,
        metadata={"reason": "eligibility_policy_changed", "cancellation_reasons": list(reasons or ()), "capacity_released": True},
        request=request,
    )
    enqueue_event_notification(participation=participation, kind="REGISTRATION_CANCELLED")
    return True


def _apply_eligibility_policy_locked(*, event, config, policy, actor, request=None):
    """Persist an impacted policy only inside the complete confirmation transaction."""
    config.eligibility_policy = _normalize_eligibility_policy(policy)
    config.revision += 1
    config.full_clean()
    config.save()
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventRegistrationConfig",
        entity_id=config.pk,
        metadata={
            "operation": "REGISTRATION_CONFIG_UPDATED",
            "changed_fields": ["eligibility_policy"],
            "reason_provided": True,
            "eligibility_impact_confirmed": True,
            "event_id": event.pk,
        },
        subject_person=None,
        request_id=(request.headers.get("X-Request-ID") if request else None),
        ip_address=(request.META.get("REMOTE_ADDR") if request else None),
    )
    return config


@transaction.atomic
def confirm_eligibility_policy_impact(*, event_id, actor, expected_revision, eligibility_policy, impact_token, confirm, request=None, now=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request, entity_type="Event", entity_id=event_id, operation="eligibility_impact_confirm")
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_READ, request=request, entity_type="Event", entity_id=event_id, operation="eligibility_impact_confirm")
    if not confirm:
        raise ValidationError({"confirm": "Explicit confirmation is required."})
    now = now or timezone.now()
    proposed_policy = _normalize_eligibility_policy(eligibility_policy)
    try:
        token_data = signing.loads(impact_token, salt=ELIGIBILITY_IMPACT_TOKEN_SALT, max_age=ELIGIBILITY_IMPACT_TOKEN_MAX_AGE)
    except signing.SignatureExpired as exc:
        raise ValidationError({"eligibility_impact": "The eligibility impact preview has expired."}) from exc
    except signing.BadSignature as exc:
        raise ValidationError({"eligibility_impact": "The eligibility impact confirmation token is invalid."}) from exc
    if not isinstance(token_data, dict):
        raise ValidationError({"eligibility_impact": "The eligibility impact confirmation token is invalid."})
    if token_data.get("purpose") != "eligibility-impact-confirmation" or token_data.get("actor_binding") != _impact_actor_binding(actor) or token_data.get("event_id") != int(event_id):
        raise ValidationError({"eligibility_impact": "The eligibility impact preview is stale or does not match this request."})
    token_digest = token_data.get("impact_digest")
    if not isinstance(token_digest, str) or len(token_digest) != 64:
        raise ValidationError({"eligibility_impact": "The eligibility impact confirmation token is invalid."})
    candidate_participations = _policy_participation_queryset(event_id=event_id)
    person_ids = list(candidate_participations.values_list("person_id", flat=True))
    _lock_impact_identity(person_ids=sorted(set(person_ids)))
    event = Event.objects.select_for_update().get(pk=event_id)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    if config is None:
        raise ValidationError({"configuration": "Registration settings are not configured for this Event."})
    if int(expected_revision) != config.revision:
        raise ValidationError({"revision": "The registration configuration changed; refresh and retry."})
    _load_impact_token(token=impact_token, actor=actor, event=event, config=config, proposed_policy=proposed_policy)
    participations = list(_policy_participation_queryset(event_id=event.pk).select_for_update().order_by("pk"))
    tickets = {
        ticket.participation_id: ticket
        for ticket in Ticket.objects.select_for_update().filter(participation_id__in=[item.pk for item in participations], is_current=True).order_by("pk")
    }
    for participation in participations:
        _materialize_expiry_locked(
            participation=participation,
            ticket=tickets.get(participation.pk),
            actor=actor,
            request=request,
            now=now,
        )
    participation_ids = [item.pk for item in participations]
    list(TransactionalEmailJob.objects.select_for_update().filter(participation_id__in=participation_ids).order_by("pk"))
    current_entries = _eligibility_impact_entries(
        event_id=event.pk,
        current_policy=config.eligibility_policy,
        proposed_policy=proposed_policy,
        now=now,
        participations=participations,
        users={user.person_id: user for user in User.objects.filter(person_id__in=[item.person_id for item in participations])},
        memberships={membership.person_id: membership for membership in Membership.objects.filter(person_id__in=[item.person_id for item in participations])},
        tickets=tickets,
    )
    if token_digest != _impact_digest(current_entries):
        raise ValidationError({"eligibility_impact": "The affected registrations changed; review the impact again."})
    updated_config = _apply_eligibility_policy_locked(
        event=event,
        config=config,
        policy=proposed_policy,
        actor=actor,
        request=request,
    )
    participation_map = {item.pk: item for item in participations}
    cancelled = 0
    for entry in current_entries:
        if _cancel_eligibility_impact_participation_locked(
            participation=participation_map[entry["participation_id"]],
            ticket=tickets.get(entry["participation_id"]),
            actor=actor,
            request=request,
            reasons=entry["reasons"],
        ):
            cancelled += 1
    return {
        "event_id": event.pk,
        "config_revision": updated_config.revision,
        "affected_count": len(current_entries),
        "cancelled_count": cancelled,
        "tickets_revoked": cancelled,
        "notifications_queued": cancelled,
    }


@transaction.atomic
def update_registration_config(*, event_id, actor, expected_revision=None, request=None, reason="", **changes):
    """Update policy under Event locking and lock method after any registration."""
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request)
    event = Event.objects.select_for_update().get(pk=event_id)
    _ensure_event_registration_actionable(event=event)
    _require_capability(actor, CapabilityDefinition.EVENTS_EDIT, request=request)
    config, created = EventRegistrationConfig.objects.select_for_update().get_or_create(
        event_id=event.pk,
        defaults={"registration_method": EventRegistrationConfig.RegistrationMethod.NATIVE},
    )
    if created:
        if event.is_archived or event.status != Event.Status.SCHEDULED or event.start_at <= timezone.now():
            raise ValidationError({"registration": "Native registration is unavailable for this Event."})
        if EventParticipation.objects.filter(
            event_id=event.pk,
            registration_method=EventParticipation.RegistrationMethod.EXTERNAL,
        ).exists():
            raise ValidationError({"registration": "This Event already has an established external registration arrangement."})
    if expected_revision is not None and not created:
        try:
            revision = int(expected_revision)
        except (TypeError, ValueError) as exc:
            raise ValidationError({"revision": "A valid configuration revision is required."}) from exc
        if revision != config.revision:
            raise ValidationError({"revision": "The registration configuration changed; refresh and retry."})
    allowed = {
        "registration_method", "eligibility_policy", "capacity", "registration_open_at",
        "registration_close_at", "cancellation_deadline", "is_paused",
    }
    unknown = set(changes).difference(allowed)
    if unknown:
        raise ValidationError({"configuration": f"Unsupported configuration field(s): {', '.join(sorted(unknown))}."})
    if "eligibility_policy" in changes:
        changes["eligibility_policy"] = _normalize_eligibility_policy(changes["eligibility_policy"])
        impact_entries = _eligibility_impact_entries(
            event_id=event.pk,
            current_policy=config.eligibility_policy,
            proposed_policy=changes["eligibility_policy"],
            now=timezone.now(),
        )
        if impact_entries:
            raise ValidationError({"eligibility_impact": "eligibility_impact_confirmation_required"})
    requested_capacity = changes.get("capacity", config.capacity)
    if requested_capacity is not None:
        occupied_capacity = registration_metrics(event_id=event.pk)
        occupied_capacity = occupied_capacity["occupied_capacity"]
        if requested_capacity < occupied_capacity:
            place_label = "place" if occupied_capacity == 1 else "places"
            raise ValidationError({
                "capacity": f"Capacity cannot be lower than the {occupied_capacity} currently occupied {place_label}."
            })
    if not created and any(value != getattr(config, key) for key, value in changes.items()):
        if EventParticipation.objects.filter(event_id=event.pk).exists() and "registration_method" in changes and changes["registration_method"] != config.registration_method:
            raise ValidationError({"registration_method": "Registration method is locked after an established registration."})
    for key, value in changes.items():
        setattr(config, key, value)
    config.full_clean()
    if not created:
        config.revision += 1
    config.save()
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="EventRegistrationConfig",
        entity_id=config.pk,
        metadata={"operation": "REGISTRATION_CONFIG_UPDATED", "changed_fields": sorted(changes), "reason_provided": bool(reason.strip())},
        subject_person=None,
        request_id=(request.headers.get("X-Request-ID") if request else None),
        ip_address=(request.META.get("REMOTE_ADDR") if request else None),
    )
    return config


@transaction.atomic
def override_registration_config(*, event_id, actor, expected_revision=None, justification, request=None, **changes):
    """Apply only explicitly approved lifecycle restriction overrides."""
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE, request=request)
    justification = _require_justification(justification)
    event = Event.objects.select_for_update().get(pk=event_id)
    _ensure_event_registration_actionable(event=event)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    if config is None:
        raise ValidationError({"configuration": "Registration settings are not configured for this Event."})
    if expected_revision is not None and int(expected_revision) != config.revision:
        raise ValidationError({"revision": "The registration configuration changed; refresh and retry."})
    allowed = {"registration_open_at", "registration_close_at", "cancellation_deadline", "is_paused"}
    unknown = set(changes).difference(allowed)
    if unknown:
        raise ValidationError({"configuration": "Only opening, closing, cancellation deadline and pause restrictions may be overridden."})
    if not changes:
        raise ValidationError({"configuration": "Select a registration restriction to override."})
    changes = {
        key: value
        for key, value in changes.items()
        if _normalized_override_value(getattr(config, key)) != _normalized_override_value(value)
    }
    if not changes:
        raise ValidationError({"configuration": "The override does not change the current registration settings."})
    previous_values = {key: _audit_value(getattr(config, key)) for key in changes}
    for key, value in changes.items():
        setattr(config, key, value)
    config.full_clean()
    config.revision += 1
    config.save()
    effective_window = effective_registration_window(event=event, config=config)
    record_audit_event(
        action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
        actor_user=actor,
        entity_type="EventRegistrationConfig",
        entity_id=config.pk,
        metadata={
            "operation_type": "REGISTRATION_CONFIG_OVERRIDE",
            "event_id": event.pk,
            "overridden_restrictions": sorted(changes),
            "previous_values": previous_values,
            "new_values": {key: _audit_value(getattr(config, key)) for key in changes},
            "effective_cancellation_deadline": _audit_value(effective_window.cancellation_deadline),
            "justification": justification,
            "justification_provided": True,
        },
        subject_person=None,
        request_id=(request.headers.get("X-Request-ID") if request else None),
        ip_address=(request.META.get("REMOTE_ADDR") if request else None),
    )
    return config


def _ensure_native_activation():
    if not getattr(settings, "EVENTS_NATIVE_REGISTRATION_ENABLED", False):
        raise ValidationError({"registration": NATIVE_REGISTRATION_DISABLED})


def _issue_secure_ticket(*, participation, credential_issuer, ticket_public_id=None):
    if credential_issuer is None or not callable(getattr(credential_issuer, "issue", None)):
        raise CredentialInfrastructureUnavailable("Secure ticket credential infrastructure is unavailable.")
    ticket_public_id = ticket_public_id or uuid4()
    material = credential_issuer.issue(participation=participation, ticket_public_id=ticket_public_id)
    if isinstance(material, TicketCredential):
        values = material
    elif isinstance(material, dict):
        values = TicketCredential(
            credential_digest=material.get("credential_digest"),
            credential_ciphertext=material.get("credential_ciphertext"),
            credential_nonce=material.get("credential_nonce"),
            credential_key_version=material.get("credential_key_version"),
            credential=material.get("credential"),
        )
    elif all(hasattr(material, field) for field in ("credential_digest", "credential_ciphertext", "credential_nonce", "credential_key_version", "credential")):
        values = TicketCredential(
            credential_digest=material.credential_digest,
            credential_ciphertext=material.credential_ciphertext,
            credential_nonce=material.credential_nonce,
            credential_key_version=material.credential_key_version,
            credential=material.credential,
        )
    else:
        raise CredentialInfrastructureUnavailable("Secure ticket issuer returned an invalid result.")
    if not all((values.credential, values.credential_digest, values.credential_ciphertext, values.credential_nonce, values.credential_key_version)):
        raise CredentialInfrastructureUnavailable("Secure ticket issuer returned incomplete credential material.")
    if not isinstance(values.credential_ciphertext, bytes) or not isinstance(values.credential_nonce, bytes):
        raise CredentialInfrastructureUnavailable("Secure ticket issuer returned unsafe credential material.")
    return Ticket.objects.create(
        participation=participation,
        credential_digest=values.credential_digest,
        credential_ciphertext=values.credential_ciphertext,
        credential_nonce=values.credential_nonce,
        credential_key_version=values.credential_key_version,
        public_id=ticket_public_id,
    )


def _occupied_capacity(*, event_id, now):
    return registration_metrics(event_id=event_id, now=now)["occupied_capacity"]


def registration_metrics(*, event_id, now=None):
    """Return the authoritative native-registration counts for an Event.

    Pending reconfirmations retain capacity only while their deadline is
    active, but they are not counted as going until they reconfirm.
    """
    now = now or timezone.now()
    event_status = Event.objects.only("status").get(pk=event_id).status
    participation = EventParticipation.objects.filter(event_id=event_id)
    confirmed = participation.filter(
        registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
    ).count()
    pending_reconfirmations = participation.filter(
        registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        reconfirmation_deadline__gt=now,
    ).count()
    cancelled = event_status == Event.Status.CANCELLED
    return {
        "total_going": 0 if cancelled else confirmed,
        "occupied_capacity": 0 if cancelled else confirmed + pending_reconfirmations,
        "pending_reconfirmations": 0 if cancelled else pending_reconfirmations,
    }


def _ensure_event_registration_actionable(*, event):
    if event.status == Event.Status.CANCELLED:
        raise ValidationError({"event": "Cancelled Events do not allow registration changes."})


def _ensure_capacity(*, event, config, now, current_participation=None):
    if config.capacity is None:
        return
    occupied = _occupied_capacity(event_id=event.pk, now=now)
    if current_participation is not None and current_participation.registration_lifecycle in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    }:
        occupied -= 1
    if occupied >= config.capacity:
        raise ValidationError({"capacity": "This event is fully booked."})


def _invalidate_ticket(*, ticket, actor, participation, request=None, reason):
    if ticket is None:
        return None
    if ticket.status == Ticket.Status.REVOKED and not ticket.is_current:
        return ticket
    ticket.status = Ticket.Status.REVOKED
    ticket.is_current = False
    ticket.revoked_at = timezone.now()
    ticket.save(update_fields=["status", "is_current", "revoked_at", "updated_at"])
    _audit(
        action=AuditEvent.Action.EVENT_TICKET_INVALIDATED,
        actor=actor,
        participation=participation,
        metadata={"reason": reason, "ticket_public_id": str(ticket.public_id)},
        request=request,
    )
    return ticket


def _materialize_expiry_locked(*, participation, ticket, actor=None, request=None, now=None):
    """Persist due expiry while the caller holds Event and participation locks."""
    now = now or timezone.now()
    if not _participation_expired(participation=participation, now=now):
        return False
    _expire_participation_locked(participation=participation, ticket=ticket, actor=actor, now=now, request=request)
    return True


def register_native(*, event_id, user_id, credential_issuer=None, now=None, request=None, allow_rejoin=True):
    """Register or rejoin atomically, failing closed without Phase 3D issuer."""
    _ensure_native_activation()
    credential_issuer = credential_issuer or SecureTicketCredentialService()
    now = now or timezone.now()
    with transaction.atomic():
        user, person, membership = _lock_subject(person_id=None, user_id=user_id)
        event, config, participation, current_ticket = _lock_event_context(event_id=event_id, person_id=person.pk, now=now)
        _materialize_due_event_expiry_locked(event=event, actor=user, request=request, now=now, exclude_participation_id=getattr(participation, "pk", None))
        validate_registration_config(event=event, config=config, now=now)
        eligibility = evaluate_native_registration_eligibility(person=person, user=user, membership=membership, policy=config.eligibility_policy, now=now)
        if not eligibility["eligible"]:
            raise ValidationError({"registration": list(eligibility["reasons"])})
        if (
            participation is not None
            and participation.registration_method != EventParticipation.RegistrationMethod.NATIVE
            and not (
                allow_rejoin
                and participation.registration_method == EventParticipation.RegistrationMethod.STAFF
                and participation.registration_lifecycle in {
                    EventParticipation.RegistrationLifecycle.CANCELLED,
                    EventParticipation.RegistrationLifecycle.EXPIRED,
                }
            )
        ):
            raise ValidationError({"registration_method": "Registration method is locked after an established registration."})
        if participation is not None and participation.registration_lifecycle in {
            EventParticipation.RegistrationLifecycle.CONFIRMED,
            EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        }:
            if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.CONFIRMED:
                raise ValidationError({"registration": "This person is already registered for this Event."})
            raise ValidationError({"registration": "This person has a pending reconfirmation. Use the existing reconfirmation workflow."})
        if participation is not None and not allow_rejoin and participation.registration_lifecycle in {
            EventParticipation.RegistrationLifecycle.CANCELLED,
            EventParticipation.RegistrationLifecycle.EXPIRED,
        }:
            raise ValidationError({"registration": "A cancelled or expired registration must use the rejoin workflow."})
        _ensure_capacity(event=event, config=config, now=now, current_participation=participation)
        if participation is None:
            participation = EventParticipation.objects.create(
                event=event,
                person=person,
                status=EventParticipation.Status.REGISTERED,
                registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
                registration_method=EventParticipation.RegistrationMethod.NATIVE,
                registration_lifecycle_changed_at=now,
                registered_at=now,
            )
            action = AuditEvent.Action.EVENT_REGISTRATION_CONFIRMED
        else:
            participation.status = EventParticipation.Status.REGISTERED
            participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
            participation.registration_lifecycle_changed_at = now
            participation.registration_version += 1
            participation.reconfirmation_deadline = None
            participation.registration_expires_at = None
            participation.registered_at = now
            participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "registration_expires_at", "registered_at", "updated_at"])
            action = AuditEvent.Action.EVENT_REGISTRATION_REJOINED
        ticket = _issue_secure_ticket(participation=participation, credential_issuer=credential_issuer, ticket_public_id=uuid4())
        if config.first_registration_at is None:
            config.first_registration_at = now
            config.save(update_fields=["first_registration_at", "updated_at"])
        _audit(action=action, actor=user, participation=participation, metadata={"registration_method": participation.registration_method}, request=request)
        enqueue_event_notification(participation=participation, kind="REGISTRATION_CONFIRMED" if action == AuditEvent.Action.EVENT_REGISTRATION_CONFIRMED else "REGISTRATION_REJOINED", ticket=ticket)
        return participation, ticket


def register_staff_participation(*, event_id, person_id, actor, justification, credential_issuer=None, request=None, now=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request=request, entity_type="Event", entity_id=event_id, operation="register_staff_participation")
    return _register_staff_participation(
        event_id=event_id,
        person_id=person_id,
        actor=actor,
        justification=justification,
        credential_issuer=credential_issuer,
        request=request,
        now=now,
    )


@transaction.atomic
def _register_staff_participation(*, event_id, person_id, actor, justification, credential_issuer=None, request=None, now=None):
    """Create a governed staff registration for a Contact or Community Person."""
    justification = _require_justification(justification)
    now = now or timezone.now()
    credential_issuer = credential_issuer or SecureTicketCredentialService()
    person = Person.objects.select_for_update().get(pk=person_id)
    Membership.objects.select_for_update().filter(person_id=person.pk).first()
    event = Event.objects.select_for_update().get(pk=event_id)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    participation = EventParticipation.objects.select_for_update().filter(event_id=event.pk, person_id=person.pk).first()
    _materialize_due_event_expiry_locked(event=event, actor=actor, request=request, now=now, exclude_participation_id=getattr(participation, "pk", None))
    validate_contact_email(person=person)
    validate_registration_config(event=event, config=config, now=now)
    current_ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first() if participation else None
    if participation and _materialize_expiry_locked(participation=participation, ticket=current_ticket, actor=actor, request=request, now=now):
        current_ticket = None
    if participation is not None and participation.registration_lifecycle in {
        EventParticipation.RegistrationLifecycle.CONFIRMED,
        EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
    }:
        if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.CONFIRMED:
            raise ValidationError({"registration": "This person is already registered for this Event."})
        raise ValidationError({"registration": "This person has a pending reconfirmation. Use the existing reconfirmation workflow."})
    if participation is not None and participation.registration_method != EventParticipation.RegistrationMethod.STAFF:
        raise ValidationError({"registration_method": "Registration method is locked after an established registration."})
    _ensure_capacity(event=event, config=config, now=now, current_participation=participation)
    if participation is None:
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registration_lifecycle_changed_at=now,
            registered_at=now,
        )
    else:
        participation.status = EventParticipation.Status.REGISTERED
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
        participation.registration_lifecycle_changed_at = now
        participation.registration_version += 1
        participation.reconfirmation_deadline = None
        participation.registered_at = now
        participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "registered_at", "updated_at"])
    ticket = _issue_secure_ticket(participation=participation, credential_issuer=credential_issuer, ticket_public_id=uuid4())
    if config.first_registration_at is None:
        config.first_registration_at = now
        config.save(update_fields=["first_registration_at", "updated_at"])
    _audit(action=AuditEvent.Action.EVENT_REGISTRATION_CONFIRMED, actor=actor, participation=participation, metadata={"registration_method": EventParticipation.RegistrationMethod.STAFF, "justification_provided": bool(justification)}, request=request)
    enqueue_event_notification(participation=participation, kind="REGISTRATION_STAFF_CREATED", ticket=ticket)
    return participation, ticket


def cancel_registration(*, participation_id, actor, request=None, now=None, community_owner=False):
    now = now or timezone.now()
    expired = False
    with transaction.atomic():
        user, person, membership = _lock_subject(person_id=None, user_id=actor.pk)
        if not user.is_active or user.account_lifecycle_state != User.AccountLifecycleState.ACTIVE:
            raise PermissionDenied("The authenticated account is not active.")
        identity = EventParticipation.objects.get(pk=participation_id, person_id=person.pk)
        event = Event.objects.select_for_update().get(pk=identity.event_id)
        _ensure_event_registration_actionable(event=event)
        participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
        config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        expired = _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
        if not expired:
            window = effective_registration_window(event=event, config=config)
            if community_owner and now >= event.start_at:
                raise ValidationError({"cancellation": "Cancellation is unavailable after the Event has started."})
            if not community_owner and window is not None and now >= window.cancellation_deadline:
                raise ValidationError({"cancellation": "The cancellation deadline has passed."})
            if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.CANCELLED:
                return participation
            _invalidate_ticket(ticket=ticket, actor=actor, participation=participation, request=request, reason="registration_cancelled")
            participation.status = EventParticipation.Status.CANCELLED
            participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
            participation.registration_lifecycle_changed_at = now
            participation.registration_version += 1
            participation.reconfirmation_deadline = None
            participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "updated_at"])
            _audit(action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED, actor=actor, participation=participation, metadata={"capacity_released": True}, request=request)
            enqueue_event_notification(participation=participation, kind="REGISTRATION_CANCELLED")
    if expired:
        raise ValidationError({"registration": "Expired registrations cannot be cancelled."})
    return participation


def cancel_staff_participation(*, participation_id, actor, request=None, now=None):
    """Cancel a participation through the ordinary staff-management path.

    This path is deliberately separate from lifecycle overrides so a staff
    cancellation cannot bypass the effective cancellation deadline.
    """
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request=request, entity_id=participation_id, operation="cancel_staff_participation")
    now = now or timezone.now()
    with transaction.atomic():
        _lock_subject(person_id=None, user_id=actor.pk)
        identity = EventParticipation.objects.get(pk=participation_id)
        event = Event.objects.select_for_update().get(pk=identity.event_id)
        _ensure_event_registration_actionable(event=event)
        participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
        config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        if _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now):
            raise ValidationError({"registration": "Expired registrations cannot be cancelled."})
        window = effective_registration_window(event=event, config=config)
        if window is not None and now >= window.cancellation_deadline:
            raise ValidationError({"cancellation": "The cancellation deadline has passed. Use an explicit administrative override if permitted."})
        if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.CANCELLED:
            return participation
        _invalidate_ticket(ticket=ticket, actor=actor, participation=participation, request=request, reason="registration_cancelled")
        participation.status = EventParticipation.Status.CANCELLED
        participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CANCELLED
        participation.registration_lifecycle_changed_at = now
        participation.registration_version += 1
        participation.reconfirmation_deadline = None
        participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "updated_at"])
        _audit(action=AuditEvent.Action.EVENT_REGISTRATION_CANCELLED, actor=actor, participation=participation, metadata={"capacity_released": True, "ordinary_cancellation": True}, request=request)
        enqueue_event_notification(participation=participation, kind="REGISTRATION_CANCELLED")
        return participation


def _set_reconfirmation_locked(*, participation, event, expected_registration_version, now):
    if expected_registration_version is not None and int(expected_registration_version) != participation.registration_version:
        raise ValidationError({"registration_version": "The registration changed; refresh and retry."})
    if participation.registration_lifecycle not in {EventParticipation.RegistrationLifecycle.CONFIRMED, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION}:
        raise ValidationError({"registration": "Only an active registration can require reconfirmation."})
    deadline = min(now + RECONFIRMATION_WINDOW, event.start_at)
    if deadline <= now:
        raise ValidationError({"reconfirmation": "The Event start does not allow a reconfirmation window."})
    participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION
    participation.registration_lifecycle_changed_at = now
    participation.registration_version += 1
    participation.reconfirmation_version += 1
    participation.reconfirmation_deadline = deadline
    participation.save(update_fields=["registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_version", "reconfirmation_deadline", "updated_at"])
    return participation


def apply_significant_event_change_reconfirmation(*, event, actor, request=None, now=None, notification_kind="EVENT_CHANGED", reason="significant_event_change", changed_fields=None):
    """Move active native or staff registrations to reconfirmation after a significant Event change.

    The caller owns the Event row lock. Ticket validity remains dynamically
    suspended through the participation lifecycle; no ticket record is changed.
    """
    if changed_fields is not None and not {"start_at", "timezone", "venue", "venue_space", "format"}.intersection(changed_fields):
        return 0
    now = now or timezone.now()
    participations = EventParticipation.objects.select_for_update().filter(
        event_id=event.pk,
        registration_method__in=[
            EventParticipation.RegistrationMethod.NATIVE,
            EventParticipation.RegistrationMethod.STAFF,
        ],
        registration_lifecycle__in=[
            EventParticipation.RegistrationLifecycle.CONFIRMED,
            EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
        ],
    ).order_by("pk")
    affected = 0
    for participation in participations:
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        if _materialize_expiry_locked(
            participation=participation,
            ticket=ticket,
            actor=actor,
            request=request,
            now=now,
        ):
            # An overdue pending registration is terminal.  Do not assign a
            # fresh deadline or emit a new Event-change notification for it.
            continue
        _set_reconfirmation_locked(participation=participation, event=event, expected_registration_version=None, now=now)
        _audit(
            action=AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMATION_REQUESTED,
            actor=actor,
            participation=participation,
            metadata={"reason": reason, "reconfirmation_version": participation.reconfirmation_version, "deadline": participation.reconfirmation_deadline.isoformat()},
            request=request,
        )
        enqueue_event_notification(participation=participation, kind=notification_kind)
        affected += 1
    return affected


def request_reconfirmation(*, participation_id, expected_registration_version=None, actor=None, request=None, now=None):
    now = now or timezone.now()
    identity = EventParticipation.objects.get(pk=participation_id)
    if actor is None:
        raise PermissionDenied("An authenticated owner or authorized staff actor is required.")
    owner_request = getattr(actor, "person_id", None) == identity.person_id
    if not owner_request:
        # Resolve the authorization boundary before opening the mutation
        # transaction so a direct-service denial audit cannot be rolled back
        # with the rejected operation.
        _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request=request, entity_id=participation_id, operation="request_reconfirmation")
    else:
        denial_reason = _owner_event_eligibility_error(participation=identity, actor=actor, now=now)
        if denial_reason:
            _raise_owner_event_denial(participation=identity, actor=actor, request=request, operation="request_reconfirmation")
    expired = False
    with transaction.atomic():
        if owner_request:
            locked_user, _person, _membership = _lock_subject(person_id=None, user_id=actor.pk)
            if not locked_user.is_active or locked_user.account_lifecycle_state != User.AccountLifecycleState.ACTIVE:
                _raise_owner_event_denial(
                    participation=identity,
                    actor=actor,
                    request=request,
                    operation="request_reconfirmation",
                )
        event = Event.objects.select_for_update().get(pk=identity.event_id)
        _ensure_event_registration_actionable(event=event)
        participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        if owner_request and (
            participation.person.archived_at is not None
            or not evaluate_event_membership_eligibility(
                participation=participation,
                membership=_membership,
                now=now,
            )["eligible"]
        ):
            _raise_owner_event_denial(
                participation=participation,
                actor=actor,
                request=request,
                operation="request_reconfirmation",
            )
        expired = _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
        if expired:
            pass
        else:
            participation = _set_reconfirmation_locked(participation=participation, event=event, expected_registration_version=expected_registration_version, now=now)
            _audit(action=AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMATION_REQUESTED, actor=actor, participation=participation, metadata={"reconfirmation_version": participation.reconfirmation_version, "deadline": participation.reconfirmation_deadline.isoformat()}, request=request)
            enqueue_event_notification(participation=participation, kind="RECONFIRMATION_REQUESTED")
    if expired:
        raise ValidationError({"reconfirmation": "This registration has expired and cannot be reconfirmed."})
    return participation


def reconfirm_registration(*, participation_id, expected_reconfirmation_version, actor=None, request=None, now=None):
    now = now or timezone.now()
    identity = EventParticipation.objects.select_related("person").get(pk=participation_id)
    owner_request = actor is not None and getattr(actor, "person_id", None) == identity.person_id
    if actor is None:
        raise PermissionDenied("An authenticated owner or authorized staff actor is required.")
    if owner_request:
        denial_reason = _owner_event_eligibility_error(participation=identity, actor=actor, now=now)
        if denial_reason:
            _raise_owner_event_denial(participation=identity, actor=actor, request=request, operation="reconfirm_registration")
    expired = False
    with transaction.atomic():
        if owner_request:
            locked_user, _person, _membership = _lock_subject(person_id=None, user_id=actor.pk)
            if not locked_user.is_active or locked_user.account_lifecycle_state != User.AccountLifecycleState.ACTIVE:
                _raise_owner_event_denial(
                    participation=identity,
                    actor=actor,
                    request=request,
                    operation="reconfirm_registration",
                )
        event = Event.objects.select_for_update().get(pk=identity.event_id)
        _ensure_event_registration_actionable(event=event)
        participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        if participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
            raise ValidationError({"reconfirmation": "This registration is not awaiting reconfirmation."})
        if getattr(actor, "person_id", None) != participation.person_id:
            _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request=request)
        elif (
            participation.person.archived_at is not None
            or not evaluate_event_membership_eligibility(
                participation=participation,
                membership=_membership,
                now=now,
            )["eligible"]
        ):
            _raise_owner_event_denial(
                participation=participation,
                actor=actor,
                request=request,
                operation="reconfirm_registration",
            )
        if int(expected_reconfirmation_version) != participation.reconfirmation_version:
            raise ValidationError({"reconfirmation_version": "The reconfirmation changed; refresh and retry."})
        expired = _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
        if not expired:
            participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
            participation.registration_lifecycle_changed_at = now
            participation.reconfirmation_deadline = None
            participation.save(update_fields=["registration_lifecycle", "registration_lifecycle_changed_at", "reconfirmation_deadline", "updated_at"])
            _audit(action=AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMED, actor=actor, participation=participation, metadata={"reconfirmation_version": participation.reconfirmation_version}, request=request)
            enqueue_event_notification(participation=participation, kind="RECONFIRMED", ticket=ticket)
    if expired:
        raise ValidationError({"reconfirmation": "This registration has expired and can no longer be reconfirmed."})
    return participation


def _expire_participation_locked(*, participation, ticket, actor, now, request=None):
    participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.EXPIRED
    participation.registration_lifecycle_changed_at = now
    participation.reconfirmation_deadline = None
    participation.registration_version += 1
    participation.save(update_fields=["registration_lifecycle", "registration_lifecycle_changed_at", "reconfirmation_deadline", "registration_version", "updated_at"])
    _invalidate_ticket(ticket=ticket, actor=actor, participation=participation, request=request, reason="reconfirmation_expired")
    _audit(action=AuditEvent.Action.EVENT_REGISTRATION_EXPIRED, actor=actor, participation=participation, metadata={"capacity_released": True}, request=request)


@transaction.atomic
def enforce_effective_expiry(*, participation_id, actor=None, request=None, now=None):
    now = now or timezone.now()
    identity = EventParticipation.objects.get(pk=participation_id)
    event = Event.objects.select_for_update().get(pk=identity.event_id)
    participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
    ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
    _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
    return participation


def evaluate_ticket_validity(*, ticket, membership=None, policy=None, user=None, now=None):
    now = now or timezone.now()
    participation = ticket.participation
    event = participation.event
    person = participation.person
    reasons = []
    if not ticket.is_current or ticket.status != Ticket.Status.ISSUED:
        reasons.append("TICKET_NOT_CURRENT")
    if participation.status == EventParticipation.Status.CANCELLED or participation.registration_lifecycle in {EventParticipation.RegistrationLifecycle.CANCELLED, EventParticipation.RegistrationLifecycle.EXPIRED, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION}:
        reasons.append("REGISTRATION_NOT_CONFIRMED")
    if participation.reconfirmation_deadline and now >= participation.reconfirmation_deadline:
        reasons.append("RECONFIRMATION_EXPIRED")
    if participation.registration_expires_at and now >= participation.registration_expires_at:
        reasons.append("REGISTRATION_EXPIRED")
    if event.status in {Event.Status.CANCELLED, Event.Status.COMPLETED} or event.is_archived:
        reasons.append("EVENT_INVALID")
    if person.archived_at is not None:
        reasons.append("PERSON_ARCHIVED")
    if user is None:
        user = User.objects.filter(person_id=person.pk).first()
    if user is not None and (not user.is_active or user.account_lifecycle_state != User.AccountLifecycleState.ACTIVE):
        reasons.append("ACCOUNT_INACTIVE")
    membership_eligibility = evaluate_event_membership_eligibility(
        participation=participation,
        membership=membership,
        policy=policy,
        now=now,
    )
    reasons.extend(membership_eligibility["reasons"])
    return {"valid": not reasons, "reasons": tuple(dict.fromkeys(reasons)), "evaluated_at": now}


def _authorize_ticket_access(*, participation, actor, request=None, mutation=False):
    if actor is None:
        raise PermissionDenied("An authenticated actor is required.")
    if getattr(actor, "person_id", None) == participation.person_id:
        denial_reason = _owner_event_eligibility_error(participation=participation, actor=actor)
        if denial_reason:
            _raise_owner_event_denial(
                participation=participation,
                actor=actor,
                request=request,
                operation="authorize_ticket_access",
            )
        return
    capability = CapabilityDefinition.EVENTS_TICKET_REPLACE if mutation else CapabilityDefinition.EVENTS_PARTICIPATION_READ
    _require_capability(actor, capability, request=request)


def _locked_ticket_by_public_id(*, public_id):
    identity = Ticket.objects.select_related("participation").get(public_id=public_id)
    User.objects.select_for_update().filter(person_id=identity.participation.person_id).first()
    Person.objects.select_for_update().get(pk=identity.participation.person_id)
    Membership.objects.select_for_update().filter(person_id=identity.participation.person_id).first()
    event = Event.objects.select_for_update().get(pk=identity.participation.event_id)
    EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    participation = EventParticipation.objects.select_for_update().get(pk=identity.participation_id)
    ticket = Ticket.objects.select_for_update().get(pk=identity.pk)
    return event, participation, ticket


@transaction.atomic
def _retrieve_ticket_credential_locked(*, ticket_public_id, actor, request=None, now=None):
    now = now or timezone.now()
    _event, participation, ticket = _locked_ticket_by_public_id(public_id=ticket_public_id)
    _authorize_ticket_access(participation=participation, actor=actor, request=request)
    validity = evaluate_ticket_validity(ticket=ticket, now=now)
    if not validity["valid"]:
        raise PermissionDenied("The ticket is not currently valid.")
    return SecureTicketCredentialService().decrypt(ticket=ticket)


def retrieve_ticket_credential(*, ticket_public_id, actor, request=None, now=None, materialize_expiry=True):
    now = now or timezone.now()
    identity = Ticket.objects.select_related("participation").get(public_id=ticket_public_id)
    participation = identity.participation
    if getattr(actor, "person_id", None) == participation.person_id:
        denial_reason = _owner_event_eligibility_error(participation=participation, actor=actor, now=now)
        if denial_reason:
            _raise_owner_event_denial(participation=participation, actor=actor, request=request, operation="retrieve_ticket_credential")
    if materialize_expiry:
        enforce_effective_expiry(participation_id=identity.participation_id, actor=actor, request=request, now=now)
    return _retrieve_ticket_credential_locked(ticket_public_id=ticket_public_id, actor=actor, request=request, now=now)


@transaction.atomic
def verify_presented_ticket_credential(*, credential, actor, request=None, now=None):
    """Resolve an opaque credential by digest without exposing credential data."""
    now = now or timezone.now()
    try:
        digest = credential_digest(credential)
    except CredentialInfrastructureUnavailable as exc:
        raise PermissionDenied("The ticket credential is not valid.") from exc
    identity = Ticket.objects.select_related("participation").filter(credential_digest=digest).first()
    if identity is None:
        raise PermissionDenied("The ticket credential is not valid.")
    participation = identity.participation
    if getattr(actor, "person_id", None) == participation.person_id:
        denial_reason = _owner_event_eligibility_error(participation=participation, actor=actor, now=now)
        if denial_reason:
            _raise_owner_event_denial(participation=participation, actor=actor, request=request, operation="verify_presented_ticket_credential")
    _event, participation, ticket = _locked_ticket_by_public_id(public_id=identity.public_id)
    _authorize_ticket_access(participation=participation, actor=actor, request=request)
    if not evaluate_ticket_validity(ticket=ticket, now=now)["valid"]:
        raise PermissionDenied("The ticket is not currently valid.")
    decrypted = SecureTicketCredentialService().decrypt(ticket=ticket)
    if decrypted != credential.rstrip("="):
        raise PermissionDenied("The ticket credential is not valid.")
    return ticket


def render_ticket_qr(*, ticket_public_id, actor, renderer=None, request=None, now=None, materialize_expiry=True):
    """Render an opaque QR payload through an approved renderer boundary.

    QR dependencies are intentionally not added here. The renderer receives no
    personal data and must return a presentation artifact without logging the
    credential.
    """
    credential = retrieve_ticket_credential(
        ticket_public_id=ticket_public_id,
        actor=actor,
        request=request,
        now=now,
        materialize_expiry=materialize_expiry,
    )
    payload = f"EMK-TICKET-1.{ticket_public_id}.{credential}"
    if renderer is None:
        renderer = render_opaque_ticket_qr_png
    if not callable(renderer):
        raise CredentialInfrastructureUnavailable("QR rendering infrastructure is unavailable.")
    return renderer(payload)


def render_opaque_ticket_qr_png(payload):
    """Render an opaque ticket payload to an in-memory PNG."""
    try:
        import qrcode
        from qrcode.constants import ERROR_CORRECT_M
        from io import BytesIO
        qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=8, border=4)
        qr.add_data(payload)
        qr.make(fit=True)
        image = qr.make_image()
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    except (ImportError, OSError, ValueError, TypeError) as exc:
        raise CredentialInfrastructureUnavailable("QR rendering infrastructure is unavailable.") from exc


@transaction.atomic
def _replace_ticket_locked(*, participation_id, actor, justification, credential_issuer=None, request=None, now=None):
    justification = _require_justification(justification)
    now = now or timezone.now()
    identity = EventParticipation.objects.get(pk=participation_id)
    event = Event.objects.select_for_update().get(pk=identity.event_id)
    participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
    ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
    _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
    if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.EXPIRED:
        raise ValidationError({"registration": "Expired registrations cannot receive a replacement ticket."})
    if ticket is None:
        raise ValidationError({"ticket": "A current ticket is required for replacement."})
    if participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.CONFIRMED:
        raise ValidationError({"registration": "Only confirmed registrations may receive a replacement ticket."})
    _ensure_event_registration_actionable(event=event)
    if credential_issuer is None:
        credential_issuer = SecureTicketCredentialService()
    ticket.status = Ticket.Status.REPLACED
    ticket.is_current = False
    ticket.replaced_at = now
    ticket.save(update_fields=["status", "is_current", "replaced_at", "updated_at"])
    replacement = _issue_secure_ticket(participation=participation, credential_issuer=credential_issuer, ticket_public_id=uuid4())
    _audit(action=AuditEvent.Action.EVENT_TICKET_REPLACED, actor=actor, participation=participation, metadata={"justification_provided": bool(justification)}, request=request)
    enqueue_event_notification(participation=participation, kind="TICKET_REPLACED", ticket=replacement)
    return replacement


def replace_ticket(*, participation_id, actor, justification, credential_issuer=None, request=None, now=None):
    now = now or timezone.now()
    _require_capability(actor, CapabilityDefinition.EVENTS_TICKET_REPLACE, request=request, entity_id=participation_id, operation="replace_ticket")
    enforce_effective_expiry(participation_id=participation_id, actor=actor, request=request, now=now)
    return _replace_ticket_locked(participation_id=participation_id, actor=actor, justification=justification, credential_issuer=credential_issuer, request=request, now=now)


@transaction.atomic
def _resend_ticket_notification_locked(*, participation_id, actor, request=None, now=None):
    now = now or timezone.now()
    identity = EventParticipation.objects.get(pk=participation_id)
    event = Event.objects.select_for_update().get(pk=identity.event_id)
    participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
    ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
    _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
    if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.EXPIRED:
        raise ValidationError({"registration": "Expired registrations cannot receive ticket notifications."})
    if ticket is None or not evaluate_ticket_validity(ticket=ticket, now=now)["valid"]:
        raise ValidationError({"ticket": "Only an effectively valid current ticket may be resent."})
    cooldown = max(0, int(getattr(settings, "EVENTS_TICKET_RESEND_COOLDOWN_SECONDS", 300)))
    recent = TransactionalEmailJob.objects.select_for_update().filter(
        participation_id=participation.pk,
        ticket_id=ticket.pk,
        notification_kind="TICKET_RESEND",
        created_at__gte=now - timedelta(seconds=cooldown),
        status__in=[TransactionalEmailJob.Status.PENDING, TransactionalEmailJob.Status.PROCESSING, TransactionalEmailJob.Status.SENT],
    ).order_by("pk").exists()
    if recent:
        raise ValidationError({"notification": "Ticket resend is temporarily rate limited."})
    _audit(action=AuditEvent.Action.EVENT_TICKET_RESENT, actor=actor, participation=participation, metadata={}, request=request)
    return enqueue_event_notification(participation=participation, kind="TICKET_RESEND", ticket=ticket)


def resend_ticket_notification(*, participation_id, actor, request=None, now=None):
    now = now or timezone.now()
    _require_capability(actor, CapabilityDefinition.EVENTS_TICKET_RESEND, request=request, entity_id=participation_id, operation="resend_ticket_notification")
    enforce_effective_expiry(participation_id=participation_id, actor=actor, request=request, now=now)
    return _resend_ticket_notification_locked(participation_id=participation_id, actor=actor, request=request, now=now)


def resend_community_ticket_notification(*, participation_id, actor, request=None, now=None):
    """Queue a current-ticket resend for its authenticated Community owner."""
    now = now or timezone.now()
    identity = EventParticipation.objects.select_related("person").filter(pk=participation_id).first()
    if identity is None or getattr(actor, "person_id", None) != identity.person_id:
        raise PermissionDenied("The ticket is not available.")
    denial_reason = _owner_event_eligibility_error(participation=identity, actor=actor, now=now)
    if denial_reason:
        _raise_owner_event_denial(
            participation=identity,
            actor=actor,
            request=request,
            operation="resend_community_ticket_notification",
        )
    enforce_effective_expiry(participation_id=participation_id, actor=actor, request=request, now=now)
    return _resend_ticket_notification_locked(
        participation_id=participation_id,
        actor=actor,
        request=request,
        now=now,
    )


def staff_reconfirm_contact(*, participation_id, actor, justification, request=None, now=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_MANAGE, request=request)
    justification = _require_justification(justification)
    now = now or timezone.now()
    identity = EventParticipation.objects.select_related("person").get(pk=participation_id)
    expired = False
    with transaction.atomic():
        linked_user = User.objects.select_for_update().filter(person_id=identity.person_id).first()
        person = Person.objects.select_for_update().get(pk=identity.person_id)
        Membership.objects.select_for_update().filter(person_id=person.pk).first()
        if linked_user is not None:
            raise ValidationError({"person": "Staff-assisted Contact reconfirmation is only for Contacts without Community access."})
        validate_contact_email(person=person)
        event = Event.objects.select_for_update().get(pk=identity.event_id)
        _ensure_event_registration_actionable(event=event)
        participation = EventParticipation.objects.select_for_update().get(pk=identity.pk)
        ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
        expired = _materialize_expiry_locked(participation=participation, ticket=ticket, actor=actor, request=request, now=now)
        if expired:
            pass
        elif participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
            raise ValidationError({"reconfirmation": "This registration is not awaiting reconfirmation."})
        else:
            participation.registration_lifecycle = EventParticipation.RegistrationLifecycle.CONFIRMED
            participation.registration_lifecycle_changed_at = now
            participation.reconfirmation_deadline = None
            participation.save(update_fields=["registration_lifecycle", "registration_lifecycle_changed_at", "reconfirmation_deadline", "updated_at"])
            _audit(action=AuditEvent.Action.EVENT_REGISTRATION_RECONFIRMED, actor=actor, participation=participation, metadata={"staff_assisted": True, "justification_provided": bool(justification)}, request=request)
            enqueue_event_notification(participation=participation, kind="RECONFIRMED", ticket=ticket)
    if expired:
        raise ValidationError({"reconfirmation": "This registration has expired and can no longer be reconfirmed."})
    return participation


@transaction.atomic
def _override_registration_lifecycle_locked(*, participation_id, target_lifecycle, actor, justification, request=None, now=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE, request=request)
    justification = _require_justification(justification)
    now = now or timezone.now()
    identity = EventParticipation.objects.get(pk=participation_id)
    event = Event.objects.select_for_update().get(pk=identity.event_id)
    _ensure_event_registration_actionable(event=event)
    if target_lifecycle == EventParticipation.RegistrationLifecycle.CANCELLED and event.start_at <= now:
        raise ValidationError({"cancellation": "Cancellation is unavailable after the Event has started."})
    participation = EventParticipation.objects.select_for_update().select_related("person").get(pk=identity.pk)
    _require_capability(actor, CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE, request=request)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    ticket = Ticket.objects.select_for_update().filter(participation_id=participation.pk, is_current=True).first()
    if participation.registration_lifecycle == EventParticipation.RegistrationLifecycle.EXPIRED:
        raise ValidationError({"registration": "Expired registrations cannot be changed."})
    try:
        target_lifecycle = EventParticipation.RegistrationLifecycle(target_lifecycle)
    except ValueError as exc:
        raise ValidationError({"target_lifecycle": "Unsupported registration lifecycle."}) from exc
    previous_lifecycle = participation.registration_lifecycle
    previous_status = participation.status
    previous_reservation_units = _capacity_reservation_units(previous_lifecycle)
    effective_window = effective_registration_window(event=event, config=config)
    effective_cancellation_deadline = effective_window.cancellation_deadline if effective_window else event.start_at
    if target_lifecycle == EventParticipation.RegistrationLifecycle.CONFIRMED:
        _ensure_capacity(event=event, config=config, now=now, current_participation=participation)
        participation.status = EventParticipation.Status.REGISTERED
        participation.registration_lifecycle = target_lifecycle
        participation.reconfirmation_deadline = None
    elif target_lifecycle == EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
        _set_reconfirmation_locked(participation=participation, event=event, expected_registration_version=participation.registration_version, now=now)
    elif target_lifecycle in {EventParticipation.RegistrationLifecycle.CANCELLED, EventParticipation.RegistrationLifecycle.EXPIRED}:
        _invalidate_ticket(ticket=ticket, actor=actor, participation=participation, request=request, reason="administrative_override")
        participation.status = EventParticipation.Status.CANCELLED if target_lifecycle == EventParticipation.RegistrationLifecycle.CANCELLED else EventParticipation.Status.REGISTERED
        participation.registration_lifecycle = target_lifecycle
        participation.reconfirmation_deadline = None
    else:
        raise ValidationError({"target_lifecycle": "Unsupported administrative lifecycle target."})
    new_reservation_units = _capacity_reservation_units(target_lifecycle)
    participation.registration_lifecycle_changed_at = now
    participation.registration_version += 1
    participation.save(update_fields=["status", "registration_lifecycle", "registration_lifecycle_changed_at", "registration_version", "reconfirmation_deadline", "updated_at"])
    _audit(
        action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
        actor=actor,
        participation=participation,
        metadata={
            "operation_type": "PARTICIPATION_LIFECYCLE_OVERRIDE",
            "event_id": event.pk,
            "justification": justification,
            "previous_lifecycle": previous_lifecycle,
            "new_lifecycle": target_lifecycle,
            "previous_registration_status": previous_status,
            "new_registration_status": participation.status,
            "overridden_restriction": "CANCELLATION_DEADLINE" if target_lifecycle == EventParticipation.RegistrationLifecycle.CANCELLED else "REGISTRATION_LIFECYCLE",
            "effective_cancellation_deadline": _audit_value(effective_cancellation_deadline),
            "capacity_reservations_released": previous_reservation_units - new_reservation_units,
            "ticket_public_id": str(ticket.public_id) if ticket is not None and target_lifecycle in {EventParticipation.RegistrationLifecycle.CANCELLED, EventParticipation.RegistrationLifecycle.EXPIRED} else None,
            "justification_provided": True,
        },
        request=request,
    )
    if target_lifecycle == EventParticipation.RegistrationLifecycle.CONFIRMED:
        enqueue_event_notification(participation=participation, kind="REGISTRATION_STAFF_CREATED", ticket=ticket)
    return participation


def override_registration_lifecycle(*, participation_id, target_lifecycle, actor, justification, request=None, now=None):
    now = now or timezone.now()
    enforce_effective_expiry(participation_id=participation_id, actor=actor, request=request, now=now)
    return _override_registration_lifecycle_locked(participation_id=participation_id, target_lifecycle=target_lifecycle, actor=actor, justification=justification, request=request, now=now)


@transaction.atomic
def reinstate_cancelled_event(*, event_id, actor, reason, request=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_CANCEL, request=request)
    reason = _require_justification(reason)
    event = Event.objects.select_for_update().get(pk=event_id)
    if event.status != Event.Status.CANCELLED:
        raise ValidationError({"event": "Only cancelled Events can be reinstated."})
    if event.is_archived:
        raise ValidationError({"event": "Archived Events cannot be reinstated."})
    now = timezone.now()
    if event.start_at <= now:
        raise ValidationError({"event": "Only future Events can be reinstated."})
    event.status = Event.Status.SCHEDULED
    event.cancelled_at = None
    event.cancellation_reason = ""
    event.updated_by = actor
    event.full_clean()
    event.save(update_fields=["status", "cancelled_at", "cancellation_reason", "updated_by", "updated_at"])
    apply_significant_event_change_reconfirmation(
        event=event,
        actor=actor,
        request=request,
        now=now,
        notification_kind="EVENT_REINSTATED",
        reason="event_reinstated",
    )
    record_audit_event(action=AuditEvent.Action.EVENT_RESTORED, actor_user=actor, entity_type="Event", entity_id=event.pk, metadata={"operation": "EVENT_REINSTATED", "reason_provided": True}, request_id=(request.headers.get("X-Request-ID") if request else None), ip_address=(request.META.get("REMOTE_ADDR") if request else None))
    return event
