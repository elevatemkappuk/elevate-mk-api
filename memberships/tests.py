from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from config.test_utils import test_actor
from audit.models import AuditEvent
from memberships.models import Membership
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment


def ensure_canonical_staff_roles():
    for code, name in StaffRole.CANONICAL_ROLES:
        StaffRole.objects.update_or_create(
            code=code,
            defaults={
                "name": name,
                "family": StaffRole.CRM_ROLE_FAMILY,
                "is_active": True,
            },
        )


class MembershipModelTests(TestCase):
    def test_person_may_exist_without_membership(self):
        person = Person.objects.create(first_name="Taylor", last_name="Jordan")

        self.assertEqual(person.first_name, "Taylor")
        self.assertFalse(hasattr(person, "membership"))

    def test_membership_links_to_exactly_one_person(self):
        person = Person.objects.create(first_name="Amina", last_name="Zulu")
        membership = Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 1),
            membership_source=Membership.Source.STAFF,
        )

        self.assertEqual(membership.person, person)
        self.assertEqual(person.membership, membership)

    def test_second_membership_for_same_person_is_rejected(self):
        person = Person.objects.create(first_name="Casey", last_name="Morgan")
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 1, 1),
            membership_source=Membership.Source.WEBSITE_FORM,
        )

        with self.assertRaises(ValidationError):
            Membership.objects.create(
                person=person,
                status=Membership.Status.FORMER,
                joined_at=date(2023, 1, 1),
                ended_at=date(2023, 12, 31),
                membership_source=Membership.Source.OTHER,
            )

    def test_active_membership_valid_case(self):
        membership = Membership(
            person=Person.objects.create(first_name="Active", last_name="Member"),
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 6, 1),
            membership_source=Membership.Source.WEBSITE_FORM,
        )

        membership.full_clean()

    def test_former_membership_valid_case(self):
        membership = Membership(
            person=Person.objects.create(first_name="Former", last_name="Member"),
            status=Membership.Status.FORMER,
            joined_at=date(2020, 6, 1),
            ended_at=date(2024, 6, 1),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )

        membership.full_clean()

    def test_allowed_sources_are_supported(self):
        self.assertEqual(
            {choice for choice, _label in Membership.Source.choices},
            {"WEBSITE_FORM", "MEMBERSHIP_FORM", "STAFF", "COMMUNITY_PLATFORM", "OTHER"},
        )
        self.assertEqual(Membership.Source.MEMBERSHIP_FORM.label, "Membership Form")

    def test_invalid_status_is_rejected(self):
        membership = Membership(
            person=Person.objects.create(first_name="Invalid", last_name="Status"),
            status="PENDING",
            joined_at=date(2024, 1, 1),
            membership_source=Membership.Source.STAFF,
        )

        with self.assertRaises(ValidationError):
            membership.full_clean()

    def test_invalid_source_is_rejected(self):
        membership = Membership(
            person=Person.objects.create(first_name="Invalid", last_name="Source"),
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 1, 1),
            membership_source="IMPORT",
        )

        with self.assertRaises(ValidationError):
            membership.full_clean()

    def test_ended_at_before_joined_at_is_rejected(self):
        membership = Membership(
            person=Person.objects.create(first_name="Date", last_name="Mismatch"),
            status=Membership.Status.FORMER,
            joined_at=date(2024, 6, 1),
            ended_at=date(2024, 5, 31),
            membership_source=Membership.Source.STAFF,
        )

        with self.assertRaises(ValidationError) as error:
            membership.full_clean()

        self.assertIn("ended_at", error.exception.message_dict)

    def test_active_membership_cannot_have_ended_at(self):
        membership = Membership(
            person=Person.objects.create(first_name="Still", last_name="Active"),
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 6, 1),
            ended_at=date(2024, 6, 30),
            membership_source=Membership.Source.STAFF,
        )

        with self.assertRaises(ValidationError) as error:
            membership.full_clean()

        self.assertIn("ended_at", error.exception.message_dict)

    def test_former_membership_requires_ended_at(self):
        membership = Membership(
            person=Person.objects.create(first_name="Former", last_name="MissingDate"),
            status=Membership.Status.FORMER,
            joined_at=date(2024, 6, 1),
            membership_source=Membership.Source.STAFF,
        )

        with self.assertRaises(ValidationError) as error:
            membership.full_clean()

        self.assertIn("ended_at", error.exception.message_dict)


