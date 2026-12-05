import io
import uuid
import warnings
from pathlib import PurePosixPath

from PIL import Image, ImageOps
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from audit.models import AuditEvent
from audit.services import record_audit_event
from events.media_access import private_storage_payload
from events.models import Venue, VenuePhoto, VenueSpace, VenueSpacePhoto, VenueLifecycleState
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTO_MAX_DIMENSION = 8000
PHOTO_MAX_PIXELS = 40_000_000
PHOTO_FORMATS = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp")}
PHOTO_TEXT_FIELDS = {"caption": 2000, "title": 255, "alt_text": 255}


def _require_capability(actor, capability, request=None):
    if request and (getattr(request, "current_app", "") == "admin" or getattr(request, "path_info", "").startswith("/admin/")):
        return
    if not user_has_capability(actor, capability, request=request):
        raise PermissionDenied("You do not have the required capability.")


def _require_photo_read(actor, request=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_READ, request)
    _require_capability(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_READ, request)


def _require_photo_manage(actor, request=None):
    _require_capability(actor, CapabilityDefinition.EVENTS_VENUE_MANAGE, request)
    _require_capability(actor, CapabilityDefinition.EVENTS_VENUE_OPERATIONS_MANAGE, request)


def _clean_text(value, field):
    value = str(value or "")
    if len(value) > PHOTO_TEXT_FIELDS[field]:
        raise ValidationError({field: f"{field.replace('_', ' ').title()} is too long."})
    if "<" in value or ">" in value:
        raise ValidationError({field: "HTML and markup are not permitted."})
    return value


def _owner_lock(*, owner_type, owner):
    if owner_type == "venue":
        venue = Venue.objects.select_for_update().get(pk=owner.pk)
        if venue.lifecycle_state == VenueLifecycleState.ARCHIVED:
            raise ValidationError({"venue": "Archived Venues are read-only."})
        return venue, None, VenuePhoto
    venue = Venue.objects.select_for_update().get(pk=owner.venue_id)
    space = VenueSpace.objects.select_for_update().get(pk=owner.pk)
    if venue.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue": "Archived parent Venues are read-only."})
    if space.lifecycle_state == VenueLifecycleState.ARCHIVED:
        raise ValidationError({"venue_space": "Archived Spaces are read-only."})
    return venue, space, VenueSpacePhoto


def _owner_field(owner_type):
    return "venue" if owner_type == "venue" else "space"


def _next_gallery_order(*, model, owner_field, owner_instance):
    """Return the next position while the owner row is locked by the caller."""
    last_order = (
        model.objects.select_for_update()
        .filter(**{owner_field: owner_instance}, is_active=True, is_cover=False)
        .order_by("-display_order", "-id")
        .values_list("display_order", flat=True)
        .first()
    )
    return 0 if last_order is None else last_order + 1


def _photo_projection(photo):
    return {
        "id": photo.pk,
        "caption": photo.caption,
        "title": photo.title,
        "alt_text": photo.alt_text,
        "mime_type": photo.mime_type,
        "file_size": photo.file_size,
        "width": photo.width,
        "height": photo.height,
        "display_order": photo.display_order,
        "is_cover": photo.is_cover,
        "is_active": photo.is_active,
        "created_at": photo.created_at,
        "updated_at": photo.updated_at,
    }


def _prepare_image(uploaded_file):
    if uploaded_file is None or getattr(uploaded_file, "size", 0) > PHOTO_MAX_BYTES:
        raise ValidationError({"file": "The photograph exceeds the 10 MiB size limit."})
    original_name = PurePosixPath(str(getattr(uploaded_file, "name", "photo")).replace("\\", "/")).name or "photo"
    try:
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(uploaded_file)
            image.verify()
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(uploaded_file)
            image.load()
            actual_format = image.format
            if actual_format not in PHOTO_FORMATS:
                raise ValidationError({"file": "Only JPEG, PNG and WebP photographs are supported."})
            width, height = image.size
            if width < 1 or height < 1 or width > PHOTO_MAX_DIMENSION or height > PHOTO_MAX_DIMENSION or width * height > PHOTO_MAX_PIXELS:
                raise ValidationError({"file": "The photograph dimensions exceed the safe limit."})
            image = ImageOps.exif_transpose(image)
            output = io.BytesIO()
            mime_type, extension = PHOTO_FORMATS[actual_format]
            if actual_format == "JPEG":
                image = image.convert("RGB")
            elif image.mode not in {"RGB", "RGBA", "L"}:
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            image.save(output, format=actual_format, optimize=True)
    except ValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, Image.UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError({"file": "The uploaded file is not a valid safe photograph."}) from exc
    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError):
            pass
    output.seek(0)
    return output, mime_type, extension, width, height, original_name


