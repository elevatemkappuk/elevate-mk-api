"""Shared configuration and parameter contracts for email-change messages."""

from math import ceil

from django.conf import settings
from django.utils import timezone


DEFAULT_EMAIL_CHANGE_TEMPLATE_ID = "29"
DEFAULT_EMAIL_CHANGE_SECURITY_TEMPLATE_ID = "30"


def email_change_template_id(*, domain, security=False):
    """Resolve shared configuration, then the domain-specific rollout fallback."""
    shared_name = (
        "BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID"
        if security
        else "BREVO_EMAIL_CHANGE_TEMPLATE_ID"
    )
    legacy_name = (
        "BREVO_COMMUNITY_EMAIL_CHANGE_SECURITY_TEMPLATE_ID"
        if security and domain == "community"
        else "BREVO_STAFF_EMAIL_CHANGE_SECURITY_TEMPLATE_ID"
        if security
        else "BREVO_COMMUNITY_EMAIL_CHANGE_TEMPLATE_ID"
        if domain == "community"
        else "BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID"
    )
    default = DEFAULT_EMAIL_CHANGE_SECURITY_TEMPLATE_ID if security else DEFAULT_EMAIL_CHANGE_TEMPLATE_ID
    return str(
        getattr(settings, shared_name, "")
        or getattr(settings, legacy_name, "")
        or default
    ).strip()


def remaining_expiry_minutes(*, expires_at):
    """Return the delivery-time, authoritative remaining lifetime in minutes."""
    return max(1, ceil((expires_at - timezone.now()).total_seconds() / 60))


def expiry_label(*, expires_at):
    minutes = remaining_expiry_minutes(expires_at=expires_at)
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour" if hours == 1 else f"{hours} hours"
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"


def verification_template_params(*, first_name, verification_url, expires_at, include_legacy_hours=False):
    minutes = remaining_expiry_minutes(expires_at=expires_at)
    params = {
        "first_name": first_name,
        "verification_url": verification_url,
        "expiry_label": expiry_label(expires_at=expires_at),
        "expires_in_minutes": minutes,
    }
    if include_legacy_hours:
        params["expires_in_hours"] = max(1, ceil(minutes / 60))
    return params


def security_template_params(*, first_name, change_completed, requested_at):
    """Build the shared event-distinguishing contract plus legacy timestamp."""
    return {
        "first_name": first_name,
        "change_completed": bool(change_completed),
        "requested_at": requested_at.isoformat(),
    }
