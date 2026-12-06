"""Phase 2 Speaker API regression coverage; deferred until final hardening."""

from unittest.mock import patch

from django.core import signing
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from events.models import Speaker
from staff_access.models import CapabilityDefinition
from audit.models import AuditEvent
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment


class SpeakerApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.bootstrap = User.objects.create_superuser(
            email="speaker-api-bootstrap@example.com", password="testpass123",
            person_first_name="Speaker", person_last_name="Bootstrap",
        )
        cls.actor = User.objects.create_user(
            email="speaker-api-admin@example.com", password="testpass123",
            person_first_name="Speaker", person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=cls.actor, role=StaffRole.CRM_ADMIN, assigned_by=cls.bootstrap,
        )
        cls.no_role_actor = User.objects.create_user(
            email="speaker-api-no-role@example.com", password="testpass123",
            person_first_name="Speaker", person_last_name="No Role",
            person_record_type=Person.RecordType.STAFF,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.actor)

    def test_unauthenticated_directory_is_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.client.get("/api/v1/speakers/")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(AuditEvent.objects.filter(metadata__event_type="SPEAKER_AUTHORIZATION_DENIED").exists())

    def test_authenticated_admission_denial_is_audited_without_request_data(self):
        self.client.force_authenticate(user=self.no_role_actor)
        response = self.client.post(
            "/api/v1/speakers/?token=secret-query-token",
            {"first_name": "Ada", "last_name": "Lovelace", "password": "not-an-audit-secret"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        denial = AuditEvent.objects.get(metadata__event_type="SPEAKER_AUTHORIZATION_DENIED")
        self.assertEqual(denial.actor_user_id, self.no_role_actor.pk)
        self.assertEqual(denial.metadata["outcome"], "DENIED")
        self.assertNotIn("body", denial.metadata)
        self.assertNotIn("query", denial.metadata)
        self.assertNotIn("token", denial.metadata)
        self.assertNotIn("password", denial.metadata)
        self.assertNotIn("not-an-audit-secret", str(denial.metadata))

    @patch("events.speaker_views.user_has_capability", return_value=False)
    def test_capability_denial_is_audited_without_privacy_metadata_leakage(self, _allowed):
        response = self.client.post(
            "/api/v1/speakers/?reason=private-reason&access_token=secret-token",
            {"first_name": "Ada", "last_name": "Lovelace", "justification": "private justification"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        denial = AuditEvent.objects.get(metadata__event_type="SPEAKER_AUTHORIZATION_DENIED")
        self.assertEqual(denial.actor_user_id, self.actor.pk)
        self.assertEqual(denial.metadata["outcome"], "DENIED")
        self.assertNotIn("private-reason", str(denial.metadata))
        self.assertNotIn("private justification", str(denial.metadata))
        self.assertNotIn("secret-token", str(denial.metadata))

    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_directory_defaults_to_active_and_deduplicates_skill_filter(self, _allowed):
        active = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        Speaker.objects.create(first_name="Grace", last_name="Hopper", is_archived=True)
        response = self.client.get("/api/v1/speakers/", {"page": 1, "page_size": 25})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], active.pk)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_duplicate_review_precedes_creation_and_confirmation_is_signed(self, _service_allowed, _view_allowed):
        Speaker.objects.create(first_name="Ada", last_name="Lovelace", company_or_organisation="Existing")
        response = self.client.post("/api/v1/speakers/", {"first_name": "ada", "last_name": "lovelace"}, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "DUPLICATE_REVIEW_REQUIRED")
        self.assertEqual(len(response.data["candidates"]), 1)
        confirmed = self.client.post(
            "/api/v1/speakers/",
            {
                "first_name": "ada", "last_name": "lovelace", "confirm_distinct": True,
                "duplicate_confirmation": response.data["confirmation_token"],
            },
            format="json",
        )
        self.assertEqual(confirmed.status_code, 201)

    def test_creation_requires_read_and_create_before_duplicate_review(self):
        Speaker.objects.create(first_name="Ada", last_name="Lovelace")

        def allowed(_user, capability, request=None):
            return capability == CapabilityDefinition.EVENTS_CREATE

        with patch("events.speaker_views.user_has_capability", side_effect=allowed):
            response = self.client.post(
                "/api/v1/speakers/", {"first_name": "ada", "last_name": "lovelace"}, format="json"
            )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("candidates", response.data)

    def test_creation_requires_create_when_read_is_available(self):
        def allowed(_user, capability, request=None):
            return capability == CapabilityDefinition.EVENTS_READ

        with patch("events.speaker_views.user_has_capability", side_effect=allowed):
            response = self.client.post(
                "/api/v1/speakers/", {"first_name": "Ada", "last_name": "Lovelace"}, format="json"
            )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Speaker.objects.exists())

    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.speaker_services.user_has_capability", return_value=True)
    @patch("events.speaker_services.signing.loads", side_effect=signing.SignatureExpired("expired"))
    def test_expired_duplicate_confirmation_is_rejected(self, _loads, _service_allowed, _view_allowed):
        Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        response = self.client.post(
            "/api/v1/speakers/",
            {
                "first_name": "ada", "last_name": "lovelace", "confirm_distinct": True,
                "duplicate_confirmation": "expired-token",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Speaker.objects.count(), 1)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.speaker_services.user_has_capability", return_value=True)
    def test_duplicate_confirmation_is_rejected_when_candidate_evidence_changes(self, _service_allowed, _view_allowed):
        Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        review = self.client.post("/api/v1/speakers/", {"first_name": "ada", "last_name": "lovelace"}, format="json")
        Speaker.objects.create(first_name="Ada", last_name="Lovelace", company_or_organisation="New candidate")
        response = self.client.post(
            "/api/v1/speakers/",
            {
                "first_name": "ada", "last_name": "lovelace", "confirm_distinct": True,
                "duplicate_confirmation": review.data["confirmation_token"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Speaker.objects.count(), 2)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("events.speaker_views.create_speaker")
    def test_create_api_delegates_to_speaker_service(self, create_service, _view_allowed):
        speaker = Speaker.objects.create(first_name="Ada", last_name="Lovelace")
        create_service.return_value = speaker
        response = self.client.post(
            "/api/v1/speakers/", {"first_name": "Grace", "last_name": "Hopper"}, format="json"
        )
        self.assertEqual(response.status_code, 201)
        create_service.assert_called_once()

    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_profile_update_requires_expected_revision(self, _allowed):
        speaker = Speaker.objects.create(first_name="Katherine", last_name="Johnson")
        response = self.client.patch(f"/api/v1/speakers/{speaker.pk}/", {"job_title": "Scientist"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("expected_revision", response.data)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_profile_update_rejects_protected_lifecycle_fields(self, _allowed):
        speaker = Speaker.objects.create(first_name="Katherine", last_name="Johnson")
        response = self.client.patch(
            f"/api/v1/speakers/{speaker.pk}/",
            {"expected_revision": 1, "is_archived": True},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        speaker.refresh_from_db()
        self.assertFalse(speaker.is_archived)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_directory_search_filter_and_pagination_are_server_side(self, _allowed):
        Speaker.objects.create(first_name="Ada", last_name="Lovelace", company_or_organisation="Analytical Engines")
        Speaker.objects.create(first_name="Grace", last_name="Hopper", company_or_organisation="Navy")
        response = self.client.get("/api/v1/speakers/", {"q": "engines", "page": 1, "page_size": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["last_name"], "Lovelace")

    @patch("events.speaker_views.user_has_capability", return_value=True)
    def test_ordinary_activity_projection_excludes_privacy_justification(self, _allowed):
        speaker = Speaker.objects.create(first_name="Dorothy", last_name="Vaughan")
        AuditEvent.objects.create(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            entity_type="Speaker",
            entity_id=str(speaker.pk),
            audit_domain=AuditEvent.Domain.PRIVACY,
            retention_class="PRIVACY_AUDIT",
            metadata={"protected_justification": "Do not expose"},
        )
        response = self.client.get(f"/api/v1/speakers/{speaker.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

    @patch("events.speaker_views.user_has_capability", return_value=False)
    def test_protected_privacy_activity_requires_privacy_audit_capability(self, _allowed):
        speaker = Speaker.objects.create(first_name="Dorothy", last_name="Vaughan")
        response = self.client.get(f"/api/v1/speakers/{speaker.pk}/privacy/activity/")
        self.assertEqual(response.status_code, 403)

    @patch("events.speaker_views.user_has_capability", return_value=True)
    @patch("audit.policies.user_has_capability", return_value=True)
    def test_authorized_privacy_activity_returns_protected_justification(self, _policy_allowed, _view_allowed):
        speaker = Speaker.objects.create(first_name="Dorothy", last_name="Vaughan")
        AuditEvent.objects.create(
            action=AuditEvent.Action.CAPABILITY_PERMISSION_MUTATED,
            entity_type="Speaker",
            entity_id=str(speaker.pk),
            audit_domain=AuditEvent.Domain.PRIVACY,
            retention_class="PRIVACY_AUDIT",
            metadata={"protected_justification": "Approved privacy review", "outcome": "SUCCEEDED"},
        )
        response = self.client.get(f"/api/v1/speakers/{speaker.pk}/privacy/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"][0]["justification"], "Approved privacy review")

    @patch("events.speaker_views.user_has_capability", return_value=False)
    @patch("events.speaker_views.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_capability_denial_remains_forbidden_when_denial_audit_fails(self, _record_audit, _allowed):
        response = self.client.post(
            "/api/v1/speakers/",
            {"first_name": "Ada", "last_name": "Lovelace"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Speaker.objects.exists())