def _storage_key(*, owner_type, venue, space, extension):
    namespace = venue.photo_storage_namespace if owner_type == "venue" else space.photo_storage_namespace
    prefix = "venues" if owner_type == "venue" else "spaces"
    return f"{prefix}/{namespace}/photographs/{uuid.uuid4().hex}.{extension}"


def _audit(photo, actor, operation, *, owner_type, changes=None):
    record_audit_event(
        action=AuditEvent.Action.EVENT_UPDATED,
        actor_user=actor,
        entity_type="Venue" if owner_type == "venue" else "VenueSpace",
        entity_id=getattr(photo, "venue_id" if owner_type == "venue" else "space_id"),
        changes=changes or {},
        metadata={"operation": operation, "owner_type": owner_type, "owner_id": getattr(photo, f"{owner_type}_id" if owner_type == "venue" else "space_id"), "photo_id": photo.pk},
    )


@transaction.atomic
def create_photo(*, owner_type, owner, actor, uploaded_file, request=None, is_cover=False, **values):
    _require_photo_manage(actor, request)
    venue, space, model = _owner_lock(owner_type=owner_type, owner=owner)
    for field in PHOTO_TEXT_FIELDS:
        if field in values:
            values[field] = _clean_text(values[field], field)
    output, mime_type, extension, width, height, original_name = _prepare_image(uploaded_file)
    owner_field = _owner_field(owner_type)
    owner_instance = venue if owner_type == "venue" else space
    queryset = model.objects.select_for_update().filter(**{owner_field: owner_instance}, is_active=True)
    previous_cover = queryset.filter(is_cover=True).first() if is_cover else None
    next_order = _next_gallery_order(model=model, owner_field=owner_field, owner_instance=owner_instance)
    key = _storage_key(owner_type=owner_type, venue=venue, space=space, extension=extension)
    try:
        default_storage.save(key, output)
        photo_values = {"storage_object_key": key, "original_filename": original_name[:255], "mime_type": mime_type, "file_size": output.getbuffer().nbytes, "width": width, "height": height, "display_order": 0 if is_cover else next_order, "is_cover": is_cover, "is_active": True, "uploaded_by": actor, "updated_by": actor, **values}
        photo = model(**{owner_field: owner_instance}, **photo_values)
        if previous_cover:
            previous_cover.is_cover = False
            previous_cover.display_order = next_order
            previous_cover.save(update_fields=["is_cover", "display_order", "updated_at"])
        photo.full_clean()
        photo.save()
        _audit(photo, actor, "PHOTO_COVER_REPLACED" if previous_cover else "PHOTO_UPLOADED", owner_type=owner_type, changes={"cover": True} if is_cover else {})
    except Exception:
        default_storage.delete(key)
        raise
    return photo


