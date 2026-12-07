import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.db import transaction

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.photo_services import _prepare_image
from events.models import Speaker, SpeakerPhoto
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


def _require(actor, capability, request=None, speaker=None, operation="SPEAKER_PHOTO"):
    if not user_has_capability(actor, capability, request=request):
        from events.speaker_services import _audit_denial
        _audit_denial(speaker=speaker, actor=actor, operation=operation, request=request)
        raise PermissionDenied("You do not have the required capability.")


def _require_revision(speaker, expected_revision):
    if expected_revision in (None, ""):
        raise ValidationError({"expected_revision": "The current Speaker revision is required."})
    if expected_revision != speaker.revision:
        raise ValidationError({"expected_revision": "The Speaker changed; refresh and retry."})


def _key(photo, extension):
    return f"speakers/{photo.storage_namespace}/photographs/{uuid.uuid4().hex}.{extension}"


def _audit(*, speaker, photo, actor, request, operation):
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="Speaker",
        entity_id=speaker.pk,
        metadata={"operation": operation, "speaker_id": speaker.pk, "photo_id": photo.pk if photo else None, "outcome": "SUCCEEDED"},
        request_id=getattr(request, "request_id", None),
    )


def _photo_projection(photo, request=None):
    from django.urls import reverse
    return {
        "id": photo.pk,
        "mime_type": photo.mime_type,
        "file_size": photo.file_size,
        "width": photo.width,
        "height": photo.height,
        "revision": photo.revision,
        "updated_at": photo.updated_at,
        "preview_url": reverse("speaker-photo-preview", kwargs={"pk": photo.speaker_id}),
    }


@transaction.atomic
def save_speaker_photo(*, speaker, actor, uploaded_file, expected_revision, request=None):
    _require(actor, CapabilityDefinition.EVENTS_EDIT, request, speaker=speaker, operation="SPEAKER_PHOTO_WRITE")
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require(actor, CapabilityDefinition.EVENTS_EDIT, request, speaker=locked, operation="SPEAKER_PHOTO_WRITE")
    _require_revision(locked, expected_revision)
    if locked.is_archived:
        raise ValidationError({"speaker": "Restore the Speaker before changing the photograph."})
    output, mime_type, extension, width, height, original_name = _prepare_image(uploaded_file)
    photo = SpeakerPhoto.objects.select_for_update().filter(speaker=locked).first()
    new_key = None
    old_key = photo.storage_object_key if photo else None
    try:
        if photo is None:
            photo = SpeakerPhoto(speaker=locked, storage_object_key="", uploaded_by=actor, updated_by=actor)
            photo.save()
        new_key = _key(photo, extension)
        default_storage.save(new_key, output)
        photo.storage_object_key = new_key
        photo.is_active = True
        photo.original_filename = original_name[:255]
        photo.mime_type = mime_type
        photo.file_size = output.getbuffer().nbytes
        photo.width = width
        photo.height = height
        photo.uploaded_by = photo.uploaded_by or actor
        photo.updated_by = actor
        photo.revision += 1 if old_key else 0
        photo.full_clean()
        photo.save()
        locked.revision += 1
        locked.updated_by = actor
        locked.save(update_fields=["revision", "updated_by", "updated_at"])
        photo.speaker_revision = locked.revision
        _audit(speaker=locked, photo=photo, actor=actor, request=request, operation="SPEAKER_PHOTO_REPLACED" if old_key else "SPEAKER_PHOTO_UPLOADED")
    except Exception:
        if new_key:
            default_storage.delete(new_key)
        raise
    if old_key and old_key != new_key:
        transaction.on_commit(lambda: default_storage.delete(old_key))
    return photo


@transaction.atomic
def remove_speaker_photo(*, speaker, actor, expected_revision, request=None):
    _require(actor, CapabilityDefinition.EVENTS_EDIT, request, speaker=speaker, operation="SPEAKER_PHOTO_REMOVE")
    locked = Speaker.objects.select_for_update().get(pk=speaker.pk)
    _require(actor, CapabilityDefinition.EVENTS_EDIT, request, speaker=locked, operation="SPEAKER_PHOTO_REMOVE")
    _require_revision(locked, expected_revision)
    photo = SpeakerPhoto.objects.select_for_update().filter(speaker=locked, is_active=True).first()
    if photo is None:
        raise ValidationError({"photo": "This Speaker has no photograph."})
    storage_key = photo.storage_object_key
    _audit(speaker=locked, photo=photo, actor=actor, request=request, operation="SPEAKER_PHOTO_REMOVED")
    photo.is_active = False
    photo.revision += 1
    photo.updated_by = actor
    photo.save(update_fields=["is_active", "revision", "updated_by", "updated_at"])
    locked.revision += 1
    locked.updated_by = actor
    locked.save(update_fields=["revision", "updated_by", "updated_at"])
    transaction.on_commit(lambda: default_storage.delete(storage_key))
    return locked
