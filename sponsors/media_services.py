"""Transactional Sponsor branding and agreement-document media workflows."""

import hashlib
import json
import logging
import uuid
from pathlib import PurePosixPath

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.media_access import api_stream_payload, private_storage_payload
from events.photo_services import PHOTO_MAX_BYTES, PHOTO_MAX_DIMENSION, PHOTO_MAX_PIXELS, _prepare_image
from events.pdf_validation import PDF_MIME, PDF_MAX_BYTES, safe_pdf_filename, validate_pdf_upload
from sponsors.models import ArrangementStatus, Sponsor, SponsorBranding, SponsorshipAgreementDocument, SponsorshipArrangement
from sponsors.services import can_manage


logger = logging.getLogger(__name__)

BRANDING_MAX_BYTES = PHOTO_MAX_BYTES
BRANDING_MAX_DIMENSION = PHOTO_MAX_DIMENSION
BRANDING_MAX_PIXELS = PHOTO_MAX_PIXELS
AGREEMENT_DOCUMENT_MAX_BYTES = PDF_MAX_BYTES
AGREEMENT_DOCUMENT_MIME = PDF_MIME


def _require_manager(actor):
    if not can_manage(actor):
        raise PermissionDenied("Sponsor management is required.")


def _require_revision(instance, expected_revision, field="expected_revision"):
    if expected_revision != instance.revision:
        raise ValidationError({field: "The record changed; refresh and retry."})


def _safe_filename(uploaded_file, *, fallback):
    filename = PurePosixPath(str(getattr(uploaded_file, "name", fallback)).replace("\\", "/")).name
    if not filename or filename in {".", ".."}:
        filename = fallback
    return filename[:255]


def _clean_filename(value):
    filename = PurePosixPath(str(value or "").replace("\\", "/")).name
    if not filename or filename in {".", ".."}:
        raise ValidationError({"original_filename": "A document filename is required."})
    return filename[:255]


def _validate_branding_upload(uploaded_file):
    if uploaded_file is None or getattr(uploaded_file, "size", 0) > BRANDING_MAX_BYTES:
        raise ValidationError({"file": "The branding image exceeds the 10 MiB size limit."})
    declared_mime = str(getattr(uploaded_file, "content_type", "") or "").lower()
    output, mime_type, extension, width, height, original_name = _prepare_image(uploaded_file)
    if declared_mime and declared_mime != mime_type:
        raise ValidationError({"file": "The declared MIME type does not match the image content."})
    if width > BRANDING_MAX_DIMENSION or height > BRANDING_MAX_DIMENSION or width * height > BRANDING_MAX_PIXELS:
        raise ValidationError({"file": "The branding image dimensions exceed the safe limit."})
    if output.getbuffer().nbytes > BRANDING_MAX_BYTES:
        raise ValidationError({"file": "The processed branding image exceeds the 10 MiB size limit."})
    return output, mime_type, extension, width, height, original_name


def _validate_document_upload(uploaded_file):
    validate_pdf_upload(uploaded_file, max_bytes=AGREEMENT_DOCUMENT_MAX_BYTES, label="PDF agreement document")
    return uploaded_file, safe_pdf_filename(uploaded_file, fallback="agreement.pdf")


def _branding_key(sponsor_id, extension):
    return f"sponsors/{sponsor_id}/branding/{uuid.uuid4().hex}.{extension}"


def _document_key(sponsor_id, arrangement_id):
    return f"sponsors/{sponsor_id}/arrangements/{arrangement_id}/agreements/{uuid.uuid4().hex}.pdf"


def _delete_if_unreferenced(model, storage_key):
    if not storage_key:
        return
    try:
        if not model.objects.filter(storage_object_key=storage_key, is_active=True).exists():
            default_storage.delete(storage_key)
    except Exception:
        logger.exception("Unable to clean up an unreferenced Sponsor media object.")


def _pending_marker_key(storage_key):
    return f"{storage_key}.pending"


def _cleanup_new_object(storage_key, marker_key, *, operation):
    success = True
    for key in (storage_key, marker_key):
        try:
            default_storage.delete(key)
        except Exception:
            success = False
            logger.exception("Sponsor media compensation failed.", extra={
                "operation": operation,
                "storage_reference_hash": hashlib.sha256(str(key).encode()).hexdigest(),
            })
    return success


def _finalize_new_object(marker_key, *, operation):
    try:
        default_storage.delete(marker_key)
        return True
    except Exception:
        # The marker is intentionally recoverable. It contains no personal
        # data and identifies only an opaque storage object.
        logger.exception("Sponsor media pending marker cleanup failed.", extra={
            "operation": operation,
            "storage_reference_hash": hashlib.sha256(str(marker_key).encode()).hexdigest(),
        })
        return False


