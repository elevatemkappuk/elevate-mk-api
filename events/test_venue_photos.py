"""Stage 5 venue-photo regression specifications; execution is deferred to final hardening."""

from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections
from PIL import Image
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from events.media_access import MediaAccessUnavailable, private_storage_payload
from events.models import Venue, VenuePhoto, VenueSpace, VenueSpacePhoto
from events.photo_services import _prepare_image, _storage_key, create_photo, remove_photo, update_photo
from people.models import Person
from config.test_utils import test_actor
from staff_access.models import StaffRole, StaffRoleAssignment


def image_upload(fmt="PNG", name="venue.png", content_type="image/png", size=(32, 20)):
    output = BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size, (20, 80, 140, 255) if fmt == "PNG" else (20, 80, 140)).save(output, format=fmt)
    return SimpleUploadedFile(name, output.getvalue(), content_type=content_type)


class VenuePhotoValidationSpecifications(SimpleTestCase):
    def test_capability_denial_is_logged_without_storage_details(self):
        from events.photo_views import VenuePhotoBaseView

        request = SimpleNamespace(user=SimpleNamespace(pk=17))
        with self.assertLogs("events.photo_views", level="WARNING") as captured:
            response = VenuePhotoBaseView().deny(
                request,
                operation="venue_photo_delete_denied",
                venue_pk=22,
                photo_id=31,
            )

        self.assertEqual(response.status_code, 403)
        self.assertIn("venue_photo_delete_denied", captured.output[0])
        self.assertNotIn("storage", captured.output[0].lower())
        self.assertNotIn("filename", captured.output[0].lower())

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

    def authenticated_client(self):
        client = APIClient()
        response = client.post("/api/v1/auth/login/", {"email": self.user.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 200)
        return client

    def test_default_active_filter_and_explicit_filters_are_owner_scoped_and_safe(self):
        client = self.authenticated_client()
        base = f"/api/v1/venues/{self.venue.pk}/photos/"
        self.assertEqual([row["id"] for row in client.get(base).json()], [self.active.pk])
        self.assertEqual([row["id"] for row in client.get(f"{base}?status=inactive").json()], [self.inactive.pk])
        all_rows = client.get(f"{base}?status=all").json()
        self.assertEqual({row["id"] for row in all_rows}, {self.active.pk, self.inactive.pk})
        self.assertTrue(all("storage_object_key" not in row and "original_filename" not in row for row in all_rows))

    def test_space_filter_and_invalid_filter(self):
        client = self.authenticated_client()
        base = f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/"
        self.assertEqual([row["id"] for row in client.get(f"{base}?status=inactive").json()], [self.space_inactive.pk])
        response = client.get(f"{base}?status=removed")
        self.assertEqual(response.status_code, 400)
        self.assertIn("status", response.json())

    def assert_private_photo_headers(self, response):
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    def test_photo_access_and_preview_errors_are_non_cacheable(self):
        venue_access = f"/api/v1/venues/{self.venue.pk}/photos/{self.active.pk}/access/"
        space_access = f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/{self.space_inactive.pk}/access/"

        denied = APIClient().get(venue_access)
        self.assertEqual(denied.status_code, 401)
        self.assert_private_photo_headers(denied)

        client = self.authenticated_client()
        for url in (
            f"/api/v1/venues/{self.venue.pk}/photos/999999/access/",
            f"/api/v1/venues/{self.venue.pk}/photos/999999/preview/",
            f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/999999/access/",
            f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/999999/preview/",
        ):
            with self.subTest(url=url):
                response = client.get(url)
                self.assertEqual(response.status_code, 404)
                self.assert_private_photo_headers(response)

        # An inactive photo is unavailable even though the caller is authorized.
        response = client.get(space_access)
        self.assertEqual(response.status_code, 404)
        self.assert_private_photo_headers(response)

    @patch("events.media_access.default_storage")
    def test_photo_access_keeps_native_preview_revocation_aware_in_s3_mode(self, storage):
        storage.exists.return_value = True
        with override_settings(USE_S3_STORAGE=True):
            response = self.authenticated_client().get(
                f"/api/v1/venues/{self.venue.pk}/photos/{self.active.pk}/access/"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["delivery"], "api-stream")
        self.assertIsNone(response.json()["expires_in"])
        self.assertTrue(response.json()["url"].endswith("/preview/"))
        self.assert_private_photo_headers(response)

    @patch("events.photo_views.photo_access", side_effect=MediaAccessUnavailable())
    def test_photo_access_signing_failure_is_non_cacheable(self, _photo_access):
        response = self.authenticated_client().get(
            f"/api/v1/venues/{self.venue.pk}/photos/{self.active.pk}/access/"
        )
        self.assertEqual(response.status_code, 503)
        self.assert_private_photo_headers(response)

    @patch("events.photo_views.create_photo")
    def test_venue_upload_forwards_file_as_uploaded_file(self, create_photo):
        create_photo.return_value = self.active
        upload = image_upload()
        response = self.authenticated_client().post(f"/api/v1/venues/{self.venue.pk}/photos/", {"file": upload, "is_cover": "true"}, format="multipart")

        self.assertEqual(response.status_code, 201)
        forwarded = create_photo.call_args.kwargs["uploaded_file"]
        self.assertEqual(forwarded.name, upload.name)
        self.assertEqual(forwarded.size, upload.size)
        self.assertTrue(create_photo.call_args.kwargs["is_cover"])

    @patch("events.photo_views.create_photo")
    def test_space_upload_forwards_file_as_uploaded_file(self, create_photo):
        create_photo.return_value = self.space_inactive
        upload = image_upload(name="space.png")
        response = self.authenticated_client().post(f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/", {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 201)
        forwarded = create_photo.call_args.kwargs["uploaded_file"]
        self.assertEqual(forwarded.name, upload.name)
        self.assertEqual(forwarded.size, upload.size)

    def test_missing_upload_returns_validation_error_instead_of_server_error(self):
        response = self.authenticated_client().post(f"/api/v1/venues/{self.venue.pk}/photos/", {}, format="multipart")

        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.json())

    def test_invalid_image_returns_validation_error_instead_of_server_error(self):
        upload = SimpleUploadedFile("not-an-image.jpg", b"not an image", content_type="image/jpeg")
        response = self.authenticated_client().post(f"/api/v1/venues/{self.venue.pk}/photos/", {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.json())

    @patch("events.photo_views.update_photo")
    def test_venue_replacement_forwards_file_as_uploaded_file(self, update_photo):
        update_photo.return_value = self.active
        upload = image_upload(name="replacement.png")
        response = self.authenticated_client().patch(f"/api/v1/venues/{self.venue.pk}/photos/{self.active.pk}/", {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 200)
        forwarded = update_photo.call_args.kwargs["uploaded_file"]
        self.assertEqual(forwarded.name, upload.name)
        self.assertEqual(forwarded.size, upload.size)

    @patch("events.photo_views.update_photo")
    def test_space_replacement_forwards_file_as_uploaded_file(self, update_photo):
        update_photo.return_value = self.space_inactive
        upload = image_upload(name="space-replacement.png")
        response = self.authenticated_client().patch(f"/api/v1/venues/{self.venue.pk}/spaces/{self.space.pk}/photos/{self.space_inactive.pk}/", {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 200)
        forwarded = update_photo.call_args.kwargs["uploaded_file"]
        self.assertEqual(forwarded.name, upload.name)
        self.assertEqual(forwarded.size, upload.size)


class VenuePhotoOrderingSpecifications(TransactionTestCase):
    """Ordering specifications; execution remains deferred to final hardening."""

    password = "venue-photo-ordering-pass"

    def setUp(self):
        actor = test_actor()
        self.capability = patch("events.photo_services.user_has_capability", return_value=True)
        self.capability.start()
        self.addCleanup(self.capability.stop)
        for code, name in StaffRole.CANONICAL_ROLES:
            StaffRole.objects.get_or_create(
                code=code,
                defaults={"name": name, "family": StaffRole.CRM_ROLE_FAMILY, "is_active": True},
            )
        self.user = get_user_model().objects.create_user(
            email="venue-photo-ordering@example.invalid",
            password=self.password,
            person_first_name="Venue",
            person_last_name="Photo Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(user=self.user, role=StaffRole.CRM_MANAGER, assigned_by=actor)

    def _create_gallery(self, *, owner_type, owner):
        return create_photo(
            owner_type=owner_type,
            owner=owner,
            actor=self.user,
            uploaded_file=image_upload(name=f"{owner_type}-{owner.pk}-{VenuePhoto.objects.count()}.png"),
            is_cover=False,
        )

    def test_gallery_uploads_append_after_zero_and_existing_gaps(self):
        venue = Venue.objects.create(name="Gallery ordering venue")
        with patch("events.photo_services.default_storage") as storage:
            storage.save.side_effect = lambda key, output: key
            first = self._create_gallery(owner_type="venue", owner=venue)
            second = self._create_gallery(owner_type="venue", owner=venue)

            self.assertEqual([first.display_order, second.display_order], [0, 1])

            VenuePhoto.objects.create(
                venue=venue,
                storage_object_key="private/gap.png",
                original_filename="gap.png",
                mime_type="image/png",
                display_order=3,
            )
            third = self._create_gallery(owner_type="venue", owner=venue)

        self.assertEqual(third.display_order, 4)

    def test_cover_and_gallery_positions_are_independent_for_venue_and_space(self):
        venue = Venue.objects.create(name="Cover ordering venue")
        space = VenueSpace.objects.create(venue=venue, name="Cover ordering space")
        with patch("events.photo_services.default_storage") as storage:
            storage.save.side_effect = lambda key, output: key
            cover = create_photo(owner_type="venue", owner=venue, actor=self.user, uploaded_file=image_upload(name="cover.png"), is_cover=True)
            gallery = self._create_gallery(owner_type="venue", owner=venue)
            space_gallery = self._create_gallery(owner_type="space", owner=space)

        self.assertTrue(cover.is_cover)
        self.assertEqual(gallery.display_order, 0)
        self.assertEqual(space_gallery.display_order, 0)

    def test_reactivation_receives_a_new_unique_gallery_position(self):
        venue = Venue.objects.create(name="Restore ordering venue")
        with patch("events.photo_services.default_storage") as storage:
            storage.save.side_effect = lambda key, output: key
            storage.exists.return_value = True
            removed = self._create_gallery(owner_type="venue", owner=venue)
            remove_photo(owner_type="venue", owner=venue, photo_id=removed.pk, actor=self.user)
            replacement = self._create_gallery(owner_type="venue", owner=venue)
            restored = update_photo(owner_type="venue", owner=venue, photo_id=removed.pk, actor=self.user, is_active=True)

        self.assertEqual(replacement.display_order, 0)
        self.assertEqual(restored.display_order, 1)
        self.assertTrue(restored.is_active)

    def test_concurrent_uploads_use_the_owner_lock_for_distinct_positions(self):
        venue = Venue.objects.create(name="Concurrent ordering venue")

        def upload():
            close_old_connections()
            try:
                return self._create_gallery(owner_type="venue", owner=venue).display_order
            finally:
                close_old_connections()

        with patch("events.photo_services.default_storage") as storage:
            storage.save.side_effect = lambda key, output: key
            with ThreadPoolExecutor(max_workers=2) as executor:
                positions = sorted(executor.map(lambda _: upload(), range(2)))

        self.assertEqual(positions, [0, 1])

