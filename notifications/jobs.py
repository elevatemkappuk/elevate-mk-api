import hashlib
import logging
import math
import secrets
from dataclasses import dataclass
from datetime import timedelta
from threading import Event

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from community.models import CommunityAccountInvitation, CommunityEmailChangeRequest
from staff_access.models import StaffEmailChangeRequest, StaffInvitation
from community.services import build_community_activation_url, build_community_email_change_verification_url
from notifications.email_change import (
    security_template_params,
    verification_template_params,
)
from accounts.views import build_password_reset_url
from accounts.models import User
from accounts.email_change import email_change_token_digest, generate_email_change_token
from notifications.exceptions import TransactionalEmailConfigurationError, TransactionalEmailError
from notifications.models import TransactionalEmailJob
from notifications.services import send_transactional_email, send_transactional_html_email
from people.models import Person
from memberships.models import Membership
from events.models import Event, EventParticipation, EventRegistrationConfig, Ticket


logger = logging.getLogger(__name__)

RETRY_BACKOFF_MINUTES = (1, 5, 15, 60)
MAX_WORKER_BATCH_SIZE = 100


@dataclass(frozen=True)
class TransactionalEmailJobResult:
    job_id: int
    status: str
    attempts: int = 0
    error_code: str | None = None
    provider_message_id: str | None = None


def process_transactional_email_jobs(*, limit=10):
    results = []
    for _ in range(limit):
        result = process_next_transactional_email_job()
        if result is None:
            break
        results.append(result)
    return results


def process_targeted_transactional_email_job(*, job_id):
    """Process exactly one available Event job without queue fallback."""
    if not settings.EVENTS_NOTIFICATION_DELIVERY_ENABLED:
        return TransactionalEmailJobResult(job_id, "REFUSED", error_code="EVENT_NOTIFICATION_NOT_ACTIVE")

    job, refusal = _claim_targeted_job(job_id)
    if refusal:
        return TransactionalEmailJobResult(job_id, "REFUSED", error_code=refusal)
    return _process_claimed_transactional_email_job(job)


def run_transactional_email_worker(*, poll_seconds=None, batch_size=None, stop_event=None, sleep_fn=None, on_result=None):
    poll_seconds = _validated_poll_seconds(poll_seconds)
    batch_size = _validated_batch_size(batch_size)
    stop_event = stop_event or Event()

    while not stop_event.is_set():
        results = []
        try:
            results = process_transactional_email_jobs(limit=batch_size)
        except Exception:
            logger.exception("Transactional email worker batch failed; continuing.")

        for result in results:
            logger.info(
                "Transactional email job processed. job_id=%s status=%s attempts=%s error_code=%s",
                result.job_id,
                result.status,
                result.attempts,
                result.error_code or "",
            )
            if on_result is not None:
                on_result(result)

        if not results:
            if sleep_fn is not None:
                sleep_fn(poll_seconds)
            else:
                stop_event.wait(poll_seconds)


def process_next_transactional_email_job():
    job = _claim_next_job()
    if job is None:
        return None

    return _process_claimed_transactional_email_job(job)


def _process_claimed_transactional_email_job(job):

    try:
        prepared = _prepare_send(job.id)
    except Exception:
        logger.exception("Transactional email job preparation failed. job_id=%s", job.id)
        return _mark_delivery_uncertain(job.id, "PREPARATION_ERROR")

    if prepared is None:
        return _get_result(job.id)

    try:
        if prepared.get("delivery_method") == "django_html" and not _revalidate_event_before_provider(
            job.id,
            prepared_recipient_email=prepared.get("recipient_email"),
        ):
            return _get_result(job.id)
        if prepared.get("delivery_method") == "django_html":
            result = send_transactional_html_email(
                recipient_email=prepared["recipient_email"],
                recipient_name=prepared["recipient_name"],
                subject=prepared["subject"],
                html_content=prepared["html_content"],
                attachments=prepared.get("attachments"),
            )
        else:
            result = send_transactional_email(
                recipient_email=prepared["recipient_email"],
                recipient_name=prepared["recipient_name"],
                template_id=prepared["template_id"],
                template_params=prepared["template_params"],
                attachments=prepared.get("attachments"),
            )
    except TransactionalEmailConfigurationError:
        return _record_definitive_failure(job.id, "TRANSACTIONAL_EMAIL_CONFIGURATION")
    except TransactionalEmailError:
        # The provider abstraction deliberately does not expose whether a
        # request reached Brevo. A generic provider error is therefore unsafe
        # to retry because the member may already have received the link.
        return _mark_delivery_uncertain(job.id, "TRANSACTIONAL_EMAIL_OUTCOME_UNCERTAIN")
    except Exception:
        return _mark_delivery_uncertain(job.id, "TRANSACTIONAL_EMAIL_OUTCOME_UNCERTAIN")

    return _mark_sent(job.id, getattr(result, "provider_message_id", None))


