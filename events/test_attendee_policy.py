from unittest.mock import patch
from uuid import uuid4

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from community.models import CommunityAttendanceVisibilityRestriction, CommunityProfile
from events.attendee_services import (
    community_confirmed_attendee_count,
    community_confirmed_attendee_queryset,
    confirmed_attendee_count,
    confirmed_attendee_queryset,
    effective_attendance_visibility,
    visible_attendee_queryset,
)
from events.models import Event, EventAttendeeDiscoveryConfig, EventParticipation, EventRegistrationConfig
from events.registration_services import TicketCredential, register_native, register_staff_participation
from memberships.models import Membership
from people.models import Person


class FakeCredentialIssuer:
    def issue(self, *, participation, ticket_public_id=None):
        return TicketCredential(
            credential="attendance-policy-test-credential",
            credential_digest=uuid4().hex.ljust(64, "0"),
            credential_ciphertext=b"encrypted",
            credential_nonce=b"0123456789ab",
            credential_key_version="test-v1",
        )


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

    def test_community_count_requires_eligible_member_but_ignores_visibility_policy(self):
        from events.attendee_services import community_confirmed_attendee_count

        member = self._member("Community", "Member", "community-count@example.com")
        member.person.community_profile.attendance_visible = False
        member.person.community_profile.directory_visible = False
        member.person.community_profile.save(update_fields=["attendance_visible", "directory_visible"])
        self._participation(member.person)

        restricted = self._member("Restricted", "Member", "community-restricted@example.com")
        self._participation(restricted.person, method=EventParticipation.RegistrationMethod.STAFF)
        CommunityAttendanceVisibilityRestriction.objects.create(person=restricted.person, reason="Safeguarding")

        contact = Person.objects.create(first_name="Contact", last_name="Guest", primary_email="community-contact@example.com")
        CommunityProfile.objects.create(person=contact)
        self._participation(contact, method=EventParticipation.RegistrationMethod.STAFF)

        self.assertEqual(community_confirmed_attendee_count(event_id=self.event.pk), 2)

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

    def test_visible_identities_are_subset_of_eligible_community_count(self):
        eligible = self._member("Eligible", "Member", "eligible@example.com")
        self._participation(eligible.person)

        former = self._member("Former", "Member", "former@example.com")
        former.person.membership.status = Membership.Status.FORMER
        former.person.membership.ended_at = timezone.localdate()
        former.person.membership.save(update_fields=["status", "ended_at"])
        self._participation(former.person)

        inactive = self._member("Inactive", "Member", "inactive@example.com")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        self._participation(inactive.person, method=EventParticipation.RegistrationMethod.STAFF)

        contact = Person.objects.create(
            first_name="Contact",
            last_name="Guest",
            primary_email="contact-guest@example.com",
        )
        CommunityProfile.objects.create(person=contact, directory_visible=True, attendance_visible=True)
        self._participation(contact, method=EventParticipation.RegistrationMethod.STAFF)

        eligible_people = set(
            community_confirmed_attendee_queryset(event_id=self.event.pk).values_list("person_id", flat=True)
        )
        visible_people = set(
            visible_attendee_queryset(event_id=self.event.pk, user=self.viewer).values_list("person_id", flat=True)
        )
        self.assertEqual(community_confirmed_attendee_count(event_id=self.event.pk), 1)
        self.assertEqual(visible_people, eligible_people)
        self.assertLessEqual(len(visible_people), community_confirmed_attendee_count(event_id=self.event.pk))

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


class StaffRegistrationAttendanceVisibilityTests(Phase3HAttendeePolicyTests):
    def setUp(self):
        super().setUp()
        EventRegistrationConfig.objects.create(
            event=self.event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            capacity=10,
        )
        self.issuer = FakeCredentialIssuer()

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_registration_inherits_global_attendance_preference(self, _has_capability):
        for global_visible in (True, False):
            with self.subTest(global_visible=global_visible):
                person_user = self._member(
                    f"Staff{global_visible}",
                    "Member",
                    f"staff-{global_visible}@example.com",
                )
                profile = person_user.person.community_profile
                profile.attendance_visible = global_visible
                profile.save(update_fields=["attendance_visible", "updated_at"])

                participation, _ticket = register_staff_participation(
                    event_id=self.event.pk,
                    person_id=person_user.person.pk,
                    actor=self.viewer,
                    justification="Approved staff registration.",
                    credential_issuer=self.issuer,
                )

                self.assertIsNone(participation.attendance_visible)
                self.assertEqual(
                    effective_attendance_visibility(
                        participation=participation,
                        global_visible=global_visible,
                    ),
                    global_visible,
                )

    @override_settings(EVENTS_NATIVE_REGISTRATION_ENABLED=True)
    @patch("events.registration_services.user_has_capability", return_value=True)
    def test_staff_and_community_registration_paths_have_nullable_default_parity(self, _has_capability):
        staff_user = self._member("Staff", "Created", "staff-created@example.com")
        community_user = self._member("Community", "Created", "community-created@example.com")

        staff_participation, _staff_ticket = register_staff_participation(
            event_id=self.event.pk,
            person_id=staff_user.person.pk,
            actor=self.viewer,
            justification="Approved staff registration.",
            credential_issuer=self.issuer,
        )
        native_participation, _native_ticket = register_native(
            event_id=self.event.pk,
            user_id=community_user.pk,
            credential_issuer=self.issuer,
        )

        self.assertIsNone(staff_participation.attendance_visible)
        self.assertIsNone(native_participation.attendance_visible)
        self.assertTrue(
            effective_attendance_visibility(
                participation=staff_participation,
                global_visible=True,
            )
        )
        self.assertTrue(
            effective_attendance_visibility(
                participation=native_participation,
                global_visible=True,
            )
        )

    def test_existing_explicit_event_override_remains_authoritative(self):
        person_user = self._member("Override", "Member", "override@example.com")
        participation = self._participation(person_user.person, attendance_visible=False)

        self.assertFalse(
            effective_attendance_visibility(
                participation=participation,
                global_visible=True,
            )
        )
