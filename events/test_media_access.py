"""Protected-media regression specs. Execution is deferred to final hardening."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError, NoCredentialsError
from django.contrib.auth import get_user_model
from django.http import Http404
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken
from storages.backends.s3 import S3Storage

from audit.models import AuditEvent
from config.test_utils import test_actor
from events.media_access import MediaAccessUnavailable, media_access_payload
from events.models import Event, EventMedia, EventSeries
from people.models import Person
from staff_access.models import (
    CapabilityDefinition,
    RoleCapabilityDefault,
    StaffCapabilityRestriction,
    StaffRole,
    StaffRoleAssignment,
)


def signed_storage(**overrides):
    storage = Mock(
        querystring_expire=900, querystring_auth=True, custom_domain=None,
        cloudfront_signer=None,
    )
    storage.exists.return_value = True
    storage.url.return_value = "https://storage.example/private.pdf?signature=opaque"
    for key, value in overrides.items():
        setattr(storage, key, value)
    return storage


@override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=900)
class MediaAccessSigningTests(SimpleTestCase):
    def setUp(self):
        self.media = SimpleNamespace(
            source_type=EventMedia.SourceType.UPLOAD, storage_object_key="private/unit.pdf",
        )

    def resolve(self):
        return media_access_payload(media=self.media, preview_url="/api/v1/events/1/media/2/preview/")

    def test_signing_caps_ttl_and_binds_object_cache_control_without_mutating_storage(self):
        storage = signed_storage()
        with patch("events.media_access.default_storage", storage):
            result = self.resolve()
        self.assertEqual(result, {
            "delivery": "signed-url", "url": storage.url.return_value, "expires_in": 300,
        })
        storage.url.assert_called_once_with(
            "private/unit.pdf", expire=300,
            parameters={"ResponseCacheControl": "private, no-store"},
        )
        self.assertEqual(storage.querystring_expire, 900)

    def test_shorter_setting_and_storage_lifetimes_are_both_respected(self):
        for configured, backend, expected in ((120, 900, 120), (900, 60, 60), (1, 20, 1)):
            with self.subTest(configured=configured, backend=backend):
                storage = signed_storage(querystring_expire=backend)
                with override_settings(AWS_QUERYSTRING_EXPIRE=configured), patch("events.media_access.default_storage", storage):
                    self.assertEqual(self.resolve()["expires_in"], expected)

    def test_nonpositive_noninteger_or_missing_lifetimes_fail_closed(self):
        for invalid in (0, -1, None, True, "60", 1.5):
            for field in ("setting", "storage"):
                with self.subTest(value=invalid, field=field):
                    storage = signed_storage(querystring_expire=invalid if field == "storage" else 900)
                    with override_settings(AWS_QUERYSTRING_EXPIRE=invalid if field == "setting" else 900), patch("events.media_access.default_storage", storage):
                        with self.assertRaises(MediaAccessUnavailable):
                            self.resolve()
                    storage.url.assert_not_called()

    def test_unsigned_storage_or_unsigned_custom_domain_fail_closed(self):
        for storage in (
            signed_storage(querystring_auth=False),
            signed_storage(custom_domain="cdn.example", cloudfront_signer=None),
        ):
            with patch("events.media_access.default_storage", storage):
                with self.assertRaises(MediaAccessUnavailable):
                    self.resolve()
            storage.url.assert_not_called()

    def test_actual_s3_signer_encodes_ttl_and_cache_override_without_provider_contact(self):
        storage = S3Storage(
            bucket_name="unit-test-private-media", access_key="unit-access-key",
            secret_key="unit-secret-key", security_token=None, region_name="eu-west-2",
            signature_version="s3v4", querystring_auth=True, querystring_expire=900,
            custom_domain=None, endpoint_url=None,
        )
        # url() signs locally. Mock existence so this spec cannot make a HEAD call.
        with patch.object(storage, "exists", return_value=True), patch("events.media_access.default_storage", storage):
            result = self.resolve()
        query = parse_qs(urlsplit(result["url"]).query)
        self.assertEqual(query["X-Amz-Expires"], ["300"])
        self.assertEqual(query["response-cache-control"], ["private, no-store"])
        self.assertTrue(query["X-Amz-Signature"])

    def test_unsupported_source_and_missing_key_never_access_storage(self):
        for source, key in ((EventMedia.SourceType.EXTERNAL, "private/unit.pdf"), (EventMedia.SourceType.UPLOAD, "")):
            self.media.source_type, self.media.storage_object_key = source, key
            with patch("events.media_access.default_storage") as storage:
                with self.assertRaises(Http404):
                    self.resolve()
            storage.exists.assert_not_called()
            storage.url.assert_not_called()


@override_settings(ROOT_URLCONF="config.urls", USE_S3_STORAGE=False, SECURE_SSL_REDIRECT=False)
class ProtectedMediaAccessEndpointTests(TestCase):
    password = "media-access-test-pass"

    @classmethod
    def setUpTestData(cls):
        cls.actor = test_actor()
        cls.manager = cls.staff("media-manager@example.invalid", StaffRole.CRM_MANAGER)
        cls.viewer = cls.staff("media-viewer@example.invalid", StaffRole.CRM_VIEWER)
        cls.unassigned = cls.staff("media-unassigned@example.invalid")
        cls.event = Event.objects.create(name="Media event", start_at=timezone.now(), timezone="Europe/London")
        cls.other_event = Event.objects.create(name="Other event", start_at=timezone.now(), timezone="Europe/London")
        cls.series = EventSeries.objects.create(
            title="Media series", first_start_at=timezone.now(), timezone="Europe/London",
            generation_mode=EventSeries.GenerationMode.ROLLING,
            recurrence_rule='{"frequency": "WEEKLY"}',
        )
        cls.other_series = EventSeries.objects.create(
            title="Other series", first_start_at=timezone.now(), timezone="Europe/London",
            generation_mode=EventSeries.GenerationMode.ROLLING,
            recurrence_rule='{"frequency": "WEEKLY"}',
        )
        cls.event_media = cls.upload(event=cls.event)
        cls.series_media = cls.upload(series=cls.series)

    @classmethod
    def staff(cls, email, role=None):
        user = get_user_model().objects.create_user(
            email=email, password=cls.password, person_first_name="Media",
            person_last_name="Tester", person_record_type=Person.RecordType.STAFF,
        )
        if role:
            StaffRoleAssignment.objects.assign_role(user=user, role=role, assigned_by=cls.actor)
        return user

    @staticmethod
    def upload(**owner):
        return EventMedia.objects.create(
            **owner, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.DOCUMENT,
            source_type=EventMedia.SourceType.UPLOAD, storage_object_key="private/events/sensitive.pdf",
            original_filename="sensitive.pdf", mime_type="application/pdf",
        )

    def client_for(self, user):
        client = APIClient()
        result = client.post("/api/v1/auth/login/", {"email": user.email, "password": self.password}, format="json")
        self.assertEqual(result.status_code, 200)
        return client

    def targets(self):
        return (
            (f"/api/v1/events/{self.event.pk}/media/{self.event_media.pk}", self.event_media),
            (f"/api/v1/event-series/{self.series.pk}/media/{self.series_media.pk}", self.series_media),
        )

    def assert_private(self, response):
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    def assert_denied(self, client, status_code, *, previews=True):
        with patch("events.media_access.default_storage") as storage, self.assertLogs("events.views", level="WARNING") as logs:
            for base, _media in self.targets():
                for suffix in (("access/", "preview/") if previews else ("access/",)):
                    response = client.get(f"{base}/{suffix}")
                    self.assertEqual(response.status_code, status_code)
                    self.assert_private(response)
            storage.exists.assert_not_called()
            storage.url.assert_not_called()
        self.assertEqual(len(logs.records), 4 if previews else 2)
        for record in logs.records:
            self.assertIn("MEDIA_", record.getMessage())
            self.assertNotIn("sensitive.pdf", record.getMessage())

    def test_local_contract_is_exact_relative_preview_for_manager_and_viewer(self):
        for user in (self.manager, self.viewer):
            client = self.client_for(user)
            with patch("events.media_access.default_storage") as storage:
                storage.exists.return_value = True
                for base, media in self.targets():
                    response = client.get(f"{base}/access/?url=https://untrusted.example/redirect")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json(), {
                        "delivery": "api-stream", "url": f"{base}/preview/", "expires_in": None,
                    })
                    self.assert_private(response)
                    self.assertNotIn(media.storage_object_key, response.content.decode())
                storage.url.assert_not_called()
                storage.open.assert_not_called()

    @override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=900)
    def test_s3_contract_uses_only_server_storage_url_and_does_not_redirect(self):
        storage = signed_storage()
        with patch("events.media_access.default_storage", storage):
            client = self.client_for(self.viewer)
            for base, media in self.targets():
                response = client.get(f"{base}/access/?url=https://untrusted.example/&expires_in=9000")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {
                    "delivery": "signed-url", "url": storage.url.return_value, "expires_in": 300,
                })
                self.assertNotIn("Location", response)
                self.assert_private(response)
                storage.url.assert_called_with(
                    media.storage_object_key, expire=300,
                    parameters={"ResponseCacheControl": "private, no-store"},
                )

    def test_anonymous_denied_with_private_cache_headers(self):
        self.assert_denied(APIClient(), 401)

    def test_signed_bearer_token_does_not_authenticate_crm_media(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.viewer)}")
        self.assert_denied(client, 401)

    def test_community_session_cannot_authenticate_crm_media(self):
        client = self.client_for(self.viewer)
        session = client.session
        session["elevate_auth_context"] = "community"
        session.save()
        self.assert_denied(client, 401)

    def test_roleless_and_technical_superuser_do_not_receive_operational_authority(self):
        for superuser in (False, True):
            self.unassigned.is_superuser = superuser
            self.unassigned.is_staff = superuser
            self.unassigned.save(update_fields=["is_superuser", "is_staff"])
            self.assert_denied(self.client_for(self.unassigned), 403)

    def test_explicit_read_restriction_is_effective_on_next_request(self):
        client = self.client_for(self.manager)
        with patch("events.media_access.default_storage.exists", return_value=True):
            for base, _media in self.targets():
                self.assertEqual(client.get(f"{base}/access/").status_code, 200)
        StaffCapabilityRestriction.objects.create(
            user=self.manager, capability=CapabilityDefinition.objects.get(code=CapabilityDefinition.EVENTS_READ),
            restricted_by=self.actor,
        )
        self.assert_denied(client, 403)

    def test_superuser_with_role_still_obeys_ordinary_capability_restrictions(self):
        self.manager.is_superuser = True
        self.manager.is_staff = True
        self.manager.save(update_fields=["is_superuser", "is_staff"])
        StaffCapabilityRestriction.objects.create(
            user=self.manager, capability=CapabilityDefinition.objects.get(code=CapabilityDefinition.EVENTS_READ),
            restricted_by=self.actor,
        )
        self.assert_denied(self.client_for(self.manager), 403)

    def test_superuser_with_role_reads_as_ordinary_staff_without_mutating_identity_or_bypass(self):
        self.manager.is_superuser = True
        self.manager.is_staff = True
        self.manager.save(update_fields=["is_superuser", "is_staff"])
        client = self.client_for(self.manager)
        bypasses = AuditEvent.objects.filter(action=AuditEvent.Action.PRIVACY_SUPERUSER_BYPASS).count()
        with patch("events.media_access.default_storage.exists", return_value=True):
            for base, _media in self.targets():
                self.assertEqual(client.get(f"{base}/access/").status_code, 200)
        self.manager.refresh_from_db()
        self.assertTrue(self.manager.is_superuser)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.PRIVACY_SUPERUSER_BYPASS).count(), bypasses)

    def test_role_revocation_invalidates_existing_session_on_next_request(self):
        client = self.client_for(self.viewer)
        assignment = StaffRoleAssignment.objects.get(user=self.viewer, role__code=StaffRole.CRM_VIEWER)
        assignment.revoke(revoked_by=self.actor)
        self.assert_denied(client, 401)

    def test_inactive_role_no_longer_authorizes_existing_session(self):
        client = self.client_for(self.viewer)
        StaffRole.objects.filter(code=StaffRole.CRM_VIEWER).update(is_active=False)
        self.assert_denied(client, 403)

    def test_disabled_account_cannot_use_existing_session(self):
        client = self.client_for(self.viewer)
        get_user_model().objects.filter(pk=self.viewer.pk).update(is_active=False)
        self.assert_denied(client, 401)

    def test_inactive_capability_cannot_authorize_existing_session(self):
        client = self.client_for(self.viewer)
        CapabilityDefinition.objects.filter(code=CapabilityDefinition.EVENTS_READ).update(is_active=False)
        self.assert_denied(client, 403)

    def test_expired_crm_session_is_denied_without_sleeping(self):
        client = self.client_for(self.viewer)
        session = client.session
        session["elevate_crm_session_last_activity"] = timezone.now().timestamp() - 1801
        session.save()
        self.assert_denied(client, 401)

    def test_wrong_parent_and_cross_type_media_ids_cannot_resolve(self):
        client = self.client_for(self.viewer)
        bases = (
            f"/api/v1/events/{self.other_event.pk}/media/{self.event_media.pk}",
            f"/api/v1/event-series/{self.other_series.pk}/media/{self.series_media.pk}",
            f"/api/v1/events/{self.event.pk}/media/{self.series_media.pk}",
            f"/api/v1/event-series/{self.series.pk}/media/{self.event_media.pk}",
            f"/api/v1/events/{self.event.pk}/media/999999999",
            f"/api/v1/event-series/{self.series.pk}/media/999999999",
        )
        with patch("events.media_access.default_storage") as storage:
            for base in bases:
                for suffix in ("access/", "preview/"):
                    response = client.get(f"{base}/{suffix}")
                    self.assertEqual(response.status_code, 404)
                    self.assert_private(response)
            storage.exists.assert_not_called()
            storage.url.assert_not_called()

    def test_inactive_media_is_unavailable_to_access_and_preview(self):
        EventMedia.objects.filter(pk__in=[self.event_media.pk, self.series_media.pk]).update(is_active=False)
        self.assert_denied(self.client_for(self.viewer), 404)

    def test_external_video_is_unavailable_and_never_signs_or_redirects(self):
        EventMedia.objects.filter(pk__in=[self.event_media.pk, self.series_media.pk]).update(
            source_type=EventMedia.SourceType.EXTERNAL, external_provider="YOUTUBE",
            external_video_id="unit-video", external_url="https://untrusted.example/video",
        )
        self.assert_denied(self.client_for(self.viewer), 404)

    def test_missing_storage_file_is_private_404(self):
        with patch("events.media_access.default_storage") as storage:
            storage.exists.return_value = False
            client = self.client_for(self.viewer)
            for base, _media in self.targets():
                response = client.get(f"{base}/access/")
                self.assertEqual(response.status_code, 404)
                self.assert_private(response)
            storage.url.assert_not_called()

    @override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=900)
    def test_provider_failures_are_sanitized_private_503_without_sensitive_logs(self):
        for failing_method in ("exists", "url"):
            storage = signed_storage()
            getattr(storage, failing_method).side_effect = ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "https://secret.example/sensitive.pdf?token=hidden"}},
                "GetObject",
            )
            with patch("events.media_access.default_storage", storage), self.assertLogs("events.views", level="WARNING") as logs:
                client = self.client_for(self.viewer)
                for base, _media in self.targets():
                    response = client.get(f"{base}/access/")
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json(), {"detail": "Media access is temporarily unavailable."})
                    self.assert_private(response)
            self.assertNotIn("secret.example", str(logs.output))
            self.assertNotIn("sensitive.pdf", str(logs.output))
            self.assertNotIn("hidden", str(logs.output))

    @override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=0)
    def test_invalid_signing_config_returns_private_503(self):
        storage = signed_storage()
        with patch("events.media_access.default_storage", storage):
            client = self.client_for(self.viewer)
            for base, _media in self.targets():
                response = client.get(f"{base}/access/")
                self.assertEqual(response.status_code, 503)
                self.assert_private(response)
            storage.url.assert_not_called()

    @override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=900)
    def test_legacy_previews_redirect_using_same_bounded_private_signer_for_both_parents(self):
        client = self.client_for(self.viewer)
        for expiry in (900, 120):
            storage = signed_storage(querystring_expire=expiry)
            with patch("events.media_access.default_storage", storage):
                for base, media in self.targets():
                    response = client.get(f"{base}/preview/")
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response["Location"], storage.url.return_value)
                    self.assert_private(response)
                    storage.url.assert_called_with(
                        media.storage_object_key, expire=min(300, expiry),
                        parameters={"ResponseCacheControl": "private, no-store"},
                    )

    @override_settings(USE_S3_STORAGE=True)
    def test_missing_signing_credentials_fail_closed(self):
        storage = signed_storage()
        storage.url.side_effect = NoCredentialsError()
        with patch("events.media_access.default_storage", storage):
            client = self.client_for(self.viewer)
            for base, _media in self.targets():
                response = client.get(f"{base}/access/")
                self.assertEqual(response.status_code, 503)
                self.assert_private(response)

    def test_scope_denials_log_safe_operation_codes_without_query_path_or_filename(self):
        client = self.client_for(self.viewer)
        for base, _media in self.targets():
            missing_media_base = f"{base.rsplit('/media/', 1)[0]}/media/999999999"
            with self.assertLogs("events.views", level="WARNING") as logs:
                response = client.get(f"{missing_media_base}/access/?url=https://secret.example/sensitive.pdf")
            self.assertEqual(response.status_code, 404)
            message = " ".join(logs.output)
            self.assertIn("MEDIA_ACCESS", message)
            self.assertNotIn("secret.example", message)
            self.assertNotIn("sensitive.pdf", message)
            self.assertNotIn("/api/", message)

    def test_unsupported_method_and_options_responses_are_private(self):
        client = self.client_for(self.viewer)
        for base, _media in self.targets():
            for method, status_code in ((client.post, 405), (client.options, 200)):
                response = method(f"{base}/access/")
                self.assertEqual(response.status_code, status_code)
                self.assert_private(response)


@override_settings(ROOT_URLCONF="config.urls", USE_S3_STORAGE=False, SECURE_SSL_REDIRECT=False)
class LocalProtectedMediaPreviewStreamingTests(TransactionTestCase):
    password = "media-access-test-pass"

    def setUp(self):
        self.actor = test_actor()
        self.viewer = get_user_model().objects.create_user(
            email="local-media-viewer@example.invalid",
            password=self.password,
            person_first_name="Media",
            person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        roles = {
            code: StaffRole.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "family": StaffRole.CRM_ROLE_FAMILY,
                    "is_active": True,
                },
            )[0]
            for code, name in StaffRole.CANONICAL_ROLES
        }
        role = roles[StaffRole.CRM_VIEWER]
        capability, _created = CapabilityDefinition.objects.get_or_create(
            code=CapabilityDefinition.EVENTS_READ,
            defaults={
                "name": "Events read",
                "description": "Read event records and permitted event metadata.",
                "is_active": True,
            },
        )
        RoleCapabilityDefault.objects.get_or_create(
            role=role,
            capability=capability,
            defaults={"is_enabled": True},
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.viewer,
            role=role,
            assigned_by=self.actor,
        )
        self.event = Event.objects.create(
            name="Local media event", start_at=timezone.now(), timezone="Europe/London"
        )
        self.series = EventSeries.objects.create(
            title="Local media series",
            first_start_at=timezone.now(),
            timezone="Europe/London",
            generation_mode=EventSeries.GenerationMode.ROLLING,
            recurrence_rule='{"frequency": "WEEKLY"}',
        )
        self.event_media = self.upload(event=self.event)
        self.series_media = self.upload(series=self.series)

    @staticmethod
    def upload(**owner):
        return EventMedia.objects.create(
            **owner,
            purpose=EventMedia.Purpose.GALLERY,
            media_kind=EventMedia.Kind.DOCUMENT,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="private/events/sensitive.pdf",
            original_filename="sensitive.pdf",
            mime_type="application/pdf",
        )

    def test_streams_after_resolution_and_reauthorizes_after_response_close(self):
        client = APIClient()
        login = client.post(
            "/api/v1/auth/login/",
            {"email": self.viewer.email, "password": self.password},
            format="json",
        )
        self.assertEqual(login.status_code, 200)
        targets = (
            f"/api/v1/events/{self.event.pk}/media/{self.event_media.pk}",
            f"/api/v1/event-series/{self.series.pk}/media/{self.series_media.pk}",
        )
        with (
            patch("events.media_access.default_storage.exists", return_value=True),
            patch("events.views.default_storage.open", side_effect=lambda *args, **kwargs: BytesIO(b"pdf")),
        ):
            for base in targets:
                access = client.get(f"{base}/access/")
                self.assertEqual(access.status_code, 200)
                preview = client.get(access.json()["url"])
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview["Content-Type"], "application/pdf")
                self.assertEqual(b"".join(preview.streaming_content), b"pdf")
                self.assertEqual(preview["Cache-Control"], "private, no-store")
                self.assertNotIn("Location", preview)
                preview.close()

        StaffCapabilityRestriction.objects.create(
            user=self.viewer,
            capability=CapabilityDefinition.objects.get(
                code=CapabilityDefinition.EVENTS_READ
            ),
            restricted_by=self.actor,
        )
        for base in targets:
            response = client.get(f"{base}/access/")
            self.assertEqual(response.status_code, 403)
