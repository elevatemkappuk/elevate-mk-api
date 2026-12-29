from datetime import date, timedelta

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from accounts.revocation import issue_mobile_token_pair
from community.models import CommunityConnection, CommunityPost, CommunityProfile
from community.photo_tests import TestMemoryStorage
from community.directory import build_directory_projection
from community.feed import build_community_post_projection
from community.services import build_community_profile_projection
from memberships.models import Membership
from people.models import Person
from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation


class TestS3CompatibleMemoryStorage(TestMemoryStorage):
    """Provider-neutral test double for the S3-compatible read path."""


class CommunityProfilePhotoDeliveryTests(TestCase):
    endpoint = "/api/v1/community/profile-photos/{directory_id}/"
    storage_backend = "community.profile_photo_delivery_tests.TestMemoryStorage"

    def setUp(self):
        self.storage_override = override_settings(
            STORAGES={
                "default": {"BACKEND": self.storage_backend},
                "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
            }
        )
        self.storage_override.enable()
        storages._storages.clear()
        TestMemoryStorage.files.clear()
        self.addCleanup(self.storage_override.disable)
        self.addCleanup(storages._storages.clear)
        self.addCleanup(TestMemoryStorage.files.clear)
        self.client = APIClient()
        self.viewer = self.member("viewer@example.com", "Viewer")
        self.target = self.member("target@example.com", "Target")
        self.target_profile = self.target.person.community_profile
        self.target_profile.photo.save("target.jpg", ContentFile(b"jpeg-bytes"), save=True)
        self.client.force_authenticate(user=self.viewer)

    def member(self, email, first_name, *, visible=True):
        person = Person.objects.create(
            first_name=first_name,
            last_name="Member",
            primary_email=email,
            record_type=Person.RecordType.BUSINESS,
        )
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2026, 1, 1),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        user = User.objects.create_user(email=email, password="Strong-password-123!", person=person)
        CommunityProfile.objects.create(person=person, directory_visible=visible)
        return user

    def url(self, context, *, source_id=None, user=None):
        if user is not None:
            self.client.force_authenticate(user=user)
        query = f"?context={context}"
        if source_id is not None:
            query += f"&source_id={source_id}"
        return self.endpoint.format(directory_id=self.target_profile.directory_id) + query

    def assert_private_headers(self, response):
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("Authorization", response["Vary"])
        self.assertIn("Cookie", response["Vary"])
        self.assertIn("Origin", response["Vary"])

    def test_own_profile_is_streamed_with_private_headers_and_no_storage_url(self):
        response = self.client.get(
            self.url("profile", user=self.target),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(b"".join(response.streaming_content), b"jpeg-bytes")
        self.assert_private_headers(response)
        self.assertNotIn("/media/", response.url if hasattr(response, "url") else "")

    def test_cross_user_profile_and_hidden_directory_access_fail_closed(self):
        response = self.client.get(self.url("profile"))
        self.assertEqual(response.status_code, 404)
        self.assert_private_headers(response)

        self.target_profile.directory_visible = False
        self.target_profile.save(update_fields=["directory_visible", "updated_at"])
        response = self.client.get(self.url("directory"))
        self.assertEqual(response.status_code, 404)
        self.assert_private_headers(response)

    def test_accepted_connection_allows_photo_and_disconnect_revokes_it(self):
        connection = CommunityConnection.objects.create(
            person_low=min(self.viewer.person, self.target.person, key=lambda person: person.pk),
            person_high=max(self.viewer.person, self.target.person, key=lambda person: person.pk),
            requester=self.viewer.person,
            status=CommunityConnection.Status.ACCEPTED,
            accepted_at=timezone.now(),
        )
        response = self.client.get(self.url("connection"))
        self.assertEqual(response.status_code, 200)
        connection.status = CommunityConnection.Status.DISCONNECTED
        connection.disconnected_at = timezone.now()
        connection.save(update_fields=["status", "disconnected_at", "updated_at"])
        self.assertEqual(self.client.get(self.url("connection")).status_code, 404)

    def test_visible_feed_photo_is_revoked_when_post_is_removed(self):
        post = CommunityPost.objects.create(
            author=self.target.person,
            purpose=CommunityPost.Purpose.UPDATE,
            headline="Visible update",
            body="Visible body",
            audience=CommunityPost.Audience.ELEVATE_COMMUNITY,
        )
        response = self.client.get(self.url("feed", source_id=post.public_id))
        self.assertEqual(response.status_code, 200)
        post.status = CommunityPost.Status.MODERATOR_REMOVED
        post.save(update_fields=["status", "updated_at"])
        self.assertEqual(self.client.get(self.url("feed", source_id=post.public_id)).status_code, 404)

    def test_missing_photo_and_deactivated_account_return_no_bytes(self):
        self.target_profile.photo.delete(save=True)
        self.assertEqual(self.client.get(self.url("directory")).status_code, 404)
        self.target_profile.photo.save("target.jpg", ContentFile(b"jpeg-bytes"), save=True)
        self.viewer.is_active = False
        self.viewer.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(self.url("directory")).status_code, 404)

    def test_mobile_jwt_is_supported_and_crm_session_is_rejected(self):
        self.client.force_authenticate(user=None)
        token_pair = issue_mobile_token_pair(user=self.target)
        jwt_response = self.client.get(
            self.url("profile", user=None),
            HTTP_AUTHORIZATION=f"Bearer {token_pair.access_token}",
        )
        self.assertEqual(jwt_response.status_code, 200)

        self.client.force_login(self.target)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.target.auth_version
        session.save()
        self.assertEqual(self.client.get(self.url("profile")).status_code, 401)

    def test_projections_contain_api_routes_and_never_storage_urls(self):
        profile_projection = build_community_profile_projection(
            person=self.target.person,
            community_profile=self.target_profile,
        )
        directory_projection = build_directory_projection(self.target.person, photo_context="directory")
        post = CommunityPost.objects.create(
            author=self.target.person,
            purpose=CommunityPost.Purpose.UPDATE,
            headline="Projection update",
            body="Projection body",
            audience=CommunityPost.Audience.ELEVATE_COMMUNITY,
        )
        feed_projection = build_community_post_projection(post, viewer_person_id=self.viewer.person_id)
        for value in (
            profile_projection["community"]["photo_url"],
            directory_projection["photo_url"],
            feed_projection["author"]["photo_url"],
        ):
            self.assertTrue(value.startswith("/api/v1/community/"))
            self.assertNotIn("storageapi.dev", value)
            self.assertNotIn("signature", value)


