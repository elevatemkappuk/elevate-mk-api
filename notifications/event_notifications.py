"""Durable Event notification scheduling.

This module only creates database jobs. Delivery is performed later by the
existing worker after commit, with delivery disabled by default.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import transaction
import uuid

from notifications.models import TransactionalEmailJob


KIND_TO_TEMPLATE_SETTING = {
    "REGISTRATION_CONFIRMED": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
    "REGISTRATION_REJOINED": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
    "REGISTRATION_STAFF_CREATED": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
    "REGISTRATION_CANCELLED": "EVENTS_TICKET_CANCELLATION_TEMPLATE_ID",
    "EVENT_CANCELLED": "EVENTS_TICKET_CANCELLATION_TEMPLATE_ID",
    "EVENT_REINSTATED": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
    "EVENT_CHANGED": "EVENTS_TICKET_RECONFIRMATION_TEMPLATE_ID",
    "RECONFIRMATION_REQUESTED": "EVENTS_TICKET_RECONFIRMATION_TEMPLATE_ID",
    "RECONFIRMED": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
    "TICKET_REPLACED": "EVENTS_TICKET_REPLACEMENT_TEMPLATE_ID",
    "TICKET_RESEND": "EVENTS_TICKET_CONFIRMATION_TEMPLATE_ID",
}


def enqueue_event_notification(*, participation, kind, ticket=None, resend_attempt_id=None):
    """Persist one versioned, privacy-safe Event notification job in-transaction."""
    if kind not in KIND_TO_TEMPLATE_SETTING:
        raise ValidationError({"notification": "Unsupported Event notification kind."})
    if ticket is not None and ticket.participation_id != participation.pk:
        raise ValidationError({"notification": "The ticket does not belong to the Event participation."})
    person = participation.person
    recipient_email = (person.primary_email or "").strip().lower()
    if not recipient_email:
        return None
    template_setting = KIND_TO_TEMPLATE_SETTING[kind]
    template_id = getattr(settings, template_setting, "")
    resource_version = participation.registration_version
    ticket_id = ticket.pk if ticket is not None else "none"
    if kind == "TICKET_RESEND":
        resend_attempt_id = resend_attempt_id or uuid.uuid4().hex
        deduplication_key = f"event:{participation.pk}:{kind}:{resource_version}:{ticket_id}:attempt:{resend_attempt_id}"
    else:
        deduplication_key = f"event:{participation.pk}:{kind}:{resource_version}:{ticket_id}"
    values = {
        "participation": participation,
        "ticket": ticket,
        "resource_version": resource_version,
        "notification_kind": kind,
        "deduplication_key": deduplication_key,
        "template_id": str(template_id or ""),
        "recipient_email": recipient_email,
        "recipient_name": " ".join(filter(None, [person.first_name, person.last_name])),
        "first_name": person.first_name,
        "expires_in_hours": 0,
        "job_type": TransactionalEmailJob.JobType.EVENT_TICKET if ticket is not None else TransactionalEmailJob.JobType.EVENT_PARTICIPATION,
    }
    if kind == "TICKET_RESEND":
        return TransactionalEmailJob.objects.create(**values)
    try:
        with transaction.atomic():
            return TransactionalEmailJob.objects.create(**values)
    except IntegrityError:
        # Only the unique deduplication key conflict is an expected race. If
        # no row exists for this key, preserve the original integrity failure
        # rather than converting an unrelated constraint failure into a
        # misleading deduplication success.
        existing = TransactionalEmailJob.objects.filter(deduplication_key=deduplication_key).first()
        if existing is None:
            raise
        return existing
