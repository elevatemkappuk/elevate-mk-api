from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient
from events.models import Event, EventSeries

from accounts.models import User
from config.test_utils import test_actor
from people.models import Person
from sponsors.models import (
    ArrangementScope,
    ArrangementStatus,
    ContributionType,
    ElevateCommitment,
    FulfilmentStatus,
    Sponsor,
    SponsorType,
    SponsorshipArrangement,
    SponsorshipContribution,
)
from staff_access.models import StaffRole, StaffRoleAssignment


class SponsorLinkedInAndReportingAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.manager = User.objects.create_user(
            email="phase8-manager@example.invalid",
            password="password",
            person_first_name="Phase",
            person_last_name="Manager",
            person_record_type=Person.RecordType.STAFF,
        )
        self.viewer = User.objects.create_user(
            email="phase8-viewer@example.invalid",
            password="password",
            person_first_name="Phase",
            person_last_name="Viewer",
            person_record_type=Person.RecordType.STAFF,
        )
        actor = test_actor()
        StaffRoleAssignment.objects.assign_role(
            user=self.manager,
            role=StaffRole.objects.get(code=StaffRole.CRM_MANAGER),
            assigned_by=actor,
        )
        StaffRoleAssignment.objects.assign_role(
            user=self.viewer,
            role=StaffRole.objects.get(code=StaffRole.CRM_VIEWER),
            assigned_by=actor,
        )

    def test_linkedin_is_writable_and_returned_in_private_and_public_safe_projections(self):
        self.client.force_authenticate(self.manager)
        create_response = self.client.post(
            "/api/v1/sponsors/",
            {
                "sponsor_type": SponsorType.ORGANIZATION,
                "organization_name": "LinkedIn Sponsor",
                "linkedin_url": "https://www.linkedin.com/company/linkedin-sponsor",
            },
            format="json",
        )
        self.assertEqual(create_response.status_code, 201)
        sponsor = Sponsor.objects.get(pk=create_response.data["id"])
        self.assertEqual(sponsor.linkedin_url, "https://www.linkedin.com/company/linkedin-sponsor")
        response = self.client.get(f"/api/v1/sponsors/{sponsor.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["linkedin_url"], sponsor.linkedin_url)

        update_response = self.client.patch(
            f"/api/v1/sponsors/{sponsor.pk}/",
            {"expected_revision": 1, "linkedin_url": "https://linkedin.com/in/updated-sponsor"},
            format="json",
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data["linkedin_url"], "https://linkedin.com/in/updated-sponsor")

        self.client.force_authenticate(self.viewer)
        response = self.client.get(f"/api/v1/sponsors/{sponsor.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["linkedin_url"], "https://linkedin.com/in/updated-sponsor")

    def test_linkedin_domain_is_validated(self):
        sponsor = Sponsor(
            sponsor_type=SponsorType.ORGANIZATION,
            organization_name="Invalid LinkedIn Sponsor",
            linkedin_url="https://example.invalid/profile",
        )
        with self.assertRaisesMessage(ValidationError, "LinkedIn URL must use the linkedin.com domain."):
            sponsor.full_clean()

    def test_reporting_uses_inclusive_overlap_and_private_financial_projection(self):
        first = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="First Sponsor")
        second = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Second Sponsor")
        SponsorshipArrangement.objects.create(
            sponsor=first,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 3, 31),
            end_date=date(2026, 4, 1),
            agreed_amount=Decimal("100.00"),
            received_amount=Decimal("25.00"),
            payment_due_date=date(2026, 4, 1),
        )
        reporting_event = Event.objects.create(
            name="Reporting event outside period",
            start_at=datetime(2026, 5, 1, 10, tzinfo=timezone.utc),
            timezone="UTC",
        )
        SponsorshipArrangement.objects.create(
            sponsor=second,
            scope=ArrangementScope.EVENT,
            event=reporting_event,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 31),
        )
        self.client.force_authenticate(self.manager)
        with patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 4, 15)):
            response = self.client.get("/api/v1/sponsors/reporting/?period=custom&start_date=2026-04-01&end_date=2026-04-30")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response.data["period"]["start_date"], "2026-04-01")
        self.assertEqual(response.data["arrangements"]["total"], 1)
        self.assertEqual(response.data["financial"]["agreed_amount"], "100.00")
        self.assertEqual(response.data["financial"]["outstanding_amount"], "75.00")
        self.assertEqual(response.data["overdue"]["balance_count"], 1)
        self.assertEqual(response.data["overdue"]["balance_amount"], "75.00")

    def test_reporting_counts_overlapping_commercial_arrangements_once_each(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Overlapping Sponsor")
        event = Event.objects.create(name="Reporting event", start_at=datetime(2026, 4, 1, 10, tzinfo=timezone.utc), timezone="UTC")
        SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.EVENT, event=event,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1), agreed_amount=Decimal("100.00"), received_amount=Decimal("10.00"),
        )
        series = EventSeries.objects.create(
            title="Reporting series", timezone="UTC", first_start_at=datetime(2026, 4, 1, 10, tzinfo=timezone.utc),
            generation_until=datetime(2026, 5, 1, 10, tzinfo=timezone.utc), recurrence_rule='{"frequency":"WEEKLY"}',
        )
        SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.EVENT_SERIES, event_series=series,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1), agreed_amount=Decimal("200.00"), received_amount=Decimal("20.00"),
        )
        self.client.force_authenticate(self.manager)
        with patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 4, 15)):
            response = self.client.get("/api/v1/sponsors/reporting/?period=custom&start_date=2026-04-01&end_date=2026-04-30")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["financial"]["arrangement_count"], 2)
        self.assertEqual(response.data["financial"]["agreed_amount"], "300.00")
        self.assertEqual(response.data["financial"]["received_amount"], "30.00")
        self.assertEqual(response.data["financial"]["outstanding_amount"], "270.00")

    def test_detail_and_reporting_share_inclusive_payment_due_boundary(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Payment boundary sponsor")
        arrangement = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1), payment_due_date=date(2026, 12, 10),
            agreed_amount=Decimal("100.00"), received_amount=Decimal("25.00"),
        )
        unpaid_due_today = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1), payment_due_date=date(2026, 12, 10),
            agreed_amount=Decimal("80.00"), received_amount=Decimal("0.00"),
        )
        self.client.force_authenticate(self.manager)
        with patch("sponsors.models.timezone.localdate", return_value=date(2026, 12, 10)), \
             patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 12, 10)):
            detail = self.client.get(f"/api/v1/sponsors/arrangements/{arrangement.pk}/")
            unpaid_detail = self.client.get(f"/api/v1/sponsors/arrangements/{unpaid_due_today.pk}/")
            reporting = self.client.get("/api/v1/sponsors/reporting/?period=current_year")
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data["payment_status"], "PARTIALLY_PAID")
        self.assertFalse(detail.data["payment_overdue"])
        self.assertEqual(unpaid_detail.status_code, 200, unpaid_detail.data)
        self.assertEqual(unpaid_detail.data["payment_status"], "AGREED")
        self.assertFalse(unpaid_detail.data["payment_overdue"])
        self.assertEqual(reporting.status_code, 200, reporting.data)
        self.assertEqual(reporting.data["overdue"]["balance_count"], 0)

        with patch("sponsors.models.timezone.localdate", return_value=date(2026, 12, 11)), \
             patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 12, 11)):
            detail = self.client.get(f"/api/v1/sponsors/arrangements/{arrangement.pk}/")
            reporting = self.client.get("/api/v1/sponsors/reporting/?period=current_year")
        self.assertTrue(detail.data["payment_overdue"])
        self.assertEqual(reporting.data["overdue"]["balance_count"], 2)
        self.assertEqual(reporting.data["overdue"]["balance_amount"], "155.00")

    def test_lifecycle_status_preserves_authorised_financial_detail_without_reporting_totals(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Lifecycle financial sponsor")
        terminated = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.TERMINATED,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            agreed_amount=Decimal("1000.00"), received_amount=Decimal("250.00"),
        )
        cancelled = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CANCELLED,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            agreed_amount=Decimal("2000.00"), received_amount=Decimal("500.00"),
        )
        self.client.force_authenticate(self.manager)

        terminated_detail = self.client.get(f"/api/v1/sponsors/arrangements/{terminated.pk}/")
        cancelled_detail = self.client.get(f"/api/v1/sponsors/arrangements/{cancelled.pk}/")
        reporting = self.client.get("/api/v1/sponsors/reporting/?period=current_year")

        self.assertEqual(terminated_detail.status_code, 200, terminated_detail.data)
        self.assertEqual(cancelled_detail.status_code, 200, cancelled_detail.data)
        self.assertEqual(terminated_detail.data["agreed_amount"], "1000.00")
        self.assertEqual(terminated_detail.data["received_amount"], "250.00")
        self.assertEqual(cancelled_detail.data["agreed_amount"], "2000.00")
        self.assertEqual(cancelled_detail.data["received_amount"], "500.00")
        self.assertEqual(reporting.status_code, 200, reporting.data)
        self.assertEqual(reporting.data["financial"]["arrangement_count"], 0)
        self.assertEqual(reporting.data["financial"]["agreed_amount"], "0.00")
        self.assertEqual(reporting.data["financial"]["received_amount"], "0.00")

    def test_reporting_classification_expiry_overdue_and_non_financial_summary(self):
        current = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Current Sponsor")
        upcoming = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Upcoming Sponsor")
        former = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Former Sponsor")
        Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Prospective Sponsor")
        current_arrangement = SponsorshipArrangement.objects.create(
            sponsor=current,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 5, 1),
        )
        SponsorshipArrangement.objects.create(
            sponsor=current,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        SponsorshipArrangement.objects.create(
            sponsor=upcoming,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 6, 1),
            end_date=date(2026, 7, 1),
        )
        SponsorshipArrangement.objects.create(
            sponsor=former,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
        )
        SponsorshipContribution.objects.create(
            arrangement=current_arrangement,
            description="Equipment",
            estimated_value_gbp=Decimal("50.00"),
            status=FulfilmentStatus.AGREED,
        )
        ElevateCommitment.objects.create(
            arrangement=current_arrangement,
            description="Promotion",
            estimated_value_gbp=Decimal("20.00"),
            target_date=date(2026, 3, 1),
            status=FulfilmentStatus.AGREED,
        )
        SponsorshipArrangement.objects.create(
            sponsor=current,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 30),
            agreed_amount=Decimal("300.00"),
        )
        self.client.force_authenticate(self.manager)
        with patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 4, 15)):
            response = self.client.get("/api/v1/sponsors/dashboard/?period=selected_year&year=2026")
        self.assertEqual(response.status_code, 200)
        classifications = {item["value"]: item["count"] for item in response.data["sponsors"]["classification_counts"]}
        self.assertEqual(classifications["CURRENT"], 1)
        self.assertEqual(classifications["UPCOMING"], 1)
        self.assertEqual(classifications["FORMER"], 1)
        self.assertEqual(classifications["PROSPECTIVE"], 1)
        self.assertEqual(response.data["expiry"]["within_30_days"], 1)
        self.assertEqual(response.data["overdue"]["commitment_count"], 1)
        self.assertEqual(response.data["non_financial"]["contribution_count"], 1)
        self.assertEqual(response.data["non_financial"]["estimated_value_gbp"], "50.00")

    def test_reporting_excludes_malformed_non_financial_cash_terms(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Malformed Sponsor")
        malformed = SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.NON_FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
        )
        # Simulate a pre-correction legacy row without bypassing production validation.
        SponsorshipArrangement.objects.filter(pk=malformed.pk).update(
            agreed_amount=Decimal("900.00"), received_amount=Decimal("100.00"), payment_due_date=date(2026, 1, 2),
        )
        SponsorshipArrangement.objects.create(
            sponsor=sponsor, scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL, status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1), agreed_amount=Decimal("1000.00"),
            received_amount=Decimal("250.00"), payment_due_date=date(2026, 1, 2),
        )
        self.client.force_authenticate(self.manager)
        with patch("sponsors.reporting_views.timezone.localdate", return_value=date(2026, 4, 15)):
            response = self.client.get("/api/v1/sponsors/dashboard/?period=selected_year&year=2026")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["financial"]["arrangement_count"], 1)
        self.assertEqual(response.data["financial"]["agreed_amount"], "1000.00")
        self.assertEqual(response.data["financial"]["received_amount"], "250.00")
        self.assertEqual(response.data["financial"]["outstanding_amount"], "750.00")
        self.assertEqual(response.data["overdue"]["balance_count"], 1)
        self.assertEqual(response.data["overdue"]["balance_amount"], "750.00")

    def test_viewer_receives_safe_counts_without_financial_values(self):
        sponsor = Sponsor.objects.create(sponsor_type=SponsorType.ORGANIZATION, organization_name="Safe Sponsor")
        SponsorshipArrangement.objects.create(
            sponsor=sponsor,
            scope=ArrangementScope.ORGANIZATION_WIDE,
            contribution_type=ContributionType.FINANCIAL,
            status=ArrangementStatus.CONFIRMED,
            start_date=date(2026, 1, 1),
            agreed_amount=Decimal("999.00"),
        )
        self.client.force_authenticate(self.viewer)
        response = self.client.get("/api/v1/sponsors/dashboard/?period=current_year")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["financial_data_available"])
        self.assertIsNone(response.data["sponsors"]["classification_counts"])
        self.assertIsNone(response.data["arrangements"])
        self.assertIsNone(response.data["financial"])
        self.assertIsNone(response.data["fulfilment"])
        self.assertIsNone(response.data["expiry"])
        self.assertIsNone(response.data["overdue"])
        self.assertIsNone(response.data["non_financial"])

    def test_reporting_requires_active_crm_admission(self):
        self.assertEqual(self.client.get("/api/v1/sponsors/reporting/").status_code, 401)
        self.client.force_authenticate(User.objects.create_user(
            email="phase8-no-role@example.invalid", password="password",
            person_first_name="No", person_last_name="Role",
            person_record_type=Person.RecordType.STAFF,
        ))
        self.assertEqual(self.client.get("/api/v1/sponsors/reporting/").status_code, 403)

    def test_reporting_rejects_unapproved_month_period(self):
        self.client.force_authenticate(self.manager)
        response = self.client.get("/api/v1/sponsors/dashboard/?period=current_month")
        self.assertEqual(response.status_code, 400)