def _save_new_object(storage_key, content, *, operation):
    marker_key = _pending_marker_key(storage_key)
    try:
        marker = json.dumps({"created_at": timezone.now().isoformat()}).encode()
        marker_key = default_storage.save(marker_key, ContentFile(marker))
        stored_key = default_storage.save(storage_key, content)
    except Exception:
        raise
    transaction.on_commit(lambda marker_key=marker_key: _finalize_new_object(marker_key, operation=operation))
    return stored_key, marker_key


def recover_orphaned_media(storage_key, *, min_age_seconds=3600):
    """Remove a pending object only when no Sponsor media row references it."""
    if not storage_key:
        return False
    referenced = (
        SponsorBranding.objects.filter(storage_object_key=storage_key).exists()
        or SponsorshipAgreementDocument.objects.filter(storage_object_key=storage_key).exists()
    )
    if referenced:
        return False
    marker_key = _pending_marker_key(storage_key)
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
    return _cleanup_new_object(storage_key, marker_key, operation="SPONSOR_MEDIA_ORPHAN_RECOVERY")


def _audit(*, entity_type, entity_id, actor, operation, sponsor_id, arrangement_id=None, changes=None, **metadata):
    payload = {
        "operation": operation,
        "outcome": "SUCCEEDED",
        "sponsor_id": sponsor_id,
        **metadata,
    }
    if arrangement_id is not None:
        payload["arrangement_id"] = arrangement_id
    return record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type=entity_type,
        entity_id=entity_id,
        changes=changes or {},
        metadata=payload,
    )


def _touch_sponsor(sponsor, actor):
    sponsor.updated_by = actor
    sponsor.revision += 1
    sponsor.save(update_fields=["updated_by", "revision", "updated_at"])


def _touch_arrangement(arrangement, actor):
    arrangement.updated_by = actor
    arrangement.revision += 1
    arrangement.save(update_fields=["updated_by", "revision", "updated_at"])


def _locked_arrangement_context(arrangement_id):
    try:
        arrangement_ref = SponsorshipArrangement.objects.get(pk=arrangement_id)
        sponsor = Sponsor.objects.select_for_update().get(pk=arrangement_ref.sponsor_id)
        arrangement = SponsorshipArrangement.objects.select_for_update().get(pk=arrangement_id)
    except (Sponsor.DoesNotExist, SponsorshipArrangement.DoesNotExist) as exc:
        raise ValidationError({"arrangement": "The requested arrangement does not exist."}) from exc
    return sponsor, arrangement


def _require_arrangement_writable(sponsor, arrangement):
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors are read-only."})
    if arrangement.status in {ArrangementStatus.TERMINATED, ArrangementStatus.CANCELLED} or arrangement.effective_status == "ENDED":
        raise ValidationError({"arrangement": "Ended or closed arrangements are read-only."})


@transaction.atomic
def upload_branding(*, sponsor_id, actor, expected_revision, uploaded_file, request=None, alt_text=""):
    _require_manager(actor)
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    _require_revision(sponsor, expected_revision)
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors are read-only."})
    output, mime_type, extension, width, height, original_name = _validate_branding_upload(uploaded_file)
    previous = SponsorBranding.objects.select_for_update().filter(sponsor=sponsor, is_active=True).first()
    key = _branding_key(sponsor.pk, extension)
    stored_key = key
    marker_key = _pending_marker_key(key)
    try:
        stored_key, marker_key = _save_new_object(key, output, operation="SPONSOR_BRANDING_UPLOAD")
        branding = SponsorBranding(
            sponsor=sponsor,
            storage_object_key=stored_key,
            original_filename=original_name,
            mime_type=mime_type,
            file_size=output.getbuffer().nbytes,
            width=width,
            height=height,
            alt_text=str(alt_text or "").strip(),
            uploaded_by=actor,
        )
        if previous:
            previous.is_active = False
            previous.revision += 1
            previous.save(update_fields=["is_active", "revision", "updated_at"])
        branding.full_clean()
        branding.save()
        _touch_sponsor(sponsor, actor)
        _audit(
            entity_type="SponsorBranding", entity_id=branding.pk, actor=actor,
            operation="SPONSOR_BRANDING_REPLACED" if previous else "SPONSOR_BRANDING_UPLOADED",
            sponsor_id=sponsor.pk, previous_id=previous.pk if previous else None,
            mime_type=mime_type, file_size=branding.file_size,
        )
    except Exception:
        _cleanup_new_object(stored_key, marker_key, operation="SPONSOR_BRANDING_UPLOAD")
        raise
    # Historical branding rows retain their immutable storage references for
    # audit/history and future snapshot generation.  Cleanup is only used for
    # an object whose database write failed before it was referenced.
    return branding