@transaction.atomic
def _claim_targeted_job(job_id):
    """Claim one exact Event job, without stale recovery or queue fallback."""
    try:
        job_id = int(job_id)
    except (TypeError, ValueError):
        return None, "INVALID_JOB_ID"
    if job_id <= 0:
        return None, "INVALID_JOB_ID"

    job = (
        TransactionalEmailJob.objects.select_for_update(skip_locked=True)
        .filter(pk=job_id)
        .first()
    )
    if job is None:
        if TransactionalEmailJob.objects.filter(pk=job_id).exists():
            return None, "JOB_LOCKED_OR_UNAVAILABLE"
        return None, "JOB_NOT_FOUND"
    if job.job_type not in {
        TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
        TransactionalEmailJob.JobType.EVENT_TICKET,
    }:
        return None, "JOB_NOT_EVENT_OWNED"
    if job.status != TransactionalEmailJob.Status.PENDING:
        return None, "JOB_NOT_PENDING"
    if job.available_at > timezone.now():
        return None, "JOB_NOT_AVAILABLE"

    now = timezone.now()
    job.status = TransactionalEmailJob.Status.PROCESSING
    job.attempts += 1
    job.locked_at = now
    job.processing_started_at = now
    job.last_error_code = ""
    job.last_error_message = ""
    job.save(update_fields=["status", "attempts", "locked_at", "processing_started_at", "last_error_code", "last_error_message", "updated_at"])
    return job, None


@transaction.atomic
def _claim_next_job():
    now = timezone.now()
    stale_before = now - timedelta(seconds=settings.TRANSACTIONAL_EMAIL_JOB_LEASE_SECONDS)
    stale_query = TransactionalEmailJob.objects.filter(
        status=TransactionalEmailJob.Status.PROCESSING,
        locked_at__lt=stale_before,
    )
    if not settings.EVENTS_NOTIFICATION_DELIVERY_ENABLED:
        stale_query = stale_query.exclude(job_type__in=[TransactionalEmailJob.JobType.EVENT_PARTICIPATION, TransactionalEmailJob.JobType.EVENT_TICKET])
    stale_query.update(
        status=TransactionalEmailJob.Status.DELIVERY_UNCERTAIN,
        completed_at=now,
        locked_at=None,
        last_error_code="STALE_PROCESSING",
        last_error_message="Processing lease expired; delivery outcome is uncertain.",
    )
    ready_query = TransactionalEmailJob.objects.select_for_update(skip_locked=True).filter(
        status=TransactionalEmailJob.Status.PENDING,
        available_at__lte=now,
    )
    if not settings.EVENTS_NOTIFICATION_DELIVERY_ENABLED:
        ready_query = ready_query.exclude(
            job_type__in=[TransactionalEmailJob.JobType.EVENT_PARTICIPATION, TransactionalEmailJob.JobType.EVENT_TICKET]
        )
    job = ready_query.order_by("available_at", "id").first()
    if job is None:
        return None
    job.status = TransactionalEmailJob.Status.PROCESSING
    job.attempts += 1
    job.locked_at = now
    job.processing_started_at = now
    job.last_error_code = ""
    job.last_error_message = ""
    job.save(update_fields=["status", "attempts", "locked_at", "processing_started_at", "last_error_code", "last_error_message", "updated_at"])
    return job


