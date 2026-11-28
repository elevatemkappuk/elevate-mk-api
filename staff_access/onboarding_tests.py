from types import SimpleNamespace

from django.test import TestCase

from accounts.models import User
from people.models import Person
from staff_access.models import StaffAdministratorProposal, StaffInvitation, StaffRole
from notifications.models import TransactionalEmailJob
from staff_access.onboarding import submit_onboarding_request, validate_onboarding_request
from staff_access.services import inspect_staff_invitation, _invitation_token_hash, redeem_staff_invitation


class StaffOnboardingValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_superuser(
            email="onboarding-admin@example.com",
            password="Strong-password-123!",
            person=Person.objects.create(first_name="Onboarding", last_name="Admin", record_type=Person.RecordType.STAFF),
        )
        cls.person = Person.objects.create(
            first_name="Existing", last_name="Person", primary_email="existing@example.com", record_type=Person.RecordType.STAFF,
        )
        cls.request = SimpleNamespace(user=cls.actor, headers={}, META={})

    def test_existing_person_identifier_cannot_bypass_new_identity_creation(self):
        with self.assertRaisesMessage(Exception, "Existing Person selection is not supported"):
            validate_onboarding_request(
                attrs={"person_id": self.person.pk, "role_code": StaffRole.CRM_VIEWER, "reason": "Boundary test"},
                request=self.request,
            )

    def test_submission_rejects_existing_person_identifier(self):
        with self.assertRaisesMessage(Exception, "Existing Person selection is not supported"):
            submit_onboarding_request(
                attrs={"person_id": self.person.pk, "first_name": "Bypass", "last_name": "Attempt", "email": "bypass@example.com", "role_code": StaffRole.CRM_VIEWER, "reason": "Boundary test"},
                actor_user=self.actor,
                request=self.request,
            )

    def test_staff_duplicate_detection_is_domain_specific(self):
        Person.objects.create(
            first_name="Existing", last_name="Staff", primary_email="staff-duplicate@example.com",
            mobile="07911112222", record_type=Person.RecordType.STAFF,
        )
        response = validate_onboarding_request(
            attrs={
                "first_name": "New", "last_name": "Staff", "email": "staff-duplicate@example.com",
                "mobile": "07911112222",
                "role_code": StaffRole.CRM_VIEWER, "reason": "Duplicate review",
            },
            request=self.request,
        )
        self.assertFalse(response["eligible"])
        self.assertEqual(response["conflict"]["code"], "IDENTITY_COLLISION")

    def test_community_identity_signals_do_not_block_new_staff_identity(self):
        Person.objects.create(
            first_name="Shared", last_name="Identity", primary_email="shared-contact@example.com",
            mobile="07911113333", record_type=Person.RecordType.COMMUNITY,
        )
        response = validate_onboarding_request(
            attrs={
                "first_name": "Shared", "last_name": "Identity", "email": "shared-contact@example.com",
                "mobile": "07911113333",
                "role_code": StaffRole.CRM_VIEWER, "reason": "Separate Staff identity",
            },
            request=self.request,
        )
        self.assertTrue(response["eligible"])

    def test_new_person_validation_does_not_create_records(self):
        before_people = Person.objects.count()
        before_users = User.objects.count()
        response = validate_onboarding_request(
            attrs={
                "first_name": "New", "last_name": "Staff", "email": "new-person@example.com",
                "mobile": "", "role_code": StaffRole.CRM_MANAGER,
                "reason": "New operational role",
            },
            request=self.request,
        )
        self.assertTrue(response["eligible"])
        self.assertFalse(response["submission_available"])
        self.assertEqual(Person.objects.count(), before_people)
        self.assertEqual(User.objects.count(), before_users)

    def test_submission_creates_pending_identity_invitation_and_email_job(self):
        before_people = Person.objects.count()
        invitation = submit_onboarding_request(
            attrs={
                "first_name": "New", "last_name": "Staff", "email": "new-person@example.com",
                "mobile": "", "role_code": StaffRole.CRM_MANAGER,
                "reason": "Approved operational staffing",
            },
            actor_user=self.actor,
            request=self.request,
        )
        self.assertEqual(Person.objects.count(), before_people + 1)
        self.assertEqual(invitation.target_user.person.record_type, Person.RecordType.STAFF)
        self.assertEqual(invitation.target_user.email, invitation.target_user.person.primary_email)
        self.assertEqual(invitation.target_user.person.user.pk, invitation.target_user.pk)
        self.assertEqual(invitation.target_user.account_lifecycle_state, User.AccountLifecycleState.PENDING_ACTIVATION)
        self.assertFalse(invitation.target_user.has_usable_password())
        self.assertEqual(TransactionalEmailJob.objects.get(staff_invitation=invitation).status, TransactionalEmailJob.Status.PENDING)
        self.assertEqual(StaffInvitation.objects.filter(target_user=invitation.target_user, accepted_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True).count(), 1)

    def test_administrator_submission_creates_pending_governance_proposal_without_invitation(self):
        proposal = submit_onboarding_request(
            attrs={"first_name": "Admin", "last_name": "Candidate", "email": "admin-candidate@example.com", "role_code": StaffRole.CRM_ADMIN, "reason": "Admin staffing"},
            actor_user=self.actor,
            request=self.request,
        )
        self.assertIsInstance(proposal, StaffAdministratorProposal)
        self.assertEqual(proposal.status, StaffAdministratorProposal.Status.PENDING)
        self.assertFalse(StaffInvitation.objects.filter(target_user=proposal.target_user).exists())
        self.assertFalse(TransactionalEmailJob.objects.filter(staff_invitation__target_user=proposal.target_user).exists())

    def test_viewer_onboarding_does_not_require_an_optional_reason(self):
        invitation = submit_onboarding_request(
            attrs={"first_name": "Viewer", "last_name": "Without Reason", "email": "viewer-no-reason@example.com", "role_code": StaffRole.CRM_VIEWER},
            actor_user=self.actor,
            request=self.request,
        )
        self.assertEqual(invitation.reason, "")

    def test_administrator_onboarding_requires_a_reason(self):
        with self.assertRaisesMessage(Exception, "Administrator onboarding reason is required"):
            submit_onboarding_request(
                attrs={"first_name": "Admin", "last_name": "Without Reason", "email": "admin-no-reason@example.com", "role_code": StaffRole.CRM_ADMIN},
                actor_user=self.actor,
                request=self.request,
            )

    def test_submission_contract_rejects_conflicting_email_fields(self):
        from staff_access.serializers import StaffOnboardingSubmissionSerializer

        serializer = StaffOnboardingSubmissionSerializer(data={
            "first_name": "Conflict", "last_name": "Email", "email": "one@example.com",
            "primary_email": "two@example.com", "role_code": StaffRole.CRM_VIEWER, "reason": "Contract boundary",
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("primary_email", serializer.errors)

    def test_invitation_inspection_does_not_consume_digest(self):
        invitation = submit_onboarding_request(
            attrs={"first_name": "Another", "last_name": "Staff", "email": "another-staff@example.com", "role_code": StaffRole.CRM_VIEWER, "reason": "Prepare staff access"},
            actor_user=self.actor, request=self.request,
        )
        raw_token = "inspection-token-value-123456789"
        invitation.token_hash = _invitation_token_hash(raw_token)
        invitation.save(update_fields=["token_hash"])
        result = inspect_staff_invitation(public_id=invitation.public_id, raw_token=raw_token)
        self.assertTrue(result["usable"])
        self.assertEqual(result["display_name"], "Another Staff")
        self.assertEqual(result["role_code"], StaffRole.CRM_VIEWER)
        invitation.refresh_from_db()
        self.assertEqual(invitation.token_hash, _invitation_token_hash(raw_token))

    def test_active_existing_user_must_authenticate_as_exact_target(self):
        invitation = submit_onboarding_request(
            attrs={"first_name": "Another", "last_name": "Staff", "email": "another-staff@example.com", "role_code": StaffRole.CRM_VIEWER, "reason": "Prepare staff access"},
            actor_user=self.actor, request=self.request,
        )
        raw_token = "active-account-token-value-123456"
        invitation.token_hash = _invitation_token_hash(raw_token)
        invitation.save(update_fields=["token_hash"])
        with self.assertRaises(Exception):
            redeem_staff_invitation(public_id=invitation.public_id, raw_token=raw_token, authenticated_user=self.actor)
