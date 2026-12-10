from io import BytesIO
from unittest.mock import patch

from PIL import Image
from pypdf import PdfWriter
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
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
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return SimpleUploadedFile(name, output.getvalue(), content_type=content_type)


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

    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_branding_audit_events_are_projected_into_owned_sponsor_activity(self, save):
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(), "alt_text": "Primary mark", "expected_revision": 1}, format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        branding_id = response.data["id"]
        response = self.client.post(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/",
            {"file": image_upload(name="replacement.png"), "expected_revision": 2}, format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        replacement_id = response.data["id"]
        response = self.client.patch(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/{replacement_id}/",
            {"expected_revision": 1, "alt_text": "Updated mark"}, format="json",
        )
        self.assertEqual(response.status_code, 200)
        branding = SponsorBranding.objects.get(pk=replacement_id)
        response = self.client.delete(
            f"/api/v1/sponsors/{self.sponsor.pk}/branding/{replacement_id}/",
            {"expected_revision": branding.revision}, format="json",
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        operations = [item["metadata"].get("operation") for item in response.data["results"]]
        self.assertIn("SPONSOR_BRANDING_UPLOADED", operations)
        self.assertIn("SPONSOR_BRANDING_REPLACED", operations)
        self.assertIn("SPONSOR_BRANDING_METADATA_UPDATED", operations)
        self.assertIn("SPONSOR_BRANDING_REMOVED", operations)
        self.assertEqual(sum(operation is not None for operation in operations), 4)
        target_ids = {
            event.entity_id for event in AuditEvent.objects.filter(
                entity_type="SponsorBranding", metadata__sponsor_id=self.sponsor.pk,
            )
        }
        self.assertIn(str(branding_id), target_ids)
        self.assertIn(str(replacement_id), target_ids)
        other = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Other Sponsor")
        other_response = self.client.post(
            f"/api/v1/sponsors/{other.pk}/branding/",
            {"file": image_upload(name="other.png"), "expected_revision": 1}, format="multipart",
        )
        self.assertEqual(other_response.status_code, 201)
        other_activity = self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/activity/")
        self.assertEqual(other_activity.status_code, 200)
        self.assertEqual(
            sum(item["metadata"].get("operation") == "SPONSOR_BRANDING_UPLOADED" for item in other_activity.data["results"]),
            1,
        )
        self.assertEqual(self.client.get(f"/api/v1/sponsors/{other.pk}/activity/").data["results"][0]["metadata"]["operation"], "SPONSOR_BRANDING_UPLOADED")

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

        branding = SponsorBranding.objects.get(pk=branding_id)
        branding.is_active = False
        branding.save(update_fields=["is_active"])
        self.assertEqual(
            self.client.get(f"/api/v1/sponsors/{self.sponsor.pk}/branding/{branding_id}/access/").status_code,
            404,
        )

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
        self.assertEqual(
            self.client.get(
                f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/{replacement_id}/access/"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/{replacement_id}/preview/"
            ).status_code,
            404,
        )

    @patch("sponsors.media_services.default_storage.exists", return_value=True)
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_document_access_is_scoped_to_the_parent_agreement(self, save, exists):
        response = self.client.post(
            f"/api/v1/sponsors/arrangements/{self.arrangement.pk}/documents/",
            {"file": pdf_upload(), "expected_revision": 1},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        other_sponsor = Sponsor.objects.create(
            sponsor_type=SponsorType.ORGANIZATION, organization_name="Other Media Sponsor",
        )
        other_arrangement = SponsorshipArrangement.objects.create(
            sponsor=other_sponsor, scope="ORGANIZATION_WIDE",
            contribution_type=ContributionType.NON_FINANCIAL,
        )
        document_id = response.data["id"]
        self.assertEqual(
            self.client.get(
                f"/api/v1/sponsors/arrangements/{other_arrangement.pk}/documents/{document_id}/access/"
            ).status_code,
            404,
        )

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
        self.assertGreaterEqual(delete.call_count, 2)

    @patch("sponsors.media_services.default_storage.open")
    @patch("sponsors.media_services.default_storage.delete")
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_outer_transaction_rollback_leaves_recoverable_pending_object(self, save, delete, open_storage):
        from sponsors.media_services import recover_orphaned_media, upload_branding
        open_storage.return_value.__enter__.return_value.read.return_value = b'{"created_at":"2000-01-01T00:00:00+00:00"}'

        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                upload_branding(
                    sponsor_id=self.sponsor.pk,
                    actor=self.admin,
                    expected_revision=1,
                    uploaded_file=image_upload(),
                )
                raise RuntimeError("outer transaction failed")
        self.assertFalse(SponsorBranding.objects.filter(sponsor=self.sponsor).exists())
        self.assertEqual(delete.call_count, 0)
        orphan_key = save.call_args_list[1].args[0]
        self.assertTrue(recover_orphaned_media(orphan_key))
        self.assertEqual(delete.call_count, 2)

    @patch("sponsors.media_services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    @patch("sponsors.media_services.default_storage.delete", side_effect=RuntimeError("storage unavailable"))
    @patch("sponsors.media_services.default_storage.save", side_effect=lambda key, content: key)
    def test_compensation_failure_is_logged_without_deleting_historical_rows(self, save, delete, record_audit):
        from sponsors.media_services import upload_branding

        with self.assertRaises(RuntimeError):
            upload_branding(
                sponsor_id=self.sponsor.pk,
                actor=self.admin,
                expected_revision=1,
                uploaded_file=image_upload(),
            )
        self.assertFalse(SponsorBranding.objects.filter(sponsor=self.sponsor).exists())