@transaction.atomic
def _prepare_send(job_id):
    # Resource rows are always locked before their delivery job. Redemption,
    # cancellation, and resend use the same order to avoid deadlocks.
    job = TransactionalEmailJob.objects.get(pk=job_id)
    if job.job_type == TransactionalEmailJob.JobType.COMMUNITY_EMAIL_CHANGE:
        return _prepare_email_change_send(job)
    if job.job_type == TransactionalEmailJob.JobType.COMMUNITY_EMAIL_CHANGE_SECURITY:
        return _prepare_email_change_security_send(job)
    if job.job_type == TransactionalEmailJob.JobType.STAFF_INVITATION:
        return _prepare_staff_invitation_send(job)
    if job.job_type == TransactionalEmailJob.JobType.STAFF_EMAIL_CHANGE:
        return _prepare_staff_email_change_send(job)
    if job.job_type == TransactionalEmailJob.JobType.STAFF_EMAIL_CHANGE_SECURITY:
        return _prepare_staff_email_change_security_send(job)
    if job.job_type == TransactionalEmailJob.JobType.ADMIN_PASSWORD_RESET:
        return _prepare_administrative_password_reset_send(job)
    if job.job_type in {
        TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
        TransactionalEmailJob.JobType.EVENT_TICKET,
    }:
        return _prepare_event_send(job)
    invitation_id = job.invitation_id
    invitation = CommunityAccountInvitation.objects.select_for_update().get(pk=invitation_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    person = Person.objects.select_for_update().get(pk=invitation.person_id)
    user = get_user_model().objects.select_for_update().filter(person_id=person.id).first()

    if not _eligible_for_activation(person=person, invitation=invitation, user=user):
        _cancel_job(job, "INVITATION_NOT_ELIGIBLE")
        return None

    now = timezone.now()
    raw_token = generate_email_change_token()
    invitation.token_hash = email_change_token_digest(raw_token)
    invitation.expires_at = now + timedelta(hours=settings.COMMUNITY_ACTIVATION_EXPIRY_HOURS)
    invitation.save(update_fields=["token_hash", "expires_at", "updated_at"])
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "first_name": job.first_name,
        "template_id": job.template_id,
        "expires_in_hours": job.expires_in_hours,
        "template_params": {
            "first_name": job.first_name,
            "activation_url": build_community_activation_url(invitation=invitation, token=raw_token),
            "expires_in_hours": job.expires_in_hours,
        },
    }


def _prepare_event_send(job):
    """Prepare an Event job under ordered resource locks; provider calls happen after commit."""
    if not settings.EVENTS_NOTIFICATION_DELIVERY_ENABLED:
        locked_job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
        locked_job.status = TransactionalEmailJob.Status.PENDING
        locked_job.attempts = max(0, locked_job.attempts - 1)
        locked_job.locked_at = None
        locked_job.last_error_code = ""
        locked_job.last_error_message = ""
        locked_job.save(update_fields=["status", "attempts", "locked_at", "last_error_code", "last_error_message", "updated_at"])
        return None
    if job.participation_id is None:
        locked_job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
        _cancel_job(locked_job, "EVENT_NOTIFICATION_RESOURCE_MISSING")
        return None
    participation_identity = EventParticipation.objects.only("event_id", "person_id").get(pk=job.participation_id)
    User.objects.select_for_update().filter(person_id=participation_identity.person_id).first()
    person = Person.objects.select_for_update().get(pk=participation_identity.person_id)
    membership = Membership.objects.select_for_update().filter(person_id=person.pk).first()
    event = Event.objects.select_for_update().get(pk=participation_identity.event_id)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    participation = EventParticipation.objects.select_for_update().select_related("event", "person").get(pk=job.participation_id)
    ticket = None
    if job.ticket_id is not None:
        ticket = Ticket.objects.select_for_update().get(pk=job.ticket_id)
    locked_job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if locked_job.status != TransactionalEmailJob.Status.PROCESSING:
        return None
    if locked_job.participation_id != participation.pk or locked_job.ticket_id != getattr(ticket, "pk", None):
        _cancel_job(locked_job, "EVENT_NOTIFICATION_OBSOLETE")
        return None
    error_code = _event_notification_eligibility_error(
        job=locked_job,
        participation=participation,
        ticket=ticket,
        membership=membership,
        policy=config.eligibility_policy if config is not None else None,
    )
    if error_code:
        _cancel_job(locked_job, error_code)
        return None
    locked_job.recipient_email = _normalize_event_recipient(participation.person.primary_email)
    locked_job.recipient_name = " ".join(filter(None, [participation.person.first_name, participation.person.last_name]))
    locked_job.first_name = participation.person.first_name
    return _prepare_event_html_send(locked_job=locked_job, participation=participation, ticket=ticket)


