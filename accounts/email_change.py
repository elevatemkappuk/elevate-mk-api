"""Shared account-security primitives for domain-owned email changes.

Staff and Community retain separate request models because their authorization
and canonical contact-field rules differ. This module centralizes only the
security invariants that must remain identical across future entry points.
"""

import hashlib
import hmac
import secrets

from django.utils import timezone


def normalize_login_email(value):
    return str(value or "").strip().lower()


def generate_email_change_token():
    """Return a one-time bearer token for in-memory email delivery."""
    return secrets.token_urlsafe(32)


def email_change_token_digest(raw_token):
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


def email_change_token_matches(stored_digest, raw_token):
    return bool(
        stored_digest
        and hmac.compare_digest(stored_digest, email_change_token_digest(raw_token))
    )


def invalidate_other_email_change_requests(*, user_id, exclude_kind, exclude_id):
    """Invalidate incompatible pending requests for one authentication User.

    Domain request rows remain historical. Their linked pending delivery jobs
    are cancelled so delayed workers cannot materialize an obsolete credential.
    """
    from community.models import CommunityEmailChangeRequest
    from notifications.models import TransactionalEmailJob
    from staff_access.models import StaffEmailChangeRequest

    now = timezone.now()
    if exclude_kind != "staff":
        staff_ids = list(
            StaffEmailChangeRequest.objects.filter(
                user_id=user_id,
                verified_at__isnull=True,
                cancelled_at__isnull=True,
                superseded_at__isnull=True,
            ).exclude(pk=exclude_id).values_list("pk", flat=True)
        )
        StaffEmailChangeRequest.objects.filter(pk__in=staff_ids).update(
            superseded_at=now,
            cancelled_at=now,
            updated_at=now,
        )
        if staff_ids:
            TransactionalEmailJob.objects.filter(
                staff_email_change_request_id__in=staff_ids,
                status__in=(TransactionalEmailJob.Status.PENDING, TransactionalEmailJob.Status.PROCESSING),
            ).update(
                status=TransactionalEmailJob.Status.CANCELLED,
                completed_at=now,
                last_error_code="EMAIL_CHANGE_SUPERSEDED",
                updated_at=now,
            )

    if exclude_kind != "community":
        community_ids = list(
            CommunityEmailChangeRequest.objects.filter(
                user_id=user_id,
                used_at__isnull=True,
                revoked_at__isnull=True,
                superseded_at__isnull=True,
            ).exclude(pk=exclude_id).values_list("pk", flat=True)
        )
        CommunityEmailChangeRequest.objects.filter(pk__in=community_ids).update(
            superseded_at=now,
            updated_at=now,
        )
        if community_ids:
            TransactionalEmailJob.objects.filter(
                email_change_request_id__in=community_ids,
                status__in=(TransactionalEmailJob.Status.PENDING, TransactionalEmailJob.Status.PROCESSING),
            ).update(
                status=TransactionalEmailJob.Status.CANCELLED,
                completed_at=now,
                last_error_code="EMAIL_CHANGE_SUPERSEDED",
                updated_at=now,
            )
