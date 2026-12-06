"""Speaker Management V1 Phase 1 regression coverage.

Tests are added with the implementation and are deferred to final hardening.
"""

from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from audit.models import AuditEvent
from events.models import Speaker, SpeakerSkill
from events.speaker_services import (
    archive_speaker,
    create_speaker,
    remove_speaker_privacy_restriction,
    restrict_speaker,
    restore_speaker,
    update_speaker,
)
from professional_profiles.models import Industry
from skills.models import Skill


class SpeakerFoundationServiceTests(TestCase):
    def setUp(self):
        self.industry = Industry.objects.create(name="Technology", slug="technology")
        self.skill = Skill.objects.create(name="Public speaking", slug="public-speaking")
        self.actor = None

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_speaker_is_independent_and_uses_independent_skill_through_model(self, _has_capability):
        speaker = create_speaker(
            actor=self.actor,
            first_name="Ada",
            last_name="Lovelace",
            industry=self.industry,
            areas_of_expertise=[self.skill],
        )
        self.assertIsNone(getattr(speaker, "person_id", None))
        self.assertEqual(SpeakerSkill.objects.filter(speaker=speaker, skill=self.skill).count(), 1)
        self.assertEqual(speaker.revision, 1)
        self.assertTrue(AuditEvent.objects.filter(entity_type="Speaker", entity_id=speaker.pk, action=AuditEvent.Action.EVENT_CREATED).exists())

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_profile_update_rejects_system_fields_and_archived_records(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Grace", last_name="Hopper")
        with self.assertRaises(ValidationError):
            update_speaker(speaker=speaker, actor=self.actor, expected_revision=1, revision=99)
        archive_speaker(speaker=speaker, actor=self.actor, expected_revision=1)
        with self.assertRaises(ValidationError):
            update_speaker(speaker=speaker, actor=self.actor, expected_revision=2, biography="No longer editable")

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_stale_revision_is_rejected(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Katherine", last_name="Johnson")
        update_speaker(speaker=speaker, actor=self.actor, expected_revision=1, job_title="Mathematician")
        with self.assertRaises(ValidationError):
            update_speaker(speaker=speaker, actor=self.actor, expected_revision=1, company_or_organisation="NASA")

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_privacy_restriction_requires_justification_and_audits_digest_only(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Dorothy", last_name="Vaughan")
        with self.assertRaises(ValidationError):
            restrict_speaker(speaker=speaker, actor=self.actor, justification=" ", expected_revision=1)
        restrict_speaker(speaker=speaker, actor=self.actor, justification="Approved by privacy review", expected_revision=1)
        event = AuditEvent.objects.get(entity_type="Speaker", entity_id=speaker.pk, metadata__operation="PRIVACY_RESTRICT")
        self.assertTrue(event.metadata["justification_provided"])
        self.assertEqual(event.metadata["protected_justification"], "Approved by privacy review")
        self.assertNotIn("Approved by privacy review", event.changes.values())

    @patch("events.speaker_services.user_has_capability", return_value=False)
    def test_privacy_mutation_denies_without_capability(self, _has_capability):
        speaker = Speaker.objects.create(first_name="Mary", last_name="Jackson")
        with self.assertRaises(PermissionDenied):
            restrict_speaker(speaker=speaker, actor=self.actor, justification="Required", expected_revision=1)
        self.assertTrue(AuditEvent.objects.filter(entity_type="SpeakerAuthorization", metadata__outcome="DENIED").exists())

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_all_existing_record_mutations_require_revision(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Alan", last_name="Turing")
        for operation in (
            lambda: update_speaker(speaker=speaker, actor=self.actor, biography="x"),
            lambda: archive_speaker(speaker=speaker, actor=self.actor),
            lambda: restrict_speaker(speaker=speaker, actor=self.actor, justification="Review"),
        ):
            with self.assertRaises(ValidationError):
                operation()

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_invalid_revision_is_rejected(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="James", last_name="Hutton")
        with self.assertRaises(ValidationError):
            update_speaker(speaker=speaker, actor=self.actor, expected_revision="not-an-integer", biography="x")

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_noop_update_does_not_increment_revision_or_audit(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Mae", last_name="Jemison", biography="Scientist")
        before_audits = AuditEvent.objects.filter(entity_type="Speaker", entity_id=speaker.pk).count()
        updated = update_speaker(
            speaker=speaker,
            actor=self.actor,
            expected_revision=1,
            first_name=" Mae ",
            last_name="Jemison",
            biography="Scientist",
        )
        self.assertEqual(updated.revision, 1)
        self.assertEqual(AuditEvent.objects.filter(entity_type="Speaker", entity_id=speaker.pk).count(), before_audits)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_restore_preserves_privacy_restriction(self, _has_capability):
        speaker = create_speaker(actor=self.actor, first_name="Grace", last_name="Hopper")
        restrict_speaker(speaker=speaker, actor=self.actor, justification="Privacy review", expected_revision=1)
        archive_speaker(speaker=speaker, actor=self.actor, expected_revision=2)
        restored = restore_speaker(speaker=speaker, actor=self.actor, expected_revision=3)
        self.assertFalse(restored.is_archived)
        self.assertTrue(restored.privacy_restricted)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    @patch("events.speaker_services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_privacy_audit_failure_rolls_back_mutation(self, _record_audit, _has_capability):
        speaker = Speaker.objects.create(first_name="Katherine", last_name="Johnson")
        with self.assertRaises(RuntimeError):
            restrict_speaker(speaker=speaker, actor=self.actor, justification="Required", expected_revision=1)
        speaker.refresh_from_db()
        self.assertFalse(speaker.privacy_restricted)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_unsafe_url_scheme_is_rejected(self, _has_capability):
        with self.assertRaises(ValidationError):
            create_speaker(actor=self.actor, first_name="Nina", last_name="Simone", website_url="javascript:alert(1)")

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_biography_is_sanitized_and_whitespace_is_normalized(self, _has_capability):
        speaker = create_speaker(
            actor=self.actor,
            first_name="  Octavia ",
            last_name=" Butler ",
            biography="<p>Writer</p><script>alert('x')</script>",
        )
        self.assertEqual(speaker.first_name, "Octavia")
        self.assertNotIn("<script>", speaker.biography)

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_inactive_catalogue_values_are_rejected(self, _has_capability):
        inactive_industry = Industry.objects.create(name="Retired", slug="retired", is_active=False)
        inactive_skill = Skill.objects.create(name="Retired skill", slug="retired-skill", is_active=False)
        with self.assertRaises(ValidationError):
            create_speaker(actor=self.actor, first_name="Ada", last_name="King", industry=inactive_industry)
        with self.assertRaises(ValidationError):
            create_speaker(actor=self.actor, first_name="Ada", last_name="King", areas_of_expertise=[inactive_skill])

    @patch("events.speaker_services.user_has_capability", side_effect=[True, False])
    def test_capability_is_revalidated_after_speaker_lock(self, _has_capability):
        speaker = Speaker.objects.create(first_name="Barbara", last_name="Liskov")
        with self.assertRaises(PermissionDenied):
            update_speaker(speaker=speaker, actor=self.actor, expected_revision=1, job_title="Professor")

    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_privacy_restriction_can_be_lifted_with_a_new_revision(self, _has_capability):
        speaker = Speaker.objects.create(first_name="Tim", last_name="Berners-Lee")
        restrict_speaker(speaker=speaker, actor=self.actor, justification="Apply restriction", expected_revision=1)
        lifted = remove_speaker_privacy_restriction(
            speaker=speaker, actor=self.actor, justification="Lift restriction", expected_revision=2
        )
        self.assertFalse(lifted.privacy_restricted)
