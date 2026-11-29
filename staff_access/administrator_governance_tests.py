from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditEvent
from config.test_utils import test_actor
from people.models import Person
from notifications.models import TransactionalEmailJob
from staff_access.administrator_governance import (
    approve_administrator_proposal,
    create_administrator_proposal,
    resolve_administrator_proposal,
    consume_administrator_proposal,
    can_propose_existing_administrator,
)
from staff_access.models import (
    StaffAdministratorProposal,
    StaffInvitation,
    StaffRole,
    StaffRoleAssignment,
)


class AdministratorProposalTests(TestCase):
    def user(self, email, *, active=True, superuser=False):
        user = (
            User.objects.create_superuser(email=email, password="testpass123", person_first_name="Test", person_last_name="User")
            if superuser
            else User.objects.create_user(
                email=email,
                password="testpass123",
                person_first_name="Test",
                person_last_name="User",
                person_record_type=Person.RecordType.STAFF,
            )
        )
        if not active:
            user.is_active = False
            user.save(update_fields=["is_active"])
        return user

    def setUp(self):
        self.client = APIClient()
        self.bootstrap = test_actor()
        self.proposer = self.user("proposal-admin@example.com")
        self.approver = self.user("approval-admin@example.com")
        self.target = self.user("promotion-target@example.com")
        self.onboard_target = self.user("onboard-target@example.com", active=False)
        self.onboard_target.account_lifecycle_state = User.AccountLifecycleState.PENDING_ACTIVATION
        self.onboard_target.save(update_fields=["account_lifecycle_state"])
        StaffRoleAssignment.objects.assign_role(
            user=self.proposer, role=StaffRole.CRM_ADMIN, assigned_by=self.bootstrap
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.approver, role=StaffRole.CRM_ADMIN, assigned_by=self.bootstrap
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.target, role=StaffRole.CRM_MANAGER, assigned_by=self.bootstrap
        )

    def test_staff_detail_returns_complete_contract_and_promotion_eligibility(self):
        self.client.force_authenticate(self.proposer)
        response = self.client.get(f"/api/v1/staff/directory/{self.target.pk}/")

        self.assertEqual(response.status_code, 200, response.data)
        for field in (
            "person", "role_assignments", "invitations", "administrator_proposals",
            "email_change_requests", "can_propose_administrator_promotion", "can_change_role",
            "can_deactivate", "can_reactivate", "can_disable_account", "can_enable_account",
            "can_send_password_reset", "can_change_login_email", "privacy_summary",
        ):
            self.assertIn(field, response.data)
        self.assertTrue(response.data["can_propose_administrator_promotion"])
        self.assertTrue(can_propose_existing_administrator(actor_user=self.proposer, target_user=self.target))

        promotion = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.PROMOTE_EXISTING,
            target_user=self.target,
            reason="Prepare Administrator promotion eligibility assertion.",
        )
        approve_administrator_proposal(proposal=promotion, actor_user=self.approver)
        response = self.client.get(f"/api/v1/staff/directory/{self.target.pk}/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["can_propose_administrator_promotion"])

    def test_staff_detail_promotion_flag_denies_self_target(self):
        self.client.force_authenticate(self.proposer)
        response = self.client.get(f"/api/v1/staff/directory/{self.proposer.pk}/")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["can_propose_administrator_promotion"])

    def test_existing_promotion_requires_distinct_approver_and_effects_atomically(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.PROMOTE_EXISTING,
            target_user=self.target,
            reason="Scheduled administrator succession.",
        )
        with self.assertRaises(PermissionDenied):
            approve_administrator_proposal(proposal=proposal, actor_user=self.proposer)

        approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, StaffAdministratorProposal.Status.EFFECTED)
        self.assertTrue(StaffRoleAssignment.objects.active().filter(user=self.target, role__code=StaffRole.CRM_ADMIN).exists())
        self.assertFalse(StaffRoleAssignment.objects.active().filter(user=self.target, role__code=StaffRole.CRM_MANAGER).exists())
        self.target.refresh_from_db()
        self.assertEqual(self.target.crm_session_version, 2)
        self.assertTrue(
            AuditEvent.objects.filter(
                entity_type="StaffAdministratorProposal",
                entity_id=str(proposal.public_id),
                metadata__event_type="STAFF_ADMIN_PROMOTION_EFFECTED",
            ).exists()
        )
        with self.assertRaises(ValidationError):
            approve_administrator_proposal(proposal=proposal, actor_user=self.approver)

    def test_onboarding_approval_issues_invitation_without_effecting_authority(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Approved onboarding appointment.",
        )
        approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, StaffAdministratorProposal.Status.APPROVED)
        self.assertFalse(StaffRoleAssignment.objects.filter(user=self.onboard_target).exists())
        invitation = StaffInvitation.objects.get(target_user=self.onboard_target)
        self.assertEqual(invitation.operation, StaffAdministratorProposal.Operation.ONBOARD)
        self.assertEqual(invitation.pending_role_codes, [StaffRole.CRM_ADMIN])
        self.assertLessEqual(invitation.expires_at, proposal.expires_at)
        self.assertEqual(proposal.resulting_invitation_id, invitation.pk)
        self.assertEqual(TransactionalEmailJob.objects.get(staff_invitation=invitation).status, TransactionalEmailJob.Status.PENDING)

    def test_approval_preserves_original_reason_without_creating_a_decision_reason(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Original appointment justification.",
        )

        approve_administrator_proposal(proposal=proposal, actor_user=self.approver)

        proposal.refresh_from_db()
        self.assertEqual(proposal.reason, "Original appointment justification.")
        self.assertEqual(proposal.decision.reason, "")
        self.assertTrue(
            AuditEvent.objects.filter(
                entity_type="StaffAdministratorProposal",
                entity_id=str(proposal.public_id),
                metadata__event_type="STAFF_ADMIN_PROPOSAL_APPROVED",
                metadata__reason="Original appointment justification.",
            ).exists()
        )

    def test_rejection_and_cancellation_require_decision_reasons(self):
        rejected = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Rejection reason test.",
        )
        with self.assertRaises(ValidationError):
            resolve_administrator_proposal(
                proposal=rejected,
                actor_user=self.approver,
                outcome=StaffAdministratorProposal.Status.REJECTED,
                reason="",
            )

        cancelled = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.REACTIVATE,
            target_user=self.onboard_target,
            reason="Cancellation reason test.",
        )
        with self.assertRaises(ValidationError):
            resolve_administrator_proposal(
                proposal=cancelled,
                actor_user=self.proposer,
                outcome=StaffAdministratorProposal.Status.CANCELLED,
                reason="   ",
            )

    def test_api_rejection_and_cancellation_map_actions_to_terminal_statuses(self):
        rejected = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Rejectable appointment.",
        )
        self.client.force_authenticate(self.approver)
        response = self.client.post(
            f"/api/v1/staff/administrator-proposals/{rejected.public_id}/reject/",
            {"reason": "The appointment is no longer required."},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        rejected.refresh_from_db()
        self.assertEqual(rejected.status, StaffAdministratorProposal.Status.REJECTED)
        self.assertEqual(rejected.decision.decided_by_id, self.approver.pk)
        self.assertEqual(rejected.decision.reason, "The appointment is no longer required.")
        self.assertTrue(AuditEvent.objects.filter(entity_id=str(rejected.public_id), metadata__event_type="STAFF_ADMIN_PROPOSAL_REJECTED").exists())
        repeated = self.client.post(
            f"/api/v1/staff/administrator-proposals/{rejected.public_id}/reject/",
            {"reason": "Repeated decision."},
            format="json",
        )
        self.assertEqual(repeated.status_code, 400)

        cancelled = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.REACTIVATE,
            target_user=self.onboard_target,
            reason="Cancel-able appointment.",
        )
        self.client.force_authenticate(self.proposer)
        response = self.client.post(
            f"/api/v1/staff/administrator-proposals/{cancelled.public_id}/cancel/",
            {"reason": "The reactivation request was withdrawn."},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        cancelled.refresh_from_db()
        self.assertEqual(cancelled.status, StaffAdministratorProposal.Status.CANCELLED)
        self.assertEqual(cancelled.decision.decided_by_id, self.proposer.pk)
        self.assertTrue(AuditEvent.objects.filter(entity_id=str(cancelled.public_id), metadata__event_type="STAFF_ADMIN_PROPOSAL_CANCELLED").exists())

    def test_consumption_requires_exact_approved_operation(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Operation binding test.",
        )
        approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        assignment = StaffRoleAssignment.objects.create(
            user=self.onboard_target,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            role_family=StaffRole.CRM_ROLE_FAMILY,
            assigned_by=self.approver,
        )
        with self.assertRaises(ValidationError):
            consume_administrator_proposal(
                proposal=proposal,
                actor_user=self.approver,
                resulting_assignment=assignment,
                expected_operation=StaffAdministratorProposal.Operation.REACTIVATE,
            )

    def test_legacy_pending_reactivation_approval_keeps_invitation_transition(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.REACTIVATE,
            target_user=self.onboard_target,
            reason="Restore Administrator appointment after review.",
        )
        approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        proposal.refresh_from_db()
        invitation = StaffInvitation.objects.get(target_user=self.onboard_target)
        self.assertEqual(proposal.status, StaffAdministratorProposal.Status.APPROVED)
        self.assertEqual(invitation.operation, StaffAdministratorProposal.Operation.REACTIVATE)
        self.assertEqual(invitation.pending_role_codes, [StaffRole.CRM_ADMIN])
        self.assertEqual(proposal.resulting_invitation_id, invitation.pk)
        self.assertLessEqual(invitation.expires_at, proposal.expires_at)

    def test_eligible_activated_reactivation_approval_effects_administrator_role_without_invitation(self):
        from staff_access.services import offboard_staff_user

        offboard_staff_user(
            target_user=self.target,
            actor_user=self.proposer,
            reason="Temporarily remove operational access before Administrator restoration.",
        )
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.REACTIVATE,
            target_user=self.target,
            reason="Restore Administrator access after independent review.",
        )
        approved = approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        self.assertEqual(approved.status, StaffAdministratorProposal.Status.EFFECTED)
        self.assertTrue(StaffRoleAssignment.objects.active().filter(user=self.target, role__code=StaffRole.CRM_ADMIN).exists())
        self.assertFalse(StaffInvitation.objects.filter(target_user=self.target, accepted_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True).exists())
        self.assertEqual(
            AuditEvent.objects.filter(
                metadata__event_type="STAFF_ACCESS_REACTIVATED",
                actor_user=self.approver,
                metadata__reason="Restore Administrator access after independent review.",
            ).count(),
            1,
        )

    def test_expired_proposal_is_not_approvable(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.PROMOTE_EXISTING,
            target_user=self.target,
            reason="Expired appointment.",
        )
        with patch(
            "staff_access.administrator_governance.timezone.now",
            return_value=proposal.expires_at + timedelta(seconds=1),
        ):
            approved = approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        self.assertEqual(approved.status, StaffAdministratorProposal.Status.INVALIDATED)
        self.assertFalse(StaffRoleAssignment.objects.active().filter(user=self.target, role__code=StaffRole.CRM_ADMIN).exists())

    def test_stale_target_state_invalidates_proposal(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.PROMOTE_EXISTING,
            target_user=self.target,
            reason="Stale appointment.",
        )
        assignment = StaffRoleAssignment.objects.get(user=self.target, role__code=StaffRole.CRM_MANAGER)
        assignment.revoke(revoked_by=self.bootstrap)
        StaffRoleAssignment.objects.assign_role(user=self.target, role=StaffRole.CRM_VIEWER, assigned_by=self.bootstrap)
        approved = approve_administrator_proposal(proposal=proposal, actor_user=self.approver)
        self.assertEqual(approved.status, StaffAdministratorProposal.Status.INVALIDATED)

    def test_proposer_can_cancel_but_cannot_reject(self):
        proposal = create_administrator_proposal(
            actor_user=self.proposer,
            operation=StaffAdministratorProposal.Operation.ONBOARD,
            target_user=self.onboard_target,
            reason="Cancel test.",
        )
        with self.assertRaises(PermissionDenied):
            resolve_administrator_proposal(
                proposal=proposal,
                actor_user=self.proposer,
                outcome=StaffAdministratorProposal.Status.REJECTED,
                reason="Separation of duty.",
            )
        cancelled = resolve_administrator_proposal(
            proposal=proposal,
            actor_user=self.proposer,
            outcome=StaffAdministratorProposal.Status.CANCELLED,
            reason="No longer required.",
        )
        self.assertEqual(cancelled.status, StaffAdministratorProposal.Status.CANCELLED)

    def test_audit_failure_rolls_back_proposal_creation(self):
        with patch("staff_access.administrator_governance.record_audit_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                create_administrator_proposal(
                    actor_user=self.proposer,
                    operation=StaffAdministratorProposal.Operation.PROMOTE_EXISTING,
                    target_user=self.target,
                    reason="Must be audited.",
                )
        self.assertFalse(StaffAdministratorProposal.objects.exists())