def _prepare_event_html_send(*, locked_job, participation, ticket):
    """Prepare an explicitly selected Django-rendered Event delivery."""
    from notifications.event_templates import render_event_notification

    from notifications.event_notifications import KIND_TO_TEMPLATE_SETTING
    if locked_job.notification_kind not in KIND_TO_TEMPLATE_SETTING:
        _cancel_job(locked_job, "EVENT_NOTIFICATION_KIND_UNSUPPORTED")
        return None
    qr_kinds = {
        "REGISTRATION_CONFIRMED", "REGISTRATION_STAFF_CREATED", "REGISTRATION_REJOINED",
        "RECONFIRMED", "TICKET_RESEND", "TICKET_REPLACED",
    }
    if locked_job.notification_kind in qr_kinds and ticket is None:
        _cancel_job(locked_job, "EVENT_NOTIFICATION_TICKET_NOT_CURRENT")
        return None
    try:
        rendered = render_event_notification(
            participation=participation,
            notification_kind=locked_job.notification_kind,
            ticket=ticket,
            resource_version=locked_job.resource_version,
        )
        attachments = None
        if rendered["context"].get("ticket", {}).get("qr_available"):
            from events.credentials import SecureTicketCredentialService
            from events.registration_services import render_opaque_ticket_qr_png
            credential = SecureTicketCredentialService().decrypt(ticket=ticket)
            attachments = [{
                "name": "elevate-mk-ticket.png",
                "content": render_opaque_ticket_qr_png(f"EMK-TICKET-1.{ticket.public_id}.{credential}"),
            }]
    except Exception:
        _cancel_job(locked_job, "EVENT_NOTIFICATION_RENDER_FAILED")
        return None
    locked_job.save(update_fields=["recipient_email", "recipient_name", "first_name", "updated_at"])
    return {
        "job_id": locked_job.id,
        "delivery_method": "django_html",
        "resource_version": locked_job.resource_version,
        "ticket_id": locked_job.ticket_id,
        "recipient_email": locked_job.recipient_email,
        "recipient_name": locked_job.recipient_name,
        "subject": rendered["subject"],
        "html_content": rendered["html"],
        "attachments": attachments,
    }


def _event_notification_eligibility_error(*, job, participation, ticket, membership=None, policy=None, now=None):
    """Return a safe cancellation code for the current notification state."""
    now = now or timezone.now()
    if job.resource_version != participation.registration_version:
        return "EVENT_NOTIFICATION_OBSOLETE"
    if not participation.person.primary_email:
        return "EVENT_NOTIFICATION_RECIPIENT_UNAVAILABLE"
    try:
        validate_email(participation.person.primary_email)
    except ValidationError:
        return "EVENT_NOTIFICATION_RECIPIENT_UNAVAILABLE"

    kind = job.notification_kind
    if kind in {"EVENT_CHANGED", "RECONFIRMATION_REQUESTED", "EVENT_REINSTATED"}:
        if participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION:
            return "EVENT_NOTIFICATION_OBSOLETE"
        if participation.reconfirmation_deadline is None or now >= participation.reconfirmation_deadline:
            return "EVENT_NOTIFICATION_OBSOLETE"
        if participation.event.status in {participation.event.Status.CANCELLED, participation.event.Status.COMPLETED} or participation.event.is_archived:
            return "EVENT_NOTIFICATION_OBSOLETE"
    elif kind == "REGISTRATION_CANCELLED":
        if participation.registration_lifecycle != EventParticipation.RegistrationLifecycle.CANCELLED:
            return "EVENT_NOTIFICATION_OBSOLETE"
    elif kind == "EVENT_CANCELLED":
        if participation.event.status != participation.event.Status.CANCELLED:
            return "EVENT_NOTIFICATION_OBSOLETE"

    ticket_kinds = {
        "REGISTRATION_CONFIRMED", "REGISTRATION_STAFF_CREATED", "REGISTRATION_REJOINED",
        "RECONFIRMED", "TICKET_RESEND", "TICKET_REPLACED",
    }
    if kind in ticket_kinds:
        if ticket is None or ticket.participation_id != participation.pk:
            return "EVENT_NOTIFICATION_TICKET_NOT_CURRENT"
        from events.registration_services import evaluate_ticket_validity
        if ticket.is_current is False or not evaluate_ticket_validity(
            ticket=ticket,
            membership=membership,
            policy=policy,
            now=now,
        )["valid"]:
            return "EVENT_NOTIFICATION_TICKET_NOT_CURRENT"
    return None


