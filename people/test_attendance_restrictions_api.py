from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.authentication import CRM_SESSION_CREATED_AT, CRM_SESSION_LAST_ACTIVITY
from audit.models import AuditEvent
from audit.services import record_audit_event
from community.models import CommunityAttendanceVisibilityRestriction, CommunityProfile
from events.models import Event
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from config.test_utils import test_actor


class PersonAttendanceRestrictionApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = get_user_model().objects.create_user(
            email="attendance-restriction-admin@example.com",
            password="Strong-password-123!",
            person_first_name="Restriction",
            person_last_name="Admin",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.admin,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=test_actor(),
        )
        self.viewer = get_user_model().objects.create_user(
            email="attendance-restriction-manager@example.com",
            password="Strong-password-123!",
            person_first_name="Restriction",
            person_last_name="Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.viewer,
            role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER),
            assigned_by=test_actor(),
        )
        self.person = Person.objects.create(first_name="Former", last_name="Member", record_type=Person.RecordType.BUSINESS)
        CommunityProfile.objects.create(person=self.person)
        self.event = Event.objects.create(
            name="Restriction Event",
            start_at=timezone.now() + timedelta(days=2),
            timezone="Europe/London",
        )
        self.url = f"/api/v1/people/{self.person.pk}/attendance-restrictions/"

    def crm_session(self, user):
        self.client.force_login(user)
        session = self.client.session
        now = timezone.now().timestamp()
        session["elevate_auth_context"] = "crm"
        session["elevate_auth_version"] = user.auth_version
        session["elevate_crm_session_version"] = user.crm_session_version
        session[CRM_SESSION_CREATED_AT] = now
        session[CRM_SESSION_LAST_ACTIVITY] = now
        session.save()

    def test_admin_can_create_list_remove_and_retain_restriction_history(self):
        self.crm_session(self.admin)
        created = self.client.post(self.url, {"event_id": None, "reason": "Safeguarding concern"}, format="json")
        self.assertEqual(created.status_code, 201)
        self.assertTrue(created.data["active"])
        restriction_id = created.data["id"]

        duplicate = self.client.post(self.url, {"event_id": None, "reason": "Second reason"}, format="json")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.client.get(self.url).data["count"], 1)

        removed = self.client.post(
            f"{self.url}{restriction_id}/remove/",
            {"reason": "Restriction no longer required"},
            format="json",
        )
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(removed.data["active"])
        repeated = self.client.post(
            f"{self.url}{restriction_id}/remove/",
            {"reason": "Repeated removal"},
            format="json",
        )
        self.assertEqual(repeated.status_code, 409)
        history = self.client.get(self.url, {"status": "all"})
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.data["count"], 1)
        self.assertEqual(history.data["results"][0]["removal_reason"], "Restriction no longer required")
        self.assertEqual(
            AuditEvent.objects.filter(
                entity_type="CommunityAttendanceVisibilityRestriction",
                metadata__operation__in=("ATTENDANCE_RESTRICTION_IMPOSED", "ATTENDANCE_RESTRICTION_REMOVED"),
            ).count(),
            2,
        )
        history = self.client.get(f"/api/v1/people/{self.person.pk}/audit-history/")
        self.assertEqual(history.status_code, 200)
        restriction_events = [
            item for item in history.data["results"]
            if item["action"].startswith("ATTENDANCE_RESTRICTION_")
        ]
        self.assertEqual(
            [item["action"] for item in restriction_events],
            ["ATTENDANCE_RESTRICTION_REMOVED", "ATTENDANCE_RESTRICTION_IMPOSED"],
        )
        self.assertEqual(restriction_events[0]["description"], "Attendance visibility restriction removed")
        self.assertEqual(restriction_events[0]["changes"]["scope"]["to"], "All Events")
        self.assertEqual(restriction_events[0]["changes"]["reason"]["to"], "Restriction no longer required")

        self.crm_session(self.viewer)
        manager_history = self.client.get(f"/api/v1/people/{self.person.pk}/audit-history/")
        self.assertEqual(manager_history.status_code, 200)
        self.assertFalse(any(item["action"].startswith("ATTENDANCE_RESTRICTION_") for item in manager_history.data["results"]))

    def test_event_specific_restriction_and_strict_request_validation(self):
        self.crm_session(self.admin)
        created = self.client.post(self.url, {"event_id": self.event.pk, "reason": "Preventive safeguarding"}, format="json")
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["event_id"], self.event.pk)
        self.assertEqual(created.data["event_name"], self.event.name)
        for payload in (
            {"event_id": None, "reason": "   "},
            {"event_id": None},
            {"event_id": None, "reason": "Reason", "unexpected": True},
        ):
            self.assertEqual(self.client.post(self.url, payload, format="json").status_code, 400)
        self.assertEqual(self.client.get(self.url, {"status": "invalid"}).status_code, 400)

    @patch("community.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_audit_failure_rolls_back_restriction_creation(self, _record_audit):
        self.crm_session(self.admin)
        with self.assertRaises(RuntimeError):
            self.client.post(
                self.url,
                {"event_id": None, "reason": "Safeguarding concern"},
                format="json",
            )

        self.assertFalse(
            CommunityAttendanceVisibilityRestriction.objects.filter(
                person=self.person,
                removed_at__isnull=True,
            ).exists()
        )

    @patch("community.services.record_audit_event", side_effect=RuntimeError("audit unavailable"))
    def test_audit_failure_rolls_back_restriction_removal(self, _record_audit):
        restriction = CommunityAttendanceVisibilityRestriction.objects.create(
            person=self.person,
            reason="Safeguarding concern",
            imposed_by=self.admin,
        )
        self.crm_session(self.admin)

        with self.assertRaises(RuntimeError):
            self.client.post(
                f"{self.url}{restriction.pk}/remove/",
                {"reason": "Restriction no longer required"},
                format="json",
            )

        restriction.refresh_from_db()
        self.assertIsNone(restriction.removed_at)
        self.assertEqual(restriction.removal_reason, "")

    def test_legacy_restriction_audit_rows_render_descriptive_history(self):
        record_audit_event(
            action=AuditEvent.Action.PERSON_UPDATED,
            entity_type="CommunityAttendanceVisibilityRestriction",
            entity_id="legacy-restriction",
            actor_user=self.admin,
            metadata={
                "person_id": self.person.pk,
                "event_id": None,
                "operation": "ATTENDANCE_RESTRICTION_IMPOSED",
                "reason": "Legacy safeguarding review",
            },
            subject_person=self.person,
        )

        self.crm_session(self.admin)
        response = self.client.get(f"/api/v1/people/{self.person.pk}/audit-history/")

        self.assertEqual(response.status_code, 200)
        legacy = response.data["results"][0]
        self.assertEqual(legacy["action"], "PERSON_UPDATED")
        self.assertEqual(legacy["description"], "Attendance visibility restriction imposed")
        self.assertEqual(legacy["changes"]["scope"]["to"], "All Events")
        self.assertEqual(legacy["changes"]["reason"]["to"], "Legacy safeguarding review")

    def test_list_accepts_status_pagination_and_rejects_unsupported_query_parameters(self):
        self.crm_session(self.admin)
        response = self.client.get(self.url, {"status": "all", "page": 1, "page_size": 10})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

        unsupported = self.client.get(self.url, {"status": "active", "page_size": 10, "unexpected": "x"})
        self.assertEqual(unsupported.status_code, 400)
        invalid_size = self.client.get(self.url, {"status": "active", "page_size": 101})
        self.assertEqual(invalid_size.status_code, 400)

    def test_manager_and_unavailable_targets_are_denied_without_disclosing_records(self):
        self.crm_session(self.viewer)
        denied = self.client.get(self.url)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get("/api/v1/people/999999/attendance-restrictions/").status_code, 403)

        self.crm_session(self.admin)
        self.assertEqual(self.client.get("/api/v1/people/999999/attendance-restrictions/").status_code, 404)
        without_profile = Person.objects.create(first_name="No", last_name="Profile")
        self.assertEqual(self.client.get(f"/api/v1/people/{without_profile.pk}/attendance-restrictions/").status_code, 404)

