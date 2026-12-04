"""Stage 5 venue-photo regression specifications; execution is deferred to final hardening."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from events.media_access import MediaAccessUnavailable, private_storage_payload
from events.photo_services import _prepare_image, _storage_key


def image_upload(fmt="PNG", name="venue.png", content_type="image/png", size=(32, 20)):
    output = BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size, (20, 80, 140, 255) if fmt == "PNG" else (20, 80, 140)).save(output, format=fmt)
    return SimpleUploadedFile(name, output.getvalue(), content_type=content_type)


class VenuePhotoValidationSpecifications(SimpleTestCase):
    def test_actual_image_format_is_used_instead_of_client_mime(self):
        uploaded = image_upload(fmt="PNG", content_type="image/jpeg")
        prepared, mime_type, extension, width, height, _ = _prepare_image(uploaded)
        self.assertEqual((mime_type, extension, width, height), ("image/png", "png", 32, 20))
        self.assertGreater(prepared.getbuffer().nbytes, 0)

    def test_non_image_payload_is_rejected_even_when_named_as_supported_image(self):
        uploaded = SimpleUploadedFile("venue.jpg", b"not an image", content_type="image/jpeg")
        with self.assertRaises(ValidationError):
            _prepare_image(uploaded)

    def test_oversized_dimensions_are_rejected(self):
        uploaded = image_upload(size=(8001, 1))
        with self.assertRaises(ValidationError):
            _prepare_image(uploaded)

    def test_storage_key_contains_opaque_namespace_and_no_user_filename(self):
        venue = SimpleNamespace(photo_storage_namespace="opaque-namespace")
        key = _storage_key(owner_type="venue", venue=venue, space=None, extension="jpg")
        self.assertTrue(key.startswith("venues/opaque-namespace/photographs/"))
        self.assertNotIn("venue", key.rsplit("/", 1)[-1])


@override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=300)
class VenuePhotoPrivateAccessSpecifications(SimpleTestCase):
    def test_unsigned_or_missing_storage_fails_closed(self):
        storage = Mock(querystring_auth=False, custom_domain=None, cloudfront_signer=None, querystring_expire=300)
        storage.exists.return_value = True
        with patch("events.media_access.default_storage", storage):
            with self.assertRaises(MediaAccessUnavailable):
                private_storage_payload(storage_key="venues/opaque/photographs/a.jpg", preview_url="/preview/")

