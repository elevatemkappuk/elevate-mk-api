"""Build the backend storage configuration for local and deployed environments."""

from urllib.parse import urlparse


class StorageConfigurationError(RuntimeError):
    """Raised when explicitly enabled S3 storage is incompletely configured."""


SUPPORTED_S3_ADDRESSING_STYLES = {"virtual", "path"}
SUPPORTED_MEDIA_STORAGE_BACKENDS = {"local", "aws_s3", "railway"}
RESERVED_MEDIA_NAMESPACE = "database-backups/"
RAILWAY_STORAGE_HOST_SUFFIX = ".storageapi.dev"


def validate_media_storage_namespace(namespace):
    """Reject the reserved database-backup prefix from media configuration."""
    normalized = str(namespace or "").strip().replace("\\", "/").lstrip("/")
    if normalized == RESERVED_MEDIA_NAMESPACE.rstrip("/") or normalized.startswith(RESERVED_MEDIA_NAMESPACE):
        raise StorageConfigurationError(
            f"{RESERVED_MEDIA_NAMESPACE} is reserved for database backups and cannot be a media namespace"
        )
    return normalized


def validate_railway_endpoint_url(endpoint_url):
    """Validate Railway's S3 endpoint without contacting the provider."""
    parsed = urlparse(str(endpoint_url or "").strip())
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or not parsed.hostname
        or not (
            parsed.hostname == RAILWAY_STORAGE_HOST_SUFFIX.lstrip(".")
            or parsed.hostname.endswith(RAILWAY_STORAGE_HOST_SUFFIX)
        )
    ):
        raise StorageConfigurationError(
            "MEDIA_STORAGE_ENDPOINT_URL must be an exact HTTPS Railway storage endpoint"
        )
    return str(endpoint_url).strip().rstrip("/")


def build_storage_config(
    *,
    use_s3=False,
    backend=None,
    bucket_name="",
    region_name="",
    access_key_id="",
    secret_access_key="",
    endpoint_url="",
    querystring_expire=900,
    addressing_style="virtual",
    media_namespace="",
):
    """Return Django STORAGES configuration without contacting the provider.

    ``backend`` is the provider-independent contract.  When it is omitted,
    the legacy ``USE_S3_STORAGE`` flag selects ``aws_s3`` for rollback
    compatibility; otherwise local filesystem storage remains the default.
    """
    staticfiles = {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    }

    selected_backend = (backend or ("aws_s3" if use_s3 else "local")).strip().lower()
    if selected_backend not in SUPPORTED_MEDIA_STORAGE_BACKENDS:
        raise StorageConfigurationError(
            "MEDIA_STORAGE_BACKEND must be one of: "
            + ", ".join(sorted(SUPPORTED_MEDIA_STORAGE_BACKENDS))
        )

    validate_media_storage_namespace(media_namespace)

    if selected_backend == "local":
        return {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": staticfiles,
        }

    if addressing_style not in SUPPORTED_S3_ADDRESSING_STYLES:
        raise StorageConfigurationError(
            "AWS_S3_ADDRESSING_STYLE must be one of: "
            + ", ".join(sorted(SUPPORTED_S3_ADDRESSING_STYLES))
        )

    missing = [
        name
        for name, value in (
            ("AWS_STORAGE_BUCKET_NAME" if selected_backend == "aws_s3" else "MEDIA_STORAGE_BUCKET_NAME", bucket_name),
            ("AWS_S3_REGION_NAME" if selected_backend == "aws_s3" else "MEDIA_STORAGE_REGION", region_name),
            ("AWS_ACCESS_KEY_ID" if selected_backend == "aws_s3" else "MEDIA_STORAGE_ACCESS_KEY_ID", access_key_id),
            ("AWS_SECRET_ACCESS_KEY" if selected_backend == "aws_s3" else "MEDIA_STORAGE_SECRET_ACCESS_KEY", secret_access_key),
            *(([("MEDIA_STORAGE_ENDPOINT_URL", endpoint_url)] if selected_backend == "railway" else [])),
        )
        if not str(value).strip()
    ]
    if missing:
        raise StorageConfigurationError(
            f"{selected_backend} media storage is enabled but required settings are missing: "
            + ", ".join(missing)
        )

    if selected_backend == "railway":
        endpoint_url = validate_railway_endpoint_url(endpoint_url)

    options = {
        "bucket_name": bucket_name,
        "region_name": region_name,
        "access_key": access_key_id,
        "secret_key": secret_access_key,
        "default_acl": None,
        "querystring_auth": True,
        "querystring_expire": querystring_expire,
        "file_overwrite": False,
        "addressing_style": addressing_style,
        "object_parameters": {"CacheControl": "private, no-store"},
    }
    if endpoint_url:
        options["endpoint_url"] = endpoint_url

    return {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": options,
        },
        "staticfiles": staticfiles,
    }
