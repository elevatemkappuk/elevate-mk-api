from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from notifications.email_change import email_change_template_id, security_template_params, verification_template_params


class EmailChangeTemplateContractTests(TestCase):
    @override_settings(BREVO_EMAIL_CHANGE_TEMPLATE_ID="29", BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID="30", BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID="legacy-staff", BREVO_COMMUNITY_EMAIL_CHANGE_TEMPLATE_ID="legacy-community")
    def test_shared_settings_take_precedence_over_legacy_settings(self):
        self.assertEqual(email_change_template_id(domain="staff"), "29")
        self.assertEqual(email_change_template_id(domain="community", security=True), "30")

    @override_settings(BREVO_EMAIL_CHANGE_TEMPLATE_ID="", BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID="", BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID="legacy-staff", BREVO_COMMUNITY_EMAIL_CHANGE_SECURITY_TEMPLATE_ID="legacy-community-security")
    def test_legacy_settings_are_rollout_fallbacks(self):
        self.assertEqual(email_change_template_id(domain="staff"), "legacy-staff")
        self.assertEqual(email_change_template_id(domain="community", security=True), "legacy-community-security")

    @override_settings(BREVO_EMAIL_CHANGE_TEMPLATE_ID="", BREVO_EMAIL_CHANGE_SECURITY_TEMPLATE_ID="", BREVO_STAFF_EMAIL_CHANGE_TEMPLATE_ID="", BREVO_STAFF_EMAIL_CHANGE_SECURITY_TEMPLATE_ID="")
    def test_missing_configuration_uses_approved_template_defaults(self):
        self.assertEqual(email_change_template_id(domain="staff"), "29")
        self.assertEqual(email_change_template_id(domain="staff", security=True), "30")

    def test_verification_contract_uses_authoritative_remaining_expiry(self):
        now = timezone.now()
        expires_at = now + timedelta(hours=24)
        with patch("notifications.email_change.timezone.now", return_value=now):
            payload = verification_template_params(first_name="John", verification_url="https://example.invalid/verify/example", expires_at=expires_at, include_legacy_hours=True)
        self.assertEqual(set(payload), {"first_name", "verification_url", "expiry_label", "expires_in_minutes", "expires_in_hours"})
        self.assertEqual(payload["expiry_label"], "24 hours")
        self.assertEqual(payload["expires_in_minutes"], 1440)

    def test_security_contract_distinguishes_pending_and_completed_events(self):
        requested_at = timezone.now()
        pending = security_template_params(first_name="John", change_completed=False, requested_at=requested_at)
        completed = security_template_params(first_name="John", change_completed=True, requested_at=requested_at)
        self.assertFalse(pending["change_completed"])
        self.assertTrue(completed["change_completed"])
        self.assertEqual(pending["requested_at"], requested_at.isoformat())
