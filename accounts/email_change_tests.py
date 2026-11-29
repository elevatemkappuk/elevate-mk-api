from django.test import SimpleTestCase

from accounts.email_change import (
    email_change_token_digest,
    email_change_token_matches,
    generate_email_change_token,
    normalize_login_email,
)


class EmailChangeSecurityPrimitiveTests(SimpleTestCase):
    def test_tokens_are_in_memory_bearers_verified_by_digest_only(self):
        token = generate_email_change_token()
        digest = email_change_token_digest(token)

        self.assertTrue(email_change_token_matches(digest, token))
        self.assertFalse(email_change_token_matches(digest, token + "-wrong"))
        self.assertNotEqual(digest, token)

    def test_login_email_normalization_is_shared(self):
        self.assertEqual(normalize_login_email("  User@Example.COM "), "user@example.com")
