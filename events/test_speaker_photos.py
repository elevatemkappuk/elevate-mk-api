"""Phase 4 Speaker photograph coverage; deferred until final hardening."""

from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from PIL import Image

from audit.models import AuditEvent
from events.models import Speaker, SpeakerPhoto
from events.speaker_photo_services import remove_speaker_photo, save_speaker_photo
from accounts.models import User
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment


JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00" + bytes(range(1, 64)) +
    b"\xff\xc0\x00\x11\x08\x00\x01\x00\x01\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\xd2\xcf\x20\xff\xd9"
)


def upload(name="speaker.jpg", content=JPEG, content_type="image/jpeg"):
    if content is JPEG:
        image = Image.new("RGB", (1, 1), color=(32, 96, 128))
        output = BytesIO()
        image.save(output, format="JPEG")
        content = output.getvalue()
    return SimpleUploadedFile(name, content, content_type=content_type)


class SpeakerPhotoServiceTests(TestCase):
    def setUp(self):
        self.speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        self.actor = None

    @patch("events.speaker_photo_services.user_has_capability", return_value=True)
    @patch("events.speaker_photo_services.default_storage.save", side_effect=lambda key, content: key)
    def test_upload_is_optional_and_owned_by_one_speaker(self, _save, _allowed):
        photo = save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)
        self.assertEqual(photo.speaker_id, self.speaker.pk)
        self.assertEqual(SpeakerPhoto.objects.filter(speaker=self.speaker).count(), 1)
        self.assertEqual(Speaker.objects.get(pk=self.speaker.pk).revision, 2)

    @patch("events.speaker_photo_services.user_has_capability", return_value=False)
    def test_upload_requires_profile_edit_capability(self, _allowed):
        with self.assertRaises(PermissionDenied):
            save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)

    @patch("events.speaker_photo_services.user_has_capability", return_value=True)
    def test_invalid_content_is_rejected(self, _allowed):
        with self.assertRaises(ValidationError):
            save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(content=b"not-an-image"), expected_revision=1)

    @patch("events.speaker_photo_services.user_has_capability", return_value=True)
    @patch("events.speaker_photo_services.default_storage.save", side_effect=lambda key, content: key)
    @patch("events.speaker_photo_services.default_storage.delete")
    def test_replacement_requires_revision_and_preserves_previous_on_failure(self, _delete, _save, _allowed):
        photo = save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)
        with self.assertRaises(ValidationError):
            save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(content=b"bad"), expected_revision=2)
        self.assertEqual(SpeakerPhoto.objects.get(pk=photo.pk).storage_object_key, photo.storage_object_key)
        with self.assertRaises(ValidationError):
            save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)

    @patch("events.speaker_photo_services.user_has_capability", return_value=True)
    @patch("events.speaker_photo_services.default_storage.save", side_effect=lambda key, content: key)
    @patch("events.speaker_photo_services.default_storage.delete")
    def test_removal_preserves_speaker_and_assignments_and_increments_revision(self, _delete, _save, _allowed):
        save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)
        updated = remove_speaker_photo(speaker=self.speaker, actor=self.actor, expected_revision=2)
        self.assertEqual(updated.pk, self.speaker.pk)
        self.assertFalse(SpeakerPhoto.objects.get(speaker=self.speaker).is_active)
        self.assertEqual(Speaker.objects.get(pk=self.speaker.pk).revision, 3)

    @patch("events.speaker_photo_services.user_has_capability", return_value=True)
    @patch("events.speaker_photo_services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    @patch("events.speaker_photo_services.default_storage.save", side_effect=lambda key, content: key)
    @patch("events.speaker_photo_services.default_storage.delete")
    def test_audit_failure_rolls_back_photo_mutation(self, _delete, _save, _audit, _allowed):
        with self.assertRaises(RuntimeError):
            save_speaker_photo(speaker=self.speaker, actor=self.actor, uploaded_file=upload(), expected_revision=1)
        self.assertFalse(SpeakerPhoto.objects.filter(speaker=self.speaker).exists())
        self.assertEqual(Speaker.objects.get(pk=self.speaker.pk).revision, 1)


class SpeakerPhotoEndpointTests(TestCase):
    def setUp(self):
        self.speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        self.user = User.objects.create_user(
            email="speaker-photo-user@example.com", password="password",
            person_first_name="Speaker", person_last_name="Photo",
            person_record_type=Person.RecordType.STAFF,
        )
        self.bootstrap = User.objects.create_superuser(
            email="speaker-photo-bootstrap@example.com", password="password",
            person_first_name="Speaker", person_last_name="Bootstrap",
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.user, role=StaffRole.CRM_ADMIN, assigned_by=self.bootstrap,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @patch("events.speaker_photo_views.user_has_capability", return_value=True)
    @patch("events.speaker_photo_views.save_speaker_photo")
    def test_upload_endpoint_forwards_file_as_uploaded_file(self, save_photo, _allowed):
        saved = SpeakerPhoto(speaker=self.speaker, storage_object_key="speakers/test.jpg", mime_type="image/jpeg", file_size=1, width=1, height=1, revision=1, updated_at=timezone.now())
        saved.speaker_revision = 2
        save_photo.return_value = saved
        response = self.client.post(f"/api/v1/speakers/{self.speaker.pk}/photo/", {"file": upload(), "expected_revision": "1"}, format="multipart")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(save_photo.call_args.kwargs["expected_revision"], 1)
        self.assertEqual(save_photo.call_args.kwargs["uploaded_file"].name, "speaker.jpg")

