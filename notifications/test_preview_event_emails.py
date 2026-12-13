from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from notifications.management.commands.preview_event_emails import _scenarios


class EventEmailPreviewCommandTests(SimpleTestCase):
    def test_preview_command_generates_gallery_html_and_synthetic_qr_files(self):
        with TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory)
            call_command("preview_event_emails", output_dir=output)
            files = {path.name for path in output.iterdir()}
            self.assertIn("index.html", files)
            self.assertEqual(len([name for name in files if name.endswith(".html")]) - 1, len(_scenarios()))
            self.assertTrue(any(name.endswith("-synthetic-qr.png") for name in files))
            self.assertIn("REGISTRATION_CONFIRMED", (output / "index.html").read_text(encoding="utf-8"))
            self.assertIn("Synthetic QR attachment", (output / "index.html").read_text(encoding="utf-8"))
            index = (output / "index.html").read_text(encoding="utf-8")
            self.assertEqual(
                {scenario["kind"] for scenario in _scenarios()},
                {kind for kind in re.findall(r"<strong>Notification:</strong> ([A-Z_]+)", index)},
            )
            for family in (
                "Registration Confirmation", "Ticket Resend", "Ticket Replacement",
                "Reconfirmation Required", "Registration Cancelled", "Event Cancelled",
            ):
                self.assertIn(f"<h2>{family}</h2>", index)
            self.assertTrue(all(re.fullmatch(r"[a-z0-9-]+\.html", name) for name in files if name.endswith(".html")))
            self.assertFalse(any("cancelled" in name or "reconfirmation" in name or "reinstated" in name for name in files if name.endswith("-synthetic-qr.png")))

    def test_preview_command_repeated_execution_is_safe(self):
        with TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory)
            call_command("preview_event_emails", output_dir=output)
            first_index = (output / "index.html").read_bytes()
            call_command("preview_event_emails", output_dir=output)
            self.assertEqual(first_index, (output / "index.html").read_bytes())

    @patch("notifications.management.commands.preview_event_emails.render_event_notification", side_effect=ValueError("synthetic renderer failure"))
    def test_preview_command_reports_controlled_rendering_failure(self, renderer):
        from django.core.management import CommandError

        with TemporaryDirectory() as temporary_directory:
            with self.assertRaises(CommandError) as error:
                call_command("preview_event_emails", output_dir=Path(temporary_directory))
        self.assertIn("Could not render synthetic Event email previews", str(error.exception))
