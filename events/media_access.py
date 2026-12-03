"""Protected staff media delivery; storage URLs are never supplied by clients."""

from copy import copy

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.storage import default_storage
from django.http import Http404
from rest_framework.exceptions import APIException

from events.models import EventMedia
from staff_access.models import CapabilityDefinition
from staff_access.permissions import user_has_capability


class MediaAccessUnavailable(APIException):
    status_code = 503
    default_detail = "Media access is temporarily unavailable."
    default_code = "media_access_unavailable"


def can_read_media(*, request):
    # This CRM resource has no technical-superuser exception. Keep the shared
    # evaluator's ordinary eligibility, defaults, grants and restrictions.
    user = request.user
    if user.is_superuser:
        user = copy(user)
        user.is_superuser = False
    return user_has_capability(user, CapabilityDefinition.EVENTS_READ, request=request)


def require_uploaded_media(media):
    if media.source_type != EventMedia.SourceType.UPLOAD or not media.storage_object_key:
        raise Http404("Media preview is unavailable.")


def media_access_payload(*, media, preview_url):
    require_uploaded_media(media)
    try:
        if not default_storage.exists(media.storage_object_key):
            raise Http404("Media file is unavailable.")
        if not getattr(settings, "USE_S3_STORAGE", False):
            return {"delivery": "api-stream", "url": preview_url, "expires_in": None}

        # Bound this request alone; never lengthen a configured shorter expiry
        # or mutate the process-wide storage instance used by other callers.
        expiries = (
            getattr(settings, "AWS_QUERYSTRING_EXPIRE", 300),
            default_storage.querystring_expire,
        )
        if any(type(value) is not int or value < 1 for value in expiries):
            raise MediaAccessUnavailable()
        if not default_storage.querystring_auth:
            raise MediaAccessUnavailable()
        if default_storage.custom_domain and not default_storage.cloudfront_signer:
            raise MediaAccessUnavailable()
        ttl = min(300, *expiries)
        url = default_storage.url(
            media.storage_object_key,
            expire=ttl,
            parameters={"ResponseCacheControl": "private, no-store"},
        )
    except (FileNotFoundError, OSError):
        raise Http404("Media file is unavailable.") from None
    except (BotoCoreError, ClientError):
        # Provider exceptions can contain storage paths, URLs and credentials.
        # Return a stable safe failure; the view logs only the status and IDs.
        raise MediaAccessUnavailable() from None
    return {"delivery": "signed-url", "url": url, "expires_in": ttl}
