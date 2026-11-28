from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from people.models import Person
from staff_access.models import CapabilityDefinition, StaffCapabilityAssignment, StaffCapabilityRestriction, StaffRole, StaffRoleAssignment
from staff_access.permissions import get_effective_capability_codes_for_user, get_privacy_capability_projection


class PrivacyProjectionTests(TestCase):
    def setUp(self):
        self.actor = User.objects.create_superuser(
            email="projection-actor@example.invalid",
            password="Strong-password-123!",
            person_first_name="Projection",
            person_last_name="Actor",
        )
        self.target = User.objects.create_user(
            email="projection-target@example.invalid",
            password="Strong-password-123!",
            person_first_name="Projection",
            person_last_name="Target",
            person_record_type=Person.RecordType.STAFF,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.target,
            role=StaffRole.CRM_MANAGER,
            assigned_by=self.actor,
        )

    def test_projection_distinguishes_effective_grant_and_restriction(self):
        contact = CapabilityDefinition.objects.get(code=CapabilityDefinition.PERSON_CONTACT_READ)
        export = CapabilityDefinition.objects.get(code=CapabilityDefinition.PERSON_EXPORT)
        StaffCapabilityAssignment.objects.create(user=self.target, capability=contact, granted_by=self.actor)
        StaffCapabilityAssignment.objects.create(
            user=self.target,
            capability=export,
            state=StaffCapabilityAssignment.State.SUSPENDED,
            granted_by=self.actor,
        )
        StaffCapabilityRestriction.objects.create(user=self.target, capability=contact, restricted_by=self.actor)

        projection = get_privacy_capability_projection(self.target)
        rows = {row["code"]: row for row in projection["capabilities"]}
        self.assertFalse(rows[contact.code]["effective"])
        self.assertTrue(rows[contact.code]["individual_restriction_active"])
        self.assertEqual(rows[export.code]["individual_grant_state"], StaffCapabilityAssignment.State.SUSPENDED)
        self.assertFalse(rows[export.code]["effective"])

    def test_disabled_account_has_no_effective_privacy_permissions(self):
        self.target.is_active = False
        self.target.account_lifecycle_state = User.AccountLifecycleState.DISABLED
        self.target.save(update_fields=["is_active", "account_lifecycle_state"])
        self.assertEqual(get_effective_capability_codes_for_user(self.target), set())
        self.assertFalse(get_privacy_capability_projection(self.target)["eligible"])

    def test_archived_superuser_does_not_use_privacy_bypass(self):
        self.actor.person.archived_at = timezone.now()
        self.actor.person.save(update_fields=["archived_at"])
        self.assertEqual(get_effective_capability_codes_for_user(self.actor), set())

    def test_projection_exposes_narrow_superuser_access_presentation_state(self):
        self.assertEqual(
            get_privacy_capability_projection(self.target)["superuser_access_state"],
            "NOT_APPLICABLE",
        )
        self.assertEqual(
            get_privacy_capability_projection(self.actor)["superuser_access_state"],
            "ELIGIBLE",
        )

        self.actor.account_lifecycle_state = User.AccountLifecycleState.DISABLED
        self.actor.is_active = False
        self.actor.save(update_fields=["account_lifecycle_state", "is_active"])
        self.assertEqual(
            get_privacy_capability_projection(self.actor)["superuser_access_state"],
            "INELIGIBLE",
        )

    def test_archived_staff_and_pending_activation_are_ineligible(self):
        self.target.person.archived_at = timezone.now()
        self.target.person.save(update_fields=["archived_at"])
        self.assertFalse(get_privacy_capability_projection(self.target)["eligible"])

        self.target.person.archived_at = None
        self.target.person.save(update_fields=["archived_at"])
        self.target.account_lifecycle_state = User.AccountLifecycleState.PENDING_ACTIVATION
        self.target.save(update_fields=["account_lifecycle_state"])
        self.assertFalse(get_privacy_capability_projection(self.target)["eligible"])