def _normalize_event_recipient(value):
    return (value or "").strip().lower()


@transaction.atomic
def _revalidate_event_before_provider(job_id, *, prepared_recipient_email=None):
    """Recheck Event eligibility after preparation and before provider submission.

    The transaction is intentionally committed before the provider call. This
    final check narrows, but cannot eliminate, the race between database state
    validation and an external request.
    """
    if not settings.EVENTS_NOTIFICATION_DELIVERY_ENABLED:
        job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
        if job.job_type in {TransactionalEmailJob.JobType.EVENT_PARTICIPATION, TransactionalEmailJob.JobType.EVENT_TICKET} and job.status == TransactionalEmailJob.Status.PROCESSING:
            job.status = TransactionalEmailJob.Status.PENDING
            job.attempts = max(0, job.attempts - 1)
            job.locked_at = None
            job.last_error_code = ""
            job.last_error_message = ""
            job.save(update_fields=["status", "attempts", "locked_at", "last_error_code", "last_error_message", "updated_at"])
        else:
            _cancel_job(job, "EVENT_NOTIFICATION_NOT_ACTIVE")
        return False

    job = TransactionalEmailJob.objects.get(pk=job_id)
    if job.job_type not in {
        TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
        TransactionalEmailJob.JobType.EVENT_TICKET,
    } or job.status != TransactionalEmailJob.Status.PROCESSING:
        return False
    if job.participation_id is None:
        locked_job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
        _cancel_job(locked_job, "EVENT_NOTIFICATION_RESOURCE_MISSING")
        return False

    participation_identity = EventParticipation.objects.only("event_id", "person_id").get(pk=job.participation_id)
    User.objects.select_for_update().filter(person_id=participation_identity.person_id).first()
    person = Person.objects.select_for_update().get(pk=participation_identity.person_id)
    membership = Membership.objects.select_for_update().filter(person_id=person.pk).first()
    event = Event.objects.select_for_update().get(pk=participation_identity.event_id)
    config = EventRegistrationConfig.objects.select_for_update().filter(event_id=event.pk).first()
    participation = EventParticipation.objects.select_for_update().select_related("event", "person").get(pk=job.participation_id)
    ticket = Ticket.objects.select_for_update().get(pk=job.ticket_id) if job.ticket_id is not None else None
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
    if job.job_type not in {
        TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
        TransactionalEmailJob.JobType.EVENT_TICKET,
    } or job.status != TransactionalEmailJob.Status.PROCESSING:
        return False
    if job.participation_id != participation.pk or job.ticket_id != getattr(ticket, "pk", None):
        _cancel_job(job, "EVENT_NOTIFICATION_OBSOLETE")
        return False
    error_code = _event_notification_eligibility_error(
        job=job,
        participation=participation,
        ticket=ticket,
        membership=membership,
        policy=config.eligibility_policy if config is not None else None,
    )
    if error_code:
        _cancel_job(job, error_code)
        return False
    if prepared_recipient_email is None:
        prepared_recipient_email = job.recipient_email
    if _normalize_event_recipient(prepared_recipient_email) != _normalize_event_recipient(participation.person.primary_email):
        _cancel_job(job, "EVENT_NOTIFICATION_OBSOLETE")
        return False
    return True