class MembershipIndependenceTests(TestCase):
    def setUp(self):
        ensure_canonical_staff_roles()

    def test_membership_does_not_require_user(self):
        person = Person.objects.create(first_name="No", last_name="Account")
        membership = Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 1),
            membership_source=Membership.Source.STAFF,
        )

        self.assertEqual(membership.person, person)
        self.assertFalse(hasattr(person, "user"))

    def test_user_existence_does_not_imply_membership(self):
        user = User.objects.create_user(
            email="memberless@example.com",
            password="testpass123",
            person_first_name="Memberless",
            person_last_name="User",
        )

        self.assertFalse(hasattr(user.person, "membership"))

    def test_crm_staff_role_does_not_imply_membership(self):
        user = User.objects.create_user(
            email="staff@example.com",
            password="testpass123",
            person_first_name="Staff",
            person_last_name="Only",
            person_record_type=Person.RecordType.TECHNICAL,
            is_superuser=True,
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_ADMIN)
        StaffRoleAssignment.objects.assign_role(user=user, role=role, assigned_by=test_actor())

        self.assertFalse(hasattr(user.person, "membership"))


@override_settings(ROOT_URLCONF="config.urls")
class MembershipApiTests(TestCase):
    def setUp(self):
        ensure_canonical_staff_roles()
        self.client = APIClient()
        self.url_template = "/api/v1/people/{person_id}/membership/"

        self.non_staff_user = User.objects.create_user(
            email="nonstaff@example.com",
            password="testpass123",
            person_first_name="Non",
            person_last_name="Staff",
        )
        self.admin_user = User.objects.create_user(
            email="admin@example.com",
            password="testpass123",
            person_first_name="Admin",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.manager_user = User.objects.create_user(
            email="manager@example.com",
            password="testpass123",
            person_first_name="Manager",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer_user = User.objects.create_user(
            email="viewer@example.com",
            password="testpass123",
            person_first_name="Viewer",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )

        admin_role = StaffRole.objects.get(code=StaffRole.CRM_ADMIN)
        manager_role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        viewer_role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        StaffRoleAssignment.objects.assign_role(user=self.admin_user, role=admin_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.manager_user, role=manager_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.viewer_user, role=viewer_role, assigned_by=test_actor())

        self.business_person = Person.objects.create(
            first_name="Amina",
            last_name="Zulu",
            primary_email="amina@example.com",
        )
        self.business_membership = Membership.objects.create(
            person=self.business_person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 1),
            membership_source=Membership.Source.WEBSITE_FORM,
        )
        self.business_without_membership = Person.objects.create(
            first_name="Contact",
            last_name="Only",
            primary_email="contact@example.com",
        )
        self.archived_business_person = Person.objects.create(
            first_name="Archived",
            last_name="Member",
            primary_email="archived@example.com",
            archived_at=timezone.now(),
        )
        self.archived_business_membership = Membership.objects.create(
            person=self.archived_business_person,
            status=Membership.Status.FORMER,
            joined_at=date(2020, 1, 10),
            ended_at=date(2024, 5, 31),
            membership_source=Membership.Source.STAFF,
        )
        self.technical_person = Person.objects.create(
            first_name="Root",
            last_name="Operator",
            record_type=Person.RecordType.TECHNICAL,
        )
        self.technical_admin_user = User.objects.create_user(
            email="technical-admin@example.com",
            password="testpass123",
            person_first_name="Tech",
            person_last_name="Admin",
            person_record_type=Person.RecordType.TECHNICAL,
            is_superuser=True,
        )
        StaffRoleAssignment.objects.assign_role(user=self.technical_admin_user, role=admin_role, assigned_by=test_actor())

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def get_url(self, person_id):
        return self.url_template.format(person_id=person_id)

    def test_anonymous_user_receives_401(self):
        response = self.client.get(self.get_url(self.business_person.id))
        self.assertEqual(response.status_code, 401)

    def test_authenticated_non_staff_user_receives_403(self):
        self.authenticate(self.non_staff_user)
        response = self.client.get(self.get_url(self.business_person.id))
        self.assertEqual(response.status_code, 403)

    def test_crm_admin_receives_200(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.business_person.id))
        self.assertEqual(response.status_code, 200)

    def test_crm_manager_receives_200(self):
        self.authenticate(self.manager_user)
        response = self.client.get(self.get_url(self.business_person.id))
        self.assertEqual(response.status_code, 200)

    def test_crm_viewer_receives_200(self):
        self.authenticate(self.viewer_user)
        response = self.client.get(self.get_url(self.business_person.id))
        self.assertEqual(response.status_code, 200)

    def test_business_person_with_membership_returns_200(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.business_person.id))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.business_membership.id)

    def test_business_person_without_membership_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.business_without_membership.id))
        self.assertEqual(response.status_code, 404)

    def test_archived_business_person_with_membership_is_still_readable(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.archived_business_person.id))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.archived_business_membership.id)

    def test_technical_person_returns_404_even_if_membership_exists(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.technical_person.id))
        self.assertEqual(response.status_code, 404)

    def test_technical_person_linked_to_crm_admin_returns_404(self):
        self.authenticate(self.technical_admin_user)
        response = self.client.get(self.get_url(self.technical_admin_user.person_id))

        self.assertEqual(response.status_code, 404)

    def test_membership_creation_rejects_technical_person(self):
        with self.assertRaises(ValidationError):
            Membership.objects.create(
                person=self.technical_person,
                status=Membership.Status.ACTIVE,
                joined_at=date(2024, 2, 1),
                membership_source=Membership.Source.STAFF,
            )

    def test_nonexistent_person_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(999999))
        self.assertEqual(response.status_code, 404)

    def test_response_returns_expected_membership_fields(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.business_person.id))

        self.assertEqual(
            set(response.data.keys()),
            {
                "id",
                "status",
                "joined_at",
                "ended_at",
                "membership_source",
                "created_at",
                "updated_at",
            },
        )

    def test_response_does_not_return_auth_or_staff_internals(self):
        self.authenticate(self.admin_user)
        response = self.client.get(self.get_url(self.business_person.id))

        self.assertNotIn("person", response.data)
        self.assertNotIn("user", response.data)
        self.assertNotIn("is_staff", response.data)
        self.assertNotIn("is_superuser", response.data)
        self.assertNotIn("staff_roles", response.data)


