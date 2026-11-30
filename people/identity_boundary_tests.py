from datetime import date

from django.contrib.admin.sites import AdminSite
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase
from types import SimpleNamespace
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from memberships.models import Membership
from people.admin import PersonAdmin
from people.models import Person
from staff_access.models import StaffRole, StaffRoleAssignment
from config.test_utils import test_actor
from people.services import correct_person_classification, validate_person_classification_transition
from community.services import is_community_eligible_user
from staff_access.permissions import get_active_staff_role_codes_for_user


class IdentityBoundaryTests(TestCase):
    def setUp(self):
        for code, name in StaffRole.CANONICAL_ROLES:
            StaffRole.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "family": StaffRole.CRM_ROLE_FAMILY,
                    "is_active": True,
                },
            )

    def test_new_people_default_to_community(self):
        person = Person.objects.create(first_name="New", last_name="Member")
        self.assertEqual(person.record_type, Person.RecordType.COMMUNITY)

    def test_staff_and_technical_people_cannot_have_memberships(self):
        for record_type in (Person.RecordType.STAFF, Person.RecordType.TECHNICAL):
            person = Person.objects.create(
                first_name="Restricted",
                last_name=record_type.value,
                record_type=record_type,
            )
            with self.assertRaises(ValidationError):
                Membership.objects.create(
                    person=person,
                    status=Membership.Status.ACTIVE,
                    joined_at=date(2026, 1, 1),
                    membership_source=Membership.Source.STAFF,
                )

    def test_community_user_cannot_receive_staff_role(self):
        user = User.objects.create_user(
            email="community@example.com",
            password="testpass123",
            person_first_name="Community",
            person_last_name="User",
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        with self.assertRaises(ValidationError):
            StaffRoleAssignment.objects.assign_role(user=user, role=role, assigned_by=test_actor())

    def test_active_superuser_can_change_classification_in_person_admin_and_audit_it(self):
        admin_user = User.objects.create_superuser(
            email="admin@example.com",
            password="testpass123",
            person_first_name="Admin",
            person_last_name="User",
        )
        person = Person.objects.create(first_name="Community", last_name="Person")
        person.record_type = Person.RecordType.TECHNICAL
        request = RequestFactory().get("/admin/people/person/")
        request.user = admin_user
        PersonAdmin(Person, AdminSite()).save_model(
            request,
            person,
            form=SimpleNamespace(cleaned_data={"classification_reason": "Approved technical identity correction."}),
            change=True,
        )
        person.refresh_from_db()
        self.assertEqual(person.record_type, Person.RecordType.TECHNICAL)
        event = AuditEvent.objects.get(entity_type="Person", entity_id=str(person.pk))
        self.assertEqual(event.actor_user_id, admin_user.pk)
        self.assertEqual(event.changes["record_type"], {"from": "COMMUNITY", "to": "TECHNICAL"})
        self.assertTrue(event.metadata["superuser_authority"])
        self.assertEqual(event.metadata["outcome"], "APPLIED")

    def test_non_superuser_cannot_change_classification_in_person_admin(self):
        admin_user = User.objects.create_user(
            email="ordinary-admin@example.com",
            password="testpass123",
            person_first_name="Ordinary",
            person_last_name="Admin",
            is_staff=True,
        )
        person = Person.objects.create(first_name="Community", last_name="Person")
        person.record_type = Person.RecordType.TECHNICAL
        request = RequestFactory().get("/admin/people/person/")
        request.user = admin_user
        with self.assertRaises(PermissionDenied):
            PersonAdmin(Person, AdminSite()).save_model(
                request,
                person,
                form=SimpleNamespace(cleaned_data={"classification_reason": "Attempted change."}),
                change=True,
            )
        person.refresh_from_db()
        self.assertEqual(person.record_type, Person.RecordType.COMMUNITY)
        client = APIClient()
        client.force_authenticate(admin_user)
        response = client.post(
            f"/api/v1/people/{person.pk}/classification/",
            {"record_type": Person.RecordType.TECHNICAL.value, "reason": "Attempted API change."},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_active_superuser_cannot_change_classification_through_api(self):
        admin_user = User.objects.create_superuser(
            email="api-admin@example.com",
            password="testpass123",
            person_first_name="API",
            person_last_name="Admin",
        )
        person = Person.objects.create(first_name="Community", last_name="Person")
        client = APIClient()
        client.force_authenticate(admin_user)

        response = client.post(
            f"/api/v1/people/{person.pk}/classification/",
            {"record_type": Person.RecordType.TECHNICAL.value, "reason": "Attempted API change."},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        person.refresh_from_db()
        self.assertEqual(person.record_type, Person.RecordType.COMMUNITY)
        self.assertFalse(
            AuditEvent.objects.filter(
                entity_type="Person",
                entity_id=str(person.pk),
                changes__record_type__isnull=False,
            ).exists()
        )

    def test_non_superuser_cannot_convert_community_identity_into_staff(self):
        actor = User.objects.create_user(
            email="classification-admin@example.com",
            password="testpass123",
            person=Person.objects.create(
                first_name="Classification", last_name="Admin", record_type=Person.RecordType.STAFF,
            ),
        )
        StaffRoleAssignment.objects.assign_role(
            user=actor,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=test_actor(),
        )
        target = User.objects.create_user(
            email="target@example.com",
            password="testpass123",
            person_first_name="Target",
            person_last_name="Person",
        )
        previous_auth_version = target.auth_version

        with self.assertRaises(PermissionError):
            correct_person_classification(
                person_id=target.person_id,
                target_record_type=Person.RecordType.STAFF.value,
                actor_user=actor,
                reason="Verified separate Staff identity.",
            )
        target.refresh_from_db()
        self.assertEqual(target.person.record_type, Person.RecordType.COMMUNITY)
        self.assertEqual(target.auth_version, previous_auth_version)

    def test_classification_correction_allows_explicit_domain_changes(self):
        actor = User.objects.create_user(
            email="boundary-admin@example.com",
            password="testpass123",
            person=Person.objects.create(
                first_name="Boundary", last_name="Admin", record_type=Person.RecordType.STAFF,
            ),
            is_staff=True,
            is_superuser=True,
        )
        StaffRoleAssignment.objects.assign_role(
            user=actor,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=test_actor(),
        )
        community = Person.objects.create(first_name="Community", last_name="Identity")
        staff = Person.objects.create(
            first_name="Staff", last_name="Identity", record_type=Person.RecordType.STAFF,
        )

        correct_person_classification(
            person_id=community.pk,
            target_record_type=Person.RecordType.STAFF.value,
            actor_user=actor,
            reason="Boundary test",
        )
        correct_person_classification(
            person_id=staff.pk,
            target_record_type=Person.RecordType.COMMUNITY.value,
            actor_user=actor,
            reason="Boundary test",
        )
        community.refresh_from_db()
        staff.refresh_from_db()
        self.assertEqual(community.record_type, Person.RecordType.STAFF.value)
        self.assertEqual(staff.record_type, Person.RecordType.COMMUNITY.value)

    def test_classification_correction_allows_technical_transitions(self):
        validate_person_classification_transition(
            previous_type=Person.RecordType.COMMUNITY.value,
            target_type=Person.RecordType.TECHNICAL.value,
        )
        validate_person_classification_transition(
            previous_type=Person.RecordType.STAFF.value,
            target_type=Person.RecordType.TECHNICAL.value,
        )

    def test_classification_change_updates_effective_staff_eligibility_without_assigning_roles(self):
        actor = User.objects.create_superuser(
            email="eligibility-admin@example.com",
            password="testpass123",
            person_first_name="Eligibility",
            person_last_name="Admin",
        )
        target = User.objects.create_user(
            email="classification-target@example.com",
            password="testpass123",
            person=Person.objects.create(
                first_name="Classification", last_name="Target", record_type=Person.RecordType.TECHNICAL,
            ),
        )
        role = StaffRole.objects.get(code=StaffRole.CRM_VIEWER)
        assignment = StaffRoleAssignment.objects.create(
            user=target,
            role=role,
            role_family=StaffRole.CRM_ROLE_FAMILY,
            is_active=True,
            assigned_by=actor,
        )

        self.assertEqual(get_active_staff_role_codes_for_user(target), [])
        initial_auth_version = target.auth_version
        correct_person_classification(
            person_id=target.person_id,
            target_record_type=Person.RecordType.STAFF.value,
            actor_user=actor,
            reason="Restore the verified Staff identity classification.",
        )
        target.refresh_from_db()
        self.assertEqual(get_active_staff_role_codes_for_user(target), [StaffRole.CRM_VIEWER])
        self.assertEqual(StaffRoleAssignment.objects.get(pk=assignment.pk).is_active, True)
        self.assertGreater(target.auth_version, initial_auth_version)

        correct_person_classification(
            person_id=target.person_id,
            target_record_type=Person.RecordType.TECHNICAL.value,
            actor_user=actor,
            reason="Return the identity to its technical classification.",
        )
        target.refresh_from_db()
        self.assertEqual(get_active_staff_role_codes_for_user(target), [])
        self.assertTrue(StaffRoleAssignment.objects.filter(pk=assignment.pk, is_active=True).exists())

    def test_technical_identity_can_still_be_corrected_into_a_domain_identity(self):
        actor = User.objects.create_user(
            email="technical-correction-admin@example.com",
            password="testpass123",
            person=Person.objects.create(
                first_name="Technical", last_name="Correction Admin",
                record_type=Person.RecordType.STAFF,
            ),
            is_staff=True,
            is_superuser=True,
        )
        StaffRoleAssignment.objects.assign_role(
            user=actor,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=test_actor(),
        )
        technical_community = Person.objects.create(
            first_name="Technical", last_name="Community",
            record_type=Person.RecordType.TECHNICAL,
        )
        technical_staff = Person.objects.create(
            first_name="Technical", last_name="Staff",
            record_type=Person.RecordType.TECHNICAL,
        )

        corrected_community = correct_person_classification(
            person_id=technical_community.pk,
            target_record_type=Person.RecordType.COMMUNITY.value,
            actor_user=actor,
            reason="Approved technical identity correction.",
        )
        corrected_staff = correct_person_classification(
            person_id=technical_staff.pk,
            target_record_type=Person.RecordType.STAFF.value,
            actor_user=actor,
            reason="Approved technical identity correction.",
        )

        self.assertEqual(corrected_community.record_type, Person.RecordType.COMMUNITY.value)
        self.assertEqual(corrected_staff.record_type, Person.RecordType.STAFF.value)

    def test_community_authorization_rejects_protected_staff_authorized_account(self):
        person = Person.objects.create(first_name="Protected", last_name="Member")
        user = User.objects.create_user(
            email="protected-member@example.com",
            password="testpass123",
            person=person,
            is_staff=True,
        )
        Membership.objects.create(
            person=person,
            status=Membership.Status.ACTIVE,
            joined_at=date(2026, 1, 1),
            membership_source=Membership.Source.COMMUNITY_PLATFORM,
        )

        self.assertFalse(is_community_eligible_user(user))
