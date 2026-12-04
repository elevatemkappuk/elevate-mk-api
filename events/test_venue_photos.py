"""Stage 5 venue-photo regression specifications; execution is deferred to final hardening."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from PIL import Image
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from events.media_access import MediaAccessUnavailable, private_storage_payload
from events.models import Venue, VenuePhoto, VenueSpace, VenueSpacePhoto
from events.photo_services import _prepare_image, _storage_key
from people.models import Person
from config.test_utils import test_actor
from staff_access.models import StaffRole, StaffRoleAssignment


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


class VenuePhotoLifecycleFilterSpecifications(TestCase):
    password = "venue-photo-filter-pass"

    @classmethod
    def setUpTestData(cls):
        actor = test_actor()
        cls.user = get_user_model().objects.create_user(email="venue-photo-manager@example.invalid", password=cls.password, person_first_name="Venue", person_last_name="Manager", person_record_type=Person.RecordType.STAFF)
        StaffRoleAssignment.objects.assign_role(user=cls.user, role=StaffRole.CRM_MANAGER, assigned_by=actor)
        cls.venue = Venue.objects.create(name="Filter Venue")
        cls.other_venue = Venue.objects.create(name="Other Venue")
        cls.space = VenueSpace.objects.create(venue=cls.venue, name="Main Room")
        cls.active = VenuePhoto.objects.create(venue=cls.venue, storage_object_key="private/active.jpg", original_filename="active.jpg", mime_type="image/jpeg", display_order=0)
        cls.inactive = VenuePhoto.objects.create(venue=cls.venue, storage_object_key="private/inactive-secret.jpg", original_filename="inactive-secret.jpg", mime_type="image/jpeg", display_order=0, is_active=False)
        cls.space_inactive = VenueSpacePhoto.objects.create(space=cls.space, storage_object_key="private/space-secret.jpg", original_filename="space-secret.jpg", mime_type="image/jpeg", display_order=0, is_active=False)
        VenuePhoto.objects.create(venue=cls.other_venue, storage_object_key="private/other.jpg", mime_type="image/jpeg", display_order=0)

    def client(self):
        client = APIClient()
        response = client.post("/api/v1/auth/login/", {"email": self.user.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 200)
        return client

    def test_default_active_filter_and_explicit_filters_are_owner_scoped_and_safe(self):
        client = self.client()
        base = f"/api/v1/venues/{self.venue.pk}/photos/"
        self.assertEqual([row["id"] for row in client.get(base).json()], [self.active.pk])
        self.assertEqual([row["id"] for row in client.get(f"{base}?status=inactive").json()], [self.inactive.pk])
        all_rows = client.get(f"{base}?status=all").json()
        self.assertEqual({row["id"] for row in all_rows}, {self.active.pk, self.inactive.pk})
        self.assertTrue(all("storage_object_key" not in row and "original_filename" not in row for row in all_rows))

    def test_space_filter_and_invalid_filter(self):
        client = self.client()
        base = f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/"
        self.assertEqual([row["id"] for row in client.get(f"{base}?status=inactive").json()], [self.space_inactive.pk])
        response = client.get(f"{base}?status=removed")
        self.assertEqual(response.status_code, 400)
        self.assertIn("status", response.json())

