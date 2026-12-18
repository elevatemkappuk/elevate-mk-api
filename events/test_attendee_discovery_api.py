from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from community.models import CommunityProfile
from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation
from memberships.models import Membership
from people.models import Person


class Phase3HAttendeeApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        now = timezone.now()
        self.viewer = get_user_model().objects.create_user(
            email="attendee-viewer@example.com",
            password="Strong-password-123!",
            person_first_name="Viewer",
            person_last_name="Member",
            person_primary_email="attendee-viewer@example.com",
        )
        Membership.objects.create(
            person=self.viewer.person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        self.event = Event.objects.create(
            name="Attendee Discovery",
            start_at=now + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
            visibility=Event.Visibility.PUBLIC,
        )
        self.discovery = EventAttendeeDiscoveryConfig.objects.create(event=self.event)
        self.visible_person = self._person("Visible", "Member", attendance_visible=True)
        self.hidden_person = self._person("Hidden", "Member", attendance_visible=False)
        self.external_person = self._person("External", "Guest", attendance_visible=True)
        self._participate(self.visible_person)
        self._participate(self.hidden_person, method=EventParticipation.RegistrationMethod.STAFF)
        self._participate(self.external_person, method=EventParticipation.RegistrationMethod.EXTERNAL)

    def _person(self, first_name, last_name, *, attendance_visible):
        person = Person.objects.create(
            first_name=first_name,
            last_name=last_name,
            primary_email=f"{first_name.lower()}-{last_name.lower()}@example.com",
            record_type=Person.RecordType.BUSINESS,
        )
        CommunityProfile.objects.create(
            person=person,
            directory_visible=True,
            attendance_visible=attendance_visible,
        )
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        get_user_model().objects.create_user(
            email=person.primary_email,
            password="Strong-password-123!",
            person=person,
        )
        return person

    def _participate(self, person, *, method=EventParticipation.RegistrationMethod.NATIVE):
        return EventParticipation.objects.create(
            event=self.event,
            person=person,
            registration_method=method,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=EventParticipation.Status.REGISTERED,
        )

    def _community_session(self):
        self.client.force_login(self.viewer)
        session = self.client.session
        session["elevate_auth_context"] = "community"
        session["elevate_auth_version"] = self.viewer.auth_version
        session.save()

    def _url(self, suffix="attendees/"):
        return f"/api/v1/community/events/{self.event.public_id}/{suffix}"

    def test_authentication_and_viewer_eligibility_boundaries(self):
        url = self._url()
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(
            self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.viewer)}").status_code,
            401,
        )
        self.client.force_login(self.viewer)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = self.viewer.auth_version
        session.save()
        self.assertEqual(self.client.get(url).status_code, 401)

        self._community_session()
        self.viewer.person.membership.status = Membership.Status.FORMER
        self.viewer.person.membership.ended_at = timezone.localdate()
        self.viewer.person.membership.save(update_fields=["status", "ended_at"])
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_preview_contract_limit_privacy_count_and_cache_headers(self):
        self._community_session()
        response = self.client.get(self._url("attendees/preview/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.data["confirmed_count"], 2)
        self.assertEqual(response.data["community_confirmed_count"], 2)
        self.assertLessEqual(len(response.data["attendees"]), response.data["community_confirmed_count"])
        self.assertEqual(response.data["attendees"][0]["first_name"], "Visible")
        self.assertEqual(len(response.data["attendees"]), 1)
        self.assertFalse(response.data["has_more"])
        self.assertIn("profile_url", response.data["attendees"][0])
        self.assertNotIn("email", response.data["attendees"][0])
        self.assertNotIn("person_id", response.data["attendees"][0])

    def test_preview_is_bounded_and_has_more_uses_visible_rows_only(self):
        for index in range(6):
            person = self._person(f"Visible{index}", "Member", attendance_visible=True)
            self._participate(person)
        self._community_session()
        response = self.client.get(self._url("attendees/preview/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["attendees"]), 5)
        self.assertTrue(response.data["has_more"])
        self.assertEqual(response.data["confirmed_count"], 8)
        self.assertEqual(response.data["community_confirmed_count"], 8)

    def test_list_search_pagination_and_confirmed_count_are_separate(self):
        for index in range(21):
            person = self._person(f"Search{index:02d}", "Member", attendance_visible=True)
            self._participate(person)
        self._community_session()
        response = self.client.get(self._url(), {"q": " search ", "page_size": 20})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 21)
        self.assertEqual(response.data["confirmed_count"], 23)
        self.assertEqual(response.data["community_confirmed_count"], 23)
        self.assertLessEqual(response.data["count"], response.data["community_confirmed_count"])
        self.assertEqual(len(response.data["results"]), 20)
        self.assertIsNotNone(response.data["next"])
        self.assertIsNone(response.data["previous"])
        self.assertEqual(
            self.client.get(self._url(), {"q": "Hidden"}).data["count"],
            0,
        )
        self.assertEqual(self.client.get(self._url(), {"page_size": 101}).status_code, 400)
        self.assertEqual(self.client.get(self._url(), {"page": 0}).status_code, 400)
        self.assertEqual(self.client.get(self._url(), {"page": 3, "page_size": 20}).status_code, 404)

    def test_disabled_discovery_returns_empty_contract_without_count(self):
        self.discovery.is_enabled = False
        self.discovery.save(update_fields=["is_enabled", "updated_at"])
        self._community_session()
        preview = self.client.get(self._url("attendees/preview/"))
        listing = self.client.get(self._url())
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(preview.data, {
            "discovery_enabled": False,
            "confirmed_count": None,
            "community_confirmed_count": None,
            "attendees": [],
            "has_more": False,
        })
        self.assertEqual(listing.data["confirmed_count"], None)
        self.assertEqual(listing.data["community_confirmed_count"], None)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(listing.data["results"], [])

    def test_unavailable_events_and_invalid_queries_are_controlled(self):
        self._community_session()
        self.event.publication_status = Event.PublicationStatus.UNPUBLISHED
        self.event.save(update_fields=["publication_status"])
        self.assertEqual(self.client.get(self._url()).status_code, 404)
        self.event.publication_status = Event.PublicationStatus.PUBLISHED
        self.event.save(update_fields=["publication_status"])
        self.assertEqual(self.client.get(self._url(), {"unsupported": "x"}).status_code, 400)
        self.assertEqual(self.client.get(self._url("attendees/preview/?q=visible")).status_code, 400)

    def test_restrictions_and_reads_do_not_mutate_participation_or_configuration(self):
        before_participations = EventParticipation.objects.count()
        before_configs = EventAttendeeDiscoveryConfig.objects.count()
        self._community_session()
        response = self.client.get(self._url("attendees/preview/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EventParticipation.objects.count(), before_participations)
        self.assertEqual(EventAttendeeDiscoveryConfig.objects.count(), before_configs)

    def test_community_count_includes_only_eligible_members_and_ignores_visibility(self):
        from community.models import CommunityAttendanceVisibilityRestriction

        first = self._person("Community", "Visible", attendance_visible=False)
        first.community_profile.directory_visible = False
        first.community_profile.save(update_fields=["directory_visible"])
        self._participate(first)

        second = self._person("Community", "Restricted", attendance_visible=False)
        self._participate(second, method=EventParticipation.RegistrationMethod.STAFF)
        CommunityAttendanceVisibilityRestriction.objects.create(person=second, reason="Privacy review")

        contact = Person.objects.create(
            first_name="Staff",
            last_name="Contact",
            primary_email="staff-contact@example.com",
        )
        CommunityProfile.objects.create(person=contact, directory_visible=True, attendance_visible=True)
        self._participate(contact, method=EventParticipation.RegistrationMethod.STAFF)

        self._community_session()
        response = self.client.get(self._url("attendees/preview/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["confirmed_count"], 5)
        self.assertEqual(response.data["community_confirmed_count"], 4)
        listing = self.client.get(self._url())
        self.assertEqual(listing.data["community_confirmed_count"], 4)
