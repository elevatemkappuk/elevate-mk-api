from datetime import timedelta

from django.test import TestCase
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from community.models import CommunityProfile
from events.models import Event, EventParticipation
from memberships.models import Membership
from people.models import Person
from community.throttles import CommunityAttendanceReadThrottle, CommunityAttendanceWriteThrottle
from community.views import CommunityAttendanceVisibilityView
from events.consumer_views import CommunityEventAttendanceVisibilityView


class Phase3HVisibilityPreferenceApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        person = Person.objects.create(
            first_name="Preference",
            last_name="Member",
            primary_email="preference@example.com",
            record_type=Person.RecordType.BUSINESS,
        )
        self.user = User.objects.create_user(email="preference@example.com", password="Strong-password-123!", person=person)
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        self.profile = CommunityProfile.objects.create(person=person, directory_visible=True)
        self.event = Event.objects.create(
            name="Preference Event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.UNPUBLISHED,
        )
        self.participation = EventParticipation.objects.create(
            event=self.event,
            person=person,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            status=EventParticipation.Status.CANCELLED,
        )
        self.global_url = "/api/v1/community/profile/attendance-visibility/"
        self.event_url = f"/api/v1/community/events/{self.event.public_id}/attendance-visibility/"

    def community_session(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.user.auth_version
        session.save()

    def test_attendance_endpoints_share_dedicated_read_write_scopes(self):
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["community_attendance_read"], "60/minute")
        self.assertEqual(rates["community_attendance_write"], "30/hour")
        self.assertEqual(CommunityAttendanceVisibilityView.throttle_scope, "community_attendance_read")
        self.assertEqual(CommunityEventAttendanceVisibilityView.throttle_scope, "community_attendance_read")
        self.assertEqual(CommunityAttendanceReadThrottle.scope, "community_attendance_read")
        self.assertEqual(CommunityAttendanceWriteThrottle.scope, "community_attendance_write")
        self.assertEqual(rates["community_account_marketing"], "10/hour")

    def test_global_preference_is_strictly_validated_and_audited(self):
        self.community_session()
        self.assertEqual(self.client.get(self.global_url).data, {"attendance_visible": True})
        self.assertEqual(self.client.patch(self.global_url, {"attendance_visible": "true"}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(self.global_url, {"unsupported": True}, format="json").status_code, 400)
        response = self.client.patch(self.global_url, {"attendance_visible": False}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"attendance_visible": False})
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.attendance_visible)
        self.assertTrue(AuditEvent.objects.filter(entity_type="CommunityProfile", entity_id=str(self.profile.id)).exists())
        response = self.client.patch(self.global_url, {"attendance_visible": True}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"attendance_visible": True})
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.attendance_visible)
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_new_profiles_default_to_visible_without_overwriting_explicit_opt_outs(self):
        self.assertTrue(self.profile.attendance_visible)
        self.profile.attendance_visible = False
        self.profile.save(update_fields=["attendance_visible", "updated_at"])
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.attendance_visible)

    def test_event_preference_supports_inheritance_and_preserves_global_value(self):
        self.community_session()
        global_response = self.client.patch(self.global_url, {"attendance_visible": True}, format="json")
        self.assertEqual(global_response.status_code, 200, global_response.data)
        response = self.client.get(self.event_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["attendance_visible"], None)
        self.assertTrue(response.data["global_attendance_visible"])
        self.assertTrue(response.data["effective_attendance_visible"])

        response = self.client.patch(self.event_url, {"attendance_visible": False}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["attendance_visible"])
        self.assertTrue(response.data["global_attendance_visible"])
        self.assertFalse(response.data["effective_attendance_visible"])
        self.participation.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertFalse(self.participation.attendance_visible)
        self.assertTrue(self.profile.attendance_visible)

        response = self.client.patch(self.event_url, {"attendance_visible": None}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["attendance_visible"])
        self.assertTrue(response.data["effective_attendance_visible"])

    def test_event_preference_is_available_for_cancelled_unpublished_owned_participation(self):
        self.community_session()
        self.assertEqual(self.client.get(self.event_url).status_code, 200)
        self.assertEqual(self.client.patch(self.event_url, {"attendance_visible": True}, format="json").status_code, 200)

    def test_missing_external_or_other_participation_is_generic_not_found(self):
        self.community_session()
        external_event = Event.objects.create(name="External", start_at=timezone.now() + timedelta(days=1))
        EventParticipation.objects.create(
            event=external_event,
            person=self.user.person,
            registration_method=EventParticipation.RegistrationMethod.EXTERNAL,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
        )
        external_url = f"/api/v1/community/events/{external_event.public_id}/attendance-visibility/"
        self.assertEqual(self.client.get(external_url).status_code, 404)
        self.assertEqual(self.client.patch("/api/v1/community/events/00000000-0000-0000-0000-000000000000/attendance-visibility/", {"attendance_visible": True}, format="json").status_code, 404)

    def test_anonymous_and_ineligible_callers_are_rejected(self):
        self.assertEqual(self.client.get(self.global_url).status_code, 401)
        self.community_session()
        self.user.person.membership.status = Membership.Status.FORMER
        self.user.person.membership.ended_at = timezone.localdate()
        self.user.person.membership.save(update_fields=["status", "ended_at"])
        self.assertEqual(self.client.patch(self.global_url, {"attendance_visible": True}, format="json").status_code, 403)
