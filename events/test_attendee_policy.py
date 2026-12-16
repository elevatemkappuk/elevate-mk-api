from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from community.models import CommunityAttendanceVisibilityRestriction, CommunityProfile
from events.attendee_services import confirmed_attendee_count, confirmed_attendee_queryset, visible_attendee_queryset
from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation
from memberships.models import Membership
from people.models import Person


class Phase3HAttendeePolicyTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.event = Event.objects.create(
            name="Discovery Event",
            start_at=now + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        EventAttendeeDiscoveryConfig.objects.create(event=self.event)
        self.viewer = self._member("Viewer", "Member", "viewer@example.com")

    def _member(self, first_name, last_name, email):
        person = Person.objects.create(
            first_name=first_name,
            last_name=last_name,
            primary_email=email,
            record_type=Person.RecordType.BUSINESS,
        )
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=timezone.localdate(),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )
        user = User.objects.create_user(email=email, password="Strong-password-123!", person=person)
        CommunityProfile.objects.create(person=person, directory_visible=True, attendance_visible=True)
        return user

    def _participation(self, person, *, method=EventParticipation.RegistrationMethod.NATIVE, lifecycle=None, status=None, attendance_visible=None):
        return EventParticipation.objects.create(
            event=self.event,
            person=person,
            registration_method=method,
            registration_lifecycle=lifecycle or EventParticipation.RegistrationLifecycle.CONFIRMED,
            status=status or EventParticipation.Status.REGISTERED,
            attendance_visible=attendance_visible,
        )

    def test_count_is_independent_of_individual_consent_but_excludes_non_confirmed_sources(self):
        hidden = self._member("Hidden", "Member", "hidden@example.com")
        hidden.person.community_profile.attendance_visible = False
        hidden.person.community_profile.save(update_fields=["attendance_visible"])
        self._participation(hidden.person)

        contact = Person.objects.create(first_name="Staff", last_name="Contact", primary_email="contact@example.com")
        CommunityProfile.objects.create(person=contact, directory_visible=True)
        self._participation(contact, method=EventParticipation.RegistrationMethod.STAFF)

        external = Person.objects.create(first_name="External", last_name="Guest", primary_email="external@example.com")
        self._participation(external, method=EventParticipation.RegistrationMethod.EXTERNAL)
        eligible = confirmed_attendee_queryset(event_id=self.event.pk)
        self.assertEqual(eligible.count(), 2)
        self.assertNotIn(external.pk, eligible.values_list("person_id", flat=True))
        self.assertEqual(confirmed_attendee_count(event_id=self.event.pk), 2)

    def test_visible_query_applies_directory_consent_and_active_restrictions(self):
        visible = self._member("Visible", "Member", "visible@example.com")
        self._participation(visible.person)
        hidden = self._member("Hidden", "Member", "hidden2@example.com")
        hidden.person.community_profile.attendance_visible = False
        hidden.person.community_profile.save(update_fields=["attendance_visible"])
        self._participation(hidden.person)

        rows = visible_attendee_queryset(event_id=self.event.pk, user=self.viewer).values_list("person__first_name", flat=True)
        self.assertEqual(list(rows), ["Visible"])
        CommunityAttendanceVisibilityRestriction.objects.create(
            person=visible.person,
            reason="Safety restriction",
        )
        self.assertFalse(visible_attendee_queryset(event_id=self.event.pk, user=self.viewer).exists())

    def test_event_discovery_disable_is_read_only_and_hides_count(self):
        config = self.event.attendee_discovery_config
        config.is_enabled = False
        config.save(update_fields=["is_enabled", "updated_at"])
        self.assertEqual(confirmed_attendee_count(event_id=self.event.pk), 0)
        self.assertEqual(EventAttendeeDiscoveryConfig.objects.count(), 1)

    def test_ineligible_viewer_is_denied(self):
        self.viewer.person.membership.status = Membership.Status.FORMER
        self.viewer.person.membership.ended_at = timezone.localdate()
        self.viewer.person.membership.save(update_fields=["status", "ended_at"])
        with self.assertRaises(PermissionDenied):
            visible_attendee_queryset(event_id=self.event.pk, user=self.viewer)