@transaction.atomic
def update_branding(*, sponsor_id, branding_id, actor, expected_revision, expected_sponsor_revision=None,
                    uploaded_file=None, request=None, **values):
    _require_manager(actor)
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    branding = SponsorBranding.objects.select_for_update().filter(pk=branding_id, sponsor=sponsor).first()
    if branding is None:
        raise ValidationError({"branding": "The branding record does not belong to this Sponsor."})
    _require_revision(branding, expected_revision)
    if expected_sponsor_revision is not None:
        _require_revision(sponsor, expected_sponsor_revision, "expected_sponsor_revision")
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors are read-only."})
    if not branding.is_active:
        raise ValidationError({"branding": "Removed branding cannot be edited."})
    if uploaded_file is not None:
        return upload_branding(
            sponsor_id=sponsor.pk, actor=actor, expected_revision=sponsor.revision,
            uploaded_file=uploaded_file, request=request, alt_text=values.get("alt_text", branding.alt_text),
        )
    if "alt_text" not in values:
        return branding
    alt_text = str(values["alt_text"] or "").strip()
    branding.alt_text = alt_text
    branding.revision += 1
    branding.full_clean()
    branding.save(update_fields=["alt_text", "revision", "updated_at"])
    _touch_sponsor(sponsor, actor)
    _audit(entity_type="SponsorBranding", entity_id=branding.pk, actor=actor,
           operation="SPONSOR_BRANDING_METADATA_UPDATED", sponsor_id=sponsor.pk,
           fields=["alt_text"])
    return branding


@transaction.atomic
def remove_branding(*, sponsor_id, branding_id, actor, expected_revision, expected_sponsor_revision=None, request=None):
    _require_manager(actor)
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    branding = SponsorBranding.objects.select_for_update().filter(pk=branding_id, sponsor=sponsor).first()
    if branding is None:
        raise ValidationError({"branding": "The branding record does not belong to this Sponsor."})
    _require_revision(branding, expected_revision)
    if expected_sponsor_revision is not None:
        _require_revision(sponsor, expected_sponsor_revision, "expected_sponsor_revision")
    if sponsor.is_archived:
        raise ValidationError({"sponsor": "Archived Sponsors are read-only."})
    if not branding.is_active:
        return branding
    storage_key = branding.storage_object_key
    branding.is_active = False
    branding.revision += 1
    branding.save(update_fields=["is_active", "revision", "updated_at"])
    _touch_sponsor(sponsor, actor)
    _audit(entity_type="SponsorBranding", entity_id=branding.pk, actor=actor,
           operation="SPONSOR_BRANDING_REMOVED", sponsor_id=sponsor.pk,
           changes={"is_active": {"from": True, "to": False}})
    # Do not delete retired assets: historical branding references remain
    # intentionally retrievable to authorized staff.
    return branding


@transaction.atomic
def upload_agreement_document(*, arrangement_id, actor, expected_revision, uploaded_file, request=None):
    _require_manager(actor)
    sponsor, arrangement = _locked_arrangement_context(arrangement_id)
    _require_revision(arrangement, expected_revision)
    _require_arrangement_writable(sponsor, arrangement)
    uploaded_file, original_name = _validate_document_upload(uploaded_file)
    key = _document_key(sponsor.pk, arrangement.pk)
    stored_key = key
    marker_key = _pending_marker_key(key)
    try:
        uploaded_file.seek(0)
        stored_key, marker_key = _save_new_object(key, uploaded_file, operation="SPONSOR_AGREEMENT_DOCUMENT_UPLOAD")
        document = SponsorshipAgreementDocument(
            arrangement=arrangement,
            storage_object_key=stored_key,
            original_filename=original_name,
            mime_type=AGREEMENT_DOCUMENT_MIME,
            file_size=uploaded_file.size,
            uploaded_by=actor,
        )
        document.full_clean()
        document.save()
        _touch_arrangement(arrangement, actor)
        _audit(entity_type="SponsorshipAgreementDocument", entity_id=document.pk, actor=actor,
               operation="SPONSOR_AGREEMENT_DOCUMENT_UPLOADED", sponsor_id=sponsor.pk,
               arrangement_id=arrangement.pk, mime_type=AGREEMENT_DOCUMENT_MIME,
               file_size=document.file_size)
    except Exception:
        _cleanup_new_object(stored_key, marker_key, operation="SPONSOR_AGREEMENT_DOCUMENT_UPLOAD")
        raise
    return document


