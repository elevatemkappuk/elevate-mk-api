"""Read-only, explicitly authorized Events storage CORS inspection.

Run with manage.py shell. Never prints credentials, object keys or signed URLs.
Does not read document bodies or change storage configuration.
"""
import json

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.storage import default_storage

from events.models import EventMedia


def inspect():
    if not settings.USE_S3_STORAGE:
        print(json.dumps({"storage": "local", "cors": "not applicable"}))
        return
    try:
        result = default_storage.connection.meta.client.get_bucket_cors(
            Bucket=default_storage.bucket_name,
        )
        print(json.dumps({"bucket_cors_rules": result.get("CORSRules", [])}))
    except ClientError as error:
        print(json.dumps({"bucket_cors_inspection": error.response.get("Error", {}).get("Code", "unknown")}))
    except BotoCoreError as error:
        print(json.dumps({"bucket_cors_inspection": type(error).__name__}))

    # The stakeholder explicitly identified this resource for investigation.
    media = EventMedia.objects.filter(pk=8, event_id=5, is_active=True, source_type="UPLOAD").first()
    if not media or not media.storage_object_key:
        print(json.dumps({"resource_header_inspection": "identified active uploaded resource unavailable"}))
        return
    for variant, origin in (("legacy", "http://localhost:4200"), ("legacy", "null"), ("no-store", "http://localhost:4200")):
        parameters = {"ResponseCacheControl": "private, no-store"} if variant == "no-store" else None
        url = default_storage.url(media.storage_object_key, expire=60, parameters=parameters)
        try:
            # A signed GET cannot be replaced by HEAD without changing its signature.
            # urlopen plus close inspects headers without consuming document bytes.
            try:
                response = urlopen(Request(url, headers={"Origin": origin}), timeout=20)
            except HTTPError as response_error:
                response = response_error
            with response:
                headers = response.headers
                print(json.dumps({
                    "variant": variant, "origin": origin, "status": response.status,
                    "content_type": headers.get("Content-Type"),
                    "allow_origin": headers.get("Access-Control-Allow-Origin"),
                    "allow_credentials": headers.get("Access-Control-Allow-Credentials"),
                    "allow_methods": headers.get("Access-Control-Allow-Methods"),
                    "allow_headers": headers.get("Access-Control-Allow-Headers"),
                    "expose_headers": headers.get("Access-Control-Expose-Headers"),
                    "accept_ranges": headers.get("Accept-Ranges"),
                    "cache_control": headers.get("Cache-Control"),
                }))
        except (URLError, OSError) as error:
            print(json.dumps({"origin": origin, "resource_header_inspection": type(error).__name__}))


inspect()
