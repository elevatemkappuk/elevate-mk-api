from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from community.models import CommunityAttendanceVisibilityRestriction


class Phase3HAttendanceRestrictionValidationTests(TestCase):
    def test_empty_and_whitespace_reasons_are_rejected(self):
        for reason in ("", "   "):
            with self.subTest(reason=repr(reason)):
                with self.assertRaises(ValidationError):
                    CommunityAttendanceVisibilityRestriction(reason=reason).clean()

    def test_removal_requires_reason_but_allows_historical_null_actor(self):
        restriction = CommunityAttendanceVisibilityRestriction(reason="Valid reason")
        restriction.removed_by_id = 42
        with self.assertRaises(ValidationError):
            restriction.clean()

        restriction.removed_by_id = None
        restriction.removed_at = timezone.now()
        with self.assertRaises(ValidationError):
            restriction.clean()

        restriction.removal_reason = "Removed by policy"
        restriction.clean()
