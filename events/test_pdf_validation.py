from io import BytesIO
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from pypdf import PdfWriter

from events.pdf_validation import PDF_MAX_OBJECTS, validate_pdf_upload


def make_pdf():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return output.getvalue()


class SharedPdfValidationTests(SimpleTestCase):
    def test_valid_pdf_is_structurally_parsed(self):
        upload = SimpleUploadedFile("valid.pdf", make_pdf(), content_type="application/pdf")
        self.assertIs(validate_pdf_upload(upload), upload)
        self.assertEqual(upload.tell(), 0)

    def test_mime_mismatch_and_truncation_are_rejected(self):
        with self.assertRaises(ValidationError):
            validate_pdf_upload(SimpleUploadedFile("wrong.pdf", make_pdf(), content_type="text/plain"))
        with self.assertRaises(ValidationError):
            validate_pdf_upload(SimpleUploadedFile("truncated.pdf", make_pdf()[:-20], content_type="application/pdf"))

    def test_encrypted_pdf_is_rejected(self):
        output = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt("secret")
        writer.write(output)
        with self.assertRaises(ValidationError):
            validate_pdf_upload(SimpleUploadedFile("encrypted.pdf", output.getvalue(), content_type="application/pdf"))

    def test_object_limit_is_rejected_before_parser_execution(self):
        payload = b"%PDF-1.7\n" + (b"1 0 obj\n" * (PDF_MAX_OBJECTS + 1)) + b"%%EOF"
        with self.assertRaises(ValidationError):
            validate_pdf_upload(SimpleUploadedFile("large-objects.pdf", payload, content_type="application/pdf"))

    def test_parser_timeout_is_a_controlled_validation_error(self):
        upload = SimpleUploadedFile("slow.pdf", make_pdf(), content_type="application/pdf")
        with patch("events.pdf_validation.PDF_PARSE_TIMEOUT_SECONDS", 0):
            with self.assertRaises(ValidationError):
                validate_pdf_upload(upload)
