from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from events.models import Event, EventMedia, Speaker
from events.services import update_event, update_media
from events.speaker_services import set_speaker_consumer_visibility
from rest_framework.test import APIClient


class ConsumerContentGovernanceTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(
            email="governance@example.com",
            password="test-pass-123",
            person_first_name="Governance",
            person_last_name="Operator",
        )
        self.event = Event.objects.create(
            name="Members event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            visibility=Event.Visibility.MEMBERS_ONLY,
            publication_status=Event.PublicationStatus.PUBLISHED,
        )

    def test_promotion_is_disabled_by_default(self):
        self.assertFalse(self.event.public_promotion_enabled)
        self.assertEqual(self.event.promotional_summary, "")
        self.assertIsNone(self.event.promotional_cover_media_id)

    def test_promotion_requires_a_separate_summary(self):
        self.event.public_promotion_enabled = True

        with self.assertRaises(ValidationError):
            self.event.full_clean()

    @patch("events.services.user_has_capability", return_value=False)
    def test_promotion_requires_dedicated_capability(self, _has_capability):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            update_event(
                event=self.event,
                actor=self.actor,
                public_promotion_enabled=True,
                promotional_summary="Safe summary",
            )

    def test_consumer_endpoint_is_read_only_for_governance_fields(self):
        response = APIClient().patch(
            f"/api/v1/community/events/{self.event.public_id}/",
            {"public_promotion_enabled": True, "promotional_summary": "Unsafe bypass"},
            format="json",
        )

        self.assertEqual(response.status_code, 405)

    @patch("events.services.user_has_capability", return_value=True)
    @patch("events.services.record_audit_event")
    def test_authorized_promotion_is_audited_without_copying_full_description(self, audit, _has_capability):
        self.event.description_html = "<p>Restricted full description</p>"
        self.event.save(update_fields=["description_html"])
        cover = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.COVER,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="events/governance-cover.png",
            access_mode=EventMedia.AccessMode.PUBLIC,
            is_active=True,
        )

        update_event(
            event=self.event,
            actor=self.actor,
            expected_updated_at=self.event.updated_at,
            public_promotion_enabled=True,
            promotional_summary="A safe public summary.",
            promotional_cover_media=cover,
        )

        self.event.refresh_from_db()
        self.assertTrue(self.event.public_promotion_enabled)
        self.assertEqual(self.event.promotional_summary, "A safe public summary.")
        self.assertNotEqual(self.event.promotional_summary, self.event.description_html)
        actions = [call.kwargs["action"] for call in audit.call_args_list]
        self.assertIn("EVENT_UPDATED", actions)

    @patch("events.services.user_has_capability", return_value=True)
    def test_promotional_cover_must_belong_to_the_event(self, _has_capability):
        other_event = Event.objects.create(
            name="Other event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
            visibility=Event.Visibility.MEMBERS_ONLY,
        )
        cover = EventMedia.objects.create(
            event=other_event,
            purpose=EventMedia.Purpose.COVER,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="events/other-cover.png",
            access_mode=EventMedia.AccessMode.MEMBERS_ONLY,
        )

        with self.assertRaises(ValidationError):
            update_event(event=self.event, actor=self.actor, expected_updated_at=self.event.updated_at, promotional_cover_media=cover)

    @patch("events.services.default_storage.delete")
    def test_deactivating_approved_cover_withdraws_promotion(self, _delete_storage_object):
        cover = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.COVER,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="events/cover.png",
            mime_type="image/png",
            access_mode=EventMedia.AccessMode.PUBLIC,
            is_active=True,
        )
        self.event.promotional_cover_media = cover
        self.event.public_promotion_enabled = True
        self.event.promotional_summary = "Approved summary"
        self.event.save(update_fields=["promotional_cover_media", "public_promotion_enabled", "promotional_summary"])

        update_media(media=cover, actor=self.actor, expected_revision=cover.revision, is_active=False)

        self.event.refresh_from_db()
        self.assertFalse(self.event.public_promotion_enabled)
        self.assertIsNone(self.event.promotional_cover_media_id)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    @patch("events.speaker_services.record_audit_event")
    def test_speaker_visibility_requires_positive_approval_and_respects_privacy(self, audit, _has_capability):
        speaker = Speaker.objects.create(first_name="A", last_name="Speaker", privacy_restricted=False)

        updated = set_speaker_consumer_visibility(
            speaker=speaker,
            actor=self.actor,
            enabled=True,
            expected_revision=speaker.revision,
        )

        self.assertTrue(updated.consumer_visibility_enabled)
        self.assertTrue(any(call.kwargs["action"] == "EVENT_UPDATED" for call in audit.call_args_list))