class CommunityProfilePhotoS3CompatibleDeliveryTests(CommunityProfilePhotoDeliveryTests):
    storage_backend = "community.profile_photo_delivery_tests.TestS3CompatibleMemoryStorage"

    def test_authorized_photo_streams_from_s3_compatible_storage(self):
        response = self.client.get(self.url("profile", user=self.target))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(b"".join(response.streaming_content), b"jpeg-bytes")
        self.assert_private_headers(response)


class CommunityAttendeeProfilePhotoDeliveryTests(CommunityProfilePhotoDeliveryTests):
    def setUp(self):
        super().setUp()
        self.event = Event.objects.create(
            name="Photo visibility Event",
            start_at=timezone.now() + timedelta(days=1),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        EventAttendeeDiscoveryConfig.objects.create(event=self.event)
        EventParticipation.objects.create(
            event=self.event,
            person=self.target.person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
        )
        self.client.force_login(self.viewer)
        session_user = self.client.session
        session_user["elevate_auth_context"] = "community"
        session_user["elevate_auth_version"] = self.viewer.auth_version
        session_user.save()

    def test_attendee_visibility_is_rechecked_and_revoked(self):
        url = f"/api/v1/community/events/{self.event.public_id}/attendees/{self.target_profile.directory_id}/photo/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assert_private_headers(response)
        self.target_profile.attendance_visible = False
        self.target_profile.save(update_fields=["attendance_visible", "updated_at"])
        self.assertEqual(self.client.get(url).status_code, 404)