@override_settings(ROOT_URLCONF="config.urls")
class MakeMembershipApiTests(TestCase):
    def setUp(self):
        ensure_canonical_staff_roles()
        self.client = APIClient()
        self.client.raise_request_exception = False
        self.url_template = "/api/v1/people/{person_id}/membership/"

        self.non_staff_user = User.objects.create_user(
            email="nonstaff-make-member@example.com",
            password="testpass123",
            person_first_name="Non",
            person_last_name="Staff",
        )
        self.admin_user = User.objects.create_user(
            email="admin-make-member@example.com",
            password="testpass123",
            person_first_name="Admin",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.manager_user = User.objects.create_user(
            email="manager-make-member@example.com",
            password="testpass123",
            person_first_name="Manager",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer_user = User.objects.create_user(
            email="viewer-make-member@example.com",
            password="testpass123",
            person_first_name="Viewer",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.unrelated_person = Person.objects.create(first_name="Other", last_name="Target")

        admin_role = StaffRole.objects.get(code=StaffRole.CRM_ADMIN)
        manager_role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        viewer_role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        StaffRoleAssignment.objects.assign_role(user=self.admin_user, role=admin_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.manager_user, role=manager_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.viewer_user, role=viewer_role, assigned_by=test_actor())

        self.business_person = Person.objects.create(
            first_name="Amina",
            last_name="Zulu",
            primary_email="amina@example.com",
        )
        self.archived_business_person = Person.objects.create(
            first_name="Archived",
            last_name="Business",
            archived_at=timezone.now(),
        )
        self.technical_person = Person.objects.create(
            first_name="Root",
            last_name="Operator",
            record_type=Person.RecordType.TECHNICAL,
        )
        self.active_membership_person = Person.objects.create(
            first_name="Active",
            last_name="Member",
        )
        self.active_membership = Membership.objects.create(
            person=self.active_membership_person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 12),
            membership_source=Membership.Source.STAFF,
        )
        self.former_membership_person = Person.objects.create(
            first_name="Former",
            last_name="Member",
        )
        self.former_membership = Membership.objects.create(
            person=self.former_membership_person,
            status=Membership.Status.FORMER,
            joined_at=date(2020, 1, 15),
            ended_at=date(2024, 7, 15),
            membership_source=Membership.Source.OTHER,
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def get_url(self, person_id):
        return self.url_template.format(person_id=person_id)

    def test_anonymous_user_receives_401(self):
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 401)

    def test_authenticated_non_staff_user_receives_403(self):
        self.authenticate(self.non_staff_user)
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_crm_viewer_receives_403(self):
        self.authenticate(self.viewer_user)
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_CREATED).count(), 0)

    def test_crm_manager_can_make_member(self):
        self.authenticate(self.manager_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-08-30", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        membership = Membership.objects.get(person=self.business_person)
        self.assertEqual(membership.status, Membership.Status.ACTIVE)

    def test_crm_admin_can_make_member(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-08-30", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Membership.objects.filter(person=self.business_person).count(), 1)

    def test_successful_post_does_not_raise_transaction_management_error(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-08-30", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], "ACTIVE")

    def test_business_person_without_membership_creates_membership_once(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "WEBSITE_FORM"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        membership = Membership.objects.get(person=self.business_person)
        self.assertEqual(Membership.objects.filter(person=self.business_person).count(), 1)
        self.assertEqual(membership.person, self.business_person)
        self.assertEqual(membership.status, Membership.Status.ACTIVE)
        self.assertIsNone(membership.ended_at)
        self.assertEqual(membership.joined_at.isoformat(), "2024-04-12")
        self.assertEqual(membership.membership_source, Membership.Source.WEBSITE_FORM)

    def test_response_shape_matches_membership_read_contract(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(
            set(response.data.keys()),
            {"id", "status", "joined_at", "ended_at", "membership_source", "created_at", "updated_at"},
        )
        self.assertEqual(response.data["status"], "ACTIVE")
        self.assertIsNone(response.data["ended_at"])

    def test_user_is_not_created(self):
        self.authenticate(self.admin_user)
        self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertFalse(hasattr(self.business_person, "user"))

    def test_staff_role_assignments_are_not_changed(self):
        self.authenticate(self.admin_user)
        before_count = StaffRoleAssignment.objects.count()

        self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(StaffRoleAssignment.objects.count(), before_count)

    def test_missing_joined_at_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("joined_at", response.data)

    def test_invalid_joined_at_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "not-a-date", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("joined_at", response.data)

    def test_missing_membership_source_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("membership_source", response.data)

    def test_invalid_membership_source_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "IMPORT"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("membership_source", response.data)

    def test_client_cannot_control_status(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF", "status": "FORMER"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("status", response.data)

    def test_client_cannot_set_ended_at(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF", "ended_at": "2024-05-01"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("ended_at", response.data)

    def test_client_cannot_assign_another_person(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF", "person": self.unrelated_person.id},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("person", response.data)

    def test_active_membership_returns_409(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.active_membership_person.id),
            data={"joined_at": "2025-01-01", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 409)
        self.active_membership.refresh_from_db()
        self.assertEqual(self.active_membership.joined_at.isoformat(), "2024-04-12")

    def test_former_membership_returns_409(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.former_membership_person.id),
            data={"joined_at": "2025-01-01", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 409)
        self.former_membership.refresh_from_db()
        self.assertEqual(self.former_membership.status, Membership.Status.FORMER)
        self.assertEqual(self.former_membership.ended_at.isoformat(), "2024-07-15")

    def test_technical_person_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.technical_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)

    def test_nonexistent_person_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(999999),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)

    def test_archived_business_person_returns_409(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.archived_business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(Membership.objects.filter(person=self.archived_business_person).exists())

    def test_duplicate_creation_path_returns_controlled_conflict(self):
        self.authenticate(self.admin_user)
        first_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )
        second_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 409)
        self.assertEqual(Membership.objects.filter(person=self.business_person).count(), 1)

    def test_overview_reflects_active_member_after_make_member(self):
        self.authenticate(self.admin_user)
        create_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(create_response.status_code, 201)

        overview_response = self.client.get(f"/api/v1/people/{self.business_person.id}/overview/")
        self.assertEqual(overview_response.status_code, 200)
        self.assertEqual(overview_response.data["relationship"]["type"], "ACTIVE_MEMBER")
        self.assertEqual(overview_response.data["relationship"]["label"], "Active Member")
        self.assertIsNotNone(overview_response.data["membership"])

    def test_successful_make_member_creates_membership_created_audit_event(self):
        self.authenticate(self.admin_user)

        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        membership = Membership.objects.get(person=self.business_person)
        event = AuditEvent.objects.get(action=AuditEvent.Action.MEMBERSHIP_CREATED)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(event.actor_user, self.admin_user)
        self.assertEqual(event.entity_type, "Membership")
        self.assertEqual(event.entity_id, str(membership.id))
        self.assertEqual(event.metadata, {"person_id": str(self.business_person.id)})
        self.assertEqual(
            event.changes,
            {
                "status": {"from": None, "to": Membership.Status.ACTIVE},
                "joined_at": {"from": None, "to": "2024-04-12"},
                "membership_source": {"from": None, "to": Membership.Source.STAFF},
            },
        )
        self.assertNotIn("primary_email", event.metadata)
        self.assertNotIn("person", event.changes)

    def test_make_member_conflicts_and_validation_create_no_membership_created_audit_event(self):
        self.authenticate(self.admin_user)

        duplicate_response = self.client.post(
            self.get_url(self.active_membership_person.id),
            data={"joined_at": "2025-01-01", "membership_source": "STAFF"},
            format="json",
        )
        archived_response = self.client.post(
            self.get_url(self.archived_business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )
        invalid_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "not-a-date", "membership_source": "STAFF"},
            format="json",
        )
        technical_response = self.client.post(
            self.get_url(self.technical_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(duplicate_response.status_code, 409)
        self.assertEqual(archived_response.status_code, 409)
        self.assertEqual(invalid_response.status_code, 400)
        self.assertEqual(technical_response.status_code, 404)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_CREATED).count(), 0)

    def test_viewer_make_member_creates_no_membership_created_audit_event(self):
        self.authenticate(self.viewer_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_CREATED).count(), 0)

    def test_make_member_rolls_back_when_audit_write_fails(self):
        self.authenticate(self.admin_user)

        with mock.patch("memberships.views.record_audit_event", side_effect=RuntimeError("audit down")):
            response = self.client.post(
                self.get_url(self.business_person.id),
                data={"joined_at": "2024-04-12", "membership_source": "STAFF"},
                format="json",
            )

        self.assertEqual(response.status_code, 500)
        self.assertFalse(Membership.objects.filter(person=self.business_person).exists())
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_CREATED).count(), 0)


@override_settings(ROOT_URLCONF="config.urls")
class EndMembershipApiTests(TestCase):
    def setUp(self):
        ensure_canonical_staff_roles()
        self.client = APIClient()
        self.client.raise_request_exception = False
        self.url_template = "/api/v1/people/{person_id}/membership/end/"

        self.non_staff_user = User.objects.create_user(
            email="nonstaff-end-member@example.com",
            password="testpass123",
            person_first_name="Non",
            person_last_name="Staff",
        )
        self.admin_user = User.objects.create_user(
            email="admin-end-member@example.com",
            password="testpass123",
            person_first_name="Admin",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.manager_user = User.objects.create_user(
            email="manager-end-member@example.com",
            password="testpass123",
            person_first_name="Manager",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer_user = User.objects.create_user(
            email="viewer-end-member@example.com",
            password="testpass123",
            person_first_name="Viewer",
            person_last_name="User",
            person_record_type=Person.RecordType.STAFF,
        )
        self.linked_user = User.objects.create_user(
            email="linked-member@example.com",
            password="testpass123",
            person_first_name="Linked",
            person_last_name="Member",
        )

        admin_role = StaffRole.objects.get(code=StaffRole.CRM_ADMIN)
        manager_role = StaffRole.objects.get(code=StaffRole.CRM_MANAGER)
        viewer_role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        StaffRoleAssignment.objects.assign_role(user=self.admin_user, role=admin_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.manager_user, role=manager_role, assigned_by=test_actor())
        StaffRoleAssignment.objects.assign_role(user=self.viewer_user, role=viewer_role, assigned_by=test_actor())

        self.business_person = Person.objects.create(
            first_name="Amina",
            last_name="Zulu",
            primary_email="amina@example.com",
        )
        self.active_membership = Membership.objects.create(
            person=self.business_person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 12),
            membership_source=Membership.Source.STAFF,
        )
        self.archived_business_person = Person.objects.create(
            first_name="Archived",
            last_name="Business",
            archived_at=timezone.now(),
        )
        self.archived_active_membership = Membership.objects.create(
            person=self.archived_business_person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 4, 12),
            membership_source=Membership.Source.STAFF,
        )
        self.business_without_membership = Person.objects.create(
            first_name="Contact",
            last_name="Only",
        )
        self.former_person = Person.objects.create(
            first_name="Former",
            last_name="Member",
        )
        self.former_membership = Membership.objects.create(
            person=self.former_person,
            status=Membership.Status.FORMER,
            joined_at=date(2020, 1, 15),
            ended_at=date(2024, 7, 15),
            membership_source=Membership.Source.OTHER,
        )
        self.technical_person = Person.objects.create(
            first_name="Root",
            last_name="Operator",
            record_type=Person.RecordType.TECHNICAL,
        )
        self.linked_membership = Membership.objects.create(
            person=self.linked_user.person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2024, 5, 1),
            membership_source=Membership.Source.WEBSITE_FORM,
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def get_url(self, person_id):
        return self.url_template.format(person_id=person_id)

    def test_anonymous_user_receives_401(self):
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 401)

    def test_authenticated_non_staff_user_receives_403(self):
        self.authenticate(self.non_staff_user)
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_crm_viewer_receives_403(self):
        self.authenticate(self.viewer_user)
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_ENDED).count(), 0)

    def test_crm_manager_can_end_membership(self):
        self.authenticate(self.manager_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

    def test_crm_admin_can_end_membership(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

    def test_active_membership_transitions_to_former(self):
        self.authenticate(self.admin_user)
        original_id = self.active_membership.id
        original_joined_at = self.active_membership.joined_at
        original_source = self.active_membership.membership_source
        original_person_name = (self.business_person.first_name, self.business_person.last_name)
        original_user_count = User.objects.count()
        original_assignment_count = StaffRoleAssignment.objects.count()

        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.active_membership.refresh_from_db()
        self.business_person.refresh_from_db()
        self.assertEqual(self.active_membership.id, original_id)
        self.assertEqual(self.active_membership.status, Membership.Status.FORMER)
        self.assertEqual(self.active_membership.ended_at.isoformat(), "2026-08-30")
        self.assertEqual(self.active_membership.joined_at, original_joined_at)
        self.assertEqual(self.active_membership.membership_source, original_source)
        self.assertEqual((self.business_person.first_name, self.business_person.last_name), original_person_name)
        self.assertEqual(User.objects.count(), original_user_count)
        self.assertEqual(StaffRoleAssignment.objects.count(), original_assignment_count)
        self.assertEqual(
            set(response.data.keys()),
            {"id", "status", "joined_at", "ended_at", "membership_source", "created_at", "updated_at"},
        )

    def test_missing_ended_at_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(self.get_url(self.business_person.id), data={}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("ended_at", response.data)

    def test_invalid_ended_at_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "not-a-date"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("ended_at", response.data)

    def test_ended_at_before_joined_at_returns_400(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2024-04-11"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("ended_at", response.data)

    def test_client_cannot_control_status(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30", "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("status", response.data)

    def test_client_cannot_change_joined_at(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30", "joined_at": "2020-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("joined_at", response.data)

    def test_client_cannot_change_membership_source(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30", "membership_source": "OTHER"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("membership_source", response.data)

    def test_client_cannot_assign_person(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30", "person": self.former_person.id},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("person", response.data)

    def test_unknown_fields_are_rejected(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30", "unexpected": "value"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("unexpected", response.data)

    def test_no_membership_returns_409(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_without_membership.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)

    def test_already_former_returns_409_and_preserves_ended_at(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.former_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.former_membership.refresh_from_db()
        self.assertEqual(self.former_membership.ended_at.isoformat(), "2024-07-15")

    def test_archived_business_person_returns_409(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.archived_business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.archived_active_membership.refresh_from_db()
        self.assertEqual(self.archived_active_membership.status, Membership.Status.ACTIVE)

    def test_technical_person_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.technical_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_nonexistent_person_returns_404(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(999999),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_end_membership_uses_select_for_update_inside_transaction(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "FORMER")

    def test_repeated_end_returns_controlled_conflict(self):
        self.authenticate(self.admin_user)
        first_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        second_response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-31"},
            format="json",
        )
        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 409)
        self.active_membership.refresh_from_db()
        self.assertEqual(self.active_membership.ended_at.isoformat(), "2026-08-30")

    def test_overview_reflects_former_member_after_end_membership(self):
        self.authenticate(self.admin_user)
        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

        overview_response = self.client.get(f"/api/v1/people/{self.business_person.id}/overview/")
        self.assertEqual(overview_response.status_code, 200)
        self.assertEqual(overview_response.data["relationship"]["type"], "FORMER_MEMBER")
        self.assertEqual(overview_response.data["relationship"]["label"], "Former Member")
        self.assertEqual(overview_response.data["membership"]["status"], "FORMER")
        self.assertEqual(overview_response.data["membership"]["ended_at"], "2026-08-30")

    def test_successful_end_membership_creates_membership_ended_audit_event(self):
        self.authenticate(self.admin_user)

        response = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )

        event = AuditEvent.objects.get(action=AuditEvent.Action.MEMBERSHIP_ENDED)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(event.actor_user, self.admin_user)
        self.assertEqual(event.entity_type, "Membership")
        self.assertEqual(event.entity_id, str(self.active_membership.id))
        self.assertEqual(event.metadata, {"person_id": str(self.business_person.id)})
        self.assertEqual(
            event.changes,
            {
                "status": {"from": Membership.Status.ACTIVE, "to": Membership.Status.FORMER},
                "ended_at": {"from": None, "to": "2026-08-30"},
            },
        )
        self.assertNotIn("joined_at", event.changes)
        self.assertNotIn("membership_source", event.changes)

    def test_end_membership_failures_create_no_membership_ended_audit_event(self):
        self.authenticate(self.admin_user)

        already_former = self.client.post(
            self.get_url(self.former_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )
        invalid_date = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2024-04-11"},
            format="json",
        )
        archived = self.client.post(
            self.get_url(self.archived_business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )

        self.authenticate(self.viewer_user)
        viewer = self.client.post(
            self.get_url(self.business_person.id),
            data={"ended_at": "2026-08-30"},
            format="json",
        )

        self.assertEqual(already_former.status_code, 409)
        self.assertEqual(invalid_date.status_code, 400)
        self.assertEqual(archived.status_code, 409)
        self.assertEqual(viewer.status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_ENDED).count(), 0)

    def test_end_membership_rolls_back_when_audit_write_fails(self):
        self.authenticate(self.admin_user)

        with mock.patch("memberships.services.record_audit_event", side_effect=RuntimeError("audit down")):
            response = self.client.post(
                self.get_url(self.business_person.id),
                data={"ended_at": "2026-08-30"},
                format="json",
            )

        self.active_membership.refresh_from_db()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.active_membership.status, Membership.Status.ACTIVE)
        self.assertIsNone(self.active_membership.ended_at)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.Action.MEMBERSHIP_ENDED).count(), 0)