def _prepare_email_change_send(job):
    change_request = CommunityEmailChangeRequest.objects.select_for_update().select_related("person", "user").get(pk=job.email_change_request_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if not change_request.is_current or change_request.expires_at <= timezone.now():
        _cancel_job(job, "EMAIL_CHANGE_NOT_CURRENT")
        return None
    if not change_request.user.is_active or not change_request.user.has_usable_password():
        _cancel_job(job, "EMAIL_CHANGE_NOT_ELIGIBLE")
        return None
    raw_token = generate_email_change_token()
    change_request.token_hash = email_change_token_digest(raw_token)
    change_request.save(update_fields=["token_hash", "updated_at"])
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "template_id": job.template_id,
        "template_params": verification_template_params(
            first_name=job.first_name,
            verification_url=build_community_email_change_verification_url(request=change_request, token=raw_token),
            expires_at=change_request.expires_at,
        ),
    }


def _prepare_email_change_security_send(job):
    change_request = CommunityEmailChangeRequest.objects.select_for_update().select_related("person", "user").get(pk=job.email_change_request_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if change_request.used_at is None:
        _cancel_job(job, "EMAIL_CHANGE_NOT_COMPLETED")
        return None
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "template_id": job.template_id,
        "template_params": security_template_params(
            first_name=job.first_name,
            change_completed=True,
            requested_at=change_request.created_at,
        ),
    }


def _prepare_staff_invitation_send(job):
    invitation = StaffInvitation.objects.select_for_update().get(pk=job.staff_invitation_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if invitation.accepted_at or invitation.revoked_at or invitation.superseded_at or invitation.expires_at <= timezone.now():
        _cancel_job(job, "STAFF_INVITATION_NOT_CURRENT")
        return None
    raw_token = secrets.token_urlsafe(32)
    invitation.token_hash = email_change_token_digest(raw_token)
    invitation.save(update_fields=["token_hash", "updated_at"])
    from staff_access.models import StaffRole
    role = StaffRole.objects.filter(code=(invitation.pending_role_codes or [None])[0]).first()
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "template_id": job.template_id,
        "template_params": {
            "first_name": job.first_name,
            "role_name": role.name if role else "Elevate MK staff",
            "invitation_url": f"{settings.CRM_FRONTEND_URL.rstrip('/')}/staff/invitation/accept?invitation={invitation.public_id}&token={raw_token}",
            "expires_at": invitation.expires_at.isoformat(),
        },
    }


def _prepare_staff_email_change_send(job):
    change = StaffEmailChangeRequest.objects.select_for_update().select_related("user__person").get(pk=job.staff_email_change_request_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if change.verified_at or change.cancelled_at or change.superseded_at or change.expires_at <= timezone.now() or not change.user.is_active:
        _cancel_job(job, "STAFF_EMAIL_CHANGE_NOT_CURRENT")
        return None
    raw_token = secrets.token_urlsafe(32)
    change.token_hash = email_change_token_digest(raw_token)
    change.save(update_fields=["token_hash", "updated_at"])
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "template_id": job.template_id,
        "template_params": verification_template_params(
            first_name=job.first_name,
            verification_url=f"{settings.CRM_FRONTEND_URL.rstrip('/')}/staff/email-change/verify/{change.pk}/{raw_token}",
            expires_at=change.expires_at,
            include_legacy_hours=True,
        ),
    }


def _prepare_staff_email_change_security_send(job):
    change = StaffEmailChangeRequest.objects.select_for_update().select_related("user__person").get(pk=job.staff_email_change_request_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if change.cancelled_at or change.superseded_at or change.expires_at <= timezone.now() or not change.user.is_active:
        _cancel_job(job, "STAFF_EMAIL_CHANGE_NOT_CURRENT")
        return None
    return {
        "recipient_email": job.recipient_email,
        "recipient_name": job.recipient_name,
        "template_id": job.template_id,
        "template_params": security_template_params(
            first_name=job.first_name,
            change_completed=False,
            requested_at=change.created_at,
        ),
    }


def _prepare_administrative_password_reset_send(job):
    user = get_user_model().objects.select_for_update().select_related("person").get(pk=job.password_reset_user_id)
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job.pk)
    if (
        not user.is_active
        or user.account_lifecycle_state != user.AccountLifecycleState.ACTIVE
        or not user.has_usable_password()
    ):
        _cancel_job(job, "PASSWORD_RESET_ACCOUNT_NOT_ELIGIBLE")
        return None
    # Resolve the recipient at delivery preparation time so a pending job never
    # sends a recovery credential to an obsolete login address.
    job.recipient_email = user.email
    job.recipient_name = user.get_full_name() or ""
    job.first_name = user.person.first_name
    job.save(update_fields=["recipient_email", "recipient_name", "first_name", "updated_at"])
    return {
        "recipient_email": user.email,
        "recipient_name": user.get_full_name() or None,
        "template_id": job.template_id,
        "template_params": {
            "reset_url": build_password_reset_url(user=user, frontend_url=settings.CRM_FRONTEND_URL),
        },
    }