@transaction.atomic
def update_photo(*, owner_type, owner, photo_id, actor, request=None, uploaded_file=None, **values):
    _require_photo_manage(actor, request)
    venue, space, model = _owner_lock(owner_type=owner_type, owner=owner)
    owner_instance = venue if owner_type == "venue" else space
    owner_field = _owner_field(owner_type)
    photo = model.objects.select_for_update().filter(pk=photo_id, **{owner_field: owner_instance}).first()
    if photo is None:
        raise ValidationError({"photo": "The photograph does not belong to this owner."})
    for field in PHOTO_TEXT_FIELDS:
        if field in values:
            values[field] = _clean_text(values[field], field)
    old_key = photo.storage_object_key
    new_key = None
    if uploaded_file is not None:
        output, mime_type, extension, width, height, original_name = _prepare_image(uploaded_file)
        new_key = _storage_key(owner_type=owner_type, venue=venue, space=space, extension=extension)
        try:
            default_storage.save(new_key, output)
        except Exception:
            default_storage.delete(new_key)
            raise
        values.update(storage_object_key=new_key, original_filename=original_name[:255], mime_type=mime_type, file_size=output.getbuffer().nbytes, width=width, height=height)
    requested_cover = values.pop("is_cover", None)
    if requested_cover is True and not photo.is_cover:
        prior = model.objects.select_for_update().filter(**{owner_field: owner_instance}, is_active=True, is_cover=True).exclude(pk=photo.pk).first()
        if prior:
            next_order = _next_gallery_order(model=model, owner_field=owner_field, owner_instance=owner_instance)
            prior.is_cover = False
            prior.display_order = next_order
            prior.save(update_fields=["is_cover", "display_order", "updated_at"])
        photo.is_cover = True
        photo.display_order = 0
    elif requested_cover is False and photo.is_cover:
        photo.is_cover = False
        photo.display_order = _next_gallery_order(model=model, owner_field=owner_field, owner_instance=owner_instance)
    if "is_active" in values and values["is_active"] is False:
        photo.is_active = False
    elif values.get("is_active") is True and not photo.is_active:
        if not new_key and (not old_key or not default_storage.exists(old_key)):
            raise ValidationError({"is_active": "A removed photograph requires a replacement file before reactivation."})
        if not photo.is_cover:
            photo.display_order = _next_gallery_order(model=model, owner_field=owner_field, owner_instance=owner_instance)
    for field, value in values.items():
        setattr(photo, field, value)
    photo.updated_by = actor
    try:
        photo.full_clean()
        photo.save()
        _audit(photo, actor, "PHOTO_REPLACED" if new_key else "PHOTO_UPDATED", owner_type=owner_type, changes={"cover": True} if requested_cover is not None else {})
    except Exception:
        if new_key:
            default_storage.delete(new_key)
        raise
    if new_key and old_key and old_key != new_key:
        transaction.on_commit(lambda: default_storage.delete(old_key))
    return photo


@transaction.atomic
def remove_photo(*, owner_type, owner, photo_id, actor, request=None):
    _require_photo_manage(actor, request)
    venue, space, model = _owner_lock(owner_type=owner_type, owner=owner)
    owner_instance = venue if owner_type == "venue" else space
    owner_field = _owner_field(owner_type)
    photo = model.objects.select_for_update().filter(pk=photo_id, **{owner_field: owner_instance}).first()
    if photo is None:
        raise ValidationError({"photo": "The photograph does not belong to this owner."})
    if not photo.is_active:
        return photo
    storage_key = photo.storage_object_key
    photo.is_active = False
    photo.is_cover = False
    photo.updated_by = actor
    photo.save(update_fields=["is_active", "is_cover", "updated_by", "updated_at"])
    _audit(photo, actor, "PHOTO_REMOVED", owner_type=owner_type, changes={"is_active": {"from": True, "to": False}})
    if storage_key and not model.objects.filter(storage_object_key=storage_key, is_active=True).exclude(pk=photo.pk).exists():
        transaction.on_commit(lambda: default_storage.delete(storage_key))
    return photo


@transaction.atomic
def reorder_photos(*, owner_type, owner, photo_ids, actor, request=None):
    _require_photo_manage(actor, request)
    venue, space, model = _owner_lock(owner_type=owner_type, owner=owner)
    owner_instance = venue if owner_type == "venue" else space
    owner_field = _owner_field(owner_type)
    if len(photo_ids) != len(set(photo_ids)):
        raise ValidationError({"photo_ids": "Photograph IDs must be unique."})
    rows = list(model.objects.select_for_update().filter(**{owner_field: owner_instance}, is_active=True, is_cover=False).order_by("display_order", "id"))
    if set(photo_ids) != {row.pk for row in rows}:
        raise ValidationError({"photo_ids": "The list must contain exactly this owner's active gallery photographs."})
    by_id = {row.pk: row for row in rows}
    for offset, row in enumerate(rows, start=100000):
        row.display_order = offset
        row.updated_at = timezone.now()
    model.objects.bulk_update(rows, ["display_order", "updated_at"])
    ordered = [by_id[photo_id] for photo_id in photo_ids]
    for position, row in enumerate(ordered):
        row.display_order = position
        row.updated_at = timezone.now()
    model.objects.bulk_update(ordered, ["display_order", "updated_at"])
    if ordered:
        _audit(ordered[0], actor, "PHOTO_GALLERY_REORDERED", owner_type=owner_type, changes={"count": len(ordered)})
    return ordered


def photo_access(*, photo, preview_url):
    return private_storage_payload(storage_key=photo.storage_object_key, preview_url=preview_url)


def photo_response(photo):
    return _photo_projection(photo)
