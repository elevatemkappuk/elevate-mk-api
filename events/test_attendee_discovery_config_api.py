from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.authentication import CRM_SESSION_CREATED_AT, CRM_SESSION_LAST_ACTIVITY
from audit.models import AuditEvent
from config.test_utils import test_actor
from events.models import Event, EventAttendeeDiscoveryConfig
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment


class EventAttendeeDiscoveryConfigApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.staff = get_user_model().objects.create_user(
            email="attendee-config-manager@example.com",
            password="Strong-password-123!",
            person_first_name="Discovery",
            person_last_name="Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.staff,
            role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER),
            assigned_by=test_actor(),
        )
        self.event = Event.objects.create(
            name="Attendee Configuration",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
            publication_status=Event.PublicationStatus.PUBLISHED,
        )
        self.discovery = EventAttendeeDiscoveryConfig.objects.create(event=self.event)
        self.url = f"/api/v1/events/{self.event.pk}/attendee-discovery/"

    def crm_session(self, user=None):
        user = user or self.staff
        self.client.force_login(user)
        session = self.client.session
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = user.auth_version
        session["elevate_crm_session_version"] = user.crm_session_version
        now = timezone.now().timestamp()
        session[CRM_SESSION_CREATED_AT] = now
        session[CRM_SESSION_LAST_ACTIVITY] = now
        session.save()

    def test_staff_can_read_and_update_discovery_without_changing_participation_data(self):
        self.crm_session()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["event_id"], self.event.pk)
        self.assertTrue(response.data["is_enabled"])
        self.assertEqual(response.data["revision"], 1)

        response = self.client.patch(
            self.url,
            {"is_enabled": False, "revision": 1},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["is_enabled"])
        self.assertEqual(response.data["revision"], 2)
        self.discovery.refresh_from_db()
        self.assertFalse(self.discovery.is_enabled)
        self.assertEqual(self.discovery.revision, 2)
        self.assertTrue(
            AuditEvent.objects.filter(
                entity_type="EventAttendeeDiscoveryConfig",
                entity_id=str(self.discovery.pk),
                metadata__operation="ATTENDEE_DISCOVERY_CONFIG_UPDATED",
            ).exists()
        )

    def test_invalid_requests_and_stale_revision_do_not_mutate_configuration(self):
        self.crm_session()
        for payload in (
            {"is_enabled": "false", "revision": 1},
            {"is_enabled": False},
            {"is_enabled": False, "revision": 1, "unexpected": True},
        ):
            response = self.client.patch(self.url, payload, format="json")
            self.assertEqual(response.status_code, 400)
        response = self.client.patch(
            self.url,
            {"is_enabled": False, "revision": 2},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.discovery.refresh_from_db()
        self.assertTrue(self.discovery.is_enabled)
        self.assertEqual(self.discovery.revision, 1)

    @patch("events.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_audit_failure_rolls_back_discovery_configuration(self, _record_audit):
        self.crm_session()
        with self.assertRaises(RuntimeError):
            self.client.patch(
                self.url,
                {"is_enabled": False, "revision": 1},
                format="json",
            )

        self.discovery.refresh_from_db()
        self.assertTrue(self.discovery.is_enabled)
        self.assertEqual(self.discovery.revision, 1)

    def test_missing_event_and_missing_capability_are_controlled(self):
        self.crm_session()
        missing = "/api/v1/events/999999/attendee-discovery/"
        self.assertEqual(self.client.get(missing).status_code, 404)

        viewer = get_user_model().objects.create_user(
            email="attendee-config-viewer@example.com",
            password="Strong-password-123!",
            person_first_name="Discovery",
            person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=viewer,
            role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER),
            assigned_by=test_actor(),
        )
        self.crm_session(viewer)
        self.assertEqual(self.client.get(self.url).status_code, 403)

