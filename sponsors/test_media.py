from io import BytesIO
from unittest.mock import patch

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from config.test_utils import test_actor
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from sponsors.models import ArrangementStatus, ContributionType, Sponsor, SponsorBranding, SponsorshipAgreementDocument, SponsorshipArrangement, SponsorType


def image_upload(*, name="brand.png", fmt="PNG", content_type="image/png"):
    output = BytesIO()
    Image.new("RGBA", (32, 20), (40, 90, 140, 255)).save(output, format=fmt)
    return SimpleUploadedFile(name, output.getvalue(), content_type=content_type)


def pdf_upload(*, name="agreement.pdf", content_type="application/pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF", content_type=content_type)


class SponsorMediaAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email="media-admin@example.invalid", password="testpass123",
            person_first_name="Media", person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer = User.objects.create_user(
            email="media-viewer@example.invalid", password="testpass123",
            person_first_name="Media", person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN), assigned_by=actor)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=actor)
        self.sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Media Sponsor")
        self.arrangement = SponsorshipArrangement.objects.create(
            sponsor=self.sponsor,
            scope="ORGANIZATION_WIDE",
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        self.client.force_authenticate(self.admin)

    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_branding_upload_replacement_metadata_removal_and_historical_storage_retention(self, save):
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(), "alt_text": "Primary mark", "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        first_id = response.data["id"]
        self.assertEqual(response.data["mime_type"], "image/png")
        self.assertEqual(response.data["width"], 32)
        self.assertEqual(response.data["height"], 20)
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(name="new.webp", fmt="WEBP", content_type="image/webp"), "expected_revision": 2},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        second_id = response.data["id"]
        self.assertFalse(SponsorBranding.objects.get(pk=first_id).is_active)
        self.assertTrue(SponsorBranding.objects.get(pk=second_id).is_active)
        response = self.client.patch(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/{second_id}/",
            {"expected_revision": 1, "alt_text": "Updated mark"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["alt_text"], "Updated mark")
        current = SponsorBranding.objects.get(pk=second_id)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(
                f"/api/v1/sponsors/{self.sponsor.pk}/branding/{second_id}/",
                {"expected_revision": current.revision},
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["is_active"])
        self.assertFalse(SponsorBranding.objects.get(pk=first_id).is_active)

    def test_branding_content_mime_mismatch_is_rejected_and_viewer_cannot_mutate(self):
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(content_type="image/jpeg"), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)
        self.client.force_authenticate(self.viewer)
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(AuditEvent.objects.filter(entity_type="SponsorAuthorization").exists())

    @patch("sponsors.media_services.default_storage.exists", return_value=True)
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_branding_access_is_parent_scoped_and_private(self, save, exists):
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(), "expected_revision": 1},
            format="multipart",
        )
        branding_id = response.data["id"]
        response = self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/branding/{branding_id}/access/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["delivery"], "api-stream")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/branding/{branding_id}/access/")
        self.assertEqual(response.status_code, 200)

    @patch("sponsors.media_services.default_storage.exists", return_value=True)
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_agreement_document_upload_metadata_access_and_removal(self, save, exists):
        response = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/",
            {"file": pdf_upload(), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        document_id = response.data["id"]
        response = self.client.get(f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/{document_id}/access/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn(response.data["delivery"], {"api-stream", "signed-url"})
        document = SponsorshipAgreementDocument.objects.get(pk=document_id)
        response = self.client.patch(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/{document_id}/",
            {"expected_revision": document.revision, "file": pdf_upload(name="signed-agreement.pdf")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["original_filename"], "signed-agreement.pdf")
        replacement_id = response.data["id"]
        document.refresh_from_db()
        self.assertFalse(document.is_active)
        self.assertNotEqual(replacement_id, document_id)
        response = self.client.delete(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/{replacement_id}/",
            {"expected_revision": response.data["revision"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["is_active"])

    def test_pdf_signature_and_closed_lifecycle_are_enforced(self):
        response = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/",
            {"file": SimpleUploadedFile("fake.pdf", b"not-pdf", content_type="application/pdf"), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)
        self.arrangement.status = ArrangementStatus.CANCELLED
        self.arrangement.save(update_fields=["status"])
        response = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/",
            {"file": pdf_upload(), "expected_revision": self.arrangement.revision},
            format="multipart",
        )
        self.assertEqual(response.status_code, 400)

    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_private_documents_are_hidden_from_viewers_and_stale_branding_is_conflict(self, save):
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        branding_id = response.data["id"]
        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/branding/{branding_id}/")
        self.assertEqual(response.status_code, 200)
        response = self.client.get(f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/")
        self.assertEqual(response.status_code, 403)
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/{branding_id}/",
            {"expected_revision": 99, "alt_text": "stale"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)

    @patch("sponsors.media_services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    @patch("sponsors.media_services.default_storage.delete")
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_branding_audit_failure_rolls_back_record_and_storage_reference(self, save, delete, record_audit):
        with self.assertRaises(RuntimeError):
            from sponsors.media_services import upload_branding
            upload_branding(
                sponsor_id=self.sponsor.pk,
                actor=self.admin,
                expected_revision=1,
                uploaded_file=image_upload(),
            )
        self.assertFalse(SponsorBranding.objects.filter(sponsor=self.sponsor).exists())
        delete.assert_called_once()