@transaction.atomic
def update_agreement_document(*, arrangement_id, document_id, actor, expected_revision,
                              expected_arrangement_revision=None, uploaded_file=None,
                              request=None, **values):
    _require_manager(actor)
    sponsor, arrangement = _locked_arrangement_context(arrangement_id)
    _require_revision(arrangement, expected_arrangement_revision, "expected_arrangement_revision") if expected_arrangement_revision is not None else None
    document = SponsorshipAgreementDocument.objects.select_for_update().filter(pk=document_id, arrangement=arrangement).first()
    if document is None:
        raise ValidationError({"document": "The document does not belong to this arrangement."})
    _require_revision(document, expected_revision)
    _require_arrangement_writable(sponsor, arrangement)
    if not document.is_active:
        raise ValidationError({"document": "Removed documents cannot be edited."})
    if uploaded_file is not None:
        uploaded_file, original_name = _validate_document_upload(uploaded_file)
        new_key = _document_key(sponsor.pk, arrangement.pk)
        stored_key = new_key
        marker_key = _pending_marker_key(new_key)
        try:
            uploaded_file.seek(0)
            stored_key, marker_key = _save_new_object(new_key, uploaded_file, operation="SPONSOR_AGREEMENT_DOCUMENT_REPLACEMENT")
            document.is_active = False
            document.revision += 1
            document.save(update_fields=["is_active", "revision", "updated_at"])
            replacement = SponsorshipAgreementDocument(
                arrangement=arrangement,
                storage_object_key=stored_key,
                original_filename=original_name,
                mime_type=AGREEMENT_DOCUMENT_MIME,
                file_size=uploaded_file.size,
                uploaded_by=actor,
            )
            replacement.full_clean()
            replacement.save()
            _touch_arrangement(arrangement, actor)
            _audit(entity_type="SponsorshipAgreementDocument", entity_id=replacement.pk, actor=actor,
                   operation="SPONSOR_AGREEMENT_DOCUMENT_REPLACED", sponsor_id=sponsor.pk,
                   arrangement_id=arrangement.pk, mime_type=AGREEMENT_DOCUMENT_MIME,
                   file_size=replacement.file_size, replaced_document_id=document.pk)
        except Exception:
            _cleanup_new_object(stored_key, marker_key, operation="SPONSOR_AGREEMENT_DOCUMENT_REPLACEMENT")
            raise
        # The prior row and storage reference remain available as history.
        return replacement
    if "original_filename" not in values:
        return document
    document.original_filename = _clean_filename(values["original_filename"])
    document.revision += 1
    document.full_clean()
    document.save(update_fields=["original_filename", "revision", "updated_at"])
    _touch_arrangement(arrangement, actor)
    _audit(entity_type="SponsorshipAgreementDocument", entity_id=document.pk, actor=actor,
           operation="SPONSOR_AGREEMENT_DOCUMENT_METADATA_UPDATED", sponsor_id=sponsor.pk,
           arrangement_id=arrangement.pk, fields=["original_filename"])
    return document


@transaction.atomic
def remove_agreement_document(*, arrangement_id, document_id, actor, expected_revision,
                              expected_arrangement_revision=None, request=None):
    _require_manager(actor)
    sponsor, arrangement = _locked_arrangement_context(arrangement_id)
    if expected_arrangement_revision is not None:
        _require_revision(arrangement, expected_arrangement_revision, "expected_arrangement_revision")
    document = SponsorshipAgreementDocument.objects.select_for_update().filter(pk=document_id, arrangement=arrangement).first()
    if document is None:
        raise ValidationError({"document": "The document does not belong to this arrangement."})
    _require_revision(document, expected_revision)
    _require_arrangement_writable(sponsor, arrangement)
    if not document.is_active:
        return document
    storage_key = document.storage_object_key
    document.is_active = False
    document.revision += 1
    document.save(update_fields=["is_active", "revision", "updated_at"])
    _touch_arrangement(arrangement, actor)
    _audit(entity_type="SponsorshipAgreementDocument", entity_id=document.pk, actor=actor,
           operation="SPONSOR_AGREEMENT_DOCUMENT_REMOVED", sponsor_id=sponsor.pk,
           arrangement_id=arrangement.pk,
           changes={"is_active": {"from": True, "to": False}})
    # Retired agreement documents remain available to authorized staff as
    # historical evidence; storage cleanup is not part of this mutation.
    return document


def branding_access(*, branding, preview_url):
    return api_stream_payload(storage_key=branding.storage_object_key, preview_url=preview_url)


def document_access(*, document, preview_url):
    return private_storage_payload(storage_key=document.storage_object_key, preview_url=preview_url)
