from datetime import timedelta
from io import BytesIO
import json
import struct
import importlib
from zoneinfo import ZoneInfo
from datetime import timedelta
from unittest.mock import Mock, patch

from django.db import IntegrityError, transaction
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import InMemoryUploadedFile, SimpleUploadedFile, TemporaryUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.test import RequestFactory
from django.utils import timezone
from pypdf import PdfWriter
from PIL import Image
from rest_framework.test import APIClient
from config.test_utils import test_actor

from events.models import Event, EventCategory, EventDeletionEvidence, EventMedia, EventParticipation, EventPublicationSchedule, EventRegistrationConfig, EventSeries, EventSeriesRecovery, ExternalEventReference, FacilityDefinition, LayoutType, Ticket, Venue, VenueContact, VenueHireRate, VenueLayoutCapacity, VenueLifecycleState, VenueSpace, VenueSpaceLayoutCapacity
from events.services import attach_participation_reference, cancel_publication_schedule, create_media, delete_event, event_deletion_eligibility, generate_series_occurrences, get_or_create_event_from_reference, get_or_create_event_participation, process_due_publication_schedules, reschedule_event, sanitize_description_html, schedule_publication, transition_event, update_media
from events.services import create_event, create_event_series, update_event, update_event_series, location_navigation_payload, transition_event, location_freshness, _capture_location_snapshot
from events.registration_services import request_reconfirmation
from events.serializers import EventSerializer, EventSeriesSerializer, VenueSerializer
from events.admin import EventMediaAdmin, EventMediaAdminForm, VenueAdmin
from django.contrib import admin as django_admin
from audit.models import AuditEvent
from memberships.models import Membership
from people.models import Person
from staff_access.models import CapabilityDefinition, StaffCapabilityRestriction, StaffRole, StaffRoleAssignment
from events.location_contract import LocationSource, VENUE_GENERAL_RESPONSE_FIELDS, redact_location_audit_payload
from events.venue_services import VenueDependencyValidationError, location_dependencies, normalized_duplicate_candidates, transition_space, transition_venue
from events.venue_serializers import VenueManagementSerializer
from sponsors.models import ArrangementScope, ContributionType, Sponsor, SponsorType, SponsorshipArrangement
from notifications.models import TransactionalEmailJob


def valid_png_bytes():
    stream = BytesIO()
    image = Image.new("RGB", (128, 128))
    image.putdata([((index * 37) % 256, (index * 71) % 256, (index * 113) % 256) for index in range(128 * 128)])
    image.save(stream, format="PNG")
    return stream.getvalue()


def pdf_bytes():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return output.getvalue()


