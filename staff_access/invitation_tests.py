from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from rest_framework.test import APIClient

from accounts.models import User
from people.models import Person
from staff_access.models import StaffEmailChangeRequest, StaffInvitation, StaffRole, StaffRoleAssignment
from staff_access.services import (
    confirm_staff_email_change,
    create_staff_invitation,
    _invitation_token_hash,
    redeem_staff_invitation,
    request_staff_email_change,
    update_pending_staff_invitation_roles,
    offboard_staff_user,
    reactivate_staff_user,
)
from staff_access.views import _staff_access_state
from notifications.jobs import process_next_transactional_email_job


class StaffInvitationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        for code, name in StaffRole.CANONICAL_ROLES:
            StaffRole.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "family": StaffRole.CRM_ROLE_FAMILY,
                    "is_active": True,
                },
            )
        self.actor = User.objects.create_superuser(
            email="admin@example.com",
            password="Strong-password-123!",
            person=Person.objects.create(
                first_name="CRM", last_name="Admin", record_type=Person.RecordType.STAFF,
            ),
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.actor,
            role=StaffRole.objects.get(code=StaffRole.CRM_ADMIN),
            assigned_by=self.actor,
        )

    def test_invitation_stores_only_token_digest_and_redeems_once(self):
        invitation = create_staff_invitation(
            actor_user=self.actor,
            email="new.staff@example.com",
            first_name="New",
            last_name="Staff",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Operational staff invitation.",
        )
        with patch("notifications.jobs.send_transactional_email", return_value=SimpleNamespace(provider_message_id="test-id")) as send:
            process_next_transactional_email_job()
        token = parse_qs(urlparse(send.call_args.kwargs["template_params"]["invitation_url"]).query)["token"][0]
        invitation.refresh_from_db()
        self.assertNotEqual(invitation.token_hash, token)
        user = redeem_staff_invitation(
            public_id=invitation.public_id,
            raw_token=token,
            password="Strong-password-123!",
        )
        user.refresh_from_db()
        self.assertEqual(user.person.record_type, Person.RecordType.STAFF)
        self.assertTrue(
            StaffRoleAssignment.objects.active().filter(
                user=user, role__code=StaffRole.CRM_VIEWER,
            ).exists()
        )
        with self.assertRaises(ValidationError):
            redeem_staff_invitation(
                public_id=invitation.public_id,
                raw_token=token,
                password="Another-strong-password-123!",
            )

    def test_new_invitation_supersedes_current_invitation(self):
        first = create_staff_invitation(
            actor_user=self.actor,
            email="same@example.com",
            first_name="Same",
            last_name="Person",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Replacement staff invitation.",
        )
        second = create_staff_invitation(
            actor_user=self.actor,
            email="same@example.com",
            first_name="Same",
            last_name="Person",
            role_codes=[StaffRole.CRM_MANAGER],
            reason="Replacement role invitation.",
        )
        first.refresh_from_db()
        self.assertIsNotNone(first.superseded_at)
        self.assertIsNone(second.superseded_at)

    def test_role_update_replaces_even_after_previous_delivery_completed(self):
        invitation = create_staff_invitation(
            actor_user=self.actor, email="roles@example.com", first_name="Role", last_name="Change",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Role update invitation.",
        )
        with patch("notifications.jobs.send_transactional_email", return_value=SimpleNamespace(provider_message_id="test-id")):
            process_next_transactional_email_job()
        replacement = update_pending_staff_invitation_roles(
            invitation=invitation, actor_user=self.actor, role_codes=[StaffRole.CRM_MANAGER],
        )
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.superseded_at)
        self.assertEqual(replacement.pending_role_codes, [StaffRole.CRM_MANAGER])
        self.assertEqual(StaffInvitation.objects.filter(intended_email="roles@example.com").count(), 2)

    def test_reactivation_reuses_an_eligible_activated_staff_account(self):
        target = User.objects.create_user(
            email="reactivate@example.com", password="Old-password-123!",
            person=Person.objects.create(first_name="Re", last_name="Activate", primary_email="reactivate@example.com", record_type=Person.RecordType.STAFF),
        )
        StaffRoleAssignment.objects.assign_role(
            user=target,
            role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER),
            assigned_by=self.actor,
        )
        offboard_staff_user(
            target_user=target,
            actor_user=self.actor,
            reason="Remove operational staff access before reactivation review.",
        )
        target.refresh_from_db()
        previous_crm_session_version = target.crm_session_version
        assignment = reactivate_staff_user(
            target_user=target,
            actor_user=self.actor,
            role_code=StaffRole.CRM_VIEWER,
            reason="Reactivation requires current role review.",
        )
        self.assertEqual(assignment.user_id, target.pk)
        self.assertEqual(assignment.role.code, StaffRole.CRM_VIEWER)
        target.refresh_from_db()
        self.assertTrue(target.check_password("Old-password-123!"))
        self.assertGreater(target.crm_session_version, previous_crm_session_version)
        self.assertFalse(StaffInvitation.objects.filter(target_user=target, accepted_at__isnull=True, revoked_at__isnull=True, superseded_at__isnull=True).exists())

    def test_reactivation_rejects_pending_activation_accounts(self):
        target = User.objects.create_user(
            email="pending-reactivate@example.com", password=None,
            person=Person.objects.create(first_name="Pending", last_name="Staff", primary_email="pending-reactivate@example.com", record_type=Person.RecordType.STAFF),
            is_active=False,
            account_lifecycle_state=User.AccountLifecycleState.PENDING_ACTIVATION,
        )
        with self.assertRaises(ValidationError):
            reactivate_staff_user(
                target_user=target,
                actor_user=self.actor,
                role_code=StaffRole.CRM_VIEWER,
                reason="Reject pending account reactivation.",
            )

    def test_reactivation_endpoint_returns_immediate_contract_and_rejects_repeat(self):
        target = User.objects.create_user(
            email="endpoint-reactivate@example.com", password="Old-password-123!",
            person=Person.objects.create(first_name="Endpoint", last_name="Reactivate", primary_email="endpoint-reactivate@example.com", record_type=Person.RecordType.STAFF),
        )
        StaffRoleAssignment.objects.assign_role(
            user=target, role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER), assigned_by=self.actor,
        )
        offboard_staff_user(target_user=target, actor_user=self.actor, reason="Temporarily remove Staff access.")
        self.client.force_authenticate(self.actor)
        payload = {"user_id": target.pk, "role_code": StaffRole.CRM_MANAGER, "reason": "Restore current operational Staff access."}
        response = self.client.post("/api/v1/staff/reactivate/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(response.data["invitation_issued"])
        self.assertTrue(response.data["fresh_authentication_required"])
        self.assertEqual(response.data["role_code"], StaffRole.CRM_MANAGER)
        repeated = self.client.post("/api/v1/staff/reactivate/", payload, format="json")
        self.assertEqual(repeated.status_code, 400, repeated.data)
        self.assertEqual(StaffRoleAssignment.objects.active().filter(user=target).count(), 1)

    def test_invitation_rejects_passwords_that_fail_configured_validators(self):
        invitation = create_staff_invitation(
            actor_user=self.actor,
            email="weak-password@example.com",
            first_name="Weak",
            last_name="Password",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Password setup invitation.",
        )
        with self.assertRaises(ValidationError):
            redeem_staff_invitation(
                public_id=invitation.public_id,
                raw_token="not-delivered",
                password="123",
            )
        self.assertFalse(User.objects.filter(email="weak-password@example.com").exists())

    def test_staff_invitation_api_can_create_and_redeem_account(self):
        self.client.force_authenticate(self.actor)
        response = self.client.post(
            "/api/v1/staff/invitations/",
            {
                "email": "api.staff@example.com",
                "first_name": "API",
                "last_name": "Staff",
                "role_codes": [StaffRole.CRM_VIEWER],
                "reason": "API invitation acceptance coverage.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        invitation = StaffInvitation.objects.get(public_id=response.data["public_id"])
        self.assertNotIn("activation_token", response.data)
        with patch("notifications.jobs.send_transactional_email", return_value=SimpleNamespace(provider_message_id="test-id")) as send:
            process_next_transactional_email_job()
        token = parse_qs(urlparse(send.call_args.kwargs["template_params"]["invitation_url"]).query)["token"][0]
        self.client.force_authenticate(None)
        redeemed = self.client.post(
            f"/api/v1/staff/invitations/{invitation.public_id}/{token}/redeem/",
            {"password": "Strong-password-123!", "confirm_password": "Strong-password-123!"},
            format="json",
        )
        self.assertEqual(redeemed.status_code, 200, redeemed.data)
        self.assertTrue(User.objects.filter(email="api.staff@example.com", person__record_type=Person.RecordType.STAFF).exists())

    def test_public_inspection_endpoint_maps_query_parameters_to_service_contract(self):
        invitation = create_staff_invitation(
            actor_user=self.actor,
            email="inspect-endpoint@example.com",
            first_name="Inspect",
            last_name="Endpoint",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Public inspection endpoint coverage.",
        )
        raw_token = "public-inspection-token-123456789"
        invitation.token_hash = _invitation_token_hash(raw_token)
        invitation.save(update_fields=["token_hash"])

        response = self.client.get(
            "/api/v1/staff/invitations/inspect/",
            {"invitation": str(invitation.public_id), "token": raw_token},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["usable"])
        self.assertEqual(response.data["display_name"], "Inspect Endpoint")
        self.assertIsNone(response.data["login_email"])
        self.assertEqual(response.data["role_code"], StaffRole.CRM_VIEWER)
        invitation.refresh_from_db()
        self.assertEqual(invitation.token_hash, _invitation_token_hash(raw_token))

    def test_public_acceptance_endpoint_passes_invitation_credentials_to_redeem_service(self):
        invitation = create_staff_invitation(
            actor_user=self.actor,
            email="accept-endpoint@example.com",
            first_name="Accept",
            last_name="Endpoint",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Public acceptance endpoint coverage.",
        )
        raw_token = "public-acceptance-token-123456789"
        invitation.token_hash = _invitation_token_hash(raw_token)
        invitation.save(update_fields=["token_hash"])

        response = self.client.post(
            "/api/v1/staff/invitations/accept/",
            {
                "invitation": str(invitation.public_id),
                "token": raw_token,
                "password": "Strong-password-123!",
                "confirm_password": "Strong-password-123!",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.accepted_at)
        self.assertIsNone(invitation.token_hash)
        self.assertTrue(User.objects.get(email="accept-endpoint@example.com").check_password("Strong-password-123!"))

    def test_staff_invitation_directory_projects_safe_lifecycle_fields(self):
        invitation = create_staff_invitation(
            actor_user=self.actor,
            email="directory@example.com",
            first_name="Directory",
            last_name="Staff",
            role_codes=[StaffRole.CRM_VIEWER],
            reason="Directory projection coverage.",
        )
        self.client.force_authenticate(self.actor)
        response = self.client.get("/api/v1/staff/invitations/", {"status": "PENDING", "page_size": 10})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        self.assertEqual(row["public_id"], str(invitation.public_id))
        self.assertEqual(row["requested_role"], StaffRole.CRM_VIEWER)
        self.assertEqual(row["status"], "PENDING")
        self.assertIn("delivery_status", row)
        self.assertNotIn("token_hash", row)
        self.assertNotIn("verification_url", row)
        self.assertTrue(row["can_resend"])
        self.assertTrue(row["can_cancel"])

    def test_staff_directory_derives_pending_and_historical_invitation_states(self):
        user = SimpleNamespace(account_lifecycle_state=User.AccountLifecycleState.ACTIVE, pk=999)
        now = timezone.now()
        pending_proposal = SimpleNamespace(
            operation="ONBOARD", status="PENDING", expires_at=now + timedelta(hours=1),
        )
        self.assertEqual(
            _staff_access_state(user=user, assignments=[], invitation=None, proposal=pending_proposal, now=now),
            "AWAITING_APPROVAL",
        )

        pending_invitation = SimpleNamespace(
            accepted_at=None, revoked_at=None, superseded_at=None, expires_at=now + timedelta(hours=1),
        )
        self.assertEqual(
            _staff_access_state(user=user, assignments=[], invitation=pending_invitation, proposal=None, now=now),
            "PENDING_INVITATION",
        )

        expired_invitation = SimpleNamespace(
            accepted_at=None, revoked_at=None, superseded_at=None, expires_at=now - timedelta(seconds=1),
        )
        self.assertEqual(
            _staff_access_state(user=user, assignments=[], invitation=expired_invitation, proposal=None, now=now),
            "EXPIRED",
        )

        cancelled_invitation = SimpleNamespace(
            accepted_at=None, revoked_at=now, superseded_at=None, expires_at=now + timedelta(hours=1),
        )
        self.assertEqual(
            _staff_access_state(user=user, assignments=[], invitation=cancelled_invitation, proposal=None, now=now),
            "CANCELLED",
        )

    @patch("django.conf.settings.BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID", "staff-email-verification")
    @patch("django.conf.settings.BREVO_STAFF_EMAIL_CHANGE_SECURITY_TEMPLATE_ID", "staff-email-security")
    def test_verified_staff_email_change_updates_login_only_and_revokes_credentials(self):
        target = User.objects.create_user(
            email="old.staff@example.com",
            password="Strong-password-123!",
            person=Person.objects.create(
                first_name="Old", last_name="Staff", primary_email="old.staff@example.com",
                record_type=Person.RecordType.STAFF,
            ),
        )
        previous_version = target.auth_version
        change = request_staff_email_change(
            actor_user=self.actor,
            user_id=target.pk,
            requested_email="new.staff@example.com",
            reason="Approved operational login-email update.",
        )
        with patch("notifications.jobs.send_transactional_email", return_value=SimpleNamespace(provider_message_id="test-id")) as send:
            process_next_transactional_email_job()
        token = urlparse(send.call_args.kwargs["template_params"]["verification_url"]).path.rstrip("/").split("/")[-1]
        confirm_staff_email_change(request_id=change.pk, raw_token=token, current_password="Strong-password-123!", authenticated_user=target)
        target.refresh_from_db()
        self.assertEqual(target.email, "new.staff@example.com")
        self.assertEqual(target.person.primary_email, "old.staff@example.com")
        self.assertGreater(target.auth_version, previous_version)
        with self.assertRaises(ValidationError):
            confirm_staff_email_change(request_id=change.pk, raw_token=token, current_password="Strong-password-123!", authenticated_user=target)

    @patch("django.conf.settings.BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID", "staff-email-verification")
    def test_staff_email_change_confirmation_requires_the_current_password(self):
        target = User.objects.create_user(
            email="password-check.staff@example.com", password="Strong-password-123!",
            person=Person.objects.create(first_name="Password", last_name="Check", primary_email="password-check.staff@example.com", record_type=Person.RecordType.STAFF),
        )
        change = request_staff_email_change(
            actor_user=self.actor, user_id=target.pk, requested_email="password-check.new@example.com", reason="Require password confirmation.",
        )
        change.token_hash = _invitation_token_hash("test-token")
        change.save(update_fields=["token_hash"])
        with self.assertRaises(ValidationError):
            confirm_staff_email_change(request_id=change.pk, raw_token="test-token", current_password="wrong", authenticated_user=target)