def _eligible_for_activation(*, person, invitation, user):
    if not invitation.is_current:
        return False
    if invitation.token_hash is not None and invitation.expires_at <= timezone.now():
        return False
    if person.record_type != Person.RecordType.BUSINESS or person.archived_at is not None:
        return False
    if not Membership.objects.filter(person=person, status=Membership.Status.ACTIVE).exists():
        return False
    if user is not None:
        return False
    return True


@transaction.atomic
def _mark_sent(job_id, provider_message_id):
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
    now = timezone.now()
    job.status = TransactionalEmailJob.Status.SENT
    job.sent_at = now
    job.completed_at = now
    job.locked_at = None
    job.provider_message_id = (provider_message_id or "")[:255]
    job.save(update_fields=["status", "sent_at", "completed_at", "locked_at", "provider_message_id", "updated_at"])
    return TransactionalEmailJobResult(job.id, job.status, job.attempts, provider_message_id=job.provider_message_id or None)


@transaction.atomic
def _record_definitive_failure(job_id, error_code):
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
    now = timezone.now()
    if job.attempts >= job.max_attempts:
        job.status = TransactionalEmailJob.Status.FAILED
        job.completed_at = now
    else:
        delay = RETRY_BACKOFF_MINUTES[min(job.attempts - 1, len(RETRY_BACKOFF_MINUTES) - 1)]
        job.status = TransactionalEmailJob.Status.PENDING
        job.available_at = now + timedelta(minutes=delay)
    job.locked_at = None
    job.last_error_code = error_code
    job.last_error_message = "Transactional email failed before provider acceptance."
    job.save(update_fields=["status", "available_at", "completed_at", "locked_at", "last_error_code", "last_error_message", "updated_at"])
    return TransactionalEmailJobResult(job.id, job.status, job.attempts, error_code=error_code)


@transaction.atomic
def _mark_delivery_uncertain(job_id, error_code):
    job = TransactionalEmailJob.objects.select_for_update().get(pk=job_id)
    job.status = TransactionalEmailJob.Status.DELIVERY_UNCERTAIN
    job.completed_at = timezone.now()
    job.locked_at = None
    job.last_error_code = error_code
    job.last_error_message = "Delivery outcome is uncertain; automatic retry is disabled."
    job.save(update_fields=["status", "completed_at", "locked_at", "last_error_code", "last_error_message", "updated_at"])
    return TransactionalEmailJobResult(job.id, job.status, job.attempts, error_code=error_code)


@transaction.atomic
def _cancel_job(job, error_code):
    job.status = TransactionalEmailJob.Status.CANCELLED
    job.completed_at = timezone.now()
    job.locked_at = None
    job.last_error_code = error_code
    job.last_error_message = "Transactional email job is no longer eligible for delivery."
    job.save(update_fields=["status", "completed_at", "locked_at", "last_error_code", "last_error_message", "updated_at"])


def _get_result(job_id):
    job = TransactionalEmailJob.objects.get(pk=job_id)
    return TransactionalEmailJobResult(job.id, job.status, job.attempts, error_code=job.last_error_code or None)


def _validated_poll_seconds(value):
    value = settings.TRANSACTIONAL_EMAIL_WORKER_POLL_SECONDS if value is None else value
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = 3.0
    return value if math.isfinite(value) and value > 0 else 3.0


def _validated_batch_size(value):
    value = settings.TRANSACTIONAL_EMAIL_WORKER_BATCH_SIZE if value is None else value
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 20
    return max(1, min(value, MAX_WORKER_BATCH_SIZE))