class VenueSnapshotFoundationTests(TestCase):
    def setUp(self):
        self.starts_at = timezone.now()
        self.venue = Venue.objects.create(name="Civic Hall", address_line_1="1 Main Street", town="Milton Keynes", postcode="MK1 1AA")
        self.other_venue = Venue.objects.create(name="Gallery", address_line_1="2 High Street", town="Milton Keynes", postcode="MK2 2BB")

    @patch("events.services.user_has_capability", return_value=True)
    def test_location_freshness_locks_nullable_location_sources_without_outer_join(self, _has_capability):
        event = Event.objects.create(name="Freshness without venue", start_at=self.starts_at + timedelta(days=2), timezone="Europe/London")

        result = location_freshness(record=event, actor=Mock())

        self.assertTrue(result["eligible"])
        self.assertEqual(result["record_id"], event.pk)

    @patch("events.services.user_has_capability", return_value=True)
    def test_event_series_location_freshness_uses_the_same_nullable_safe_locking(self, _has_capability):
        series = EventSeries.objects.create(
            title="Freshness series without venue",
            first_start_at=self.starts_at + timedelta(days=2),
            timezone="Europe/London",
            recurrence_rule='{"frequency":"WEEKLY"}',
        )

        result = location_freshness(record=series, actor=Mock())

        self.assertTrue(result["eligible"])
        self.assertEqual(result["record_id"], series.pk)

    def test_event_and_series_serializers_reject_client_snapshots(self):
        event = Event(name="Event", start_at=self.starts_at, timezone="Europe/London")
        series = EventSeries(title="Series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}')
        for serializer in (EventSerializer(instance=event, data={"venue_snapshot": {"name": "forged"}}, partial=True), EventSeriesSerializer(instance=series, data={"venue_snapshot": {"name": "forged"}}, partial=True)):
            self.assertFalse(serializer.is_valid())
            self.assertIn("venue_snapshot", serializer.errors)

    def test_event_location_foundation_fields_remain_server_managed(self):
        event = Event(name="Event", start_at=self.starts_at, timezone="Europe/London")
        series = EventSeries(title="Series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}')
        for serializer in (
            EventSerializer(instance=event, data={"location_source": LocationSource.ONE_OFF_STRUCTURED, "location_details": {"town": "Milton Keynes"}}, partial=True),
            EventSeriesSerializer(instance=series, data={"location_source": LocationSource.ONE_OFF_STRUCTURED, "location_details": {"town": "Milton Keynes"}}, partial=True),
        ):
            self.assertTrue(serializer.is_valid(), serializer.errors)

        for serializer in (
            EventSerializer(instance=event, data={"venue_snapshot": {"name": "forged"}}, partial=True),
            EventSeriesSerializer(instance=series, data={"venue_snapshot": {"name": "forged"}}, partial=True),
        ):
            self.assertFalse(serializer.is_valid())
            self.assertIn("venue_snapshot", serializer.errors)

        self.assertFalse(EventSerializer(instance=event, data={"arbitrary_snapshot": {"secret": "value"}}, partial=True).is_valid())
        self.assertFalse(EventSeriesSerializer(instance=series, data={"arbitrary_snapshot": {"secret": "value"}}, partial=True).is_valid())

    def test_event_unrelated_and_unchanged_venue_updates_preserve_snapshot(self):
        event = create_event(actor=None, name="Event", start_at=self.starts_at, timezone="Europe/London", venue=self.venue)
        original = event.venue_snapshot
        self.venue.name = "Renamed Civic Hall"
        self.venue.save(update_fields=["name"])
        update_event(event=event, actor=None, short_description="Updated")
        update_event(event=event, actor=None, venue=self.venue)
        event.refresh_from_db()
        self.assertEqual(event.venue_snapshot, original)

    def test_event_explicit_venue_replacement_refreshes_snapshot(self):
        event = create_event(actor=None, name="Event", start_at=self.starts_at, timezone="Europe/London", venue=self.venue)
        update_event(event=event, actor=None, venue=self.other_venue)
        event.refresh_from_db()
        self.assertEqual(event.venue_snapshot["venue"]["name"], self.other_venue.name)
        latest = AuditEvent.objects.filter(entity_type="Event", entity_id=event.pk, action=AuditEvent.Action.EVENT_UPDATED).latest("id")
        self.assertNotIn("venue_snapshot", latest.changes)

    def test_series_unrelated_and_unchanged_venue_updates_preserve_snapshot(self):
        series = create_event_series(actor=None, title="Series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}', generation_mode=EventSeries.GenerationMode.ROLLING, venue=self.venue)
        original = series.venue_snapshot
        self.venue.name = "Renamed Civic Hall"
        self.venue.save(update_fields=["name"])
        update_event_series(series=series, actor=None, short_description="Updated")
        update_event_series(series=series, actor=None, venue=self.venue)
        series.refresh_from_db()
        self.assertEqual(series.venue_snapshot, original)

    def test_series_explicit_venue_replacement_refreshes_snapshot(self):
        series = create_event_series(actor=None, title="Series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}', generation_mode=EventSeries.GenerationMode.ROLLING, venue=self.venue)
        update_event_series(series=series, actor=None, venue=self.other_venue)
        series.refresh_from_db()
        self.assertEqual(series.venue_snapshot["venue"]["name"], self.other_venue.name)

    def test_legacy_location_name_remains_available(self):
        event = Event.objects.create(name="Legacy location", start_at=self.starts_at, timezone="Europe/London", location_name="One-off room")
        self.assertEqual(EventSerializer(event).data["location_name"], "One-off room")
        self.assertEqual(LocationSource.VALUES, {"ONLINE", "REUSABLE_VENUE", "ONE_OFF_STRUCTURED", "LEGACY_UNSTRUCTURED"})

    def test_general_venue_response_and_snapshot_projection_are_explicit(self):
        venue_data = VenueSerializer(self.venue).data
        self.assertEqual(
            set(venue_data),
            {"id", *VENUE_GENERAL_RESPONSE_FIELDS},
        )
        event = Event.objects.create(
            name="Projected snapshot",
            start_at=self.starts_at,
            timezone="Europe/London",
            venue=self.venue,
            venue_snapshot={"name": "Civic Hall", "future_restricted_key": "must not escape"},
        )
        serialized = EventSerializer(event).data
        self.assertEqual(serialized["venue_snapshot"], {"name": "Civic Hall"})

    def test_location_details_projection_is_allowlisted_and_restricted(self):
        event = Event.objects.create(
            name="Projected details",
            start_at=self.starts_at,
            timezone="Europe/London",
            location_source=LocationSource.ONE_OFF_STRUCTURED,
            location_details={
                "display_name": "Side room",
                "town": "Milton Keynes",
                "arrival_instructions": "Use the side entrance",
                "restricted_arrival_instructions": "Security desk only",
                "unknown_secret": "must not escape",
            },
        )
        self.assertEqual(
            EventSerializer(event).data["location_details"],
            {"display_name": "Side room", "town": "Milton Keynes", "arrival_instructions": "Use the side entrance"},
        )

        request = RequestFactory().get("/api/v1/events/")
        request.user = type("User", (), {"is_authenticated": True})()
        with patch("staff_access.permissions.user_has_capability", return_value=True):
            projected = EventSerializer(event, context={"request": request}).data
        self.assertEqual(projected["location_details"]["restricted_arrival_instructions"], "Security desk only")


    def test_nested_location_audit_payloads_use_change_markers(self):
        projected = redact_location_audit_payload({
            "venue_snapshot": {"address_line_1": "1 Main Street"},
            "nested": [{
                "directions": "private arrival route",
                "restricted_arrival_instructions": "staff entrance only",
                "name": "Civic Hall",
            }],
        })
        self.assertEqual(projected["venue_snapshot"], {"updated": True})
        self.assertEqual(projected["nested"][0]["directions"], {"updated": True})
        self.assertEqual(projected["nested"][0]["restricted_arrival_instructions"], {"updated": True})
        self.assertEqual(projected["nested"][0]["name"], "Civic Hall")

    def test_inactive_venue_assignments_are_rejected_but_unchanged_references_survive(self):
        inactive = Venue.objects.create(name="Closed venue", is_active=False)
        with self.assertRaises(ValidationError):
            create_event(actor=None, name="Blocked event", start_at=self.starts_at, timezone="Europe/London", venue=inactive)
        with self.assertRaises(ValidationError):
            create_event_series(actor=None, title="Blocked series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}', generation_mode=EventSeries.GenerationMode.ROLLING, venue=inactive)

        event = create_event(actor=None, name="Historical event", start_at=self.starts_at, timezone="Europe/London", venue=self.venue)
        self.venue.is_active = False
        self.venue.save(update_fields=["is_active"])
        update_event(event=event, actor=None, short_description="Unrelated edit")
        update_event(event=event, actor=None, venue=self.venue)
        with self.assertRaises(ValidationError):
            update_event(event=event, actor=None, venue=inactive)

    def test_inactive_venue_is_not_newly_published_or_scheduled(self):
        inactive = Venue.objects.create(name="Unavailable", is_active=False)
        event = Event.objects.create(name="Unavailable event", start_at=self.starts_at, timezone="Europe/London", venue=inactive)
        with self.assertRaises(ValidationError):
            transition_event(event=event, actor=None, transition="publish")
        with self.assertRaises(ValidationError):
            schedule_publication(event=event, actor=None, action="PUBLISH", execute_at=self.starts_at, idempotency_key="inactive-venue-publish")

    def test_inactive_series_venue_cannot_generate_new_occurrences(self):
        inactive = Venue.objects.create(name="Unavailable series venue", is_active=False)
        series = EventSeries.objects.create(
            title="Unavailable series", timezone="Europe/London", first_start_at=self.starts_at,
            recurrence_rule='{"frequency":"WEEKLY"}', generation_mode=EventSeries.GenerationMode.ROLLING,
            venue=inactive, venue_snapshot=inactive.snapshot(),
        )
        with self.assertRaises(ValidationError):
            generate_series_occurrences(series=series, limit=1)

    def test_service_paths_reject_client_snapshot_overrides(self):
        with self.assertRaises(ValidationError):
            create_event(actor=None, name="Event", start_at=self.starts_at, timezone="Europe/London", venue_snapshot={"name": "forged"})
        with self.assertRaises(ValidationError):
            create_event_series(actor=None, title="Series", timezone="Europe/London", first_start_at=self.starts_at, recurrence_rule='{"frequency":"WEEKLY"}', generation_mode=EventSeries.GenerationMode.ROLLING, venue_snapshot={"name": "forged"})

    def test_venue_admin_disables_permanent_delete_paths(self):
        venue_admin = VenueAdmin(Venue, django_admin.site)
        request = RequestFactory().get("/admin/events/venue/")
        self.assertFalse(venue_admin.has_delete_permission(request, self.venue))
        with self.assertRaises(PermissionDenied):
            venue_admin.delete_model(request, self.venue)
        with self.assertRaises(PermissionDenied):
            venue_admin.delete_queryset(request, Venue.objects.filter(pk=self.venue.pk))


class EventLocationContractEndpointTests(TestCase):
    password = "event-location-contract-pass"

    def setUp(self):
        self.actor = test_actor()
        self.manager = self._staff("event-location-manager@example.invalid")
        self.admin = self._staff("event-location-admin@example.invalid")
        self.viewer = self._staff("event-location-viewer@example.invalid")
        StaffRoleAssignment.objects.assign_role(user=self.manager, role=StaffRole.CRM_MANAGER, assigned_by=self.actor)
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.CRM_ADMIN, assigned_by=self.actor)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.CRM_VIEWER, assigned_by=self.actor)
        self.venue = Venue.objects.create(
            name="Civic Hall", address_line_1="1 Main Street", town="Milton Keynes",
            postcode="MK1 1AA", country_code="GB",
        )
        self.space = VenueSpace.objects.create(venue=self.venue, name="Room One")

    def _staff(self, email):
        return get_user_model().objects.create_user(
            email=email,
            password=self.password,
            person_first_name="Location",
            person_last_name="Tester",
            person_record_type=Person.RecordType.STAFF,
        )

    def _client(self, user):
        client = APIClient()
        response = client.post("/api/v1/auth/login/", {"email": user.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return client

    def _restricted_editor(self):
        user = self._staff("event-location-restricted-editor@example.invalid")
        StaffRoleAssignment.objects.assign_role(user=user, role=StaffRole.CRM_MANAGER, assigned_by=self.actor)
        for code in (
            CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_READ,
            CapabilityDefinition.EVENTS_LOCATION_RESTRICTED_MANAGE,
        ):
            StaffCapabilityRestriction.objects.create(
                user=user,
                capability=CapabilityDefinition.objects.get(code=code),
                restricted_by=self.actor,
            )
        return user

    def test_ineligible_location_freshness_returns_controlled_validation_for_event_and_series(self):
        client = self._client(self.admin)
        event = Event.objects.create(
            name="Completed location event",
            start_at=timezone.now() - timedelta(days=1),
            timezone="Europe/London",
            status=Event.Status.COMPLETED,
        )
        series = EventSeries.objects.create(
            title="Inactive location series",
            first_start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            recurrence_rule='{"frequency":"WEEKLY"}',
            is_active=False,
        )

        event_response = client.get(f"/api/v1/events/{event.pk}/location/freshness/")
        series_response = client.get(f"/api/v1/event-series/{series.pk}/location/freshness/")

        self.assertEqual(event_response.status_code, 400)
        self.assertEqual(series_response.status_code, 400)
        self.assertIn("record", event_response.data)
        self.assertIn("record", series_response.data)

    def test_event_create_update_and_privacy_projection(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/events/",
            {
                "name": "One-off event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Community room",
                    "town": "Milton Keynes",
                    "country_code": "GB",
                    "restricted_arrival_instructions": "Use the staff entrance",
                },
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        event_id = created.data["id"]
        self.assertEqual(created.data["location_source"], LocationSource.ONE_OFF_STRUCTURED)
        self.assertEqual(created.data["location_details"]["display_name"], "Community room")
        self.assertEqual(created.data["location_details"]["restricted_arrival_instructions"], "Use the staff entrance")

        updated = manager.patch(
            f"/api/v1/events/{event_id}/",
            {
                "location_source": LocationSource.REUSABLE_VENUE,
                "venue": self.venue.pk,
                "venue_space": self.space.pk,
                "location_details": {"display_name": "Room One", "arrival_instructions": "Enter through reception"},
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["location_source"], LocationSource.REUSABLE_VENUE)
        self.assertEqual(updated.data["venue"], self.venue.pk)
        self.assertEqual(updated.data["venue_space"], self.space.pk)
        self.assertEqual(updated.data["location_details"]["arrival_instructions"], "Enter through reception")
        self.assertIn("schema_version", updated.data["venue_snapshot"])

        viewer = self._client(self.viewer)
        projected = viewer.get(f"/api/v1/events/{event_id}/")
        self.assertEqual(projected.status_code, 200, projected.data)
        self.assertEqual(projected.data["location_details"]["display_name"], "Room One")
        self.assertNotIn("restricted_arrival_instructions", projected.data["location_details"])

    def test_event_patch_reconfirms_staff_participation_through_crm_endpoint(self):
        event = Event.objects.create(
            name="CRM reconfirmation event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
        )
        person = Person.objects.create(first_name="CRM", last_name="Participant", primary_email="crm-participant@example.invalid")
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registered_at=timezone.now(),
        )
        ticket = Ticket.objects.create(participation=participation)
        registered_at = participation.registered_at
        client = self._client(self.manager)

        response = client.patch(
            f"/api/v1/events/{event.pk}/",
            {"start_at": (event.start_at + timedelta(hours=1)).isoformat()},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertEqual(participation.registered_at, registered_at)
        self.assertTrue(ticket.is_current)
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=participation, notification_kind="EVENT_CHANGED").exists())

    def test_staff_reconfirmation_endpoint_restores_current_ticket_validity(self):
        event = Event.objects.create(
            name="Staff reconfirmation event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
        )
        person = Person.objects.create(first_name="Contact", last_name="Reconfirmation", primary_email="reconfirm@example.invalid")
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registered_at=timezone.now() - timedelta(days=1),
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )
        ticket = Ticket.objects.create(participation=participation)
        registered_at = participation.registered_at

        response = self._client(self.manager).post(
            f"/api/v1/participations/{participation.pk}/reconfirm/",
            {"justification": "Confirmed the revised Event schedule with the participant."},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        participation.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(participation.registration_lifecycle, EventParticipation.RegistrationLifecycle.CONFIRMED)
        self.assertIsNone(participation.reconfirmation_deadline)
        self.assertEqual(participation.registered_at, registered_at)
        self.assertEqual(response.data["ticket"]["public_id"], str(ticket.public_id))
        self.assertTrue(response.data["ticket"]["effective_valid"])
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=participation, ticket=ticket, notification_kind="RECONFIRMED").exists())

    def test_cancelled_event_metrics_have_no_effective_capacity_without_actionable_going(self):
        event = Event.objects.create(
            name="Cancelled metrics event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
            status=Event.Status.CANCELLED,
        )
        EventRegistrationConfig.objects.create(
            event=event,
            registration_method=EventRegistrationConfig.RegistrationMethod.NATIVE,
            capacity=5,
        )
        confirmed = Person.objects.create(first_name="Confirmed", last_name="Cancelled")
        pending = Person.objects.create(first_name="Pending", last_name="Cancelled")
        EventParticipation.objects.create(
            event=event,
            person=confirmed,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
        )
        EventParticipation.objects.create(
            event=event,
            person=pending,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )

        response = self._client(self.manager).get(f"/api/v1/events/{event.pk}/participants/")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"]["total_going"], 0)
        self.assertEqual(response.data["summary"]["pending_reconfirmations"], 0)
        self.assertEqual(response.data["summary"]["occupied_capacity"], 0)
        self.assertIsNone(response.data["summary"]["remaining_capacity"])
        self.assertEqual(response.data["summary"]["capacity"], 5)

    def test_reinstate_endpoint_reopens_active_participation_for_reconfirmation(self):
        event = Event.objects.create(
            name="Reinstatement event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
            status=Event.Status.CANCELLED,
            cancellation_reason="Venue availability changed",
        )
        active_person = Person.objects.create(first_name="Active", last_name="Participant", primary_email="active@example.invalid")
        native_person = Person.objects.create(first_name="Native", last_name="Participant", primary_email="native@example.invalid")
        cancelled_person = Person.objects.create(first_name="Cancelled", last_name="Participant")
        expired_person = Person.objects.create(first_name="Expired", last_name="Participant")
        active = EventParticipation.objects.create(
            event=event,
            person=active_person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            registered_at=timezone.now() - timedelta(days=2),
        )
        ticket = Ticket.objects.create(participation=active)
        native = EventParticipation.objects.create(
            event=event,
            person=native_person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CONFIRMED,
            registration_method=EventParticipation.RegistrationMethod.NATIVE,
            registered_at=timezone.now() - timedelta(days=1),
        )
        native_ticket = Ticket.objects.create(participation=native)
        cancelled = EventParticipation.objects.create(
            event=event,
            person=cancelled_person,
            status=EventParticipation.Status.CANCELLED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        expired = EventParticipation.objects.create(
            event=event,
            person=expired_person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.EXPIRED,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
        )
        registered_at = active.registered_at

        client = self._client(self.admin)
        response = client.post(
            f"/api/v1/events/{event.pk}/reinstate/",
            {"reason": "The venue is available again and participants need to reconfirm."},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        event.refresh_from_db()
        active.refresh_from_db()
        native.refresh_from_db()
        cancelled.refresh_from_db()
        expired.refresh_from_db()
        ticket.refresh_from_db()
        native_ticket.refresh_from_db()
        self.assertEqual(event.status, Event.Status.SCHEDULED)
        self.assertEqual(active.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertEqual(native.registration_lifecycle, EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION)
        self.assertGreater(active.reconfirmation_deadline, timezone.now())
        self.assertLessEqual(active.reconfirmation_deadline, event.start_at)
        self.assertEqual(active.registered_at, registered_at)
        self.assertTrue(ticket.is_current)
        self.assertTrue(native_ticket.is_current)
        self.assertEqual(cancelled.registration_lifecycle, EventParticipation.RegistrationLifecycle.CANCELLED)
        self.assertEqual(expired.registration_lifecycle, EventParticipation.RegistrationLifecycle.EXPIRED)
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=active, notification_kind="EVENT_REINSTATED").exists())
        self.assertTrue(TransactionalEmailJob.objects.filter(participation=native, notification_kind="EVENT_REINSTATED").exists())
        metrics = client.get(f"/api/v1/events/{event.pk}/participants/")
        self.assertEqual(metrics.status_code, 200, metrics.data)
        self.assertEqual(metrics.data["summary"]["total_going"], 0)
        self.assertEqual(metrics.data["summary"]["occupied_capacity"], 2)
        self.assertEqual(metrics.data["summary"]["pending_reconfirmations"], 2)
        denied = self._client(self.manager).post(
            f"/api/v1/events/{event.pk}/reinstate/",
            {"reason": "Manager must not perform this lifecycle mutation."},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)

    def test_cancelled_event_rejects_reconfirmation(self):
        event = Event.objects.create(
            name="Cancelled reconfirmation event",
            start_at=timezone.now() + timedelta(days=3),
            timezone="Europe/London",
            status=Event.Status.CANCELLED,
        )
        person = Person.objects.create(first_name="Pending", last_name="Cancelled", primary_email="pending-cancelled@example.invalid")
        participation = EventParticipation.objects.create(
            event=event,
            person=person,
            status=EventParticipation.Status.REGISTERED,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.PENDING_RECONFIRMATION,
            registration_method=EventParticipation.RegistrationMethod.STAFF,
            reconfirmation_deadline=timezone.now() + timedelta(hours=24),
        )

        with self.assertRaises(ValidationError):
            request_reconfirmation(participation_id=participation.pk, actor=self.manager)

    def test_event_and_series_location_audits_redact_restricted_details(self):
        manager = self._client(self.manager)
        event_created = manager.post(
            "/api/v1/events/",
            {
                "name": "Audited restricted event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Private room",
                    "town": "Milton Keynes",
                    "restricted_arrival_instructions": "event-create-secret",
                },
            },
            format="json",
        )
        self.assertEqual(event_created.status_code, 201, event_created.data)
        event_create_audit = AuditEvent.objects.filter(
            entity_type="Event", entity_id=event_created.data["id"], action=AuditEvent.Action.EVENT_CREATED,
        ).latest("id")
        self.assertNotIn("event-create-secret", json.dumps(event_create_audit.changes or {}))

        event_updated = manager.patch(
            f"/api/v1/events/{event_created.data['id']}/",
            {"location_details": {
                "display_name": "Updated private room",
                "town": "Milton Keynes",
                "restricted_arrival_instructions": "event-update-secret",
            }},
            format="json",
        )
        self.assertEqual(event_updated.status_code, 200, event_updated.data)
        event_update_audit = AuditEvent.objects.filter(
            entity_type="Event", entity_id=event_created.data["id"], action=AuditEvent.Action.EVENT_UPDATED,
        ).latest("id")
        self.assertNotIn("event-update-secret", json.dumps(event_update_audit.changes or {}))
        self.assertEqual(
            event_update_audit.changes["location_details"]["to"]["restricted_arrival_instructions"],
            {"updated": True},
        )

        series_created = manager.post(
            "/api/v1/event-series/",
            {
                "title": "Audited restricted series",
                "first_start_at": (timezone.now() + timedelta(days=3)).isoformat(),
                "timezone": "Europe/London",
                "recurrence_rule": json.dumps({"frequency": "WEEKLY", "interval": 1}),
                "generation_mode": "ROLLING",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Series private room",
                    "town": "Milton Keynes",
                    "restricted_arrival_instructions": "series-create-secret",
                },
            },
            format="json",
        )
        self.assertEqual(series_created.status_code, 201, series_created.data)
        series_create_audit = AuditEvent.objects.filter(
            entity_type="EventSeries", entity_id=series_created.data["id"], action=AuditEvent.Action.EVENT_UPDATED,
        ).latest("id")
        self.assertNotIn("series-create-secret", json.dumps(series_create_audit.changes or {}))
        self.assertNotIn("series-create-secret", json.dumps(series_create_audit.metadata or {}))

        series_updated = manager.patch(
            f"/api/v1/event-series/{series_created.data['id']}/",
            {"location_details": {
                "display_name": "Updated series private room",
                "town": "Milton Keynes",
                "restricted_arrival_instructions": "series-update-secret",
            }},
            format="json",
        )
        self.assertEqual(series_updated.status_code, 200, series_updated.data)
        series_update_audit = AuditEvent.objects.filter(
            entity_type="EventSeries", entity_id=series_created.data["id"], action=AuditEvent.Action.EVENT_UPDATED,
        ).latest("id")
        self.assertNotIn("series-update-secret", json.dumps(series_update_audit.changes or {}))
        self.assertEqual(
            series_update_audit.changes["location_details"]["to"]["restricted_arrival_instructions"],
            {"updated": True},
        )

    def test_category_only_event_patch_accepts_crm_empty_coordinates(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/events/",
            {
                "name": "Category location regression",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Community room", "town": "Milton Keynes", "country_code": "GB"},
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        category = EventCategory.objects.create(name="Category regression", slug="category-regression")

        # This is the complete event-write request shape emitted when the CRM
        # changes only classification but submits its location editor state.
        response = manager.patch(
            f"/api/v1/events/{created.data['id']}/",
            {
                "location_name": "",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Community room",
                    "town": "Milton Keynes",
                    "country_code": "GB",
                    "latitude": "",
                    "longitude": "",
                },
                "venue": None,
                "venue_space": None,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["category"], category.pk)
        self.assertIsNone(response.data["location_details"]["latitude"])
        self.assertIsNone(response.data["location_details"]["longitude"])

    def test_location_source_transition_does_not_reuse_old_structured_details(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/events/",
            {
                "name": "Location transition regression",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Temporary room", "town": "Milton Keynes", "country_code": "GB"},
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)

        transitioned = manager.patch(
            f"/api/v1/events/{created.data['id']}/",
            {
                "format": "IN_PERSON",
                "location_source": LocationSource.REUSABLE_VENUE,
                "venue": self.venue.pk,
                "venue_space": self.space.pk,
            },
            format="json",
        )
        self.assertEqual(transitioned.status_code, 200, transitioned.data)
        self.assertEqual(transitioned.data["location_source"], LocationSource.REUSABLE_VENUE)
        self.assertEqual(transitioned.data["venue"], self.venue.pk)
        self.assertEqual(transitioned.data["venue_space"], self.space.pk)

    def test_category_only_series_patch_accepts_crm_empty_coordinates(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/event-series/",
            {
                "title": "Category series location regression",
                "first_start_at": (timezone.now() + timedelta(days=3)).isoformat(),
                "timezone": "Europe/London",
                "recurrence_rule": json.dumps({"frequency": "WEEKLY", "interval": 1}),
                "generation_mode": "ROLLING",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Training room", "town": "Milton Keynes", "country_code": "GB"},
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        category = EventCategory.objects.create(name="Series category regression", slug="series-category-regression")

        response = manager.patch(
            f"/api/v1/event-series/{created.data['id']}/",
            {
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Training room",
                    "town": "Milton Keynes",
                    "country_code": "GB",
                    "latitude": "",
                    "longitude": "",
                },
                "venue": None,
                "venue_space": None,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["category"], category.pk)
        self.assertIsNone(response.data["location_details"]["latitude"])
        self.assertIsNone(response.data["location_details"]["longitude"])

        online_response = manager.patch(
            f"/api/v1/event-series/{created.data['id']}/",
            {
                "format": "ONLINE",
                "location_source": LocationSource.ONLINE,
                "location_details": {},
                "venue": None,
                "venue_space": None,
                "online_platform": "Teams",
                "online_join_url": "https://meet.example.invalid/category-series-online",
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(online_response.status_code, 200, online_response.data)
        self.assertEqual(online_response.data["category"], category.pk)
        self.assertEqual(online_response.data["location_source"], LocationSource.ONLINE)
        self.assertEqual(online_response.data["location_details"], {})

    def test_category_only_patch_rejects_invalid_coordinates_atomically_for_event_and_series(self):
        manager = self._client(self.manager)
        category = EventCategory.objects.create(name="Invalid coordinate regression", slug="invalid-coordinate-regression")
        event = manager.post(
            "/api/v1/events/",
            {
                "name": "Invalid coordinate event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Room", "town": "Milton Keynes", "country_code": "GB", "latitude": "1.5", "longitude": "-2.5"},
            },
            format="json",
        )
        self.assertEqual(event.status_code, 201, event.data)
        series = manager.post(
            "/api/v1/event-series/",
            {
                "title": "Invalid coordinate series",
                "first_start_at": (timezone.now() + timedelta(days=3)).isoformat(),
                "timezone": "Europe/London",
                "recurrence_rule": json.dumps({"frequency": "WEEKLY", "interval": 1}),
                "generation_mode": "ROLLING",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Series room", "town": "Milton Keynes", "country_code": "GB", "latitude": "1.5", "longitude": "-2.5"},
            },
            format="json",
        )
        self.assertEqual(series.status_code, 201, series.data)

        event_response = manager.patch(
            f"/api/v1/events/{event.data['id']}/",
            {
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Changed", "town": "Milton Keynes", "country_code": "GB", "latitude": "not-a-coordinate", "longitude": "2"},
                "venue": None,
                "venue_space": None,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(event_response.status_code, 400, event_response.data)
        self.assertIn("latitude", event_response.data)
        event_record = Event.objects.get(pk=event.data["id"])
        self.assertIsNone(event_record.category_id)
        self.assertEqual(event_record.location_details["display_name"], "Room")

        series_response = manager.patch(
            f"/api/v1/event-series/{series.data['id']}/",
            {
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Changed", "town": "Milton Keynes", "country_code": "GB", "latitude": "not-a-coordinate", "longitude": "2"},
                "venue": None,
                "venue_space": None,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(series_response.status_code, 400, series_response.data)
        self.assertIn("latitude", series_response.data)
        series_record = EventSeries.objects.get(pk=series.data["id"])
        self.assertIsNone(series_record.category_id)
        self.assertEqual(series_record.location_details["display_name"], "Series room")

    def test_category_only_event_patch_preserves_reusable_online_and_legacy_locations(self):
        manager = self._client(self.manager)
        category = EventCategory.objects.create(name="Location variants regression", slug="location-variants-regression")

        reusable = manager.post(
            "/api/v1/events/",
            {
                "name": "Reusable category event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.REUSABLE_VENUE,
                "location_details": {"display_name": "Room One"},
                "venue": self.venue.pk,
                "venue_space": self.space.pk,
            },
            format="json",
        )
        self.assertEqual(reusable.status_code, 201, reusable.data)
        reusable_update = manager.patch(
            f"/api/v1/events/{reusable.data['id']}/",
            {
                "format": "IN_PERSON",
                "location_source": LocationSource.REUSABLE_VENUE,
                "location_details": {"display_name": "Room One"},
                "venue": self.venue.pk,
                "venue_space": self.space.pk,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(reusable_update.status_code, 200, reusable_update.data)
        self.assertEqual(reusable_update.data["category"], category.pk)
        self.assertEqual(reusable_update.data["location_source"], LocationSource.REUSABLE_VENUE)

        online = manager.post(
            "/api/v1/events/",
            {
                "name": "Online category event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "ONLINE",
                "location_source": LocationSource.ONLINE,
                "online_platform": "Teams",
                "online_join_url": "https://meet.example.invalid/category-online",
            },
            format="json",
        )
        self.assertEqual(online.status_code, 201, online.data)
        online_update = manager.patch(
            f"/api/v1/events/{online.data['id']}/",
            {
                "format": "ONLINE",
                "location_source": LocationSource.ONLINE,
                "location_details": {},
                "venue": None,
                "venue_space": None,
                "online_platform": "Teams",
                "online_join_url": "https://meet.example.invalid/category-online",
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(online_update.status_code, 200, online_update.data)
        self.assertEqual(online_update.data["category"], category.pk)
        self.assertEqual(online_update.data["location_source"], LocationSource.ONLINE)
        self.assertEqual(online_update.data["location_details"], {})

        legacy = manager.post(
            "/api/v1/events/",
            {
                "name": "Legacy category event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_name": "Legacy hall",
            },
            format="json",
        )
        self.assertEqual(legacy.status_code, 201, legacy.data)
        legacy_update = manager.patch(
            f"/api/v1/events/{legacy.data['id']}/",
            {
                "location_name": "Legacy hall",
                "format": "IN_PERSON",
                "location_source": LocationSource.LEGACY_UNSTRUCTURED,
                "location_details": {},
                "venue": None,
                "venue_space": None,
                "category": category.pk,
            },
            format="json",
        )
        self.assertEqual(legacy_update.status_code, 200, legacy_update.data)
        self.assertEqual(legacy_update.data["category"], category.pk)
        self.assertEqual(legacy_update.data["location_source"], LocationSource.LEGACY_UNSTRUCTURED)

    def test_series_create_update_and_online_transition(self):
        client = self._client(self.manager)
        created = client.post(
            "/api/v1/event-series/",
            {
                "title": "Location series",
                "first_start_at": (timezone.now() + timedelta(days=3)).isoformat(),
                "timezone": "Europe/London",
                "recurrence_rule": json.dumps({"frequency": "WEEKLY", "interval": 1}),
                "generation_mode": "ROLLING",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {"display_name": "Training room", "town": "Milton Keynes", "country_code": "GB"},
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        series_id = created.data["id"]
        self.assertEqual(created.data["location_details"]["display_name"], "Training room")

        updated = client.patch(
            f"/api/v1/event-series/{series_id}/",
            {
                "format": "ONLINE",
                "location_source": LocationSource.ONLINE,
                "venue": None,
                "venue_space": None,
                "location_details": {},
                "online_platform": "Teams",
                "online_join_url": "https://meet.example.invalid/location-series",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["location_source"], LocationSource.ONLINE)
        self.assertEqual(updated.data["location_details"], {})

    def test_restricted_editor_preserves_omitted_restricted_details_for_one_off_and_reusable(self):
        manager = self._client(self.manager)
        one_off = manager.post(
            "/api/v1/events/",
            {
                "name": "Restricted one-off",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Private room",
                    "town": "Milton Keynes",
                    "restricted_arrival_instructions": "Use the private entrance",
                },
            },
            format="json",
        )
        self.assertEqual(one_off.status_code, 201, one_off.data)

        reusable = manager.post(
            "/api/v1/events/",
            {
                "name": "Restricted reusable",
                "start_at": (timezone.now() + timedelta(days=3)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.REUSABLE_VENUE,
                "venue": self.venue.pk,
                "venue_space": self.space.pk,
                "location_details": {
                    "display_name": "Room One",
                    "restricted_arrival_instructions": "Call the duty manager",
                },
            },
            format="json",
        )
        self.assertEqual(reusable.status_code, 201, reusable.data)

        restricted = self._client(self._restricted_editor())
        one_off_update = restricted.patch(
            f"/api/v1/events/{one_off.data['id']}/",
            {"location_details": {"display_name": "Updated private room", "town": "Milton Keynes"}},
            format="json",
        )
        self.assertEqual(one_off_update.status_code, 200, one_off_update.data)
        self.assertEqual(one_off_update.data["location_details"]["display_name"], "Updated private room")
        self.assertNotIn("restricted_arrival_instructions", one_off_update.data["location_details"])
        self.assertEqual(
            Event.objects.get(pk=one_off.data["id"]).location_details["restricted_arrival_instructions"],
            "Use the private entrance",
        )

        reusable_update = restricted.patch(
            f"/api/v1/events/{reusable.data['id']}/",
            {"location_details": {"display_name": "Updated Room One"}},
            format="json",
        )
        self.assertEqual(reusable_update.status_code, 200, reusable_update.data)
        self.assertEqual(reusable_update.data["location_details"]["display_name"], "Updated Room One")
        self.assertNotIn("restricted_arrival_instructions", reusable_update.data["location_details"])
        self.assertEqual(
            Event.objects.get(pk=reusable.data["id"]).location_details["restricted_arrival_instructions"],
            "Call the duty manager",
        )

    def test_restricted_manager_can_explicitly_clear_restricted_details(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/events/",
            {
                "name": "Clearable restricted event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Clearable room",
                    "town": "Milton Keynes",
                    "restricted_arrival_instructions": "Temporary instruction",
                },
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)

        cleared = manager.patch(
            f"/api/v1/events/{created.data['id']}/",
            {"location_details": {"display_name": "Clearable room", "town": "Milton Keynes", "restricted_arrival_instructions": ""}},
            format="json",
        )
        self.assertEqual(cleared.status_code, 200, cleared.data)
        self.assertEqual(cleared.data["location_details"]["restricted_arrival_instructions"], "")
        self.assertEqual(Event.objects.get(pk=created.data["id"]).location_details["restricted_arrival_instructions"], "")

    def test_restricted_editor_online_transition_clears_physical_details(self):
        manager = self._client(self.manager)
        created = manager.post(
            "/api/v1/events/",
            {
                "name": "Online transition event",
                "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
                "timezone": "Europe/London",
                "format": "IN_PERSON",
                "location_source": LocationSource.ONE_OFF_STRUCTURED,
                "location_details": {
                    "display_name": "Physical room",
                    "town": "Milton Keynes",
                    "restricted_arrival_instructions": "Do not publish entrance",
                },
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)

        restricted = self._client(self._restricted_editor())
        online = restricted.patch(
            f"/api/v1/events/{created.data['id']}/",
            {
                "format": "ONLINE",
                "location_source": LocationSource.ONLINE,
                "online_platform": "Teams",
                "online_join_url": "https://meet.example.invalid/online-transition",
            },
            format="json",
        )
        self.assertEqual(online.status_code, 200, online.data)
        self.assertEqual(online.data["location_source"], LocationSource.ONLINE)
        self.assertEqual(online.data["location_details"], {})
        event = Event.objects.get(pk=created.data["id"])
        self.assertEqual(event.location_details, {})
        self.assertIsNone(event.venue_id)

    def test_invalid_location_fields_and_client_snapshot_are_rejected_as_bad_requests(self):
        client = self._client(self.manager)
        base = {
            "name": "Invalid location event",
            "start_at": (timezone.now() + timedelta(days=2)).isoformat(),
            "timezone": "Europe/London",
            "format": "IN_PERSON",
            "location_source": LocationSource.ONE_OFF_STRUCTURED,
        }
        unknown_detail = client.post(
            "/api/v1/events/",
            {**base, "location_details": {"not_an_editor_field": "secret"}},
            format="json",
        )
        self.assertEqual(unknown_detail.status_code, 400, unknown_detail.data)
        self.assertIn("not_an_editor_field", unknown_detail.data)

        non_object_detail = client.post(
            "/api/v1/events/",
            {**base, "location_details": ["not", "an", "object"]},
            format="json",
        )
        self.assertEqual(non_object_detail.status_code, 400, non_object_detail.data)
        self.assertIn("location_details", non_object_detail.data)

        forged_snapshot = client.post(
            "/api/v1/events/",
            {**base, "location_details": {"town": "Milton Keynes"}, "venue_snapshot": {"name": "forged"}},
            format="json",
        )
        self.assertEqual(forged_snapshot.status_code, 400, forged_snapshot.data)
        self.assertIn("venue_snapshot", forged_snapshot.data)

    def test_historical_snapshot_is_preserved_and_projected(self):
        event = Event.objects.create(
            name="Historical snapshot event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            venue=self.venue,
            location_source=LocationSource.REUSABLE_VENUE,
            location_details={"display_name": "Historical room", "restricted_arrival_instructions": "Private route"},
            venue_snapshot={
                "schema_version": 1,
                "display_name": "Historical room",
                "town": "Milton Keynes",
                "restricted_arrival_instructions": "Private route",
                "future_secret": "omit",
            },
        )
        manager = self._client(self.manager)
        response = manager.patch(f"/api/v1/events/{event.pk}/", {"short_description": "Unrelated edit"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["venue_snapshot"]["display_name"], "Historical room")
        self.assertNotIn("future_secret", response.data["venue_snapshot"])
        self.assertEqual(response.data["location_details"]["restricted_arrival_instructions"], "Private route")
        stored = Event.objects.get(pk=event.pk)
        self.assertEqual(stored.venue_snapshot["future_secret"], "omit")

        viewer = self._client(self.viewer)
        projected = viewer.get(f"/api/v1/events/{event.pk}/")
        self.assertEqual(projected.status_code, 200, projected.data)
        self.assertNotIn("restricted_arrival_instructions", projected.data["location_details"])
        self.assertNotIn("restricted_arrival_instructions", projected.data["venue_snapshot"])


class EventsDomainTests(TestCase):
    def setUp(self):
        self.starts_at = timezone.now()
        self.event = Event.objects.create(name="MK Professionals Meet Up", start_at=self.starts_at, timezone="Africa/Blantyre")
        self.person_one = Person.objects.create(first_name="Amina", last_name="Zulu")
        self.person_two = Person.objects.create(first_name="Brian", last_name="Kali")

    def test_event_exists_without_provider_reference(self):
        self.assertEqual(self.event.name, "MK Professionals Meet Up")
        self.assertFalse(self.event.external_references.exists())

    def test_people_and_events_have_many_to_many_participation_through_model(self):
        second_event = Event.objects.create(name="Leadership Forum", start_at=self.starts_at + timedelta(days=1), timezone="Africa/Blantyre")
        EventParticipation.objects.create(event=self.event, person=self.person_one)
        EventParticipation.objects.create(event=self.event, person=self.person_two)
        EventParticipation.objects.create(event=second_event, person=self.person_one)
        self.assertEqual(self.event.participations.count(), 2)
        self.assertEqual(self.person_one.event_participations.count(), 2)

    def test_participation_never_changes_membership_lifecycle(self):
        active_person = Person.objects.create(first_name="Active", last_name="Member")
        active = Membership.objects.create(person=active_person, status=Membership.Status.ACTIVE, joined_at="2025-01-01", membership_source=Membership.Source.STAFF)
        former_person = Person.objects.create(first_name="Former", last_name="Member")
        former = Membership.objects.create(person=former_person, status=Membership.Status.FORMER, joined_at="2024-01-01", ended_at="2025-01-01", membership_source=Membership.Source.STAFF)
        contact = Person.objects.create(first_name="Contact", last_name="Only")
        for person in (active_person, former_person, contact):
            EventParticipation.objects.create(event=self.event, person=person)
        active.refresh_from_db(); former.refresh_from_db()
        self.assertEqual(active.status, Membership.Status.ACTIVE)
        self.assertEqual(former.status, Membership.Status.FORMER)
        self.assertFalse(Membership.objects.filter(person=contact).exists())

    def test_participation_is_idempotent_per_event_and_person_and_can_reference_archived_people(self):
        archived = Person.objects.create(first_name="Archived", last_name="Person", archived_at=timezone.now())
        participation, created = get_or_create_event_participation(event=self.event, person=archived)
        repeated, repeated_created = get_or_create_event_participation(event=self.event, person=archived)
        self.assertTrue(created); self.assertFalse(repeated_created); self.assertEqual(participation.id, repeated.id)
        with transaction.atomic():
            with self.assertRaises(IntegrityError): EventParticipation.objects.create(event=self.event, person=archived)

    def test_provider_references_are_scoped_by_provider_and_type(self):
        participation = EventParticipation.objects.create(event=self.event, person=self.person_one)
        event_reference = ExternalEventReference.objects.create(provider="EVENTBRITE", reference_type="EVENT", external_id="1085298078769", event=self.event)
        registration_reference = ExternalEventReference.objects.create(provider="EVENTBRITE", reference_type="PARTICIPATION", external_id="1085298078769", event=self.event, participation=participation)
        community_reference = ExternalEventReference.objects.create(provider="COMMUNITY", reference_type="EVENT", external_id="1085298078769", event=self.event)
        self.assertNotEqual(event_reference.id, registration_reference.id); self.assertNotEqual(event_reference.id, community_reference.id)
        with transaction.atomic():
            with self.assertRaises(IntegrityError): ExternalEventReference.objects.create(provider="EVENTBRITE", reference_type="EVENT", external_id="1085298078769", event=self.event)

    def test_repeated_provider_lookup_and_participation_provenance_reuse_authoritative_records(self):
        defaults = {"name": "Imported event", "start_at": self.starts_at, "timezone": "Africa/Blantyre"}
        event, created = get_or_create_event_from_reference(provider="EVENTBRITE", external_event_id="1085298078769", event_defaults=defaults)
        repeated_event, repeated_created = get_or_create_event_from_reference(provider="EVENTBRITE", external_event_id="1085298078769", event_defaults=defaults)
        participation, participation_created = get_or_create_event_participation(event=event, person=self.person_one)
        reference, reference_created = attach_participation_reference(provider="EVENTBRITE", external_participation_id="registration-1", event=event, participation=participation)
        repeated_reference, repeated_reference_created = attach_participation_reference(provider="EVENTBRITE", external_participation_id="registration-1", event=event, participation=participation)
        self.assertTrue(created); self.assertFalse(repeated_created); self.assertEqual(event.id, repeated_event.id)
        self.assertTrue(participation_created); self.assertTrue(reference_created); self.assertFalse(repeated_reference_created); self.assertEqual(reference.id, repeated_reference.id)


class EventFoundationTests(SimpleTestCase):
    def test_rich_text_sanitizer_removes_script_and_unsafe_links(self):
        value = sanitize_description_html('<script>alert(1)</script><p onclick="bad()">Hello</p><a href="javascript:alert(1)">bad</a>')
        self.assertNotIn('<script', value); self.assertNotIn('onclick', value); self.assertNotIn('javascript:', value); self.assertIn('<p>', value)


class EventOperationsTests(TestCase):
    def test_event_range_validation_is_field_associated_and_hides_constraint_name(self):
        start = timezone.now() + timedelta(days=2)
        event = Event.objects.create(name="Range event", start_at=start, timezone="Europe/London")
        serializer = EventSerializer(instance=event, data={"end_at": start}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertEqual(serializer.errors["end_at"][0], "The end date and time must be later than the start date and time.")
        self.assertNotIn("event_end_after_start", str(serializer.errors))

    def test_valid_multiday_event_range_remains_accepted(self):
        start = timezone.now() + timedelta(days=2)
        serializer = EventSerializer(data={"name": "Multiday event", "start_at": start, "end_at": start + timedelta(days=2), "timezone": "Europe/London"})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_postponement_requires_reason_and_cancels_pending_publish_without_changing_publication_state(self):
        event = Event.objects.create(name="Postponed event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", publication_status=Event.PublicationStatus.SCHEDULED)
        publish = EventPublicationSchedule.objects.create(event=event, action="PUBLISH", execute_at=timezone.now() + timedelta(hours=1), idempotency_key="postpone-publish")
        unpublish = EventPublicationSchedule.objects.create(event=event, action="UNPUBLISH", execute_at=timezone.now() + timedelta(hours=2), idempotency_key="postpone-unpublish")
        with self.assertRaises(ValidationError):
            transition_event(event=event, actor=None, transition="postpone")
        transition_event(event=event, actor=None, transition="postpone", reason="Speaker availability changed")
        event.refresh_from_db(); publish.refresh_from_db(); unpublish.refresh_from_db()
        self.assertEqual(event.status, Event.Status.POSTPONED)
        self.assertEqual(event.publication_status, Event.PublicationStatus.SCHEDULED)
        self.assertEqual(publish.status, EventPublicationSchedule.Status.CANCELLED)
        self.assertEqual(unpublish.status, EventPublicationSchedule.Status.PENDING)
        audit = AuditEvent.objects.filter(entity_type="Event", entity_id=str(event.pk), action=AuditEvent.Action.EVENT_POSTPONED).latest("id")
        self.assertEqual(audit.metadata["reason"], "Speaker availability changed")

    def test_reschedule_requires_postponed_event_and_returns_it_to_scheduled(self):
        event = Event.objects.create(name="Reschedulable event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", status=Event.Status.POSTPONED)
        replacement = timezone.now() + timedelta(days=10)
        reschedule_event(event=event, actor=None, start_at=replacement, end_at=replacement + timedelta(hours=2), timezone_name="Europe/London", reason="Replacement date confirmed")
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.SCHEDULED)
        self.assertEqual(event.start_at, replacement)
        self.assertEqual(AuditEvent.objects.filter(entity_type="Event", entity_id=str(event.pk), metadata__operation="RESCHEDULED").count(), 1)

    def test_publication_schedule_rejects_past_execution_time(self):
        event = Event.objects.create(
            name="Past publication request",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            location_source=LocationSource.ONLINE,
            online_join_url="https://example.invalid/events/past-publication",
        )
        with self.assertRaises(ValidationError) as raised:
            schedule_publication(
                event=event,
                actor=None,
                action=EventPublicationSchedule.Action.PUBLISH,
                execute_at=timezone.now() - timedelta(minutes=1),
                idempotency_key="past-publication-request",
            )
        self.assertIn("execute_at", raised.exception.message_dict)
        self.assertFalse(EventPublicationSchedule.objects.filter(idempotency_key="past-publication-request").exists())

    def test_postponed_event_cannot_change_schedule_through_ordinary_update(self):
        event = Event.objects.create(name="Protected schedule", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", status=Event.Status.POSTPONED)
        with self.assertRaises(ValidationError):
            update_event(event=event, actor=None, start_at=timezone.now() + timedelta(days=3))

    def test_cancelling_publish_schedule_updates_event_and_audits_atomically(self):
        event = Event.objects.create(
            name="Scheduled publication",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.SCHEDULED,
        )
        schedule = EventPublicationSchedule.objects.create(
            event=event,
            action=EventPublicationSchedule.Action.PUBLISH,
            execute_at=timezone.now() + timedelta(hours=1),
            idempotency_key="cancel-publication-schedule",
        )

        cancel_publication_schedule(schedule=schedule, actor=None)

        event.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(schedule.status, EventPublicationSchedule.Status.CANCELLED)
        self.assertEqual(event.publication_status, Event.PublicationStatus.UNPUBLISHED)
        self.assertTrue(AuditEvent.objects.filter(
            entity_type="EventPublicationSchedule",
            entity_id=schedule.pk,
            action=AuditEvent.Action.EVENT_PUBLICATION_CANCELLED,
        ).exists())

    def test_publication_worker_skips_cancelled_schedule(self):
        event = Event.objects.create(
            name="Cancelled publication",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
        )
        schedule = EventPublicationSchedule.objects.create(
            event=event,
            action=EventPublicationSchedule.Action.PUBLISH,
            execute_at=timezone.now() - timedelta(minutes=1),
            status=EventPublicationSchedule.Status.CANCELLED,
            idempotency_key="already-cancelled-publication",
        )

        processed = process_due_publication_schedules(now=timezone.now())

        event.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(processed, [])
        self.assertEqual(schedule.status, EventPublicationSchedule.Status.CANCELLED)
        self.assertEqual(event.publication_status, Event.PublicationStatus.UNPUBLISHED)

    def test_publication_worker_completes_due_schedule_once(self):
        event = Event.objects.create(
            name="Due online publication",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            location_source=LocationSource.ONLINE,
            online_join_url="https://example.invalid/events/due-publication",
        )
        schedule = EventPublicationSchedule.objects.create(
            event=event,
            action=EventPublicationSchedule.Action.PUBLISH,
            execute_at=timezone.now() - timedelta(minutes=1),
            idempotency_key="due-online-publication",
        )

        first = process_due_publication_schedules(now=timezone.now())
        second = process_due_publication_schedules(now=timezone.now())

        event.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(schedule.status, EventPublicationSchedule.Status.COMPLETED)
        self.assertEqual(schedule.attempts, 1)
        self.assertEqual(event.publication_status, Event.PublicationStatus.PUBLISHED)
        self.assertEqual(AuditEvent.objects.filter(
            entity_type="Event",
            entity_id=str(event.pk),
            action=AuditEvent.Action.EVENT_PUBLISHED,
        ).count(), 1)

    def test_publication_worker_keeps_invalid_due_schedule_failed_without_publishing(self):
        event = Event.objects.create(
            name="Invalid physical publication",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            location_source=LocationSource.ONE_OFF_STRUCTURED,
            location_details={},
        )
        schedule = EventPublicationSchedule.objects.create(
            event=event,
            action=EventPublicationSchedule.Action.PUBLISH,
            execute_at=timezone.now() - timedelta(minutes=1),
            idempotency_key="invalid-physical-publication",
        )

        process_due_publication_schedules(now=timezone.now())

        event.refresh_from_db()
        schedule.refresh_from_db()
        self.assertEqual(event.publication_status, Event.PublicationStatus.UNPUBLISHED)
        self.assertEqual(schedule.status, EventPublicationSchedule.Status.FAILED)
        self.assertEqual(schedule.last_error_code, "LOCATION_VALIDATION_FAILED")
        self.assertEqual(schedule.attempts, 1)

    def test_annual_series_generation_is_idempotent(self):
        first = timezone.now().replace(month=1, day=15, hour=10, minute=0, second=0, microsecond=0)
        series = EventSeries.objects.create(title="Annual Forum", timezone="Europe/London", first_start_at=first, default_duration_minutes=90, recurrence_rule=json.dumps({"frequency": "ANNUALLY", "interval": 1}), generation_until=first + timedelta(days=800))
        first_batch = generate_series_occurrences(series=series, limit=10)
        second_batch = generate_series_occurrences(series=series, limit=10)
        self.assertEqual(len(first_batch), 3)
        self.assertEqual(second_batch, [])
        self.assertEqual(Event.objects.filter(series=series).count(), 3)

    def test_never_published_event_deletion_keeps_durable_evidence(self):
        event = Event.objects.create(name="Draft", start_at=timezone.now(), timezone="Europe/London")
        evidence = delete_event(event=event, actor=None, confirmation_text="DELETE EVENT")
        self.assertFalse(Event.objects.filter(pk=event.pk).exists())
        self.assertTrue(EventDeletionEvidence.objects.filter(pk=evidence.pk, event_public_id=event.public_id).exists())

    def test_sponsorship_arrangements_make_event_deletion_ineligible(self):
        event = Event.objects.create(name="Protected draft", start_at=timezone.now(), timezone="Europe/London")
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Protected sponsor")
        SponsorshipArrangement.objects.create(
            sponsor=sponsor,
            scope=ArrangementScope.EVENT,
            event=event,
            contribution_type=ContributionType.NON_FINANCIAL,
            start_date=timezone.now().date(),
        )

        eligibility = event_deletion_eligibility(event)
        self.assertFalse(eligibility["eligible"])
        with self.assertRaises(ValidationError):
            delete_event(event=event, actor=None, confirmation_text="DELETE EVENT")

    def test_external_media_requires_structured_provider_reference(self):
        event = Event.objects.create(name="Media Event", start_at=timezone.now(), timezone="Europe/London")
        EventMedia.objects.create(event=event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.VIDEO, source_type=EventMedia.SourceType.EXTERNAL, external_provider="YOUTUBE", external_video_id="first")
        EventMedia.objects.create(event=event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.VIDEO, source_type=EventMedia.SourceType.EXTERNAL, external_provider="YOUTUBE", external_video_id="second")
        media = create_media(actor=None, event=event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.VIDEO, provider="YOUTUBE", video_id="abc123")
        self.assertEqual(media.external_provider, "YOUTUBE")
        self.assertEqual(media.display_order, 1)

    def test_superuser_override_is_audited_without_crm_role(self):
        user = get_user_model().objects.create_user(
            email="events-superuser@example.com",
            password="testpass123",
            person_first_name="Events",
            person_last_name="Superuser",
            is_staff=True,
            is_superuser=True,
        )
        venue = Venue.objects.create(
            name="Completed event venue",
            address_line_1="1 Events Way",
            town="Milton Keynes",
            postcode="MK1 1AA",
            country_code="GB",
        )
        event = Event.objects.create(
            name="Completed event",
            start_at=timezone.now(),
            timezone="Europe/London",
            status=Event.Status.COMPLETED,
            venue=venue,
            venue_snapshot=venue.snapshot(),
        )

        transition_event(
            event=event,
            actor=user,
            transition="publish",
            reason="Approved historical correction",
            administrative_override=True,
        )

        event.refresh_from_db()
        audit = AuditEvent.objects.filter(entity_type="Event", entity_id=str(event.pk), action=AuditEvent.Action.EVENT_PUBLISHED).latest("id")
        self.assertEqual(event.publication_status, Event.PublicationStatus.PUBLISHED)
        self.assertTrue(audit.changes["administrative_override"])
        self.assertEqual(audit.changes["override_reason"], "Approved historical correction")

    def test_ordinary_staff_cannot_use_superuser_override(self):
        user = get_user_model().objects.create_user(
            email="events-staff@example.com",
            password="testpass123",
            person_first_name="Events",
            person_last_name="Staff",
            is_staff=True,
        )
        event = Event.objects.create(name="Completed event", start_at=timezone.now(), timezone="Europe/London", status=Event.Status.COMPLETED)

        with self.assertRaises(PermissionDenied):
            transition_event(event=event, actor=user, transition="publish", reason="Not permitted", administrative_override=True)


@override_settings(ROOT_URLCONF="config.urls")
class EventAuthorizationEndpointTests(TestCase):
    def setUp(self):
        self.password = "events-test-pass"
        self.admin = self._staff("events-admin@example.com")
        self.admin.is_staff = True
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_staff", "is_superuser"])
        self.manager = self._staff("events-manager@example.com")
        self.viewer = self._staff("events-viewer@example.com")
        StaffRoleAssignment.objects.assign_role(user=self.admin, role=StaffRole.CRM_ADMIN, assigned_by=self.admin)
        StaffRoleAssignment.objects.assign_role(user=self.manager, role=StaffRole.CRM_MANAGER, assigned_by=self.admin)
        StaffRoleAssignment.objects.assign_role(user=self.viewer, role=StaffRole.CRM_VIEWER, assigned_by=self.admin)
        self.event = Event.objects.create(name="Authorized event", start_at=timezone.now(), timezone="Europe/London")

    def _staff(self, email):
        return get_user_model().objects.create_user(
            email=email,
            password=self.password,
            person_first_name="Events",
            person_last_name="Tester",
            person_record_type=Person.RecordType.STAFF,
        )

    def _client(self, user):
        client = APIClient()
        response = client.post("/api/v1/auth/login/", {"email": user.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 200)
        return client

    def test_event_activity_includes_owned_media_and_filters_unapproved_audit_fields(self):
        own = create_media(actor=self.manager, event=self.event, purpose="GALLERY", media_kind="VIDEO", provider="YOUTUBE", video_id="evtvideo1", title="Town hall")
        other_event = Event.objects.create(name="Private other event", start_at=timezone.now(), timezone="Europe/London")
        other = create_media(actor=self.manager, event=other_event, purpose="GALLERY", media_kind="VIDEO", provider="VIMEO", video_id="othervid1", title="Other recording")
        AuditEvent.objects.create(
            actor_user=self.manager, action=AuditEvent.Action.EVENT_UPDATED, entity_type="Event",
            entity_id=str(self.event.pk), changes={
                "name": {"from": "Old", "to": "Authorized name"},
                "online_join_url": {"from": "https://private.example/old?token=hidden", "to": "https://private.example/new?token=hidden"},
                "description_html": {"from": "private description", "to": "sensitive description"},
            },
        )
        response = self._client(self.manager).get(f"/api/v1/events/{self.event.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        media_rows = [row for row in response.data if row["entity_type"] == "EventMedia"]
        self.assertEqual([row["media"]["title"] for row in media_rows], ["Town hall"])
        self.assertNotIn("Other recording", str(response.data))
        parent_row = next(row for row in response.data if row["entity_type"] == "Event")
        self.assertEqual(parent_row["changes"], {"name": {"from": "Old", "to": "Authorized name"}})
        self.assertNotIn("metadata", parent_row)
        self.assertNotIn("storage_object_key", media_rows[0]["media"])
        self.assertEqual(self._client(self.viewer).get(f"/api/v1/events/{self.event.pk}/activity/").status_code, 200)
        no_role = self._staff("event-history-no-role@example.com")
        with self.assertLogs("events.views", level="WARNING") as denied:
            denied_response = self._client(no_role).get(f"/api/v1/events/{self.event.pk}/activity/")
        self.assertEqual(denied_response.status_code, 403)
        self.assertIn("owner_type=event", denied.output[0])
        self.assertIn(f"owner_id={self.event.pk}", denied.output[0])

    def test_event_activity_projects_participation_and_ticket_operations_without_metadata_leakage(self):
        person = Person.objects.create(first_name="Activity", last_name="Participant", record_type=Person.RecordType.COMMUNITY)
        participation = EventParticipation.objects.create(
            event=self.event,
            person=person,
            registration_lifecycle=EventParticipation.RegistrationLifecycle.CANCELLED,
            status=EventParticipation.Status.CANCELLED,
            registered_at=timezone.now(),
        )
        AuditEvent.objects.create(
            actor_user=self.admin,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={
                "operation_type": "PARTICIPATION_LIFECYCLE_OVERRIDE",
                "previous_lifecycle": "PENDING_RECONFIRMATION",
                "new_lifecycle": "CANCELLED",
                "previous_registration_status": "REGISTERED",
                "new_registration_status": "CANCELLED",
                "overridden_restriction": "CANCELLATION_DEADLINE",
                "effective_cancellation_deadline": "2026-12-12T12:00:00+00:00",
                "capacity_reservations_released": 1,
                "justification": "Approved operational correction",
                "credential_digest": "must-not-leak",
            },
        )
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_TICKET_INVALIDATED,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={"reason": "registration_cancelled", "ticket_public_id": "ticket-reference"},
        )
        response = self._client(self.admin).get(f"/api/v1/events/{self.event.pk}/activity/?category=ADMINISTRATIVE_OVERRIDES&page_size=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        self.assertEqual(row["participant"], {"id": person.pk, "name": str(person)})
        self.assertEqual(row["previous_values"]["previous_lifecycle"], "PENDING_RECONFIRMATION")
        self.assertEqual(row["resulting_values"]["new_lifecycle"], "CANCELLED")
        self.assertEqual(row["capacity_reservations_released"], 1)
        self.assertEqual(row["effective_cancellation_deadline"], "2026-12-12T12:00:00+00:00")
        self.assertEqual(row["override_justification"], "Approved operational correction")
        self.assertNotIn("credential_digest", str(response.data))
        ticket_response = self._client(self.admin).get(f"/api/v1/events/{self.event.pk}/activity/?category=TICKET_OPERATIONS&page_size=25")
        self.assertEqual(ticket_response.status_code, 200)
        self.assertEqual(ticket_response.data["results"][0]["reason"], "registration_cancelled")
        self.assertEqual(ticket_response.data["results"][0]["ticket_public_id"], "ticket-reference")
        search_response = self._client(self.admin).get(f"/api/v1/events/{self.event.pk}/activity/?page=1&page_size=25&q=Activity")
        self.assertEqual(search_response.status_code, 200)

    def test_event_activity_keeps_legacy_list_shape_and_redacts_override_justification_without_override_capability(self):
        person = Person.objects.create(first_name="Read", last_name="Only", record_type=Person.RecordType.COMMUNITY)
        participation = EventParticipation.objects.create(event=self.event, person=person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={"justification": "private reason", "overridden_restriction": "CANCELLATION_DEADLINE"},
        )
        response = self._client(self.viewer).get(f"/api/v1/events/{self.event.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        row = next(row for row in response.data if row["action"] == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE)
        self.assertIsNone(row["override_justification"])

    def test_event_activity_projects_legacy_override_reason_for_authorized_staff(self):
        person = Person.objects.create(first_name="Legacy", last_name="Reason", record_type=Person.RecordType.COMMUNITY)
        participation = EventParticipation.objects.create(event=self.event, person=person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={"reason": "Legacy approved correction", "target_lifecycle": "CANCELLED"},
        )

        response = self._client(self.admin).get(
            f"/api/v1/events/{self.event.pk}/activity/?category=ADMINISTRATIVE_OVERRIDES"
        )

        row = next(row for row in response.data["results"] if row["action"] == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE)
        self.assertEqual(row["override_justification"], "Legacy approved correction")

    def test_event_activity_override_justification_uses_newest_non_blank_metadata_key(self):
        person = Person.objects.create(first_name="Precedence", last_name="Check", record_type=Person.RecordType.COMMUNITY)
        participation = EventParticipation.objects.create(event=self.event, person=person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={
                "justification": "  ",
                "override_justification": "Preferred compatibility value",
                "reason": "Legacy fallback value",
            },
        )
        second_person = Person.objects.create(first_name="Fallback", last_name="Check", record_type=Person.RecordType.COMMUNITY)
        second_participation = EventParticipation.objects.create(event=self.event, person=second_person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(second_participation.pk),
            metadata={"justification": "Current value", "override_justification": "Compatibility value", "reason": "Legacy value"},
        )
        third_person = Person.objects.create(first_name="Blank", last_name="Check", record_type=Person.RecordType.COMMUNITY)
        third_participation = EventParticipation.objects.create(event=self.event, person=third_person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(third_participation.pk),
            metadata={"justification": " ", "override_justification": "", "reason": None},
        )

        response = self._client(self.admin).get(
            f"/api/v1/events/{self.event.pk}/activity/?category=ADMINISTRATIVE_OVERRIDES"
        )
        rows = {
            row["participant"]["id"]: row["override_justification"]
            for row in response.data["results"]
            if row["action"] == AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE
        }
        self.assertEqual(rows[person.pk], "Preferred compatibility value")
        self.assertEqual(rows[second_person.pk], "Current value")
        self.assertIsNone(rows[third_person.pk])

    def test_event_activity_uses_operation_specific_configuration_override_titles(self):
        config = EventRegistrationConfig.objects.create(event=self.event, registration_method="NATIVE")
        for restriction in ("REGISTRATION_OPEN_AT", "REGISTRATION_CLOSE_AT", "IS_PAUSED", "CANCELLATION_DEADLINE"):
            AuditEvent.objects.create(
                actor_user=self.manager,
                action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
                entity_type="EventRegistrationConfig",
                entity_id=str(config.pk),
                metadata={"overridden_restrictions": [restriction]},
            )

        response = self._client(self.admin).get(
            f"/api/v1/events/{self.event.pk}/activity/?category=ADMINISTRATIVE_OVERRIDES"
        )
        titles = {row["operation_title"] for row in response.data["results"]}
        self.assertEqual(
            titles,
            {
                "Registration opening date overridden",
                "Registration closing date overridden",
                "Registration pause overridden",
                "Cancellation deadline overridden",
            },
        )

    def test_event_activity_redacts_legacy_override_reason_for_restricted_staff_and_search(self):
        person = Person.objects.create(first_name="Restricted", last_name="Reason", record_type=Person.RecordType.COMMUNITY)
        participation = EventParticipation.objects.create(event=self.event, person=person)
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_REGISTRATION_OVERRIDE,
            entity_type="EventParticipation",
            entity_id=str(participation.pk),
            metadata={"reason": "Confidential legacy correction"},
        )
        restricted_staff = self._staff("events-restricted-admin@example.com")
        StaffRoleAssignment.objects.assign_role(user=restricted_staff, role=StaffRole.CRM_ADMIN, assigned_by=self.admin)
        StaffCapabilityRestriction.objects.create(
            user=restricted_staff,
            capability=CapabilityDefinition.objects.get(code=CapabilityDefinition.EVENTS_PARTICIPATION_OVERRIDE),
            restricted_by=self.manager,
        )

        response = self._client(restricted_staff).get(
            f"/api/v1/events/{self.event.pk}/activity/?category=ADMINISTRATIVE_OVERRIDES&q=Restricted"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["results"])
        self.assertTrue(all(row["override_justification"] is None for row in response.data["results"]))
        self.assertNotIn("Confidential legacy correction", str(response.data))

    def test_event_activity_does_not_project_reason_for_unrelated_operations(self):
        AuditEvent.objects.create(
            actor_user=self.manager,
            action=AuditEvent.Action.EVENT_UPDATED,
            entity_type="Event",
            entity_id=str(self.event.pk),
            metadata={"reason": "Event update reason"},
        )

        response = self._client(self.admin).get(f"/api/v1/events/{self.event.pk}/activity/")
        row = next(row for row in response.data if row["action"] == AuditEvent.Action.EVENT_UPDATED)
        self.assertIsNone(row["override_justification"])

    def test_precreation_recurrence_preview_returns_occurrences_without_persisting_series(self):
        client = self._client(self.manager)
        before = EventSeries.objects.count()
        first = (timezone.now() + timedelta(days=1)).replace(microsecond=0)
        response = client.post("/api/v1/event-series/recurrence-preview/", {
            "timezone": "Europe/London",
            "first_start_at": first.isoformat(),
            "default_duration_minutes": 90,
            "frequency": "WEEKLY",
            "interval": 1,
            "generation_mode": "FINITE",
            "generation_until": (first + timedelta(days=21)).isoformat(),
            "rolling_horizon_days": 180,
        }, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total_count"], 4)
        self.assertEqual(response.data["returned_count"], 4)
        self.assertFalse(response.data["truncated"])
        self.assertTrue(response.data["generated_events_unpublished"])
        self.assertEqual(len(response.data["occurrences"]), 4)
        self.assertEqual(response.data["occurrences"][0]["start_at"], first.astimezone(ZoneInfo("Europe/London")).isoformat())
        self.assertEqual(response.data["occurrences"][0]["end_at"], (first + timedelta(minutes=90)).astimezone(ZoneInfo("Europe/London")).isoformat())
        self.assertEqual(response.data["occurrences"][-1]["start_at"], (first + timedelta(days=21)).astimezone(ZoneInfo("Europe/London")).isoformat())
        self.assertEqual(EventSeries.objects.count(), before)

    def test_precreation_recurrence_preview_rejects_invalid_boundary(self):
        client = self._client(self.manager)
        first = (timezone.now() + timedelta(days=1)).replace(microsecond=0)
        response = client.post("/api/v1/event-series/recurrence-preview/", {
            "timezone": "Europe/London", "first_start_at": first.isoformat(),
            "default_duration_minutes": 60, "frequency": "WEEKLY", "interval": 1,
            "generation_mode": "FINITE", "generation_until": (first - timedelta(days=1)).isoformat(),
            "rolling_horizon_days": 180,
        }, format="json")
        self.assertEqual(response.status_code, 400)

    def test_event_series_creation_returns_persisted_series_without_partially_generating_events(self):
        client = self._client(self.manager)
        first = (timezone.now() + timedelta(days=2)).replace(microsecond=0)
        until = first + timedelta(days=21)
        response = client.post("/api/v1/event-series/", {
            "title": "Created after preview",
            "short_description": "A previewed series",
            "description_html": "",
            "category": None,
            "tags": [],
            "venue": None,
            "venue_space": None,
            "format": "IN_PERSON",
            "location_source": None,
            "visibility": "PUBLIC",
            "timezone": "Europe/London",
            "first_start_at": first.isoformat(),
            "default_duration_minutes": 60,
            "recurrence_rule": json.dumps({"frequency": "WEEKLY", "interval": 1}),
            "generation_mode": "FINITE",
            "generation_until": until.isoformat(),
            "rolling_horizon_days": 180,
        }, format="json")
        self.assertEqual(response.status_code, 201)
        series = EventSeries.objects.get(pk=response.data["id"])
        self.assertEqual(series.title, "Created after preview")
        self.assertFalse(Event.objects.filter(series=series).exists())

    def test_series_activity_is_additive_scoped_and_does_not_include_occurrence_media(self):
        now = timezone.now()
        series = EventSeries.objects.create(
            title="Activity series", timezone="Europe/London", first_start_at=now,
            recurrence_rule=json.dumps({"frequency": "WEEKLY", "interval": 1}),
            generation_until=now + timedelta(days=30),
        )
        series_media = create_media(actor=self.manager, series=series, purpose="RESOURCE", media_kind="VIDEO", provider="VIMEO", video_id="seriesvid1", title="Series video")
        occurrence = Event.objects.create(name="Generated occurrence", series=series, series_occurrence_key=now.isoformat(), start_at=now, timezone="Europe/London")
        create_media(actor=self.manager, event=occurrence, purpose="GALLERY", media_kind="VIDEO", provider="YOUTUBE", video_id="occvideo1", title="Occurrence video")
        client = self._client(self.manager)
        response = client.get(f"/api/v1/event-series/{series.pk}/activity/")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        media_rows = [row for row in response.data if row["entity_type"] == "EventMedia"]
        self.assertEqual([row["media"]["title"] for row in media_rows], ["Series video"])
        self.assertEqual(media_rows[0]["id"], AuditEvent.objects.get(entity_type="EventMedia", entity_id=str(series_media.pk)).pk)
        self.assertNotIn("Occurrence video", str(response.data))
        self.assertEqual(self._client(self.viewer).get(f"/api/v1/event-series/{series.pk}/activity/").status_code, 200)
        no_role = self._staff("no-role@example.com")
        with self.assertLogs("events.views", level="WARNING") as denied:
            denied_response = self._client(no_role).get(f"/api/v1/event-series/{series.pk}/activity/")
        self.assertEqual(denied_response.status_code, 403)
        self.assertIn("owner_type=series", denied.output[0])

    def test_admin_media_creation_uses_shared_media_service(self):
        form = EventMediaAdminForm(data={
            "event": str(self.event.pk), "series": "", "purpose": "GALLERY", "media_kind": "IMAGE",
            "source_type": "UPLOAD", "external_provider": "", "external_video_id": "",
            "title": "Admin media", "caption": "", "alt_text": "", "access_mode": "STAFF_ONLY",
            "display_order": "0",
        }, files={"upload": SimpleUploadedFile("admin.png", valid_png_bytes(), content_type="image/png")})
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        request = RequestFactory().post("/admin/events/eventmedia/add/")
        request.user = self.admin
        media_admin = EventMediaAdmin(EventMedia, django_admin.site)
        with patch("events.services.default_storage.save", return_value="events/admin-media.png"):
            media_admin.save_model(request, obj, form, change=False)
        saved = EventMedia.objects.get(pk=obj.pk)
        self.assertEqual(saved.event_id, self.event.pk)
        self.assertEqual(saved.title, "Admin media")
        self.assertTrue(AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(saved.pk), actor_user=self.admin, metadata__operation="added").exists())

    def test_admin_media_edit_and_delete_use_shared_audited_services(self):
        media = create_media(
            actor=self.manager, event=self.event, purpose="GALLERY", media_kind="VIDEO",
            provider="YOUTUBE", video_id="adminvideo1", title="Before edit",
        )
        form = EventMediaAdminForm(data={
            "event": str(self.event.pk), "series": "", "purpose": "GALLERY", "media_kind": "VIDEO",
            "source_type": "EXTERNAL", "external_provider": "YOUTUBE", "external_video_id": "adminvideo1",
            "title": "After edit", "caption": "", "alt_text": "", "access_mode": "PUBLIC",
            "display_order": str(media.display_order), "upload": "",
        }, instance=media)
        self.assertTrue(form.is_valid(), form.errors)
        changed = form.save(commit=False)
        request = RequestFactory().post(f"/admin/events/eventmedia/{media.pk}/change/")
        request.user = self.admin
        media_admin = EventMediaAdmin(EventMedia, django_admin.site)
        media_admin.save_model(request, changed, form, change=True)
        media.refresh_from_db()
        self.assertEqual(media.title, "After edit")
        self.assertEqual(media.access_mode, EventMedia.AccessMode.PUBLIC)
        self.assertTrue(AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(media.pk), actor_user=self.admin, metadata__operation="details_updated").exists())

        media_admin.delete_model(request, media)
        media.refresh_from_db()
        self.assertFalse(media.is_active)
        self.assertTrue(AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(media.pk), actor_user=self.admin, metadata__operation="removed").exists())

    def test_manager_can_upload_and_retrieve_media(self):
        client = self._client(self.manager)
        upload = SimpleUploadedFile("cover.png", valid_png_bytes(), content_type="image/png")
        received_types = []
        def save_in_memory_upload(key, uploaded_file):
            if hasattr(uploaded_file, "content_type"):
                received_types.append(type(uploaded_file))
            return "events/test/cover.png"

        with patch("events.services.default_storage.save", side_effect=save_in_memory_upload):
            response = client.post(
                f"/api/v1/events/{self.event.pk}/media/",
                {"file": upload, "purpose": "GALLERY", "media_kind": "IMAGE", "title": "Cover"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(received_types, [InMemoryUploadedFile])
        listing = client.get(f"/api/v1/events/{self.event.pk}/media/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data), 1)

    @override_settings(FILE_UPLOAD_MAX_MEMORY_SIZE=1024)
    def test_spooled_video_image_and_pdf_uploads_stream_for_event_and_series(self):
        client = self._client(self.manager)
        now = timezone.now()
        series = EventSeries.objects.create(
            title="Upload series",
            timezone="Europe/London",
            first_start_at=now,
            recurrence_rule=json.dumps({"frequency": "WEEKLY", "interval": 1}),
            generation_until=now + timedelta(days=30),
        )
        spooled_types = []
        streamed_sizes = []

        def stream_to_storage(key, uploaded_file):
            if hasattr(uploaded_file, "content_type"):
                spooled_types.append(type(uploaded_file))
                streamed_sizes.append(sum(len(chunk) for chunk in uploaded_file.chunks()))
            return key

        # A structurally framed MP4 payload above the 1 KiB memory threshold.
        video_size = 11 * 1024 * 1024
        ftyp = struct.pack(">I4s4sI4s4s", 24, b"ftyp", b"isom", 0x200, b"isom", b"mp42")
        video = ftyp + struct.pack(">I4s", video_size - len(ftyp), b"free") + bytes(video_size - len(ftyp) - 8)
        uploads = [
            (f"/api/v1/events/{self.event.pk}/media/", "video.mp4", video, "video/mp4", "GALLERY", "VIDEO"),
            (f"/api/v1/events/{self.event.pk}/media/", "gallery.png", valid_png_bytes(), "image/png", "GALLERY", "IMAGE"),
            (f"/api/v1/event-series/{series.pk}/media/", "guide.pdf", pdf_bytes(), "application/pdf", "RESOURCE", "DOCUMENT"),
        ]
        with patch("events.services.default_storage.save", side_effect=stream_to_storage):
            responses = [
                client.post(
                    url,
                    {
                        "file": SimpleUploadedFile(filename, content, content_type=content_type),
                        "purpose": purpose,
                        "media_kind": media_kind,
                        "title": filename,
                    },
                    format="multipart",
                )
                for url, filename, content, content_type, purpose, media_kind in uploads
            ]

        self.assertEqual([response.status_code for response in responses], [201, 201, 201])
        self.assertEqual(spooled_types, [TemporaryUploadedFile, TemporaryUploadedFile, InMemoryUploadedFile])
        self.assertEqual(streamed_sizes, [len(upload[2]) for upload in uploads])
        created_ids = [response.data["id"] for response in responses]
        self.assertEqual(
            set(EventMedia.objects.filter(pk__in=created_ids).values_list("uploaded_by_id", flat=True)),
            {self.manager.pk},
        )
        self.assertEqual(
            AuditEvent.objects.filter(entity_type="EventMedia", entity_id__in=[str(value) for value in created_ids], actor_user=self.manager).count(),
            3,
        )

    def test_invalid_cover_upload_is_a_controlled_error_and_cleans_saved_object(self):
        client = self._client(self.manager)
        with patch("events.services.default_storage.save", return_value="events/test/invalid-cover.mp4"), patch(
            "events.services.default_storage.delete"
        ) as delete:
            response = client.post(
                f"/api/v1/events/{self.event.pk}/media/",
                {
                    "file": SimpleUploadedFile("invalid.mp4", b"mp4", content_type="video/mp4"),
                    "purpose": "COVER",
                    "media_kind": "VIDEO",
                },
                format="multipart",
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.data)
        delete.assert_not_called()
        self.assertFalse(EventMedia.objects.filter(event=self.event, purpose=EventMedia.Purpose.COVER).exists())

    def test_unsupported_upload_type_is_a_controlled_validation_error(self):
        client = self._client(self.manager)
        with patch("events.services.default_storage.save") as save:
            response = client.post(
                f"/api/v1/events/{self.event.pk}/media/",
                {
                    "file": SimpleUploadedFile("payload.bin", b"payload", content_type="application/octet-stream"),
                    "purpose": "GALLERY",
                    "media_kind": "IMAGE",
                },
                format="multipart",
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.data)
        save.assert_not_called()

    def test_media_upload_rejects_client_mime_spoofing(self):
        client = self._client(self.manager)
        with patch("events.services.default_storage.save") as save:
            response = client.post(
                f"/api/v1/events/{self.event.pk}/media/",
                {
                    "file": SimpleUploadedFile("spoofed.png", b"not-a-png", content_type="image/png"),
                    "purpose": "GALLERY",
                    "media_kind": "IMAGE",
                },
                format="multipart",
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.data)
        save.assert_not_called()

    def test_storage_receives_full_file_from_start_and_service_restores_original_pointer(self):
        upload = SimpleUploadedFile("pointer.png", valid_png_bytes(), content_type="image/png")
        upload.seek(4)
        streamed = []

        def stream_to_storage(key, uploaded_file):
            streamed.append(b"".join(uploaded_file.chunks()))
            return key

        with patch("events.services.default_storage.save", side_effect=stream_to_storage):
            create_media(
                actor=self.manager,
                event=self.event,
                uploaded_file=upload,
                purpose=EventMedia.Purpose.GALLERY,
                media_kind=EventMedia.Kind.IMAGE,
            )
        self.assertEqual(streamed[-1], valid_png_bytes())
        self.assertEqual(upload.tell(), 4)

    def test_audit_failure_rolls_back_media_and_cleans_uploaded_object(self):
        upload = SimpleUploadedFile("audit.png", valid_png_bytes(), content_type="image/png")
        with patch("events.services.default_storage.save", return_value="events/test/audit.png"), patch(
            "events.services.default_storage.delete"
        ) as delete, patch("events.services.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                create_media(
                    actor=self.manager,
                    event=self.event,
                    uploaded_file=upload,
                    purpose=EventMedia.Purpose.GALLERY,
                    media_kind=EventMedia.Kind.IMAGE,
                )
        delete.assert_any_call("events/test/audit.png")
        self.assertFalse(EventMedia.objects.filter(event=self.event, original_filename="audit.png").exists())

    def test_gallery_reorder_moves_into_position_and_normalizes_duplicate_legacy_orders(self):
        gallery = [
            EventMedia.objects.create(event=self.event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.IMAGE, source_type=EventMedia.SourceType.UPLOAD, storage_object_key=f"events/gallery-{index}.png")
            for index in range(3)
        ]
        resource = EventMedia.objects.create(event=self.event, purpose=EventMedia.Purpose.RESOURCE, media_kind=EventMedia.Kind.DOCUMENT, source_type=EventMedia.SourceType.UPLOAD, storage_object_key="events/resource.pdf")
        client = self._client(self.manager)

        response = client.patch(
            f"/api/v1/events/{self.event.pk}/media/{gallery[2].pk}/",
            {"expected_revision": gallery[2].revision, "display_order": 0},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        ordered = list(EventMedia.objects.filter(event=self.event, purpose=EventMedia.Purpose.GALLERY, is_active=True))
        self.assertEqual([item.pk for item in ordered], [gallery[2].pk, gallery[0].pk, gallery[1].pk])
        self.assertEqual([item.display_order for item in ordered], [0, 1, 2])
        resource.refresh_from_db()
        self.assertEqual(resource.display_order, 0)
        audit = AuditEvent.objects.filter(entity_type="EventMedia", action=AuditEvent.Action.EVENT_UPDATED, changes__display_order__isnull=False)
        self.assertEqual(audit.count(), 1)
        self.assertEqual(audit.get().metadata["operation"], "reordered")
        self.assertEqual(audit.get().changes["display_order"], {"from": 2, "to": 0})

    def test_media_mutations_require_current_revision_and_reject_stale_writes(self):
        media = EventMedia.objects.create(
            event=self.event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD, storage_object_key="private/revision.png", title="Initial",
        )
        client = self._client(self.manager)
        first = client.patch(
            f"/api/v1/events/{self.event.pk}/media/{media.pk}/",
            {"expected_revision": media.revision, "title": "Authoritative"}, format="json",
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["revision"], media.revision + 1)
        stale = client.patch(
            f"/api/v1/events/{self.event.pk}/media/{media.pk}/",
            {"expected_revision": media.revision, "title": "Stale"}, format="json",
        )
        self.assertEqual(stale.status_code, 409)
        media.refresh_from_db()
        self.assertEqual(media.title, "Authoritative")
        self.assertEqual(media.revision, 2)

    def test_media_audits_snapshot_identity_and_skip_noop_metadata_updates(self):
        media = EventMedia.objects.create(
            event=self.event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD, storage_object_key="private/path.png",
            title="Original title", original_filename="photo.png", access_mode=EventMedia.AccessMode.STAFF_ONLY,
        )
        before = AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(media.pk)).count()
        update_media(media=media, actor=None, expected_revision=media.revision, title="Original title", access_mode=EventMedia.AccessMode.STAFF_ONLY)
        self.assertEqual(AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(media.pk)).count(), before)
        updated = update_media(media=media, actor=None, expected_revision=media.revision, title="Updated title", access_mode=EventMedia.AccessMode.PUBLIC)
        audit = AuditEvent.objects.get(entity_type="EventMedia", entity_id=str(media.pk))
        self.assertEqual(audit.metadata["operation"], "details_updated")
        self.assertEqual(audit.metadata["owner_type"], "event")
        self.assertEqual(audit.metadata["owner_id"], self.event.pk)
        self.assertEqual(audit.metadata["media"]["title"], "Updated title")
        self.assertEqual(audit.changes["title"], {"from": "Original title", "to": "Updated title"})
        self.assertEqual(audit.changes["access_mode"], {"from": "STAFF_ONLY", "to": "PUBLIC"})
        self.assertNotIn("storage_object_key", audit.metadata["media"])
        self.assertEqual(updated.title, "Updated title")

    def test_cover_replacement_is_one_audited_logical_operation(self):
        with patch("events.services.default_storage.save", side_effect=["events/old-cover.png.pending", "events/old-cover.png", "events/new-cover.png.pending", "events/new-cover.png"]):
            old = create_media(actor=None, event=self.event, uploaded_file=SimpleUploadedFile("old.png", valid_png_bytes(), content_type="image/png"), purpose="COVER", media_kind="IMAGE")
            old_audit_count = AuditEvent.objects.filter(entity_type="EventMedia").count()
            new = create_media(actor=None, event=self.event, uploaded_file=SimpleUploadedFile("new.png", valid_png_bytes(), content_type="image/png"), purpose="COVER", media_kind="IMAGE")
        old.refresh_from_db()
        records = list(AuditEvent.objects.filter(entity_type="EventMedia").order_by("id"))
        self.assertFalse(old.is_active)
        self.assertEqual(len(records), old_audit_count + 1)
        self.assertEqual(records[-1].entity_id, str(new.pk))
        self.assertEqual(records[-1].metadata["operation"], "cover_replaced")
        self.assertEqual(records[-1].metadata["previous_media"]["filename"], "old.png")

    def test_repeated_media_removal_does_not_create_duplicate_activity(self):
        media = EventMedia.objects.create(event=self.event, purpose="GALLERY", media_kind="IMAGE", source_type="UPLOAD", storage_object_key="events/remove.png", original_filename="remove.png")
        with patch("events.services.default_storage.delete") as delete:
            from events.services import remove_media
            with self.captureOnCommitCallbacks(execute=True):
                removed = remove_media(media=media, actor=None, expected_revision=media.revision)
            remove_media(media=removed, actor=None, expected_revision=removed.revision)
            delete.assert_called_once_with("events/remove.png")
        self.assertEqual(AuditEvent.objects.filter(entity_type="EventMedia", entity_id=str(media.pk), metadata__operation="removed").count(), 1)

    def test_series_gallery_reorder_uses_the_same_atomic_position_contract(self):
        now = timezone.now()
        series = EventSeries.objects.create(
            title="Reorder series", timezone="Europe/London", first_start_at=now,
            recurrence_rule=json.dumps({"frequency": "WEEKLY", "interval": 1}),
            generation_until=now + timedelta(days=30),
        )
        gallery = [
            EventMedia.objects.create(series=series, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.VIDEO, source_type=EventMedia.SourceType.EXTERNAL, external_provider="YOUTUBE", external_video_id=f"video-{index}")
            for index in range(3)
        ]
        response = self._client(self.manager).patch(
            f"/api/v1/event-series/{series.pk}/media/{gallery[0].pk}/",
            {"expected_revision": gallery[0].revision, "display_order": 2},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        ordered = list(EventMedia.objects.filter(series=series, purpose=EventMedia.Purpose.GALLERY, is_active=True))
        self.assertEqual([item.pk for item in ordered], [gallery[1].pk, gallery[2].pk, gallery[0].pk])
        self.assertEqual([item.display_order for item in ordered], [0, 1, 2])

    def test_gallery_reorder_rejects_out_of_range_position_and_requires_media_capability(self):
        media = EventMedia.objects.create(event=self.event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.IMAGE, source_type=EventMedia.SourceType.UPLOAD, storage_object_key="events/gallery.png")
        manager = self._client(self.manager)
        self.assertEqual(manager.patch(f"/api/v1/events/{self.event.pk}/media/{media.pk}/", {"expected_revision": media.revision, "display_order": 1}, format="json").status_code, 400)
        self.assertEqual(self._client(self.viewer).patch(f"/api/v1/events/{self.event.pk}/media/{media.pk}/", {"display_order": 0}, format="json").status_code, 403)

        other_event = Event.objects.create(name="Different owner", start_at=timezone.now(), timezone="Europe/London")
        response = manager.patch(f"/api/v1/events/{other_event.pk}/media/{media.pk}/", {"expected_revision": media.revision, "display_order": 0}, format="json")
        self.assertEqual(response.status_code, 404)
        media.refresh_from_db()
        self.assertEqual(media.display_order, 0)

    def test_reorder_audit_failure_rolls_back_all_order_changes(self):
        gallery = [
            EventMedia.objects.create(event=self.event, purpose=EventMedia.Purpose.GALLERY, media_kind=EventMedia.Kind.IMAGE, source_type=EventMedia.SourceType.UPLOAD, storage_object_key=f"events/rollback-{index}.png")
            for index in range(3)
        ]
        with patch("events.services.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                update_media(media=gallery[2], actor=self.manager, expected_revision=gallery[2].revision, display_order=0)
        self.assertEqual(list(EventMedia.objects.filter(event=self.event, purpose=EventMedia.Purpose.GALLERY).values_list("display_order", flat=True)), [0, 0, 0])

    def test_authorized_preview_streams_owned_media_without_exposing_storage_key(self):
        media = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.COVER,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="private/events/cover.png",
            original_filename="cover.png",
            mime_type="image/png",
        )
        with override_settings(USE_S3_STORAGE=False), patch("events.views.default_storage.exists", return_value=True), patch("events.views.default_storage.open", return_value=BytesIO(b"image")):
            response = self._client(self.manager).get(f"/api/v1/events/{self.event.pk}/media/{media.pk}/preview/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertNotIn("private/events/cover.png", response.get("Content-Disposition", ""))

    def test_preview_requires_authentication_and_parent_ownership(self):
        media = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.GALLERY,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="private/events/gallery.png",
        )
        self.assertEqual(APIClient().get(f"/api/v1/events/{self.event.pk}/media/{media.pk}/preview/").status_code, 401)
        other_event = Event.objects.create(name="Other event", start_at=timezone.now(), timezone="Europe/London")
        with patch("events.views.default_storage.exists", return_value=True), patch("events.views.default_storage.open", return_value=BytesIO(b"image")):
            response = self._client(self.manager).get(f"/api/v1/events/{other_event.pk}/media/{media.pk}/preview/")
        self.assertEqual(response.status_code, 404)

    def test_private_storage_preview_redirects_to_storage_generated_url(self):
        media = EventMedia.objects.create(
            event=self.event,
            purpose=EventMedia.Purpose.GALLERY,
            media_kind=EventMedia.Kind.IMAGE,
            source_type=EventMedia.SourceType.UPLOAD,
            storage_object_key="private/events/gallery-s3.png",
        )
        storage = Mock(querystring_expire=900, querystring_auth=True, custom_domain=None)
        storage.exists.return_value = True
        storage.url.return_value = "https://storage.example/signed?expires=300"
        with override_settings(USE_S3_STORAGE=True, AWS_QUERYSTRING_EXPIRE=900), patch("events.media_access.default_storage", storage):
            response = self._client(self.manager).get(f"/api/v1/events/{self.event.pk}/media/{media.pk}/preview/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://storage.example/signed?expires=300")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        storage.url.assert_called_once_with(
            media.storage_object_key, expire=300,
            parameters={"ResponseCacheControl": "private, no-store"},
        )

    def test_viewer_can_read_but_cannot_upload_media(self):
        client = self._client(self.viewer)
        self.assertEqual(client.get(f"/api/v1/events/{self.event.pk}/media/").status_code, 200)
        upload = SimpleUploadedFile("resource.pdf", pdf_bytes(), content_type="application/pdf")
        with self.assertLogs("events.views", level="WARNING") as logs:
            response = client.post(
                f"/api/v1/events/{self.event.pk}/media/",
                {"file": upload, "purpose": "RESOURCE", "media_kind": "DOCUMENT", "title": "Resource"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 403)
        self.assertIn("Event media upload denied", logs.output[0])

    def test_explicit_media_restriction_overrides_manager_default(self):
        StaffCapabilityRestriction.objects.create(
            user=self.manager,
            capability=CapabilityDefinition.objects.get(code=CapabilityDefinition.EVENTS_MEDIA_MANAGE),
            restricted_by=self.admin,
        )
        upload = SimpleUploadedFile("cover.png", valid_png_bytes(), content_type="image/png")
        response = self._client(self.manager).post(
            f"/api/v1/events/{self.event.pk}/media/",
            {"file": upload, "purpose": "GALLERY", "media_kind": "IMAGE", "title": "Blocked"},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)

    def test_manager_can_read_schedules_but_publish_is_required_to_schedule(self):
        manager = self._client(self.manager)
        self.assertEqual(manager.get(f"/api/v1/events/{self.event.pk}/publication-schedules/").status_code, 200)
        response = manager.post(
            f"/api/v1/events/{self.event.pk}/publication-schedules/",
            {"action": "PUBLISH", "execute_at": (timezone.now() + timedelta(days=1)).isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_events_read_users_can_use_the_general_venue_lookup(self):
        Venue.objects.create(name="CRM Venue", town="Milton Keynes", is_active=True)
        response = self._client(self.viewer).get("/api/v1/venues/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]["name"], "CRM Venue")
        self.assertIn("directions", response.data[0])

    def test_superuser_without_crm_role_cannot_use_events_api(self):
        superuser = self._staff("events-unassigned-superuser@example.com")
        superuser.is_staff = True
        superuser.is_superuser = True
        superuser.save(update_fields=["is_staff", "is_superuser"])
        self.assertEqual(self._client(superuser).get(f"/api/v1/events/{self.event.pk}/media/").status_code, 403)


class Stage2VenueLocationFoundationTests(TestCase):
    def test_venue_lifecycle_and_coordinates_are_compatible_and_paired(self):
        venue = Venue.objects.create(name="Hall", is_active=False)
        self.assertEqual(venue.lifecycle_state, "INACTIVE")
        venue.latitude = 52.0
        with self.assertRaises(ValidationError):
            venue.full_clean()

    def test_space_is_optional_and_capacity_is_independent_but_bounded(self):
        venue = Venue.objects.create(name="Hall", maximum_capacity=100)
        space = VenueSpace.objects.create(venue=venue, name="Room", maximum_capacity=40)
        self.assertEqual(space.venue_id, venue.id)
        layout = VenueSpaceLayoutCapacity(space=space, layout_type=LayoutType.objects.get(slug="theatre"), capacity=50)
        with self.assertRaises(ValidationError):
            layout.full_clean()

    def test_capacity_and_contact_constraints_are_source_defined(self):
        venue = Venue.objects.create(name="Hall", maximum_capacity=100)
        VenueLayoutCapacity.objects.create(venue=venue, layout_type=LayoutType.objects.get(slug="theatre"), capacity=80)
        FacilityDefinition.objects.create(name="Stage2 WiFi", slug="stage2-wifi")
        VenueContact.objects.create(venue=venue, name="A", email="a@example.com", is_primary=True)
        with self.assertRaises(IntegrityError):
            VenueContact.objects.create(venue=venue, name="B", email="b@example.com", is_primary=True)

    def test_venue_and_space_permanent_deletion_is_blocked(self):
        venue = Venue.objects.create(name="Hall")
        space = VenueSpace.objects.create(venue=venue, name="Room")
        with self.assertRaises(PermissionDenied):
            venue.delete()
        with self.assertRaises(PermissionDenied):
            space.delete()

    def test_location_details_are_not_exposed_by_compatibility_readers(self):
        venue = Venue.objects.create(name="Hall")
        space = VenueSpace.objects.create(venue=venue, name="Room")
        details = {"display_name": "Room", "arrival_instructions": "Use reception", "secret": "value"}
        event = Event(name="Event", start_at=timezone.now(), timezone="Europe/London", venue=venue, venue_space=space, location_details=details)
        series = EventSeries(title="Series", timezone="Europe/London", first_start_at=timezone.now(), recurrence_rule='{"frequency":"WEEKLY"}', venue=venue, venue_space=space, location_details=details)
        event_data = EventSerializer(event).data
        series_data = EventSeriesSerializer(series).data
        self.assertEqual(event_data["venue_space_name"], "Room")
        self.assertEqual(event_data["location_details"], {"display_name": "Room", "arrival_instructions": "Use reception"})
        self.assertIn("location_name", event_data)
        self.assertEqual(series_data["venue_space_name"], "Room")
        self.assertEqual(series_data["location_details"], {"display_name": "Room", "arrival_instructions": "Use reception"})

    def test_unsaved_event_serializer_reports_deletion_ineligibility_without_relationship_queries(self):
        event = Event(name="Unsaved event", start_at=timezone.now(), timezone="Europe/London")
        data = EventSerializer(event).data
        self.assertFalse(data["deletion_eligible"])

    def test_inactive_space_cannot_be_newly_assigned(self):
        venue = Venue.objects.create(name="Hall")
        space = VenueSpace.objects.create(venue=venue, name="Room", is_active=False)
        with self.assertRaises(ValidationError):
            create_event(actor=None, name="Event", start_at=timezone.now(), timezone="Europe/London", venue=venue, venue_space=space)


class Stage3VenueOperationalFoundationTests(TestCase):
    def setUp(self):
        self.capability = patch("events.venue_services.user_has_capability", return_value=True)
        self.capability.start()
        self.addCleanup(self.capability.stop)

    def test_archive_is_blocked_by_upcoming_event_dependency(self):
        venue = Venue.objects.create(name="Hall")
        Event.objects.create(name="Upcoming", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", venue=venue)
        with self.assertRaises(VenueDependencyValidationError) as context:
            transition_venue(venue=venue, actor=None, action="archive", reason="Closed", confirm=True)
        self.assertEqual(context.exception.dependencies["upcoming_event_count"], 1)
        self.assertGreater(location_dependencies(venue=venue)["upcoming_event_count"], 0)

    def test_restore_returns_archived_venue_to_inactive(self):
        venue = Venue.objects.create(name="Hall", lifecycle_state=VenueLifecycleState.ARCHIVED, is_active=False)
        restored = transition_venue(venue=venue, actor=None, action="restore", reason="Review complete", confirm=True)
        self.assertEqual(restored.lifecycle_state, VenueLifecycleState.INACTIVE)
        self.assertFalse(restored.is_active)

    def test_space_reactivation_requires_active_parent(self):
        venue = Venue.objects.create(name="Hall", lifecycle_state=VenueLifecycleState.INACTIVE, is_active=False)
        space = VenueSpace.objects.create(venue=venue, name="Room", lifecycle_state=VenueLifecycleState.INACTIVE, is_active=False)
        with self.assertRaises(ValidationError):
            transition_space(space=space, actor=None, action="reactivate", reason="Ready", confirm=True)

    def test_quote_required_rate_cannot_have_amount(self):
        venue = Venue.objects.create(name="Hall")
        rate = VenueHireRate(venue=venue, name="Quote", charging_basis=VenueHireRate.ChargingBasis.QUOTE_REQUIRED, amount=10)
        with self.assertRaises(ValidationError):
            rate.full_clean()

    def test_general_reader_omits_protected_operational_fields_without_capability(self):
        venue = Venue.objects.create(name="Hall", parking="Private", internal_notes="Secret", restricted_arrival_instructions="Code")
        request = Mock()
        request.user = Mock()
        with patch("events.venue_serializers.user_has_capability", return_value=False):
            data = VenueManagementSerializer(venue, context={"request": request}).data
        self.assertNotIn("parking", data)
        self.assertNotIn("internal_notes", data)
        self.assertNotIn("restricted_arrival_instructions", data)

    def test_duplicate_candidates_can_exclude_current_record(self):
        venue = Venue.objects.create(name="Hall", town="Milton Keynes", postcode="MK1 1AA")
        self.assertEqual(normalized_duplicate_candidates(name="Hall", town="Milton Keynes", postcode="MK1 1AA", exclude_id=venue.pk), [])

    def test_archived_venue_is_read_only_outside_lifecycle_service(self):
        venue = Venue.objects.create(name="Hall", lifecycle_state=VenueLifecycleState.ARCHIVED, is_active=False)
        from events.venue_services import update_venue
        with self.assertRaises(ValidationError):
            update_venue(venue=venue, actor=None, name="Renamed")

    def test_inactive_venue_and_space_remain_editable_but_not_assignable(self):
        venue = Venue.objects.create(name="Hall", lifecycle_state=VenueLifecycleState.INACTIVE, is_active=False)
        space = VenueSpace.objects.create(venue=venue, name="Room", lifecycle_state=VenueLifecycleState.INACTIVE, is_active=False)
        from events.venue_services import update_space, update_venue
        self.assertEqual(update_venue(venue=venue, actor=None, name="Updated Hall").name, "Updated Hall")
        self.assertEqual(update_space(space=space, actor=None, description="Updated room").description, "Updated room")
        with self.assertRaises(ValidationError):
            create_event(actor=None, name="Blocked", start_at=timezone.now(), timezone="Europe/London", venue=venue)

    def test_rate_currency_uses_iso_4217_registry_and_normalizes_lowercase(self):
        venue = Venue.objects.create(name="Hall")
        space = VenueSpace.objects.create(venue=venue, name="Room")
        from events.venue_services import save_space_rate, save_venue_rate
        for code in ("GBP", "EUR", "USD"):
            rate = save_venue_rate(venue=venue, actor=None, name=f"Hire {code}", amount="10.00", currency_code=code)
            self.assertEqual(rate.currency_code, code)
        rate = save_space_rate(space=space, actor=None, name="Space hire", amount="10.00", currency_code="gbp")
        self.assertEqual(rate.currency_code, "GBP")
        with self.assertRaises(ValidationError):
            save_venue_rate(venue=venue, actor=None, name="Bad", amount="10.00", currency_code="ZZZ")

    def test_lifecycle_mapping_function_only_maps_compatibility_state(self):
        migration = importlib.import_module("events.migrations.0005_venue_location_domain")

        class QuerySet:
            def __init__(self):
                self.calls = []

            def filter(self, **filters):
                self.calls.append(("filter", filters))
                return self

            def update(self, **values):
                self.calls.append(("update", values))
                return 1

        queryset = QuerySet()

        class VenueModel:
            objects = queryset

        class Apps:
            def get_model(self, app, model):
                self.request = (app, model)
                return VenueModel

        migration.map_venue_lifecycle(Apps(), None)
        self.assertEqual(queryset.calls, [
            ("filter", {"is_active": True}),
            ("update", {"lifecycle_state": "ACTIVE"}),
            ("filter", {"is_active": False}),
            ("update", {"lifecycle_state": "INACTIVE"}),
        ])

    def test_lifecycle_mapping_precedes_venue_consistency_constraint(self):
        migration = importlib.import_module("events.migrations.0005_venue_location_domain")
        mapping_index = next(index for index, operation in enumerate(migration.Migration.operations) if getattr(operation, "code", None) == migration.map_venue_lifecycle)
        constraint_index = next(
            index for index, operation in enumerate(migration.Migration.operations)
            if getattr(getattr(operation, "constraint", None), "name", None) == "venue_lifecycle_active_consistent"
        )
        self.assertLess(mapping_index, constraint_index)

    def test_reusable_location_snapshot_is_schema_versioned_and_not_refreshed_by_unrelated_edit(self):
        venue = Venue.objects.create(name="Hall", address_line_1="1 Main Street", town="Milton Keynes", postcode="MK1 1AA", country_code="GB")
        event = create_event(actor=None, name="Event", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", venue=venue)
        captured = event.venue_snapshot["captured_at"]
        update_event(event=event, actor=None, short_description="Unrelated")
        event.refresh_from_db()
        self.assertEqual(event.venue_snapshot["captured_at"], captured)
        self.assertEqual(event.venue_snapshot["schema_version"], 1)
        self.assertTrue(location_navigation_payload(event)["url"].startswith("https://www.google.com/maps/"))

    def test_one_off_defaults_country_and_incomplete_physical_location_cannot_publish(self):
        event = create_event(actor=None, name="One off", start_at=timezone.now() + timedelta(days=2), timezone="Europe/London", location_source=LocationSource.ONE_OFF_STRUCTURED, location_details={"town": "Milton Keynes"})
        self.assertEqual(event.location_details["country_code"], "GB")
        with self.assertRaises(ValidationError):
            transition_event(event=event, actor=None, transition="publish")

    def test_snapshot_preserves_custom_display_and_space_instruction_overrides(self):
        venue = Venue.objects.create(name="Hall", address_line_1="1 Main Street", town="Milton Keynes", postcode="MK1 1AA", country_code="GB", accessibility_information="Venue access")
        space = VenueSpace.objects.create(venue=venue, name="Room", accessibility_information="Room access", arrival_instructions="Room arrival")
        snapshot = _capture_location_snapshot(source=LocationSource.REUSABLE_VENUE, venue=venue, space=space, details={"display_name": "Private room", "arrival_instructions": "Use side entrance"}, display_name="Private room")
        self.assertEqual(snapshot["display_name"], "Private room")
        self.assertEqual(snapshot["accessibility_information"], "Room access")
        self.assertEqual(snapshot["arrival_instructions"], "Use side entrance")
        self.assertEqual(snapshot["venue"]["id"], venue.pk)
        self.assertEqual(snapshot["space"]["id"], space.pk)

    def test_recovery_state_is_durable_and_source_revision_is_not_timestamp_delimiter(self):
        series = EventSeries.objects.create(title="Series", timezone="Europe/London", first_start_at=timezone.now() + timedelta(days=2), recurrence_rule='{"frequency":"WEEKLY"}')
        recovery = EventSeriesRecovery.objects.create(series=series, reason_code="VENUE_UNAVAILABLE")
        self.assertEqual(recovery.status, EventSeriesRecovery.Status.REQUIRED)
        snapshot = _capture_location_snapshot(source=LocationSource.ONE_OFF_STRUCTURED, details={"town": "Milton Keynes", "country_code": "GB"})
        self.assertEqual(len(snapshot["revision"]), 64)
