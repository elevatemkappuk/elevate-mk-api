"""Reference-safe compensation for Event and Event Series storage writes."""

import hashlib
import json
import logging

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connection, transaction
from django.utils import timezone

from events.models import EventMedia

logger = logging.getLogger(__name__)


def pending_marker_key(storage_key):
    return f"{storage_key}.pending"


def _storage_lock_id(storage_key):
    digest = hashlib.sha256(str(storage_key).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def coordinate_storage_key(storage_key):
    """Serialize DB references and recovery for one opaque storage key.

    PostgreSQL transaction advisory locks coordinate upload transactions and
    orphan recovery without adding domain-specific rows or a second lock table.
    Non-PostgreSQL environments retain the existing best-effort behavior used
    by lightweight unit tests; production recovery is PostgreSQL-backed.
    """
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_storage_lock_id(storage_key)])


def cleanup_new_object(storage_key, marker_key, *, operation):
    success = True
    for key in (storage_key, marker_key):
        try:
            default_storage.delete(key)
        except Exception:
            success = False
            logger.exception("Event media compensation failed.", extra={"operation": operation, "storage_reference_hash": hashlib.sha256(str(key).encode()).hexdigest()})
    return success


def cleanup_uploaded_object_after_provider_failure(storage_key, *, operation):
    """Best-effort object cleanup while retaining the marker for recovery.

    A storage provider may persist an object and then raise before returning
    its canonical key. Retaining the marker keeps that ambiguous write
    recoverable instead of deleting the only coordination evidence.
    """
    try:
        default_storage.delete(storage_key)
        return True
    except Exception:
        logger.exception("Event media provider-failure cleanup failed.", extra={"operation": operation, "storage_reference_hash": hashlib.sha256(str(storage_key).encode()).hexdigest()})
        return False


def finalize_pending_marker(marker_key, *, operation):
    try:
        default_storage.delete(marker_key)
        return True
    except Exception:
        logger.exception("Event media pending marker cleanup failed.", extra={"operation": operation, "storage_reference_hash": hashlib.sha256(str(marker_key).encode()).hexdigest()})
        return False


def save_new_object(storage_key, content, *, operation):
    coordinate_storage_key(storage_key)
    marker_key = default_storage.save(pending_marker_key(storage_key), ContentFile(json.dumps({"created_at": timezone.now().isoformat()}).encode()))
    try:
        stored_key = default_storage.save(storage_key, content)
    except Exception:
        cleanup_uploaded_object_after_provider_failure(storage_key, operation=operation)
        raise
    transaction.on_commit(lambda: finalize_pending_marker(marker_key, operation=operation))
    return stored_key, marker_key


def recover_orphaned_object(storage_key, *, reference_exists, operation, min_age_seconds=3600):
    """Recover one pending object while holding its PostgreSQL coordination lock."""
    if not storage_key:
        return False
    with transaction.atomic():
        coordinate_storage_key(storage_key)
        if reference_exists():
            return False
        marker_key = pending_marker_key(storage_key)
        try:
            with default_storage.open(marker_key, "rb") as marker_file:
                marker = json.loads(marker_file.read().decode())
            created_at = timezone.datetime.fromisoformat(marker["created_at"])
            if timezone.is_naive(created_at):
                created_at = timezone.make_aware(created_at, timezone.get_current_timezone())
            if (timezone.now() - created_at).total_seconds() < min_age_seconds:
                return False
        except (FileNotFoundError, OSError, KeyError, TypeError, ValueError):
            return False
        return cleanup_new_object(storage_key, marker_key, operation=operation)


def recover_orphaned_media(storage_key, *, min_age_seconds=3600):
    return recover_orphaned_object(
        storage_key,
        reference_exists=lambda: EventMedia.objects.filter(storage_object_key=storage_key).exists(),
        operation="EVENT_MEDIA_ORPHAN_RECOVERY",
        min_age_seconds=min_age_seconds,
    )
